"""Measure public native Whisper clips while running the held-out note replay."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import wave

from common import Worker, emit, percentiles, sha256, utc, verify_public_fixture
from inference import require_offline


def read_asr(worker, duration):
    wall = time.monotonic() - worker.started
    return {"seconds": wall, "clip_seconds": duration, "real_time_factor": wall / duration,
            "exit_code": worker.process.poll()}


def run(args, result):
    asr_cmd = [str(args.whisper), "-m", str(args.asr_weights), "-f", str(args.wav), "-t", "2", "-l", "en"]
    with wave.open(str(args.wav), "rb") as wav:
        duration = wav.getnframes() / wav.getframerate()
    solo = result["whisper_solo"] = []
    overlap = result["whisper_concurrent"] = []
    for i in range(3):
        with Worker(asr_cmd, args.work / f"solo-{i}.log") as worker:
            worker.process.wait(timeout=45)
            solo.append(read_asr(worker, duration))
    scripts = Path(__file__).parent
    replay_cmd = [sys.executable, str(scripts / "run_replay.py"), f"--{args.engine}", str(args.binary),
                  "--weights", str(args.weights), "--work", str(args.work / "replay"), "--",
                  "--crd3", str(args.crd3), "--tokenizer", str(args.tokenizer), "--profile", "qwen25",
                  "--limit", "24", "--turn-s", "5", "--interval-s", "60", "--reserve", "48",
                  "--request-timeout", "60"]
    with Worker(replay_cmd, args.work / "replay.jsonl") as replay:
        deadline = time.monotonic() + 180
        while replay.process.poll() is None and time.monotonic() < deadline:
            with Worker(asr_cmd, args.work / f"overlap-{len(overlap)}.log") as worker:
                try:
                    worker.process.wait(timeout=min(45, max(1, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    overlap.append({"timeout": True})
                    break
                sample = read_asr(worker, duration)
                sample["replay_alive_at_clip_end"] = replay.process.poll() is None
                overlap.append(sample)
        result["replay_exit_code"] = replay.process.poll()
        result["replay_seconds"] = time.monotonic() - replay.started
    rows = []
    for line in (args.work / "replay.jsonl").read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    result["replay_reports"] = rows
    result["asr_solo_rtf"] = percentiles([r["real_time_factor"] for r in solo if r["exit_code"] == 0])
    result["asr_concurrent_rtf"] = percentiles([r["real_time_factor"] for r in overlap
                                               if r.get("exit_code") == 0 and r["replay_alive_at_clip_end"]])
    # Receipt of public note outputs and their quality are separate from parallel execution.
    return result["asr_concurrent_rtf"]["n"] > 0 and any(row["id"] == "notes-replay" for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("skippy", "prima"), required=True)
    for name in ("whisper", "asr-weights", "wav", "binary", "weights", "crd3", "tokenizer", "work"):
        parser.add_argument(f"--{name}", type=lambda path: Path(path).resolve(), required=True)
    args = parser.parse_args()
    require_offline()
    for key, file in (("jfk", args.wav), ("whisper-tiny", args.asr_weights), ("qwen05", args.weights)):
        verify_public_fixture(key, file)
    args.work.mkdir()
    result = {"id": "public-asr-with-crd3", "engine": args.engine, "started_at": utc(),
              "evidence": "separate native processes on one host, synthetic note intervals",
              "workload": "repeated public Whisper tiny audio while the held-out CRD3 pilot runs",
              "whisper_sha256": sha256(args.whisper), "weights_sha256": sha256(args.weights)}
    try:
        result["status"] = "PASS" if run(args, result) else "FAIL"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        result.update(status="FAIL", error_category=type(exc).__name__)
    emit(dict(result, finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
