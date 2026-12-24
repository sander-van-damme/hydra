# Hydra browser qualification

Date: 2026-12-24. The owner reopened the browser versus native deployment decision. Native-first remains the provisional baseline until this comparison is complete, not a final architecture lock.

## Lightweight test (no model download)

Open [hydra-browser-benchmark.html](hydra-browser-benchmark.html) on GitHub, click **Download raw file**, and open the downloaded HTML in the actual browser being tested. It is self-contained, no external scripts or network requests. Prefer serving the identical file from a trusted HTTPS origin for final verification; local file origins can behave differently. Do not equate lack of cross-origin isolation in file mode with lack of WASM threads on the eventual deployed site.

1. Try stable, updated Chrome, Edge and Firefox where available on each laptop. For ChromeOS, start with Chrome; include macOS if available. Use defaults before trying experimental flags.
2. Run the initial 64 MiB smoke test in a dedicated worker. If that fails, test the main thread once. Note adapter identity, whether fallback/software, shader-f16 actual test, GPU limits, errors, WebAssembly SIMD/shared memory isolation, and optional microphone permission.
3. On success, increase GPU working set deliberately in steps (256 MiB, 512 MiB, 1 GiB, 2 GiB and then higher only within voluntary device budget). This stress test may hang the browser/driver. Save other work, stop on sluggishness, do not attempt to allocate all computer memory. Save JSON between steps in case a later test crashes. Fill and retouch are verified sample readbacks; all buffers remain allocated until cleanup. Neither maxBufferSize nor a passing test reports physical VRAM, and paging may make the working set slow.
4. Save the JSON report for each browser/device. Separately record actual OS RAM, GPU/VRAM, available memory budget, driver version and any OS-observed slowdown. No telemetry or audio recording is performed.

The current HTML is a synthetic qualification tool; JavaScript syntax and missing API/adapter/insecure-context paths were tested in Node. Actual GPU shader execution and hardware stability must be checked on the participating laptops (no GPU-enabled browser available in the authoring environment). Do not label this an LLM benchmark.

## Real workloads, after qualification

- Browser (Pooled) vs its native CLI: use identical supported Qwen checkpoints, weight precision and context, actual filled 32K/64K/128K, same peer topology, network and transcript replay. Record per-node RAM/VRAM, CPU, first-token/prefill, sustained decode, decision-to-note latency, model loading peak, cache growth/rebuild, GPU device loss, and reconnect/failover. Native WebGPU still shares driver constraints; compare as appropriate with Strata and a native distributed alternative (see native-inference.md).
- Test CPU/WASM transcription separately on a non-WebGPU peer, then native Whisper, against the same anonymized/public audio; measure quality, sustained real-time factor and interference with LLM duties. Prove real microphone capture and LAN data sharing and cache persistence in the actual deployed HTTPS/offline setup, not only API availability.
- Browser-first is a viable decision only if the intended room can actually meet note quality, concurrent sustained workload, context memory and reliability requirements on stable browsers without bespoke experimental process flags. A browser without acceleration can still participate for notes/files/microphone or validated CPU tasks. If key devices fail GPU/long-context qualification or recovery, prioritize native or benchmark a browser UI with an optional native compute node. A hybrid must not imply two unrelated inference engines in the final product.

## Reference compatibility snapshot

- [GPUWeb implementation status](https://github.com/gpuweb/gpuweb/wiki/Implementation-Status) (updated 2026-10-02): modern Chromium supports WebGPU by default on Windows x86/x64, macOS and compatible ChromeOS hardware; Linux Intel Gen12+ in Chromium 144, NVIDIA Wayland with supported drivers in Chromium 147, other Linux setups more limited. Firefox ships Windows and Apple Silicon, while stable Linux/Intel macOS remain more restricted in the cited status.
- [Firefox experimental features](https://developer.mozilla.org/en-US/docs/Mozilla/Firefox/Experimental_features): Linux/Intel macOS remain Nightly in the default-enablement guidance. Test the actual browser installation; browser/version support is not GPU/driver/model capability.
