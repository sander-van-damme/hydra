# Hydra Mesh room diagnostic

This is a test plugin for Mesh LLM v0.81.0. It uses the public protobuf control connection and existing Mesh channels and stream bridges. The browser uses the same Hydra room through an authenticated HTTP/WSS gateway in the plugin. See the [experiment report](../../../docs/FEASIBILITY-SPRINT-3-RESULTS.md).

## No-model Linux lab

From the repository root:

```sh
B="$PWD/benchmarks/feasibility"
L="$B/.local"
python3 -m venv "$L/venv-s3"
P="$L/venv-s3/bin/python"
"$P" -m pip install -r "$B/sprint3/requirements.txt"
"$P" "$B/sprint3/prepare.py"
"$P" "$B/fetch.py" mesh-linux jfk
tar -xf "$L/runtimes/mesh-llm/mesh-llm-v0.81.0-x86_64-unknown-linux-gnu.tar.gz" -C "$L/runtimes/mesh-llm"
MESH="$L/runtimes/mesh-llm/mesh-bundle/mesh-llm"
export PLAYWRIGHT_BROWSERS_PATH="$L/browsers"
"$P" -m playwright install firefox
"$B/isolated.sh" veth-user "$P" "$B/sprint3/lab.py" --mesh "$MESH" \
  --work "$L/s3-local" --veth --tls --mib 10 100 --chromium /usr/bin/chromium \
  --browser chromium firefox --audio-fixture "$L/audio/jfk.wav"
```

TLS automation expects OpenSSL, NSS `certutil`, an existing disposable Chromium NSS database, Chromium and Linux user/network namespaces. It installs ephemeral test trust and removes it afterwards. Firefox uses an isolated profile. On a headless local OS or GitHub-hosted runner, the loopback smoke uses the browser's secure-context exception for localhost under HTTP. It uses local transport without enforcing runner-wide WAN isolation and makes no claims about physical TLS trust or browser permissions for a private LAN address. Use the same command without `--tls --veth` for the native loopback test, or `python benchmarks/feasibility/sprint3/ci.py --browser chromium firefox --report hydra-ci.json` for the clean-runner setup including pinned downloads. The workflow adds Edge on Windows and WebKit on macOS. Reports are written to stdout; start each local run in a new `--work` directory.

For the large offline run use `--mib 1024` with about 6 GiB of free space. Fetch `qwen05` before isolation and add `--share-public-weights "$L/models/qwen-05.gguf"` to verify transfer of the pinned weight file through the generic file module.

Add `--rotate-gateway` to kill and replace the active browser gateway. Add `--concurrent-browsers` on Linux with `--tls` to send simultaneous PCM from Chromium, Firefox and a native node to a separate native peer. Use small files in the browser because the test page verifies the downloaded digest in memory.

## Protocol

- `hydra.control.v1` carries a version, room, generation, sender, message ID and kind. Mesh provides the authenticated source endpoint on receive. The plugin checks membership and exact identity, fences stale generations and deduplicates recent message IDs. It uses directed and broadcast messages for ping, room metadata, notes and RAM-only input synchronization.
- `hydra.files.v1` advertises a SHA-256 digest, length and display name. After an authorized directed, expiring grant the requester opens a Mesh bidirectional stream. The receiving plugin serves only the exact authorized digest from the shared directory. The receiver writes bounded frames into a transient file and verifies size and SHA-256 before making it available. A reverse acknowledgment closes the transfer. Failed or canceled uploads discard the temporary file. The default experiment caps one file at 1 GiB, the catalogue at 16 items and concurrent HTTP transfers at four. Recovery can reuse a previously verified local copy; an interrupted transfer starts again from zero.
- `hydra.audio.v1` transports individual, ephemeral PCM16 frames. The binary header is little-endian `u32 sequence, u64 firstSample, u64 sourceMonotonicMicros, u32 sampleRate, u16 channels`, then signed little-endian mono samples. Synthetic sources send 960 samples per nominal 20 ms at 48 kHz. Browser microphone capture uses an AudioWorklet. The native gateway meters gaps, sample-counter gaps, late/reordered frames, jitter, and time since last frame. Receiver-minus-source elapsed time is observable; clock offsets and true drift are unqualified on one host. The plugin retains counters and ephemeral source metadata, plus one frame during relay. A browser sheds frames if its local WebSocket buffer exceeds the bound.
- `/api/join` accepts a short code and a per-device high-entropy grant. Other endpoints use that device credential as bearer authorization; audio authenticates its first WebSocket message. The local gateway checks its configured browser Origin. The external Mesh host uses owner allowlisting. The test scripts use a disposable shared owner identity to attest nodes; for a production deployment use per-device credentials, a secure onboarding exchange and an owner-signed admission policy. The sandbox covers the room, never arbitrary host files.

## Managed inference and speech

```sh
"$P" "$B/fetch.py" qwen05
"$B/isolated.sh" veth-user "$P" "$B/sprint3/lab.py" --mesh "$MESH" \
  --work "$L/s3-locked" --veth --weights "$L/models/qwen-05.gguf" \
  --lock-manifest ea3fae454552fcfa69cc2b182160fec78542c92ddf1d233482a6d64405ba997b \
  --nodes 4 --observer --require-stages 3 --mib 10
```

The lock uses the verified GGUF manifest identity and assigns contiguous layer ranges. With equal budgets it orders compute peers by endpoint ID, matching the pinned coordinator election rule. The observer hosts the room plugin without model weights and keeps the RAM input and notes during a cold restart of compute peers. Remove `--observer` to test four compute stages, or omit `--lock-manifest` to test automatic placement. Compare actual admitted owners and layer bounds rather than membership count. The hybrid trial uses `--layers 32 --budget 4 --weights "$L/models/qwen-4b.gguf" --lock-manifest c49eaf98d2b411c8c22129212440ac45974a54761493598924ce2dd65ad1b3d4`. Install or cache weights before disabling WAN. Public-model tests use short authored prompts only.

For the speech probe fetch `whisper-tiny` and `jfk` and add `--speech "$L/models/ggml-tiny.bin" --audio-fixture "$L/audio/jfk.wav"` to a new **no-LLM** run. Add `--whisper-cli /path/to/whisper-cli` for standalone comparison, or `--skippy-speech /path/to/skippy` to attempt the same native realtime protocol in standalone Skippy. These probes compare events and rates without saving audio or transcription text.

## Owner LAN test

Use real Windows x64, Linux x64 and macOS arm64 machines on one private LAN. Install Python 3.12 and the listed requirements on each machine. Run `prepare.py` and fetch the matching pinned `mesh-windows`, `mesh-linux` or `mesh-macos` archive. Extract the complete bundle preserving the DLL or dylib layout. Set `MESH` to the actual executable and run `owner.py init --mesh "$MESH" --room ./lab-room` once. Privately copy `room.json` and the **disposable** `owner.json` to the other test machines. These files contain credentials. Keep them out of Git and ordinary shared logs.

Use a browser-trusted test CA and certificates with a SAN for each actual hostname or private address. Install trust only in a dedicated test profile under your control. Gateway port is 19610 plus slot, Mesh UDP port is 19640 plus slot. Use existing platform permissions on the trusted private network. The browser example below assumes slot 0 and a certificate for `lab-a.example.test` resolving locally. Add `--join /path/to/bootstrap.join` and use distinct slots 1 and 2 on the other machines. Copy the seed's `bootstrap.join` privately. Local security still depends on the test owner and device grants.

```sh
python3 benchmarks/feasibility/sprint3/owner.py serve --mesh "$MESH" --room ./lab-room \
  --work ./lab-a --slot 0 --ip 192.168.10.11 --origin https://lab-a.example.test:19610 \
  --cert /path/to/lab-a-cert.pem --key /path/to/lab-a-key.pem
```

On Windows use PowerShell with `py -3.12`, the native `mesh-llm.exe` and PowerShell paths, in a single line or with PowerShell line continuation. Keep the same arguments. Connect the three desktop browsers and any phones using their locally trusted HTTPS URLs. Use the same code and distinct grants `browser-a`, `browser-b`, `browser-c`, `android` and `ios` from your room JSON. From a native shell, use `owner.py client --url https://lab-a.example.test:19610 --ca /path/to/test-ca.pem --room ./lab-room status`. Use `--participant native-b` and `--participant native-c` on the second and third native clients. Change `status` to `put ./explicit-fixture.bin`, `get DIGEST` with `--output ./received.bin`, `delete DIGEST` or `signal 0` for the first peer. For consented native microphone tests, install FFmpeg, specify its input with `--device` and run `capture 0`. Use a DirectShow device name on Windows, an AVFoundation audio source on macOS, or a PulseAudio source on Linux. Capture runs three seconds with no recording file. Native hardware capture requires a physical test.

Test all six endpoint directions, then stop the seed and repeat via a surviving gateway using the existing high-entropy device credential. Cycle Wi-Fi, reload the browser from cache, rotate the seed across all three OSs and record firewall prompts/discovery. Test Android and iOS foreground microphone, pause/resume and screen lock with consent. A different browser origin needs valid TLS and local room introduction. No public rendezvous or TURN is part of the test. Keep GPU and 35B/128K qualification on the [sprint 2 owner path](../README.md#sprint-2-owner-diagnostics).
