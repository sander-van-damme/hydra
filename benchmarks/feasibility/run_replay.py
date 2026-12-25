"""Start a public Skippy benchmark server, run replay commands, then stop it."""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from common import Worker, emit, sha256, utc
from inference import BASE, COMMON, MODEL, PUBLIC_FLAGS, llama_server, require_offline
from sprint2 import prima_base, prima_http


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    runtime = parser.add_mutually_exclusive_group(required=True)
    runtime.add_argument("--skippy", type=Path)
    runtime.add_argument("--llama", type=Path, help="Local llama-server CPU comparator")
    runtime.add_argument("--prima", type=Path, help="Pinned Prima CPU server")
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--context", type=int, default=2048)
    parser.add_argument("--cache", choices=["on", "off"], default="on")
    parser.add_argument("replay_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    require_offline()
    if not args.replay_args or args.replay_args[0] != "--":
        parser.error("Pass additional replay arguments after --")
    if "--private-local-json" in args.replay_args or any(
            flag.startswith("--private-local-json=") for flag in args.replay_args):
        parser.error("The public server harness uses diagnostics logs. See the private opt-in section.")
    args.work.mkdir()
    binary = args.skippy or args.llama or args.prima
    cmd = [str(binary.resolve()), "serve", "--model-path", str(args.weights.resolve()),
           "--model-id", MODEL, "--ctx-size", str(args.context), "--generation-concurrency", "1",
           "--prefix-cache", args.cache, "--prefix-cache-min-tokens", "64", "--prefix-cache-stride-tokens",
           "64", "--prefix-cache-ram", "512MiB", "--kv-cache-type-k", "f16", "--kv-cache-type-v",
           "f16"] + COMMON + PUBLIC_FLAGS
    if args.llama:
        if args.cache == "off":
            cmd = llama_server(binary, args.weights, args.context) + ["--no-cache-prompt"]
        else:
            cmd = llama_server(binary, args.weights, args.context)
    if args.prima:
        if args.cache == "off":
            parser.error("Prima replay uses the pinned server's default cache behavior")
        cmd = prima_base(binary.resolve(), args.weights.resolve(), args.context, 2) + prima_http()
    with Worker(cmd, args.work / "server.log", env=dict(os.environ, SKIPPY_ANALYTICS="0")) as worker:
        runtime_name = "Prima.cpp" if args.prima else "llama.cpp" if args.llama else "Skippy"
        result = {"runtime": runtime_name, "id": "replay-model-readiness", "started_at": utc(), "workload": "Local replay server",
                  "evidence": "measured", "runtime_sha256": sha256(binary), "cache": args.cache,
                  "context_tokens": args.context, "weights_sha256": sha256(args.weights)}
        try:
            result["load_seconds"] = worker.ready(BASE, timeout=160)
        except (RuntimeError, OSError) as exc:
            emit(dict(result, status="FAIL", detail=str(exc), finished_at=utc()))
            raise SystemExit(1)
        emit(dict(result, status="PASS", finished_at=utc()))
        started = utc()
        try:
            run = subprocess.run([sys.executable, str(Path(__file__).with_name("replay.py")),
                                  "--context", str(args.context), *args.replay_args[1:]], timeout=720)
        except subprocess.TimeoutExpired:
            emit({"id": "replay-deadline", "started_at": started, "finished_at": utc(),
                  "status": "FAIL", "evidence": "measured", "workload": "Bounded replay",
                  "deadline_seconds": 720, "weights_sha256": result["weights_sha256"]})
            raise SystemExit(1)
        raise SystemExit(run.returncode)
