"""Off-laptop backup encryption round-trips and rejects wrong passphrases."""

import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

HAVE_CRYPTO = importlib.util.find_spec("cryptography") is not None


@unittest.skipUnless(HAVE_CRYPTO, "cryptography not installed (it lives in .venv-train)")
class EncryptedBackupTests(unittest.TestCase):
    def test_round_trip_and_tamper_checks(self):
        from export_encrypted_backup import MAGIC, decrypt_bytes, encrypt_bytes
        data = b"SQLite format 3\x00" + bytes(range(256)) * 10
        blob = encrypt_bytes(data, "correct horse battery", "football.db")
        self.assertTrue(blob.startswith(MAGIC))
        self.assertNotIn(b"SQLite format 3", blob)
        self.assertEqual(decrypt_bytes(blob, "correct horse battery", "football.db"), data)
        with self.assertRaises(Exception):
            decrypt_bytes(blob, "wrong passphrase!!", "football.db")
        with self.assertRaises(Exception):
            decrypt_bytes(blob, "correct horse battery", "renamed.db")   # name is bound
        tampered = blob[:-1] + bytes([blob[-1] ^ 1])
        with self.assertRaises(Exception):
            decrypt_bytes(tampered, "correct horse battery", "football.db")


if __name__ == "__main__":
    unittest.main()
