# Hydra

**Many heads. One shared memory.**

Hydra is a native-first, local-first workspace for in-person tabletop role-playing sessions. The devices around a table cooperate to capture clearer audio, run local AI, maintain shared session notes, and exchange files. Each connected device is a head of the Hydra.

> Project status: design and feasibility research. The application is not implemented yet. See the draft [implementation brief and coding-agent handoff](docs/IMPLEMENTATION-BRIEF.md) for open owner decisions, execution stages and feasibility gates.

## Product direction

- **Session** — editable live session notes are the primary experience. A secondary, collapsible transcript stream shows what is being captured. Provide a distraction-free notes-only view suitable for a separate display or existing overlay.
- **Files** — a shared drop zone for files, pasted images and links. Participants can browse, open and save items on any connected device. No dedicated projector casting or battlemap integration.
- **Devices** — show participating devices, microphone status, loaded models and tasks, verified native acceleration/CPU capability, usable memory, processing speed and queue status. Allow users to opt in to audio and compute independently and set best-effort resource budgets.

## Visual identity

Original hand-drawn hydra illustrations, expressive dragon heads and an ink-and-paper visual language. Give devices distinct, playful personalities (curious, grumpy, smiling, mischievous); assignment and connectivity determine their activity, not their personality. Use restrained motion and legible typography. The notes must remain readable and calm; no generic AI-dashboard styling or gratuitous visual indicators. Communicate important statuses through text or shape as well as color.

Human edits are part of the note itself, with a subtle inline background or typographic treatment. AI may append material and correct its own untouched text, but must never overwrite human-edited or human-deleted content. Enforce protection at the document-operation level, including concurrent edits; visual styling alone is insufficient.

## Architecture direction

- Self-contained native desktop applications for Windows, Linux and macOS, with authenticated local sessions and a secret invite/link or QR, no routine host approval prompt and no cloud inference or audio/data relay by default. Prefer Pooled's native transport if feasible; evaluate LAN discovery and retain the researched self-hosted PeerJS-compatible Worker only if the selected transport requires signaling.
- Multi-device microphone capture, continuous synchronization and clock-drift correction, adaptive beamforming and noise reduction, producing one enhanced audio stream on an assigned processing device. Reuse an existing audio engine or algorithm library where practical; reassign on failure and degrade gracefully if a channel disappears. Speaker diarization and overlapping-speaker separation are out of scope initially.
- Full Whisper large-v3 for speech recognition on one active native device, with eligible warm/cold standby. Compare existing faster-whisper CPU INT8 with native full-precision routes for accuracy and real-time speed. Buffer recent audio and checkpoint committed transcript position. No routine distributed Whisper sharding initially.
- One distributed local language model initially performs both the note/no-note decision and generation, with configurable detail. Target 128K full session context, retain and reuse the 16-bit KV cache while inference is active, and keep the transcript independently durable. Select one preferred model checkpoint through task-specific benchmarks, with an ordered set of validated weight quantizations. Automatically choose the highest suitable tested profile that fits the room's verified budgets and full-session context, without a model picker.
- Use [Pooled](https://github.com/Nehanth/pooled) native Node/Dawn distributed worker as the first integration candidate; verify compatibility and memory on actual heterogeneous devices. An upstream-tracking fork remains preferred if adaptation is needed. Compare native alternatives only if necessary, select one engine, and keep reusable engine/transport boundaries. Automatically allocate, recover and re-deal layers under verified budgets, without a routine model chooser or user-managed restarts. Session lifetime must be independent of inference rooms.
- Collaborative note and transcript state, and locally cached shared files; design for reconnects, persistence and export. Small files may synchronize eagerly; large files can be fetched on demand. Do not expose unshared files or private game material.
- Optional phone/browser spectator or microphone-only mode. Screen-locked background capture remains a feasibility question. Laptop compute does not require a browser.

## Initial milestones

1. Native distributed inference feasibility, hardware/memory and failover tests, and reproducible [CRD3](benchmarks/crd3/README.md) plus synthetic/consent-safe Dutch note-quality benchmarks.
2. Session joining, authenticated local device connections and capability reporting.
3. Virtual microphone and real-time Whisper pipeline.
4. Context-aware AI notes, collaborative editing and protected human content.
5. Shared files and notes-only display.
6. Resilience, long-session testing and visual polish.

See [Native-first distributed inference](docs/native-inference.md) for the current model, memory, runtime and ASR direction, [CRD3 benchmark](benchmarks/crd3/README.md) for the pinned public dataset integration, [Browser inference research](docs/browser-inference.md) for historical feasibility findings, and [Audio pipeline and failover](docs/audio-and-failover.md) for the audio modules and resilience plan.

## Privacy and project boundaries

This is a clean public project. Do not commit raw private recordings, personal transcripts, credentials, or confidential benchmark fixtures. Use only synthetic or explicitly publishable examples in the repository. Public benchmark corpora are downloaded on demand from pinned attributed sources; generated copies should remain outside Git. Keep any private evaluations separate and report aggregate results when appropriate.

Hydra complements existing tabletop tools; it is not intended to become a full virtual tabletop.
