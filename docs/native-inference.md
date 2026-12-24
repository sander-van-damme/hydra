# Native-first distributed inference

Status: product direction agreed 2026-12-23; implementation and hardware feasibility not yet validated. This document supersedes browser-first deployment decisions in earlier research.

**2026-12-24 platform decision reopened:** the owner wants a real browser vs native feasibility comparison before committing to desktop packaging. The [browser qualification test](../benchmarks/browser/README.md) is the immediate next step; native-first below is the provisional baseline, not a final choice. Stable-browser compatibility, verified 128K workloads and actual memory/latency/failover determine the decision. Do not begin two production implementations simply to compare the options.

## Deployment and architecture

- Distributable desktop application for Windows, Linux and macOS, with a self-contained executable/application bundle (no separate user-managed runtime installation). The interface may use web technology, but the inference worker is native and independent of a browser tab. Keep session, files and devices UX unchanged. Phone/browser spectator or microphone mode can remain optional, not a requirement for laptop compute.
- Prefer Pooled's upstream native CLI/engine as the first integration experiment. Its `host` and `join` already execute distributed layers via Node/Dawn, not a browser. Keep upstream attribution and focus changes on autonomous joining, allocation, recovery and packaging. Dawn still uses WebGPU and underlying GPU memory/driver restrictions. Upstream notes native preview support requirements and possible Windows shader errors; test actual Windows iGPU, Linux GPU and macOS devices before selecting. No blanket CPU fallback in native Pooled is established.
- Compare a native llama.cpp RPC proof of concept only if needed (its documented backend distributes weights and KV across devices and can expose CPUs). RPC is experimental/insecure as documented; never expose raw RPC to an untrusted network. A secure authenticated transport and tested cross-platform recovery would be prerequisites. Choose one validated distributed inference engine, do not ship a user-facing engine chooser. Native transport may differ from the previously researched PeerJS Worker; preserve permanent authenticated room identity, direct local traffic and automatic reconnect. Offline operation after models are cached is now required; use LAN discovery/local signaling or adapt Pooled rather than require a cloud Worker. See [room and private data lifecycle](session-data-lifecycle.md).
- Keep the full active transcript as temporary source of truth independently of inference, replicated in memory across eligible peers, not persistently archived on disk. Use a growing 128K context target (including extra context pasted from wiki) and 16-bit KV by default. Keep the entire raw transcript in RAM through pause/resume and fallback; when input exceeds model capacity, first use selective historical retrieval and only then test compaction of completed current-session scenes, as proposed in [context management](context-management.md). The raw text survives compaction while any volatile copy remains. Benchmark reduced KV precision only as an emergency fallback; assess quality, memory, compatibility and rebuild/conversion time. Benchmark cache reuse, context rollback/fork after transient note/decision queries, and rehydration from surviving active transcript on worker loss. No recovery of transcript after all volatile copies are lost. Place a constant instruction prefix and growing transcript before ephemeral requests/notes if the chosen backend supports safe prefix reuse.
- Use one task-validated preferred LLM checkpoint, prompt and audio configuration, with an ordered ladder of tested weight quantizations. Automatically choose a suitable quantization at session start based on verified per-device placement, peak memory, sustained speed and the full 128K context reserve; prioritize the highest validated quality that fits with headroom. Weight quantization and KV-cache quantization are independent; 16-bit KV is default, and lower tested KV precision is an emergency candidate. On departure, first try reallocation, then select the best fitting validated weight/KV profile, and then a smaller validated Qwen model where necessary. Switching weight or cache artifacts may require rebuilding or supported conversion of compatible inference state; never assume existing KV can be reused. Show actual model, available validated options and fallback status. Preserve audio/transcript/manual notes and queue AI work while recovering. A smaller prevalidated Qwen checkpoint is an approved automatic fallback; if none fits, pause AI notes with a clear status. No arbitrary model substitutions. Avoid upward changes during a session unless measured benefit justifies the reload.

## Additional candidate: Strata (2026-12-24)

The owner shared [Tweakers' Strata review](https://tweakers.net/reviews/15750/grote-ai-modellen-op-je-game-pc-zo-werkt-strata.html). [Strata upstream](https://github.com/Niko1221/Strata) is a native inference engine with specialized MoE placement across local GPU memory and system RAM, with SSD use for supported model components; it also optimizes CPU/GPU execution and context-cache allocation. The review reports Windows/Linux/macOS support and Qwen3.6/Qwen4-35B-A3B support. Verify actual model/version, license, platform and quantization compatibility before using it.

Evaluate Strata as a single-device performance and memory-efficiency baseline, especially on discrete-GPU Windows/Linux laptops with limited VRAM. Check whether upstream provides actual cross-device model/KV distribution; it is not established by the review. Local memory offload is not equivalent to pooling multiple computers. Compare sustained note quality, prefill/decode, actual 128K context, 16-bit KV where supported, RAM/VRAM/SSD use, cold/warm recovery and integration costs against the distributed candidate. Also investigate whether its local placement techniques are transferable to a distributed backend. Do not select or bundle an additional inference engine simply because it is available; retain the existing goal of choosing one validated distributed solution, unless evidence justifies revisiting the product decision.

## Pledged memory and planning assumptions

Revised expected minimum for the usual three-computer setup: 16 + 10–12 + 12 = 38–40 GB. Subtract a provisional 6 GB ASR reserve and 4 GB for audio, app, runtime and safety margin: 28–30 GB for LLM weights plus 128K KV. Retain the earlier 24 GB pooled budget as a constrained/degraded stress scenario, not the expected minimum. Expanded example: 8 + 16 + 14 + 10 = 48 GB; optional extra 5 GB = 53 GB. The revised estimates are not validated GPU budgets. These are voluntary system memory budgets (decimal GB), not guarantees of GPU-addressable memory. Actual GPU/CPU placement, shared/unified RAM, driver allocations, model loading peaks, network overhead and concurrent workloads must be measured independently. Do not allocate an entire 24 GB to an LLM.

Illustrative reserve: 6 GB for one active ASR worker, 3–4 GB aggregate additional runtime/mixer/UI/transfer headroom (measure per device; may be greater). Warm standby is allocated only if affordable. Prefer an 8–10 GB budget on a fast ASR machine. Leave additional margin for failure of a large contributor and conservative per-device allocation.

| Candidate | Published text GGUF weights, GB | FP16 KV at 131,072 tokens, GB | Weights + KV, GB |
|---|---:|---:|---:|
| Qwen3.5-9B Q6_K (bartowski) | 7.96 | 4.29 | 12.25 |
| Qwen3.5-9B Q8_0 (bartowski) | 9.80 | 4.29 | 14.09 |
| Qwen3.5-9B BF16 (bartowski) | 18.4 | 4.29 | 22.69 |
| Qwen3.6-35B-A3B Q4_0 (Pooled) | 20.84 | 2.68 | 23.52 |
| Qwen3.6-35B-A3B Q5_K_M (bartowski) | 25.9 | 2.68 | 28.58 |
| Qwen3.6-35B-A3B Q6_K (bartowski) | 30.9 | 2.68 | 33.58 |
| Qwen3.6-35B-A3B Q8_0 (bartowski) | 37.8 | 2.68 | 40.48 |
| Qwen3.6-35B-A3B BF16 (bartowski) | 71.1 | 2.68 | 73.78 |

Estimates only: file sizes are proxies for resident text weights (no vision/projector weights); actual allocation may differ. KV formula: context × full attention layers × 2 (K and V) × KV heads × head dimension × 2 bytes. Qwen3.5 4B/9B has eight full attention layers, four KV heads, head dim 256: 32 KiB/token; Qwen3.8 27B as described by Pooled has 64 KiB/token; Qwen3.6 35B-A3B has 20 KiB/token. Additional recurrent state, allocation alignment, per-device buffers, prefill/temporary activations, duplicated embeddings/output, runtime and transport are omitted. Confirm cache allocation per backend with actual GPU/RAM counters. Pooled officially documents Q4_0 for 35B and 27B, not support for every GGUF precision listed above. Its 35B max is 128K with an estimated ~23.5 GB room memory, whereas 27B max is currently 64K. Emergency KV quantization is separate from changing model weights; test engine support for each profile instead of assuming it.

Candidate benchmark priority:
1. First compare old 4B quantized note baseline with Qwen3.5 9B (Q6/Q8 and BF16 if supported) and Qwen3.6 35B-A3B Q4 using 16-bit KV. 9B Q6/Q8 is plausible for the 24 GB profile, with tight margins for Q8; 35B Q4 is promising for the usual 38–40 GB room; Q5 is borderline, and Q6 is a possible higher-budget candidate. Q5/Q6/Q8 35B weights are candidates, not verified supported Pooled builds. Measure full peak and per-device placement rather than relying on aggregate fit. Compare the larger model against higher-precision smaller models based on actual note quality, not parameter count.
2. Run 32K/64K/128K cumulative CRD3 workload, Dutch mixed-language test, short binary decisions (thinking disabled and constrained to one label where supported), note generation, memory/load/failover. Measure speed on heterogeneous consumer laptops and real session workloads. Use `benchmarks/crd3` for the public benchmark corpus.
3. Prove safe 38–40 GB deployment; test 48 GB, 24 GB degraded stress, and graceful failure with one 16 GB peer removed. After that peer leaves the normal three-device room, only 22–24 GB remains before ASR and runtime reserve, so a 35B Q4 room is unlikely to fit. Test reallocation and validated smaller-quantization recovery or a smaller prevalidated Qwen checkpoint/AI pause. Verify rate of incoming tokens versus prefill, visible note latency, long-context recall and native packaging.
4. Choose one engine and preferred LLM checkpoint, pin the ordered validated quantization artifacts and define automatic admission, recovery and fallback. The minimum profile and larger profile cannot be promised until tested.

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
