"""Public-only clock correction → real native Whisper → real LLM decision/note."""
import argparse
import json
import subprocess
from pathlib import Path

from audio import mix, read_fixture, whisper_backend, word_errors
from common import Worker, emit, sha256, utc
from inference import BASE, MODEL, chat, llama_server, require_offline
from replay import DECISION_SCHEMA, SCHEMA


def run(args, result):
    clean, spans = read_fixture(args.jfk, args.libri)
    variants, config = mix(clean, spans, None)
    transcribe = whisper_backend(args, result)
    hypothesis, timings = transcribe(variants["aligned_weighted"])
    errors, count = word_errors(" ".join(ref for _, _, ref in spans), hypothesis)
    result["asr"] = {"words": count, "errors": errors, "wer": errors / count, **timings}
    result["simulated_mix"] = config
    cmd = llama_server(args.llama, args.llm_weights, 2048)
    with Worker(cmd, args.work / "llama.log") as worker:
        result["load_seconds"] = worker.ready(BASE, timeout=160)
        # Treat these public, non-game utterances as a fixture for the note path.
        source = "Publieke spraaktest. Bronfragment uit transcript:\n" + hypothesis
        decision, result["decision_metrics"] = chat(BASE, MODEL, source +
            "\nIs dit transcript verstaanbaar genoeg om één verslagzin te schrijven? "
            "Antwoord met JSON met de booleaanse sleutel write.", 16, schema=DECISION_SCHEMA, timeout=args.llm_timeout)
        try:
            value = json.loads(decision)
            result["decision"] = value["write"] if type(value["write"]) is bool else None
        except (ValueError, KeyError, TypeError):
            result["decision"] = None
        if result["decision"]:
            note, result["note_metrics"] = chat(BASE, MODEL, source +
                "\nSchrijf in één Nederlandse zin iets dat feitelijk werd gezegd. "
                "Antwoord met een JSON-object met sleutel note.", 48, schema=SCHEMA, timeout=args.llm_timeout)
            try:
                value = json.loads(note)
                result["has_structured_note"] = isinstance(value["note"], str) and bool(value["note"])
            except (ValueError, KeyError, TypeError):
                result["has_structured_note"] = False
    return result.get("has_structured_note") and errors < count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("jfk", "libri", "whisper", "weights", "llama", "llm-weights", "work"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--llm-timeout", type=int, default=540, help="Wall deadline per LLM request")
    args = parser.parse_args()
    require_offline()
    args.backend, args.language, args.threads, args.timeout = "native", "en", 2, 180
    args.audio_context = 0
    args.work.mkdir()
    result = {"id": "public-audio-note-bridge", "started_at": utc(), "evidence":
              "measured-asr-and-llm-simulated-microphones",
              "workload": "aligned fusion to Whisper to structured decision and note",
              "asr_weights_sha256": sha256(args.weights), "llm_weights_sha256": sha256(args.llm_weights)}
    try:
        result["status"] = "PASS" if run(args, result) else "FAIL"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        result.update(status="FAIL", error_category=type(exc).__name__)
    emit(dict(result, finished_at=utc()))
    raise SystemExit(result["status"] != "PASS")
