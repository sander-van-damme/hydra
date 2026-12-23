# CRD3 benchmark corpus

[CRD3](https://github.com/RevanthRameshkumar/CRD3) is a published Dungeons & Dragons dialogue/summarization dataset containing 159 episodes and reference summaries. See [Rameshkumar & Bailey, ACL 2020](https://aclanthology.org/2020.acl-main.459/). Upstream declares CC BY-SA 4.0; preserve attribution and applicable terms. The original source includes contributions from Critical Role, CRTranscript and the Critical Role Wiki. Data and derived transcripts are not relicensed as Hydra code.

The pinned source commit is `7fd4515eea411f0f9c5d0a03a8b6b8b2da464e81`. The [manifest](manifest.json) records every cleaned episode's source path, byte size, Git blob digest and the original train/validation/test assignment. Download on demand instead of making Hydra's public Git repository a duplicate of the corpus. Downloaded data and derived files are ignored by Git by default. No personal session recordings are included.

## Prepare

From the repository root (Python 3, internet access):

```sh
python benchmarks/crd3/prepare.py
python benchmarks/crd3/prepare.py --split test
python benchmarks/crd3/prepare.py --all
```

By default only the two long pilot episodes are prepared. The script verifies upstream bytes, preserves the source JSON, writes a speaker-label-free transcript and a separate reference-summary JSON, records attribution and prints the counts. The full episode summaries are not model input. The original aligned summary chunks are available separately in the pinned upstream repository.

For exact context sizing with a chosen tokenizer (does not download model weights):

```sh
python -m pip install tokenizers
python benchmarks/crd3/prepare.py --tokenizer Qwen/Qwen3.5-9B
```

Set `--tokenizer-revision` for repeatable token counts. Count the complete rendered Hydra prompt, existing notes and generation allowance separately; raw transcript token counts alone are insufficient.

## Initial measured samples

| Episode | Words | Characters | Turns |
|---|---:|---:|---:|
| C2E012 (Midnight Espionage) | 39,716 | 209,986 | 3,234 |
| C1E114 (Vecna, the Ascended) | 40,388 | 212,488 | 3,689 |

Counts computed on the dialogue with bracketed annotations removed and whitespace normalized. C2E012 podcast length is about 4h08; C1E114 gameplay is about 5h09, with a longer total broadcast. Earlier token estimates of ~52–61K were not exact tokenizer measurements. Both pilots belong to CRD3's training split: use them for performance and engineering development, not as held-out quality evidence.

## Benchmark protocol

- Replay complete dialogue chronologically at synthetic pacing (turn index is not a recording timestamp). Build the transcript cumulatively, make note/no-note decisions at fixed replay intervals, and score incremental notes against reference summaries plus manual event/character/fact checks. Keep reference summaries out of all prompts.
- Measure omissions, hallucinations, duplication, character/name accuracy, corrections, human-edit protection, decision precision/recall against annotated note-worthy boundaries and user-selectable detail. Reference summaries are not perfect ground truth or directly equivalent to live note timing.
- Preserve the original held-out split; tune on training/validation, lock prompts and artifacts before test evaluation. Check possible pretraining contamination; benchmark locally produced or consented Dutch and mixed Dutch/English audio/text separately.
- Measure prefill, decode, time to a one-token decision, cache reuse, peak per-device and aggregate memory, recovery after worker loss, and end-to-end delay at 32K, 64K, and 128K context. Compare one and several devices. Never upload private recordings to the public repository.
