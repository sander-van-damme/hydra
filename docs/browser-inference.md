# Browser inference and memory investigation

Status: historical browser-first compute research and benchmark plan, 2026-12-23. **Native-first compute with a required shared-codebase browser client for mobile microphones/session participation is the selected product direction; see [native inference](native-inference.md).** Browser inference is conditional on the same chosen engine supporting it. The browser-specific compute deployment decisions below are retained as research history, not current requirements.

## Distinguish the limits

- JavaScript heap and renderer process limits vary with browser, OS, architecture, process isolation and memory pressure. There is no single portable per-tab RAM ceiling. Chromium's legacy performance.memory is not a reliable total process or machine memory meter.
- WASM32 linear memory has a theoretical 4 GiB address range per memory. Allocatable usable memory is less due to runtime overhead and device/browser constraints. Memory64 is not enough on its own: a compatible runtime build and browser are required.
- The ONNX Runtime Web large-model guide currently documents a 4 GB model-loading restriction (including WebGPU paths that still stage through WASM). This statement should be verified against the exact runtime release and model graph rather than assumed permanent. ONNX protobuf graphs have a 2 GB serialization constraint; external weight data and chunked fetching can address file-loading limits, but don't automatically remove runtime working-memory limits.
- WebGPU allocates GPU buffers separately from the JavaScript heap and WASM linear memory. Individual buffer/binding limits, features such as shader-f16, actual free GPU memory and driver/browser behavior matter. On an integrated GPU, GPU allocations ultimately compete with system RAM.
- Some runtimes can stream weights into separate GPU buffers without keeping the entire model in WASM memory. Google's MediaPipe 7B+ example demonstrates why 4 GiB is not a universal browser inference ceiling. WebLLM publishes browser WebGPU estimates of about 4.5 GB for quantized Mistral 7B, 5.0 GB for Qwen2.5 7B and 6.3 GB for Gemma 2 9B at their 4K-context configurations. These are estimates for specific builds, not measurements on Hydra hardware or guarantees for a full-session transcript.
- Download/storage limits, model resident memory, KV/cache memory, temporary activation buffers and peak loading memory are distinct. OPFS/Cache API can avoid re-downloading but do not increase compute memory. Storage quota and eviction need separate handling.

## Runtime candidates

Pooled is the preferred integration base for browser LLM inference, pending feasibility tests. Compare alternative runtimes to select one engine, not to expose multiple inference engines in the application. Maintain model execution manifests for the chosen runtime and verified CPU/WebGPU paths.

| Role | WebGPU candidate | CPU candidate |
| --- | --- | --- |
| ASR | Transformers.js / ONNX Runtime Web, quantized Whisper large-v3 ONNX | ONNX Runtime Web WASM or whisper.cpp WASM, benchmark same checkpoint |
| LLM | ONNX Runtime Web for supported compact models; LiteRT-LM and WebLLM for larger GPU-resident models | ONNX Runtime Web WASM or an appropriate GGUF WASM runtime |

CPU support and GPU support are independent per artifact; not all models support every operator/backend. Do not promise full large-v3 or identical LLM weights on CPU if the runtime cannot fit or keep up. Document measured quality and speed of any alternate quantization. Prefer the same checkpoint where feasible. Treat native workers as an optional future fallback, not an installation prerequisite.

## Google LiteRT-LM: high-priority browser experiment

Google's open-source LiteRT-LM now has an early-preview JavaScript/TypeScript Web API (npm package `@litert-lm/core`). It directly supports WebGPU and specially packaged Gemma 4 models, including E2B, E4B, 12B, 26B A4B and 31B. Evaluate it as a runtime rather than reimplementing Google's earlier MediaPipe weight-streaming work.

Published web artifact sizes (exact files must be pinned for a reproducible test): E2B `-web.litertlm` 2.01 GB, E4B `-web.litertlm` 2.97 GB, 12B `-web.litertlm` 5.99 GB. The newer `-gpu.litertlm` artifacts may differ; select the compatible revision deliberately.

The 12B model card reports a Chrome/M4 Max web benchmark with ~7.7 GB GPU memory, ~1.2 GB peak CPU memory, 388 prefill tokens/s and 26 decode tokens/s at a 1,280-token context. This demonstrates feasibility beyond a 4 GiB WASM heap, not suitability for an integrated Windows/Linux GPU or full-session context. Test 12B and E4B first, with E2B as a smaller comparison. Test Dutch note quality against the other shortlisted models; the runtime optimization is independent of model accuracy.

The Web API exposes configurable context length, streaming, conversation cloning without re-prefilling history, token counts, and inference timing. Explore a long-lived transcript conversation and a short-lived decision/generation branch; measure memory overhead of cloning and avoid contaminating the transcript with repeated queries. Keep thinking disabled for the binary gate where possible. Retain the full transcript as authoritative session state.

CPU/WebAssembly LLM support and practical multithreading must be verified with the exact web package and artifacts, not inferred from the native LiteRT-LM CPU backend. Keep a separate CPU fallback candidate. Keep Whisper large-v3 as the ASR baseline; do not replace it merely because Gemma accepts audio. The final LLM runtime remains contingent on quality, context length, memory, and sustained performance tests; Pooled is the preferred integration base.

Sources:
- https://ai.google.dev/edge/litert-lm/js
- https://github.com/google-ai-edge/LiteRT-LM/tree/main/js/packages/core
- https://huggingface.co/collections/litert-community/web-llm-models
- https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm
- https://huggingface.co/litert-community/gemma-4-E4B-it-litert-lm
- https://huggingface.co/litert-community/gemma-4-12B-it-litert-lm
- https://huggingface.co/spaces/tylermullen/Gemma4

## Pooled integration and signaling

The preferred direction is an upstream-tracking fork of [Pooled](https://github.com/Nehanth/pooled) (MIT), rather than requiring an unmodified submodule: Hydra needs autonomous orchestration and a different user experience. Keep the upstream remote, original attribution/license, pinned base revision and changes to reusable inference/transport modules reviewable. Import selected upstream fixes and improvements with regression tests, particularly security and browser compatibility fixes. Prefer its existing browser room discovery, device capabilities, distributed WebGPU layer allocation and cache coordination; verify the exact upstream version and our required behavior before relying on them. No fork has been created yet. A local Node.js OpenAI-compatible bridge is not a requirement for Hydra's browser integration. Benchmark CPU fallback and long-session note workloads explicitly; do not assume Pooled supports them equivalently to WebGPU.

Selected deployment direction: a self-hosted PeerJS-compatible signaling endpoint on Cloudflare Workers Free, with SQLite-backed Durable Objects (use `new_sqlite_classes`), WebSocket hibernation and bounded free-tier usage. No paid Containers, dedicated Node server or external public PeerJS fallback by default. Configure Pooled via its existing `?signal=` or `window.POOLED_SIGNAL_SERVERS` options. Signaling exchanges connection metadata only; keep session audio, transcripts, notes and model artifacts on direct authenticated peer connections by default. Direct links can fail on isolated or restricted networks; show a useful diagnosis rather than silently enabling a paid data relay.

Existing implementation references:
- [Bradley Nelson's PeerJS-compatible Worker design](https://bcnelson.dev/blog/self-hosting-peerjs-cloudflare-workers/) and [example source](https://github.com/bcnelson/bcnelsonDev/blob/main/src/lib/peer-server.ts): one Durable Object per peer. Treat as architectural inspiration only; no reusable-code license was confirmed, and full protocol compatibility is not established.
- [Official PeerJS server](https://github.com/peers/peerjs-server) (MIT): protocol and behavior reference.
- [Warp](https://github.com/Ishannaik/warp) (MIT): hibernating Durable Objects and direct file transfers; not PeerJS-compatible.
- [P2PCF](https://github.com/gfodor/p2pcf) (MIT): Worker/R2 signaling with its own client.
- [Moku Room](https://github.com/moku-labs/room): per-room discovery and reconnects via Durable Objects, with its own client.
- [Cloudflare Workers Chat](https://github.com/cloudflare/workers-chat-demo): reference for routing WebSocket messages through Durable Objects.
- [Pooled signaling configuration](https://pooled.run/docs/self-host/signaling) and [wire protocol](https://pooled.run/docs/internals/protocol).
- [Cloudflare Durable Objects limits](https://developers.cloudflare.com/durable-objects/platform/limits/).

No verified standalone, maintained, drop-in PeerJS Worker library was identified. First test a minimal independently implemented compatible endpoint against unmodified PeerJS and Pooled. Cover plain-text ID allocation, WebSocket upgrade, ID collision and token-bound reconnect, offer/answer/ICE forwarding, missing-peer expiry/error behavior, hibernation/recovery, access control, origins, message limits and abuse protection. Test discovery, joining, host reload, reconnect and data transfer in real browsers. Keep private recordings/transcripts out of the public repository. No server has been deployed or fork integrated yet.

## First two-device field trial (2026-12-23)

User-reported test on pooled.run, not a controlled Hydra benchmark:
- MacBook + Windows laptop; reported memory budgets of 2 GB and 4 GB (mapping to individual machines not recorded).
- Qwen3 1.7B generated approximately five words/second. Actual layer allocation, token throughput, prefill latency, quantization and context capacity were not recorded. Success on two devices does not yet prove that both GPUs held layers.
- Windows device initially displayed "Nope"; disabling an ad blocker resolved the observed problem. Exact blocked request not diagnosed. Initial download took some time.
- The displayed 10% chat memory is token occupancy of the configured context window, not real system RAM utilization. Upstream `room.js` function `setCtx` calculates used/max tokens and provides exact counts in its tooltip.

Pooled supports per-layer KV-cache placement, checkpointed prefix reuse, and speed-first versus memory-proportional allocations. Its existing automatic re-deal option is worth testing; do not assume recovery is reliable or host migration implemented. A slow or reallocated worker can lengthen the critical path and lost checkpoints may require prefill again. The Hydra transcript must remain authoritative and durable independently of inference state.

Hydra UX policy: join, set the device's resource budget and audio/compute consent, then Start. Automatically determine context capacity, assign work, load/reuse artifacts, connect/reconnect and re-deal layers as needed; require no manual model selection or recovery during a normal session. Pin one validated default model/checkpoint/quantization and prompt version. If remaining resources are insufficient, keep recording, transcribing and editing; pause/queue AI notes, or use a specifically validated and configured fallback only if approved. Do not silently substitute arbitrary models. Avoid reallocations mid-inference merely to optimize speed if the current allocation can still work. Account for simultaneous Whisper/audio/UI workloads.

Next benchmark: compare one vs two devices with the same model, verify actual layer assignment, record context limit and token occupancy, time both prefill and decode, check sustained load/thermal behavior, cold vs cached loading, and re-deal with a worker disconnecting. Then evaluate larger available models on the same fixtures, with a long cumulative transcript and controlled context sizes. Test ad-blocker compatibility and actionable endpoint/capability diagnoses; a single bundle alone does not guarantee requests will pass filters.

Upstream references:
- https://pooled.run/docs/internals/sessions
- https://pooled.run/docs/rooms/split
- https://pooled.run/docs/rooms/recovery
- https://github.com/Nehanth/pooled/blob/main/room.js (setCtx)
- https://github.com/Nehanth/pooled/blob/main/LICENSE

### Model comparison and follow-up trial

The previous Notulist application used Qwen3.5-4B INT4 (OpenVINO CPU on Windows/Linux; GGUF Q4_K_M with llama.cpp on Apple Silicon), and its generation method received the current and optionally preceding transcript fragment plus the accepted note ledger. The old Windows release trial measured 5.55 GB peak Qwen process memory including libraries. Use this model/behavior as a reference, not as evidence of sufficient note accuracy or as a directly comparable WebGPU memory measure.

Pooled's documented Qwen3 1.7B Q8_0 uses 1.83 GB download and about 4–5.6 GB room memory for 8–16K tokens. Qwen3.8 27B Q4_0 uses a 16.06 GB download and roughly 17–20 GB for 16–64K tokens. User tested the latter on 2026-12-23 with two devices pledging 10 GB and 8 GB (18 GB total). Pooled reported the model ready on both devices, but two short generation requests failed on the 8 GB peer with a lost GPUDevice error surfaced by GPUBuffer.mapAsync. This is a load-success/inference-failure result, not a successful 27B benchmark. Suspect insufficient effective GPU memory/headroom or a browser/driver reset; actual cause and GPU allocation remain unverified. Retest a lower context and conservative per-device budgets or more devices. Require a real smoke inference before marking a model ready, monitor GPUDevice.lost, invalidate failed runtime state and replan automatically without losing session data. A larger model is a quality candidate, not an accepted default. Compare both against Qwen3.5-4B using the same task and transcript inputs. The 27B's hybrid attention/DeltaNet architecture uses less KV-cache memory per token than the old 1.7B in Pooled, despite much larger model weights.

### Low-friction admission and optional desktop packaging

Routine joins must not require host approval when the device can authenticate an invitation secret. Prefer a high-entropy secret conveyed by a QR or shareable invite link; a short human-facing code is discovery, not equivalent proof. Automatically reconnect previously authorized devices using persisted credentials, with revocation available. No prompts during normal reconnects. Pooled already supports invitation links/QR admission and an optional approval setting; retain cryptographic room-key proofs rather than simply disabling the gate on unauthenticated short codes. Local Wi-Fi is not in itself an authentication boundary.

Optional future Linux AppImage packaging with a maintained bundled Electron/Chromium runtime: consider only if capability checks and ordinary compatible browsers do not meet needs. Test GPU/driver compatibility, actual WebGPU inference, hardware acceleration, secure origins, microphone permissions and cache persistence. The bundled browser does not guarantee GPU support and must receive security updates. Keep the web app the primary distribution and avoid requiring installation.

References:
- https://pooled.run/docs/reference/models
- https://pooled.run/docs/invite
- https://pooled.run/docs/rooms/downloads
- https://pooled.run/docs/internals/security

## Browser vs native Pooled and intermediate model candidates

The same Pooled project already includes a native compute peer (`@pooled/cli`, `packages/room-node`): `pooled host` and `pooled join` execute the same WGSL engine via Node and Dawn (`webgpu`), outside Chromium renderer limits, interoperating with browser peers. This is a more direct optional fallback to test than shipping Electron alone, which still embeds Chromium and does not inherently remove WebGPU/renderer constraints. Native Dawn still depends on GPU memory, driver, supported kernels and OS versions; no assurance that it resolves the Windows failure. Test the Windows system with the same model/quantization/context against the browser; record stable memory, prefill/decode, failure/recovery and actual GPU selected. Preserve browser-only joining as the primary product path. Consider a lightweight optional native compute helper packaged cross-platform if the result justifies it; avoid requiring a second inference engine. Keep Electron/AppImage optional and use native compute outside its renderer if necessary. Pooled native path is GPU-based, not a CPU fallback.

Distribution policy: allocate one complete LLM on the fastest stable available device if it fits with the required context and other tasks' budgets; reserve separate devices for Whisper/audio when preferable. Split layers only for capacity, context, thermal/workload constraints, or when measured faster. Published Pooled loopback tests on one GB10 show 27B plain decode 9.2 tokens/s single device, 8.6 two devices at zero added delay, 7.8 at 5 ms one-way delay, 6.3 at 20 ms, 4.6 at 50 ms; not a prediction for separate laptops. Benchmark Qwen3 1.7B on Mac alone vs Windows alone vs actual two-peer split with identical prompt, 16K/8K context, quantization and sampling; compare actual token/s, cold/warm prefill and sustained stability. Do not equate reported words/s with token/s.

Pooled docs support adding compatible model architectures via catalogue entries and tensor/golden-output checks. Prioritize Qwen3.5-2B (tiny), Qwen3.5-4B (old reference) and Qwen3.5-9B (middle ground). Size examples of compatible-architecture GGUFs are ~1.2 GB (2B Q4_0), ~2.6 GB (4B Q4_0), ~5.4 GB (9B Q4_0); these are file sizes only; establish actual GPU format (conversion may increase footprint) and total runtime memory. Test third-party Empero Qwen3.8-4B distillation (Qwen3.5 architecture, Q8_0 and K-quant artifacts) as an exploratory candidate, not an official Qwen 4B release; published evaluation is mixed, and its reasoning output may be problematic for the decision gate. Use `?dev=1` for the upstream Qwen3-4B demo (2K reference context) as a quick intermediate stress test. LFM3-1.7B or other model families remain quality candidates outside Pooled until architecture support is verified. Choose one task-validated default based on Dutch note quality, long context and reliability rather than parameter count.

References:
- https://pooled.run/docs/terminal
- https://pooled.run/docs/internals/benchmarks
- https://pooled.run/docs/contributing/models
- https://pooled.run/docs/reference/models
- https://huggingface.co/Qwen/Qwen3.5-9B
- https://huggingface.co/empero-ai/Qwen3.8-4B-Distill-GGUF

## Long-context first: workload-driven targets and native decision gate

User priority: maximize useful full-session context, and reconsider browser-only deployment if measured native performance or reliability is materially better. Preserve the same Pooled inference engine across browser and Node/Dawn, not separate engine choices. Dawn is Chromium's underlying open-source WebGPU implementation; standalone Node/Dawn avoids Chromium renderer and GPU-process IPC overhead but not GPU/driver limits. Pooled's upstream 2026-10-11 bench-log compares a tiny GPU dispatch/readback operation on a DGX Spark: ~0.4 ms in optimized Chrome vs ~0.1 ms in Node/Dawn (pre-fix Chrome ~2.8–2.9 ms). This is a microbenchmark for expert-offload latency, not proof that native is generally 4x faster or that Windows memory issues disappear. Measure on Windows and macOS with identical model, artifact, context, prompt, placement, and task load; compare sustained throughput, memory headroom, crash/recovery and installation friction before deciding browser-first vs native-first. A web-technology UI can be retained even with native compute. 

Initial design target: 128K useful context, test 32K/64K first and 256K as a stretch. Count tokens of representative long Dutch sessions using each model's tokenizer, including system prompt, notes, decision and output reserve. Do not equate advertised maximum length with effective recall or performance. For example, four hours averaging 120 transcribed words/minute is ~28,800 words; the token ratio depends on language, names, formatting and tokenizer. Long sessions may exceed even 64K. Persist complete verbatim transcripts independently of inference context; do not silently truncate. Prefer append-only transcript prefix reuse with efficient checkpoints and separate decision/notes queries. Evaluate early-session fact recall and late corrections, not just memory fit.

Pure f16 attention KV-cache estimates (K+V = full-attention layers x KV heads x head dimension x 2 tensors x 2 bytes/token, using official configs; GiB at binary token counts; excludes model weights, recurrent state, MTP, scratch, multiple checkpoints and implementation overhead):

| Model | 64K KV | 128K KV | 256K KV |
| --- | ---: | ---: | ---: |
| Qwen3.5-2B (6 attention layers, 2 KV heads, 256 dim) | 0.75 GiB | 1.5 GiB | 3 GiB |
| Qwen3.5-4B (8 x 4 x 256) | 2 GiB | 4 GiB | 8 GiB |
| Qwen3.5-9B (8 x 4 x 256) | 2 GiB | 4 GiB | 8 GiB |
| Qwen3.8-27B | 4 GiB | not currently supported in Pooled | not currently supported |
| Qwen3.6-35B MoE (Pooled ~20 KiB/token) | 1.25 GiB | 2.5 GiB | not currently supported |

The 2B/4B/9B official Qwen3.5 max position config is 262144 tokens, but custom Pooled catalogue/kernel limits, actual allocation and output accuracy at long context require tests. The 4B and 9B have the same theoretical attention cache per token; weights and computation differ. Pooled supports Q8 KV for hybrids (~56% f16 cache size in its 27B implementation), but published 35B test showed ~3.5x slower cold 32K prefill with current int8 kernel; test as a memory capacity mode, not the default. Use real context sweeps to choose the largest stable useful working context; prioritize quality, prefill, continuity and recovery.

Sources: https://dawn.googlesource.com/dawn/ ; https://github.com/Nehanth/pooled/blob/main/docs/bench-log.md ; https://pooled.run/docs/internals/sessions ; https://pooled.run/docs/reference/models ; https://huggingface.co/Qwen/Qwen3.5-2B/blob/main/config.json ; https://huggingface.co/Qwen/Qwen3.5-4B/blob/main/config.json ; https://huggingface.co/Qwen/Qwen3.5-9B/blob/main/config.json

## Synthetic GPU memory calibration (before model downloads)

Follow-up to the 27B test: the 8 GB peer that lost its GPUDevice was the Windows laptop; the MacBook did not report this failure. Prior Windows instability was reported by the user. Memory pressure is suspected, not diagnosed.

Pooled's `room/preflight.js` probes adapter availability; `room/pledge.js` applies contribution rules and can reduce a peer's share after a tab dies during loading. Add a model-independent, bounded calibration before expensive model downloads/placement:
- Only run with compute opt-in and within the user-specified resource budget; start low and increase in bounded steps. Do not intentionally exhaust all memory or automatically keep crashing the GPU. Keep a last-passed capacity and reduce on OOM, device loss, severe latency or timeout. Offer a more extensive explicit test under Devices, with a warning that other GPU apps may be disrupted.
- Allocate multiple realistic-sized WebGPU storage buffers within adapter/device buffer and binding limits. Touch every buffer with bounded compute kernels that fill deterministic nonzero patterned data; execute short GPU computations and verify sampled readbacks while all tested buffers remain allocated. A successful createBuffer alone is not proof of usable/resident memory. Avoid copying multi-GB test data back to CPU or building giant JS arrays. Measure allocation, execution and readback performance rather than using size alone.
- Capture GPU validation/internal/OOM error scopes and uncaptured errors; observe GPUDevice.lost and watchdog timeouts. Always clean up buffers and the calibration device. Persist progress before risky steps so a crashed/reloaded browser can resume at a lower budget without a crash loop.
- Treat results as conservative empirical WebGPU working-set estimates, not physical free VRAM (GPU allocations may be paged/spilled and availability changes with other workload). Use a safety reserve based on measured concurrent ASR/audio/UI and model loading scratch/activation/KV needs. Store/reuse result per browser/device profile; revalidate after updates or changed workload. No universal safe margin assumed.
- Keep a real model-specific prefill/decode smoke test after loading. A synthetic test is fast and avoids downloading an oversized model, but cannot prove a particular model works.
- Replan around failures automatically. Do not lose or block audio/transcription/manual notes.

Reference: https://github.com/Nehanth/pooled/blob/main/room/preflight.js ; https://github.com/Nehanth/pooled/blob/main/room/pledge.js ; https://developer.mozilla.org/en-US/docs/Web/API/GPUOutOfMemoryError

## Capability and resource policy

- Probe WebGPU adapter, required features, limits, and a real small inference. A browser API being present is insufficient.
- Probe WASM SIMD, threads, and required cross-origin isolation; use dedicated workers to keep the UI responsive, not as a means of evading process memory limits.
- Per-device opt-in and explicit resource budgets: maximum estimated model working memory, optional separate GPU budget, CPU thread cap and workload pause. Values are best-effort application policies, not OS-enforced limits. Do not report invented or imprecise total machine utilization as exact.
- Use measured model/backend/context profiles, include loading headroom, avoid duplicate resident copies, release model resources, handle allocation errors or device loss, and reassign tasks. On failure, safely queue transcript/audio work within bounded buffers and continue notes when a capable worker returns.
- Expose availability, diagnostic notes, cached/download status, active backend and job metrics in Devices. Cache model weights on local storage with appropriate user controls; never confuse file size with runtime memory.

## Peer-to-peer model cache

Model artifacts that are already cached by a connected device should be eligible for optional LAN peer-to-peer transfer, subject to the model's redistribution/access terms. Advertise a manifest of exact repository, revision, file identifiers, byte sizes, backend compatibility and cryptographic content hashes. Do not select a model merely because a peer has a differently quantized or incompatible variant.

On request, fetch missing artifacts from an authorized peer over a local WebRTC data channel, in bounded chunks with backpressure, resumable transfer and verified hashes before use. Stream into application-managed storage (e.g. OPFS) instead of buffering entire multi-GB models in JavaScript memory. Transfer only consented, redistributable model files; never transfer tokens or private source data. Preserve source access constraints for gated models and fall back to direct authorized downloads when the peer is unavailable. Throttle bulk transfers to prioritize live audio, session state and notes.

This can reduce repeated internet downloads at a table. It is an optimization, not a prerequisite: every device must still prove its own runtime compatibility and available resource budget.

## Benchmark plan

1. First use the existing task-specific evaluation methodology with private test data kept outside this public repo; create publishable synthetic equivalents. Compare model note accuracy, omissions, invention, corrections and decision quality against a baseline.
2. Test the same quantized artifacts and prompts in browser backends. Begin with Whisper large-v3; LFM3-1.7B and Aion 2.3B; Qwen3.5-4B as the baseline; Spark-X2.6-4B, Granite 4.2 (3B/8B), Qwen3.8 distillation, NVIDIA Nemotron Bolt, K2-Horizon and other promising candidates as runtime support permits.
3. Test CPU and WebGPU separately across Windows/Linux browsers and integrated/discrete GPUs. Measure cold/warm model loading, peak RAM/GPU memory where measurable, ASR real-time factor and recognition quality, LLM prefill and generation speed, end-to-end delay, model errors, and long-session stability.
4. Sweep the actual model context at 4K, 16K, 32K and longer (e.g. 64K) when supported, rather than treating a model's advertised maximum context as a guarantee. Keep the full transcript as the source of truth. Prefer full context with reusable prefix cache; evaluate summary-plus-verbatim retrieval as a fallback if context would exceed safe budgets.
5. Verify suspension/reconnect recovery and simultaneous workload without starving the note UI or disrupting audio. Run at least one extended session simulation.

## References

- ONNX Runtime: https://onnxruntime.ai/docs/tutorials/web/large-models.html
- Google AI Edge, browser inference with 7B+ models: https://research.google/blog/unlocking-7b-language-models-in-your-browser-a-deep-dive-with-google-ai-edges-mediapipe/
- WebLLM model catalog and estimates: https://webllm.mlc.ai/models/
- WASM memory and addressing: https://developer.mozilla.org/en-US/docs/WebAssembly/Reference/JavaScript_interface/Memory/Memory
- GPU adapter limits: https://developer.mozilla.org/en-US/docs/Web/API/GPUSupportedLimits
- GPU allocation errors: https://developer.mozilla.org/en-US/docs/Web/API/GPUOutOfMemoryError
- Legacy JavaScript heap diagnostics: https://developer.mozilla.org/en-US/docs/Web/API/Performance/memory
- Transformers.js: https://github.com/huggingface/transformers.js
