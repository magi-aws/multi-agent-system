"""The Kaggle experiment exports only a synthetic Planner prompt and its test worker."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

EXPERIMENT = Path(__file__).resolve().parents[1] / "experiments/kaggle-local-model"
with patch.object(sys, "path", [str(EXPERIMENT), *sys.path]):
    from prepare_planner import build, cases
    from verify_planner import replay, verify


class PlannerProbeTests(unittest.TestCase):
    def test_private_minimal_payload(self):
        with TemporaryDirectory() as folder, patch.dict("os.environ", {"DEEPSEEK_API_KEY": "sensitive-test-value"}):
            root = Path(folder) / "kernel"
            build(root, "owner", "test")
            self.assertEqual({"probe.py", "kernel-metadata.json"}, {p.name for p in root.iterdir()})
            meta = json.loads((root / "kernel-metadata.json").read_text())
            self.assertIs(meta["is_private"], True)
            self.assertEqual([], meta["dataset_sources"])
            self.assertNotIn("sensitive-test-value", (root / "probe.py").read_text())

    def test_cpu_probe_does_not_request_accelerator(self):
        with TemporaryDirectory() as folder:
            root = Path(folder) / "kernel"
            build(root, "owner", "test-cpu", cpu=True)
            meta = json.loads((root / "kernel-metadata.json").read_text())
            self.assertFalse(meta["enable_gpu"])
            self.assertNotIn("machine_shape", meta)
            self.assertTrue((root / "probe.py").read_text().startswith("CPU = True"))

    def test_replay_distinguishes_tool_selection_from_valid_design(self):
        rows = []
        for name, context in cases().items():
            call = json.dumps({"action": "call_tool", "tool": "search_aws_documentation", "arguments": {}})
            final = json.dumps({"action": "final", "design": context["allowed_design"]})
            rows.append(dict(case=name, variant="baseline", selected=False, mcp="skipped", outputs=[final]))
            rows.append(dict(case=name, variant="explicit", selected=True, mcp="ok", outputs=[call, final]))
            self.assertEqual("TOOL_ALREADY_CALLED", replay(dict(mcp="ok", outputs=[call, call]), context))
        self.assertEqual(["valid_design"] * 6, [row["local"] for row in verify({"cases": rows})])
        with self.assertRaises(ValueError):
            verify({"cases": rows[:-1]})
        with self.assertRaises(ValueError):
            verify({"cases": rows + rows[:1]})
