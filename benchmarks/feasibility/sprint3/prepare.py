"""Generate Python bindings from the verified, pinned Mesh plugin protocol."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import urllib.request

REVISION = "ad237997506ee31297749f656483ab0c14fd093f"
DIGEST = "3e9b7dba7cb5693a59c542e330664ce7c86235413310c1460d7f4207067da3e4"
ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / ".local/sprint3"


def prepare(source=None):
    target = LAB / "bindings"
    target.mkdir(parents=True, exist_ok=True)
    if source:
        payload = source.read_bytes()
    else:
        url = (f"https://raw.githubusercontent.com/Mesh-LLM/mesh-llm/{REVISION}/"
               "mesh/crates/mesh-llm-plugin/proto/plugin.proto")
        with urllib.request.urlopen(url, timeout=30) as reply:
            payload = reply.read(256 * 1024)
    if hashlib.sha256(payload).hexdigest() != DIGEST:
        raise ValueError("Pinned Mesh plugin protocol checksum mismatch")
    schema = target / "plugin.proto"
    schema.write_bytes(payload)
    subprocess.run([sys.executable, "-m", "grpc_tools.protoc", f"-I{target}",
                    f"--python_out={target}", str(schema)], check=True, timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proto", type=Path)
    prepare(parser.parse_args().proto)
