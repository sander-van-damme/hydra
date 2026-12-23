# Hydra

**Many heads. One shared memory.**

Hydra is a browser-first, local-first workspace for in-person tabletop role-playing sessions. The devices around a table cooperate to capture clearer audio, run local AI, maintain shared session notes, and exchange files. Each connected device is a head of the Hydra.

> Project status: design and feasibility research. The application is not implemented yet.

## Product direction

- **Session** — editable live session notes are the primary experience. A secondary, collapsible transcript stream shows what is being captured. Provide a distraction-free notes-only view suitable for a separate display or existing overlay.
- **Files** — a shared drop zone for files, pasted images and links. Participants can browse, open and save items on any connected device. No dedicated projector casting or battlemap integration.
- **Devices** — show participating devices, microphone status, loaded models and tasks, verified WebGPU capability, CPU fallback availability, processing speed and queue status. Allow users to opt in to audio and compute independently and set best-effort resource budgets.

## Visual identity

Original hand-drawn hydra illustrations, expressive dragon heads and an ink-and-paper visual language. Give devices distinct, playful personalities (curious, grumpy, smiling, mischievous); assignment and connectivity determine their activity, not their personality. Use restrained motion and legible typography. The notes must remain readable and calm; no generic AI-dashboard styling or gratuitous visual indicators. Communicate important statuses through text or shape as well as color.

Human edits are part of the note itself, with a subtle inline background or typographic treatment. AI may append material and correct its own untouched text, but must never overwrite human-edited or human-deleted content. Enforce protection at the document-operation level, including concurrent edits; visual styling alone is insufficient.

## Architecture direction

- Browser-first joining on heterogeneous devices; authenticated WebRTC sessions with a secret invite/link or QR and no routine host approval prompt, with no cloud inference or audio/data relay by default. Self-host PeerJS-compatible signaling on Cloudflare Workers Free using SQLite-backed Durable Objects; direct peer connections remain the data path.
- Multi-device microphone capture, continuous synchronization and clock-drift correction, adaptive beamforming and noise reduction, producing one enhanced audio stream on an assigned processing device. Reuse an existing audio engine or algorithm library where practical; reassign on failure and degrade gracefully if a channel disappears. Speaker diarization and overlapping-speaker separation are out of scope initially.
- Whisper large-v3 for speech recognition on one active device, with a second capable device preloading the model when resource budgets allow. Buffer recent audio and checkpoint committed transcript position for automatic failover. Test accelerated WebGPU and CPU/WASM variants, preserving the existing model quality as a reference. No distributed Whisper sharding initially.
- One local language model initially performs both the note/no-note decision and generation, with configurable detail. Prefer full transcript context when feasible; test prefix/KV-cache reuse and memory-safe alternatives. Select the model through task-specific benchmarks, not general leaderboards.
- Use [Pooled](https://github.com/Nehanth/pooled) as the preferred base for distributed browser LLM inference and room discovery, with an upstream-tracking fork now preferred over an unmodified submodule, pending integration validation. Preserve separable runtime/transport modules and upstream attribution; build Hydra's own interface and session/task coordinator. Reuse Pooled's peer transport and cache-transfer infrastructure where feasible, without coupling Hydra's session lifetime to the LLM room. Validate layer sharding, automatic recovery, independent task placement and resource budgets on actual devices. Pin one task-benchmarked default LLM and exact artifacts; no routine model chooser or manual layer re-dealing during sessions. Prefer full transcript context and automatically size/deploy the pinned model within verified budgets. Do not assume RAM can be pooled transparently. Benchmark candidates, then select one LLM inference engine rather than shipping an engine chooser.
- Collaborative note and transcript state, and locally cached shared files; design for reconnects, persistence and export. Small files may synchronize eagerly; large files can be fetched on demand. Do not expose unshared files or private game material.
- Mobile microphone-only mode; screen-locked capture is a feasibility question, not a guaranteed web feature. An optional Linux AppImage with a bundled Chromium/Electron runtime is a low-priority fallback if browser WebGPU compatibility is insufficient; no native install requirement.

## Initial milestones

1. Reproducible, consent-safe synthetic or openly licensed note-quality benchmarks and browser inference feasibility.
2. Session joining, authenticated local device connections and capability reporting.
3. Virtual microphone and real-time Whisper pipeline.
4. Context-aware AI notes, collaborative editing and protected human content.
5. Shared files and notes-only display.
6. Resilience, long-session testing and visual polish.

See [Browser inference and memory investigation](docs/browser-inference.md) for feasibility, integration and signaling validation, and [Audio pipeline, runtime modules and failover](docs/audio-and-failover.md) for module boundaries, audio engine candidates and resilience requirements.

## Privacy and project boundaries

This is a clean public project. Do not commit raw private recordings, personal transcripts, credentials, or confidential benchmark fixtures. Use only synthetic or explicitly publishable examples in the repository. Keep any private evaluations separate and report aggregate results when appropriate.

Hydra complements existing tabletop tools; it is not intended to become a full virtual tabletop.
