import hashlib
import io
from pathlib import Path
import tempfile
import unittest

import ipc
from room import Audio, Room, synthetic_frame


class Contracts(unittest.TestCase):
    def test_ipc_round_trip_and_limit(self):
        wire = io.BytesIO()
        wire.sendall = wire.write
        wire.recv = wire.read
        ipc.send(wire, bytes(range(255)))
        wire.seek(0)
        self.assertEqual(ipc.receive(wire), bytes(range(255)))
        with self.assertRaises(ValueError):
            ipc.send(wire, bytes(ipc.LIMIT + 1))

    def test_pcm_metrics_and_duplicate_suppression(self):
        audio = Audio()
        for seq in [0, 1, 3, 3]:
            audio.frame("peer", "source", synthetic_frame(seq, seq * 20000))
        row = audio.report()[0]
        self.assertEqual((row["frames"], row["nonzero"], row["gaps"], row["reordered"]), (3, 3, 1, 1))
        self.assertEqual(row["sample_gap"], 960)

    def test_reset_erases_both_registered_and_cached_shared_files(self):
        with tempfile.TemporaryDirectory() as work:
            room = Room("test", Path(work) / "files")
            digest = hashlib.sha256(b"public fixture").hexdigest()
            room.files.path(digest).write_bytes(b"public fixture")
            room.files.add(digest, 14, "fixture", "peer")
            room.files.delete(digest)
            with self.assertRaises(ValueError):
                room.files.add(digest, 14, "fixture", "peer")
            room.files.path(digest).write_bytes(b"cached")
            room.active_input["fixture"] = "volatile"
            room.reset()
            self.assertFalse(room.files.path(digest).exists())
            self.assertEqual((room.generation, room.active_input), (2, {}))


if __name__ == "__main__":
    unittest.main()
