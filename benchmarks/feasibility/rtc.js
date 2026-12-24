const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const timeout = (promise, label, ms = 15000) => {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error("RTC deadline: " + label)), ms);
  })]).finally(() => clearTimeout(timer));
};

async function cacheFrontend() {
  await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  return !!(await caches.match("/rtc.js"));
}

async function probeRoom(room, token, withMic, sequenceStart, delayMs) {
  const pc = new RTCPeerConnection({iceServers: []});
  const data = pc.createDataChannel("hydra-v1", {ordered: true});
  const acks = new Map();
  data.binaryType = "arraybuffer";
  data.onmessage = event => {
    const bytes = event.data;
    const seq = new DataView(bytes).getUint32(0);
    if (acks.has(seq)) acks.get(seq)(bytes);
  };
  let media;
  try {
    if (withMic) {
      media = await navigator.mediaDevices.getUserMedia({audio: {
        echoCancellation: false, autoGainControl: false, noiseSuppression: false
      }});
      for (const track of media.getAudioTracks()) pc.addTrack(track, media);
    }
    pc.onicecandidateerror = e => console.log("ICE candidate error", e.errorCode);
    pc.oniceconnectionstatechange = () => console.log("ICE state", pc.iceConnectionState);
    await pc.setLocalDescription(await pc.createOffer());
    await timeout(new Promise(resolve => {
      if (pc.iceGatheringState === "complete") return resolve();
      pc.addEventListener("icegatheringstatechange", () => {
        if (pc.iceGatheringState === "complete") resolve();
      });
    }), "gather " + pc.iceGatheringState);
    console.log("Offer host candidates:", (pc.localDescription.sdp.match(/ typ host/g) || []).length);
    const response = await fetch("/offer", {method: "POST",
      headers: {"Content-Type": "application/json", "Authorization": "Bearer " + token},
      body: JSON.stringify({room, peer: "browser", delayMs, sdp: pc.localDescription.sdp,
                            type: pc.localDescription.type})});
    if (!response.ok) throw new Error("Offer rejected: " + response.status);
    const {id, ...description} = await response.json();
    console.log("Answer host candidates:", (description.sdp.match(/ typ host/g) || []).length);
    await pc.setRemoteDescription(description);
    await timeout(new Promise(resolve => data.addEventListener("open", resolve, {once: true})), "channel open " + pc.iceConnectionState);
    const rtts = [];
    let totalBytes = 0;
    let maxBuffered = 0;
    async function roundTrip(seq, size, kind) {
      const payload = new Uint8Array(size);
      const view = new DataView(payload.buffer);
      view.setUint32(0, seq);
      view.setUint32(4, Math.floor(performance.now()));
      view.setUint8(8, kind);
      payload.fill(seq % 251, 9);
      const t0 = performance.now();
      const reply = await timeout(new Promise(resolve => {
        acks.set(seq, resolve);
        data.send(payload);
        maxBuffered = Math.max(maxBuffered, data.bufferedAmount);
      }), "echo " + seq);
      acks.delete(seq);
      if (!new Uint8Array(reply).every((v, i) => payload[i] === v) || reply.byteLength !== size) {
        throw new Error("Payload integrity failure");
      }
      totalBytes += 2 * size;
      return performance.now() - t0;
    }
    // A single outstanding packet bounds the sender queue. Interleave control
    // and bulk traffic while fake microphone audio flows on the media track.
    await roundTrip(sequenceStart, 128, 1);
    const bulkStart = performance.now();
    for (let i = 1; i <= 30; i++) {
      const seq = sequenceStart + i;
      const latency = await roundTrip(seq, i % 3 ? 128 : 32768, 0);
      if (i % 3) rtts.push(latency);
    }
    await roundTrip(sequenceStart + 30, 32768, 0);
    await sleep(500);
    const report = await pc.getStats();
    const transport = [...report.values()].find(record => record.selectedCandidatePairId);
    const pair = transport && report.get(transport.selectedCandidatePairId);
    const local = pair && report.get(pair.localCandidateId);
    const remote = pair && report.get(pair.remoteCandidateId);
    window.labPeer = pc;
    window.labMedia = media;
    window.labChannel = data;
    return {id, rtts, totalBytes, maxBuffered, elapsedMs: performance.now() - bulkStart,
            localCandidate: local?.candidateType, remoteCandidate: remote?.candidateType,
            protocol: remote?.protocol, dtlsState: transport?.dtlsState,
            secureContext: isSecureContext, audioTracks: media?.getAudioTracks().length || 0};
  } catch (error) {
    pc.close();
    for (const track of media?.getTracks() || []) track.stop();
    throw error;
  }
}

function stopPeer() {
  window.labPeer?.close();
  for (const track of window.labMedia?.getTracks() || []) track.stop();
}
