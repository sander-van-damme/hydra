# Audio pipeline, runtime modules and failover

Status: agreed direction and research candidates, 2026-12-23. No browser performance or failover tests have been executed.

## Module boundaries

Hydra owns the UI, one session identity, task coordination, consent, shared state and resilience. Reuse existing code whenever practical: npm packages with pinned versions, pinned Git submodules where no stable package exists, or an upstream-tracking fork if Pooled cannot be cleanly integrated. Do not copy unlicensed code. Keep upstream changes reviewable and run integration tests when updating.

- PeerJS-compatible signaling: our Cloudflare Worker + SQLite-backed Durable Objects; no audio or model relay.
- Pooled: preferred distributed LLM engine and existing discovery/authenticated WebRTC mesh. Investigate consuming its transport and inventory interfaces from Hydra instead of rewriting them. If necessary add a narrowly scoped extension or maintain a fork with an upstream remote. Do not assume its private LLM message schemas constitute a general application message bus.
- Whisper large-v3: use a proven browser inference library (first benchmark Transformers.js / ONNX Runtime Web WebGPU and WASM). One active complete model per session. Do not shard Whisper or routinely parallelize different audio fragments; only revisit if real-time throughput or memory benchmarks demonstrate need. Pooled is intended for LLM layer sharding, not Whisper.
- Audio processing: one assigned device combines participating microphone streams into a single enhanced mono stream; independently replaceable and relocatable. Reuse a synchronization and multi-channel enhancement library if feasible.
- Hydra adapter/coordination: typed, versioned task and data interfaces, device capability/budget announcements, leases, status, replicated session state, and transport priorities.

Pooled actually supports inventory and peer transfer of cached model layer byte ranges (ai-inv, ai-wget/ai-wpart/ai-wack; 64 KB parts, bounded in-flight data). Investigate generalizing this to whole Whisper ONNX files, or reuse its chunk/backpressure logic. Do not assume arbitrary artifacts work with the current protocol. Add artifact revision and content verification; only redistribute permitted model files. Protect time-sensitive audio and inference messages from bulk file traffic.

Sources:
- https://pooled.run/docs/internals/protocol
- https://pooled.run/docs/rooms/downloads
- https://pooled.run/docs/rooms/recovery
- https://huggingface.co/onnx-community/whisper-large-v3-ONNX

## Failover requirements

- Assign one active ASR device after measuring sustained real-time factor, memory, startup time and concurrent load. A native Whisper run being faster than real time is promising but does not establish browser performance.
- Keep a second eligible ASR worker ready with the exact same model artifacts and parameters. Prefer preloading in RAM/GPU memory (warm standby) if a device's declared budget permits it without degrading LLM or the active ASR. Otherwise keep verified files cached on disk and report that recovery will require loading. Do not claim instant recovery for a cold standby.
- Replicate bounded recent audio and the last committed sample/time cursor plus transcription conditioning across devices. The standby replays the overlap since the last committed cursor and catches up. Preserve sequence IDs and deduplicate; prefer a brief delayed transcript over missing a sentence. Buffer raw channels on surviving devices too, subject to participant consent and retention limits, so a failed mixer cannot lose all audio.
- Graceful leave triggers immediate handover. Abrupt sleep, browser suspension, crash or network partition requires heartbeat/lease timeout; choose timeouts by testing. Use epoch/lease fencing and idempotent committed writes to prevent two workers from publishing competing or duplicate segments. Re-elect audio processing separately; degrade to one microphone when necessary.
- Pooled already handles departure of a layer-holding guest, re-deals layers when feasible, and supports host reload recovery. Its documentation says a closed host tab ends the room if it does not reconnect; automatic migration to a different host is not provided. Hydra session state and capture must survive LLM room loss. Investigate host migration/recreating an inference room and refeeding the complete transcript and notes, or an upstream extension. If remaining GPU budgets cannot fit the current LLM, select a smaller previously benchmarked model with the same engine, or pause AI notes while transcription and manual notes continue.
- Test: deliberate tab closures, sleeping laptops, Wi-Fi loss, host disappearance, mixer disappearance, duplicate join and reopening, simultaneous LLM generation, budget exhaustion. Measure detection + recovery latency, missing audio, duplicate transcript, memory use, note state consistency, and whether catch-up finishes. Never store private session recordings in the public repo.

## Multi-device audio: candidate implementations

The target is one multi-microphone enhanced mono signal containing all current speakers of interest, not a directional filter that suppresses other players as noise. Overlapping-speaker separation and speaker diarization are outside the first scope. Do not simply sum unsynchronized streams; maintain independent sample clocks, offsets, resampling, quality and missing-channel handling. A reference implementation may be offline or require porting; no verified complete, browser-ready ad-hoc multi-device enhancement package was identified.

| Project | What is reusable or valuable | Limitation |
| --- | --- | --- |
| [WASN (CN-UPB)](https://github.com/CN-UPB/WASN), Apache-2.0 | Real-time sample-time and sample-rate offset compensation with DXCP-PhaT and online coherence drift/resampling in an acoustic sensor network; strongest synchronization code candidate | RPi research demos, not a browser package; verify dependencies and extract portable algorithms |
| [CHiME-6 software](https://chimechallenge.github.io/chime6/track1_software.html) | Multi-device alignment, drift compensation and enhancement baseline, relevant meeting/dinner-party conditions | Offline baseline; benchmark/reference rather than direct live pipeline |
| [BeamformIt](https://github.com/xanguera/BeamformIt) | Multi-channel filter-and-sum beamforming without fixed array geometry | File-based C++ tool; streaming adaptation/WASM build and code license verification required before reuse |
| [beamformers](https://github.com/Enny1991/beamformers), MIT | Library with classic multi-channel beamforming algorithms for prototypes and comparison | Python, not browser-native or asynchronous by itself |
| [LABNet](https://github.com/Jokejiangv/LABNet) | Lightweight neural beamforming invariant to microphone count and geometry, real-time design | Research Python implementation; verify license, weights, streaming and independent-clock behavior before reuse |
| [Windowed Cross-Attention (Microsoft Research)](https://www.microsoft.com/en-us/research/publication/distributed-asynchronous-device-speech-enhancement-via-windowed-cross-attention/) | Explicitly addresses independent device clocks, offsets, dynamic microphone configurations, noisy reverberant multi-talker settings | Public paper; no verified reusable code/weights identified |
| [SAMbA](https://arxiv.org/abs/2307.16582) | Asynchronous ad-hoc microphone arrays, neural/spatial filtering | Research paper; no browser-compatible implementation verified |
| [Speech Enhancement Demonstrator (IWAENC 2026)](https://github.com/ifnspaml/Speech-Enhancement-Demonstrator), MIT | Browser AudioWorklet + ONNX Runtime Web (WebGPU/WASM) architecture, WebRTC and live waveform/spectrogram A/B | Not multi-mic fusion; models not bundled; server/signaling architecture not needed |
| [Jitsi RNNoise WASM](https://github.com/jitsi/rnnoise-wasm), Apache-2.0 wrapper | Existing browser-friendly single-channel noise suppression after fusion or for comparison | Not a beamformer or clock synchronizer; verify effect on Whisper and all speakers |

## Recommended audio feasibility tests

1. Collect synchronized-reference, synthetic or consented independent mic recordings with different positions, noise, voices, clocks, room echoes, channel dropouts and varying noise; never commit personal recordings.
2. Establish best-single-mic and adaptive microphone selection/crossfade baselines (selection is a comparison/fallback, not the desired final multi-channel fusion).
3. Test WASN-inspired continuous offset and drift estimation/resampling. Compare classical weighted delay/filter-and-sum with neural candidates, without assuming known microphone coordinates. Account for source movement and independently changing acoustic propagation delays. Preserve all relevant voices.
4. Choose one enhancement pipeline based on Whisper word error rate (including Dutch/English D&D terminology), missed utterances per speaker position, audible distortion, CPU/memory, and latency. Reuse algorithm implementations or portable existing libraries; deploy through AudioWorklet/worker as appropriate.
5. Transport microphone audio with explicit sample indices, per-device monotonic capture timestamps, clock mapping, bounded jitter buffer and tested backpressure. Compare raw PCM frames versus WebRTC audio streams: avoid independent automatic processing that harms coherent fusion; benchmark recording constraints and actual browser behavior. Keep the ASR-ready enhanced stream and bounded replay window accessible to failover devices.
6. Verify CPU and WebGPU browser paths on the actual laptops; suspend, unplug, and reconnect a microphone or worker during a simulated long session.
