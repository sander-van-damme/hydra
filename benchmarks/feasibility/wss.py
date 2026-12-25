"""Alternative encrypted browser-to-native PCM path using a test-profile CA."""
import argparse
import asyncio
import hmac
import ipaddress
import os
import secrets
import ssl
import struct
import subprocess
import time
from pathlib import Path
import sys

from aiohttp import ClientSession, WSServerHandshakeError, web
from playwright.async_api import async_playwright

from common import emit, percentiles, sha256, utc, verify_public_fixture

HERE = Path(__file__).parent
ORIGIN = "https://127.0.0.1:19091"
ROOM = "hydra-feasibility"


def tls_config(work):
    work.mkdir(mode=0o700)
    trust = work / "xdg" / "pki" / "nssdb"
    trust.mkdir(parents=True, mode=0o700)
    server_ext = work / "server.ext"
    server_ext.write_text("subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n")
    for args in (
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=Hydra feasibility test CA", "-keyout", "ca.key", "-out", "ca.pem",
         "-addext", "basicConstraints=critical,CA:TRUE"],
        ["openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=127.0.0.1",
         "-keyout", "server.key", "-out", "server.csr"],
        ["openssl", "x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
         "-CAcreateserial", "-out", "server.pem", "-days", "1", "-extfile", "server.ext"],
        ["certutil", "-N", "-d", f"sql:{trust}", "--empty-password"],
        ["certutil", "-A", "-d", f"sql:{trust}", "-n", "Hydra feasibility CA", "-t", "C,,",
         "-i", "ca.pem"],
    ):
        subprocess.run(args, cwd=work, capture_output=True, check=True, timeout=30)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(work / "server.pem", work / "server.key")
    return context, work / "xdg"


JS = """
async ([room, token, useMic, start, endpoint]) => {
  const socket = new WebSocket((endpoint || location.origin).replace("https:", "wss:") + "/socket");
  socket.binaryType = "arraybuffer";
  const opened = new Promise((resolve, reject) => {
    socket.onopen = resolve;
    socket.onerror = reject;
  });
  const reply = () => new Promise(resolve => socket.onmessage = event => resolve(event.data));
  await opened;
  const auth = reply();
  socket.send(JSON.stringify({room, token}));
  const status = await auth;
  if (status !== "OK") return {auth: status};
  const rtt = [];
  for (let seq = start; seq < start + 20; seq++) {
    const bytes = new ArrayBuffer(16);
    new DataView(bytes).setUint32(0, seq);
    const received = reply();
    const t0 = performance.now();
    socket.send(bytes);
    if (new DataView(await received).getUint32(0) !== seq) throw Error("Wrong echo");
    rtt.push(performance.now() - t0);
  }
  let rate = 0;
  if (useMic) {
    const stream = await navigator.mediaDevices.getUserMedia({audio: {
      echoCancellation: false, autoGainControl: false, noiseSuppression: false
    }});
    const audio = new AudioContext();
    rate = audio.sampleRate;
    const source = audio.createMediaStreamSource(stream);
    await audio.audioWorklet.addModule("/pcm.js");
    const processor = new AudioWorkletNode(audio, "probe-pcm");
    const output = audio.createGain();
    output.gain.value = 0;
    source.connect(processor).connect(output).connect(audio.destination);
    let seq = start + 20;
    processor.port.onmessage = ({data}) => {
      if (socket.bufferedAmount > 8192) return;
      const packet = new ArrayBuffer(4 + data.length * 4);
      new DataView(packet).setUint32(0, seq++);
      new Float32Array(packet, 4).set(data);
      socket.send(packet);
    };
    await audio.resume();
    await new Promise(resolve => setTimeout(resolve, 650));
    stream.getTracks().forEach(track => track.stop());
    await audio.close();
  }
  const done = reply();
  socket.send("end");
  const count = await done;
  await new Promise(resolve => socket.onclose = resolve);
  return {rtt, rate, count: Number(count), secureContext: isSecureContext, interrupted: true};
}
"""


async def run(args, result):
    if args.listen:
        local_networks = tuple(ipaddress.ip_network(net) for net in
                               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
        if not any(ipaddress.ip_address(args.listen) in net for net in local_networks):
            raise ValueError("Manual LAN receiver requires a private IPv4 address")
        if not args.cert or not args.key or args.task_nss:
            raise ValueError("Manual LAN receiver requires a trusted --cert and --key")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(args.cert, args.key)
        host = args.listen
        origin = f"https://{host}:19091"
    else:
        if any(subprocess.check_output(["ip", *flag, "route", "show", "default"]).strip()
               for flag in ([], ["-6"])):
            raise RuntimeError("Run in the offline veth namespace")
        context, trust = tls_config(args.work.resolve())
        host, origin = "127.0.0.1", ORIGIN
    token = secrets.token_urlsafe(32)
    front_origin = "https://127.0.0.1:19092" if args.cross_origin else origin
    rows = result["trials"] = []
    static_hits = 0

    async def socket_handler(request):
        if request.headers.get("Origin") != front_origin:
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(max_msg_size=8192, receive_timeout=5)
        await ws.prepare(request)
        msg = await ws.receive_json(timeout=3)
        if msg.get("room") != ROOM or not hmac.compare_digest(msg.get("token", ""), token):
            await ws.send_str("DENIED")
            await ws.close(code=1008)
            return ws
        tls = request.transport.get_extra_info("ssl_object")
        row = {"tls_version": tls.version(), "frames": 0, "nonzero_frames": 0, "sample_count": 0,
               "gaps": 0, "echo_delay_range_ms": [0, 0] if not rows else [8, 11]}
        await ws.send_str("OK")
        last = None
        async for message in ws:
            if message.type == web.WSMsgType.TEXT and message.data == "end":
                await ws.send_str(str(row["frames"]))
                await ws.close(code=1012)
                rows.append(row)
                return ws
            if message.type != web.WSMsgType.BINARY:
                break
            payload = message.data
            if len(payload) < 4 or len(payload) % 4:
                break
            seq = struct.unpack_from("!I", payload)[0]
            if last is not None:
                row["gaps"] += max(0, seq - last - 1)
            last = seq
            if len(payload) > 16:
                pcm = [item[0] for item in struct.iter_unpack("<f", payload[4:])]
                row["frames"] += 1
                row["sample_count"] += len(pcm)
                row["nonzero_frames"] += int(any(abs(value) > 1e-6 for value in pcm))
            else:
                if rows:
                    await asyncio.sleep((8 + seq % 4) / 1000)
                await ws.send_bytes(payload)
        await ws.close()
        return ws

    async def page_handler(request):
        nonlocal static_hits
        if request.path == "/":
            static_hits += 1
        if args.listen and request.path == "/":
            return web.Response(content_type="text/html", text="""<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hydra LAN diagnostic</title><h1>Hydra LAN diagnostic</h1>
<label>Test credential <input type="password" id="credential"></label>
<button id="start">Test microphone</button><pre id="result"></pre><script src="/lan.js"></script>""")
        return web.FileResponse(HERE / ("pcm.js" if request.path == "/pcm.js" else "rtc.html"))

    async def asset(request):
        nonlocal static_hits
        if request.path == "/rtc.js":
            static_hits += 1
        return web.FileResponse(HERE / request.path.lstrip("/"))

    async def manual_script(_):
        return web.Response(content_type="text/javascript", text="const run = " + JS + """
document.querySelector("#start").onclick = async () => {
    const status = document.querySelector("#result");
    const credential = document.querySelector("#credential");
    try {
        status.textContent = JSON.stringify(await run(["hydra-feasibility", credential.value, true, 1]), null, 2);
    } catch (error) {
        status.textContent = error.message || String(error);
    }
};
""")

    app = web.Application()
    app.router.add_get("/socket", socket_handler)
    frontend = web.Application() if args.cross_origin else app
    if args.listen:
        frontend.router.add_get("/lan.js", manual_script)
    for route in ("/", "/pcm.js", "/rtc.js", "/sw.js"):
        if route == "/rtc.js" or route == "/sw.js":
            frontend.router.add_get(route, asset)
        else:
            frontend.router.add_get(route, page_handler)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    front_runner = web.AppRunner(frontend, access_log=None) if args.cross_origin else None
    temporary_trust = None
    try:
        if args.task_nss:
            database = Path.home() / ".pki" / "nssdb"
            if not (database / "cert9.db").is_file():
                raise RuntimeError("No existing task NSS certificate database")
            nickname = "Hydra ephemeral test " + secrets.token_hex(8)
            temporary_trust = (f"sql:{database}", nickname)
            subprocess.run(["certutil", "-A", "-d", temporary_trust[0], "-n", nickname,
                            "-t", "C,,", "-i", str(args.work.resolve() / "ca.pem")],
                           capture_output=True, check=True, timeout=10)
        await web.TCPSite(runner, host, 19091, ssl_context=context).start()
        if front_runner:
            await front_runner.setup()
            await web.TCPSite(front_runner, host, 19092, ssl_context=context).start()
            client_tls = ssl.create_default_context(cafile=str(args.work / "ca.pem"))
            async with ClientSession() as client:
                try:
                    async with client.ws_connect(origin.replace("https:", "wss:") + "/socket",
                                                 ssl=client_tls, origin=origin):
                        raise RuntimeError("Unexpected successful WebSocket upgrade from the wrong origin")
                except WSServerHandshakeError as exc:
                    result["unlisted_origin_http"] = exc.status
        if args.listen:
            print(f"Open {origin} on the test LAN. Test credential: {token}", file=sys.stderr, flush=True)
            print(f"Receiver closes after {args.listen_seconds} seconds.", file=sys.stderr, flush=True)
            await asyncio.sleep(args.listen_seconds)
            return any(row["nonzero_frames"] for row in rows)
        async with async_playwright() as pw:
            async with await pw.chromium.launch(executable_path=str(args.chromium),
                    chromium_sandbox=args.chromium_sandbox,
                    env=dict(os.environ, XDG_DATA_HOME=str(trust)), args=[
                        "--use-fake-device-for-media-stream", "--disable-background-networking",
                        f"--use-file-for-fake-audio-capture={args.wav.resolve()}"]) as browser:
                browser_context = await browser.new_context(permissions=["microphone"])
                page = await browser_context.new_page()
                await page.goto(front_origin)
                result["browser_version"] = browser.version
                result["cached_assets"] = await page.evaluate("cacheFrontend()")
                await page.wait_for_function("() => !!navigator.serviceWorker.controller")
                before = static_hits
                await page.reload()
                result["cache_reload_without_static_fetch"] = static_hits == before
                result["unauthenticated"] = await page.evaluate(JS, [ROOM, "invalid", False, 0, origin])
                for i in range(2):
                    if i == 1 and front_runner:
                        await front_runner.cleanup()
                        front_runner = None
                        await page.reload()
                        result["cached_reload_with_origin_stopped"] = await page.evaluate(
                            'fetch("/offline-probe", {cache: "no-store"}).then(() => false, () => true)')
                    started = time.monotonic()
                    trial = await page.evaluate(JS, [ROOM, token, True, 1 + i * 500, origin])
                    trial["rtt_ms"] = percentiles(trial.pop("rtt"))
                    rows[i].update(trial, elapsed_seconds=time.monotonic() - started)
    finally:
        if front_runner:
            await front_runner.cleanup()
        await runner.cleanup()
        if temporary_trust:
            database, nickname = temporary_trust
            subprocess.run(["certutil", "-D", "-d", database, "-n", nickname],
                           capture_output=True, check=True, timeout=10)
            result["temporary_nss_trust_removed"] = True
        if not args.listen:
            for filename in ("ca.key", "server.key", "server.csr"):
                (args.work / filename).unlink(missing_ok=True)
    return (result["unauthenticated"].get("auth") == "DENIED"
            and (not args.cross_origin or (result.get("unlisted_origin_http") == 403
                                           and result.get("cached_reload_with_origin_stopped")))
            and result["cache_reload_without_static_fetch"] and len(rows) == 2 and all(
        r["secureContext"] and r["nonzero_frames"] > 0 and r["interrupted"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", default=Path("/usr/bin/chromium"), type=Path)
    parser.add_argument("--chromium-sandbox", action="store_true")
    parser.add_argument("--cross-origin", action="store_true",
                        help="Use a separate HTTPS frontend and explicitly allow its Origin at WSS ingress")
    parser.add_argument("--task-nss", action="store_true",
                        help="Temporarily trust this run's test CA in the dedicated task user's NSS store")
    parser.add_argument("--wav", type=Path)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--listen", help="Manual diagnostic on a dedicated RFC1918 LAN interface")
    parser.add_argument("--listen-seconds", type=int, default=180)
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    args = parser.parse_args()
    if args.listen and args.cross_origin:
        parser.error("--cross-origin is for the isolated automation")
    if not args.listen and (not args.wav or not args.work):
        parser.error("Automated run requires --wav and --work.")
    if not args.listen:
        verify_public_fixture("jfk", args.wav)
    if not 1 <= args.listen_seconds <= 900:
        parser.error("Use a manual listen duration between 1 and 900 seconds.")
    result = {"id": "browser-native-wss", "started_at": utc(), "evidence": "virtual-peers",
              "workload": "Browser fixture PCM over WebSocket TLS, rejection and reconnect",
              "audio_sha256": sha256(args.wav) if args.wav else None,
              "cross_origin": args.cross_origin,
              "topology": "manual dedicated LAN" if args.listen else "one offline veth namespace"}
    if args.listen:
        result.update(evidence="physical-device-when-executed", workload="manual consented microphone test")
    try:
        deadline = args.listen_seconds + 20 if args.listen else 45
        result["status"] = "PASS" if asyncio.run(asyncio.wait_for(run(args, result), deadline)) else "FAIL"
    except Exception as exc:
        result.update(status="FAIL", error_category=type(exc).__name__,
                      detail=(str(exc).splitlines() or ["Deadline exceeded"])[0])
    emit(dict(result, finished_at=utc()))
    raise SystemExit(result["status"] != "PASS")
