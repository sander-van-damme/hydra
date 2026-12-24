"""Portable, bounded hardware diagnostic. No microphone, LAN scan or model downloads."""
import argparse
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

from common import emit, utc


def capture(args):
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True, timeout=8).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def inventory():
    system = platform.system()
    cpu_model = platform.processor() or None
    ram_bytes = None
    gpu = None
    render_nodes = 0
    if system == "Linux":
        cpu = read("/proc/cpuinfo") or ""
        cpu_model = next((line.split(":", 1)[1].strip() for line in cpu.splitlines()
                          if line.startswith("model name")), cpu_model)
        mem = read("/proc/meminfo") or ""
        ram_bytes = next((int(line.split()[1]) * 1024 for line in mem.splitlines()
                          if line.startswith("MemTotal:")), None)
        render_nodes = len(list(Path("/dev/dri").glob("renderD*")))
        adapters = capture(["lspci", "-mm"])
        gpu = [line for line in (adapters or "").splitlines()
               if any(kind in line for kind in ("VGA", "3D controller", "Display controller"))]
    elif system == "Darwin":
        ram_bytes = int(capture(["sysctl", "-n", "hw.memsize"]) or 0) or None
        cpu_model = capture(["sysctl", "-n", "machdep.cpu.brand_string"]) or cpu_model
        displays = capture(["system_profiler", "SPDisplaysDataType", "-json"])
        if displays:
            import json
            keys = ("sppci_model", "spdisplays_vram", "spdisplays_cores", "sppci_bus")
            gpu = [{key: row[key] for key in keys if key in row}
                   for row in json.loads(displays).get("SPDisplaysDataType", [])]
    elif system == "Windows":
        ram_bytes = int(capture(["powershell", "-NoProfile", "-Command",
                                 "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"]) or 0) or None
        gpu = capture(["powershell", "-NoProfile", "-Command",
                       "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion | ConvertTo-Json -Compress"])
    nvidia = capture(["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                      "--format=csv,noheader,nounits"])
    tools = {name: shutil.which(name) is not None for name in
             ("docker", "unshare", "ip", "tc", "cmake", "gcc", "chromium", "ffmpeg", "node")}
    return {"os": system, "os_release": platform.release(), "architecture": platform.machine(),
            "python": platform.python_version(), "logical_cpus": os.cpu_count(),
            "cpu_model": cpu_model, "ram_bytes": ram_bytes, "disk_free_bytes": shutil.disk_usage(".").free,
            "gpu_inventory": gpu, "linux_render_nodes": render_nodes,
            "nvidia_name_driver_vram_mib": nvidia, "tool_presence": tools,
            "cgroup_memory_max": read("/sys/fs/cgroup/memory.max"),
            "cgroup_cpu_max": read("/sys/fs/cgroup/cpu.max")}


def allocate(mib):
    if not 0 <= mib <= 256:
        raise ValueError("Allocation must be in [0, 256] MiB")
    started = time.monotonic()
    block = bytearray(mib * 1024 * 1024)
    for offset in range(0, len(block), 4096):
        block[offset] = 1
    return {"touched_bytes": len(block), "seconds": time.monotonic() - started}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--touch-mib", type=int, default=64)
    args = parser.parse_args()
    start = utc()
    emit({"id": "hardware-probe", "started_at": start,
          "status": "PASS", "evidence": "measured", "workload": "inventory and touched RAM pages",
          **inventory(), **allocate(args.touch_mib), "finished_at": utc()})
