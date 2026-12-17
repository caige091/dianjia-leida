"""只使用测试值与临时目录，禁止操作现有配置。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import amap_secret as secret


FAKE = "IoTest80" * 4


class AmapSecretTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "local"
        self.path = self.home / "amap-key.dpapi"

    def test_missing_and_repeated_clear(self):
        self.assertFalse(secret.has_key(self.home))
        self.assertIsNone(secret.read_key(self.home))
        secret.clear_key(self.home)
        secret.clear_key(self.home)
        self.assertFalse(self.home.exists())

    def test_reject_non_ascii_and_malformed_before_encryption(self):
        with patch.object(secret, "_dpapi") as encrypt:
            for invalid in (None, False, 0, [], "", FAKE[:-1], FAKE + "1",
                            FAKE[:-1] + "_", FAKE[:-1] + "９", FAKE[:-1] + "中"):
                with self.assertRaises(ValueError) as err:
                    secret.save_key(self.home, invalid)
                self.assertNotIn(FAKE[:8], str(err.exception))
            encrypt.assert_not_called()
        self.assertFalse(self.home.exists())

    def test_protection_failure_does_not_save_plaintext_or_expose_error(self):
        with patch.object(secret, "_dpapi", side_effect=OSError(FAKE)):
            with self.assertRaises(ValueError) as err:
                secret.save_key(self.home, FAKE)
        self.assertNotIn(FAKE, str(err.exception))
        self.assertFalse(self.home.exists())

    def test_corrupt_file_can_be_cleared(self):
        self.home.mkdir()
        for damaged in (b"", b"not encrypted"):
            self.path.write_bytes(damaged)
            self.assertTrue(secret.has_key(self.home))
            with self.assertRaisesRegex(ValueError, "重新配置"):
                secret.read_key(self.home)
            secret.clear_key(self.home)
            self.assertFalse(self.path.exists())

    def test_atomic_write_keeps_previous_file_and_removes_temp(self):
        self.home.mkdir()
        self.path.write_bytes(b"previous")
        for operation in ("os.fsync", "pathlib.Path.replace"):
            with patch.object(secret, "_dpapi", return_value=b"ciphertext"), \
                    patch(operation, side_effect=OSError(FAKE)):
                with self.assertRaises(ValueError) as err:
                    secret.save_key(self.home, FAKE)
            self.assertNotIn(FAKE, str(err.exception))
            self.assertEqual(list(self.home.iterdir()), [self.path])
            self.assertEqual(self.path.read_bytes(), b"previous")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_dpapi_round_trip_restart_replace_and_clear(self):
        secret.save_key(self.home, " \t" + FAKE + "\n")
        self.assertTrue(secret.has_key(self.home))
        self.assertEqual(list(self.home.iterdir()), [self.path])
        ciphertext = self.path.read_bytes()
        self.assertTrue(ciphertext)
        self.assertNotIn(FAKE.encode(), ciphertext)
        self.assertNotIn(FAKE.encode("utf-16le"), ciphertext)
        self.assertIsNone(secret.read_key(self.home.parent / "other"))
        subprocess.run([sys.executable, "-B", "-c",
                        "from pathlib import Path; import sys, amap_secret; "
                        "sys.exit(amap_secret.read_key(Path(sys.argv[1])) != 'IoTest80'*4)",
                        str(self.home)], cwd=ROOT, timeout=60, check=True)
        secret.save_key(self.home, FAKE.lower())
        self.assertEqual(secret.read_key(self.home), FAKE.lower())
        secret.clear_key(self.home)
        self.assertIsNone(secret.read_key(self.home))
        self.assertEqual(list(self.home.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
