"""Chronological decision and note benchmark. Reports aggregate metrics only."""
import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

from common import emit, percentiles, utc
from inference import BASE, MODEL, chat

HERE = Path(__file__).parent
INSTRUCTION = ("Je bent de feitelijke notulist van een D&D-sessie. Schrijf in het Nederlands. "
               "Noteer alleen wat spelers of GM expliciet zeggen dat in deze sessie gebeurd is. "
               "Los geen raadsels op, voeg geen details toe, bewaar de oorspronkelijke namen.\n"
               "Cumulatief transcript:\n")
DECISION_SCHEMA = {"type": "object", "properties": {"write": {"type": "boolean"}},
                   "required": ["write"], "additionalProperties": False}
DECISION_RESERVE = 16
SCHEMA = {"type": "object", "properties": {"note": {"type": "string"}},
          "required": ["note"], "additionalProperties": False}
MANIFEST = json.loads((HERE.parent / "crd3" / "manifest.json").read_text())


def verified_episode(path):
    entry = MANIFEST["episodes"][path.stem]
    raw = path.read_bytes()
    blob = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
    if len(raw) != entry["bytes"] or blob != entry["git_blob_sha"]:
        raise ValueError("Public CRD3 source integrity failure")
    episode = json.loads(raw)
    return [{"turn": re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", " ".join(
        turn["UTTERANCES"]))).strip()} for turn in episode["TURNS"]]


def words(text):
    return re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE)


def has_terms(text, terms):
    normalized = " " + " ".join(words(text)) + " "
    return all(" " + " ".join(words(term)) + " " in normalized for term in terms)


def boundaries(items, stride):
    for end in range(stride, len(items) + stride, stride):
        yield min(end, len(items))


class NoteBook:
    """Compare-and-set AI operations against current revision and human ownership."""
    def __init__(self):
        self.rows = {}

    def propose(self, key, revision, text):
        current = self.rows.get(key)
        if current is None and revision is None:
            self.rows[key] = (1, "ai", text)
            return True
        if current is not None and current[:2] == (revision, "ai"):
            self.rows[key] = (revision + 1, "ai", text)
            return True
        return False

    def human(self, key, text):
        revision = self.rows[key][0] + 1
        self.rows[key] = (revision, "human" if text is not None else "deleted", text)


def render(messages, profile):
    # Fixed templates for the pinned Qwen artifacts, no system-role injection by client.
    if profile == "qwen25" and messages[0]["role"] != "system":
        messages = [{"role": "system", "content":
                     "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."}] + messages
    text = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
    suffix = "<think>\n\n</think>\n\n" if profile == "qwen35" else ""
    return text + "<|im_start|>assistant\n" + suffix


def check_capacity(tokenizer, profile, content, reserve, context):
    messages = [{"role": "user", "content": content}]
    total = len(tokenizer.encode(render(messages, profile), add_special_tokens=False).ids)
    if total + reserve > context:
        raise OverflowError("Full prompt plus generation reserve would overflow")
    return total


def replay(args, tokenizer, items, result):
    start = time.monotonic()
    notes = []
    end_previous = 0
    decisions = result["intervals"] = []
    stride = max(1, round(args.interval_s / args.turn_s))
    expected_terms = []
    content_prefix = INSTRUCTION
    for end in boundaries(items, stride):
        new = items[end_previous:end]
        content_prefix += "".join(f"[{i}] {row['turn']}\n"
                                  for i, row in enumerate(new, start=end_previous + 1))
        terms = [row["terms"] for row in new if "terms" in row]
        expected_terms.extend(terms)
        suffix = (f"\nNieuwe regels: {end_previous + 1}–{end}.\n"
                  f"Eerdere notities:\n{json.dumps(notes, ensure_ascii=False)}\n")
        decision = content_prefix + suffix
        if args.prompt_version == 2:
            decision += ("Nieuw fragment ter beoordeling:\n" +
                         "\n".join(row["turn"] for row in new) +
                         "\nSchrijf true bij concrete spelhandelingen, een ontdekking, "
                         "een afspraak, betaling of een expliciete correctie. "
                         "Schrijf false bij grappen, pauzes, snacks en opmerkingen over dobbelstenen. ")
        decision += ("Is er in de nieuwe regels een belangrijke nieuwe spelgebeurtenis of correctie? "
                     "Negeer losse grappen en pauzes. Antwoord exact met JSON {\"write\": true} "
                     "of {\"write\": false}.")
        try:
            count = check_capacity(tokenizer, args.profile, decision, DECISION_RESERVE, args.context)
        except OverflowError:
            result["overflow_at_turn"] = end
            return
        text, metrics = chat(args.base, args.model, decision, DECISION_RESERVE,
                             schema=DECISION_SCHEMA, timeout=args.request_timeout)
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        label = "INVALID"
        if isinstance(parsed, dict) and set(parsed) == {"write"} and type(parsed["write"]) is bool:
            label = "JA" if parsed["write"] else "NEE"
        row = {"turn": end, "replay_seconds": end * args.turn_s, "decision": label if
               label in ("JA", "NEE") else "INVALID", "prompt_tokens_calculated": count,
               "expected_write": bool(terms) if args.authored else None, "decision_metrics": metrics,
               "decision_token_count_matches": metrics["usage"].get("prompt_tokens") == count}
        decisions.append(row)
        if label == "JA":
            prompt = (content_prefix + suffix +
                      f"Geef uitsluitend een JSON-object met sleutel note. Schrijf daarin een "
                      f"{args.detail} feitelijke aanvulling of correctie over de nieuwe regels. "
                      "Gebruik de letterlijke namen en termen uit het transcript.")
            try:
                row["note_prompt_tokens_calculated"] = check_capacity(
                    tokenizer, args.profile, prompt, args.reserve, args.context)
            except OverflowError:
                result["overflow_at_turn"] = end
                return
            note, row["note_metrics"] = chat(args.base, args.model, prompt, args.reserve, schema=SCHEMA,
                                                  timeout=args.request_timeout)
            try:
                parsed = json.loads(note)
                if set(parsed) != {"note"} or not isinstance(parsed["note"], str):
                    raise ValueError("Invalid note structure")
                note = parsed["note"].strip()
            except (TypeError, ValueError):
                note = ""
            if note:
                duplicate = any(words(prior) == words(note) for prior in notes)
                row["duplicate_note"] = duplicate
                row["note_words"] = len(words(note))
                if not duplicate:
                    notes.append(note)
            row["valid_note"] = bool(note)
        work = metrics["seconds"] + row.get("note_metrics", {}).get("seconds", 0)
        previous_backlog = decisions[-2]["backlog_seconds"] if len(decisions) > 1 else 0
        row["backlog_seconds"] = max(0, previous_backlog + work - len(new) * args.turn_s)
        end_previous = end
    result.update({"wall_seconds": time.monotonic() - start, "accepted_notes": len(notes),
                   "decision_latency_s": percentiles([r["decision_metrics"]["seconds"] for r in decisions]),
                   "max_backlog_seconds": max((r["backlog_seconds"] for r in decisions), default=0)})
    if args.authored:
        tp = sum(r["decision"] == "JA" and r["expected_write"] for r in decisions)
        predicted = sum(r["decision"] == "JA" for r in decisions)
        expected = sum(r["expected_write"] for r in decisions)
        result["authored_score"] = {"true_positive": tp, "predicted_write": predicted,
                                    "expected_write": expected,
                                    "precision": tp / predicted if predicted else None,
                                    "recall": tp / expected if expected else None,
                                    "event_terms_found": sum(has_terms("\n".join(notes), t)
                                                             for t in expected_terms),
                                    "event_terms_total": len(expected_terms),
                                    "reference_type": "automatic literal-term check"}
        if args.inspect_authored:
            # Explicitly limited to the committed, fictional fixture.
            print(json.dumps({"authored_notes": notes}, ensure_ascii=False), file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--authored", action="store_true")
    source.add_argument("--crd3", type=Path)
    source.add_argument("--private-local-json", type=Path, help="Local-only [{turn: string}], no output text")
    parser.add_argument("--inspect-authored", action="store_true")
    parser.add_argument("--tokenizer", required=True, type=Path)
    parser.add_argument("--profile", choices=("qwen25", "qwen35"), default="qwen25")
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--detail", choices=("beknopte", "uitgebreide"), default="beknopte")
    parser.add_argument("--prompt-version", type=int, choices=(1, 2), default=1)
    parser.add_argument("--context", type=int, default=2048)
    parser.add_argument("--request-timeout", type=int, default=120)
    parser.add_argument("--reserve", type=int, default=96)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--turn-s", type=float, default=30)
    parser.add_argument("--interval-s", type=float, default=30)
    args = parser.parse_args()
    if args.turn_s <= 0 or args.interval_s <= 0 or args.reserve <= 0 or (args.limit is not None and args.limit < 1):
        parser.error("Use positive pacing, output reserve and turn limit.")
    if args.private_local_json:
        from inference import require_offline
        require_offline()
        path = args.private_local_json.resolve()
        if path.is_relative_to(HERE.resolve().parents[1]) or args.inspect_authored:
            parser.error("Private data must be outside this Git checkout and text inspection disabled.")
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(str(args.tokenizer))
    if args.crd3:
        items = verified_episode(args.crd3)
        workload = f"CRD3 {args.crd3.stem} {MANIFEST['episodes'][args.crd3.stem]['split']}"
    elif args.private_local_json:
        try:
            items = json.loads(args.private_local_json.read_text(encoding="utf-8"))
            items = [{"turn": row["turn"]} for row in items]
            if not all(isinstance(row["turn"], str) for row in items):
                raise ValueError
        except (OSError, KeyError, TypeError, ValueError):
            parser.error("Private fixture must be a readable JSON array of turn strings.")
        workload = "PRIVATE-01"
    else:
        items = json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))
        workload = "authored mixed Dutch/English"
    result = {"id": "notes-replay", "started_at": utc(), "workload": workload,
              "evidence": "measured-model-synthetic-pacing", "seed": 42, "profile": args.profile,
              "context_tokens": args.context, "note_output_reserve": args.reserve,
              "turn_seconds": args.turn_s, "interval_seconds": args.interval_s, "detail": args.detail,
              "prompt_version": args.prompt_version}
    try:
        replay(args, tokenizer, items[:args.limit], result)
        rows = result["intervals"]
        result["status"] = "PASS" if (rows and all(r["decision"] != "INVALID" and
            r.get("valid_note", True) for r in rows) and any(r.get("valid_note") for r in rows)
            and "overflow_at_turn" not in result) else "FAIL"
    except (RuntimeError, ValueError, OSError) as exc:
        result.update(status="FAIL", error_category=type(exc).__name__)
    if args.private_local_json:
        result.pop("intervals", None)
    emit(dict(result, finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
