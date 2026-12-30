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
        cli = Mock(executable='terraform', mirror='mirror', lock='queue-test')
        cli.check.return_value = [{'status': 'PASS'}]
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
            # A file that already passed needs no place in the queue; a new one does.
            self.assertEqual([{'status': 'PASS'}], terraform_checks('source', cli, True))
            checks = terraform_checks('other', cli, True)
            self.assertTrue(all(c['status'] == 'UNKNOWN' for c in checks))
        cli.check.assert_called_once()

    def test_only_passes_are_remembered(self):
        for status, calls in (('PASS', 1), ('FAIL', 2), ('UNKNOWN', 2)):
            cli = Mock(executable='terraform', mirror='mirror', lock='remember-' + status)
            cli.check.return_value = [{'status': status}]
            first = terraform_checks('source', cli, True)
            first[0]['status'] = 'changed by a caller'
            self.assertEqual([{'status': status}] if status == 'PASS' else first, terraform_checks('source', cli, True))
            self.assertEqual(calls, cli.check.call_count)
