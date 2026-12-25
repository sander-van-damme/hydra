"""Start one real Mesh/plugin endpoint or use its room from a native shell."""
import argparse
import asyncio
import hashlib
import ipaddress
import json
import platform
from pathlib import Path
import secrets
import ssl
import subprocess
import time
from types import SimpleNamespace
from urllib.parse import quote

from aiohttp import ClientSession, TCPConnector
from lab import Node, mesh_env, wait
from room import AUDIO, synthetic_frame


def private(path, data):
    with path.open("x", encoding="utf-8") as file:
        path.chmod(0o600)
        json.dump(data, file)


def init(args):
    room_dir = args.room.resolve()
    room_dir.mkdir(mode=0o700)
    owner = room_dir / "owner.json"
    subprocess.run([str(args.mesh.resolve()), "auth", "init", "--no-passphrase", "--owner-key",
                    str(owner)], check=True, env=mesh_env(room_dir), capture_output=True, timeout=30)
    private(room_dir / "room.json", {"room": "hydra-" + secrets.token_hex(8),
            "code": f"{secrets.randbelow(100_000_000):08}",
            "devices": {name: secrets.token_hex(32) for name in (
                "native", "native-b", "native-c", "browser-a", "browser-b", "browser-c", "android", "ios")}})
    print("Room and test owner created. Copy both JSON files privately to participating lab devices.")


async def serve(args):
    if not ipaddress.ip_address(args.ip).is_private or not args.cert or not args.key:
        raise ValueError("An explicit private bind IP and browser-trusted test certificate are required")
    settings = json.loads((args.room / "room.json").read_text())
    owner = (args.room / "owner.json").resolve()
    work = args.work.resolve()
    work.mkdir(mode=0o700, exist_ok=True)
    env = SimpleNamespace(work=work, room=settings["room"], code=settings["code"], devices=settings["devices"],
                          owner=owner, owner_id=json.loads(owner.read_text())["owner_id"], tls_paths={
                              "cert": str(args.cert.resolve()), "key": str(args.key.resolve()),
                              "bind": args.ip, "origins": [args.origin.rstrip("/")]},
                          options=SimpleNamespace(mesh=args.mesh.resolve(), weights=None, speech=None,
                                                  veth=False, tls=True))
    node_path = work / str(args.slot)
    node = Node(env, args.slot, reuse=node_path.exists())
    node.ip = args.ip
    async with ClientSession() as env.client:
        try:
            bootstrap = args.join.read_text().strip() if args.join else None
            await node.start(bootstrap)
            token = await wait(node.discovery, 45)
            invite = node.root / "bootstrap.join"
            with invite.open("w") as file:
                invite.chmod(0o600)
                file.write(token)
            print("Mesh endpoint ready. Local bootstrap saved in the node work directory.", flush=True)
            print("Browser origin " + args.origin, flush=True)
            await node.process.wait()
        finally:
            await node.stop()


async def client(args):
    config = json.loads((args.room / "room.json").read_text())
    token = config["devices"][args.participant]
    ssl_context = ssl.create_default_context(cafile=str(args.ca)) if args.ca else ssl.create_default_context()
    base = args.url.rstrip("/")
    async with ClientSession(connector=TCPConnector(ssl=ssl_context),
                             headers={"Authorization": "Bearer " + token}) as http:
        async with http.get(base + "/api/status") as response:
            response.raise_for_status()
            status = await response.json()
        if args.operation == "status":
            print(json.dumps({k: status[k] for k in ("room", "generation", "files", "audio", "notes")},
                             indent=2))
        elif args.operation == "put":
            with Path(args.value).open("rb") as file:
                async with http.put(base + "/api/file?name=" + quote(Path(args.value).name), data=file) as response:
                    response.raise_for_status()
                    print(await response.text())
        elif args.operation == "get":
            output = args.output
            check = hashlib.sha256()
            staging = output.with_name(output.name + "." + secrets.token_hex(4) + ".part")
            try:
                async with http.get(base + "/api/file/" + args.value) as response:
                    response.raise_for_status()
                    with staging.open("xb") as file:
                        async for block in response.content.iter_chunked(65536):
                            file.write(block)
                            check.update(block)
                if check.hexdigest() != args.value:
                    raise RuntimeError("Downloaded file hash did not match")
                if output.exists():
                    raise FileExistsError("Output already exists")
                staging.rename(output)
                print("Verified download")
            finally:
                staging.unlink(missing_ok=True)
        elif args.operation == "delete":
            async with http.delete(base + "/api/file/" + args.value) as response:
                response.raise_for_status()
        elif args.operation in {"signal", "capture"}:
            index = int(args.value or 0)
            target = status["peers"][index]
            async with http.ws_connect(base.replace("https:", "wss:") + "/api/audio") as ws:
                await ws.send_json({"token": token, "target": target, "source": secrets.token_hex(12)})
                if (await ws.receive()).data != "ready":
                    raise RuntimeError("Audio not admitted")
                if args.operation == "capture":
                    device_type = {"Windows": "dshow", "Darwin": "avfoundation", "Linux": "pulse"}[platform.system()]
                    process = await asyncio.create_subprocess_exec("ffmpeg", "-nostdin", "-loglevel", "error",
                        "-f", device_type, "-i", args.device, "-t", "3", "-ac", "1", "-ar", "48000",
                        "-f", "s16le", "pipe:1", stdout=asyncio.subprocess.PIPE)
                    try:
                        for seq in range(150):
                            pcm = await asyncio.wait_for(process.stdout.readexactly(1920), 5)
                            await ws.send_bytes(AUDIO.pack(seq, seq * 960, time.monotonic_ns() // 1000,
                                                         48000, 1) + pcm)
                    finally:
                        if process.returncode is None:
                            process.terminate()
                            await process.wait()
                else:
                    for seq in range(150):
                        await ws.send_bytes(synthetic_frame(seq, time.monotonic_ns() // 1000))
                        await asyncio.sleep(.02)
                print("Sent 150 mono PCM frames. Check receiver status.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    setup = sub.add_parser("init")
    setup.add_argument("--mesh", type=Path, required=True)
    setup.add_argument("--room", type=Path, required=True)
    run = sub.add_parser("serve")
    for key in ("mesh", "room", "work", "cert", "key"):
        run.add_argument("--" + key, type=Path, required=True)
    run.add_argument("--slot", type=int, choices=range(5), required=True)
    run.add_argument("--join", type=Path)
    run.add_argument("--ip", required=True)
    run.add_argument("--origin", required=True)
    cli = sub.add_parser("client")
    cli.add_argument("--room", type=Path, required=True)
    cli.add_argument("--url", required=True)
    cli.add_argument("--ca", type=Path)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--device", help="Explicit consented FFmpeg input device")
    cli.add_argument("--participant", default="native", choices=("native", "native-b", "native-c"))
    cli.add_argument("operation", choices=("status", "put", "get", "delete", "signal", "capture"))
    cli.add_argument("value", nargs="?")
    args = parser.parse_args()
    if args.action == "init":
        init(args)
    elif args.action == "serve":
        asyncio.run(serve(args))
    else:
        if args.operation in {"get", "put", "delete"} and not args.value:
            parser.error("Provide a file path for put or a digest for get/delete")
        if args.operation == "get" and not args.output:
            parser.error("Provide --output for get")
        if args.operation == "capture" and not args.device:
            parser.error("Choose an explicit microphone with --device")
        asyncio.run(client(args))
