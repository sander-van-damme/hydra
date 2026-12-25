"""Run real Playwright UIs through the same Mesh plugin room."""
import asyncio
from contextlib import AsyncExitStack
import hashlib
import os
from pathlib import Path
import secrets
import subprocess

from playwright.async_api import async_playwright, Error

from lab import wait


async def join(page, node, lab, label):
    await page.goto(node.base, timeout=10000)
    await page.locator("#code").fill(lab.code)
    await page.locator("#grant").fill(lab.devices[label])
    await page.locator("#join button").click()
    await page.wait_for_function("() => window.labStatus?.room", timeout=10000)


async def select_receiver(page, node):
    await page.locator("#refresh").click()
    peer = (await node.status())["local"]
    await page.locator("#target").select_option(peer)


async def download(page, digest):
    await page.locator("#refresh").click()
    await page.locator(f'button[data-digest="{digest}"]').click(timeout=10000)
    await page.wait_for_function("digest => window.labDownload?.digest === digest", arg=digest, timeout=20000)
    return await page.evaluate("window.labDownload.size")


def firefox_test_profile(lab, profile, nickname):
    profile.mkdir()
    ca = lab.work / "tls" / "ca.pem"
    for opts in (["-N", "--empty-password"], ["-A", "-n", nickname, "-t", "C,,", "-i", str(ca)]):
        subprocess.run(["certutil", "-d", "sql:" + str(profile), *opts],
                       capture_output=True, check=True, timeout=10)


async def test(lab, engine, result):
    a, b, c = lab.nodes[:3]
    database = None
    nickname = "Hydra sprint 3 fixture " + secrets.token_hex(5)
    ca = lab.work / "tls" / "ca.pem"
    try:
        async with async_playwright() as pw, AsyncExitStack() as stack:
            if engine in ("chromium", "edge"):
                if lab.options.tls:
                    database = "sql:" + str(Path.home() / ".pki/nssdb")
                    subprocess.run(["certutil", "-A", "-d", database, "-n", nickname, "-t", "C,,",
                                    "-i", str(ca)], capture_output=True, check=True, timeout=10)
                args = ["--use-fake-device-for-media-stream"]
                public = (lab.options.audio_fixture or (lab.work.parents[0] / "audio/jfk.wav"))
                if public.is_file():
                    args.append("--use-file-for-fake-audio-capture=" + str(public.resolve()))
                options = {"args": args, "chromium_sandbox": True}
                if engine == "edge":
                    options["channel"] = "msedge"
                elif lab.options.chromium:
                    options["executable_path"] = lab.options.chromium
                browser = await pw.chromium.launch(**options)
                stack.push_async_callback(browser.close)
                sessions = [(await browser.new_context(permissions=["microphone"])) for _ in range(2)]
            elif engine == "firefox" and lab.options.tls:
                sessions = []
                for i in range(2):
                    profile = lab.work / f"ff-{i}"
                    firefox_test_profile(lab, profile, nickname)
                    session = await pw.firefox.launch_persistent_context(profile, firefox_user_prefs={
                        "media.navigator.streams.fake": True
                    })
                    sessions.append(session)
                    stack.push_async_callback(session.close)
            else:
                if lab.options.tls:
                    raise RuntimeError("This engine needs a separately trusted OS test certificate")
                browser = await getattr(pw, engine).launch()
                stack.push_async_callback(browser.close)
                sessions = [await browser.new_context() for _ in range(2)]
            result["phase"] = "join"
            first, second = [await session.new_page() for session in sessions]
            result["version"] = await first.evaluate("navigator.userAgent")
            await join(first, a, lab, "browser-a")
            await join(second, b, lab, "browser-b")
            result["secure_context"] = await first.evaluate("isSecureContext")
            result["phase"] = "browser file and mixed audio"
            payload = b"hydra browser fixture " * 2048
            expected = hashlib.sha256(payload).hexdigest()
            await first.locator("#file").set_input_files({
                "name": "fixture.bin", "mimeType": "application/octet-stream", "buffer": payload})
            receiver = c
            await select_receiver(first, receiver)
            await select_receiver(second, receiver)
            before = len((await c.status())["audio"])
            for page in (first, second):
                await page.locator("#signal").click()
            await first.locator("#share").click()
            await first.wait_for_function("() => window.labUpload", timeout=10000)
            await wait(lambda: lab.file_visible(c, expected))
            result["browser_to_native_bytes"] = await lab.downloaded(c, expected)
            await wait(lambda: lab.file_visible(b, expected))
            result["browser_to_browser_bytes"] = await download(second, expected)
            native = await lab.upload(c, b"hydra native payload " * 2048)
            await wait(lambda: lab.file_visible(a, native["digest"]))
            result["native_to_browser_bytes"] = await download(first, native["digest"])
            async def audio_present():
                rows = (await c.status())["audio"][before:]
                return rows if len(rows) >= 2 and all(r["nonzero"] >= 3 for r in rows) else None
            result["browser_signal_receiver"] = await wait(audio_present, 12)
            for page in (first, second):
                await page.locator("#stop").click()
            if engine in ("chromium", "edge"):
                result["phase"] = "capture"
                before = len((await c.status())["audio"])
                await first.locator("#mic").click()
                async def mic_present():
                    rows = (await c.status())["audio"][before:]
                    return rows[0] if rows and rows[0]["nonzero"] >= 3 else None
                try:
                    result["browser_microphone_api"] = await wait(mic_present, 12)
                except TimeoutError:
                    result["browser_microphone_api"] = "no nonzero audio before deadline"
                await first.locator("#stop").click()
            result["phase"] = "note and cache"
            original = (await c.status())["notes"]
            await first.locator("#note").fill("authored browser test note")
            await first.locator("#save").click()
            async def note():
                return (await c.status())["notes"] > original
            result["note_arrived"] = await wait(note, 12)
            try:
                await first.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=12000)
                await sessions[0].set_offline(True)
                await first.reload(wait_until="domcontentloaded", timeout=10000)
                result["cached_page_while_offline"] = await first.locator("#join").is_visible()
            except Error as exc:
                result["cache_failure"] = str(exc).splitlines()[0][:150]
            finally:
                await sessions[0].set_offline(False)
            await first.reload(wait_until="domcontentloaded", timeout=10000)
            await first.wait_for_function("() => !!window.labStatus?.room", timeout=10000)
            result["same_gateway_rejoin"] = True
            if lab.options.rotate_gateway:
                await select_receiver(first, c)
                await first.locator("#signal").click()
                await a.stop()
                await lab.wait_peers(lab.nodes[1:])
                await first.wait_for_function(
                    "() => document.querySelector('#audio').textContent.includes('disconnected')", timeout=10000)
                await join(first, b, lab, "browser-a")
                result["alternate_gateway_same_room"] = await first.evaluate(
                    "expected => window.labStatus.room === expected", arg=lab.room)
                result["alternate_gateway_notes"] = await first.evaluate("window.labStatus.notes")
                bootstrap = await wait(b.discovery)
                await a.start(bootstrap)
                await lab.wait_peers(lab.nodes)
            return True
    finally:
        if database:
            subprocess.run(["certutil", "-D", "-d", database, "-n", nickname],
                           capture_output=True, check=True, timeout=10)


async def browsers(lab):
    reports = []
    for engine in lab.options.browser:
        row = {"engine": engine, "mode": "Playwright headless"}
        try:
            row["status"] = ("PASS" if row.get("cached_page_while_offline") else "PARTIAL"
                             ) if await test(lab, engine, row) else "FAIL"
        except (Error, RuntimeError, OSError, TimeoutError, subprocess.SubprocessError) as exc:
            detail = str(exc).splitlines()
            row.update(status="FAIL", error_category=type(exc).__name__,
                       detail=detail[0][:150] if detail else "deadline")
        reports.append(row)
    return reports


async def concurrent_browsers(lab):
    a, b, receiver = lab.nodes[:3]
    nickname = "Hydra concurrent fixture " + secrets.token_hex(5)
    database = "sql:" + str(Path.home() / ".pki/nssdb")
    ca = lab.work / "tls" / "ca.pem"
    profile = lab.work / "ff-concurrent"
    firefox_test_profile(lab, profile, nickname)
    subprocess.run(["certutil", "-A", "-d", database, "-n", nickname, "-t", "C,,", "-i", str(ca)],
                   capture_output=True, check=True, timeout=10)
    try:
        async with async_playwright() as pw, AsyncExitStack() as stack:
            chromium = await pw.chromium.launch(executable_path=lab.options.chromium, chromium_sandbox=True)
            stack.push_async_callback(chromium.close)
            firefox = await pw.firefox.launch_persistent_context(profile)
            stack.push_async_callback(firefox.close)
            first, second = await asyncio.gather(chromium.new_page(), firefox.new_page())
            await asyncio.gather(join(first, a, lab, "browser-a"), join(second, b, lab, "browser-b"))
            await asyncio.gather(select_receiver(first, receiver), select_receiver(second, receiver))
            before = len((await receiver.status())["audio"])
            await asyncio.gather(first.locator("#signal").click(), second.locator("#signal").click(),
                                 lab.audio(b, receiver, 2))
            rows = (await receiver.status())["audio"][before:]
            await asyncio.gather(first.locator("#stop").click(), second.locator("#stop").click())
            if len(rows) != 3 or any(row["nonzero"] < 10 for row in rows):
                raise RuntimeError("Both browsers and the native node must deliver nonzero PCM")
            return {"status": "PASS", "sources": ["chromium", "firefox", "native"], "receiver": rows}
    finally:
        subprocess.run(["certutil", "-D", "-d", database, "-n", nickname],
                       capture_output=True, check=True, timeout=10)
