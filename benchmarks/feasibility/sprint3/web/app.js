const element = id => document.getElementById(id);
let token = sessionStorage.getItem("hydra-device");
let state;
let socket, timer, mic, context;
let audioLifecycle = 0;

async function request(path, options = {}) {
  const response = await fetch(path, {...options, headers: {...options.headers, Authorization: "Bearer " + token}});
  if (!response.ok) throw Error("Room request " + response.status);
  return response;
}
async function refresh() {
  state = await (await request("/api/status")).json();
  element("status").textContent = state.room + " · " + state.peers.length + " peers · " + state.notes + " notes";
  window.labStatus = state;
  const previous = element("target").value;
  element("target").replaceChildren(...state.peers.map((peer, i) => new Option("Peer " + (i + 1), peer)));
  if (state.peers.includes(previous)) element("target").value = previous;
  element("audio").textContent = state.audio.map(row => row.frames + " frames, " + row.nonzero + " nonzero").join(" · ");
  element("files").replaceChildren(...state.files.map(file => {
    const row = document.createElement("li");
    const save = document.createElement("button");
    save.textContent = "Download " + file.name;
    save.dataset.digest = file.digest;
    save.onclick = handle(async () => {
      const value = await request("/api/file/" + file.digest);
      const data = await value.blob();
      const sum = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", await data.arrayBuffer())),
                             b => b.toString(16).padStart(2, "0")).join("");
      if (sum !== file.digest) throw Error("File verification failed");
      window.labDownload = {digest: sum, size: data.size};
      const href = URL.createObjectURL(data);
      const a = document.createElement("a");
      a.href = href; a.download = "hydra-shared.bin"; a.click();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
    });
    const del = document.createElement("button");
    del.textContent = "Delete";
    del.onclick = handle(async () => {
      await request("/api/file/" + file.digest, {method: "DELETE"});
      await refresh();
    });
    row.append(save, del);
    return row;
  }));
}
function handle(fn) {
  return async event => {
    event?.preventDefault();
    try { await fn(); }
    catch (error) { element("status").textContent = error.message; }
  };
}
element("join").onsubmit = handle(async () => {
  const reply = await fetch("/api/join", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({code: element("code").value, grant: element("grant").value})});
  if (!reply.ok) throw Error("Join denied");
  ({token} = await reply.json());
  element("grant").value = "";
  sessionStorage.setItem("hydra-device", token);
  await refresh();
});
element("refresh").onclick = handle(refresh);
element("share").onclick = handle(async () => {
  const file = element("file").files[0];
  if (!file) throw Error("Choose a file");
  window.labUpload = await (await request("/api/file?name=" + encodeURIComponent(file.name),
    {method: "PUT", body: file})).json();
  await refresh();
});
element("save").onclick = handle(async () => {
  await request("/api/state", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({generation: state.generation, note: element("note").value})});
  await refresh();
});
function stop() {
  audioLifecycle++;
  clearInterval(timer);
  socket?.close(); socket = null;
  mic?.getTracks().forEach(track => track.stop());
  mic = null;
  context?.close(); context = null;
}
async function audio(useMic) {
  stop();
  const attempt = audioLifecycle;
  const conn = new WebSocket(location.origin.replace(/^http/, "ws") + "/api/audio");
  socket = conn;
  try {
    await new Promise((resolve, reject) => {
      conn.onclose = () => {
        if (socket === conn) {
          stop();
          element("audio").textContent = "Audio disconnected.";
        }
        reject(Error("Audio closed"));
      };
      conn.onopen = () => conn.send(JSON.stringify({token, target: element("target").value,
        source: Array.from(crypto.getRandomValues(new Uint8Array(12)), n => n.toString(16).padStart(2, "0")).join("")}));
      conn.onmessage = event => event.data === "ready" && resolve();
    });
    let count = 0, seq = 0;
    function frame(samples, rate) {
      if (conn.readyState !== WebSocket.OPEN) return;
      const buffer = new ArrayBuffer(26 + samples.length * 2);
      const view = new DataView(buffer);
      view.setUint32(0, seq++, true);
      view.setBigUint64(4, BigInt(count), true);
      view.setBigUint64(12, BigInt(Math.round(performance.now() * 1000)), true);
      view.setUint32(20, rate, true); view.setUint16(24, 1, true);
      count += samples.length;
      for (let i = 0; i < samples.length; i++) view.setInt16(26 + 2 * i, samples[i], true);
      if (conn.bufferedAmount < 16384) conn.send(buffer);
    }
    if (!useMic) {
      const tone = Int16Array.from({length: 960}, (_, i) => Math.round(5000 * Math.sin(i / 10)));
      timer = setInterval(() => frame(tone, 48000), 20);
      return;
    }
    const stream = await navigator.mediaDevices.getUserMedia({audio: {
      echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1
    }});
    if (attempt !== audioLifecycle) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    mic = stream;
    context = new AudioContext();
    await context.audioWorklet.addModule("/pcm.js");
    const worklet = new AudioWorkletNode(context, "mono-pcm");
    const silent = context.createGain();
    silent.gain.value = 0;
    context.createMediaStreamSource(stream).connect(worklet).connect(silent).connect(context.destination);
    worklet.port.onmessage = event => frame(event.data, context.sampleRate);
    await context.resume();
  } catch (error) {
    if (attempt === audioLifecycle) stop();
    throw error;
  }
}
element("signal").onclick = handle(() => audio(false));
element("mic").onclick = handle(() => audio(true));
element("stop").onclick = stop;
addEventListener("pagehide", stop);
if (navigator.serviceWorker) navigator.serviceWorker.register("/sw.js").catch(() => {});
if (token) handle(refresh)();
