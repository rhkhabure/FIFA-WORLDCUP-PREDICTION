"""Outgoing HTTPS must verify certificates (plan S2): several clients had
verification switched off while sending API keys."""

import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
PATTERN = re.compile(r"CERT_NONE|check_hostname\s*=\s*False|_create_unverified_context|verify\s*=\s*False")


class TlsVerificationTests(unittest.TestCase):
    def test_no_disabled_certificate_checks(self):
        offenders = []
        for path in list(WEB.glob("*.py")) + list((WEB / "routes").glob("*.py")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if PATTERN.search(line) and not line.strip().startswith("#"):
                    offenders.append(f"{path.name}:{n}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
