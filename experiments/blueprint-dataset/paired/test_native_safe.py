import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from native_safe import environment


class NativeEnvironmentTest(unittest.TestCase):
    def test_keep_real_home_and_isolate_cloud_configuration(self):
        original_home = os.environ.get('HOME')
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {
                'AWS_SECRET_ACCESS_KEY': 'test-only-sentinel', 'TF_TOKEN_example': 'test-only-sentinel'}):
            root = Path(temporary)
            env = environment(root)
            self.assertEqual(env.get('HOME'), original_home)
            self.assertNotIn('AWS_SECRET_ACCESS_KEY', env)
            self.assertNotIn('TF_TOKEN_example', env)
            self.assertEqual(Path(env['AWS_CONFIG_FILE']).read_bytes(), b'')
            self.assertEqual(Path(env['AWS_SHARED_CREDENTIALS_FILE']).read_bytes(), b'')
            config = Path(env['TF_CLI_CONFIG_FILE']).read_text()
            self.assertIn('filesystem_mirror', config)
            self.assertNotIn('direct {', config)


if __name__ == '__main__':
    unittest.main()
