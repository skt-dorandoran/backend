"""외부 AI 호출과 오류 처리 테스트. 실제 서비스 대신 이 컴퓨터에 띄운 가짜 서버를 부른다."""

import json
import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

# test_auth가 테스트용 환경변수를 지정하고 앱을 불러온다.
from test_auth import app, bearer, signed
from fastapi.testclient import TestClient

from core.settings import Settings, settings
from routers import ai_router
from schemas.ai_schema import CorrectSpeechResponse, GenerateResponseResponse
from services import ai_provider
from services.ai_service import AIService

CORRECT = "/api/v1/ai/correct-speech"
STREAM = "/api/v1/ai/generate-response"
STATIC = "/api/v1/ai/generate-response-static"
SPEECH = "지어낸 통화 내용"
SECRET_BODY = "외부 오류 본문"

CORRECTED = json.dumps({"correctedText": "고친 글", "confidence": 0.9}, ensure_ascii=False)
SUGGESTED = json.dumps({"responses": [
    {"id": f"r{i}", "text": f"답변 {i}", "tone": "formal", "priority": i} for i in (1, 2)
]}, ensure_ascii=False)


def nvidia_error(status: int, detail: str, **headers: str):
    return status, {"status": status, "detail": f"{detail} {SECRET_BODY}"}, headers


def openai_error(status: int, code: str, **headers: str):
    return status, {"error": {"message": SECRET_BODY, "type": code, "code": code}}, headers


NO_CREDIT = nvidia_error(402, "Account 'x': Cloud credits expired")


class FakeAI:
    """answers에 넣은 순서대로 응답하고, 다 쓰면 정상으로 응답한다."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.answers: list = []
        self.requests: list[dict] = []
        self.keys: list[str] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                fake.requests.append(body)
                fake.keys.append(self.headers["authorization"])
                answer = fake.answers.pop(0) if fake.answers else "ok"
                if callable(answer):
                    answer = answer()
                self.close_connection = True
                if isinstance(answer, tuple):
                    status, content, headers = answer
                    return self.reply(status, json.dumps(content).encode(), headers)
                text = SUGGESTED if "suggested" in str(body["response_format"]) else CORRECTED
                if answer == "empty":
                    text = ""
                if body.get("stream"):
                    return self.stream(text, cut=answer == "cut")
                self.reply(200, json.dumps({
                    "id": "1", "object": "chat.completion", "created": 1, "model": "m",
                    "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
                }).encode(), {})

            def reply(self, status, content, headers):
                try:
                    self.send_response(status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(content)))
                    for name, value in headers.items():
                        self.send_header(name.replace("_", "-"), value)
                    self.end_headers()
                    self.wfile.write(content)
                except OSError:
                    pass  # 시간 초과 시험에서는 상대가 먼저 끊는다.

            def stream(self, text, cut):
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("transfer-encoding", "chunked")
                self.end_headers()
                for part in (text[:30], text[30:]):
                    chunk = {"id": "1", "object": "chat.completion.chunk", "created": 1, "model": "m",
                             "choices": [{"index": 0, "delta": {"content": part}}]}
                    self.chunk(f"data: {json.dumps(chunk)}\n\n")
                    if cut:
                        return
                self.chunk("data: [DONE]\n\n")
                self.chunk("")

            def chunk(self, text):
                data = text.encode()
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                self.wfile.flush()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/v1"


class AIServiceBase(unittest.TestCase):
    def setUp(self):
        self.ai = FakeAI(self)
        self.set(settings, OPENAI_API_KEY="main-key", OPENAI_BASE_URL=self.ai.url, OPENAI_MODEL="main")
        self.set(ai_provider, RETRY_DELAY_SECONDS=0.01)
        self.set(ai_router, ai_service=AIService())
        app.middleware_stack = None
        self.client = TestClient(app, headers=bearer(signed()), raise_server_exceptions=False)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def set(self, target, **values):
        for name, value in values.items():
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def post(self, path: str):
        body = {"callId": "c", "rawText": SPEECH} if path == CORRECT else {"callId": "c", "userSpeech": SPEECH}
        return self.client.post(path, json=body)

    def assert_failed(self, res, code: str) -> int:
        self.assertEqual((res.status_code, res.json()["code"]), (503, code))
        self.assertNotIn(SECRET_BODY, res.text)
        return int(res.headers["retry-after"])


class AIServiceTest(AIServiceBase):
    def test_success(self):
        CorrectSpeechResponse.model_validate(self.post(CORRECT).json())
        for path in (STATIC, STREAM):
            result = GenerateResponseResponse.model_validate(self.post(path).json())
            self.assertEqual([r.text for r in result.responses], ["답변 1", "답변 2"])
        for request in self.ai.requests:
            self.assertEqual((request["model"], request["reasoning_effort"]), ("main", "none"))

    def test_errors_are_classified(self):
        cases = {
            "크레딧 소진": (NO_CREDIT, "ai_quota_exceeded", 1),
            "403으로 온 소진": (nvidia_error(403, "Cloud credits expired"), "ai_quota_exceeded", 1),
            "OpenAI 소진": (openai_error(429, "insufficient_quota"), "ai_quota_exceeded", 1),
            "NVIDIA 키 거부": (nvidia_error(403, "Authorization failed"), "ai_unavailable", 1),
            "OpenAI 키 거부": (openai_error(401, "invalid_api_key"), "ai_unavailable", 1),
            "호출 한도": (openai_error(429, "rate_limit_exceeded"), "ai_rate_limited", 2),
            "긴 호출 한도": (openai_error(429, "rate_limit_exceeded", retry_after="30"), "ai_rate_limited", 1),
            "서버 오류": (nvidia_error(500, "x"), "ai_unavailable", 2),
            "과부하": (nvidia_error(503, "x"), "ai_unavailable", 2),
            "없는 모델": (nvidia_error(404, "x"), "ai_unavailable", 2),
            "빈 응답": ("empty", "ai_unavailable", 2),
        }
        for path in (CORRECT, STREAM, STATIC):
            for name, (answer, code, calls) in cases.items():
                with self.subTest(name, path=path), patch.object(ai_router, "ai_service", AIService()):
                    self.ai.answers, self.ai.requests = [answer, answer], []
                    with self.assertLogs("services.ai_provider", "WARNING") as logs:
                        self.assert_failed(self.post(path), code)
                    self.assertEqual(len(self.ai.requests), calls)
                    for hidden in (SECRET_BODY, SPEECH, "main-key"):
                        self.assertNotIn(hidden, "\n".join(logs.output))

    def test_retries_once(self):
        for answer in (nvidia_error(502, "x"), openai_error(429, "rate_limit_exceeded")):
            self.ai.answers = [answer]
            self.assertEqual(self.post(STREAM).status_code, 200)

    def test_timeout(self):
        self.set(ai_provider, ATTEMPT_SECONDS=0.2)
        self.set(ai_router, ai_service=AIService())
        slow = lambda: time.sleep(0.6) or "ok"  # noqa: E731
        for path in (CORRECT, STREAM):
            self.ai.answers = [slow, slow]
            start = time.monotonic()
            self.assert_failed(self.post(path), "ai_unavailable")
            self.assertLess(time.monotonic() - start, 1.5)

    def test_connection_failure(self):
        self.set(settings, OPENAI_BASE_URL="http://127.0.0.1:9/v1")
        self.assert_failed(self.post(STREAM), "ai_unavailable")

    def test_time_limit_fits_app(self):
        longest = ai_provider.ATTEMPT_SECONDS * ai_provider.MAX_ATTEMPTS + ai_provider.MAX_RETRY_WAIT_SECONDS
        self.assertLess(longest, 14)  # 앱은 교정을 15초까지 기다린다.

    def test_cut_stream_breaks_response(self):
        self.ai.answers = ["cut"]
        with self.assertLogs("services.ai_provider", "WARNING"):
            res = self.post(STREAM)
        self.assertEqual(res.status_code, 200)
        with self.assertRaises(ValueError):
            res.json()
        self.assertEqual(self.post(STREAM).json()["responses"][0]["text"], "답변 1")

    def test_pauses_and_recovers(self):
        for answer, code in ((NO_CREDIT, "ai_quota_exceeded"), (nvidia_error(403, "Authorization failed"), "ai_unavailable")):
            with self.subTest(code), patch.object(ai_router, "ai_service", AIService()), \
                    self.assertLogs("services.ai_provider", "WARNING") as logs:
                self.ai.answers, self.ai.requests = [answer, answer], []
                with patch.object(ai_provider, "PAUSE_SECONDS", 0.3):
                    self.assert_failed(self.post(CORRECT), code)
                    for path in (CORRECT, STREAM, STATIC):
                        self.assert_failed(self.post(path), code)
                    self.assertEqual(len(self.ai.requests), 1)
                    time.sleep(0.35)
                    self.assert_failed(self.post(CORRECT), code)  # 다시 확인했지만 아직 소진
                    self.assert_failed(self.post(CORRECT), code)
                    self.assertEqual(len(self.ai.requests), 2)
                    time.sleep(0.35)
                    self.assertEqual(self.post(CORRECT).status_code, 200)
                    self.assertEqual(self.post(STREAM).status_code, 200)
                self.assertEqual(sum(r.levelname == "ERROR" for r in logs.records), 1)
                self.assertIn("재개", logs.output[-1])

    def test_follows_retry_after(self):
        self.ai.answers = [(*NO_CREDIT[:2], {"retry_after": "1200"})]
        self.assertAlmostEqual(self.assert_failed(self.post(CORRECT), "ai_quota_exceeded"), 1200, delta=2)
        self.assertAlmostEqual(self.assert_failed(self.post(STREAM), "ai_quota_exceeded"), 1200, delta=2)
        self.assertEqual(len(self.ai.requests), 1)

    def test_unclear_recheck_keeps_pause(self):
        with patch.object(ai_provider, "PAUSE_SECONDS", 0.1):
            self.ai.answers = [NO_CREDIT, nvidia_error(500, "x")]
            self.post(CORRECT)
            time.sleep(0.15)
            self.assert_failed(self.post(CORRECT), "ai_unavailable")
        self.assert_failed(self.post(CORRECT), "ai_quota_exceeded")
        self.assertEqual(len(self.ai.requests), 2)

    def test_concurrent_requests(self):
        def together(count: int = 8) -> list[int]:
            with ThreadPoolExecutor(count) as pool:
                return sorted(r.status_code for r in pool.map(self.post, [CORRECT, STREAM] * (count // 2)))

        late = lambda: time.sleep(0.2) or NO_CREDIT  # noqa: E731
        with patch.object(ai_provider, "PAUSE_SECONDS", 0.5), self.assertLogs("services.ai_provider", "ERROR") as logs:
            self.ai.answers = [late] * 8
            self.assertEqual(together(), [503] * 8)
            self.assertEqual(len(logs.records), 1)
            self.ai.answers, self.ai.requests = [], []
            self.assertEqual(together(), [503] * 8)
            self.assertEqual(self.ai.requests, [])
            time.sleep(0.55)
            # 회복을 확인하는 요청은 하나뿐이다.
            self.ai.answers = [lambda: time.sleep(0.3) or "ok"]
            self.assertEqual(together(), [200] + [503] * 7)
            self.assertEqual(len(self.ai.requests), 1)
        self.assertEqual(together(), [200] * 8)

    def test_late_success_does_not_cancel_pause(self):
        self.ai.answers = [lambda: time.sleep(0.4) or "ok", NO_CREDIT]
        with ThreadPoolExecutor(1) as pool:
            early = pool.submit(self.post, CORRECT)
            time.sleep(0.15)
            self.assert_failed(self.post(CORRECT), "ai_quota_exceeded")
            self.assertEqual(early.result().status_code, 200)
        self.assert_failed(self.post(CORRECT), "ai_quota_exceeded")
        self.assertEqual(len(self.ai.requests), 2)


class FallbackTest(AIServiceBase):
    """예비 서비스를 켜면 기본 서비스가 실패할 때만 부른다."""

    def setUp(self):
        super().setUp()
        self.other = FakeAI(self)

    def enable(self):
        self.set(settings, OPENAI_FALLBACK_API_KEY="spare-key", OPENAI_FALLBACK_MODEL="spare",
                 OPENAI_FALLBACK_BASE_URL=self.other.url)

    def test_used_only_when_main_fails(self):
        self.enable()
        self.assertEqual(self.post(CORRECT).status_code, 200)
        self.assertEqual(self.other.requests, [])
        self.ai.answers = [NO_CREDIT]
        for path in (CORRECT, STREAM, STATIC):
            self.assertEqual(self.post(path).status_code, 200)
        self.assertEqual((len(self.ai.requests), len(self.other.requests)), (2, 3))
        self.assertEqual({r["model"] for r in self.other.requests}, {"spare"})
        self.assertEqual(set(self.ai.keys), {"Bearer main-key"})
        self.assertEqual(set(self.other.keys), {"Bearer spare-key"})

    def test_reports_main_error_when_both_fail(self):
        self.enable()
        self.ai.answers, self.other.answers = [NO_CREDIT], [nvidia_error(500, "x")]
        self.assert_failed(self.post(CORRECT), "ai_quota_exceeded")

    def test_needs_key_and_model(self):
        for values in ({}, {"OPENAI_FALLBACK_API_KEY": "k"}, {"OPENAI_FALLBACK_MODEL": "m"}):
            with patch.multiple(settings, **values) if values else patch.object(settings, "OPENAI_MODEL", "main"):
                self.assertEqual([p.model for p in AIService()._providers], ["main"])


class BaseUrlTest(unittest.TestCase):
    def provider_url(self, value: str) -> str:
        with patch.dict(os.environ, {"OPENAI_BASE_URL": value}):
            url = Settings(_env_file=None).OPENAI_BASE_URL
            with patch.object(settings, "OPENAI_BASE_URL", url), patch.object(settings, "OPENAI_API_KEY", "test"):
                return str(AIService()._providers[0].client.base_url)

    def test_empty_uses_openai(self):
        self.assertEqual(self.provider_url(""), "https://api.openai.com/v1/")

    def test_custom_url(self):
        self.assertEqual(self.provider_url("https://ai.example.com/v1"), "https://ai.example.com/v1/")
