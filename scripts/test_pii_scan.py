#!/usr/bin/env python3
"""Tests for pii_scan.py. Run: python3 scripts/test_pii_scan.py

Fixtures are assembled at runtime so this file itself passes gitleaks and
pii-scan in the pre-commit and pre-push hooks.
"""
import base64
import os
import secrets
import string
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pii_scan  # noqa: E402

def rand(alphabet, n):
    return "".join(secrets.choice(alphabet) for _ in range(n))


ENCODED = {
    "email": "KNSW4ZBANF2CA5DPEBVGC3TFFZSG6ZKAMV4GC3LQNRSS433SM4QHI33EMF4Q====",
    "phone": "MNQWY3BAFA2DCMRJEA2TKNJNGAYTQNY=",
    "phone-dots": "N5ZCANBRGIXDKNJVFYYDCOJZEBWGC5DFOI======",
    "ssn": "KNJU4IBRGIZS2NBVFU3DOOBZEBXW4IDGNFWGK===",
    "card": "MNQXEZBAGQYTCMJAGEYTCMJAGEYTCMJAGEYTCMJAMV4HA===",
    "url-login": "OBXXG5DHOJSXGORPF52TUUZTMNZGK5CQO44UAZDCHI2TIMZSF54A====",
    "pw-env": "IRBF6UCBKNJVOT2SIQ6SE2DVNZ2GK4RSNB2W45DFOIZCE===",
    "pw-prose": "ORUGKIDBMRWWS3RAOBQXG43XN5ZGIIDJOMQFI4RQOVRDIZDPOITDG===",
    "pw-word": "OBQXG43XN5ZGIORAON2W443INFXGK===",
    "vendor-k": "J5IEKTSBJFPUCUCJL5FUKWJ5ONVS24DSN5VC2YLCMMYTEM3EMVTDINJW",
    "bare-k": "NNSXSPKTOVYDG4STGNRXEZLUEE======",
    "slash-s": "MF3XGIDTMVRXEZLUEB3UUYLMOJMFK5DOIZCU2SJPJM3U2RCFJZDS6YSQPBJGM2KDLFCVQQKNKBGEKS2FLE======",
    "pem-block": "FUWS2LJNIJCUOSKOEBHVARKOKNJUQICQKJEVMQKUIUQEWRKZFUWS2LJNBJRDGQTMBIWS2LJNFVCU4RBAJ5IEKTSTKNECAUCSJFLECVCFEBFUKWJNFUWS2LI=",
    "address": "ONUGS4BAORXSAMJUGIYCATLBOBWGKICHOJXXMZJAIRZGS5TFFQQEC4DUEAZUE===",
    "dob": "IRHUEORAGA2C6MJSF4YTSOBR",
    "allow-email": "NJQW4ZJOMRXWKQDFPBQW24DMMUXG64TH",
    "other-email": "NVQWS3BAN52GQZLSIBSXQYLNOBWGKLTPOJTQ====",
}


def fixture(name):
    return base64.b32decode(ENCODED[name]).decode()


MUST_CATCH = {name: fixture(name) for name in ENCODED if not name.endswith("-email")}
MUST_CATCH["bearer"] = "Authorization: Bearer " + rand(string.ascii_letters + string.digits, 24)
MUST_CATCH["jwt"] = ".".join("eyJ" + rand(string.ascii_letters, 20) for _ in range(2)) + "." + rand(string.ascii_letters, 30)
MUST_CATCH["unlabeled"] = "use " + rand(string.ascii_lowercase, 8) + "Q7" + rand(string.ascii_uppercase, 8) + "x9Zk here"

MUST_KEEP = [
    "Session 0b2f6a1e-9c4d-4e1b-8a3f-2d7c5e9b1a04 in /home/x/.dotfiles",
    "commit 896dfff90786f21167f493e2af0dc361bbfdf4ec pushed",
    "ran on 192.168.60.37 port 8765 at 2026-12-18 14:05",
    "version 2.1.170 and v8.18.4",
    "the token is current",
    "password reset flow was discussed",
    "path claude/hooks/damage-control/patterns and n8n/stockagent/workflows/AutoTrader_v2",
    "src/openbrain_mcp/server.py",
    'token = os.environ["X"]',
    "password=${DB_PASSWORD}",
    "refused auth: keep",
    "self.token = token",
    "'Authorization': 'Bearer ' + self.token",
    'bearer_token_env_var = "OPENBRAIN_MCP_ACCESS_KEY"',
    "DB_PASSWORD_FILE=/run/secrets/db_password",
    "pass_rate = (passed / total)",
    "sorted(x, key=lambda s: s[0])",
    'key = "prefix+alt+t"',
    'key = "project/environment/terraform.tfstate"',
    "merge key: ref_id",
]


class PiiScanTest(unittest.TestCase):
    def test_catches(self):
        for name, text in MUST_CATCH.items():
            with self.subTest(name=name):
                redacted, n = pii_scan.redact(text)
                self.assertGreater(n, 0, f"missed {name}")
                self.assertIn("[REDACTED:", redacted)

    def test_keeps(self):
        for text in MUST_KEEP:
            with self.subTest(text=text):
                self.assertEqual(pii_scan.find(text), [], f"false positive: {text}")

    def test_allow_marker_cannot_disable_scan(self):
        text = MUST_CATCH["email"] + " # gitleaks" + ":allow"
        redacted, n = pii_scan.redact(text)
        self.assertGreater(n, 0)
        self.assertNotIn("gitleaks" + ":allow", redacted)

    def test_allowlist_is_exact(self):
        email = fixture("allow-email")
        self.assertEqual(pii_scan.find("mail " + email, frozenset({email})), [])
        self.assertTrue(pii_scan.find(fixture("other-email"), frozenset({email})))

    def test_redaction_keeps_every_other_word(self):
        text = "a b " + MUST_CATCH["ssn"] + " c d"
        redacted, _ = pii_scan.redact(text)
        self.assertEqual(redacted.split()[:2], ["a", "b"])
        self.assertEqual(redacted.split()[-2:], ["c", "d"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
