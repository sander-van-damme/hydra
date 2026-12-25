"""Public live-transcription integration probe using the SDK WebSocket contract."""
from collections import Counter
import asyncio
import json
import re
import subprocess
import time
from urllib.parse import urlencode
import wave

from aiohttp import ClientError, WSMsgType
from lab import json_at, wait

REFERENCE = ("And so my fellow Americans ask not what your country can do for you "
             "ask what you can do for your country")
WORD = re.compile(r"[a-z]+")


def score(text):
    expected = WORD.findall(REFERENCE.lower())
    words = WORD.findall(text.lower())
    row = list(range(len(words) + 1))
    for i, wanted in enumerate(expected, 1):
        next_row = [i]
        for j, actual in enumerate(words, 1):
            next_row.append(min(next_row[-1] + 1, row[j] + 1, row[j-1] + (wanted != actual)))
        row = next_row
    return {"word_errors": row[-1], "reference_words": len(expected), "output_words": len(words)}


async def live(client, node, model, fixture):
    with wave.open(str(fixture), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("Expected fixture mono PCM16")
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    started, events = time.monotonic(), Counter()
    url = node.openai.replace("http:", "ws:") + "/v1/realtime?" + urlencode({
        "intent": "transcription", "model": model})
    phases = {}
    async with client.ws_connect(url, max_msg_size=65536) as ws:
        await ws.send_json({"type": "session.update", "session": {"type": "transcription", "audio": {
            "input": {"format": {"type": "audio/pcm", "rate": rate},
                      "transcription": {"language": "en", "step_ms": 1000, "tentative": True},
                      "turn_detection": None}}}})

        async def receive():
            while True:
                message = await ws.receive(timeout=20)
                if message.type != WSMsgType.TEXT:
                    raise RuntimeError("Live WebSocket closed before final event")
                body = json.loads(message.data)
                kind = body.get("type", "unknown")
                events[kind] += 1
                if kind == "error":
                    category = body.get("error", {}).get("code") or body.get("error", {}).get("type")
                    raise RuntimeError(f"Mesh realtime emitted an error ({category})")
                if kind.startswith("conversation.item.input_audio_transcription."):
                    phases.setdefault(kind.rsplit(".", 1)[-1], time.monotonic() - started)
                if kind.endswith("input_audio_transcription.completed"):
                    return score(body.get("transcript", ""))

        reading = asyncio.create_task(receive())
        try:
            for offset in range(0, len(frames), rate // 25 * 2):
                if reading.done():
                    await reading
                await ws.send_bytes(frames[offset:offset + rate // 25 * 2])
                await asyncio.sleep(.035)
            committed = time.monotonic()
            await ws.send_json({"type": "input_audio_buffer.commit"})
            quality = await asyncio.wait_for(reading, 20)
        finally:
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)
    return {"audio_bytes": len(frames), "rate": rate, "events": dict(events), "first_events_seconds": phases,
            "seconds_after_commit": time.monotonic() - committed, "seconds": time.monotonic() - started, **quality}


async def speech_experiment(lab):
    a, b = lab.nodes[:2]
    result = {}
    if lab.options.skippy_speech:
        result["standalone_skippy_realtime"] = await standalone_skippy(lab)
    for label, node in (("local", a), ("remote_peer", b)):
        try:
            async def find():
                return (await json_at(lab.client, node.openai + "/v1/models")).get("data")
            advertised = await wait(find, 30)
            result[label] = await live(lab.client, node, advertised[0]["id"], lab.options.audio_fixture)
            result[label]["status"] = "PASS" if result[label]["output_words"] else "FAIL"
        except (ClientError, OSError, RuntimeError, TimeoutError, ValueError) as exc:
            result[label] = {"status": "FAIL", "error": type(exc).__name__}
            if isinstance(exc, RuntimeError):
                result[label]["detail"] = str(exc)[:160]
    if lab.options.whisper_cli:
        start = time.monotonic()
        result["standalone"] = await asyncio.to_thread(direct_whisper, lab)
        result["standalone"]["seconds"] = time.monotonic() - start
    return result


async def standalone_skippy(lab):
    log = lab.work / "skippy-speech.log"
    with log.open("wb") as file:
        process = await asyncio.create_subprocess_exec(
            str(lab.options.skippy_speech), "serve", "--model-path", str(lab.options.speech),
            "--model-id", "hydra-whisper", "--runtime-selection", "cpu", "--speech-device", "cpu",
            "--bind-addr", "127.0.0.1:19639", "--kv-cache-disk", "off",
            stdout=file, stderr=file)
    try:
        from types import SimpleNamespace
        node = SimpleNamespace(openai="http://127.0.0.1:19639")
        await wait(lambda: json_at(lab.client, node.openai + "/v1/models"), 15)
        row = await live(lab.client, node, "hydra-whisper", lab.options.audio_fixture)
        return {**row, "status": "PASS" if row["output_words"] else "FAIL"}
    except (ClientError, OSError, RuntimeError, TimeoutError, ValueError) as exc:
        return {"status": "FAIL", "error": type(exc).__name__}
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 4)
            except TimeoutError:
                process.kill()
                await process.wait()


def direct_whisper(lab):
    output = subprocess.run([str(lab.options.whisper_cli), "-m", str(lab.options.speech), "-f",
                             str(lab.options.audio_fixture), "-l", "en", "-t", "2", "-nt"],
                            capture_output=True, text=True, timeout=30)
    return {"status": "PASS" if output.returncode == 0 else "FAIL", **score(output.stdout)}
