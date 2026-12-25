"""Owner launcher for public native CPU/GPU and explicit Skippy LAN stages."""
import argparse
from contextlib import redirect_stdout
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile

from common import emit, utc, verify_public_fixture
from fetch import ARTIFACTS, download
from inference import BASE, HOST, ready_socket, write_topology
from probe import inventory
from sprint2 import CASES, check_stages, launch, plan, sample, skippy_command

HERE = Path(__file__).resolve().parent
LAB = HERE / ".local"
FIXTURE = LAB / ARTIFACTS["qwen05"]["path"]
LAN_RANGES = tuple(map(ipaddress.ip_network, ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"]))
TARGETS = {
    ("Windows", "x86_64", "cpu"): "skippy-windows-x86_64-cpu",
    ("Windows", "x86_64", "vulkan"): "skippy-windows-x86_64-vulkan",
    ("Darwin", "aarch64", "cpu"): "skippy-darwin-aarch64-cpu",
    ("Darwin", "aarch64", "metal"): "skippy-darwin-aarch64-metal",
    ("Linux", "x86_64", "cpu"): "skippy-linux",
    ("Linux", "x86_64", "vulkan"): "skippy-linux-x86_64-vulkan",
}


def prepare_artifact(entry):
    with redirect_stdout(sys.stderr):
        download(entry, LAB, 1)


def artifact_key(backend):
    arch = platform.machine().lower()
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    return TARGETS.get((platform.system(), arch, backend))


def runtime(backend, prepare):
    key = artifact_key(backend)
    if not key:
        raise RuntimeError("No pinned bundle for this OS, architecture and backend. Supply --binary.")
    entry = ARTIFACTS[key]
    archive = LAB / entry["path"]
    # Separate archives and installed bundles. Preserve adjacent native libraries.
    bundle = LAB / "installed" / key
    filename = "skippy.exe" if platform.system() == "Windows" else "skippy"
    if prepare:
        prepare_artifact(entry)
        if not bundle.exists():
            bundle.mkdir(parents=True)
            with tarfile.open(archive, "r:gz") as source:
                source.extractall(bundle, filter="data")
    binary = bundle / filename
    if not binary.is_file():
        raise FileNotFoundError("Pinned runtime is missing. Run once with --prepare.")
    return binary


def endpoint(value):
    try:
        address, port = value.rsplit(":", 1)
        ip = ipaddress.IPv4Address(address)
        if not any(ip in network for network in LAN_RANGES) or not 1024 <= int(port) <= 65535:
            raise ValueError
        return f"{ip}:{int(port)}"
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use a private IPv4 address and port 1024–65535") from exc


def rebase_worker(config, weights, work):
    stage = json.loads(config.read_text(encoding="utf-8"))
    digest = ARTIFACTS["qwen05"]["sha256"]
    if (stage["source_model_sha256"] != digest
            or stage["layer_start"] == 0 or stage["load_mode"] != "runtime-slice"
            or stage["package_ref"] not in (None, f"local-gguf://sha256/{digest}")
            or any(stage[key] for key in ("materialized_path", "model_part_paths", "projector_path"))):
        raise ValueError("Expected a downstream runtime slice of the pinned public GGUF")
    stage["bind_addr"] = endpoint(stage["bind_addr"])
    stage["upstream"]["endpoint"] = endpoint(stage["upstream"]["endpoint"])
    if stage["downstream"]:
        stage["downstream"]["endpoint"] = endpoint(stage["downstream"]["endpoint"])
    for key in ("model_path", "source_model_path"):
        stage[key] = str(weights)
    target = work / f'stage-{int(stage["stage_index"])}.json'
    target.write_text(json.dumps(stage), encoding="utf-8")
    return target, stage


def serve_and_sample(args, work, stage_plan=None):
    command = skippy_command(args, stage_plan, 0)
    with launch(command, work / "stage-0.log", args) as worker:
        loaded = worker.ready(BASE, timeout=90)
        samples = [sample([worker], case, i, 12, 30, "skippy") for i, case in enumerate(CASES)]
    row = {"load_seconds": loaded, "samples": samples,
           "correct": all(s.get("expected_prefix") for s in samples)}
    if args.gpu_layers:
        lines = (work / "stage-0.log").read_text(errors="replace")
        layer_counts = re.findall(r"offloaded (\d+)/\d+ layers to GPU", lines, re.I)
        row["observed_gpu_offloaded_layers"] = max(map(int, layer_counts), default=0)
        row["gpu_backend_in_log"] = any(args.backend in line.lower() and
                                        re.search(r'device|buffer', line, re.I)
                                        for line in lines.splitlines())
        row["gpu_inference_verified"] = (row["correct"] and row["observed_gpu_offloaded_layers"] > 0
                                         and row["gpu_backend_in_log"])
    return row


def device_capacity(binary, backend):
    process = subprocess.run([str(binary), "doctor", "--device-inventory", "--output", "json",
                              "--runtime-selection", backend],
                             env=dict(os.environ, SKIPPY_ANALYTICS="0", HF_HUB_OFFLINE="1"),
                             capture_output=True, timeout=30, check=True, text=True)
    data = json.loads(process.stdout)
    devices = (data.get("device_inventory") or {}).get("runtime_devices", [])
    fields = ("gpu", "integrated", "total_bytes", "free_bytes")
    return [{key: device[key] for key in fields if key in device} for device in devices]


def sanitize_error(message, locations):
    for location in locations:
        if location:
            message = message.replace(str(location), "<local path>")
    return re.sub(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])", "<address>", message)[:500]


def sanitize_samples(summary, locations):
    for sample_row in summary.get("samples", []):
        if "error" in sample_row:
            sample_row["error"] = sanitize_error(sample_row["error"], locations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="Download and verify the pinned public model and CPU bundle")
    parser.add_argument("--binary", type=Path, help="Override the Skippy CPU binary")
    parser.add_argument("--gpu", choices=("vulkan", "metal"), help="Opt in to one and four GPU-layer inference probes")
    parser.add_argument("--gpu-binary", type=Path, help="Override the Skippy GPU binary")
    parser.add_argument("--work", type=Path, required=True, help="New local directory for diagnostic logs")
    peers = parser.add_mutually_exclusive_group()
    peers.add_argument("--plan", type=endpoint, nargs="+", help="Make a LAN plan with coordinator first")
    peers.add_argument("--coordinate", type=Path, help="Use a prepared plan directory")
    peers.add_argument("--worker", type=Path, help="Use assigned stage-N.json plus adjacent topology.json")
    parser.add_argument("--seconds", type=int, default=180, choices=range(30, 601), metavar="30–600")
    args = parser.parse_args()
    args.work = args.work.resolve()
    args.work.mkdir()
    args.threads, args.context, args.layers, args.address_space_mib = 1, 2048, 24, 0
    args.debug, args.synchronous_forward, args.legacy_no_topology = False, False, False
    args.gpu_layers, args.backend, args.nodes, args.delay_ms, args.jitter_ms = 0, "cpu", 1, 0, 0
    args.weights = FIXTURE.resolve()
    locations = (args.work, LAB, Path.home(), args.binary, args.gpu_binary, args.worker, args.coordinate)
    result = {"id": "owner-diagnostic", "started_at": utc(), "hardware": inventory(), "status": "BLOCKED"}
    try:
        if args.prepare:
            prepare_artifact(ARTIFACTS["qwen05"])
        verify_public_fixture("qwen05", args.weights)
        args.binary = args.binary.resolve() if args.binary else runtime("cpu", args.prepare)
        version = subprocess.run([str(args.binary), "--version"], capture_output=True, text=True,
                                 timeout=15, check=True)
        result["runtime_version"] = version.stdout.strip().splitlines()[0]
        if args.plan:
            if not 2 <= len(args.plan) <= 5 or len(set(args.plan)) != len(args.plan):
                raise ValueError("Supply two to five unique LAN endpoints")
            plan(args, args.work, args.plan, result)
            print("Copy each worker its stage-N.json and topology.json from the local plan directory.",
                  file=sys.stderr)
            result["status"] = "PASS"
        elif args.worker:
            args.worker = args.worker.resolve()
            topology = json.loads(args.worker.with_name("topology.json").read_text(encoding="utf-8"))
            _, stage = rebase_worker(args.worker, args.weights, args.work)
            addresses = [endpoint(row["endpoint"]) for row in topology["stages"]]
            index = stage["stage_index"]
            if topology["topology_id"] != stage["topology_id"] or addresses[index] != stage["bind_addr"]:
                raise ValueError("Assigned stage and topology do not match")
            (args.work / "topology.json").write_text(json.dumps(topology), encoding="utf-8")
            args.nodes = len(addresses)
            host, port = stage["bind_addr"].split(":")
            with launch(skippy_command(args, args.work, index), args.work / "worker.log", args) as worker:
                result["load_seconds"] = ready_socket(worker, int(port), timeout=90, host=host)
                print("Stage is ready. Start the coordinator now.", file=sys.stderr, flush=True)
                try:
                    code = worker.process.wait(timeout=args.seconds)
                    result.update(status="FAIL", worker_exit_code=code)
                except subprocess.TimeoutExpired:
                    result["status"] = "PASS"
            result["evidence"] = "bounded listener availability; collect coordinator inference separately"
        elif args.coordinate:
            path = args.coordinate.resolve()
            configs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(path.glob("stage-*.json"))]
            endpoints = [endpoint(s["bind_addr"]) for s in configs]
            check_stages(configs, endpoints, 24)
            if configs[0]["source_model_sha256"] != ARTIFACTS["qwen05"]["sha256"]:
                raise ValueError("Wrong model in stage plan")
            args.nodes = len(configs)
            # Reuse the coordinator's original planner row, which has its local weight path.
            if not (path / "topology.json").is_file():
                write_topology(path, configs)
            result["cpu_lan"] = serve_and_sample(args, args.work, path)
            sanitize_samples(result["cpu_lan"], locations)
            result["status"] = "PASS" if result["cpu_lan"]["correct"] else "FAIL"
        else:
            result["cpu"] = serve_and_sample(args, args.work)
            sanitize_samples(result["cpu"], locations)
            try:
                result["cpu"]["native_capacity"] = device_capacity(args.binary, "cpu")
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                result["cpu"]["inventory_error_category"] = type(exc).__name__
            result["status"] = "PASS" if result["cpu"]["correct"] else "FAIL"
            if args.gpu:
                args.backend = args.gpu
                result["gpu"] = []
                try:
                    args.binary = args.gpu_binary.resolve() if args.gpu_binary else runtime(args.gpu, args.prepare)
                    devices = result["gpu_capacity"] = device_capacity(args.binary, args.gpu)
                    if not any(device.get("gpu") for device in devices):
                        raise RuntimeError("The selected backend detected no GPU")
                    for layers in (1, 4):
                        args.gpu_layers = layers
                        folder = args.work / f"gpu-{layers}"
                        folder.mkdir()
                        row = serve_and_sample(args, folder)
                        sanitize_samples(row, locations)
                        result["gpu"].append({"requested_layers": layers, **row})
                        if not row["gpu_inference_verified"]:
                            break
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    result["gpu"].append({"status": "BLOCKED", "error_category": type(exc).__name__})
                if not any(r.get("gpu_inference_verified") for r in result["gpu"]):
                    result["status"] = "FAIL" if result["gpu"] and "correct" in result["gpu"][0] else "BLOCKED"
    except (OSError, RuntimeError, ValueError, IndexError, KeyError, subprocess.SubprocessError) as exc:
        result.update(status="FAIL", error_category=type(exc).__name__,
                      detail=sanitize_error(str(exc), (*locations, args.binary)))
    emit(dict(result, finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())
