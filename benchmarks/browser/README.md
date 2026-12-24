# Hydra browser qualification

Date: 2026-12-24. Historical browser-compute qualification; native-first compute is now confirmed. A browser client for mobile microphone/session participation is required, but browser inference is conditional on the chosen engine supporting it, without a separate inference implementation. This test remains available for targeted compatibility research, not a Stage 0 blocker.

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
- These browser-compute tests are optional unless the selected native engine has a practical compatible WebGPU/WASM build. Required browser client acceptance is authenticated same-room joining, secure microphone capture and session interaction, including offline LAN. No independent browser inference engine.

## Reference compatibility snapshot

- [GPUWeb implementation status](https://github.com/gpuweb/gpuweb/wiki/Implementation-Status) (updated 2026-10-02): modern Chromium supports WebGPU by default on Windows x86/x64, macOS and compatible ChromeOS hardware; Linux Intel Gen12+ in Chromium 144, NVIDIA Wayland with supported drivers in Chromium 147, other Linux setups more limited. Firefox ships Windows and Apple Silicon, while stable Linux/Intel macOS remain more restricted in the cited status.
- [Firefox experimental features](https://developer.mozilla.org/en-US/docs/Mozilla/Firefox/Experimental_features): Linux/Intel macOS remain Nightly in the default-enablement guidance. Test the actual browser installation; browser/version support is not GPU/driver/model capability.
