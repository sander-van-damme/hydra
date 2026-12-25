"""Model-free coverage for the split topology and public diagnostic adapters."""
from argparse import Namespace
import io
from contextlib import redirect_stderr, redirect_stdout
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from diagnose import ARTIFACTS, prepare_artifact, rebase_worker
from inference import write_topology
from sprint2 import check_stages, complete, prima_command, ranges, skippy_command


def stage(index):
    start, end = ranges(3, 24)[index]
    return {"stage_id": f"stage-{index}", "stage_index": index, "layer_start": start,
            "layer_end": end, "bind_addr": f"127.0.0.1:{19400 + index}", "topology_id": "test",
            "model_id": "test-model", "load_mode": "runtime-slice",
            "downstream": {"stage_id": f"stage-{index + 1}", "stage_index": index + 1,
                           "endpoint": f"127.0.0.1:{19401 + index}"} if index < 2 else None}


class StageTopologyTests(unittest.TestCase):
    def test_terminal_stage_can_find_coordinator_after_two_hops(self):
        stages = [stage(i) for i in range(3)]
        check_stages(stages, [s["bind_addr"] for s in stages], 24)
        with tempfile.TemporaryDirectory() as work:
            topology = json.loads(write_topology(Path(work), stages).read_text())
        self.assertEqual(topology["topology_id"], "test")
        self.assertEqual(topology["stages"][0]["endpoint"], "127.0.0.1:19400")
        self.assertEqual(topology["stages"][2]["layer_start"], 16)

    def test_invalid_ranges_and_return_peers_are_rejected(self):
        stages = [stage(i) for i in range(3)]
        endpoints = [s["bind_addr"] for s in stages]
        stages[1]["layer_end"] += 1
        with self.assertRaisesRegex(ValueError, "partition"):
            check_stages(stages, endpoints, 24)
        stages[1] = stage(1)
        stages[1]["downstream"] = stages[0]["downstream"]
        with self.assertRaisesRegex(ValueError, "downstream"):
            check_stages(stages, endpoints, 24)

    def test_topology_given_to_every_worker_and_controller(self):
        args = Namespace(binary=Path("skippy"), threads=1, backend="cpu", debug=False,
                         legacy_no_topology=False, synchronous_forward=False, nodes=3,
                         delay_ms=0, jitter_ms=0)
        for i in range(3):
            command = skippy_command(args, Path("plan"), i)
            self.assertEqual(command[command.index("--topology") + 1], str(Path("plan/topology.json")))

    def test_prima_worker_is_cli(self):
        args = Namespace(binary=Path("http"), worker_binary=Path("cli"), weights=Path("fixture"),
                         nodes=3, threads=1, context=2048, layers=24, auto_schedule=False, layer_window=None)
        self.assertEqual(prima_command(args, 0)[0], "http")
        command = prima_command(args, 2)
        self.assertEqual(command[0], "cli")
        self.assertNotIn("--host", command)
        self.assertEqual(command[command.index("--layer-window") + 1], "8,8,8")

    def test_worker_accepts_generated_local_digest_and_changes_only_paths(self):
        digest = ARTIFACTS["qwen05"]["sha256"]
        row = dict(stage(1), package_ref=f"local-gguf://sha256/{digest}", source_model_sha256=digest,
                   materialized_path=None, model_part_paths=[], projector_path=None,
                   model_path="/other-host/fixture", source_model_path="/other-host/fixture",
                   upstream=stage(0)["downstream"] | {"endpoint": "127.0.0.1:19400"})
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            source = path / "received.json"
            source.write_text(json.dumps(row))
            _, parsed = rebase_worker(source, path / "fixture", path)
        expected = dict(row, model_path=str(path / "fixture"), source_model_path=str(path / "fixture"))
        self.assertEqual(parsed, expected)


class PublicStreamingTests(unittest.TestCase):
    def test_artifact_progress_does_not_pollute_report_stdout(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("diagnose.download", side_effect=lambda *args: print("Verified artifact")):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                prepare_artifact(ARTIFACTS["qwen05"])
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "Verified artifact\n")

    def test_prima_native_final_event_contains_real_token_counts(self):
        events = io.BytesIO(
            b'data:{"content":" Paris","stop":false}\n'
            b'data: {"content":"","stop":true,"stopped_limit":true,"tokens_predicted":12,"tokens_evaluated":5}\n')
        with patch("sprint2.local_request", return_value=events) as request:
            sample = complete("The capital of France is", 12, engine="prima")
        self.assertEqual(request.call_args.args[1], "/completion")
        self.assertEqual(sample["text"], " Paris")
        self.assertEqual(sample["usage"], {"prompt_tokens": 5, "completion_tokens": 12})

    def test_expected_terminal_event_is_required(self):
        events = io.BytesIO(b'data: {"choices":[{"text":" Paris"}]}\n')
        with patch("sprint2.local_request", return_value=events):
            with self.assertRaisesRegex(RuntimeError, "terminal"):
                complete("The capital of France is", 12)


if __name__ == "__main__":
    unittest.main()
