"""Small measurement helpers shared by the public feasibility workloads."""
import hashlib
import ipaddress
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


def sha256(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_public_fixture(key, path):
    manifest = json.loads(Path(__file__).with_name("artifacts.json").read_text())
    artifact = manifest["artifacts"][key]
    if path.stat().st_size != artifact["bytes"] or sha256(path) != artifact["sha256"]:
        raise ValueError(f"{key}: use the pinned public fixture from fetch.py")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def emit(result):
    print(json.dumps(result, ensure_ascii=False), flush=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_request(base, route, payload=None, timeout=120):
    endpoint = urlsplit(base)
    if (endpoint.scheme != "http" or endpoint.username or endpoint.query
            or endpoint.fragment or not ipaddress.ip_address(endpoint.hostname).is_loopback):
        raise ValueError("Use an explicit HTTP loopback address for the local model server.")
    request = Request(base.rstrip("/") + route, headers={"Content-Type": "application/json"},
                      data=None if payload is None else json.dumps(payload).encode())
    return build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout)


def request_json(base, route, payload=None, timeout=120):
    with local_request(base, route, payload, timeout) as response:
        return json.load(response)


def rss_kib(pid):
    """Linux high-water mark for this PID (shared pages may be counted twice)."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1])
    except OSError:
        pass
    return None


def percentiles(values):
    if not values:
        return {"n": 0}
    ordered = sorted(values)

    def interpolate(q):
        index = q * (len(ordered) - 1)
        low = int(index)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (index - low)

    return {"n": len(ordered), "min": ordered[0], "p50": interpolate(0.5),
            "p95": interpolate(0.95), "max": ordered[-1]}


class Worker:
    def __init__(self, command, log, env=None):
        self.log = log
        self.started = time.monotonic()
        with log.open("wb") as stream:
            self.process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                            env=env or os.environ.copy())

    def ready(self, base, route="/v1/models", timeout=90):
        while time.monotonic() - self.started < timeout:
            if self.process.poll() is not None:
                raise RuntimeError(f"Worker exited before readiness: {self.process.returncode}")
            try:
                request_json(base, route, timeout=1)
                return time.monotonic() - self.started
            except OSError:
                time.sleep(0.1)
        raise TimeoutError("Worker readiness deadline exceeded")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
