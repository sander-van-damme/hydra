"""Public Qwen2.5 experiment for native Skippy and Prima HTTP inference."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import threading
import time

from common import Worker, emit, local_request, percentiles, rss_kib, sha256, utc, verify_public_fixture
from inference import (BASE, COMMON, HOST, MODEL, PUBLIC_FLAGS, loopback_bytes,
                       process_cpu_seconds, ready_socket, require_offline, write_topology)

CASES = (
    ("capital", "The capital of France is", r"^\s*Paris\b"),
    ("alphabet", "A, B, C, D, E,", r"^\s*F\b"),
    ("count", "The numbers from one to ten are 1, 2, 3,", r"^\s*4\b"),
)
PREFILL_CASE = ("prefill-count", "The table has a blue token and a small paper map.\n" * 100 + CASES[2][1],
                CASES[2][2])


def ranges(count, layers):
    return [(i * layers // count, (i + 1) * layers // count) for i in range(count)]


def prima_ranges(args):
    if not args.layer_window:
        return ranges(args.nodes, args.layers)
    window = args.layer_window
    return list(zip([0, *window[:-1]], window))


def check_stages(stages, endpoints, layers):
    if not stages or len(stages) != len(endpoints):
        raise ValueError("Stage and endpoint counts differ")
    if len(set(endpoints)) != len(endpoints):
        raise ValueError("Stage endpoints must be unique")
    actual = [(s["layer_start"], s["layer_end"]) for s in stages]
    if (actual[0][0] != 0 or actual[-1][1] != layers or any(a >= b for a, b in actual)
            or any(a[1] != b[0] for a, b in zip(actual, actual[1:]))):
        raise ValueError("Stage ranges must partition all model layers")
    for i, stage in enumerate(stages):
        if stage["stage_index"] != i or stage["bind_addr"] != endpoints[i]:
            raise ValueError("Stage index and listening endpoint must match the admitted order")
        downstream = stage.get("downstream")
        if i == len(stages) - 1:
            if downstream:
                raise ValueError("Terminal stage must have no downstream")
        elif not downstream or (
            downstream["endpoint"], downstream["stage_id"], downstream["stage_index"]
        ) != (endpoints[i + 1], stages[i + 1]["stage_id"], i + 1):
            raise ValueError("Invalid downstream stage identity")


def complete(prompt, tokens, on_first=None, timeout=25, engine="skippy"):
    payload = {"model": MODEL, "prompt": prompt, "seed": 42, "temperature": 0,
               "max_tokens": tokens, "stream": True, "stream_options": {"include_usage": True}}
    route = "/v1/completions"
    if engine == "prima":
        route = "/completion"
        payload.update(n_predict=tokens, cache_prompt=True)
    started = time.monotonic()
    text, first, last, usage, finish = [], None, None, {}, None
    timings = {}
    with local_request(BASE, route, payload, timeout) as response:
        for line in response:
            now = time.monotonic()
            if now - started > timeout:
                raise TimeoutError("Completion exceeded deadline")
            if not line.startswith(b"data:"):
                continue
            body = line[5:].strip()
            if body == b"[DONE]":
                break
            chunk = json.loads(body)
            if chunk.get("error"):
                # Only this fixed public workload records the runtime error payload.
                raise RuntimeError(json.dumps(chunk["error"], ensure_ascii=False)[:1500])
            usage = chunk.get("usage") or usage
            choices = chunk.get("choices", [])
            if engine == "prima":
                choices = [{"text": chunk.get("content")}]
                if chunk.get("stop"):
                    finish = "length" if chunk.get("stopped_limit") else "stop"
                    usage = {"prompt_tokens": chunk.get("tokens_evaluated"),
                             "completion_tokens": chunk.get("tokens_predicted")}
                    timings = chunk.get("timings", {})
            for choice in choices:
                finish = choice.get("finish_reason") or finish
                part = choice.get("text")
                if part:
                    last = now
                    if first is None:
                        first = now
                        if on_first:
                            on_first()
                    text.append(part)
    if finish not in {"stop", "length"}:
        raise RuntimeError("Completion did not emit a successful terminal event")
    return {"text": "".join(text), "seconds": time.monotonic() - started,
            "ttft_seconds": first - started if first is not None else None,
            "visible_stream_seconds": last - first if first is not None else None,
            "usage": usage, "finish_reason": finish, "engine_timings": timings}


def settings(args):
    opts = COMMON.copy()
    for flag in ("--threads", "--threads-batch"):
        opts[opts.index(flag) + 1] = str(args.threads)
    opts[opts.index("--runtime-selection") + 1] = args.backend
    opts[opts.index("--telemetry-level") + 1] = "debug" if args.debug else "summary"
    return opts


def launch(command, logfile, args, rank=0):
    rank_budgets = getattr(args, "rank_address_space_mib", None)
    budget = rank_budgets[rank] if rank_budgets else args.address_space_mib
    rank_threads = getattr(args, "rank_threads", None)
    threads = rank_threads[rank] if rank_threads else args.threads
    if budget:
        command = ["prlimit", f"--as={budget * 1024**2}", "--", *command]
    env = dict(os.environ, SKIPPY_ANALYTICS="0", MESH_LLM_ANALYTICS="0",
               HF_HUB_OFFLINE="1", DO_NOT_TRACK="1", OMP_NUM_THREADS=str(threads))
    if getattr(args, "prefill_fault", False):
        env["SKIPPY_TELEMETRY_STDERR"] = "1"
    return Worker(command, logfile, env=env)


def plan(args, folder, endpoints, result):
    path = folder / "plan"
    cmd = [str(args.binary), "plan-split", "--model-path", str(args.weights), "--model-id", MODEL,
           "--ctx-size", str(args.context), "--runtime-selection", args.backend, "--output-dir", str(path)]
    for endpoint in endpoints:
        cmd += ["--worker", endpoint]
    with (folder / "plan.log").open("wb") as stream:
        subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=90)
    stages = [json.loads((path / f"stage-{i}.json").read_text()) for i in range(len(endpoints))]
    check_stages(stages, endpoints, args.layers)
    if not args.legacy_no_topology:
        write_topology(path, stages)
    result["stages"] = [{k: s.get(k) for k in ("stage_id", "layer_start", "layer_end", "cache_type_k",
                                               "cache_type_v", "load_mode")} for s in stages]
    return path


def skippy_command(args, path, i):
    command = [str(args.binary), "serve", *settings(args)]
    if path:
        command += ["--config", str(path / f"stage-{i}.json"), "--stage-transport", "binary"]
        if not args.legacy_no_topology:
            command += ["--topology", str(path / "topology.json")]
        if args.synchronous_forward:
            command += ["--no-async-prefill-forward"]
        if i:
            command += ["--worker-only"]
        if i + 1 < args.nodes:
            command += ["--downstream-wire-delay-ms", str(args.delay_ms),
                        "--downstream-wire-jitter-ms", str(args.jitter_ms)]
    else:
        command += ["--model-path", str(args.weights), "--model-id", MODEL, "--ctx-size", str(args.context),
                    "--kv-cache-type-k", "f16", "--kv-cache-type-v", "f16", "--n-gpu-layers", str(args.gpu_layers)]
    if not i:
        command += ["--bind-addr", f"{HOST}:9337", "--generation-concurrency", "1", *PUBLIC_FLAGS]
    return command


def prima_base(binary, weights, context, threads):
    return [str(binary), "-m", str(weights), "-c", str(context), "-t", str(threads), "-tb", str(threads),
           "-ngl", "0", "-ctk", "f16", "-ctv", "f16"]


def prima_http(port=9337):
    return ["--alias", MODEL, "--host", HOST, "--port", str(port),
            "--parallel", "1", "--threads-http", "3"]


def prima_command(args, i):
    cli_worker = i and args.worker_binary
    binary = args.worker_binary if cli_worker else args.binary
    rank_threads = getattr(args, "rank_threads", None)
    cmd = prima_base(binary, args.weights, args.context, rank_threads[i] if rank_threads else args.threads)
    if not cli_worker:
        cmd += prima_http(9337 + i)
    if args.nodes > 1:
        cmd += ["--world", str(args.nodes), "--rank", str(i), "--master", HOST, "--next", HOST,
                "--data-port", "19800", "--signal-port", "19900"]
        if not args.auto_schedule:
            cmd += ["--layer-window", ",".join(str(end - start) for start, end in prima_ranges(args))]
    return cmd


@contextmanager
def cluster(args, folder, path, result):
    started = time.monotonic()
    with ExitStack() as stack:
        workers = [None] * args.nodes
        for i in reversed(range(args.nodes)):
            command = skippy_command(args, path, i) if args.engine == "skippy" else prima_command(args, i)
            workers[i] = stack.enter_context(launch(command, folder / f"{i}.log", args, rank=i))
            if i and args.engine == "skippy":
                ready_socket(workers[i], 19400 + i, timeout=40)
        route = "/health" if args.engine == "prima" else "/v1/models"
        workers[0].ready(BASE, route=route, timeout=args.startup_timeout)
        result["load_seconds"] = time.monotonic() - started
        yield workers


def net_counter():
    return loopback_bytes() if platform.system() == "Linux" else None


def storage_counters(pid):
    try:
        stats = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/io").read_text().splitlines())
        return [int(stats[name]) for name in ("read_bytes", "write_bytes")]
    except (OSError, KeyError, ValueError):
        return None


def sample(workers, case, trial, tokens, timeout, engine):
    label, prompt, expected = case
    pids = [worker.process.pid for worker in workers]
    before = [process_cpu_seconds(pid) for pid in pids]
    storage_before = [storage_counters(pid) for pid in pids]
    rx = net_counter()
    row = {"case": label, "trial": trial}
    try:
        row.update(complete(prompt, tokens, timeout=timeout, engine=engine))
        row["expected_prefix"] = bool(re.search(expected, row["text"]))
        count = row["usage"].get("completion_tokens")
        if row["finish_reason"] == "length" and count and row["visible_stream_seconds"]:
            row["visible_decode_tokens_per_second"] = (count - 1) / row["visible_stream_seconds"]
    except (RuntimeError, ValueError, OSError) as exc:
        row["error"] = str(exc)
    row["cpu_seconds_per_process"] = [
        round(after - start, 3) if after is not None and start is not None else None
        for start, after in zip(before, map(process_cpu_seconds, pids))]
    row["peak_rss_kib_per_process"] = [rss_kib(pid) for pid in pids]
    row["storage_read_write_bytes_per_process"] = [
        [new - old for new, old in zip(after, start)] if after is not None and start is not None else None
        for start, after in zip(storage_before, map(storage_counters, pids))]
    row["loopback_rx_bytes"] = net_counter() - rx if rx is not None else None
    row["process_exit_codes"] = [worker.process.poll() for worker in workers]
    return row


def inject_fault(args, workers, fault):
    victim = workers[-1]
    fault.update(worker=args.nodes - 1, killed=False, first_text_seen=False,
                 during="prefill with observed stage activation" if args.prefill_fault else "decode after first visible text")
    stop = threading.Event()

    def kill():
        if victim.process.poll() is None:
            victim.process.kill()
            fault["killed"] = True

    def after_text():
        fault["first_text_seen"] = True
        if not args.prefill_fault:
            kill()

    def watch_prefill(offset):
        with victim.log.open(encoding="utf-8", errors="replace") as stream:
            stream.seek(offset)
            while not stop.is_set() and not fault["first_text_seen"]:
                for line in stream:
                    if '"event":"stage.binary_message_timing"' in line and '"skippy.message_kind":"PrefillEmbd"' in line:
                        if not fault["first_text_seen"]:
                            kill()
                        return
                stop.wait(0.01)

    watcher = None
    prompt = CASES[2][1]
    if args.prefill_fault:
        watcher = threading.Thread(target=watch_prefill, args=(victim.log.stat().st_size,))
        watcher.start()
        prompt = PREFILL_CASE[1]
    started = time.monotonic()
    try:
        complete(prompt, 96, on_first=after_text, timeout=12, engine=args.engine)
        fault["terminal_success"] = True
    except (RuntimeError, OSError) as exc:
        fault.update(terminal_success=False, error=str(exc))
    finally:
        stop.set()
        if watcher:
            watcher.join()
        fault["request_to_abort_or_finish_seconds"] = time.monotonic() - started


def run(args, result):
    endpoints = [f"{HOST}:{19400 + i}" for i in range(args.nodes)]
    path = plan(args, args.work, endpoints, result) if args.engine == "skippy" and args.nodes > 1 else None
    if args.engine == "prima" and not args.auto_schedule:
        result["requested_layer_ranges"] = prima_ranges(args)
    rows = result["samples"] = []
    with cluster(args, args.work, path, result) as workers:
        for case in CASES:
            for trial in range(args.trials):
                row = sample(workers, case, trial, args.tokens, args.timeout, args.engine)
                rows.append(row)
                if "error" in row:
                    return False
        if args.recovery:
            fault = result["fault"] = {}
            inject_fault(args, workers, fault)
            restart = time.monotonic()
    if args.recovery:
        rebuild = args.work / "rebuild"
        rebuild.mkdir()
        result["rebuild"] = {}
        with cluster(args, rebuild, path, result["rebuild"]) as workers:
            case = PREFILL_CASE if args.prefill_fault else CASES[2]
            result["rebuild"]["sample"] = sample(workers, case, 0, args.tokens, args.timeout, args.engine)
        result["rebuild"]["seconds_to_completion_and_stop"] = time.monotonic() - restart
    result["ttft_seconds"] = percentiles([r["ttft_seconds"] for r in rows if r.get("ttft_seconds") is not None])
    result["wall_seconds"] = percentiles([r["seconds"] for r in rows])
    multi_token_correct = all(r["expected_prefix"] and (r["usage"].get("completion_tokens") or 0) > 1 for r in rows)
    if args.auto_schedule:
        ranks_executed = None  # The scheduler can remove ranks after admission.
    else:
        ranks_executed = all(any((r["cpu_seconds_per_process"][i] or 0) > 0 for r in rows)
                             for i in range(args.nodes)) if platform.system() == "Linux" else None
    result["ranks_executed_cpu"] = ranks_executed
    return multi_token_correct and ranks_executed is not False and (
        not args.recovery or (fault["killed"] and not fault["terminal_success"]
                              and fault["first_text_seen"] != args.prefill_fault
                              and result["rebuild"]["sample"].get("expected_prefix", False)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("skippy", "prima"), default="skippy")
    parser.add_argument("--worker-binary", type=Path, help="Prima CLI for non-coordinator ranks")
    for name in ("binary", "weights", "work"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--fixture", choices=("qwen05", "qwen15", "qwen4"), default="qwen05")
    parser.add_argument("--backend", choices=("cpu", "vulkan", "metal", "cuda"), default="cpu")
    parser.add_argument("--gpu-layers", type=int, default=0, choices=range(5))
    parser.add_argument("--nodes", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--threads", type=int, choices=(1, 2), default=1)
    parser.add_argument("--context", type=int, choices=(2048, 8192, 32768, 65536, 131072), default=2048)
    parser.add_argument("--tokens", type=int, choices=range(2, 33), default=12)
    parser.add_argument("--trials", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--timeout", type=int, choices=range(5, 121), default=25)
    parser.add_argument("--startup-timeout", type=int, choices=range(5, 241), default=75)
    parser.add_argument("--delay-ms", type=float, default=0)
    parser.add_argument("--jitter-ms", type=float, default=0)
    parser.add_argument("--address-space-mib", type=int, choices=(0, 2048, 3072, 4096), default=0)
    parser.add_argument("--rank-address-space-mib", type=int, choices=(2048, 3072, 4096), nargs="+")
    parser.add_argument("--rank-threads", type=int, choices=(1, 2), nargs="+")
    parser.add_argument("--layer-window", type=int, nargs="+", help="Prima manual layer counts in rank order")
    for flag in ("debug", "recovery", "prefill-fault", "auto-schedule", "local-public",
                 "synchronous-forward", "legacy-no-topology"):
        parser.add_argument(f"--{flag}", action="store_true")
    args = parser.parse_args()
    if (args.nodes > 1 and args.engine == "prima") or not args.local_public:
        require_offline()
    if args.recovery and args.nodes < 2:
        parser.error("--recovery requires split inference")
    if args.prefill_fault and (not args.recovery or args.engine != "skippy" or not args.debug):
        parser.error("--prefill-fault requires Skippy, --recovery and --debug")
    if args.engine == "prima" and (args.delay_ms or args.jitter_ms or args.backend != "cpu" or args.gpu_layers):
        parser.error("Prima adapter supports CPU. Emulate its network externally.")
    if bool(args.gpu_layers) != (args.backend != "cpu") or (args.gpu_layers and args.nodes != 1):
        parser.error("GPU probes require a solo stage and one to four requested GPU layers")
    args.binary, args.weights, args.work = (p.resolve() for p in (args.binary, args.weights, args.work))
    if args.worker_binary:
        args.worker_binary = args.worker_binary.resolve()
    args.layers = {"qwen05": 24, "qwen15": 28, "qwen4": 32}[args.fixture]
    for ranks in (args.rank_threads, args.rank_address_space_mib):
        if ranks and (args.engine != "prima" or len(ranks) != args.nodes):
            parser.error("Provide one resource value per rank for Prima")
    if sum(args.rank_threads or [args.threads] * args.nodes) > 5:
        parser.error("Keep total requested inference threads at five or less")
    if args.layer_window:
        if (args.engine != "prima" or args.auto_schedule or len(args.layer_window) != args.nodes
                or min(args.layer_window) < 1 or sum(args.layer_window) != args.layers):
            parser.error("Use a positive Prima manual layer count per rank covering the entire model")
        offset = 0
        for i, count in enumerate(args.layer_window):
            offset += count
            args.layer_window[i] = offset
    verify_public_fixture(args.fixture, args.weights)
    args.work.mkdir()
    result = {"id": f"{args.engine}-{args.nodes}-completion", "started_at": utc(),
              "evidence": "same-host independently executing native processes",
              "workload": "three authored greedy raw completions with repeated prefixes",
              "public_fixture": args.fixture, "weights_sha256": sha256(args.weights),
              "runtime_sha256": sha256(args.binary),
              "backend": args.backend, "gpu_layers_requested": args.gpu_layers, "context_tokens": args.context,
              "threads_per_process": args.threads, "max_completion_tokens": args.tokens,
              "rank_threads": args.rank_threads, "rank_address_space_limit_mib": args.rank_address_space_mib,
              "address_space_limit_mib_per_worker": args.address_space_mib or None,
              "stage_wire_delay_ms": args.delay_ms, "stage_wire_jitter_ms": args.jitter_ms,
              "auto_schedule": args.auto_schedule, "synchronous_forward": args.synchronous_forward,
              "explicit_return_topology": args.engine == "skippy" and args.nodes > 1 and not args.legacy_no_topology,
              "worker_sha256": sha256(args.worker_binary) if args.worker_binary else None}
    try:
        result["status"] = "PASS" if run(args, result) else "FAIL"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        # Keep command paths and environment out of shareable JSON.
        result.update(status="FAIL", error_category=type(exc).__name__,
                      detail=str(exc).replace(str(args.work), "<work>").replace(
                          str(args.binary), "<runtime>").replace(str(args.weights), "<weights>")[:1500])
    emit(dict(result, finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
