"""Opt-in Skippy CPU experiment: solo, two/three layer stages, loss, RAM-input replay."""
import argparse
import contextlib
import hashlib
import os
import json
import signal
import socket
import subprocess
import time
from pathlib import Path

from common import Worker, emit, local_request, percentiles, rss_kib, sha256, utc

HOST = "127.0.0.1"
BASE = f"http://{HOST}:9337"
MODEL = "hydra-lab"
PROMPT = "What is 2 + 2? Answer with one digit."
PUBLIC_FLAGS = ["--reasoning", "disabled"]
COMMON = ["--runtime-selection", "cpu", "--threads", "2", "--threads-batch", "2",
          "--kv-cache-disk", "off", "--prefix-cache-turn-persistence", "off",
          "--telemetry-level", "summary", "--startup-timeout-secs", "150"]


def llama_server(binary, weights, context):
    return [str(binary.resolve()), "--model", str(weights.resolve()), "--alias", MODEL,
            "--host", HOST, "--port", "9337", "--ctx-size", str(context), "--parallel", "1",
            "--threads", "4", "--threads-batch", "4", "--n-gpu-layers", "0", "--cache-type-k", "f16",
            "--cache-type-v", "f16", "--reasoning", "off", "--no-warmup", "--no-webui"]


def chat(base, model, content, tokens, on_first=None, timeout=120, schema=None):
    data = {"model": model, "messages": [{"role": "user", "content": content}],
            "seed": 42, "temperature": 0, "max_tokens": tokens, "stream": True,
            "stream_options": {"include_usage": True}}
    if schema:
        data["response_format"] = {"type": "json_schema",
                                   "json_schema": {"name": "note", "strict": True, "schema": schema}}
    start = time.monotonic()
    text, ttft, usage, finish = [], None, {}, None
    with local_request(base, "/v1/chat/completions", data, timeout) as response:
        for line in response:
            if time.monotonic() - start > timeout:
                raise TimeoutError("Generation exceeded wall-clock deadline")
            if not line.startswith(b"data: "):
                continue
            body = line[6:].strip()
            if body == b"[DONE]":
                break
            chunk = json.loads(body)
            if chunk.get("error"):
                raise RuntimeError("Generation emitted an error")
            usage = chunk.get("usage") or usage
            for choice in chunk.get("choices", []):
                finish = choice.get("finish_reason") or finish
                part = choice.get("delta", {}).get("content")
                if part:
                    if ttft is None:
                        ttft = time.monotonic() - start
                        if on_first:
                            on_first()
                    text.append(part)
    if finish not in {"stop", "length"}:
        raise RuntimeError("Stream closed without a successful completion reason")
    return "".join(text), {"seconds": time.monotonic() - start, "ttft_seconds": ttft,
                           "usage": usage, "finish_reason": finish}


def require_offline():
    if socket.if_nameindex() != [(1, "lo")]:
        raise RuntimeError("Start this local-only stage benchmark in a namespace with just loopback.")


def ready_socket(worker, port, timeout=90, host=HOST):
    while time.monotonic() - worker.started < timeout:
        if worker.process.poll() is not None:
            raise RuntimeError(f"Stage exited before readiness: {worker.process.returncode}")
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return time.monotonic() - worker.started
        except OSError:
            time.sleep(0.1)
    raise TimeoutError("Stage listener deadline exceeded")


def process_cpu_seconds(pid):
    try:
        stats = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(stats[11]) + int(stats[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError):
        return None


def loopback_bytes():
    for line in Path("/proc/net/dev").read_text().splitlines():
        if line.strip().startswith("lo:"):
            return int(line.split()[1])
    return 0


def write_topology(plan, stage_configs):
    """Keep the planner's endpoints and layer ownership for reverse token replies."""
    entries = []
    for stage in stage_configs:
        entry = {key: stage[key] for key in
                 ("stage_id", "stage_index", "layer_start", "layer_end", "load_mode")}
        entry["endpoint"] = stage["bind_addr"]
        entries.append(entry)
    topology = {"topology_id": stage_configs[0]["topology_id"],
                "model_id": stage_configs[0]["model_id"], "stages": entries}
    path = plan / "topology.json"
    path.write_text(json.dumps(topology, indent=2) + "\n", encoding="utf-8")
    return path


def execute(args, evidence):
    command = [str(args.skippy.resolve())]
    model = str(args.weights.resolve())
    ports = [19400 + i for i in range(args.peers)]
    folder = args.work
    plan = folder / "plan"
    output = evidence["samples"] = []
    with Worker(command + ["serve", "--model-path", model, "--model-id", MODEL,
                           "--bind-addr", f"{HOST}:9337", "--ctx-size", str(args.context),
                           "--generation-concurrency", "1", "--kv-cache-type-k", "f16",
                           "--kv-cache-type-v", "f16"] + COMMON + PUBLIC_FLAGS, folder / "solo.log") as solo:
        evidence["solo_readiness_seconds"] = solo.ready(BASE, timeout=160)
        for trial in range(3):
            text, metrics = chat(BASE, MODEL, PROMPT, 8)
            output.append({"topology": "solo", "trial": trial, **metrics,
                           "expected_text": text.strip().rstrip(".") == "4",
                           "arithmetic_answer_present": "4" in text,
                           "response_sha256": hashlib.sha256(text.encode()).hexdigest(),
                           "peak_rss_kib": rss_kib(solo.process.pid)})
        baseline = text
        if not baseline.strip():
            raise RuntimeError("Empty solo completion")
    start = time.monotonic()
    planning = command + ["plan-split", "--model-path", model, "--model-id", MODEL,
                          "--ctx-size", str(args.context), "--output-dir", str(plan),
                          "--runtime-selection", "cpu"]
    for port in ports:
        planning.extend(["--worker", f"{HOST}:{port}"])
    with (folder / "plan.log").open("wb") as stream:
        subprocess.run(planning, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=180)
    evidence["planning_seconds"] = time.monotonic() - start
    evidence["stages"] = []
    if args.delay_ms or args.jitter_ms:
        evidence["emulated_network"] = {"delay_ms": args.delay_ms, "jitter_ms": args.jitter_ms}
    fields = ("stage_id", "layer_start", "layer_end", "cache_type_k", "cache_type_v", "load_mode")
    configs = []
    for i in range(args.peers):
        config = json.loads((plan / f"stage-{i}.json").read_text())
        configs.append(config)
        evidence["stages"].append({key: config.get(key) for key in fields})
    topology_flags = [] if args.legacy_no_topology else ["--topology", str(write_topology(plan, configs))]
    evidence["explicit_return_topology"] = bool(topology_flags)
    ranges = [(stage["layer_start"], stage["layer_end"]) for stage in evidence["stages"]]
    if ranges[0][0] != 0 or any(a >= b for a, b in ranges) or any(
            previous[1] != following[0] for previous, following in zip(ranges, ranges[1:])):
        raise RuntimeError("Stage ranges must partition the modeled layers")
    evidence["load_seconds"] = []
    for phase in ("initial", "rebuilt"):
        with contextlib.ExitStack() as stack:
            stages = []
            for i in reversed(range(args.peers)):
                flags = ["--worker-only"] if i else ["--bind-addr", f"{HOST}:9337"] + PUBLIC_FLAGS
                if i < args.peers - 1:
                    flags += ["--downstream-wire-delay-ms", str(args.delay_ms),
                              "--downstream-wire-jitter-ms", str(args.jitter_ms)]
                stage = stack.enter_context(Worker(command + ["serve", "--config",
                    str(plan / f"stage-{i}.json"), "--stage-transport", "binary"] + topology_flags + COMMON + flags,
                    folder / f"{phase}-{i}.log"))
                loaded = ready_socket(stage, ports[i]) if i else stage.ready(BASE, timeout=160)
                evidence["load_seconds"].append({"stage": i, "phase": phase, "seconds": loaded})
                stages.insert(0, stage)
            for trial in range(3 if phase == "initial" else 1):
                before_cpu = [process_cpu_seconds(s.process.pid) for s in stages]
                before_bytes = loopback_bytes()
                text, metrics = chat(BASE, MODEL, PROMPT, 8)
                after_cpu = [process_cpu_seconds(s.process.pid) for s in stages]
                output.append({"topology": "split", "phase": phase, "trial": trial,
                               "matches_solo": text == baseline, **metrics,
                               "peak_rss_kib_per_pid": [rss_kib(s.process.pid) for s in stages],
                               "cpu_seconds_per_stage": [b - a if a is not None and b is not None else None
                                                         for a, b in zip(before_cpu, after_cpu)],
                               "namespace_loopback_rx_bytes": loopback_bytes() - before_bytes})
            if phase == "initial":
                def stop_worker():
                    stages[-1].process.send_signal(signal.SIGKILL)
                    evidence["worker_killed_after_first_text"] = True

                try:
                    _, metrics = chat(BASE, MODEL, "Tel tot 100, gescheiden door komma's.",
                                      128, on_first=stop_worker, timeout=15)
                    evidence["fault_result"] = {"status": "FAIL", **metrics}
                except (RuntimeError, OSError) as exc:
                    evidence["fault_result"] = {"status": "PASS" if
                        evidence.get("worker_killed_after_first_text") else "FAIL",
                        "error_category": type(exc).__name__}
                failure_detected = time.monotonic()
            else:
                evidence["rebuild_seconds_after_detection"] = time.monotonic() - failure_detected
    for topology in ("solo", "split"):
        rows = [r for r in output if r["topology"] == topology and r.get("phase") != "rebuilt"]
        evidence[f"{topology}_wall_seconds"] = percentiles([r["seconds"] for r in rows])
    # Topology parity and task correctness are separate outcomes.
    evidence["smoke_answer_status"] = ("PASS" if all(r["expected_text"] for r in output
                                                   if r["topology"] == "solo") else "FAIL")
    return all(r["matches_solo"] for r in output if r["topology"] == "split") and (
        evidence["fault_result"]["status"] == "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skippy", required=True, type=Path)
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path, help="New directory for public diagnostic logs")
    parser.add_argument("--context", type=int, default=2048)
    parser.add_argument("--peers", type=int, choices=(2, 3), default=2)
    parser.add_argument("--delay-ms", type=float, default=0)
    parser.add_argument("--jitter-ms", type=float, default=0)
    parser.add_argument("--legacy-no-topology", action="store_true", help="Reproduce the original missing return route")
    args = parser.parse_args()
    require_offline()
    args.work = args.work.resolve()
    args.work.mkdir()
    evidence = {"id": f"skippy-{args.peers}-stages", "started_at": utc(), "evidence": "virtual-peers",
                "workload": "solo parity, worker loss during decode, full cold rebuild",
                "seed": 42, "context_tokens": args.context, "cpu_threads_per_stage": 2,
                "backend": "cpu", "runtime_sha256": sha256(args.skippy),
                "weights_sha256": sha256(args.weights)}
    try:
        evidence["status"] = "PASS" if execute(args, evidence) else "FAIL"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        evidence["status"] = "FAIL"
        evidence["error_category"] = type(exc).__name__
        evidence["error"] = str(exc)
    finally:
        emit(dict(evidence, finished_at=utc()))
    return evidence["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
