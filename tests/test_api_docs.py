"""API 문서가 실제 동작과 같은지 확인한다. 외부 API는 부르지 않는다."""

import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

# test_auth가 테스트용 환경변수를 지정하고 앱을 불러온다.
from test_auth import CODE, TTS, TTS_BODY, VOICE_ID, WS_PATH, app, bearer, signed
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from core import api_docs, auth
from core.settings import Settings
from routers import auth_router
from schemas import stt_ws_schema
from schemas.error_schema import AIErrorResponse, ErrorResponse, UpstreamErrorResponse
from services import crisis_service, stt_service
from services.voice_ownership import VoiceLookupError, VoiceNotFoundError, voice_ownership

WEBSOCKET_DOC = Path(__file__).resolve().parent.parent / "docs" / "websocket.md"
SERVER_MESSAGE = TypeAdapter(stt_ws_schema.ServerMessage)


def operations():
    for path, item in app.openapi()["paths"].items():
        for method, operation in item.items():
            yield f"{method.upper()} {path}", path, operation


class OpenApiTest(unittest.TestCase):
    def test_operations_are_documented(self):
        ids = []
        tags = {tag["name"] for tag in api_docs.TAGS}
        for name, path, op in operations():
            with self.subTest(name):
                self.assertTrue(op.get("summary") and op.get("description"))
                self.assertRegex(op["operationId"], r"^[a-z][A-Za-z]+$")  # 자동 생성된 ID에는 밑줄이 들어간다
                ids.append(op["operationId"])
                self.assertEqual(len(op["tags"]), 1)
                self.assertLessEqual(set(op["tags"]), tags)
                for status, response in op["responses"].items():
                    self.assertTrue(response["description"], status)
                    for media in response["content"].values():
                        self.assertTrue(media["schema"], status)
                for param in op.get("parameters", []):
                    self.assertTrue(param.get("description"), param["name"])
        self.assertEqual(len(ids), len(set(ids)))

    def test_fields_are_documented(self):
        for name, schema in app.openapi()["components"]["schemas"].items():
            if name in ("ValidationError", "HTTPValidationError"):
                continue
            for field, spec in schema["properties"].items():
                with self.subTest(f"{name}.{field}"):
                    self.assertTrue(spec.get("description") or spec.get("examples") or "$ref" in spec)

    def test_security(self):
        self.assertEqual(app.openapi()["components"]["securitySchemes"]["HTTPBearer"]["scheme"], "bearer")
        for name, path, op in operations():
            with self.subTest(name):
                self.assertEqual(op["security"], [] if path in auth.PUBLIC_PATHS else [{"HTTPBearer": []}])
                protected = path not in auth.PUBLIC_PATHS
                self.assertEqual("401" in op["responses"], protected or path == auth.REGISTER_PATH)

    def test_media_types(self):
        ops = {op["operationId"]: op for _, _, op in operations()}
        self.assertEqual(list(ops["synthesizeSpeech"]["responses"]["200"]["content"]), ["audio/wav"])
        self.assertEqual(list(ops["transcribeFile"]["responses"]["200"]["content"]), ["text/event-stream"])
        self.assertEqual(list(ops["generateResponse"]["responses"]["200"]["content"]), ["application/json"])
        for name in ("transcribeFile", "createVoiceClone"):
            self.assertEqual(list(ops[name]["requestBody"]["content"]), ["multipart/form-data"])

    def test_errors_match_documents(self):
        auth_router.register_ip_limiter._buckets.clear()
        auth_router.register_total_limiter._buckets.clear()
        voice_ownership._owners.clear()
        app.middleware_stack = None
        client = TestClient(app)
        me = bearer(signed(sub="mine"))
        register, delete = auth.REGISTER_PATH, f"/api/v1/voice/{VOICE_ID}"
        clone, correct = auth.CLONE_PATH, "/api/v1/ai/correct-speech"
        broken = {"content": b"\xff{", "headers": me | {"content-type": "application/json"}}
        big = {"content": b" " * (1024 * 1024 + 1), "headers": me | {"content-type": "application/json"}}
        not_audio = {"files": {"modelFile": ("a.txt", b"x", "text/plain")}, "data": {"modelName": "m"}}
        documented = app.openapi()["paths"]

        def check(status, method, url, model=ErrorResponse, **kwargs):
            path = "/api/v1/voice/{voiceId}" if method == "delete" else url
            with self.subTest(url=url, status=status):
                res = client.request(method, url, **kwargs)
                self.assertEqual(res.status_code, status)
                spec = documented[path][method]["responses"][str(status)]
                self.assertIn(res.headers["content-type"], spec["content"])
                for header in spec.get("headers", {}):
                    self.assertIn(header, res.headers)
                if model:
                    model.model_validate(res.json(), extra="forbid")
                else:
                    self.assertIsInstance(res.json()["detail"], list)

        check(401, "post", register, json={"accessCode": "wrong"})
        check(422, "post", register, None, json={})
        for path in (register, correct, TTS):
            check(400, "post", path, **broken)
            check(413, "post", path, **big)
        check(401, "post", correct, json={})
        check(422, "post", correct, None, json={}, headers=me)
        check(503, "post", correct, AIErrorResponse, json={"callId": "c", "rawText": "r"}, headers=me)
        check(400, "post", clone, headers=me, **not_audio)
        check(422, "post", clone, None, headers=me)
        check(400, "delete", "/api/v1/voice/bad", headers=me)
        for error, status in ((VoiceNotFoundError, 404), (VoiceLookupError, 502), (ValueError, 500)):
            with patch.object(voice_ownership, "_fetch_owner", AsyncMock(side_effect=error)):
                check(status, "delete", delete, headers=me)
                check(status, "post", TTS, json=TTS_BODY, headers=me)
        with patch.object(voice_ownership, "_fetch_owner", AsyncMock(return_value=None)):
            check(403, "delete", delete, headers=me)
            check(403, "post", TTS, json=TTS_BODY, headers=me)
        upstream = AsyncMock(return_value=type("R", (), {"status_code": 401}))
        with (
            patch.object(voice_ownership, "_fetch_owner", AsyncMock(return_value="mine")),
            patch("services.voice_service.httpx.AsyncClient.delete", upstream),
        ):
            check(502, "delete", delete, UpstreamErrorResponse, headers=me)
        with patch("core.auth.RateLimiter.hit", return_value=3):
            check(429, "post", correct, json={}, headers=me)
            check(429, "post", register, json={"accessCode": CODE})

    def test_docs_switch(self):
        for local, value, expected in ((True, None, True), (False, None, False), (True, False, False), (False, True, True)):
            with self.subTest(local=local, value=value), patch("core.settings.is_local", return_value=local):
                self.assertEqual(Settings(API_DOCS_ENABLED=value).docs_enabled, expected)


class FakeDeepgram:
    """정해 둔 인식 결과를 차례로 보내고 끝나는 가짜 음성 인식 연결"""

    results: list[tuple[str, bool]] = []
    fail = False

    def __init__(self, *_, **__): ...

    async def connect(self):
        if self.fail:
            raise OSError

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_): ...

    async def send_audio(self, _): ...

    async def recv_events(self):
        for text, final in self.results:
            yield {
                "is_final": final, "speech_final": final, "start": 0, "duration": 0.5,
                "channel": {"alternatives": [{"transcript": text, "confidence": 0.9}]},
            }


class WebSocketDocTest(unittest.TestCase):
    def talk(self, count: int, first: str, results=(), fail=False, key="test") -> list[dict]:
        """첫 메시지를 보내고 서버가 보낸 메시지를 count개 받는다."""
        app.middleware_stack = None
        crisis_service.CrisisService._call_states.clear()
        with (
            patch.object(stt_service, "DeepgramStreamingClient", FakeDeepgram),
            patch.multiple(FakeDeepgram, results=list(results), fail=fail),
            patch.object(stt_service.settings, "DEEPGRAM_API_KEY", key),
            TestClient(app).websocket_connect(WS_PATH, headers=bearer(signed())) as ws,
        ):
            ws.send_text(first)
            return [ws.receive_json() for _ in range(count)]

    def test_messages_match_models(self):
        spoken = [("안녕", False), ("안녕하세요", True), ("다시 말해주세요", True), ("잘 안 들려요", True)]
        start = '{"sampleRate": 16000, "callId": "call_1"}'
        cases = {
            "call": (self.talk(7, start, spoken), ["interim"] + ["final", "comprehension_check"] * 3),
            "bad start": (self.talk(1, "{}"), ["error"]),
            "bad silence": (self.talk(1, '{"sampleRate": 16000, "silenceThreshold": 1}'), ["error"]),
            "no connection": (self.talk(1, start, fail=True), ["error"]),
            "no key": (self.talk(1, start, key=""), ["error"]),
        }
        for name, (messages, types) in cases.items():
            with self.subTest(name):
                self.assertEqual([m["type"] for m in messages], types)
                for message in messages:
                    SERVER_MESSAGE.validate_python(message)
        self.assertTrue(cases["call"][0][-1]["enableAiCorrection"])

    def test_document_matches_models(self):
        text = WEBSOCKET_DOC.read_text(encoding="utf-8")
        blocks = re.findall(r"<!-- (\w+) -->\n```json\n(.+?)\n```\n\n((?:\|.*\n)+)", text)
        names = {
            name for name, value in vars(stt_ws_schema).items()
            if name.endswith("Message") and not name.startswith("_") and isinstance(value, type)
        }
        self.assertEqual({name for name, _, _ in blocks}, names)
        for name, example, table in blocks:
            with self.subTest(name):
                model = getattr(stt_ws_schema, name)
                model.model_validate_json(example, extra="forbid")
                rows = [[cell.strip() for cell in row.split("|")[1:3]] for row in table.splitlines()[2:]]
                fields = {field.strip("`"): required == "O" for field, required in rows}
                self.assertEqual(fields, {k: f.is_required() for k, f in model.model_fields.items()})


if __name__ == "__main__":
    unittest.main()
