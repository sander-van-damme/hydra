"""Hydra feasibility plugin for the pinned Mesh host."""
import argparse
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import sys
import time

from aiohttp import web, WSMsgType
import ipc
from prepare import LAB
from room import Room, FILE_LIMIT, CHUNK

sys.path.insert(0, str(LAB / "bindings"))
import plugin_pb2 as p

NAME = "hydra-lab"
CHANNELS = ("hydra.control.v1", "hydra.audio.v1", "hydra.files.v1")
STATIC = Path(__file__).parent / "web"
KINDS = {p.STREAM_UNIX_SOCKET: "unix", p.STREAM_NAMED_PIPE: "pipe"}
PEER = re.compile(r"[0-9a-f]{64}")
SOURCE = re.compile(r"[0-9a-f]{24}")


def encode(value):
    return json.dumps(value, separators=(",", ":"))


class Plugin:
    def __init__(self, path):
        self.config = json.loads(path.read_text())
        self.room = Room(self.config["room"], path.parent / "files")
        self.directory = path.parent
        self.local = ""
        self.peers = set()
        self.events = {"up": 0, "down": 0, "updated": 0}
        self.waiting = {}
        self.grants = {}
        self.request_id = 0
        self.tasks = set()
        self.rejected = 0
        self.connection = None
        self.lock = asyncio.Lock()
        self.transfers = asyncio.Semaphore(4)

    def background(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def send(self, field, payload, request_id=0):
        envelope = p.Envelope(protocol_version=3, plugin_id=NAME, request_id=request_id)
        getattr(envelope, field).CopyFrom(payload)
        async with self.lock:
            await asyncio.to_thread(ipc.send, self.connection, envelope.SerializeToString())

    def packet(self, kind, **metadata):
        return dict(v=1, room=self.room.name, generation=self.room.generation,
                    sender=self.local, id=secrets.token_hex(12), kind=kind, **metadata)

    async def channel(self, channel, packet, target="", payload=b""):
        await self.send("channel_message", p.ChannelMessage(
            channel=channel, target_peer_id=target, content_type="application/octet-stream",
            metadata_json=encode(packet), body=payload))

    async def control(self, kind, target="", **data):
        packet = self.packet(kind, **data)
        await self.channel(CHANNELS[0], packet, target)
        return packet["id"]

    async def receive_channel(self, message):
        source = message.source_peer_id
        if not PEER.fullmatch(source) or source not in self.peers or source == self.local:
            return
        try:
            row = json.loads(message.metadata_json)
            if (row["v"] != 1 or row["room"] != self.room.name
                    or row["generation"] != self.room.generation or row["sender"] != source
                    or not SOURCE.fullmatch(row["id"])):
                self.rejected += 1
                return
            key = (source, row["id"])
            if key in self.room.seen:
                return
            self.room.seen.append(key)
            kind = row["kind"]
            if message.channel == CHANNELS[1] and kind == "audio" and SOURCE.fullmatch(row["stream"]):
                self.room.audio.frame(source, row["stream"], message.body)
                return
            if message.channel == CHANNELS[2] and kind == "share":
                self.room.files.add(row["digest"], row["size"], row["name"], source)
                return
            if message.channel != CHANNELS[0]:
                return
            if kind == "ping":
                await self.control("pong", source, reply=row["id"])
            elif kind in {"pong", "granted"}:
                self.resolve((source, row["reply"]), True)
            elif kind == "grant":
                if len(self.grants) >= 64:
                    self.grants = {k: v for k, v in self.grants.items() if v[0] > time.monotonic()}
                if len(self.grants) < 64 and self.room.files.path(row["digest"]).is_file():
                    self.grants[row["id"]] = (time.monotonic() + 15, row["digest"], self.room.generation)
                    await self.control("granted", source, reply=row["id"])
            elif kind in {"note", "input"}:
                collection = self.room.notes if kind == "note" else self.room.active_input
                original = row.get("original", row["id"])
                if (isinstance(row["text"], str) and len(row["text"]) <= 4096
                        and len(collection) < 128 and SOURCE.fullmatch(original)):
                    collection.setdefault(original, row["text"])
            elif kind == "delete":
                self.room.files.delete(row["digest"])
            elif kind == "reset":
                self.reset()
            elif kind == "snapshot-request":
                await self.snapshot(source)
        except (ValueError, KeyError, TypeError, OSError):
            self.rejected += 1

    def reset(self):
        self.room.reset()
        self.grants.clear()

    async def snapshot(self, target):
        for row in list(self.room.files.items.values()):
            if self.room.files.path(row["digest"]).is_file():
                await self.announce(row, target)
        for kind, collection in (("note", self.room.notes), ("input", self.room.active_input)):
            for original, text in list(collection.items()):
                await self.control(kind, target, original=original, text=text)

    def resolve(self, key, value):
        future = self.waiting.get(key)
        if future and not future.done():
            future.set_result(value)

    async def exchange(self, key, send):
        if len(self.waiting) >= 32:
            raise TimeoutError("Too many pending requests")
        future = asyncio.get_running_loop().create_future()
        self.waiting[key] = future
        try:
            await send()
            return await asyncio.wait_for(future, 7)
        finally:
            self.waiting.pop(key, None)

    async def open_download(self, digest, peer):
        packet = self.packet("grant", digest=digest)
        grant = packet["id"]
        await self.exchange((peer, grant), lambda: self.channel(CHANNELS[0], packet, peer))
        self.request_id += 1
        req = self.request_id
        request = p.OpenMeshStreamRequest(
            stream_id=secrets.token_hex(12), target_peer_id=peer, plugin_id=NAME,
            channel=CHANNELS[2], purpose=p.STREAM_PURPOSE_BULK_TRANSFER,
            mode=p.STREAM_MODE_RAW_BYTES, bidirectional=True, correlation_id=grant,
            idle_timeout_ms=20000)
        response = await self.exchange(req, lambda: self.send("open_mesh_stream_request", request, req))
        if not response or not response.accepted:
            raise OSError("Mesh stream not admitted")
        return await asyncio.to_thread(ipc.connect, response.endpoint, KINDS[response.transport_kind]), grant

    async def incoming(self, request_id, request):
        grant = self.grants.pop(request.correlation_id, None)
        if not grant or request.purpose != p.STREAM_PURPOSE_BULK_TRANSFER or grant[0] < time.monotonic():
            await self.send("open_stream_response", p.OpenStreamResponse(stream_id=request.stream_id,
                            accepted=False, message="Missing one-time room grant"), request_id)
            return
        endpoint, accept = ipc.listen(self.directory / "ipc")
        await self.send("open_stream_response", p.OpenStreamResponse(
            stream_id=request.stream_id, accepted=True, endpoint=endpoint,
            transport_kind=p.STREAM_NAMED_PIPE if os.name == "nt" else p.STREAM_UNIX_SOCKET), request_id)

        def transfer():
            with accept() as stream:
                # The caller proves it received the private directed grant.
                if ipc.receive(stream).decode() != request.correlation_id or grant[2] != self.room.generation:
                    return
                with self.room.files.path(grant[1]).open("rb") as file:
                    while grant[2] == self.room.generation and (block := file.read(CHUNK)):
                        ipc.send(stream, block)
                ipc.send(stream, b"")
                if ipc.receive(stream) != b"verified":
                    raise ValueError("Receiver did not acknowledge verified bytes")

        try:
            await asyncio.to_thread(transfer)
        except (OSError, EOFError, ValueError):
            self.rejected += 1

    async def dispatch(self, msg):
        kind = msg.WhichOneof("payload")
        if kind == "initialize_request":
            manifest = p.PluginManifest(
                mesh_channels=[p.MeshChannelManifest(name=n) for n in CHANNELS],
                mesh_event_subscriptions=[p.MeshEventSubscriptionManifest(kind=k) for k in (
                    p.MeshEvent.PEER_UP, p.MeshEvent.PEER_DOWN, p.MeshEvent.PEER_UPDATED,
                    p.MeshEvent.LOCAL_ACCEPTING, p.MeshEvent.LOCAL_STANDBY, p.MeshEvent.MESH_ID_UPDATED)])
            await self.send("initialize_response", p.InitializeResponse(
                plugin_id=NAME, plugin_protocol_version=3, plugin_version="0.1.0", server_info_json=encode({"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": NAME, "version": "0.1.0"}}), manifest=manifest),
                msg.request_id)
        elif kind == "health_request":
            await self.send("health_response", p.HealthResponse(status=p.HealthResponse.STATUS_OK), msg.request_id)
        elif kind == "mesh_event":
            event = msg.mesh_event
            if event.local_peer_id:
                self.local = event.local_peer_id
            peer = event.peer.peer_id
            if event.kind == p.MeshEvent.PEER_DOWN:
                self.peers.discard(peer)
                self.events["down"] += 1
            if PEER.fullmatch(peer) and event.kind in (p.MeshEvent.PEER_UP, p.MeshEvent.PEER_UPDATED):
                self.peers.add(peer)
                self.events["up" if event.kind == p.MeshEvent.PEER_UP else "updated"] += 1
        elif kind == "channel_message":
            await self.receive_channel(msg.channel_message)
        elif kind == "open_stream_request":
            self.background(self.incoming(msg.request_id, msg.open_stream_request))
        elif kind == "open_mesh_stream_response":
            self.resolve(msg.request_id, msg.open_mesh_stream_response)
        elif kind == "error_response":
            self.resolve(msg.request_id, None)
        elif kind == "shutdown_request":
            await self.send("shutdown_response", p.ShutdownResponse(), msg.request_id)
            return False
        return True

    def participant(self, supplied):
        if supplied:
            for name, token in self.config["devices"].items():
                if hmac.compare_digest(token, supplied):
                    return name
        raise web.HTTPUnauthorized()

    @web.middleware
    async def authorize(self, request, handler):
        if request.path.startswith("/api/"):
            origin = request.headers.get("Origin")
            if origin and origin not in self.config.get("origins", []):
                raise web.HTTPForbidden()
            if request.path != "/api/join":
                token = request.headers.get("Authorization", "").removeprefix("Bearer ")
                if request.path != "/api/audio":
                    request["participant"] = self.participant(token)
            if request.path.startswith("/api/file"):
                if self.transfers.locked():
                    raise web.HTTPServiceUnavailable()
                async with self.transfers:
                    return await handler(request)
        return await handler(request)

    async def join(self, request):
        row = await request.json()
        # A short invitation is an onboarding selector; a pre-provisioned grant
        # is required before a device may obtain its existing room credential.
        invite = self.config["invite"]
        if not hmac.compare_digest(str(row.get("code", "")), invite):
            raise web.HTTPUnauthorized()
        name = self.participant(row.get("grant", ""))
        return web.json_response({"room": self.room.name, "participant": name,
                                  "token": self.config["devices"][name]})

    async def status(self, _):
        return web.json_response({"room": self.room.name, "generation": self.room.generation,
                                  "local": self.local, "peers": sorted(self.peers),
                                  "events": self.events, "files": list(self.room.files.items.values()),
                                  "audio": self.room.audio.report(), "notes": len(self.room.notes),
                                  "input_segments": len(self.room.active_input),
                                  "rejected": self.rejected})

    async def ping(self, request):
        targets = sorted(self.peers)
        target = request.query.get("peer", "")
        if target and target not in self.peers:
            raise web.HTTPNotFound()
        targets = [target] if target else targets
        padding = min(4096, max(128, int(request.query.get("size", "128"))))
        packet = self.packet("ping", padding="x" * padding)
        started = time.monotonic()
        try:
            replies = await asyncio.gather(*(self.exchange(
                (peer, packet["id"]), lambda: self.channel(CHANNELS[0], packet, target))
                for peer in targets)) if target else await self.broadcast_ping(targets, packet)
        except TimeoutError:
            raise web.HTTPGatewayTimeout() from None
        return web.json_response({"replies": len(replies), "rtt_ms": (time.monotonic() - started) * 1000})

    async def broadcast_ping(self, targets, packet):
        futures = []
        for peer in targets:
            key = (peer, packet["id"])
            future = asyncio.get_running_loop().create_future()
            self.waiting[key] = future
            futures.append(future)
        try:
            await self.channel(CHANNELS[0], packet)
            return await asyncio.wait_for(asyncio.gather(*futures), 7)
        finally:
            for peer in targets:
                self.waiting.pop((peer, packet["id"]), None)

    async def state(self, request):
        row = await request.json()
        if row.get("generation") != self.room.generation:
            raise web.HTTPConflict()
        if row.get("reset") is True:
            await self.control("reset")
            self.reset()
        elif row.get("sync") is True:
            await self.control("snapshot-request")
        else:
            kind = "input" if "input" in row else "note"
            collection = self.room.active_input if kind == "input" else self.room.notes
            text = row.get(kind)
            if not isinstance(text, str) or not 1 <= len(text) <= 4096 or len(collection) >= 128:
                raise web.HTTPBadRequest()
            event_id = await self.control(kind, text=text)
            collection[event_id] = text
        return web.json_response({"generation": self.room.generation})

    async def replay(self, request):
        # This is a feasibility-only action. The transcript never goes back to
        # the caller. It enters Skippy through the node's local Mesh API.
        row = await request.json()
        if row.get("generation") != self.room.generation or not self.room.active_input:
            raise web.HTTPConflict()
        api_port = self.config.get("inference_port")
        if not api_port:
            raise web.HTTPServiceUnavailable()
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from inference import chat
        prompt = "\n".join(self.room.active_input.values())
        try:
            output, metrics = await asyncio.to_thread(
                chat, f"http://127.0.0.1:{api_port}", "hydra-lab", prompt, 24, timeout=30
            )
        except (RuntimeError, ValueError, OSError):
            raise web.HTTPBadGateway() from None
        return web.json_response({**metrics, "expected_answer": "paris" in output.casefold()})

    async def announce(self, row, target=""):
        await self.channel(CHANNELS[2], self.packet("share", digest=row["digest"],
                           name=row["name"], size=row["size"]), target)

    async def upload(self, request):
        name = request.query.get("name", "fixture.bin")
        length = request.content_length
        if length is None or length > FILE_LIMIT or not 1 <= len(name) <= 100:
            raise web.HTTPBadRequest()
        if len(self.room.files.items) >= 16:
            raise web.HTTPInsufficientStorage()
        generation = self.room.generation
        temporary = self.room.files.root / (secrets.token_hex(12) + ".part")
        actual, digest = 0, hashlib.sha256()
        try:
            with temporary.open("xb") as file:
                async for block in request.content.iter_chunked(CHUNK):
                    digest.update(block)
                    file.write(block)
                    actual += len(block)
            if actual != length or generation != self.room.generation:
                raise web.HTTPConflict()
            key = digest.hexdigest()
            if key in self.room.files.deleted:
                raise web.HTTPConflict()
            temporary.replace(self.room.files.path(key))
            self.room.files.add(key, actual, name, self.local)
            await self.announce(self.room.files.items[key])
            return web.json_response({"digest": key, "bytes": actual})
        finally:
            temporary.unlink(missing_ok=True)

    async def download(self, request):
        digest = request.match_info["digest"]
        entry = self.room.files.items.get(digest)
        if entry is None:
            raise web.HTTPNotFound()
        path = self.room.files.path(digest)
        if not path.is_file():
            generation = self.room.generation
            temp = path.with_name(secrets.token_hex(12) + ".part")
            try:
                # open_download returns both the stream and its directed grant.
                stream, grant = await self.open_download(digest, entry["peer"])
                def copy():
                    with stream, temp.open("xb") as file:
                        ipc.send(stream, grant.encode())
                        total, check = 0, hashlib.sha256()
                        while block := ipc.receive(stream):
                            total += len(block)
                            if total > entry["size"]:
                                raise ValueError("Transfer exceeds announced size")
                            check.update(block)
                            file.write(block)
                        if total != entry["size"] or check.hexdigest() != digest:
                            raise ValueError("Hash or length mismatch")
                        ipc.send(stream, b"verified")
                await asyncio.to_thread(copy)
                if generation != self.room.generation or digest not in self.room.files.items:
                    raise web.HTTPConflict()
                temp.replace(path)
            except (OSError, ValueError, EOFError, TimeoutError):
                raise web.HTTPBadGateway() from None
            finally:
                temp.unlink(missing_ok=True)
        return web.FileResponse(path, headers={"X-Hydra-SHA256": digest,
                                             "Content-Disposition": "attachment; filename=hydra-shared.bin"})

    async def delete(self, request):
        digest = request.match_info["digest"]
        if digest not in self.room.files.items:
            raise web.HTTPNotFound()
        self.room.files.delete(digest)
        await self.control("delete", digest=digest)
        return web.Response(status=204)

    async def audio(self, request):
        ws = web.WebSocketResponse(max_msg_size=8192, receive_timeout=5)
        await ws.prepare(request)
        try:
            handshake = await ws.receive_json(timeout=3)
            self.participant(handshake.get("token", ""))
            source = handshake["source"]
            target = handshake.get("target", "")
            if not SOURCE.fullmatch(source) or (target and target not in self.peers):
                raise ValueError("Invalid source or target")
            generation = self.room.generation
            await ws.send_str("ready")
            async for message in ws:
                if message.type != WSMsgType.BINARY or generation != self.room.generation:
                    break
                self.room.audio.frame(self.local, source, message.data)
                if target:
                    await self.channel(CHANNELS[1], self.packet("audio", stream=source), target, message.data)
        except (ValueError, TypeError, KeyError, TimeoutError, web.HTTPException, OSError):
            await ws.close(code=1008)
        return ws

    async def run(self):
        (self.directory / "ipc").mkdir(exist_ok=True)
        self.connection = ipc.connect(os.environ["MESH_LLM_PLUGIN_ENDPOINT"],
                                      os.environ["MESH_LLM_PLUGIN_TRANSPORT"])
        if os.name != "nt":
            self.connection.settimeout(None)
        app = web.Application(middlewares=[self.authorize], client_max_size=FILE_LIMIT)
        app.add_routes([web.get("/", lambda _: web.FileResponse(STATIC / "index.html")),
                        web.get("/api/status", self.status), web.post("/api/join", self.join),
                        web.get("/api/ping", self.ping), web.post("/api/state", self.state),
                        web.post("/api/replay", self.replay),
                        web.get("/api/audio", self.audio), web.put("/api/file", self.upload),
                        web.get("/api/file/{digest}", self.download),
                        web.delete("/api/file/{digest}", self.delete)])
        for name in ("app.js", "pcm.js", "sw.js"):
            async def asset(_, name=name):
                return web.FileResponse(STATIC / name)
            app.router.add_get("/" + name, asset)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
        await runner.setup()
        context = None
        if self.config.get("cert"):
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.config["cert"], self.config["key"])
        try:
            await web.TCPSite(runner, self.config["bind"], self.config["port"], ssl_context=context).start()
            while await self.dispatch(p.Envelope.FromString(await asyncio.to_thread(ipc.receive, self.connection))):
                pass
        except EOFError:
            pass
        finally:
            self.connection.close()
            await runner.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    asyncio.run(Plugin(parser.parse_args().config).run())
