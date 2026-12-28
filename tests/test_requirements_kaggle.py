"""Only model inputs and allowlisted source enter the local-model benchmark."""

import ast
import hashlib
import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class RequirementsKaggleTests(unittest.TestCase):
    def test_private_screen_excludes_gold_and_pins_helpers_and_sources(self):
        spec = importlib.util.spec_from_file_location(
            "requirements_prepare",
            ROOT / "experiments/requirements-benchmark/prepare.py",
        )
        prepare = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prepare)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "build"
            manifest = prepare.build(output, "example", "test-requirements")
            inputs = json.loads((output / "dataset/inputs.json").read_text())
            self.assertEqual((10, 3), (len(inputs), manifest["repeats"]))
            self.assertTrue(
                all(set(row) == {"id", "user_prompt", "history"} for row in inputs)
            )
            for name, expected in manifest["helper_hashes"].items():
                self.assertEqual(
                    expected,
                    hashlib.sha256(
                        (output / "dataset" / name).read_bytes()
                    ).hexdigest(),
                )
            with zipfile.ZipFile(output / "dataset/engine.zip") as archive:
                self.assertTrue(
                    all(name.startswith("iac_agent/") for name in archive.namelist())
                )
                self.assertFalse(
                    any(
                        name.endswith(".env") or "cases.json" in name
                        for name in archive.namelist()
                    )
                )
                for name, expected in manifest["source_hashes"].items():
                    self.assertEqual(
                        expected, hashlib.sha256(archive.read(name)).hexdigest()
                    )
            metadata = json.loads((output / "kernel/kernel-metadata.json").read_text())
            self.assertTrue(metadata["is_private"])
            notebook = json.loads((output / "kernel/baseline.ipynb").read_text())
            ast.parse("".join(notebook["cells"][1]["source"]))
