"""The secret scan blocks .env files, real key values and token formats."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_secrets import scan

FILES = {
    "a.py": "BBS_API_KEY = 'abcd1234efgh5678ijkl'\n",
    "b.md": "FOOTBALLDATA_ORG_KEY=your_key_from_football-data.org\n",
    "c.txt": "token ghp_" + "a" * 36 + "\n",
    "ok.py": "print('hello')\n",
}


class SecretScanTests(unittest.TestCase):
    def test_findings(self):
        problems = scan(list(FILES) + [".env", ".env.example", "v4_web/.env.local"],
                        read=lambda p: FILES.get(p, ""))
        joined = "\n".join(problems)
        self.assertIn("a.py:1: value assigned to BBS_API_KEY", joined)
        self.assertIn("c.txt:1: looks like an access token", joined)
        self.assertIn(".env: environment file", joined)
        self.assertIn("v4_web/.env.local: environment file", joined)
        self.assertNotIn("b.md", joined)            # placeholder
        self.assertNotIn(".env.example", joined)
        self.assertNotIn("ok.py", joined)


if __name__ == "__main__":
    unittest.main()
