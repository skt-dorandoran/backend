"""인증 테스트. 외부 API는 부르지 않는다. 실행: python -m unittest discover -s tests"""

import logging
import os
import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

# 설정은 import할 때 읽으므로 먼저 지정한다. ENV가 local이 아니면 .env를 읽지 않는다.
SECRET = "test-secret-" + "x" * 32
CODE = "test-code-0001"
os.environ.update(
    ENV="test",
    API_DOCS_ENABLED="true",
    AUTH_ENABLED="true",
    AUTH_SECRET=SECRET,
    AUTH_ACCESS_CODES=f"{CODE}, test-code-0002",
    # 실수로라도 실제 키로 외부 API를 부르지 않도록 비운다.
    OPENAI_API_KEY="",
    DEEPGRAM_API_KEY="",
    ELEVENLABS_API_KEY="test",
    ELEVENLABS_BASE_URL="http://127.0.0.1:9",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.testclient import WebSocketDenialResponse  # noqa: E402

from core import auth  # noqa: E402
from core.rate_limit import RateLimiter  # noqa: E402
from main import app  # noqa: E402
from routers import auth_router  # noqa: E402
from services.voice_ownership import VoiceNotFoundError, voice_ownership  # noqa: E402

VOICE_ID = "abcdefghij0123456789"
WS_PATH = "/api/v1/speech/transcribe/ws"
REFRESH = "/api/v1/auth/refresh"
TTS = "/api/v1/ai/synthesize-response"
TTS_BODY = {"callId": "c", "text": "안녕", "voiceId": VOICE_ID, "sourceType": "typed"}


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def signed(key: str = SECRET, algorithm: str = "HS256", **changes) -> str:
    now = int(time.time())
    claims = {"sub": "device", "iat": now, "exp": now + 60} | changes
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm=algorithm)


def find_routes(node, prefix: str = ""):
    """앱에 등록된 라우트를 안쪽 라우터까지 모두 찾는다."""
    for route in getattr(node, "routes", None) or []:
        inner = getattr(route, "original_router", None) or getattr(route, "app", None)
        path = getattr(route, "path", None)
        if path is not None and not getattr(route, "routes", None):
            yield prefix + path, getattr(route, "methods", None)
        elif inner is not None or getattr(route, "routes", None):
            context = getattr(route, "include_context", None)
            yield from find_routes(inner or route, prefix + (path or getattr(context, "prefix", "") or ""))


class AuthTest(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        voice_ownership._owners.clear()
        auth_router.register_ip_limiter._buckets.clear()
        auth_router.register_total_limiter._buckets.clear()
        app.middleware_stack = None  # 미들웨어를 새로 만들어 횟수 기록을 비운다
        self.client = TestClient(app)

    def register(self) -> str:
        res = self.client.post("/api/v1/auth/register", json={"accessCode": CODE})
        self.assertEqual(res.status_code, 200)
        return res.json()["accessToken"]

    def assert_ws_denied(self, status: int, **kwargs):
        with self.assertRaises(WebSocketDenialResponse) as caught:
            with self.client.websocket_connect(WS_PATH, **kwargs):
                pass
        self.assertEqual(caught.exception.status_code, status)
        return caught.exception

    def test_every_route_needs_token(self):
        found = list(find_routes(app))
        paths = {path for path, _ in found}
        # 라우트를 빠뜨리고 통과하지 않도록 OpenAPI에 있는 경로가 모두 들어 있는지 확인한다.
        self.assertLessEqual(set(app.openapi()["paths"]) | {WS_PATH}, paths)

        for path, methods in found:
            if path in auth.PUBLIC_PATHS:
                continue
            url = re.sub(r"\{[^}]+\}", VOICE_ID, path)
            if methods is None:
                with self.subTest(websocket=path), self.assertRaises(WebSocketDenialResponse) as caught:
                    with self.client.websocket_connect(url):
                        pass
                self.assertEqual(caught.exception.status_code, 401)
                continue
            for method in methods:
                with self.subTest(method=method, path=path):
                    res = self.client.request(method, url)
                    self.assertEqual(res.status_code, 401)
                    self.assertEqual(res.headers["www-authenticate"], "Bearer")

    def test_public_paths(self):
        api = {p for p in auth.PUBLIC_PATHS if p.startswith("/api/")}
        self.assertEqual(api, {"/api/v1/auth/register"})
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_register(self):
        res = self.client.post("/api/v1/auth/register", json={"accessCode": "test-code-0002"})
        body = res.json()
        self.assertEqual(set(body), {"accessToken", "tokenType", "expiresIn"})
        self.assertEqual((body["tokenType"], body["expiresIn"]), ("Bearer", 90 * 24 * 60 * 60))
        first, second = (auth.verify_access_token(self.register()) for _ in range(2))
        self.assertNotEqual(first, second)
        for code in ("wrong-code-0001", CODE + ",test-code-0002", "한글코드"):
            res = self.client.post("/api/v1/auth/register", json={"accessCode": code})
            self.assertEqual(res.status_code, 401)
            self.assertIn("detail", res.json())

    def test_refresh_keeps_device(self):
        token = self.register()
        res = self.client.post(REFRESH, headers=bearer(token))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(set(res.json()), {"accessToken", "tokenType", "expiresIn"})
        self.assertEqual(auth.verify_access_token(res.json()["accessToken"]), auth.verify_access_token(token))

    def test_bad_tokens(self):
        good = signed()
        self.assertEqual(self.client.post(REFRESH, headers=bearer(good)).status_code, 200)
        head, body, sig = good.split(".")
        other_body = signed(sub="victim").split(".")[1]
        bad = {
            "empty": "",
            "garbage": "abc",
            "other key": signed(key="y" * 40),
            "changed payload": f"{head}.{other_body}.{sig}",
            "no signature": f"{head}.{body}.",
            "expired": signed(exp=int(time.time()) - 1),
            "HS512": signed(key=SECRET * 2, algorithm="HS512"),
            "HS384": signed(key=SECRET * 2, algorithm="HS384"),
            "none": signed(key="", algorithm="none"),
            "no exp": signed(exp=None),
            "no sub": signed(sub=None),
            "empty sub": signed(sub=""),
        }
        for name, token in bad.items():
            with self.subTest(name):
                self.assertEqual(self.client.post(REFRESH, headers=bearer(token)).status_code, 401)
                self.assert_ws_denied(401, headers=bearer(token))
        for header in (good, f"Basic {good}", "Bearer"):
            self.assertEqual(self.client.post(REFRESH, headers={"Authorization": header}).status_code, 401)
        # URL에 넣은 토큰은 받지 않는다.
        self.assertEqual(self.client.post(f"{REFRESH}?token={good}&access_token={good}").status_code, 401)

    def test_websocket_accepts_token(self):
        async def accept(ws, **_):
            await ws.accept()
            await ws.send_text("ok")
            await ws.close()

        with patch("routers.stt_router.stream_transcribe_ws", accept):
            with self.client.websocket_connect(WS_PATH, headers=bearer(signed())) as ws:
                self.assertEqual(ws.receive_text(), "ok")

    def test_voice_owner(self):
        mine, other = bearer(signed(sub="mine")), bearer(signed(sub="other"))
        tts = AsyncMock(return_value=(b"wav", dict.fromkeys(
            ("duration_ms", "sample_rate", "processing_ms", "model_load_ms", "tts_ms"), 1)))
        delete = AsyncMock(return_value={"status": "ok"})
        fetch = AsyncMock(return_value="mine")
        with (
            patch("routers.ai_router.tts_service.synthesize_wav_with_metrics", tts),
            patch("routers.voice_router.voice_service.delete_voice", delete),
            patch.object(voice_ownership, "_fetch_owner", fetch),
        ):
            self.assertEqual(self.client.post(TTS, json=TTS_BODY, headers=other).status_code, 403)
            self.assertEqual(self.client.delete(f"/api/v1/voice/{VOICE_ID}", headers=other).status_code, 403)
            tts.assert_not_awaited()
            delete.assert_not_awaited()

            for _ in range(3):
                self.assertEqual(self.client.post(TTS, json=TTS_BODY, headers=mine).status_code, 200)
            self.assertEqual(fetch.await_count, 1)  # 첫 확인 뒤에는 조회하지 않는다
            self.assertEqual(self.client.delete(f"/api/v1/voice/{VOICE_ID}", headers=mine).status_code, 200)

            fetch.return_value = None  # 소유자 정보가 없는 음성
            self.assertEqual(self.client.post(TTS, json=TTS_BODY, headers=mine).status_code, 403)
            fetch.side_effect = VoiceNotFoundError
            self.assertEqual(self.client.post(TTS, json=TTS_BODY, headers=mine).status_code, 404)

        # 조회에 실패하면 허용하지 않는다. (ELEVENLABS_BASE_URL이 닫힌 포트)
        self.assertEqual(self.client.post(TTS, json=TTS_BODY, headers=mine).status_code, 502)

    def test_clone_records_owner(self):
        with patch("routers.voice_router._service.create_voice_clone", return_value=VOICE_ID) as create:
            res = self.client.post(
                "/api/v1/voice/clone",
                data={"modelName": "m"},
                files={"modelFile": ("a.wav", b"x", "audio/wav")},
                headers=bearer(signed(sub="mine")),
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(create.call_args.kwargs["description"], "tmate-owner:mine")
        self.assertEqual(voice_ownership._owners, {VOICE_ID: "mine"})

    def test_register_limit(self):
        def attempt(ip: str):
            client = TestClient(app, client=(ip, 1))
            # 신뢰하지 않는 곳에서 보낸 X-Forwarded-For로 제한을 피할 수 없어야 한다.
            return client.post(
                "/api/v1/auth/register",
                json={"accessCode": "wrong-code-0001"},
                headers={"X-Forwarded-For": os.urandom(4).hex()},
            )

        self.assertEqual([attempt("10.0.0.1").status_code for _ in range(11)], [401] * 10 + [429])
        self.assertGreater(int(attempt("10.0.0.1").headers["retry-after"]), 0)
        self.assertEqual([attempt(f"2001:db8::{i}").status_code for i in range(1, 12)], [401] * 10 + [429])
        # IP를 바꿔도 전체 횟수를 넘으면 막힌다.
        codes = [attempt(f"10.0.1.{i}").status_code for i in range(81)]
        self.assertEqual(codes, [401] * 80 + [429])

    def test_device_limit(self):
        # 실행이 느려도 그사이 횟수가 다시 채워지지 않도록 시각을 고정한다.
        clock = patch("core.rate_limit.time.monotonic", return_value=0.0)
        clock.start()
        self.addCleanup(clock.stop)
        token, other = bearer(signed(sub="a")), bearer(signed(sub="b"))
        path = "/api/v1/none"
        self.assertEqual({self.client.get(path, headers=token).status_code for _ in range(120)}, {404})
        res = self.client.get(path, headers=token)
        self.assertEqual(res.status_code, 429)
        self.assertEqual(res.headers["retry-after"], "1")
        self.assertEqual(self.client.get(path, headers=other).status_code, 404)

        async def accept(ws, **_):
            await ws.accept()
            await ws.close()

        with patch("routers.stt_router.stream_transcribe_ws", accept):
            for _ in range(30):
                with self.client.websocket_connect(WS_PATH, headers=token):
                    pass
            self.assertIn("retry-after", self.assert_ws_denied(429, headers=token).headers)

    def test_rate_limiter_refill_and_bound(self):
        with patch("core.rate_limit.time.monotonic") as clock:
            clock.return_value = 0.0
            limiter = RateLimiter(2, 60, max_keys=100)
            self.assertEqual([limiter.hit("a") for _ in range(3)], [0, 0, 30])
            clock.return_value = 30.0
            self.assertEqual([limiter.hit("a"), limiter.hit("a")], [0, 30])
            for i in range(1000):
                limiter.hit(str(i))
            self.assertEqual(len(limiter._buckets), 100)

    def test_settings_check(self):
        def check(local=False, **values):
            changed = auth.settings.model_copy(update={
                k: auth.settings.AUTH_SECRET.__class__(v) if isinstance(v, str) else v for k, v in values.items()
            })
            with patch.object(auth, "settings", changed), patch.object(auth, "is_local", return_value=local):
                auth.check_auth_settings()

        check()
        check(local=True, AUTH_ENABLED=False)
        for name, values in {
            "AUTH_SECRET": {"AUTH_SECRET": "short-value"},
            "AUTH_ACCESS_CODES": {"AUTH_ACCESS_CODES": " , "},
            "AUTH_ACCESS_CODES ": {"AUTH_ACCESS_CODES": f"{CODE},short"},
            "AUTH_ENABLED": {"AUTH_ENABLED": False},
        }.items():
            with self.subTest(name), self.assertRaises(RuntimeError) as caught:
                check(**values)
            self.assertIn(name.strip(), str(caught.exception))
            self.assertNotIn("short-value", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
