"""API 문서가 실제 동작과 같은지 확인한다. 외부 API는 부르지 않는다."""

import unittest
from unittest.mock import patch

# test_auth가 테스트용 환경변수를 지정하고 앱을 불러온다.
from test_auth import CODE, app, bearer, signed
from fastapi.testclient import TestClient

from core import api_docs, auth
from core.settings import Settings
from routers import auth_router
from schemas.error_schema import AIErrorResponse, ErrorResponse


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
        self.assertEqual(list(ops["generateResponse"]["responses"]["200"]["content"]), ["application/json"])

    def test_errors_match_documents(self):
        auth_router.register_ip_limiter._buckets.clear()
        auth_router.register_total_limiter._buckets.clear()
        app.middleware_stack = None
        client = TestClient(app)
        me = bearer(signed(sub="mine"))
        register, correct = auth.REGISTER_PATH, "/api/v1/ai/correct-speech"
        broken = {"content": b"\xff{", "headers": me | {"content-type": "application/json"}}
        big = {"content": b" " * (1024 * 1024 + 1), "headers": me | {"content-type": "application/json"}}
        documented = app.openapi()["paths"]

        def check(status, method, url, model=ErrorResponse, **kwargs):
            with self.subTest(url=url, status=status):
                res = client.request(method, url, **kwargs)
                self.assertEqual(res.status_code, status)
                spec = documented[url][method]["responses"][str(status)]
                self.assertIn(res.headers["content-type"], spec["content"])
                for header in spec.get("headers", {}):
                    self.assertIn(header, res.headers)
                if model:
                    model.model_validate(res.json(), extra="forbid")
                else:
                    self.assertIsInstance(res.json()["detail"], list)

        check(401, "post", register, json={"accessCode": "wrong"})
        check(422, "post", register, None, json={})
        for path in (register, correct):
            check(400, "post", path, **broken)
            check(413, "post", path, **big)
        check(401, "post", correct, json={})
        check(422, "post", correct, None, json={}, headers=me)
        check(503, "post", correct, AIErrorResponse, json={"callId": "c", "rawText": "r"}, headers=me)
        with patch("core.auth.RateLimiter.hit", return_value=3):
            check(429, "post", correct, json={}, headers=me)
            check(429, "post", register, json={"accessCode": CODE})

    def test_docs_switch(self):
        for local, value, expected in ((True, None, True), (False, None, False), (True, False, False), (False, True, True)):
            with self.subTest(local=local, value=value), patch("core.settings.is_local", return_value=local):
                self.assertEqual(Settings(API_DOCS_ENABLED=value).docs_enabled, expected)


if __name__ == "__main__":
    unittest.main()
