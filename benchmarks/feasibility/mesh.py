"""Public-only, offline Mesh LLM routing and reconnect probe on two native nodes."""
import argparse
import os
import subprocess
import time
from pathlib import Path

from common import Worker, emit, request_json, rss_kib, sha256, utc
from inference import chat


def wait_value(worker, fn, seconds=100):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if worker.process.poll() is not None:
            raise RuntimeError(f"Mesh exited: {worker.process.returncode}")
        try:
            value = fn()
            if value:
                return value
        except OSError:
            pass
        time.sleep(0.25)
    raise TimeoutError("Mesh status did not reach required state")


def run(args, result):
    if any(subprocess.check_output(["ip", *flag, "route", "show", "default"]).strip()
           for flag in ([], ["-6"])):
        raise RuntimeError("Run in the offline veth namespace")
    args.work.mkdir(mode=0o700)
    env = dict(os.environ, MESH_LLM_ANALYTICS="0", SKIPPY_ANALYTICS="0")
    prefix = [str(args.mesh.resolve()), "--mesh-discovery-mode", "mdns"]
    host_config, client_config = [args.work / f"{role}.toml" for role in ("host", "client")]
    config_text = '[runtime.kv_cache.disk]\nmode = "off"\n'
    for config in (host_config, client_config):
        config.write_text(config_text)
    host_cmd = prefix + ["--config", str(host_config), "--bind-ip", "10.77.0.1",
                         "--bind-port", "19447", "--max-vram", "2", "--llama-flavor", "cpu",
                         "--model", str(args.weights.resolve()), "--port", "19337",
                         "--console", "19313", "--name", "hydra-host", "serve"]
    host_status = "http://127.0.0.1:19313"
    client_status = "http://127.0.0.1:19314"
    invite = args.work / "invite.join"
    result["attempts"] = []
    with Worker(host_cmd, args.work / "host.log", env=env) as host:
        status = wait_value(host, lambda: request_json(host_status, "/api/status", timeout=2))
        token = status.get("token")
        if not token:
            raise RuntimeError("Management status supplied no LAN bootstrap")
        with os.fdopen(os.open(invite, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            out.write(token)
        try:
            cmd = prefix + ["--config", str(client_config), "--join-file", str(invite),
                            "--bind-ip", "10.77.0.2", "--bind-port", "19448", "--port", "19338",
                            "--console", "19314", "--name", "hydra-client", "client"]
            for i in range(2):
                with Worker(cmd, args.work / f"client-{i}.log", env=env) as client:
                    models = wait_value(client, lambda: request_json(
                        "http://127.0.0.1:19338", "/v1/models", timeout=2).get("data"))
                    peer_view = request_json(client_status, "/api/status", timeout=3).get("peers", [])
                    text, metrics = chat("http://127.0.0.1:19338", models[0]["id"],
                                         "What is 2 + 2? Answer with one digit.", 8)
                    result["attempts"].append({"trial": i, "join_and_inference_seconds":
                        time.monotonic() - client.started, "direct_peer_seen": bool(peer_view),
                        "content_returned": bool(text.strip()), "host_peak_rss_kib": rss_kib(host.process.pid),
                        "client_peak_rss_kib": rss_kib(client.process.pid), **metrics})
        finally:
            invite.unlink()
    return all(r["content_returned"] and r["direct_peer_seen"] for r in result["attempts"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", required=True, type=Path)
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    args.work = args.work.resolve()
    result = {"id": "mesh-native-mdns", "started_at": utc(), "evidence": "virtual-peers",
              "workload": "Mesh LAN-invite native request routing and client restart",
              "runtime_sha256": sha256(args.mesh), "weights_sha256": sha256(args.weights)}
    try:
        result["status"] = "PASS" if run(args, result) else "FAIL"
    except (RuntimeError, ValueError, OSError) as exc:
        result.update(status="FAIL", error_category=type(exc).__name__, detail=str(exc))
    emit(dict(result, finished_at=utc()))
    raise SystemExit(result["status"] != "PASS")
