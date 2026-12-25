"""Portable no-model setup and smoke for hosted OS runners."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile

from prepare import ROOT, LAB, prepare

sys.path.insert(0, str(ROOT))
from fetch import ARTIFACTS, download


def mesh_bundle():
    key = {"Windows": "mesh-windows", "Darwin": "mesh-macos", "Linux": "mesh-linux"}[platform.system()]
    spec = ARTIFACTS[key]
    download(spec, ROOT / ".local", 1)
    archive = ROOT / ".local" / spec["path"]
    target = LAB / key
    target.mkdir(parents=True, exist_ok=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as source:
            source.extractall(target)
    else:
        with tarfile.open(archive, "r:*") as source:
            source.extractall(target, filter="data")
    binary = "mesh-llm.exe" if os.name == "nt" else "mesh-llm"
    matches = sorted(target.rglob(binary), key=lambda path: len(path.parts))
    if not matches:
        raise FileNotFoundError("Pinned package has no native host executable")
    return matches[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", nargs="+", required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    prepare()
    binary = mesh_bundle()
    report = args.report.resolve()
    chromium = shutil.which("google-chrome") if platform.system() == "Linux" else None
    browser_options = ["--chromium", chromium] if chromium else []
    with report.open("wb") as stream:
        process = subprocess.run([sys.executable, str(Path(__file__).with_name("lab.py")),
                                  "--mesh", str(binary), "--work", str(LAB / "ci-run"),
                                  "--browser", *args.browser, *browser_options], stdout=stream, timeout=220)
    data = json.loads(report.read_text())
    print(json.dumps(data))
    raise SystemExit(process.returncode or not data.get("browsers")
                     or any(row["status"] == "FAIL" for row in data["browsers"]))
