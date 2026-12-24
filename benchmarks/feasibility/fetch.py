"""Fetch explicitly selected public artifacts and verify bytes before use."""
import argparse
import concurrent.futures
import json
import shutil
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

from common import sha256

HERE = Path(__file__).parent
ARTIFACTS = json.loads((HERE / "artifacts.json").read_text())["artifacts"]


def transfer(url, target, request_headers, expected, partial):
    request = Request(url, headers={"User-Agent": "Hydra-public-feasibility", **request_headers})
    with urlopen(request, timeout=180) as response, target.open("wb") as stream:
        if partial and response.status != 206:
            raise OSError("Upstream did not honor the byte range")
        total = 0
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            if total > expected:
                raise OSError("Upstream response exceeds manifest length")
            stream.write(chunk)
    if total != expected:
        raise OSError(f"Download size differs from manifest: {total} != {expected}")


def download(entry, directory, jobs):
    path = directory / entry["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size == entry["bytes"] and sha256(path) == entry["sha256"]:
        print(f"Verified existing {entry['path']}", flush=True)
        return
    size = entry["bytes"]
    filename = path.with_suffix(path.suffix + ".partial")
    ranges = jobs > 1 and size >= 128 * 1024**2 and "huggingface.co/" in entry["url"]
    if shutil.disk_usage(path.parent).free < size * (2 if ranges else 1):
        raise OSError("Insufficient free space for this artifact and its temporary files")
    if ranges:
        parts = Path(tempfile.mkdtemp(prefix=path.name + ".", dir=path.parent))
        step = 64 * 1024**2

        def part(start):
            end = min(start + step, size) - 1
            target = parts / str(start)
            transfer(entry["url"] + f"&part={start}", target, {"Range": f"bytes={start}-{end}"},
                     end - start + 1, partial=True)
            return target

        try:
            with concurrent.futures.ThreadPoolExecutor(jobs) as pool, filename.open("wb") as stream:
                for segment in pool.map(part, range(0, size, step)):
                    with segment.open("rb") as source:
                        shutil.copyfileobj(source, stream)
        finally:
            shutil.rmtree(parts)
    else:
        transfer(entry["url"], filename, {}, size, partial=False)
    if sha256(filename) != entry["sha256"]:
        filename.unlink()
        raise OSError("SHA-256 mismatch; partial file discarded")
    filename.replace(path)
    print(f"Verified {entry['path']}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=HERE / ".local")
    parser.add_argument("--jobs", type=int, choices=range(1, 13), default=1, metavar="1–12")
    parser.add_argument("--max-gib", type=float, default=8, help="Per-artifact download limit")
    parser.add_argument("names", nargs="+", help="Artifact or group names, or list")
    options = parser.parse_args()
    if options.names == ["list"]:
        print("\n".join(f"{key:32} {value['bytes']:>12} bytes" for key, value in ARTIFACTS.items()))
        raise SystemExit(0)
    for name in options.names:
        keys = [name] if name in ARTIFACTS else [k for k, v in ARTIFACTS.items() if v.get("group") == name]
        if not keys:
            parser.error(f"Unknown artifact or group {name}")
        for key in keys:
            if ARTIFACTS[key]["bytes"] > options.max_gib * 1024**3:
                parser.error(f"{key} exceeds --max-gib")
            download(ARTIFACTS[key], options.root, options.jobs)
