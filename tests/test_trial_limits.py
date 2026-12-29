import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import zipfile

from iac_agent.api import _download
from iac_agent.contracts import RequestError
from iac_agent.terraform import sha256
from iac_agent.terraform_cli import run_bounded, terraform_checks
from iac_agent.workflow import Workflow


class TrialLimits(unittest.TestCase):
    def test_archives_are_independently_verifiable(self):
        run = Workflow().run("Create a private S3 bucket in Tokyo.", [], lambda *_: None)
        for name in ("terraform.zip", "cloudformation.zip"):
            with zipfile.ZipFile(io.BytesIO(_download(run, name).body)) as archive:
                hashes = json.loads(archive.read("manifest.json"))["artifacts"]
                self.assertEqual(set(archive.namelist()) - {"manifest.json"}, set(hashes))
                for filename, meta in hashes.items():
                    self.assertEqual(sha256(archive.read(filename).decode()), meta["sha256"])
        run["files"]["../escape.tf"] = "invalid"
        with self.assertRaises(RequestError):
            _download(run, "terraform.zip")

    def test_child_limits(self):
        with tempfile.TemporaryDirectory() as root:
            def run(code):
                return run_bounded([sys.executable, "-c", code], root, {})
            result = run("import resource as r; print(r.getrlimit(r.RLIMIT_CPU)[1],r.getrlimit(r.RLIMIT_AS)[1])")
            self.assertEqual(b"35 3221225472", result.stdout.strip())
            with self.assertRaises(ValueError):
                run("print('X'*1100000)")
            with patch('iac_agent.terraform_cli.budget_timeout', return_value=.2):
                with self.assertRaises(subprocess.TimeoutExpired):
                    run("import time; time.sleep(10)")

    def test_queue(self):
        cli = Mock()
        stages = []
        gate = threading.Lock()
        gate.acquire()
        def progress(stage):
            stages.append(stage)
            if stage == 'WAITING_TERRAFORM':
                gate.release()
        with patch('iac_agent.terraform_cli._validator', gate):
            terraform_checks('source', cli, True, progress)
        self.assertEqual(['WAITING_TERRAFORM', 'VALIDATING'], stages)
        with patch('iac_agent.terraform_cli._slots', threading.Semaphore(0)):
            checks = terraform_checks('source', cli, True)
            self.assertTrue(all(c['status'] == 'UNKNOWN' for c in checks))
        cli.check.assert_called_once()
