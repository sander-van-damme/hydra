"""Independent, bounded file and PCM handlers for the public room experiment."""
from collections import deque
import hashlib
import math
from pathlib import Path
import re
import struct
import time

AUDIO = struct.Struct("<IQQIH")
CHUNK = 64 * 1024
FILE_LIMIT = 1024 * 1024 * 1024
HASH = re.compile(r"[0-9a-f]{64}")


class Files:
    def __init__(self, root):
        self.root = root
        root.mkdir(exist_ok=True)
        self.items = {}
        self.deleted = set()

    def add(self, digest, size, name, peer):
        if not HASH.fullmatch(digest) or not 0 <= size <= FILE_LIMIT or not 0 < len(name) <= 100:
            raise ValueError("Unsupported file metadata")
        if digest in self.deleted or len(self.items) >= 16 and digest not in self.items:
            raise ValueError("Deleted file or lab catalogue is full")
        self.items[digest] = {"digest": digest, "size": size, "name": name, "peer": peer}

    def path(self, digest):
        if not HASH.fullmatch(digest):
            raise ValueError("Invalid file digest")
        return self.root / digest

    def delete(self, digest):
        if not HASH.fullmatch(digest) or len(self.deleted) >= 4096:
            raise ValueError("Invalid deletion or lab tombstone limit")
        self.deleted.add(digest)
        self.items.pop(digest, None)
        self.path(digest).unlink(missing_ok=True)

    def reset(self):
        self.items.clear()
        self.deleted.clear()
        for path in self.root.iterdir():
            if HASH.fullmatch(path.name):
                path.unlink(missing_ok=True)


class Audio:
    def __init__(self):
        self.sources = {}

    def frame(self, peer, source, payload):
        if len(payload) <= AUDIO.size:
            raise ValueError("Missing PCM")
        seq, counter, timestamp, rate, channels = AUDIO.unpack_from(payload)
        pcm = memoryview(payload)[AUDIO.size:]
        if channels != 1 or not 8000 <= rate <= 96000 or len(pcm) % 2 or len(pcm) > 4096:
            raise ValueError("Expected bounded mono PCM16")
        key = (peer, source)
        if key not in self.sources and len(self.sources) >= 64:
            raise ValueError("Source limit reached")
        samples = len(pcm) // 2
        now = time.monotonic_ns() // 1000
        row = self.sources.setdefault(key, {"frames": 0, "bytes": 0, "nonzero": 0, "gaps": 0,
                                            "reordered": 0, "sample_gap": 0, "jitter_ms": 0.,
                                            "first_arrival": now, "first_source": timestamp})
        if row["frames"] and seq <= row["last_seq"]:
            row["reordered"] += 1
            return
        if row["frames"]:
            row["gaps"] += seq - row["last_seq"] - 1
            row["sample_gap"] += max(0, counter - row["next_sample"])
            spacing = (now - row["arrival"]) - (timestamp - row["source_time"])
            row["jitter_ms"] += (abs(spacing) / 1000 - row["jitter_ms"]) / 16
        row.update(frames=row["frames"] + 1, bytes=row["bytes"] + len(pcm),
                   nonzero=row["nonzero"] + bool(any(pcm)), last_seq=seq,
                   next_sample=counter + samples, arrival=now, source_time=timestamp, rate=rate)

    def report(self):
        rows = []
        for (peer, source), row in self.sources.items():
            public = {key: row[key] for key in ("frames", "bytes", "nonzero", "gaps",
                                               "reordered", "sample_gap", "jitter_ms", "rate")}
            elapsed = row["source_time"] - row["first_source"]
            public["arrival_minus_source_ms"] = ((row["arrival"] - row["first_arrival"]) - elapsed) / 1000
            public["seconds_since_frame"] = (time.monotonic_ns() // 1000 - row["arrival"]) / 1e6
            rows.append(public)
        return rows


def synthetic_frame(seq, timestamp, rate=48000):
    size = rate // 50
    pcm = struct.pack(f"<{size}h", *(int(8000 * math.sin(i * 2 * math.pi * 440 / rate))
                                      for i in range(size)))
    return AUDIO.pack(seq, seq * size, timestamp, rate, 1) + pcm


class Room:
    def __init__(self, name, root):
        self.name = name
        self.generation = 1
        self.notes = {}
        self.active_input = {}
        self.files = Files(root)
        self.audio = Audio()
        self.seen = deque(maxlen=4096)

    def reset(self):
        self.generation += 1
        self.files.reset()
        self.notes.clear()
        self.active_input.clear()
        self.audio.sources.clear()
        self.seen.clear()
