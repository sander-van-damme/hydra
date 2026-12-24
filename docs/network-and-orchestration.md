# Communication and orchestration — research and prototype proposal

Status: 2026-12-24 research, not a final library choice. The owner wants browser-first where feasible, with reusable communication services shared across independent Hydra modules. The inference-engine environmental scan is separate. This document proposes the network/control plane and tests; do not infer that a particular inference engine or transport is selected.

## Architecture and requirements

Hydra has one authenticated room membership and device registry, independent of the inference runtime. Define a small typed, versioned communication interface for presence/capabilities, direct request/reply, events, byte streams and media. Use it from plug-in modules for resource orchestration, microphone capture/mixing, ASR, note-generation inference, collaborative notes, files and model artifact sharing. Keep protocol contracts independent of UI and implementation. Prefer one shared discovery/authentication lifecycle; do not open redundant parallel room meshes merely because separate libraries expose their own rooms. A shared logical interface need not imply one physical channel for every payload.

- Control plane: device identity, feature/memory budgets, role or task assignment, heartbeats, resource leases, membership and rejoin. A temporary coordinator can schedule work; do not bind the persistent room identity to its lifetime.
- Data plane: direct streams between the actual producer and consumer. Do not route all audio, activation frames or files through the coordinator unless measured necessary.
- Audio: time-stamped/sequenced low-latency source streams to the mixer and bounded ephemeral replay data. Compare WebRTC media tracks (codec, jitter buffer, browser processing, timing implications) to binary PCM/encoded chunks using DataChannels. Disable/verify unwanted AGC, noise and echo processing where it undermines multi-mic combination. Keep original audio/transcript volatile; no persistent checkpoint derived from either.
- Inference: preserve the selected engine's latency-sensitive binary activation and state-ordering protocol. Use a transport adapter only if behavior and performance are preserved. No JSON/base64 encoding of tensors.
- Notes: a CRDT such as Yjs on the common transport, with incremental/state-vector synchronization, human-protected edits and explicit room-generation reset fencing. A CRDT alone does not enforce AI edit restrictions, erasure or coordinator consistency.
- Files and model weights: separate bounded bulk-transfer queues, content IDs/hashes, chunking, resumption, integrity, local storage consent. Model artifacts can be cached; game files persist only until destroy. Never send unshared files; artifact ranges should be acquired from a suitable cached peer, not necessarily every peer.
- Every module publishes a capability/resource descriptor, registers handlers and obeys cancellation, deadlines, idempotency, job IDs and room content generation. Replicate necessary job progress and volatile inputs among eligible devices; stale work cannot emit results after reassignment/reset. A simple lease/fencing protocol with clear behavior during partition is preferable to a general-purpose distributed scheduler or heavy consensus system for 3–5 cooperative devices; pause contested exclusive work rather than silently produce duplicate writers. Benchmark host departure and full rejoin. Maintain clear user control over shared microphone/compute.

## Research comparison

| Candidate | What exists | Limitation for Hydra |
|---|---|---|
| [Trystero](https://trystero.dev/) | WebRTC rooms, customizable signaling, peer identities/presence, named messages, RPC, chunked binaries with backpressure, media streams, shared/per-user state; native peers through supported WebRTC polyfill. | Promising general room/control plane; actual activation-frame latency, native performance, offline bootstrap, binary streaming/resumption and role/identity compatibility need testing. Its last-writer-wins state is not collaborative text or consensus. |
| [PeerJS](https://peerjs.com/client/faq) | Thin WebRTC data/media wrapper with signaling, binary transfer support; self-hostable PeerServer. | Useful baseline and already used by Pooled. Room membership, job dispatch, replication and performance-sensitive framing must be supplied separately. |
| [Pooled wire](https://pooled.run/docs/internals/protocol) | Existing mesh, room proof, liveness, model inventory and peer weight transfer, specialized inference framing. | Not a generic plug-in middleware automatically; inspect code boundaries. Reuse its room/transport if selected and sufficiently extensible; retain its specialized fast path if using a separate control-plane library. |
| [js-libp2p](https://libp2p.io/docs/browser-connectivity) | Modular P2P peer identity, stream protocols, multiple native/browser transports, WebRTC Direct to native listeners, browser-to-browser signaling via relay. | A powerful multi-transport candidate, but more protocol/operational complexity; test bundle, setup, direct LAN path, media interoperability and native compatibility. Browser cannot listen like a native libp2p node. |
| Native WebRTC API | Direct browser-to-browser DataChannels and media, configurable reliability, flow control. | Lowest dependency baseline, not a room/discovery/authentication/sync solution. |
| [WebTransport](https://developer.mozilla.org/en-US/docs/Web/API/WebTransport_API) | HTTP/3/QUIC client-to-server multiplexed streams and datagrams; modern browser option. | Browser cannot act as the listening server. Consider only for a native/hybrid LAN node and compare measured latency/security, not a drop-in replacement for browser mesh. |
| [NATS](https://docs.nats.io/learn/websocket/) | Brokered subjects/pub-sub, request/reply, browser WebSocket clients and native server. | Useful control-plane comparison for hybrid, but requires broker and data detour if used for media/activations; do not add mandatory infrastructure just for small rooms. |
| [PairDrop](https://github.com/schlagmichdoch/PairDrop) | Browser P2P file sharing and persistent pairing. | Reuse/reference file UX and transfer patterns, not necessarily another network framework. |
| [Yjs](https://docs.yjs.dev/) | Network-independent CRDT and binary state-vector/update sync, existing editors/providers. | Reuse document model over existing Hydra channel (custom provider); not a transport or distributed task scheduler. |

## Key engineering finding: Pooled already optimizes WebRTC

Pooled uses PeerJS for initial room connectivity, but its activation traffic has a separate binary transport, ordered delivery, small slices, multi-channel striping and redundancy of short frames. Its [wire protocol](https://pooled.run/docs/internals/protocol) also carries state-transition commands alongside activation frames to avoid ordering races, and supports bounded peer weight transfers.

Its developer [2026-09-28 wire-lab benchmark](https://github.com/Nehanth/pooled/blob/main/docs/bench-log.md) tested a GB10 and M5 Max on Wi-Fi. At 10 KB payloads, median estimated one-way latency was approximately 4.5 ms for the optimized Pooled wire vs 11–12 ms using plain PeerJS. At 80 KB, approximately 8.5 ms vs 16.3 ms. This is a project-maintainer measurement on specific hardware/network, not independent evidence that Pooled is universally fastest, and not a comparison with Trystero or libp2p. The published reproduction harness includes `tests/e2e/xwire_lab.mjs`. Reuse or adapt this harness if possible rather than reinventing the transport. Compare direct binary WebRTC and reuse the engine's working transport if it wins.

## Candidate priority and integration paths

1. First inspect whether Pooled's room/session/auth/peer-connect and wire modules can serve as the common infrastructure without inheriting unnecessary UI or chat code. If Pooled is selected as LLM engine, prioritize keeping its activation fast path and model artifact transfer as tested.
2. Prototype Trystero as the strongest general-purpose browser room candidate, with its self-hosted minimal WebSocket signaling option, and compare to PeerJS/Pooled. Confirm all desired participants can join, it supports actual browser/native interop under tested versions, and role or state semantics do not impose an always-present owner. Its `makeAction`, `makeUserState`, `makeState` and media facilities may remove much custom code. Use direct mesh for small rooms; no experimental multi-hop overlay needed.
3. Include js-libp2p if native↔browser interoperability, native TCP/QUIC or pluggable stream transports prove important enough. Evaluate a hybrid local broker or WebTransport server only when evidence warrants it.
4. Choose one validated control-plane solution; keep adapters small and typed. If the inference engine requires its own specialized wire, share room identity/authentication and peer lifecycle wherever feasible instead of duplicating signaling and room entry. Do not force tensor traffic through generic pub/sub, RPC or CRDT APIs merely for architectural purity. A reusable network boundary should make it possible to swap inference engines without rewriting document/audio modules.

## Offline discovery constraint

A normal browser cannot listen on arbitrary TCP/UDP ports, multicast-scan the LAN or bootstrap an unknown browser peer without exchanging connection information. WebRTC signaling is distinct from media/data transport and from STUN/TURN. A cloud Worker or public relay can introduce peers while internet is available but cannot meet the cold-start/rejoin offline requirement alone. Compare a lightweight LAN signaling endpoint on an already available local/native node and a cached browser client, versus a browser-only manual out-of-band bootstrap (QR/SDP) as a limited offline fallback. Test HTTPS/secure context, certificate trust, local-network permission, firewall and Wi-Fi client isolation. Do not claim automatic all-browser offline discovery until demonstrated.

With internet available, self-controlled signaling may run on a Worker if the chosen protocol is compatible; never persist notes/audio/transcript there. Verify authentication, short human-readable code plus high-entropy credentials, expiry and rate limits. Require direct LAN paths by default and explicitly test no external relay, no external traffic when offline. For joins on an already connected room, peers may use existing authenticated links to coordinate where possible, but retain a tested bootstrap and rejoin path.

## Benchmark proposal (no model download required for initial transport comparison)

Run across actual Windows/Chrome/Edge/Firefox, Linux/Chrome/Firefox and macOS/Chrome/Safari devices, including native peer if applicable, on the same local Wi-Fi and wired baseline. At least 3–5 devices, identical topology, message/chunk sizes and traffic. Compare Pooled wire and room, Trystero direct, raw WebRTC plus PeerJS baseline; libp2p/hybrid if feasible.

- Bootstrap: cold join, join with internet blocked, reconnect after sleep/Wi-Fi loss, host/coordinator departure, time until room is healthy and authenticated. Record actual chosen ICE candidate pair, direct/relay, external requests and CPU/memory/bundle overhead.
- Latency: round-trip p50/p95/p99 and jitter for 128 B control messages and 4/10/16/32/80 KiB binary activation frames, idle and concurrent with audio/file transfer. Use RTT or carefully calibrated clocks, not unsynchronized one-way timestamps. Verify total bytes, ordering, timeout/loss/retransmission and output integrity.
- Bulk: sustained throughput and peak memory for 10 MiB/100 MiB/1 GiB synthetic files or model ranges, integrity, partial requests, interruption/resumption, backpressure, absence of unbounded queued data.
- Audio: capture-to-mixer delay/jitter, clock drift and audio quality with multiple microphone producers. Compare media tracks vs time-stamped chunks, simultaneous actual inference frames and model transfer; never record private user audio to disk.
- Mixed workload: deliberately saturate bulk transfer and verify control, audio and inference remain responsive. Separate logical channels and use application-level flow control/priority; channels can still contend for the same path or suffer cross-channel head-of-line blocking, so prove behavior rather than assume isolation. See [MDN DataChannels](https://developer.mozilla.org/en-US/docs/Web/API/WebRTC_API/Using_data_channels).
- Reallocation: test worker loss mid-ASR job or mid-generation, coordinator lease/fencing, stale messages after erase, late join state, duplicate notes prevention. Prove privacy lifecycle.
- Integrate the winner using actual model generation and Whisper workload in Stage 0/1; select simplest reliable design supported by measured evidence, not the most feature-rich library.

## Additional references and limitations

- [Trystero signaling](https://trystero.dev/docs/signaling-strategies/), [RPC/file transfers](https://trystero.dev/docs/actions/), [state](https://trystero.dev/docs/state/).
- [Yjs custom provider](https://docs.yjs.dev/tutorials/creating-a-custom-provider), [incremental document updates](https://docs.yjs.dev/api/document-updates).
- [libp2p WebRTC](https://libp2p.io/docs/webrtc), [WebTransport](https://libp2p.io/docs/webtransport).
- [WebRTC connection signaling](https://developer.mozilla.org/en-US/docs/Web/API/WebRTC_API/Signaling_and_video_calling), [local network access](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Permissions-Policy/local-network-access).
- [PairDrop technical documentation](https://github.com/schlagmichdoch/PairDrop/blob/master/docs/technical-documentation.md).

Research is documentation-level; no new comparative measurements or source integration tests performed. Pin versions and verify licenses, native compatibility, protocol security and source boundaries before integrating.
