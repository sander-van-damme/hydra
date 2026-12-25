"""Authenticated local WebRTC diagnostic with Chromium and native aiortc peers."""
import argparse
import asyncio
import hmac
import logging
import secrets
import struct
import subprocess
import time
from pathlib import Path

from aiohttp import ClientSession, web
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError
from playwright.async_api import async_playwright

from common import emit, percentiles, rss_kib, sha256, utc, verify_public_fixture

HERE = Path(__file__).parent
ORIGIN = "http://127.0.0.1:19090"
ROOM = "hydra-feasibility"


class Receiver:
    def __init__(self):
        self.credential = secrets.token_urlsafe(32)
        self.peers = {}
        self.highest = {}
        self.static_hits = 0

    async def static(self, request):
        name = {"/": "rtc.html", "/rtc.js": "rtc.js", "/sw.js": "sw.js", "/pcm.js": "pcm.js"}[request.path]
        if name != "sw.js":
            self.static_hits += 1
        return web.FileResponse(HERE / name)

    async def offer(self, request):
        self.authorize(request.headers.get("Authorization", ""))
        return web.json_response(await self.accept(await request.json()))

    def authorize(self, authorization):
        if not hmac.compare_digest(authorization, "Bearer " + self.credential):
            raise web.HTTPUnauthorized()

    async def admit(self, body, authorization):
        self.authorize(authorization)
        return await self.accept(body)

    async def accept(self, body):
        if not isinstance(body, dict) or body.get("type") != "offer" or not isinstance(body.get("sdp"), str):
            raise web.HTTPBadRequest()
        if body.get("room") != ROOM or body.get("peer") not in {"browser", "native"}:
            raise web.HTTPForbidden()
        if len(self.peers) >= 3:
            raise web.HTTPTooManyRequests()
        peer = body["peer"]
        delay_ms = min(max(int(body.get("delayMs", 0)), 0), 30)
        connection = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        identifier = secrets.token_hex(8)
        row = {"audio_frames": 0, "audio_samples_per_channel": 0, "audio_nonzero_frames": 0,
               "audio_timestamp_gaps": 0, "audio_previous_end": None, "bytes_received": 0,
               "duplicates": 0, "gaps": 0, "role_changes": 0, "ack_delay_ms": delay_ms}

        @connection.on("track")
        async def media(track):
            if track.kind != "audio":
                return
            try:
                while True:
                    frame = await track.recv()
                    row["audio_frames"] += 1
                    row["audio_samples_per_channel"] += frame.samples
                    previous = row["audio_previous_end"]
                    if previous is not None and frame.pts != previous:
                        row["audio_timestamp_gaps"] += 1
                    row["audio_previous_end"] = frame.pts + frame.samples
                    row["audio_nonzero_frames"] += int(bool(frame.to_ndarray().any()))
            except MediaStreamError:
                return

        @connection.on("datachannel")
        def handle(channel):
            if channel.label != "hydra-v1":
                channel.close()
                return

            @channel.on("message")
            async def message(data):
                if not isinstance(data, bytes) or not 9 <= len(data) <= 32768:
                    channel.close()
                    return
                seq, _, kind = struct.unpack_from("!IIB", data)
                if kind not in (0, 1):
                    channel.close()
                    return
                highest = self.highest.get(peer, seq - 1)
                row["bytes_received"] += len(data)
                if seq <= highest:
                    row["duplicates"] += 1
                else:
                    row["gaps"] += seq - highest - 1
                    row["role_changes"] += int(kind == 1)
                    self.highest[peer] = seq
                if delay_ms:
                    await asyncio.sleep((delay_ms + seq % 4) / 1000)
                if channel.readyState == "open" and channel.bufferedAmount <= 32768:
                    channel.send(data)

        try:
            await connection.setRemoteDescription(RTCSessionDescription(sdp=body["sdp"], type=body["type"]))
            await connection.setLocalDescription(await connection.createAnswer())
        except Exception:
            await connection.close()
            raise
        self.peers[identifier] = (connection, row)
        return {"id": identifier, "type": connection.localDescription.type,
                "sdp": connection.localDescription.sdp}

    async def close(self, identifier):
        connection, row = self.peers.pop(identifier)
        await connection.close()
        row.pop("audio_previous_end")
        return row


async def native_peer(client, receiver):
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    dc = pc.createDataChannel("hydra-v1")
    opened = asyncio.Event()
    dc.on("open", opened.set)
    try:
        await pc.setLocalDescription(await pc.createOffer())
        async with client.post(ORIGIN + "/offer", headers={"Authorization": "Bearer " + receiver.credential},
                               json={"room": ROOM, "peer": "native", "type": pc.localDescription.type,
                                     "sdp": pc.localDescription.sdp}) as response:
            response.raise_for_status()
            answer = await response.json()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
        try:
            await asyncio.wait_for(opened.wait(), 10)
        except TimeoutError as exc:
            raise TimeoutError(f"Native channel: ICE {pc.iceConnectionState}, "
                               f"connection {pc.connectionState}, SCTP {pc.sctp.state}, "
                               f"channel {dc.readyState}") from exc
        latency = []
        replies = asyncio.Queue()
        dc.on("message", replies.put_nowait)
        for seq in range(1, 21):
            payload = struct.pack("!IIB", seq, 0, 0) + bytes(119)
            start = time.monotonic()
            dc.send(payload)
            if await asyncio.wait_for(replies.get(), 2) != payload:
                raise RuntimeError("Native echo changed bytes")
            latency.append((time.monotonic() - start) * 1000)
        return {"rtt_ms": percentiles(latency), "received": await receiver.close(answer["id"])}
    finally:
        await pc.close()


async def run(args, result):
    if not args.host_network and any(subprocess.check_output(["ip", *flag, "route", "show", "default"]).strip()
           for flag in ([], ["-6"])):
        raise RuntimeError("Run in the documented WAN-isolated namespace")
    receiver = Receiver()
    app = web.Application(client_max_size=128 * 1024)
    for route in ("/", "/rtc.js", "/sw.js", "/pcm.js"):
        app.router.add_get(route, receiver.static)
    app.router.add_post("/offer", receiver.offer)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 19090).start()
        async with ClientSession() as client:
            async with client.post(ORIGIN + "/offer", json={}) as response:
                result["unauthorized_offer_http"] = response.status
            result["native_to_native"] = await native_peer(client, receiver)
        async with async_playwright() as pw:
            if args.firefox:
                launched = await pw.firefox.launch(firefox_user_prefs={
                    "media.navigator.streams.fake": True,
                    "media.peerconnection.ice.default_address_only": False,
                })
            else:
                launched = await pw.chromium.launch(executable_path=str(args.chromium),
                    chromium_sandbox=args.chromium_sandbox, args=[
                    "--use-fake-device-for-media-stream", "--disable-background-networking",
                    f"--use-file-for-fake-audio-capture={args.wav.resolve()}"])
            async with launched as browser:
                result["browser_version"] = browser.version
                context = await browser.new_context(permissions=[] if args.firefox else ["microphone"])
                page = await context.new_page()
                if args.debug_ice:
                    page.on("console", lambda msg: logging.warning("Browser: %s", msg.text))
                await page.goto(ORIGIN)
                result["cached_assets"] = await page.evaluate("cacheFrontend()")
                await page.wait_for_function("() => !!navigator.serviceWorker.controller")
                before = receiver.static_hits
                await page.reload()
                result["cache_reload_without_static_fetch"] = receiver.static_hits == before
                result["browser_trials"] = trials = []
                for i in range(2):
                    started = time.monotonic()
                    trial = await page.evaluate(
                        "([room, token, start, delay]) => probeRoom(room, token, true, start, delay)",
                        [ROOM, receiver.credential, 1 + i * 31, i * 8])
                    trial["elapsed_including_join_s"] = time.monotonic() - started
                    trial["rtt_ms"] = percentiles(trial.pop("rtts"))
                    trials.append(trial)
                    trial["received"] = await receiver.close(trial.pop("id"))
                    await page.wait_for_function("() => ['closed','closing'].includes(labChannel.readyState)")
                    trial["interruption_observed"] = True
                    await page.evaluate("stopPeer()")
    finally:
        for identifier in list(receiver.peers):
            await receiver.close(identifier)
        await runner.cleanup()
    return (result["unauthorized_offer_http"] == 401 and result["cache_reload_without_static_fetch"]
            and all(t["secureContext"] and t["remoteCandidate"] == "host"
                    and t["dtlsState"] == "connected" and t["received"]["duplicates"] == 1
                    and t["received"]["audio_nonzero_frames"] > 0 for t in trials))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", type=Path, default=Path("/usr/bin/chromium"))
    parser.add_argument("--chromium-sandbox", action="store_true")
    parser.add_argument("--debug-ice", action="store_true")
    parser.add_argument("--host-network", action="store_true",
                        help="Diagnostic opt-in for hosts where isolated Chromium gets no candidates")
    parser.add_argument("--firefox", action="store_true", help="Use Playwright Firefox's built-in fake microphone")
    parser.add_argument("--wav", type=Path, required=True, help="Public fake microphone fixture")
    args = parser.parse_args()
    if not args.firefox:
        verify_public_fixture("jfk", args.wav)
    if args.debug_ice:
        logging.getLogger("aioice.ice").setLevel(logging.INFO)
        logging.getLogger("aiortc.rtcdtlstransport").setLevel(logging.DEBUG)
        logging.getLogger("aiortc.rtcsctptransport").setLevel(logging.DEBUG)
        logging.basicConfig(level=logging.WARNING)
    result = {"id": "browser-native-webrtc", "started_at": utc(), "workload":
              "Native echo, browser fake mic, DataChannel, cached offline rejoin",
              "evidence": "virtual-peers", "browser": "firefox" if args.firefox else "chromium",
              "audio_sha256": None if args.firefox else sha256(args.wav),
              "topology": ("host network, local signaling, no STUN/TURN" if args.host_network
                           else "one namespace, veth, host ICE candidates only")}
    try:
        result["status"] = "PASS" if asyncio.run(asyncio.wait_for(run(args, result), 90)) else "FAIL"
    except Exception as exc:
        result.update(status="FAIL", error_category=type(exc).__name__, detail=(str(exc).splitlines() or ["Deadline exceeded"])[0])
    emit(dict(result, peak_rss_python_kib=rss_kib(__import__("os").getpid()), finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
