# Browser inference and memory investigation

Status: research and benchmark plan, 2026-12-23. No Hydra browser performance measurements have been executed.

## Distinguish the limits

- JavaScript heap and renderer process limits vary with browser, OS, architecture, process isolation and memory pressure. There is no single portable per-tab RAM ceiling. Chromium's legacy performance.memory is not a reliable total process or machine memory meter.
- WASM32 linear memory has a theoretical 4 GiB address range per memory. Allocatable usable memory is less due to runtime overhead and device/browser constraints. Memory64 is not enough on its own: a compatible runtime build and browser are required.
- The ONNX Runtime Web large-model guide currently documents a 4 GB model-loading restriction (including WebGPU paths that still stage through WASM). This statement should be verified against the exact runtime release and model graph rather than assumed permanent. ONNX protobuf graphs have a 2 GB serialization constraint; external weight data and chunked fetching can address file-loading limits, but don't automatically remove runtime working-memory limits.
- WebGPU allocates GPU buffers separately from the JavaScript heap and WASM linear memory. Individual buffer/binding limits, features such as shader-f16, actual free GPU memory and driver/browser behavior matter. On an integrated GPU, GPU allocations ultimately compete with system RAM.
- Some runtimes can stream weights into separate GPU buffers without keeping the entire model in WASM memory. Google's MediaPipe 7B+ example demonstrates why 4 GiB is not a universal browser inference ceiling. WebLLM publishes browser WebGPU estimates of about 4.5 GB for quantized Mistral 7B, 5.0 GB for Qwen2.5 7B and 6.3 GB for Gemma 2 9B at their 4K-context configurations. These are estimates for specific builds, not measurements on Hydra hardware or guarantees for a full-session transcript.
- Download/storage limits, model resident memory, KV/cache memory, temporary activation buffers and peak loading memory are distinct. OPFS/Cache API can avoid re-downloading but do not increase compute memory. Storage quota and eviction need separate handling.

## Runtime candidates

Maintain a model execution interface with backend-specific manifests; no fixed runtime decision yet.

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

CPU/WebAssembly LLM support and practical multithreading must be verified with the exact web package and artifacts, not inferred from the native LiteRT-LM CPU backend. Keep a separate CPU fallback candidate. Keep Whisper large-v3 as the ASR baseline; do not replace it merely because Gemma accepts audio. The project remains runtime-agnostic until quality, context length, memory, and sustained performance have been tested.

Sources:
- https://ai.google.dev/edge/litert-lm/js
- https://github.com/google-ai-edge/LiteRT-LM/tree/main/js/packages/core
- https://huggingface.co/collections/litert-community/web-llm-models
- https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm
- https://huggingface.co/litert-community/gemma-4-E4B-it-litert-lm
- https://huggingface.co/litert-community/gemma-4-12B-it-litert-lm
- https://huggingface.co/spaces/tylermullen/Gemma4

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
