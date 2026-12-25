"""Start real Mesh hosts with the same Hydra plugin and run the public room tests."""
import argparse
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import secrets
import signal
import ssl
from aiohttp import TCPConnector
import subprocess
import sys
import time
import uuid

from aiohttp import ClientSession, ClientError, ClientTimeout
from prepare import ROOT, LAB
from room import CHUNK, synthetic_frame

sys.path.insert(0, str(ROOT))
from common import percentiles, sha256, utc, emit, verify_public_fixture
from inference import chat, process_cpu_seconds


async def wait(test, seconds=30):
    end = time.monotonic() + seconds
    last = None
    while time.monotonic() < end:
        try:
            if value := await test():
                return value
        except (ClientError, OSError, TimeoutError) as exc:
            last = type(exc).__name__
        await asyncio.sleep(.2)
    raise TimeoutError(f"condition deadline ({last or 'pending state'})")


async def json_at(client, url, token=None):
    async with client.get(url, headers={"Authorization": "Bearer " + token} if token else {}) as reply:
        reply.raise_for_status()
        return await reply.json()


def mesh_env(root):
    data = root / "data"
    data.mkdir(exist_ok=True)
    identity = root / "identity"
    identity.mkdir(mode=0o700, exist_ok=True)
    return dict(os.environ, MESH_LLM_HOME=str(data), MESH_LLM_DATA_DIR=str(data),
                MESH_LLM_NODE_KEY_PATH=str(identity / "key"), MESH_LLM_ANALYTICS="0",
                SKIPPY_ANALYTICS="0", HF_HUB_OFFLINE="1", DO_NOT_TRACK="1",
                OMP_NUM_THREADS="1", RUST_LOG="warn")


class Node:
    def __init__(self, lab, index, reuse=False):
        self.lab, self.index = lab, index
        self.root = lab.work / str(index)
        self.root.mkdir(mode=0o700, exist_ok=reuse)
        self.front = 19610 + index
        self.console = f"http://127.0.0.1:{19620 + index}"
        self.openai = f"http://127.0.0.1:{19630 + index}"
        self.base = f"{'https' if lab.options.tls else 'http'}://127.0.0.1:{self.front}"
        self.ip = f"10.77.0.{1 + index % 2}" if lab.options.veth else "127.0.0.1"
        self.process = None
        self.starts = 0

    async def start(self, join=None, outsider=False):
        config = self.root / "host.toml"
        settings = self.root / "plugin.json"
        gateway = {"room": self.lab.room, "invite": self.lab.code,
                   "devices": self.lab.devices if not outsider else {"outsider": secrets.token_hex(32)},
                   "bind": "127.0.0.1", "port": self.front, "origins": [self.base]}
        gateway.update(self.lab.tls_paths)
        if self.lab.options.weights and not outsider:
            gateway["inference_port"] = 19630 + self.index
        settings.write_text(json.dumps(gateway))
        settings.chmod(0o600)
        config.write_text(
            '[logging]\nenabled = false\n[runtime]\npeer_model_downloads = false\n'
            '[runtime.kv_cache.disk]\nmode = "off"\n[defaults.skippy]\nsource_policy = "local-required"\n'
            f'[[plugin]]\nname = "hydra-lab"\ncommand = {json.dumps(sys.executable)}\n'
            f'args = {json.dumps([str(Path(__file__).with_name("plugin.py").resolve()), str(settings)])}\n')
        args = [str(self.lab.options.mesh), "--config", str(config), "--bind-ip", self.ip,
                "--bind-port", str(19640 + self.index), "--port", str(19630 + self.index),
                "--console", str(19620 + self.index), "--mesh-discovery-mode", "mdns",
                "--name", f"hydra-{self.index}", "--trust-policy", "allowlist",
                "--trust-owner", self.lab.owner_id]
        if not outsider:
            args += ["--owner-key", str(self.lab.owner), "--node-label", f"lab-{self.index}"]
        if join:
            invite = self.root / "invite.join"
            invite.write_text(join)
            invite.chmod(0o600)
            args += ["--join-file", str(invite)]
        if self.lab.options.weights and not outsider and (
                not self.lab.options.observer or self.index < len(self.lab.nodes) - 1):
            args += ["--split", "--gguf", str(self.lab.options.weights), "--model", "hydra-lab",
                     "--ctx-size", "2048", "--llama-flavor", "cpu", "--max-vram", str(self.lab.options.budget)]
            if self.lab.options.topology:
                args += ["--split-topology-lock", str(self.lab.options.topology)]
        if self.lab.options.speech and self.index == 0:
            args += ["--model", str(self.lab.options.speech), "--llama-flavor", "cpu"]
        self.starts += 1
        with (self.root / f"host-{self.starts}.log").open("wb") as file:
            self.process = await asyncio.create_subprocess_exec(*args, "serve", stdout=file, stderr=file,
                env=mesh_env(self.root), start_new_session=os.name != "nt")

    async def stop(self):
        if self.process and self.process.returncode is None:
            if os.name == "nt":
                await asyncio.to_thread(subprocess.run, ["taskkill", "/pid", str(self.process.pid), "/t", "/f"],
                                        capture_output=True, timeout=8)
            else:
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(self.process.wait(), 6)
            except TimeoutError:
                if os.name != "nt":
                    os.killpg(self.process.pid, signal.SIGKILL)
                else:
                    self.process.kill()
                await self.process.wait()

    async def discovery(self):
        status = await json_at(self.lab.client, self.console + "/api/status")
        return status.get("token")

    async def status(self):
        if self.process and self.process.returncode is not None:
            raise RuntimeError(f"Mesh node {self.index} exited with {self.process.returncode}")
        return await json_at(self.lab.client, self.base + "/api/status", self.lab.token)


class Lab:
    def __init__(self, options, report):
        self.options, self.work, self.report = options, options.work, report
        self.room = "hydra-public-fixture"
        self.code = f"{secrets.randbelow(100_000_000):08}"
        self.devices = {label: secrets.token_hex(32) for label in ("native", "browser-a", "browser-b")}
        self.token = self.devices["native"]
        self.owner = self.work / "owner.json"
        self.nodes = [Node(self, i) for i in range(options.nodes)]
        self.tls_paths = {}

    async def start(self, client):
        self.client = client
        subprocess.run([str(self.options.mesh), "auth", "init", "--no-passphrase", "--owner-key",
                        str(self.owner)], capture_output=True, check=True, timeout=20,
                       env=mesh_env(self.work))
        self.owner_id = json.loads(self.owner.read_text())["owner_id"]
        if self.options.lock_manifest:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            identities = []
            for node in self.nodes:
                mesh_env(node.root)
                key = Ed25519PrivateKey.generate()
                path = node.root / "identity/key"
                path.write_text(key.private_bytes_raw().hex())
                path.chmod(0o600)
                identities.append(key.public_key().public_bytes_raw().hex())
            if self.options.observer:
                identities.pop()
            n = len(identities)
            self.options.topology = self.work / "topology.json"
            self.options.topology.write_text(json.dumps({
                "version": 1, "model": "hydra-lab", "manifest_sha256": self.options.lock_manifest,
                "stages": [{"node": key, "layer_start": i * self.options.layers // n,
                            "layer_end": (i + 1) * self.options.layers // n}
                           for i, key in enumerate(sorted(identities))]}))
        await self.nodes[0].start()
        token = await wait(self.nodes[0].discovery, 35)
        self.bootstrap = token
        await asyncio.gather(*(node.start(token) for node in self.nodes[1:]))
        self.report["discovery_seconds"] = await self.wait_peers(self.nodes)

    async def wait_peers(self, nodes):
        started = time.monotonic()
        async def converged():
            states = await asyncio.gather(*(node.status() for node in nodes))
            return all(len(s["peers"]) == len(nodes) - 1 and s["local"] for s in states)
        await wait(converged, 40)
        return time.monotonic() - started

    async def post(self, node, endpoint, payload, method="POST"):
        async with self.client.request(method, node.base + "/api/" + endpoint, json=payload,
                                       headers={"Authorization": "Bearer " + self.token}) as reply:
            reply.raise_for_status()
            return await reply.json() if reply.status != 204 else None

    async def upload(self, node, body, name="fixture.bin"):
        source = body.open("rb") if isinstance(body, Path) else io.BytesIO(body)
        with source as content:
            async with self.client.put(node.base + "/api/file", params={"name": name}, data=content,
                                       headers={"Authorization": "Bearer " + self.token}) as reply:
                reply.raise_for_status()
                return await reply.json()

    async def upload_generated(self, node, size_mib, mixed=False):
        path = self.work / "bulk-fixture"
        pattern = bytes(reversed(range(256))) if mixed else bytes(range(256))
        chunk = pattern * (CHUNK // len(pattern))
        def create():
            with path.open("wb") as target:
                for _ in range(size_mib * 2**20 // CHUNK):
                    target.write(chunk)
        try:
            await asyncio.to_thread(create)
            return await self.upload(node, path)
        finally:
            path.unlink(missing_ok=True)

    async def downloaded(self, node, digest):
        digestor, size = hashlib.sha256(), 0
        async with self.client.get(node.base + "/api/file/" + digest,
                                   headers={"Authorization": "Bearer " + self.token}) as reply:
            reply.raise_for_status()
            async for block in reply.content.iter_chunked(65536):
                digestor.update(block)
                size += len(block)
        if digestor.hexdigest() != digest:
            raise RuntimeError("Downloaded bytes did not match sender")
        return size

    async def file_visible(self, node, digest):
        return any(row["digest"] == digest for row in (await node.status())["files"])

    async def audio(self, node, peer, seconds):
        target = (await peer.status())["local"]
        async with self.client.ws_connect(node.base + "/api/audio") as ws:
            await ws.send_json({"token": self.token, "source": secrets.token_hex(12), "target": target})
            if (await ws.receive()).data != "ready":
                raise RuntimeError("Audio stream not admitted")
            end = time.monotonic() + seconds
            seq = 0
            while time.monotonic() < end:
                await ws.send_bytes(synthetic_frame(seq, time.monotonic_ns() // 1000))
                seq += 1
                await asyncio.sleep(.02)
        return seq

    async def ping(self, source, target=None, count=12):
        sizes = (128, 4096)
        results = []
        destination = "" if target is None else (await target.status())["local"]
        for i in range(count):
            row = await json_at(self.client, source.base + f"/api/ping?peer={destination}&size={sizes[i % 2]}",
                                self.token)
            if row["replies"] != (1 if target else len(self.nodes) - 1):
                raise RuntimeError("Missing Mesh ping replies")
            results.append(row["rtt_ms"])
        return {**percentiles(results), "p99": sorted(results)[-1],
                "p99_method": "nearest rank for short sample"}

    async def permissions(self):
        node = self.nodes[0]
        async with self.client.get(node.base + "/api/status") as reply:
            self.report["missing_device_credential_http"] = reply.status
        async with self.client.post(node.base + "/api/join", json={"code": self.code, "grant": "bogus"}) as reply:
            self.report["code_without_grant_http"] = reply.status
        async with self.client.get(node.base + "/api/status", headers={
            "Origin": "https://unlisted.invalid", "Authorization": "Bearer " + self.token}) as reply:
            self.report["unlisted_origin_http"] = reply.status
        stranger = Node(self, 8)
        try:
            await stranger.start(self.bootstrap, outsider=True)
            async def no_admission():
                status = await json_at(self.client, stranger.console + "/api/status")
                return bool(status)
            try:
                await wait(no_admission, 30)
                await asyncio.sleep(2)
            except TimeoutError:
                self.report["outsider_local_console"] = "unavailable"
            states = await asyncio.gather(*(node.status() for node in self.nodes))
            self.report["unowned_peer_excluded"] = all(len(s["peers"]) == len(self.nodes) - 1 for s in states)
            try:
                models = await json_at(self.client, stranger.openai + "/v1/models")
                self.report["unowned_peer_visible_models"] = len(models.get("data", []))
            except (ClientError, OSError):
                self.report["unowned_peer_visible_models"] = None
        finally:
            await stranger.stop()
        self.report["mesh_owner_rejection_observed"] = any(
            "rejected by owner policy: Unsigned" in (node.root / "host-1.log").read_text(errors="replace")
            for node in self.nodes)

    async def placement(self, seconds=40):
        id_to_index = {(await node.status())["local"]: node.index for node in self.nodes}
        best = None
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for node in self.nodes:
                try:
                    view = await json_at(self.client, node.console + "/api/runtime/stages")
                    status = await json_at(self.client, node.console + "/api/status")
                except (ClientError, OSError):
                    continue
                for topology in view.get("topologies", []):
                    stages = [{"owner": id_to_index.get(s.get("node_id")), "start": s.get("layer_start"),
                               "end": s.get("layer_end")} for s in topology.get("stages", [])]
                    if not stages:
                        continue
                    if status.get("llama_ready") and status.get("node_state") == "serving":
                        best = (node, stages)
                        if len({s["owner"] for s in stages}) >= self.options.require_stages:
                            return best
            await asyncio.sleep(.4)
        if best:
            return best
        raise TimeoutError("no serving Mesh split topology")

    async def generation(self, coordinator, stages, source=None):
        pids = [node.process.pid for node in self.nodes]
        before = [process_cpu_seconds(pid) for pid in pids]
        if source:
            metrics = await self.post(source, "replay", {"generation": 1})
        else:
            output, metrics = await asyncio.to_thread(chat, coordinator.openai, "hydra-lab",
                "What is the capital of France? Answer in a short sentence.", 24, timeout=30)
            metrics["expected_answer"] = "paris" in output.casefold()
        after = [process_cpu_seconds(pid) for pid in pids]
        ranges = sorted((s["start"], s["end"]) for s in stages if s["start"] is not None and s["end"] is not None)
        return {**metrics, "replayed_replicated_input": bool(source),
                "stage_owners": len({s["owner"] for s in stages} - {None}), "stages": stages,
                "complete_layer_partition": bool(ranges and ranges[0][0] == 0
                    and ranges[-1][1] == self.options.layers
                    and all(x[1] == y[0] for x, y in zip(ranges, ranges[1:]))),
                "process_cpu_seconds": [round(b-a, 4) if a is not None and b is not None else None
                                        for a, b in zip(before, after)]}

    async def native(self):
        a, b, c = self.nodes[:3]
        self.report["control_idle"] = {"directed": await self.ping(a, b), "broadcast": await self.ping(a)}
        await self.permissions()
        await self.interrupted_upload(a, c)
        marker = "hydra-volatile-" + uuid.uuid4().hex
        self.marker = marker.encode()
        await self.post(a, "state", {"generation": 1, "note": marker})
        await self.post(a, "state", {"generation": 1, "input":
                        f"Fixture identifier {marker}. What is the capital of France? Answer in one short sentence."})
        async def note_replicated():
            state = await c.status()
            return state["notes"] == state["input_segments"] == 1
        await wait(note_replicated)
        self.report["files"] = []
        for size in self.options.mib:
            uploaded = await self.upload_generated(a, size)
            key = uploaded["digest"]
            await wait(lambda: self.file_visible(b, key))
            started = time.monotonic()
            size_bytes = await self.downloaded(b, key)
            elapsed = time.monotonic() - started
            self.report["files"].append({"bytes": size_bytes, "seconds": elapsed,
                                         "mib_per_second": size_bytes / elapsed / 2**20, "sha256_verified": True})
        if self.options.share_public_weights:
            artifact = self.options.share_public_weights
            expected = await asyncio.to_thread(sha256, artifact)
            uploaded = await self.upload(a, artifact)
            if uploaded["digest"] != expected:
                raise RuntimeError("Uploaded model artifact did not match pinned bytes")
            await wait(lambda: self.file_visible(b, expected))
            started = time.monotonic()
            size = await self.downloaded(b, expected)
            self.report["public_weight_artifact"] = {"bytes": size, "seconds": time.monotonic() - started,
                                                     "sha256_verified": True}
        # Fresh digest so mixed run exercises the actual remote side stream, not the cache.
        mixed = await self.upload_generated(a, self.options.mib[-1], mixed=True)
        await wait(lambda: self.file_visible(b, mixed["digest"]))
        picked = None
        if self.options.weights:
            try:
                picked = await self.placement()
                self.report["inference_baseline"] = await self.generation(*picked)
            except (OSError, RuntimeError, TimeoutError) as exc:
                self.report["inference_blocker"] = type(exc).__name__ + " during placement or generation"
        started = time.monotonic()
        async def bulk():
            size = await self.downloaded(b, mixed["digest"])
            return {"bytes": size, "seconds": time.monotonic() - started}
        more = [self.audio(a, c, 3), self.audio(b, c, 3), self.audio(c, b, 3), bulk(), self.ping(b, c)]
        if picked:
            more.append(self.generation(*picked))
        completed = await asyncio.gather(*more)
        self.report["mixed"] = {"audio_sent_frames": completed[:3], "file": completed[3], "control": completed[4]}
        self.report["audio_receiver"] = {"b": (await b.status())["audio"], "c": (await c.status())["audio"]}
        if picked:
            self.report["inference_mixed"] = completed[5]
            row = self.report["inference_mixed"]
            self.report["inference_gate"] = ("PASS" if row["stage_owners"] >= self.options.require_stages
                and row["complete_layer_partition"] and row["expected_answer"] else "PARTIAL")
        elif self.options.weights:
            self.report["inference_gate"] = "FAIL"
        if self.options.speech:
            from speech import speech_experiment
            self.report["speech"] = await speech_experiment(self)
        if self.options.browser:
            from browser import browsers
            self.report["browsers"] = await browsers(self)
        if self.options.concurrent_browsers:
            from browser import concurrent_browsers
            self.report["concurrent_browsers"] = await concurrent_browsers(self)
        await self.recover()

    async def interrupted_upload(self, node, receiver):
        reached = asyncio.Event()
        name = "incomplete.bin"
        fixture = (b"hydra incomplete upload fixture" * 32768).ljust(2**20, b"-")

        async def stalled():
            yield fixture[:CHUNK]
            reached.set()
            await asyncio.sleep(30)

        task = asyncio.create_task(self.client.put(node.base + "/api/file", params={"name": name},
            data=stalled(), headers={"Authorization": "Bearer " + self.token,
                                     "Content-Length": str(len(fixture))}))
        try:
            await asyncio.wait_for(reached.wait(), 5)
            for _ in range(30):
                if list((node.root / "files").glob("*.part")):
                    break
                await asyncio.sleep(.02)
            self.report["interrupted_upload_started_on_receiver"] = bool(list((node.root / "files").glob("*.part")))
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        async def cleaned():
            return not any((node.root / "files").glob("*.part"))

        self.report["interrupted_upload_cleaned"] = await wait(cleaned, 6)
        digest = hashlib.sha256(fixture).hexdigest()
        uploaded = await self.upload(node, fixture, name)
        if uploaded["digest"] != digest:
            raise RuntimeError("Retried upload did not match sender")
        await wait(lambda: self.file_visible(receiver, digest))
        self.report["interrupted_upload_retry_verified"] = await self.downloaded(receiver, digest) == len(fixture)
        await self.post(node, "file/" + digest, None, method="DELETE")

    async def recover(self):
        a, b, c = self.nodes[:3]
        start = time.monotonic()
        prior = await a.status()
        await a.stop()
        self.report["seed_exit_confirmed"] = a.process.returncode is not None
        try:
            await self.wait_peers(self.nodes[1:])
        except TimeoutError:
            survivors = await asyncio.gather(*(node.status() for node in self.nodes[1:]))
            self.report["seed_loss_gate"] = "FAIL"
            self.report["seed_visible_after_deadline"] = [
                prior["local"] in state["peers"] for state in survivors
            ]
        else:
            self.report["seed_loss_gate"] = "PASS"
            self.report["seed_loss_seconds"] = time.monotonic() - start
        after = await b.status()
        self.report["note_survived_seed_loss"] = after["notes"] >= 1
        self.report["input_survived_seed_loss"] = after["input_segments"] == 1
        if after["files"]:
            self.report["files_survived_seed_loss"] = sum(
                (b.root / "files" / row["digest"]).is_file() for row in after["files"])
        join = await wait(b.discovery)
        start = time.monotonic()
        await a.start(join)
        await self.wait_peers(self.nodes)
        self.report["seed_rejoin_seconds"] = time.monotonic() - start
        self.report["same_room_after_seed_restart"] = (await a.status())["room"] == prior["room"]
        self.report["same_mesh_identity_after_restart"] = (await a.status())["local"] == prior["local"]
        await self.post(a, "state", {"generation": 1, "sync": True})
        async def restored():
            return (await a.status())["input_segments"] == 1
        self.report["input_restored_to_restarted_peer"] = await wait(restored, 8)
        if self.options.weights:
            started = time.monotonic()
            for _ in range(3):
                try:
                    rebuilt = await self.placement(seconds=10)
                    self.report["inference_replan_ready_seconds"] = time.monotonic() - started
                    self.report["inference_after_seed_rejoin"] = await self.generation(*rebuilt)
                    self.report["inference_resume_seconds"] = time.monotonic() - started
                    break
                except (OSError, RuntimeError, TimeoutError) as exc:
                    self.report.setdefault("inference_recovery_attempt_errors", []).append(type(exc).__name__)
                    await asyncio.sleep(2)
            if self.options.observer and "inference_after_seed_rejoin" not in self.report:
                observer = self.nodes[-1]
                await asyncio.gather(*(node.stop() for node in self.nodes[:-1]))
                started = time.monotonic()
                volatile = await observer.status()
                self.report["observer_retained_input_segments"] = volatile["input_segments"]
                bootstrap = await wait(observer.discovery)
                await asyncio.gather(*(node.start(bootstrap) for node in self.nodes[:-1]))
                self.report["cold_compute_discovery_seconds"] = await self.wait_peers(self.nodes)
                rebuilt = await self.placement(seconds=40)
                self.report["cold_compute_load_and_replan_seconds"] = time.monotonic() - started
                self.report["cold_compute_prefill_output"] = await self.generation(*rebuilt, source=observer)
                self.report["cold_compute_resume_seconds"] = time.monotonic() - started
                self.report["cold_compute_same_room"] = (await observer.status())["room"] == prior["room"]
                await asyncio.gather(*(self.post(node, "state", {"generation": 1, "sync": True})
                                       for node in self.nodes[:-1]))
        await self.post(b, "state", {"generation": 1, "reset": True})
        async def reset():
            return (await c.status())["generation"] == 2 and (await a.status())["generation"] == 2
        await wait(reset)
        async with self.client.post(a.base + "/api/state", json={"generation": 1, "note": "stale"},
                                    headers={"Authorization": "Bearer " + self.token}) as reply:
            self.report["stale_generation_http"] = reply.status
        self.report["reset_cleared_files_and_notes"] = all(
            not state["files"] and not state["notes"] and not state["input_segments"]
            for state in await asyncio.gather(*(node.status() for node in self.nodes)))

    async def run(self):
        tls = None
        if self.options.tls:
            from wss import tls_config
            trust = self.work / "tls"
            tls_config(trust)
            self.tls_paths = {"cert": str(trust / "server.pem"), "key": str(trust / "server.key")}
            tls = ssl.create_default_context(cafile=str(trust / "ca.pem"))
        async with ClientSession(timeout=ClientTimeout(total=18), connector=TCPConnector(ssl=tls)) as client:
            try:
                await self.start(client)
                identities = {(await node.status())["local"] for node in self.nodes}
                self.report["distinct_native_peers"] = len(identities)
                await self.native()
            finally:
                await asyncio.gather(*(node.stop() for node in self.nodes))
        if hasattr(self, "marker"):
            self.report["volatile_marker_on_disk"] = any(
                self.marker in path.read_bytes()
                for path in self.work.rglob("*")
                if path.is_file() and path.stat().st_size < 2 * 1024**2)
        return all((self.report["distinct_native_peers"] == len(self.nodes),
                    self.report["missing_device_credential_http"] == 401,
                    self.report["code_without_grant_http"] == 401,
                    self.report["unlisted_origin_http"] == 403,
                    self.report["unowned_peer_excluded"],
                    self.report["interrupted_upload_retry_verified"],
                    self.report["stale_generation_http"] == 409,
                    self.report["seed_loss_gate"] == "PASS",
                    self.report["note_survived_seed_loss"], self.report["reset_cleared_files_and_notes"],
                    not self.report["volatile_marker_on_disk"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=lambda p: Path(p).resolve(), required=True)
    parser.add_argument("--weights", type=lambda p: Path(p).resolve())
    parser.add_argument("--speech", type=lambda p: Path(p).resolve())
    parser.add_argument("--whisper-cli", type=Path)
    parser.add_argument("--skippy-speech", type=Path)
    parser.add_argument("--topology", type=lambda p: Path(p).resolve())
    parser.add_argument("--lock-manifest")
    parser.add_argument("--require-stages", type=int, default=3)
    parser.add_argument("--layers", type=int, choices=(24, 32), default=24)
    parser.add_argument("--budget", type=int, choices=(2, 3, 4), default=2)
    parser.add_argument("--observer", action="store_true", help="Keep the last peer model-free for rebuild")
    parser.add_argument("--work", type=lambda p: Path(p).resolve(), required=True)
    parser.add_argument("--nodes", type=int, choices=(3, 4, 5), default=3)
    parser.add_argument("--mib", type=int, nargs="+", choices=(1, 10, 100, 1024), default=[10])
    parser.add_argument("--share-public-weights", type=Path, help="Transfer the pinned Qwen2.5 0.5B GGUF as a file")
    parser.add_argument("--veth", action="store_true")
    parser.add_argument("--tls", action="store_true")
    parser.add_argument("--browser", nargs="+", choices=("chromium", "firefox", "webkit", "edge"))
    parser.add_argument("--chromium", type=lambda p: Path(p).resolve())
    parser.add_argument("--rotate-gateway", action="store_true")
    parser.add_argument("--concurrent-browsers", action="store_true",
                        help="Exercise simultaneous Chromium, Firefox, and native PCM through trusted Linux HTTPS")
    parser.add_argument("--audio-fixture", type=Path)
    args = parser.parse_args()
    if args.observer and (not args.weights or args.nodes < 4):
        parser.error("--observer requires a real model and at least four nodes")
    if args.concurrent_browsers and (not args.tls or platform.system() != "Linux"):
        parser.error("--concurrent-browsers requires Linux and --tls")
    args.work.mkdir(mode=0o700)
    if args.weights:
        verify_public_fixture("qwen05" if args.layers == 24 else "qwen4", args.weights)
    if args.share_public_weights:
        verify_public_fixture("qwen05", args.share_public_weights)
    if args.speech:
        verify_public_fixture("whisper-tiny", args.speech)
        verify_public_fixture("jfk", args.audio_fixture)
    info = {"started_at": utc(), "os": platform.platform(), "arch": platform.machine(),
            "mesh_sha256": sha256(args.mesh), "network": "veth" if args.veth else "loopback",
            "model": bool(args.weights), "speech_model": bool(args.speech),
            "requested_stages": args.require_stages if args.weights else None,
            "locked": bool(args.lock_manifest or args.topology), "tls": args.tls,
            "budget_gib_per_inference_peer": args.budget if args.weights else None}
    try:
        info["status"] = "PASS" if asyncio.run(asyncio.wait_for(Lab(args, info).run(), 210)) else "FAIL"
    except (OSError, RuntimeError, TimeoutError, ValueError, ClientError, subprocess.SubprocessError) as exc:
        info.update(status="FAIL", error_category=type(exc).__name__)
        if isinstance(exc, (TimeoutError, RuntimeError)):
            info["detail"] = str(exc)[:180]
    emit(dict(info, finished_at=utc()))
    return info["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
