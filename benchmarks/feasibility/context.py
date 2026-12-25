"""Measured filled-context recall, sequential warm-prefix comparison and restart."""
import argparse
import time
from pathlib import Path

from common import Worker, emit, rss_kib, sha256, utc
from inference import BASE, COMMON, MODEL, PUBLIC_FLAGS, chat, llama_server, require_offline
from sprint2 import prima_base, prima_http
from replay import check_capacity, render

FACTS = ("amber-741", "cobalt-582", "jade-936")
FILL = "De groep wandelt rustig verder over de weg. Ze praten over het weer.\n"


def make_prompt(tokenizer, profile, minimum, limit):
    def create(repeats):
        return (f"Feit vroeg: {FACTS[0]}\n" + FILL * repeats +
                f"Feit midden: {FACTS[1]}\n" + FILL * repeats + f"Feit laat: {FACTS[2]}\n")
    suffix = "Geef uitsluitend de drie gemarkeerde feitcodes, in volgorde, gescheiden door komma's."
    guess = minimum // (2 * len(tokenizer.encode(FILL).ids))
    while True:
        prompt = create(guess) + suffix
        count = len(tokenizer.encode(render([{"role": "user", "content": prompt}], profile),
                                     add_special_tokens=False).ids)
        if count >= minimum:
            break
        guess += max(1, (minimum - count) // 40)
    check_capacity(tokenizer, profile, prompt, 48, limit)
    return create(guess), suffix


def measure(worker, base, label, readiness, args, tokenizer, prefix, question):
    prompt = prefix + question
    if label == "warm-changed-suffix":
        prompt += " Gebruik geen opsomming."
    tokens = check_capacity(tokenizer, args.profile, prompt, 48, args.context)
    started = time.monotonic()
    try:
        text, metrics = chat(base, args.model_id, prompt, 48, timeout=args.timeout)
    except (OSError, RuntimeError) as exc:
        return {"phase": label, "planned_prompt_tokens": tokens,
                "elapsed_seconds": time.monotonic() - started, "error_category": type(exc).__name__,
                "peak_rss_kib": rss_kib(worker.process.pid) if worker else None}
    reported = metrics["usage"].get("prompt_tokens")
    return {"phase": label, "load_seconds": readiness,
            "planned_prompt_tokens": tokens, "verified_fill": reported is not None
            and reported >= args.fill and reported + 48 <= args.context,
            "facts_found": sum(fact in text.lower() for fact in FACTS),
            "peak_rss_kib": rss_kib(worker.process.pid) if worker else None, **metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    runtime = parser.add_mutually_exclusive_group(required=True)
    runtime.add_argument("--skippy", type=Path)
    runtime.add_argument("--llama", type=Path, help="Local llama-server CPU comparator")
    runtime.add_argument("--prima", type=Path, help="Pinned Prima CPU server")
    runtime.add_argument("--endpoint", help="Already admitted local stage-zero HTTP endpoint; requires --once")
    runtime.add_argument("--tokenizer-only", action="store_true", help="Count the intended fixture without inference")
    parser.add_argument("--model-id", default=MODEL, help="Override the model ID for an external stage-zero API")
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--tokenizer", required=True, type=Path)
    parser.add_argument("--profile", choices=["qwen25", "qwen35"], required=True)
    parser.add_argument("--context", type=int, required=True)
    parser.add_argument("--fill", type=int, required=True)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--threads", type=int, choices=(1, 2, 4), default=2)
    parser.add_argument("--once", action="store_true", help="Only cold fill and continuation")
    args = parser.parse_args()
    if not args.tokenizer_only:
        if not args.weights or not args.work:
            parser.error("Inference requires a model artifact and work directory.")
        if not args.endpoint:
            require_offline()
            if args.model_id != MODEL:
                parser.error("--model-id is for the external stage-zero API.")
        elif not args.once:
            parser.error("Use --once with --endpoint. Restart physical workers explicitly.")
    if args.fill < 128 or args.fill + 128 > args.context:
        parser.error("Choose a fill at least 128 tokens and leave 128 tokens of headroom.")
    from tokenizers import Tokenizer
    started = utc()
    tokenizer = Tokenizer.from_file(str(args.tokenizer))
    prefix, question = make_prompt(tokenizer, args.profile, args.fill, args.context)
    if args.tokenizer_only:
        tokens = check_capacity(tokenizer, args.profile, prefix + question, 48, args.context)
        emit({"id": "context-tokenizer-preflight", "started_at": started, "finished_at": utc(),
              "status": "PASS", "evidence": "tokenizer-only", "workload": "Three planted facts, synthetic fill",
              "context_limit_tokens": args.context, "prompt_tokens": tokens, "output_reserve_tokens": 48,
              "tokenizer_sha256": sha256(args.tokenizer)})
        return 0
    args.work.mkdir()
    binary = args.skippy or args.llama or args.prima
    cmd = None
    if args.skippy:
        settings = COMMON.copy()
        for flag in ("--threads", "--threads-batch"):
            settings[settings.index(flag) + 1] = str(args.threads)
        cmd = [str(binary.resolve()), "serve", "--model-path", str(args.weights.resolve()),
               "--model-id", MODEL, "--ctx-size", str(args.context), "--generation-concurrency", "1",
               "--kv-cache-type-k", "f16", "--kv-cache-type-v", "f16", "--prefix-cache", "on",
               "--prefix-cache-ram", "512MiB", "--prefix-cache-min-tokens", "128"] + settings + PUBLIC_FLAGS
    if args.llama:
        cmd = llama_server(binary, args.weights, args.context)
    if args.prima:
        cmd = prima_base(binary.resolve(), args.weights.resolve(), args.context, args.threads) + prima_http()
    runtime_name = "Prima.cpp" if args.prima else "llama.cpp" if args.llama else "Skippy"
    result = {"runtime": "external" if args.endpoint else runtime_name, "id": f"context-{args.context}-{args.fill}", "started_at": utc(), "seed": 42,
              "workload": "three planted facts, synthetic fill, changed query, cold restart",
              "evidence": "measured-model-synthetic-context", "context_tokens": args.context,
              "cpu_threads": args.threads if not args.llama and not args.endpoint else None,
              "minimum_prompt_tokens": args.fill, "weights_sha256": sha256(args.weights),
              "runtime_sha256": sha256(binary) if binary else None, "samples": [], "status": "FAIL"}
    try:
        if args.endpoint:
            result["samples"].append(measure(None, args.endpoint, "external", None, args,
                                             tokenizer, prefix, question))
        else:
            for phase in (("first",) if args.once else ("first", "restart")):
                with Worker(cmd, args.work / f"{phase}.log") as worker:
                    ready = worker.ready(BASE, timeout=160)
                    labels = ("cold",) if args.once else (
                        ("cold", "warm-changed-suffix") if phase == "first" else ("rebuilt",))
                    for label in labels:
                        sample = measure(worker, BASE, label, ready, args, tokenizer, prefix, question)
                        result["samples"].append(sample)
                        if "error_category" in sample:
                            raise RuntimeError("Generation failed during context probe")
        if all(r.get("verified_fill") and r.get("facts_found") == 3 for r in result["samples"]):
            result["status"] = "PASS"
    except (OSError, RuntimeError) as exc:
        result.update(error_category=type(exc).__name__, error=str(exc))
    emit(dict(result, finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
