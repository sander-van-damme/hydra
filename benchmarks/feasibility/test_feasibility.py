"""Offline lightweight regression checks with Python's standard library."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audio import word_errors
from common import local_request, percentiles
from cursor import AudioCursor
from probe import allocate
from replay import NoteBook, boundaries, has_terms, render, verified_episode


class FeasibilityTests(unittest.TestCase):
    def test_compare_and_set_human_edit(self):
        book = NoteBook()
        self.assertTrue(book.propose("a", None, "draft"))
        book.human("a", "human correction")
        self.assertFalse(book.propose("a", 1, "stale proposal"))
        self.assertFalse(book.propose("a", 2, "new proposal"))
        self.assertEqual(book.rows["a"][2], "human correction")

    def test_delete_survives_replay(self):
        book = NoteBook()
        self.assertTrue(book.propose("a", None, "draft"))
        self.assertTrue(book.propose("a", 1, "second"))
        book.human("a", None)
        self.assertFalse(book.propose("a", None, "replayed insert"))
        self.assertFalse(book.propose("a", 2, "stale write"))

    def test_audio_failover_deduplicates_and_fences_old_worker(self):
        cursor = AudioCursor()
        for start in range(0, 48000, 16000):
            cursor.append(start, start + 16000, bytes(16000))
        self.assertTrue(cursor.commit(1, 0, 16000))
        epoch, pending = cursor.promote()
        self.assertEqual([start for start, _, _ in pending], [16000, 32000])
        self.assertFalse(cursor.commit(1, 16000, 32000))
        for start, end, _ in pending:
            self.assertTrue(cursor.commit(epoch, start, end))
            self.assertFalse(cursor.commit(epoch, start, end))
        self.assertEqual(cursor.committed_end, 48000)

    def test_cannot_recover_expired_audio(self):
        cursor = AudioCursor(retained_jobs=1)
        cursor.append(0, 16000, b"a")
        cursor.append(16000, 32000, b"b")
        with self.assertRaises(RuntimeError):
            cursor.promote()

    def test_wer_and_scoring(self):
        self.assertEqual(word_errors("Een draak, twee huizen.", "een draak drie huizen"), (1, 4))
        self.assertTrue(has_terms("De sleutel is van koper.", ["koper"]))
        self.assertFalse(has_terms("Ze ziet een koperen poort.", ["koper"]))
        self.assertEqual(list(boundaries(list(range(5)), 2)), [2, 4, 5])

    def test_crd3_excludes_reference_summary(self):
        import hashlib
        data = {"TURNS": [{"UTTERANCES": ["[noise] De sleutel."]}],
                "METADATA": {"summary": "DO NOT INCLUDE"}}
        payload = json.dumps(data).encode()
        digest = hashlib.sha1(f"blob {len(payload)}\0".encode() + payload).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.dict(
                "replay.MANIFEST", {"episodes": {"test": {"bytes": len(payload), "git_blob_sha": digest}}}):
            episode = Path(work) / "test.json"
            episode.write_bytes(payload)
            self.assertEqual(verified_episode(episode), [{"turn": "De sleutel."}])

    def test_probe_bound(self):
        with self.assertRaises(ValueError):
            allocate(257)
        self.assertEqual(allocate(1)["touched_bytes"], 1048576)

    def test_reject_remote_model_endpoint(self):
        for endpoint in ("https://127.0.0.1:8080", "http://192.0.2.1:1234", "http://example.org"):
            with self.assertRaises(ValueError):
                local_request(endpoint, "/v1/models")

    def test_qwen_template_and_stats(self):
        messages = [{"role": "user", "content": "Hallo"}]
        self.assertIn("<|im_start|>system", render(messages, "qwen25"))
        self.assertTrue(render(messages, "qwen35").endswith("<think>\n\n</think>\n\n"))
        self.assertEqual(percentiles([1, 3])["p50"], 2)


if __name__ == "__main__":
    unittest.main()
