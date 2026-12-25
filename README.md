# Hydra

**Many heads. One shared memory.**

Hydra is a native-first, local-first workspace for in-person tabletop role-playing sessions. The devices around a table cooperate to capture clearer audio, run local AI, maintain shared session notes, and exchange files. Each connected device is a head of the Hydra.

> Project status: [Feasibility sprint 4](docs/FEASIBILITY-SPRINT-4.md) is the current assignment. One WebRTC data plane and real browser inference are mandatory, including browser-only and mixed distributed inference. Skippy is a candidate, not qualified; reject it if the browser path is impractical and evaluate Pooled or other suitable single-engine alternatives (CPU-only support remains required). See the [sprint 2 results](docs/FEASIBILITY-SPRINT-2-RESULTS.md), [sprint 3 assignment](docs/FEASIBILITY-SPRINT-3.md), [reproduction kit](benchmarks/feasibility/README.md) and [implementation brief](docs/IMPLEMENTATION-BRIEF.md).

## Product direction

- **Session** — editable live session notes are the primary experience. No transcript viewer; show content-free capture/transcription status. Start note-taking, pause/resume, and confirm erase/reset are the shared controls. Optional editable Extra context pasted from prior wiki notes, retained until erase/reset; output language is a free-text setting defaulting to Nederlands. Provide a distraction-free notes-only view suitable for a separate display or existing overlay.
- **Files** — a shared drop zone for files, pasted images and links. Participants can browse, open and save items on any connected device. No dedicated projector casting or battlemap integration.
- **Devices** — show participating devices, microphone status, loaded models and tasks, verified native acceleration/CPU capability, usable memory, processing speed and queue status. Allow users to opt in to audio and compute independently and set best-effort resource budgets.

## Visual identity

Original hand-drawn hydra illustrations, expressive dragon heads and an ink-and-paper visual language. Give devices distinct, playful personalities (curious, grumpy, smiling, mischievous); assignment and connectivity determine their activity, not their personality. Use restrained motion and legible typography. The notes must remain readable and calm; no generic AI-dashboard styling or gratuitous visual indicators. Communicate important statuses through text or shape as well as color.

Human edits are part of the note itself, with a subtle inline background or typographic treatment. AI may append material and correct its own untouched text, but must never overwrite human-edited or human-deleted content. Enforce protection at the document-operation level, including concurrent edits; visual styling alone is insufficient.

## Architecture direction

- Self-contained native desktop applications for Windows, Linux and macOS, with a permanent reusable authenticated room, convenient eight-digit first-join code and securely cached device credentials, no routine host approval. Work on the LAN without internet once required model artifacts are cached. No cloud inference or audio/data relay. Use one authenticated WebRTC data plane for all native/browser application payloads; signalling-only cloud bootstrap may assist but must not prevent offline operation.
- Multi-device microphone capture, continuous synchronization and clock-drift correction, adaptive beamforming and noise reduction, producing one enhanced audio stream on an assigned processing device. Reuse an existing audio engine or algorithm library where practical; reassign on failure and degrade gracefully if a channel disappears. Speaker diarization and overlapping-speaker separation are out of scope initially.
- Full Whisper large-v3 for speech recognition on one active native device, with eligible warm/cold standby. Compare existing faster-whisper CPU INT8 with native full-precision routes for accuracy and real-time speed. Buffer recent audio and maintain the committed sample cursor only in volatile active state; never retain an audio recording. No routine distributed Whisper sharding initially.
- One distributed local language model initially performs both the note/no-note decision and generation, with configurable detail. Target 128K full session context, retain and reuse the 16-bit KV cache while inference is active, and keep the cumulative transcript independently replicated in memory only. Test lower KV precision as emergency fallback. Select one preferred model checkpoint through task-specific benchmarks, with an ordered set of validated weight quantizations. Automatically choose the highest suitable tested profile that fits the room's verified budgets and full-session context, without requiring a manual model choice. Show actual model and vetted alternatives, and fall back automatically to a smaller validated Qwen checkpoint when necessary.
- Evaluate [Skippy](https://github.com/Mesh-LLM/skippy) as the single heterogeneous distributed inference engine, pending mandatory browser and physical qualification. Test [Mesh LLM](https://github.com/Mesh-LLM/mesh-llm) as the modular network and plugin foundation; it uses Skippy internally. Prima.cpp is a historical comparator, not a second production runtime. CPU-only operation, native Windows/Linux/macOS and arbitrary multi-device splits are required. Test WebRTC transport abstraction/adapters and keep engine/transport boundaries. Automatically allocate, recover and rebuild layer stages under verified budgets, without a routine model chooser or user-managed restarts. Session lifetime must be independent of inference rooms.
- Collaborative notes and locally cached shared files persist until Destroy session; original audio, live transcript and KV are ephemeral RAM-only state. Pausing preserves active transcript; closing every app loses volatile copies. No historical session management or transcript/audio export. Destroy session clears room content, including extra context, and reuses the room identity and authentication. See [room and private data lifecycle](docs/session-data-lifecycle.md) for reset, offline peers and confirmed lifecycle. See [context management](docs/context-management.md) for the proposed context-overflow strategy. Small files may synchronize eagerly; large ones on demand. Do not expose unshared files or private game material.
- One shared core and web-technology UI with a native desktop package and a browser target. A mobile browser must be able to join the same authenticated room without installation, contribute microphone audio, view/edit notes and share files. Real browser LLM compute, including browser-only and mixed distributed inference, is mandatory through the same engine, without a second inference stack. CPU fallback and WebGPU acceleration are target capabilities. If Skippy cannot support a practical browser path, reject it and evaluate Pooled or another viable candidate. Screen-locked background capture is an explicit feasibility question, not a promise. Use secure-context microphone capture and prove offline LAN browser joining.

## Initial milestones

1. Native distributed inference feasibility, hardware/memory and failover tests, and reproducible [CRD3](benchmarks/crd3/README.md) plus synthetic/consent-safe Dutch note-quality benchmarks.
2. Session joining, authenticated local device connections and capability reporting.
3. Virtual microphone and real-time Whisper pipeline.
4. Context-aware AI notes, collaborative editing and protected human content.
5. Shared files and notes-only display.
6. Resilience, long-session testing and visual polish.

See [Native-first distributed inference](docs/native-inference.md) for the current model, memory, runtime and ASR direction, [CRD3 benchmark](benchmarks/crd3/README.md) for the pinned public dataset integration, [Browser inference research](docs/browser-inference.md) for historical feasibility findings, and [Audio pipeline and failover](docs/audio-and-failover.md) for the audio modules and resilience plan. See [Communication and orchestration](docs/network-and-orchestration.md) for the modular network-layer research, native mesh and browser/native interoperability research and transport benchmark proposal.

## Privacy and project boundaries

This is a clean public project. Do not commit raw private recordings, personal transcripts, credentials, or confidential benchmark fixtures. Use only synthetic or explicitly publishable examples in the repository. Public benchmark corpora are downloaded on demand from pinned attributed sources; generated copies should remain outside Git. Keep any private evaluations separate and report aggregate results when appropriate.

Hydra complements existing tabletop tools; it is not intended to become a full virtual tabletop.
