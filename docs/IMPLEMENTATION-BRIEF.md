# Hydra implementation brief — start here

Status: DRAFT FOR OWNER REVIEW, 2026-12-23. This is the proposed entry point for a coding agent, not an instruction to build the complete application yet. Product decisions are listed in section 2; proposals are not approved requirements until the owner confirms them. When approved, the first execution task is Stage 0. Do not start implementation merely because this document exists.

## 1. Objective and fixed requirements

Build an original, local-first desktop companion for in-person tabletop role-playing sessions. A group joins one Hydra session and contributes microphone streams and/or compute. Hydra automatically captures, transcribes and makes useful, editable session notes as play unfolds. It also provides a small shared file workspace. No user should have to manage inference rooms, choose model layers, or routinely restart jobs.

Treat the following as requirements unless the owner explicitly revises them:

- Native-first, self-contained distribution for Windows, Linux and macOS: players launch an executable or application bundle. Web technologies for the UI are allowed; inference must not depend on a browser tab. Phones/browser clients are optional and not a requirement for laptop compute.
- One session identity independent of host, compute worker, and Pooled room lifetime. A participant joins once using an authenticated invitation, with microphone and contribution controls, device name and resource budget. Automatic reconnect, assignment, reallocation and recovery; no routine per-join approvals.
- Use one validated distributed inference engine, preferred checkpoint and ordered validated weight quantizations. Pooled native Node/Dawn is the first engine candidate; Qwen3.6-35B-A3B is the first large-model candidate, not an accepted default. Compare against the previous 4B and 9B candidates. Prefer reuse of upstream code and preserve attribution and a reviewable upstream base. No routine user-facing model/engine picker. Target 131,072 tokens including transcript, notes, system instructions and output allowance. Reserve full target at admission, reuse the growing 16-bit KV cache, no KV quantization in the first baseline. Never silently discard transcript to make it fit.
- Minimum normal three-device planning scenario: 38–40 GB collectively pledged; 6 GB provisional ASR and 4 GB provisional runtime/audio/safety reserve, 28–30 GB for LLM and KV. Also test 48 GB and 24 GB constrained. System-memory pledges are not GPU-memory guarantees. Validate per-device peak, working buffers, device loss, speed and thermal load.
- Keep full multilingual Whisper large-v3, one active native inference worker, failover on another eligible device. Compare previous faster-whisper CPU INT8 with full-precision/F16 weight routes; select one validated backend. Do not routinely distribute Whisper layers. Retain audio until its committed transcript cursor can safely advance under the approved retention policy.
- Multi-device microphone capture: align independent sample clocks, track rate drift, combine into one enhanced mono stream, reduce noise, preserve all speakers. Independently assigned mixer; degrade to one mic when necessary. Use existing algorithm libraries where possible, not uncorrected waveform addition. No speaker diarization or simultaneous-speaker separation in v1.
- Session: editable notes are primary, live transcript is secondary/collapsible, separate notes-only display works without a special projector device. The LLM decides whether a note is warranted from the cumulative transcript and existing accepted notes. The same model writes notes when warranted; configurable detail. AI can append and correct its own untouched text, but cannot overwrite human-edited text or resurrect human-deleted text, including under concurrent operations. UI displays a subtle inline style for protected spans with no intrusive status badge. Enforce at document-operation level, not just prompt level.
- Files: drag/drop files, pasted images and links, accessible from authorized session peers. Show actual transfer progress/availability and support retry, verification and explicit opening. No dedicated casting or virtual tabletop features.
- Devices: expressive original hand-drawn hydra heads representing each device, actual connected/working status, mic/compute consent, task assignment, measured usable resources, native acceleration feature checks and real progress. Color is never the sole status signal. No generic AI-dashboard styling or gratuitous visual indicators.
- Local recording, computation and storage. No cloud inference/data relay by default, telemetry not required, no paid infrastructure by default. Share only explicitly submitted files or consented microphone streams. Verify source/code/model/dataset licenses before redistribution. Never commit private recordings, personal transcripts, credentials, downloaded model weights, or bulk dataset copies to the public repository.

Current references in priority order:
1. This brief once owner-approved; approved changes recorded here and in decision records.
2. [Native inference](native-inference.md) for runtime candidates, context and memory math.
3. [Audio and failover](audio-and-failover.md) for resilience and candidate libraries.
4. [CRD3 benchmark](../benchmarks/crd3/README.md) for the public benchmark methodology.
5. [README](../README.md) for product direction.
6. [Browser research](browser-inference.md) is historical; do not revert native-first based on it.

## 2. Open product choices (owner approval required)

These are intentionally separated from technical experiments. Record the chosen value here before marking the relevant stage executable. Defaults below are recommendations, NOT decisions already made.

| ID | Choice | Recommended starting answer | Blocks |
| --- | --- | --- | --- |
| P1 | Scope and first deliverable | Stage 0 is a functional headless native compute/benchmark prototype plus a portable hardware test tool. Build the actual product in later stages; optional mobile clients wait. Agent can proceed autonomously after gates pass, but report hardware blockers rather than fake results. | Approval to start Stage 0 and to proceed beyond feasibility |
| P2 | Internet dependency after first model download | Require sessions and model sharing on the LAN to work without internet after artifacts are cached. If selected engine requires signaling, evaluate local discovery/locally hosted signaling before a free cloud Worker; never relay content through third parties by default. | Networking and runtime choice |
| P3 | Session storage and audio retention | Keep notes, transcript and shared files locally across application restarts; allow previous sessions to reopen and export. Keep raw microphone audio only as an explicitly bounded failover buffer by default, not as permanent recording. Decide retention/authorization/deletion policy and whether optional full recording is desired. | Session and audio data implementation |
| P4 | Language and granularity | Preserve spoken languages in transcript, notes in one session-selected language (default Dutch); low/normal/high note detail, normal default. Proposed default decision opportunity every 30 seconds when new speech exists, not a periodic forced summary. | Prompt and ASR benchmark acceptance |
| P5 | Session membership and end behavior | All participants may add/edit notes and share files. Leaving one's own device never ends the group session; a deliberate end action is distinct. Decide who may end/delete a group session and how this authority transfers when its holder leaves. Confirm destructive actions. | Session commands, permissions and persistence |
| P6 | Degraded compute and note quality bar | If the room cannot fit the pinned 35B even at its lowest validated quantization, permit an explicitly prevalidated smaller checkpoint (e.g. 9B) with a visible status, or choose to pause AI notes. Continue audio, transcript and manual notes regardless. Confirm acceptable note latency and sample note quality/density via owner review. | Runtime default and decision/note quality sign-off |

Hardware input is not a product preference: collect actual OS/architecture, CPU, GPU and driver IDs, available RAM and GPU memory, network connectivity and realistic resource ceilings for the normal three laptops plus optional devices. A diagnostic tool should collect these with consent and write local reports for reproducible selection. Do not ask the owner to pick a framework, codec, wire format, sync algorithm, GPU API, installer or inference precision solely based on speculation.

Approval record: P1–P6 pending. Stage 0 is ready to specify in detail, but authorization to execute it has not yet been given by this document.

## 3. Execution contract for the coding agent

- Read repository instructions and reference docs first. Confirm the working-tree state; do not overwrite unrelated work. Keep each milestone independently runnable and tested.
- Prefer adapting a demonstrated upstream implementation over rebuilding infrastructure. Pin repositories, revisions, artifact hashes and runtime versions in dependency and model manifests. Preserve license/notice files. Use a fork or a pinned adapter when changes are necessary; preserve separable Hydra-owned code. No unlicensed copying.
- Make technical choices autonomously when evidence suffices. For each consequential choice (runtime, packaging stack, transport, ASR backend, mixer, persistence), record candidates, reproducible tests, measured results, limitations, selection, and why rejected candidates failed. Do not repeatedly research alternatives that cannot affect a decision.
- For any claimed support, separate actual measured behavior, simulation/unit testing, vendor/upstream claims and untested assumptions. No fabricated benchmark results, no mock inference marked as functional inference, no GPU support inferred only from OS or available RAM.
- If hardware/network access is missing, build the test harness and automated fixtures, supply exact invocation and expected output, and leave the dependent gate explicitly BLOCKED. Ask the owner only for the specific data, hardware action or product decision that unblocks progress. Do not silently relax the requirement or choose an unrelated architecture.
- Tests must run without live microphones, private recordings or downloaded multi-GB weights for normal CI. Real-model/hardware tests are explicit opt-in integration runs. No claims that CI proves cross-device GPU compatibility. Avoid publishing personal device identifiers, recordings or tokens with public reports.
- Define stable typed, versioned interfaces around session, device capabilities, audio, inference, document ops and asset transfer. Modules must be independently replaceable and testable; external engines never own authoritative session state.
- At each stage produce a runnable artifact, instructions, automated tests, structured measurements where applicable, decision records and a report of PASS/FAIL/BLOCKED. Update this brief and README status; never call a stage complete on a mock demo alone.

## 4. Stage 0 — native inference feasibility and benchmark kit

This is the recommended first assignment. Do not build the finished UI, private-session recording workflow, multi-mic fusion, installer for the entire product, or production hosting in Stage 0.

### 0A. Reproducible tooling and hardware baseline

1. Set up a small experiment/benchmark runner decoupled from a future UI. Provide commands documented from a clean checkout, pin toolchain and exact upstream candidate revisions, and add offline fixtures/tests.
2. Prove the existing CRD3 preparation/import using at least the two pinned pilot episodes when network access permits; compute exact tokenizer counts with the selected model tokenizer revision. Preserve test/validation disjointness and reference summaries separately. Include a small locally authored synthetic Dutch/mixed-English dialogue with manually identified reference events; no private source data.
3. Provide a locally runnable hardware diagnostic that reports OS, CPU, GPU/backend, capability and relevant memory counters, native load and inference smoke results, budget, timings and error diagnostics. Test safe allocation with bounded budgets and real inference; avoid aggressive allocation until a GPU crashes. Document one command or launch action per OS and a JSON report schema. Produce self-contained probe artifacts where build tooling/platform runners permit; mark unavailable platform builds explicitly.
4. Report actual available hardware, and ask owner to run the probe on the three laptops if those machines are outside the agent's environment.

### 0B. Distributed engine

1. First inspect and pin Pooled native CLI/engine. Attempt a native host and native peer on two distinct devices; verify that both actually hold assigned layers and perform useful inference. Test 1-device baseline when feasible, then three-device profile. Measure direct local network throughput/latency and smoke inference on Windows, Linux and macOS; do not require a browser.
2. Test authenticated join/reconnect, ability to programmatically set budgets/context, layer and per-layer cache placement, model artifact integrity/caching, full native deployment prerequisites, and support for 16-bit KV and adaptive weight artifacts. Record limitations. Do not assume auto-redeal, host migration, alternate quantizations, CPU fallback, or offline discovery are supported.
3. If Pooled cannot meet a required criterion and a bounded adapter/fork cannot remedy it, compare a native llama.cpp RPC proof of concept (secure transport needed; raw RPC must not be exposed) or another justified viable candidate. Select one engine, not a permanent engine matrix. If neither candidate works on actual hardware, report blocker plus specific next experiment.
4. Test disconnect during prefill/decode, reconnect, reuse of available model shards, recovery without losing source text, and fail under closed-room/insufficient-resource conditions. The engine is not authoritative storage.

### 0C. Candidate models and cumulative-context test

1. Test the previous Qwen3.5 4B comparison when available, Qwen3.5 9B, and Qwen3.6 35B-A3B Q4 as primary distributed candidate. Test higher validated weights for expanded room budgets and lower variants if needed. Only benchmark artifacts supported by the selected candidate engine; document unsupported ones. Never infer quality or real speed from parameter count.
2. Build a deterministic transcript-replay workload: append text chronologically, use constant prompt prefix where supported, request a binary note/no-note decision on new material at configurable intervals, then request structured note operations when warranted. Test reuse of persistent prefix, rollback/fork of transient requests, and rebuilding context after worker loss or weight change. Disable thinking for binary decisions when supported; test exact output tokens/validity rather than assume both labels are single tokens.
3. Measure 32K/64K/128K configurations and actual filled input lengths. 128K setting alone is not proof of effective 128K inference. Use real full episodes, a declared extension for stress beyond their length, and retain known facts at beginning/middle/end. Count transcript + instructions + notes + reserved new tokens; never truncate without disclosure.
4. Record machine and per-device placement/peak CPU RAM and GPU memory, cache bytes/type and reuse, model load/rebuild time, prefill/decode throughput, decision latency, note latency/backlog, long-context recall and thermal behavior. Compare same configuration on one versus multiple peers where it fits. Run normal 38–40 GB, expanded 48 GB, and constrained 24 GB scenarios with realistic ASR allowance, plus loss of a large contributor. Validate with concurrent ASR later; reserve is not a measurement.
5. Score note quality on training/validation fixtures and frozen held-out CRD3 episodes, evaluating missed reference events, invented facts, naming errors, duplication, unsupported corrections and useful density. Human review of sample results is essential; generic benchmark scores and ROUGE are insufficient. Do not leak reference summaries into prompts. Keep full text local, publish only permitted metrics or examples.
6. Pin the preferred engine/checkpoint/artifacts and default context only after measured evidence. Select an ordered set of quantizations based on quality and end-to-end performance under headroom. Keep the 16-bit cache; do not switch to a different checkpoint without the approved fallback policy. On a quantization switch rebuild compatible inference state; do not assume cached KV remains valid.

### 0D. Stage 0 exit gate

Deliver a repeatable native multi-device test tool, its documented commands/artifacts, versioned configuration/model manifest, benchmark results and one decision record (engine, checkpoint, quantization ladder, context, packaging prerequisites, failures). Provide raw numerical results in a structured machine-readable format plus a human-readable report. Mandatory evidence:
- Real native inference on at least two computers with verified layer placement, plus a credible plan or actual proof of third-device and all target OS support. All required real three-device/platform evidence must be collected before claiming normal-session feasibility.
- Actual 128K-capable configuration with full-length stress run and retained early/late facts; no hidden truncation. Exact token counts and measured peaks. The selected normal profile must fit verified budgets and leave approved reserves; a mathematical estimate is not pass evidence.
- Time to decision/note and quality/density demonstrated on replay; no unbounded note queue over a realistic 4–5h-equivalent cumulative workload. Prompt/quant/model selection justified against the baseline. The owner must confirm the qualitative acceptance bar and latency target (P6) before final selection.
- Worker-loss/rejoin behavior demonstrated; transcript retained and inference either recovers or enters defined degraded state. Not enough memory must be reported, not cause silent partial context.
- List remaining blockers; mark each platform, model and test as PASS/FAIL/BLOCKED. If external hardware is the only blocker, deliver the probe and its exact test instructions. Proceed to full product only after required gates and relevant P1–P6 are resolved.

## 5. Subsequent implementation stages (scope boundaries, not yet executable)

### Stage 1 — shared native session and packaging

Build a minimal native multiplatform shell, authenticated discovery/join and an independently persistent session store. Give devices stable IDs, capabilities and separate mic/compute consent. Define typed messages and coordinator leases/fencing, durable ordered transcript segments, idempotent jobs and file manifests. Use a short UX invite only with a real authorization secret; no routine approval prompts. Keep computational host replaceable; a disconnected host cannot erase the room. Test temporary wifi loss, host disappearance, reconnect, duplicate messages and abrupt process restart. Demonstrate Windows/macOS/Linux bundles and local-first setup consistent with P2. Include synthetic multi-process integration tests.

### Stage 2 — live audio and Whisper

Capture independent PCM streams with sample indices and monotonic device timestamps; track offset/rate drift, align/correct clocks, perform adaptive fusion and noise suppression, output one ASR-compatible mono signal. Compare candidates in audio research against best-single-mic and mic-selection baselines with LibriWASN/consented or authored tests. Select one based on transcript WER, fantasy names, intelligibility for all speakers, sustained latency and resource usage. Do not optimize subjective sound alone. Test asynchronous clocks, dropouts, moving speakers, overlaps and mixer migration.

Benchmark full-precision large-v3 native route versus old INT8 baseline and choose one. Perform sustained streaming, bounded queue, overlap deduplication and conditioning across fragments. Persist committed cursor and replicate bounded recent audio according to P3. Transfer ASR lease to eligible standby; report warm versus cold latency. LLM/mixer failure must not discard buffered or committed audio. Provisional target for owner confirmation: ASR sustained faster than real time with margin (RTF <= 0.8), no growing backlog. Verify real live microphone and concurrent compute tests.

### Stage 3 — live AI notes and collaborative editor

Implement cumulative transcript and decision/note pipeline using Stage 0 engine adapter. Decision requests triggered by new material, not forced periodic summaries; implement configurable detail and prompt versioning. Notes as stable document operations with provenance and protected human spans. LLM proposes structured ops; validate/apply only if current target is untouched AI-owned or insert is permitted. Preserve edits and deletions under concurrent updates/retry. If invalid/stale, reject or refetch/replan; never overwrite. Show readable single note surface with subtle inline human style. Tests for conflicting human/AI edits, deletion/resurrection, transcript corrections, duplicate jobs, frozen prefix stability, context exhaustion and degraded AI while manual editing continues.

### Stage 4 — files and product experience

Session/Files/Devices navigation. Join/create + mic/compute toggles + start; auto resource allocation and meaningful status. Implement transfer, local integrity verification, cache and retry/resume; only explicitly shared files, no implicit filesystem access. Show availability and progress; no dedicated casting. Notes-only fullscreen/compact window with readable typography. Hand-drawn original expressive hydra heads with personality unrelated to assigned tasks and accessible status labels. No imitation of proprietary interfaces. Verify layout on small laptop displays, different OS scaling and keyboard navigation. Provide notes/transcript/export/archive behavior approved in P3. Optional phone/browser mode is post-v1 unless owner specifically prioritizes it.

### Stage 5 — release and full-session verification

Run the actual three-device setup through a 4–5h-equivalent session and at least one real live rehearsal with consent; record aggregate metrics for sustained use, power/thermal behavior, note and transcript quality, recovery, edit correctness and file transfers. Fail one device from each role and lose wifi briefly. Test install/upgrade/cache reuse, graceful shutdown, reopening/exports and no leaks of transcript/private material to unexpected endpoints. Package one native application per OS with explicit model revision/download estimates, support diagnostics and clear fallback states. Finish only when agreed acceptance criteria are met; list limitations honestly.

## 6. Handoff prompt (use only after approving Stage 0)

> Read `docs/IMPLEMENTATION-BRIEF.md`, the referenced documents and the repository instructions. Execute Stage 0 as specified, using existing upstream code before reinventing components. Produce the runnable hardware/benchmark tool, reproducible evidence, decision record, tests and report. Do not begin the finished application or claim an untested device is supported. Self-resolve engineering questions when possible; if product choices or access to actual hardware prevent a gate, continue with independent work and report the exact blocker and next action. Follow privacy and licensing constraints. Stop at the Stage 0 exit gate unless explicitly authorized to proceed.

