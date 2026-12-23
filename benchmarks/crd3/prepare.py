#!/usr/bin/env python3
"""Prepare pinned CRD3 episodes locally; no model weights or data committed."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
MANIFEST = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))


def blob_sha(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


def transcript(episode):
    # Match the word-count convention in README: no names, annotations or metadata.
    text = " ".join(line for turn in episode["TURNS"] for line in turn["UTTERANCES"])
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", text)).strip()


def fetch_episode(episode_id, destination):
    info = MANIFEST["episodes"][episode_id]
    raw = destination / (episode_id + ".json")
    if raw.exists():
        data = raw.read_bytes()
    else:
        path = quote(info["path"], safe="/")
        url = (
            "https://raw.githubusercontent.com/RevanthRameshkumar/CRD3/"
            + MANIFEST["revision"] + "/" + path
        )
        with urlopen(Request(url, headers={"User-Agent": "Hydra-CRD3-benchmark"}), timeout=60) as response:
            data = response.read()
    if len(data) != info["bytes"] or blob_sha(data) != info["git_blob_sha"]:
        raise ValueError(f"{episode_id}: source integrity check failed; delete invalid cached file and retry")
    if not raw.exists():
        raw.write_bytes(data)
    episode = json.loads(data)
    text = transcript(episode)
    (destination / (episode_id + ".txt")).write_text(text, encoding="utf-8")
    (destination / (episode_id + ".reference.json")).write_text(
        json.dumps(episode["METADATA"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return text, len(episode["TURNS"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--episode", action="append", choices=sorted(MANIFEST["episodes"]))
    group.add_argument("--split", choices=["train", "validation", "test"])
    group.add_argument("--all", action="store_true")
    parser.add_argument("--output", type=Path, default=HERE / "data")
    parser.add_argument("--tokenizer", help="Optional Hugging Face tokenizer ID (requires pip install tokenizers)")
    parser.add_argument("--tokenizer-revision", help="Pin tokenizer revision for repeatable results")
    args = parser.parse_args()
    if args.all:
        ids = sorted(MANIFEST["episodes"])
    elif args.split:
        ids = sorted(k for k, v in MANIFEST["episodes"].items() if v["split"] == args.split)
    else:
        ids = args.episode or MANIFEST["pilot"]
    tokenizer = None
    if args.tokenizer:
        from tokenizers import Tokenizer
        opts = {"revision": args.tokenizer_revision} if args.tokenizer_revision else {}
        tokenizer = Tokenizer.from_pretrained(args.tokenizer, **opts)
    args.output.mkdir(parents=True, exist_ok=True)
    attribution = {
        "source": MANIFEST["repository"],
        "revision": MANIFEST["revision"],
        "license": MANIFEST["declared_data_license"],
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "citation": MANIFEST["citation"],
        "changes": "Transcript text joined; bracketed annotations and speaker labels excluded; whitespace normalized.",
    }
    (args.output / "ATTRIBUTION.json").write_text(json.dumps(attribution, indent=2) + "\n", encoding="utf-8")
    for episode_id in ids:
        text, turns = fetch_episode(episode_id, args.output)
        result = {
            "episode": episode_id, "split": MANIFEST["episodes"][episode_id]["split"],
            "words": len(text.split()), "characters": len(text), "turns": turns,
        }
        if tokenizer is not None:
            result["tokenizer"] = args.tokenizer
            result["tokenizer_revision"] = args.tokenizer_revision
            result["tokens"] = len(tokenizer.encode(text, add_special_tokens=False).ids)
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
