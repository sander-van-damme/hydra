const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const timeout = (promise, label, ms = 15000) => {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error("RTC deadline: " + label)), ms);
  })]).finally(() => clearTimeout(timer));
};

async function cacheFrontend() {
  await navigator.serviceWorker.register("/sw.js");
  await timeout(navigator.serviceWorker.ready, "service worker activation");
  return !!(await caches.match("/rtc.js"));
}

async function probeRoom(room, token, withMic, sequenceStart, delayMs, exchange, signal) {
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
  const cancel = () => {
    pc.close();
    for (const track of media?.getTracks() || []) track.stop();
  };
  signal?.addEventListener("abort", cancel, {once: true});
  try {
    if (withMic) {
      const capture = navigator.mediaDevices.getUserMedia({audio: {
        echoCancellation: false, autoGainControl: false, noiseSuppression: false
      }});
      try {
        media = await timeout(capture, "microphone permission", 10000);
      } catch (error) {
        capture.then(stream => stream.getTracks().forEach(track => track.stop())).catch(() => {});
        throw error;
      }
      if (signal?.aborted) throw signal.reason;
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
    const offer = {room, peer: "browser", delayMs, sdp: pc.localDescription.sdp,
                   type: pc.localDescription.type};
    let answer;
    if (exchange) {
      if (signal?.aborted) throw signal.reason;
      answer = await exchange(offer, token, signal);
    } else {
      const response = await fetch("/offer", {method: "POST",
        headers: {"Content-Type": "application/json", "Authorization": "Bearer " + token},
        body: JSON.stringify(offer)});
      if (!response.ok) throw new Error("Offer rejected: " + response.status);
      answer = await response.json();
    }
    const {id, ...description} = answer;
    console.log("Answer host candidates:", (description.sdp.match(/ typ host/g) || []).length);
    await pc.setRemoteDescription(description);
    await timeout(new Promise(resolve => {
      if (data.readyState === "open") resolve();
      else data.addEventListener("open", resolve, {once: true});
    }), "channel open " + pc.iceConnectionState);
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
            offerHostCandidates: (offer.sdp.match(/ typ host/g) || []).length,
            offerMdns: (offer.sdp.match(/\.local /g) || []).length,
            answerHostCandidates: (description.sdp.match(/ typ host/g) || []).length,
            localCandidate: local?.candidateType, remoteCandidate: remote?.candidateType,
            protocol: remote?.protocol, dtlsState: transport?.dtlsState,
            secureContext: isSecureContext, audioTracks: media?.getAudioTracks().length || 0};
  } catch (error) {
    cancel();
    throw error;
  } finally {
    signal?.removeEventListener("abort", cancel);
  }
}

function stopPeer() {
  window.labPeer?.close();
  for (const track of window.labMedia?.getTracks() || []) track.stop();
}

async function copyExchange(offer, token, signal) {
  document.querySelector("#offer").value = JSON.stringify({offer, token});
  const join = document.querySelector("#join");
  join.disabled = false;
  let abort;
  try {
    return await timeout(new Promise((resolve, reject) => {
      abort = () => reject(signal.reason);
      signal?.addEventListener("abort", abort, {once: true});
      join.onclick = () => {
        try {
          resolve(JSON.parse(document.querySelector("#answer").value));
        } catch (error) {
          reject(error);
        }
      };
    }), "paste signaling answer", 90000);
  } finally {
    signal?.removeEventListener("abort", abort);
    join.onclick = null;
    join.disabled = true;
    document.querySelector("#answer").value = "";
    document.querySelector("#offer").value = "";
  }
}

async function browserInventory() {
  let adapter;
  let webgpuError;
  try {
    if (navigator.gpu) adapter = await timeout(navigator.gpu.requestAdapter(), "WebGPU adapter", 3000);
  } catch (error) {
    webgpuError = error.name;
  }
  return {
    browser: navigator.userAgent,
    secureContext: isSecureContext,
    microphoneAPI: !!navigator.mediaDevices?.getUserMedia,
    webRTC: typeof RTCPeerConnection !== "undefined",
    serviceWorker: !!navigator.serviceWorker,
    webgpuAdapter: !!adapter,
    webgpuFeatures: adapter ? [...adapter.features].sort() : [],
    webgpuError
  };
}

if (document.querySelector("#start")) {
  let sequence = Number(sessionStorage.getItem("hydra-diagnostic-sequence")) || 1;
  let attempt;
  const start = document.querySelector("#start");
  const stop = document.querySelector("#stop");
  const result = document.querySelector("#result");
  let cached = false;
  cacheFrontend().then(value => { cached = value; }).catch(() => {});
  start.onclick = async () => {
    start.disabled = true;
    stop.disabled = false;
    attempt = new AbortController();
    const code = document.querySelector("#code");
    result.textContent = "Creating offer. Paste it into the receiver, then paste its answer here.";
    try {
      const probe = await probeRoom("hydra-feasibility", code.value,
        document.querySelector("#mic").checked, sequence, 0, copyExchange, attempt.signal);
      sequence += 31;
      sessionStorage.setItem("hydra-diagnostic-sequence", String(sequence));
      stop.disabled = false;
      window.labChannel.onclose = () => {
        stopPeer();
        stop.disabled = true;
        start.disabled = false;
        result.textContent += "\nConnection closed. Create a new offer to reconnect.";
      };
      for (const track of window.labMedia?.getTracks() || []) {
        for (const event of ["mute", "unmute", "ended"]) {
          track.addEventListener(event, () => { result.textContent += "\nMicrophone: " + event; });
        }
      }
      delete probe.id;
      result.textContent = JSON.stringify({...await browserInventory(), cached, ...probe}, null, 2);
    } catch (error) {
      result.textContent = error.message || String(error);
      start.disabled = false;
      stop.disabled = true;
      code.value = "";
    }
  };
  stop.onclick = () => {
    attempt?.abort();
    window.labChannel?.close();
    stopPeer();
    stop.disabled = true;
  };
  window.addEventListener("pagehide", () => {
    attempt?.abort();
    stopPeer();
  });
}
