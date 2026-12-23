# Native-first distributed inference

Status: product direction agreed 2026-12-23; implementation and hardware feasibility not yet validated. This document supersedes browser-first deployment decisions in earlier research.

## Deployment and architecture

- Distributable desktop application for Windows, Linux and macOS, with a self-contained executable/application bundle (no separate user-managed runtime installation). The interface may use web technology, but the inference worker is native and independent of a browser tab. Keep session, files and devices UX unchanged. Phone/browser spectator or microphone mode can remain optional, not a requirement for laptop compute.
- Prefer Pooled's upstream native CLI/engine as the first integration experiment. Its `host` and `join` already execute distributed layers via Node/Dawn, not a browser. Keep upstream attribution and focus changes on autonomous joining, allocation, recovery and packaging. Dawn still uses WebGPU and underlying GPU memory/driver restrictions. Upstream notes native preview support requirements and possible Windows shader errors; test actual Windows iGPU, Linux GPU and macOS devices before selecting. No blanket CPU fallback in native Pooled is established.
- Compare a native llama.cpp RPC proof of concept only if needed (its documented backend distributes weights and KV across devices and can expose CPUs). RPC is experimental/insecure as documented; never expose raw RPC to an untrusted network. A secure authenticated transport and tested cross-platform recovery would be prerequisites. Choose one validated distributed inference engine, do not ship a user-facing engine chooser. Native transport may differ from the previously researched PeerJS Worker; preserve authenticated room identity, direct local traffic and automatic reconnect. Evaluate LAN discovery/no-signaling-server where possible for native-only rooms; retain the Worker design if required by selected Pooled transport.
- Persist the transcript as source of truth independently of the inference runtime. Use a growing 128K context target and 16-bit KV cache first; do not quantize KV as a starting optimization. Benchmark cache reuse, context rollback/fork after transient note/decision queries, and rehydration from stored transcript on worker loss. Place a constant instruction prefix and growing transcript before ephemeral requests/notes if the chosen backend supports safe prefix reuse.
- Use one task-validated LLM checkpoint, weights format, prompt and audio configuration rather than prompting players to pick models. Weight quantization and KV-cache quantization are independent. If the selected model does not fit after ASR allocation or a departure, preserve audio/transcript/manual notes and queue AI work; only use a prevalidated, explicitly configured fallback if selected. No automatic arbitrary model substitutions.

## Pledged memory and planning assumptions

Minimum 24 GB (three 8 GB contributions). Expanded example: 8 + 16 + 14 + 10 = 48 GB; optional extra 5 GB = 53 GB. These are voluntary system memory budgets (decimal GB), not guarantees of GPU-addressable memory. Actual GPU/CPU placement, shared/unified RAM, driver allocations, model loading peaks, network overhead and concurrent workloads must be measured independently. Do not allocate an entire 24 GB to an LLM.

Illustrative reserve: 6 GB for one active ASR worker, 3–4 GB aggregate additional runtime/mixer/UI/transfer headroom (measure per device; may be greater). Warm standby is allocated only if affordable. Prefer an 8–10 GB budget on a fast ASR machine. Leave additional margin for failure of a large contributor and conservative per-device allocation.

| Candidate | Published text GGUF weights, GB | FP16 KV at 131,072 tokens, GB | Weights + KV, GB |
|---|---:|---:|---:|
| Qwen3.5-9B Q6_K (bartowski) | 7.96 | 4.29 | 12.25 |
| Qwen3.5-9B Q8_0 (bartowski) | 9.80 | 4.29 | 14.09 |
| Qwen3.5-9B BF16 (bartowski) | 18.4 | 4.29 | 22.69 |
| Qwen3.6-35B-A3B Q4_0 (Pooled) | 20.84 | 2.68 | 23.52 |
| Qwen3.6-35B-A3B Q6_K (bartowski) | 30.9 | 2.68 | 33.58 |
| Qwen3.6-35B-A3B Q8_0 (bartowski) | 37.8 | 2.68 | 40.48 |
| Qwen3.6-35B-A3B BF16 (bartowski) | 71.1 | 2.68 | 73.78 |

Estimates only: file sizes are proxies for resident text weights (no vision/projector weights); actual allocation may differ. KV formula: context × full attention layers × 2 (K and V) × KV heads × head dimension × 2 bytes. Qwen3.5 4B/9B has eight full attention layers, four KV heads, head dim 256: 32 KiB/token; Qwen3.8 27B as described by Pooled has 64 KiB/token; Qwen3.6 35B-A3B has 20 KiB/token. Additional recurrent state, allocation alignment, per-device buffers, prefill/temporary activations, duplicated embeddings/output, runtime and transport are omitted. Confirm cache allocation per backend with actual GPU/RAM counters. Pooled officially documents Q4_0 for 35B and 27B, not support for every GGUF precision listed above. Its 35B max is 128K with an estimated ~23.5 GB room memory, whereas 27B max is currently 64K.

Candidate benchmark priority:
1. First compare old 4B quantized note baseline with Qwen3.5 9B (Q6/Q8 and BF16 if supported) and Qwen3.6 35B-A3B Q4 using 16-bit KV. 9B Q6/Q8 is plausible for the 24 GB profile, with tight margins for Q8; 35B Q4 is promising for 48 GB. Q6 35B is a potential higher-precision comparison, not a supported Pooled build yet. Compare the larger model against higher-precision smaller models based on actual note quality, not parameter count.
2. Run 32K/64K/128K cumulative CRD3 workload, Dutch mixed-language test, short binary decisions (thinking disabled and constrained to one label where supported), note generation, memory/load/failover. Measure speed on heterogeneous consumer laptops and real session workloads. Use `benchmarks/crd3` for the public benchmark corpus.
3. Prove a safe minimum-profile deployment; test 48 GB and graceful failure with one 16 GB peer removed. Do not assume a 35B room still fits: with 32 GB remaining and ASR plus runtime reserve it may not. Verify rate of incoming tokens versus prefill, visible note latency, long-context recall and native packaging.
4. Choose one engine and a fixed default LLM/artifact plus a specifically validated fallback decision. The minimum profile and larger profile cannot be promised until tested.

## Whisper native

Previous Notulist code selected the full multilingual Whisper large-v3, CTranslate2/faster-whisper CPU with INT8 at execution, based on a float16 converted checkpoint. It did not use a smaller Whisper or distilled model merely because it used faster-whisper. The old Windows release smoke run recorded 3.43 GB peak Whisper process memory; this short test is not a new long-session memory guarantee. The previous registry's estimate for the route was 7 GB. No private audio or transcript has been copied.

- Preserve Whisper large-v3 (1.55B parameters) as the quality baseline. Compare the previous CTranslate2 INT8 CPU route to the same full checkpoint without integer quantization: whisper.cpp F16 native, faster-whisper FP16 on supported accelerators, FP32 CPU where appropriate. whisper.cpp upstream estimates ~3.9 GB memory for large, while original OpenAI large implementation estimates ~10 GB VRAM; these are different runtimes/settings. Allocate 6 GB provisionally, benchmark actual peak, latency, Dutch-English/fantasy-name WER and thermal load, then select one backend/checkpoint. whisper.cpp supports cross-platform native backends; validate GPU support per device. Use best-single-device ASR for low latency, with independently eligible warm/cold failover.
- Distributed Whisper is technically possible. CTranslate2's Whisper API exposes tensor_parallel; its multi-machine CUDA/MPI tensor-parallel workflow requires compatible GPUs/network. This does not establish a working heterogeneous CPU/Metal/Vulkan cluster and does not create a larger or more accurate Whisper checkpoint. Parallel overlapping audio jobs on multiple complete models can increase throughput/catch-up but may increase boundary errors and total memory; reassemble in sample order, deduplicate and preserve conditioning. No routine Whisper model sharding in v1. Revisit only if measured sustained throughput is inadequate. A second device should preferentially provide failover or asynchronously recheck uncertain segments where benchmarks show benefit.
- Multi-microphone synchronization and enhancement remain an independently scheduled native processing worker. Benchmark candidates in the audio research document; compare WER to best microphone/selection and preserve ongoing capture even when inference is reconfigured.

## References

- https://pooled.run/docs/terminal
- https://pooled.run/docs/models
- https://pooled.run/docs/reference/models
- https://pooled.run/docs/contributing/models
- https://github.com/ggml-org/llama.cpp/blob/master/tools/rpc/README.md
- https://huggingface.co/Qwen/Qwen3.5-9B/blob/main/config.json
- https://huggingface.co/Qwen/Qwen3.6-35B-A3B/blob/main/config.json
- https://huggingface.co/bartowski/Qwen_Qwen3.5-9B-GGUF
- https://huggingface.co/bartowski/Qwen_Qwen3.6-35B-A3B-GGUF
- https://github.com/openai/whisper
- https://github.com/ggml-org/whisper.cpp
- https://github.com/SYSTRAN/faster-whisper
- https://opennmt.net/CTranslate2/python/ctranslate2.models.Whisper.html
- https://opennmt.net/CTranslate2/parallel.html
