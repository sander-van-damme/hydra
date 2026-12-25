"""Static HTTPS browser to native WebRTC using locally copied signaling."""
import argparse
import asyncio
from contextlib import AsyncExitStack
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from aiohttp import web
from playwright.async_api import async_playwright

from common import emit, percentiles, utc, verify_public_fixture
from network import Receiver
from wss import tls_config

ORIGIN = "https://127.0.0.1:19091"
ROOM = "hydra-feasibility"


async def manual():
    receiver = Receiver()
    print("Receiver code (keep local):", receiver.credential, file=sys.stderr)
    print("Paste one offer per line. Blank line or EOF exits.", file=sys.stderr, flush=True)
    while True:
        line = await asyncio.to_thread(sys.stdin.readline, 131073)
        if not line.strip():
            return
        try:
            if len(line) > 131072:
                raise ValueError("Offer exceeds the diagnostic size limit")
            data = json.loads(line)
            answer = await receiver.admit(data["offer"], "Bearer " + data["token"])
        except (KeyError, TypeError, ValueError, web.HTTPException) as exc:
            print("Offer rejected:", type(exc).__name__, file=sys.stderr, flush=True)
            continue
        emit(answer)
        print("Copy the answer to the browser. Audio reception is counted for 15 seconds.",
              file=sys.stderr, flush=True)
        started = time.monotonic()
        await asyncio.sleep(15)
        row = await receiver.close(answer["id"])
        emit({"elapsed_seconds": time.monotonic() - started, **row})


async def automate(args, result):
    if any(subprocess.check_output(["ip", *flag, "route", "show", "default"]).strip()
           for flag in ([], ["-6"])):
        raise RuntimeError("Run automation in the isolated veth namespace")
    context, trust = tls_config(args.work)
    receiver = Receiver()
    app = web.Application()
    for path in ("/", "/rtc.js", "/sw.js", "/pcm.js"):
        app.router.add_get(path, receiver.static)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    trust_entry = None
    try:
        try:
            await receiver.admit({}, "Bearer invalid")
        except web.HTTPUnauthorized:
            result["unauthorized_offer_http"] = 401
        site = web.TCPSite(runner, "127.0.0.1", 19091, ssl_context=context)
        await site.start()
        async with async_playwright() as pw, AsyncExitStack() as stack:
            if args.firefox:
                profile = args.work / "firefox-profile"
                profile.mkdir()
                for flags in (["-N", "--empty-password"], ["-A", "-n", "Hydra test CA", "-t", "C,,",
                               "-i", str(args.work / "ca.pem")]):
                    subprocess.run(["certutil", "-d", f"sql:{profile}", *flags],
                                   check=True, capture_output=True, timeout=15)
                session = await pw.firefox.launch_persistent_context(profile, firefox_user_prefs={
                    "media.navigator.streams.fake": True,
                    "media.peerconnection.ice.default_address_only": False,
                })
            else:
                if args.task_nss:
                    database = Path.home() / ".pki" / "nssdb"
                    if not (database / "cert9.db").is_file():
                        raise RuntimeError("The task NSS database does not exist")
                    nickname = "Hydra isolated lab " + secrets.token_hex(8)
                    subprocess.run(["certutil", "-A", "-d", f"sql:{database}", "-n", nickname,
                                    "-t", "C,,", "-i", str(args.work / "ca.pem")],
                                   check=True, capture_output=True, timeout=15)
                    trust_entry = (database, nickname)
                browser = await pw.chromium.launch(executable_path=str(args.chromium),
                    chromium_sandbox=True, env=dict(os.environ, XDG_DATA_HOME=str(trust)), args=[
                        "--use-fake-device-for-media-stream", "--disable-background-networking",
                        f"--use-file-for-fake-audio-capture={args.wav.resolve()}"])
                stack.push_async_callback(browser.close)
                session = await browser.new_context(permissions=["microphone"])
            stack.push_async_callback(session.close)
            result["browser_version"] = session.browser.version if session.browser else None
            page = await session.new_page()
            result["console"] = []
            page.on("console", lambda msg: result["console"].append(msg.text)
                    if msg.text.startswith(("Offer host candidates:", "Answer host candidates:", "ICE ")) else None)
            result["phase"] = "load HTTPS"
            await page.goto(ORIGIN, wait_until="domcontentloaded", timeout=15000)
            result["phase"] = "inspect browser"
            result["capabilities"] = await page.evaluate("browserInventory()")
            result["phase"] = "cache assets"
            result["cached_assets"] = await page.evaluate("cacheFrontend()")
            await page.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=10000)
            await runner.cleanup()
            result["phase"] = "offline reload"
            await page.reload(wait_until="domcontentloaded", timeout=15000)
            result["cached_reload_with_origin_stopped"] = await page.evaluate(
                'fetch("/offline-probe", {cache: "no-store"}).then(() => false, () => true)')

            async def exchange(source, offer, token):
                return await receiver.admit(offer, "Bearer " + token)

            await page.expose_binding("copyToNative", exchange)
            trials = result["browser_trials"] = []
            for i in range(2):
                result["phase"] = "media and data join" if not args.data_only else "data-only join"
                started = time.monotonic()
                row = await page.evaluate(
                    "([room, token, mic, seq, delay]) => probeRoom(room, token, mic, seq, delay, copyToNative)",
                    [ROOM, receiver.credential, not args.data_only, 1 + i * 31, 8 * i])
                row["elapsed_including_join_s"] = time.monotonic() - started
                row["rtt_ms"] = percentiles(row.pop("rtts"))
                trials.append(row)
                row["received"] = await receiver.close(row.pop("id"))
                await page.wait_for_function("() => ['closed','closing'].includes(labChannel.readyState)")
                row["interruption_observed"] = True
                await page.evaluate("stopPeer()")
        return (result.get("unauthorized_offer_http") == 401 and result["cached_assets"]
                and result["cached_reload_with_origin_stopped"] and all(
                    t["secureContext"] and t["remoteCandidate"] == "host" and t["dtlsState"] == "connected"
                    and t["received"]["duplicates"] == 1 and t["received"]["gaps"] == 0
                    and (args.data_only or t["received"]["audio_nonzero_frames"] > 0) for t in trials))
    finally:
        for identifier in list(receiver.peers):
            await receiver.close(identifier)
        await runner.cleanup()
        for filename in ("ca.key", "server.key", "server.csr"):
            (args.work / filename).unlink(missing_ok=True)
        if trust_entry:
            database, nickname = trust_entry
            subprocess.run(["certutil", "-D", "-d", f"sql:{database}", "-n", nickname],
                           check=True, capture_output=True, timeout=15)
            result["temporary_nss_trust_removed"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manual", action="store_true", help="Read offers via local stdin. Use only a trusted LAN.")
    parser.add_argument("--chromium", type=Path, default=Path("/usr/bin/chromium"))
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--data-only", action="store_true", help="Diagnose transport without microphone access")
    parser.add_argument("--task-nss", action="store_true",
                        help="Temporarily use the existing task NSS database for Chromium; removed in cleanup")
    parser.add_argument("--wav", type=Path)
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    if args.manual:
        asyncio.run(manual())
        return 0
    if not (args.work and args.wav):
        parser.error("Automation requires --work and --wav")
    args.work = args.work.resolve()
    verify_public_fixture("jfk", args.wav)
    logging.getLogger("aioice").setLevel(logging.WARNING)
    result = {"id": "browser-native-copy-rtc", "started_at": utc(),
              "workload": "static HTTPS, copy-signaled direct WebRTC after stopping the origin, fake microphone",
              "evidence": "automated Linux browser with one isolated network namespace",
              "browser": "firefox" if args.firefox else "chromium"}
    try:
        result["status"] = "PASS" if asyncio.run(asyncio.wait_for(automate(args, result), 90)) else "FAIL"
    except Exception as exc:
        result.update(status="FAIL", error_category=type(exc).__name__,
                      detail=(str(exc).splitlines() or ["Deadline exceeded"])[0])
    emit(dict(result, finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
