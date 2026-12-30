"""TURN 단기 계정 발급 테스트. 실제 TURN 서버와의 시험은 turn/test.sh에서 한다."""

import base64
import hashlib
import hmac
import time
import unittest
from unittest.mock import patch

# test_auth가 테스트용 환경변수를 지정하고 앱을 불러온다.
from test_auth import app, bearer, signed
from fastapi.testclient import TestClient
from pydantic import SecretStr

from core.settings import settings
from services import turn_service

PATH = "/api/v1/call/ice-servers"
SECRET = "t" * 32


class TurnTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        for name, value in {"TURN_HOST": "turn.example.com", "TURN_SECRET": SecretStr(SECRET)}.items():
            patcher = patch.object(settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def get(self, device: str = "device"):
        res = self.client.get(PATH, headers=bearer(signed(sub=device)))
        self.assertEqual(res.status_code, 200)
        return res

    def test_needs_token(self):
        self.assertEqual(self.client.get(PATH).status_code, 401)

    def test_issues_short_lived_credential(self):
        res = self.get()
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertEqual(res.json()["expiresIn"], 3600)
        stun, turn = res.json()["iceServers"]
        self.assertEqual(stun, {"urls": ["stun:turn.example.com:3478"]})
        self.assertEqual(turn["urls"], [f"turn:turn.example.com:3478?transport={t}" for t in ("udp", "tcp")])
        expected = hmac.new(SECRET.encode(), turn["username"].encode(), hashlib.sha1).digest()
        self.assertEqual(base64.b64decode(turn["credential"]), expected)
        self.assertAlmostEqual(int(turn["username"].split(":")[0]), time.time() + 3600, delta=5)
        self.assertNotIn(SECRET, res.text)

    def test_user_is_fixed_per_device_and_hides_id(self):
        first, again, other = (
            self.get(d).json()["iceServers"][1]["username"].split(":")[1] for d in ("device", "device", "other")
        )
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)
        self.assertNotIn("device", first)

    def test_empty_without_settings(self):
        with patch.object(settings, "TURN_HOST", ""), patch.object(settings, "TURN_SECRET", SecretStr("")):
            self.assertEqual(self.get().json(), {"iceServers": [], "expiresIn": 3600})

    def test_checks_settings(self):
        turn_service.check_turn_settings()
        for host, secret in (("", SECRET), ("turn.example.com", ""), ("turn.example.com", "short")):
            with self.subTest(host=host, secret=len(secret)), patch.object(settings, "TURN_HOST", host), \
                    patch.object(settings, "TURN_SECRET", SecretStr(secret)), self.assertRaises(RuntimeError):
                turn_service.check_turn_settings()


if __name__ == "__main__":
    unittest.main()
