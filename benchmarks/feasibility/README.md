# Hydra feasibility kit

The [decision report](../../docs/FEASIBILITY-RESULTS.md) links each gate to the corresponding experiment. This kit uses public or authored fixtures by default. It runs without a product UI, room service, paid service or model provider. [Cloud measurements](results/cloud-cpu.json) follow the [report schema](report.schema.json). Run reports use seconds, milliseconds, bytes, KiB and tokens as indicated by field names. Median and p95 use linear interpolation. Publications should state the sample count.

## No-model checks and owner diagnostics

From a clean checkout, use Python 3.12:

| OS | Run and collect a local JSON report |
| --- | --- |
| Windows PowerShell | `py -3.12 benchmarks/feasibility/probe.py > hydra-hardware.json` |
| macOS | `python3 benchmarks/feasibility/probe.py > hydra-hardware.json` |
| Linux | `python3 benchmarks/feasibility/probe.py > hydra-hardware.json` |

Send back the three diagnostic JSON files after review. The inventory includes CPU, system memory, free space and available GPU/driver identifiers. The allocation probe touches 64 MiB by default and caps at 256 MiB. Driver inventory and detected VRAM are observations. Actual backend memory admission requires a model run. The scripts were verified on Linux x86-64. The Windows/macOS probe is portable Python source and remains physically unverified.

```sh
python3 -m unittest discover -s benchmarks/feasibility -v
python3 benchmarks/feasibility/fetch.py list
```

## Public artifact setup on Linux

Python 3.12, Git, C/C++ toolchain, FFmpeg and iproute2 are needed for the full suite. Isolated tests need Linux user/network namespaces with `unshare -Urn`. The WSS test also needs OpenSSL, NSS `certutil` and Chromium. Docker is optional. Commands below use a POSIX shell and run from the checkout root. CPU experiments use different processes and no relay. Leave real model runs out of model-free CI.

```sh
B="$PWD/benchmarks/feasibility"
LAB="$B/.local"
python3 -m venv "$LAB/venv"
P="$LAB/venv/bin/python"
"$P" -m pip install -r "$B/requirements.txt"
export PATH="$LAB/venv/bin:$PATH"

"$P" "$B/fetch.py" skippy-linux mesh-linux qwen05 q05-tokenizer jfk
tar -xf "$LAB/runtimes/skippy/skippy-v0.80.18-linux-x86_64-cpu.tar.gz" -C "$LAB/runtimes/skippy"
tar -xf "$LAB/runtimes/mesh-llm/mesh-llm-v0.81.0-x86_64-unknown-linux-gnu.tar.gz" -C "$LAB/runtimes/mesh-llm"
SKIPPY="$LAB/runtimes/skippy/skippy"
MESH="$LAB/runtimes/mesh-llm/mesh-bundle/mesh-llm"
Q05="$LAB/models/qwen-05.gguf"
Q4="$LAB/models/qwen-4b.gguf"
Q9="$LAB/models/qwen-9b.gguf"
"$SKIPPY" --version
"$MESH" --version
```

The [artifact manifest](artifacts.json) pins exact native build identities, repository revisions, model quantizations, file sizes and SHA-256. `fetch.py` checks sizes and SHA-256 before replacement. Large GGUF or Whisper downloads are explicit opt-ins. Direct download needs about the artifact size free; range downloading with `--jobs 8` needs up to twice that space for temporary parts. Windows and macOS users can fetch artifacts and run the probe from PowerShell or a POSIX shell on macOS, with their own platform-specific [Skippy releases](https://github.com/Mesh-LLM/skippy/releases/tag/v0.80.18) or [Mesh releases](https://github.com/Mesh-LLM/mesh-llm/releases/tag/v0.81.0).

To build the measured comparator binaries:

```sh
git clone https://github.com/ggml-org/whisper.cpp.git "$LAB/whisper"
git -C "$LAB/whisper" checkout c331e9ca30b539cb5104150cabd654b6d6cd011c
cmake -S "$LAB/whisper" -B "$LAB/whisper/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF
cmake --build "$LAB/whisper/build" --target whisper-cli -j 4
WHISPER="$LAB/whisper/build/bin/whisper-cli"

git clone https://github.com/ggml-org/llama.cpp.git "$LAB/llama"
git -C "$LAB/llama" checkout e4b54f391e206bd8c6527ee0d01ef16bf499b503
cmake -S "$LAB/llama" -B "$LAB/llama/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DGGML_RPC=ON -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF
cmake --build "$LAB/llama/build" --target llama-server -j 4
LLAMA="$LAB/llama/build/bin/llama-server"
```

The llama.cpp source build may fetch its optional UI bundle during configure/build. This is a build-time dependency and UI is disabled for these runs. Avoid comparing builds and ASR running together for a hardware admission decision.

## Native inference, split recovery and context

```sh
"$B/isolated.sh" loopback "$P" "$B/inference.py" --skippy "$SKIPPY" --weights "$Q05" \
  --work "$LAB/skippy-2" > "$LAB/skippy-2.json"
"$B/isolated.sh" loopback "$P" "$B/inference.py" --skippy "$SKIPPY" --weights "$Q05" \
  --peers 3 --delay-ms 2 --jitter-ms 1 --work "$LAB/skippy-3" > "$LAB/skippy-3.json"
"$B/isolated.sh" veth "$P" "$B/mesh.py" --mesh "$MESH" --weights "$Q05" \
  --work "$LAB/mesh" > "$LAB/mesh.json"
"$B/isolated.sh" loopback "$P" "$B/context.py" --llama "$LLAMA" --weights "$Q05" \
  --tokenizer "$LAB/models/q05-tokenizer.json" --profile qwen25 \
  --context 32768 --fill 7500 --timeout 540 --work "$LAB/ctx-32k" > "$LAB/ctx-32k.json"
```

Work directories must be new per run. Current clients enforce wall deadlines. The recorded 7.5K context, 9B replay and integrated bridge used socket read deadlines, so the commands give enough wall time for the observed Cloud load. Skippy stage transport uses the admitted plan and separate PIDs. Stage workers are started in reverse order. The fault test aborts the last worker after the first streamed text, checks for a request failure and starts all stages from a fresh volatile context. The first request on the new topology uses the original in-memory input. The test measures abort and cold rebuild. Live stage-state migration is a separate capability. Loopback RX includes HTTP request/response and stage traffic. Pooled/Dawn is a separate hardware qualification probe. Install `@pooled/cli@2.0.1 webgpu@0.6.1` with `npm install --prefix "$LAB/pooled"` then run `"$B/isolated.sh" loopback "$LAB/pooled/node_modules/.bin/pooled" host qwen3-1.7b`. This admission smoke fails early if Dawn has no adapter. A supported Vulkan, Metal or D3D12 device and cached artifacts are needed for a model comparison.

### Physical stage checks

1. Run the hardware probe on each machine, note available RAM/VRAM before starting and use a dedicated authenticated private test network. Keep raw Skippy stage TCP inside that network. Disconnect WAN after fetching tooling and weights. On each host verify `skippy doctor` and artifact hashes.
2. With the same artifact path visible on all peers, run `skippy plan-split --model-path /models/qwen-05.gguf --model-id hydra-lab --worker <A>:19400 --worker <B>:19401 --ctx-size 2048 --lanes 1 --output-dir split-plan`. Inspect the planned ranges, then distribute the plan and model to participants. Start B with `skippy serve --config split-plan/stage-1.json --stage-transport binary --worker-only`, then A with `skippy serve --config split-plan/stage-0.json --stage-transport binary --bind-addr 127.0.0.1:9337 --kv-cache-disk off`. Send a request on A with `skippy prompt --endpoint http://127.0.0.1:9337/v1 --model hydra-lab`. Keep lease/task IDs and runtime logs local. Stop B during decode, collect failure and elapsed times, start a fresh plan/worker pair and resend the same public fixture. Repeat with three worker endpoints and record per-node RSS/VRAM and accepted layer ranges. Cloud three-stage requests did not complete.
3. For the preferred 35B artifact, check disk before `"$P" "$B/fetch.py" --max-gib 24 qwen35-package-source q35-config q35-tokenizer`. Pin the [upstream package builder](https://github.com/Mesh-LLM/skippy/tree/09b894b3ee82dfd236dc42798e2bfb91afcb8054/crates/skippy-package-builder) to the Skippy release and follow its pinned Rust toolchain. Build via `cargo build --release -p skippy-package-builder`. Use the source GGUF and associated publisher metadata from [the original Qwen config](https://huggingface.co/Qwen/Qwen3.6-35B-A3B/blob/345d467b117d1fd5eda9b879a5988de9ae5f47a7/config.json) with `write-package "$LAB/models/Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf" --source-repo unsloth/Qwen3.6-35B-A3B-GGUF --source-revision a483e9e6cbd595906af30beda3187c2663a1118c --source-file Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf --model-id unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL --publisher-metadata "$LAB/models/q35-config.json" --out-dir qwen35-package`. Verify with `skippy-package-builder verify-package-v2 qwen35-package --source "$LAB/models/Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf"`. Validate the release-matched package admission path before benchmarking. Raw GGUF split parity from Qwen2.5 does not establish 35B compatibility.
4. For a single-device filled run on suitable hardware use `context.py --skippy "$SKIPPY" --weights <verified-gguf> --tokenizer <pinned-tokenizer.json> --profile qwen35 --context 131072 --fill 120000 --timeout 1800 --work <new-directory>` in the loopback namespace. For a package-backed staged run, replace `--skippy "$SKIPPY"` with `--endpoint http://127.0.0.1:9337 --once` on stage zero and run again after a manual rebuild. Record exact API counts, cache hits, early/middle/late recall, warmed versus rebuilt state and peak memory per process and device. Test 8192, 32768, 65536 and 131072 settings with fills and room for output. Repeat with 38–40 GB, 48 GB and 24 GB of total pledges, then remove the largest peer and account for ASR and system reserve. Check actual backend/VRAM per device rather than summing overlapping unified memory. The cloud 35B gate is blocked. To verify the intended input without loading weights, run `"$P" "$B/context.py" --tokenizer-only --tokenizer "$LAB/models/q35-tokenizer.json" --profile qwen35 --context 131072 --fill 120000`.

## Session replay

The pinned CRD3 preparation is the existing upstream corpus path. Replay reads only the turn field from a verified episode and keeps references out of prompts. CRD3 is CC BY-SA 4.0 as declared by [CRD3](../crd3/README.md). C2E012 and C1E114 are training fixtures. C2E031 is a held-out episode, with a short inference sample plus whole-episode sizing.

```sh
"$P" "$B/fetch.py" --jobs 8 qwen4 qwen9 q4-tokenizer q9-tokenizer
"$P" benchmarks/crd3/prepare.py --output "$LAB/crd3" --tokenizer Qwen/Qwen3.5-9B \
  --tokenizer-revision c202236235762e1c871ad0ccb60c8ee5ba337b9a
"$P" benchmarks/crd3/prepare.py --episode C2E031 --output "$LAB/crd3"
"$B/isolated.sh" loopback "$P" "$B/run_replay.py" --skippy "$SKIPPY" --weights "$Q05" \
  --work "$LAB/notes-05" -- --authored --tokenizer "$LAB/models/q05-tokenizer.json" \
  --profile qwen25 --inspect-authored --reserve 48 > "$LAB/notes-05.jsonl"
"$B/isolated.sh" loopback "$P" "$B/run_replay.py" --llama "$LLAMA" --weights "$Q4" \
  --context 4096 --work "$LAB/notes-4" -- --authored --tokenizer "$LAB/models/q4-tokenizer.json" \
  --profile qwen35 --reserve 48 --prompt-version 2 > "$LAB/notes-4.jsonl"
"$B/isolated.sh" loopback "$P" "$B/run_replay.py" --llama "$LLAMA" --weights "$Q9" \
  --context 4096 --work "$LAB/notes-9" -- --crd3 "$LAB/crd3/C2E031.json" \
  --tokenizer "$LAB/models/q9-tokenizer.json" --profile qwen35 --limit 24 --turn-s 5 \
  --interval-s 60 --reserve 48 --request-timeout 420 > "$LAB/notes-9.jsonl"
```

`--detail uitgebreide` changes the detail instruction. Model generation uses seed 42, temperature 0, explicit reserves and JSON-schema decisions and note payloads. Metrics include exact response token usage and an offline template/tokenizer count. The prompt puts growing transcript first and changes requests after it. Cache reuse is observed from runtime usage fields. Use `--cache off` for the Skippy cold baseline. Cumulative replay stops at declared overflow and keeps input in RAM while running. The fact score checks annotated literal terms. Review authored output with `--inspect-authored` when assessing factual claims, corrections and repetitions. This flag is confined to the committed authored fixture. A held-out clip without manually labeled events provides a functional check. Quality scoring uses annotated events.

### Private opt-in

Default runs, the public server runner, demos, and CI use public/authored material. To evaluate private turns, prepare `[{"turn":"…"}]` under a permitted local, unsynced directory outside the Git worktree. Cache dependencies and weights beforehand. Start the server and `replay.py --private-local-json <local-file>` together in the offline loopback namespace. Disable runtime telemetry, request logs, persistent KV and core dumps. Redirect runtime streams to the null device and keep the JSON report local. For Skippy pass `--telemetry-level off --kv-cache-disk off --prefix-cache-turn-persistence off` and set `SKIPPY_ANALYTICS=0`. Use the pinned tokenizer, profile and context to match the server. No note or transcript is printed, and private per-interval results are omitted. Use the original private assets read-only and delete only your temporary copies according to the agreed policy. Publication requires separately approved aggregate metrics.

## Audio and clock simulation

Fetch public JFK speech from the pinned whisper.cpp sample. The speech is the U.S. presidential inaugural address. The second speaker is excerpt `1272-128104-0000` from the [LibriSpeech ASR corpus](https://www.openslr.org/12/) by Panayotov et al., CC BY 4.0, via the pinned Hugging Face dummy snapshot. Neither recording is committed. The mixed fixture uses two sequential speakers, three synthetic microphone streams with known offset and drift, added echo/noise, and one dropout. Separate-span WER reruns ASR on the known speaker windows. The whole-clip WER includes any boundary effects.

```sh
"$P" "$B/fetch.py" whisper-tiny fw-tiny libri
"$P" "$B/fetch.py" --jobs 8 whisper-large-v3 fw-large
git clone https://github.com/CN-UPB/WASN.git "$LAB/wasn"
git -C "$LAB/wasn" checkout 9b2590eb104abcde2a35af52c74d64ce30bf5ae2
DXCP="$LAB/wasn/DXCPPhaT_demo/system/DXCP_PhaT/dxcp_phat.py"
"$P" "$B/audio.py" --jfk "$LAB/audio/jfk.wav" --backend faster --weights "$LAB/models/fw-large" \
  --threads 4 --repeat 2 > "$LAB/faster-large.json"
"$P" "$B/audio.py" --jfk "$LAB/audio/jfk.wav" --backend native --whisper "$WHISPER" \
  --weights "$LAB/models/ggml-large-v3.bin" --threads 4 --repeat 1 --timeout 300 > "$LAB/native-large.json"
"$P" "$B/audio.py" --jfk "$LAB/audio/jfk.wav" --libri "$LAB/audio/libri.parquet" \
  --backend native --whisper "$WHISPER" --weights "$LAB/models/ggml-tiny.bin" --wasn "$DXCP" \
  --repeat 1 > "$LAB/mix.json"
"$B/isolated.sh" loopback "$P" "$B/bridge.py" --jfk "$LAB/audio/jfk.wav" --libri "$LAB/audio/libri.parquet" \
  --whisper "$WHISPER" --weights "$LAB/models/ggml-tiny.bin" --llama "$LLAMA" --llm-weights "$Q4" \
  --work "$LAB/bridge" > "$LAB/bridge.json"
```

The baseline aligns offset and linear drift with SciPy cross-correlation and resampling, then compares calibrated adaptive channel selection, weighted coherent summing and FFmpeg `afftdn`. The upstream WASN adapter is evaluated independently and records a compatibility failure if it encounters one. The native CLI is launched cold for each clip and sends audio/transcripts through pipes. faster-whisper loads once and measures the full consumed segment iterator. Keep the two measurement lifecycles in mind when comparing RTF.

## Browser and native network

```sh
"$B/isolated.sh" veth "$P" "$B/network.py" --wav "$LAB/audio/jfk.wav" > "$LAB/webrtc.json"
"$B/isolated.sh" veth "$P" "$B/wss.py" --work "$LAB/wss" --wav "$LAB/audio/jfk.wav" \
  --task-nss > "$LAB/wss.json"
```

`network.py` uses headless Chromium and aiortc with no STUN/TURN. It attempts service-worker cached rejoin, native echo and real browser media/data paths. The tested dependency set pins pyOpenSSL/cryptography after an aiortc DTLS interoperability failure with newer versions. The WSS diagnostic uses a one-day local CA and normal TLS verification. Run `--task-nss` only with a dedicated test user's NSS store. It adds a uniquely named CA for the test process and deletes that entry at teardown. Keep the ignored test directory private while the run is active. The diagnostic sends public fake microphone PCM through AudioWorklet, reports receiver sample counts and two authenticated sessions, and refuses bad credentials. Both bind only to loopback. Browser service-worker caching was tested in the WebRTC harness. Cloudflare Pages first download and offline bootstrap from that origin remain unverified.

### Owner browser and audio checks

On an isolated test LAN with WAN unplugged, run the manual diagnostics with a trusted certificate whose SAN matches the private LAN listener address. Use public stimulus audio or a short capture with consent. The receiver consumes audio in memory and reports counts.

```sh
"$P" "$B/wss.py" --listen 192.168.1.23 --cert /path/to/lan-cert.pem --key /path/to/lan-key.pem \
  --listen-seconds 180 > "$LAB/phone-metrics.json"
```

Replace the example address with the selected laptop's test-LAN address. Copy the temporary credential from the local terminal. Keep port 19091 on the isolated private test LAN. Install only the intended test trust anchor using each device's normal settings and verify the browser sees a trusted origin. Do not ignore certificate errors. Test iOS Safari and Android Chrome separately:

1. Record OS/browser/build, Wi-Fi band/access-point client isolation and trusted origin. Grant foreground microphone access on one phone and deny it on the other. On the allowed phone verify increasing sample counts. Verify the denied one yields no frames and can still use the control plane.
2. Verify unauthenticated join fails, then rejoin the same logical room with an authorized credential. Reload after caching with WAN unavailable, then disable/re-enable Wi-Fi. Record interruption, gaps, retry latency and the actual direct path. Test screen lock separately as a capability check.
3. Use a fixed public stimulus near alternating microphone positions for ten minutes. Compare best mic against fused WER, per-speaker coverage, capture jitter and real-time Whisper backlog under concurrent LLM prefill. Confirm resumable ASR has enough RAM-only overlap, and that replayed sample ranges commit once.
4. Repeat the load test on actual laptops with model transfer and one worker removed. Record cold and warm rejoin, per-device budgets and the eventual thermal plateau before accepting any default profile.

Keep the manual listener on the dedicated private test network. Automated tests bind only to loopback.

## Sprint 2 native reproduction

See the [sprint 2 report](../../docs/FEASIBILITY-SPRINT-2-RESULTS.md) for gates and the [separate Cloud JSON](results/sprint-2-cloud.json) for individual runs. The following commands run from the checkout root after the public artifact setup above. Replace work directory names for repeats. Each work directory must be new.

```sh
B="$PWD/benchmarks/feasibility"
LAB="$B/.local"
P="$LAB/venv/bin/python"
SKIPPY="$LAB/runtimes/skippy/skippy"
MESH="$LAB/runtimes/mesh-llm/mesh-bundle/mesh-llm"
Q05="$LAB/models/qwen-05.gguf"

# Requires Git, Make, GCC/G++, ZeroMQ 4 runtime. Installs nothing system-wide.
"$B/build_prima.sh" manual
PRIMA="$LAB/bin/manual"
for n in 1 2 3 4 5; do
  "$B/isolated.sh" loopback "$P" "$B/sprint2.py" --binary "$SKIPPY" --weights "$Q05" \
    --nodes "$n" --address-space-mib 3072 --work "$LAB/skippy-matched-$n"
  "$B/isolated.sh" loopback "$P" "$B/sprint2.py" --engine prima --binary "$PRIMA/llama-server" \
    --worker-binary "$PRIMA/llama-cli" --weights "$Q05" --nodes "$n" \
    --address-space-mib 3072 --work "$LAB/prima-matched-$n"
done
```

The planner's layer bounds, stage IDs and listening endpoints populate `topology.json`. Share it with **all** stages. The terminal must be able to reach stage 0's binary endpoint. Stage 0's OpenAI API remains on loopback. The original reproducer is still available with `inference.py --peers 3 --legacy-no-topology`. The current reproducer below records native telemetry and runs actual multi-token outputs. Add `--legacy-no-topology` for the expected failure or `--prefill-fault --debug` alongside `--recovery` to test the prefill fault.

```sh
SKIPPY_STAGE_REPLY_TIMEOUT_SECS=6 SKIPPY_TELEMETRY_STDERR=1 \
  "$B/isolated.sh" loopback "$P" "$B/sprint2.py" --binary "$SKIPPY" --weights "$Q05" \
  --nodes 3 --debug --recovery --work "$LAB/skippy-three-rebuild"
"$B/isolated.sh" loopback "$P" "$B/sprint2.py" --binary "$SKIPPY" --weights "$Q05" \
  --nodes 3 --delay-ms 2 --jitter-ms 1 --work "$LAB/skippy-three-delay"
"$B/isolated.sh" veth "$P" "$B/mesh.py" --mesh "$MESH" --weights "$Q05" --split-nodes 3 \
  --work "$LAB/mesh-managed"
```

For a larger common checkpoint, fetch `qwen15` and substitute `--fixture qwen15 --weights "$LAB/models/qwen-15.gguf"`. For the hybrid gate fetch `qwen4`, use `--fixture qwen4` and pass the pinned 4B GGUF. The builder's optional scheduler mode needs CMake/Ninja on PATH and compiles pinned HiGHS and fio. Run profiling with a fresh ignored working directory, since upstream fio performs temporary storage benchmarks there. It can write a 1 GiB fixture per rank during profiling. Benchmark one topology at a time.

```sh
export PATH="$LAB/venv/bin:$PATH"
"$B/build_prima.sh" scheduler
mkdir -p "$LAB/prima-profile"
(
  cd "$LAB/prima-profile"
  export PATH="$LAB/bin/scheduler:$PATH"
  "$B/isolated.sh" loopback "$P" "$B/sprint2.py" --engine prima \
    --binary "$LAB/bin/scheduler/llama-server" --worker-binary "$LAB/bin/scheduler/llama-cli" \
    --weights "$Q05" --nodes 3 --auto-schedule --trials 1 --startup-timeout 140 \
    --address-space-mib 3072 --work "$LAB/prima-auto-split"
)
```

Use `--layer-window 4 8 12` on a manual three-rank run for unequal stage sizes. On Linux, `--rank-threads 2 1 1 --rank-address-space-mib 3072 3072 2048` exercises differing process constraints. Those address limits apply to the programs. The upstream profiler can still see the namespace/host capacity. For a common injected latency sweep use `tc qdisc replace dev lo root netem delay 2ms 1ms` and 8 ms/1 ms inside disposable loopback namespaces only. The Cloud kernel used here lacks `netem`.

The context and CRD3 tools also accept `--prima "$PRIMA/llama-server"`. The two 8K trials used `--profile qwen25 --context 8192 --fill 7550 --timeout 90`. For higher configured and filled levels use the 4B hybrid or the chosen package where supported and use e.g. `--context 32768 --fill 30000`, `--context 65536 --fill 60000` and `--context 131072 --fill 120000`. Use the matching tokenizer and architecture profile, and set a realistic per-request deadline. For physical split use an already admitted local stage-zero API via `context.py --endpoint http://127.0.0.1:9337 --once`, with the exact source checkpoint and tokenizer. Check `verified_fill` and early/middle/late recall in the report. Allocate only profiles with measured headroom on each worker. The 35B physical test requires the exact pinned source and correctly admitted layer package, adequate space and f16 state measured on all peers. The held-out pilot used `--crd3 "$LAB/crd3/C2E031.json" --limit 24 --turn-s 5 --interval-s 60 --reserve 48 --request-timeout 35` with Qwen2.5 0.5B.

## Sprint 2 owner diagnostics

The owner entry point requires Python 3.12 or newer. It is the same diagnostic under both wrappers. `--prepare` authorizes downloads of approximately 500 MB of pinned public weights and runtimes. After preparation, repeat without that flag. Use the existing OS permissions and an isolated, trusted test LAN when opening stage ports. The public prompts are built into the tool.

| Computer | Command from the repository root |
| --- | --- |
| Windows x64 PowerShell | `./benchmarks/feasibility/diagnose.ps1 --prepare --work benchmarks/feasibility/.local/windows-cpu > windows-cpu.json` |
| macOS arm64 | `./benchmarks/feasibility/diagnose.sh --prepare --work benchmarks/feasibility/.local/macos-cpu > macos-cpu.json` |
| Linux x64 | `./benchmarks/feasibility/diagnose.sh --prepare --work benchmarks/feasibility/.local/linux-cpu > linux-cpu.json` |

Add `--gpu vulkan` on Windows/Linux or `--gpu metal` on macOS and pick a fresh work directory. The opt-in GPU probe enumerates the selected backend's devices and tries real one-layer inference, then four layers if the first passes. The report keeps the CPU result on GPU failure. It checks logged offload alongside valid output. These small probes give a lower bound. Increase workloads only on machines with observed spare RAM/VRAM. Use `--binary` or `--gpu-binary` with an independently verified bundle when the pinned wrapper matrix lacks your platform. On Windows keep the native DLLs next to the executable's bundle layout. The launcher was exercised under Linux. PowerShell, macOS and actual GPU runs require owner hardware.

For a three-computer LAN run, prepare each peer first. The following examples use private IP placeholders and the shell wrapper. Use the PowerShell wrapper with the same arguments on Windows.

1. On the coordinator run `diagnose.sh --work benchmarks/feasibility/.local/lan-plan --plan 192.168.10.11:19400 192.168.10.12:19401 192.168.10.13:19402`. For two peers omit the last endpoint. Use your actual interface addresses. Allow the corresponding ports only on the trusted test LAN, including the terminal-to-coordinator return port.
2. Copy the assigned `stage-1.json` or `stage-2.json` and the adjacent `topology.json` from `lan-plan/plan` to each peer privately. Start the final peer first via `diagnose.sh --worker PATH/TO/stage-2.json --work benchmarks/feasibility/.local/lan-worker > worker.json`. Start stage 1 the same way using its own stage file. Each worker verifies the local pinned fixture, rebinds only its local model paths and listens for up to 180 seconds by default.
3. With workers ready, run `diagnose.sh --coordinate benchmarks/feasibility/.local/lan-plan/plan --work benchmarks/feasibility/.local/lan-coordinator > coordinator.json`. Repeat with Windows in a different role and new work directories. Same-machine tests use `127.0.0.1` with unique per-stage ports. The worker's readiness result covers listener availability. Use the coordinator's output and each worker's local stage log to verify actual inference.
4. Review the JSON before sharing it. Keep raw logs, LAN plans and start-up diagnostics local. Release binaries, model files and private inputs belong outside Git.

### Browser owner diagnostic

Stage `rtc.html` (serve as `index.html`), `rtc.js`, `pcm.js` and `sw.js` at the root of a **dedicated, trusted HTTPS test origin**. Use an existing test/static host with authorization and a valid certificate. Visit the origin once to cache the files. From the native machine, with the kit's `aiortc`, `aiohttp` and `playwright` installed, run `python3 benchmarks/feasibility/rtc_copy.py --manual`.

Enter the local receiver code in the browser. Enable the microphone only for a consented test phrase. Create the offer and paste it into the receiver terminal. Paste the receiver's answer into the browser and connect. The receiver prints frame counts, timestamps and gap counts without saving audio. A run lasts 15 seconds from answer creation. Keep the two JSON signaling strings and code local. Repeat with the WAN disconnected after caching the page, then on a reload, after Wi-Fi loss, and on a phone after locking/unlocking. Record browser/OS version, permission dialogs, reachability, track mute/end, recovery and whether the receiver saw nonzero audio. This copied signaling path requires user action. A test receiver and no-relay SDP exchange do not supply automatic room discovery.

For automated repro in Cloud Linux, `veth-user` keeps the browser non-root and removes ambient capabilities before running it. Use Chromium's own sandbox and a temporary test CA, or Playwright Firefox's isolated NSS profile.

```sh
"$B/isolated.sh" veth-user "$P" "$B/rtc_copy.py" --wav "$LAB/audio/jfk.wav" \
  --task-nss --work "$LAB/rtc-https-copy"
"$B/isolated.sh" veth-user "$P" "$B/rtc_copy.py" --firefox --data-only \
  --wav "$LAB/audio/jfk.wav" --work "$LAB/rtc-firefox-data"
"$B/isolated.sh" veth-user "$P" "$B/wss.py" --chromium-sandbox --task-nss \
  --wav "$LAB/audio/jfk.wav" --work "$LAB/wss-repeat"
```

Use `--task-nss` only with an existing disposable Chromium test environment. It adds the short-lived CA during the test and removes it afterward. The manual HTTPS origin uses the phone's normal trust store. The WSS test is an independent same-origin reference.

Add `--cross-origin` to the WSS command for the two-origin variant. It serves static assets on a separate HTTPS origin, denies a wrong Origin on the native WSS upgrade, verifies the room credential, and stops the static server before the second PCM trial. Both endpoints still need browser-trusted TLS.

### Concurrent native ASR pilot

Build the pinned Whisper CLI using the existing native build instructions. Fetch `whisper-tiny` and `jfk` and prepare held-out episode C2E031 as above. The pilot runs three baseline clips, then repeats the 11 s public clip while the actual 24-turn replay runs.

```sh
"$B/isolated.sh" loopback "$P" "$B/concurrent_asr.py" --engine skippy --binary "$SKIPPY" \
  --weights "$Q05" --whisper "$WHISPER" --asr-weights "$LAB/models/ggml-tiny.bin" \
  --wav "$LAB/audio/jfk.wav" --crd3 "$LAB/crd3/C2E031.json" \
  --tokenizer "$LAB/models/q05-tokenizer.json" --work "$LAB/skippy-asr"
```

For Prima use `--engine prima --binary "$PRIMA/llama-server"`. The report includes bounded overlap, per-clip real-time factors and the existing replay metrics. Reproduce full-session and large-v3 performance on the physical candidate hardware before setting room resource budgets.
