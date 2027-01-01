"""Swagger(OpenAPI)에 들어가는 설명. 실제 요청 처리에는 관여하지 않는다."""

from typing import Any

from fastapi import FastAPI

from schemas.error_schema import AIErrorResponse, ErrorResponse

WEBSOCKET_DOC_URL = "https://github.com/skt-dorandoran/backend/blob/develop/docs/websocket.md"

DESCRIPTION = """
### 인증

1. `POST /api/v1/auth/register`에 운영자에게 받은 접속 코드를 보내 토큰을 받습니다.
2. 오른쪽 위 **Authorize**에 `accessToken` 값을 넣으면 이 화면에서 보내는 요청에 토큰이 붙습니다.

자물쇠가 없는 API는 토큰 없이 호출할 수 있습니다. 로컬에서 `AUTH_ENABLED=false`로 띄운 서버는 토큰을 확인하지 않습니다.

### 오류

오류 본문은 `{"detail": "설명"}`입니다. 요청 형식이 틀린 422는 `detail`이 목록이고, 외부 AI를 쓸 수 없는 503에는 `code`가 더 있으며, 음성 모델 삭제를 ElevenLabs가 거부한 502는 객체입니다.
"""

TAGS = [
    {"name": "system", "description": "서버 상태 확인"},
    {"name": "auth", "description": "접속 코드 등록과 토큰 갱신"},
    {
        "name": "speech",
        "description": (
            "음성 인식. 통화 중 실시간 인식은 WebSocket `/api/v1/speech/transcribe/ws`를 씁니다. "
            "OpenAPI로 표현할 수 없어 아래 목록에는 나오지 않으며, 연결 방법과 메시지 형식은 외부 문서에 있습니다."
        ),
        "externalDocs": {"description": "실시간 음성 인식 WebSocket 문서", "url": WEBSOCKET_DOC_URL},
    },
    {"name": "call", "description": "통화 연결에 쓰는 STUN, TURN 서버"},
    {"name": "ai", "description": "답변 추천, 발화 교정, 음성 합성"},
    {"name": "voice", "description": "음성 클론 생성과 삭제. 음성 모델은 만든 기기만 쓰고 지울 수 있습니다."},
]

LICENSE = {"name": "GPL-3.0", "url": "https://www.gnu.org/licenses/gpl-3.0.html"}

# 토큰이 필요 없는 API임을 명시한다.
NO_AUTH: dict[str, Any] = {"security": []}

_RETRY_AFTER = {"Retry-After": {"description": "다시 시도할 때까지 기다릴 시간 (초)", "schema": {"type": "integer"}}}
_WWW_AUTHENTICATE = {"WWW-Authenticate": {"description": "`Bearer`", "schema": {"type": "string"}}}

BODY_UNREADABLE = "본문을 읽을 수 없음"
TOO_LARGE = "요청 본문이 1MB를 넘음"
UPLOAD_TOO_LARGE = "요청 전체 크기가 `MAX_UPLOAD_MB`(기본 50MB)를 넘음"


def error(description: str, example: Any = None, model: Any = ErrorResponse, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"model": model, "description": description, **extra}
    if example is not None:
        result["content"] = {"application/json": {"example": {"detail": example}}}
    return result


def rate_limited(limit: str) -> dict[str, Any]:
    return error(f"호출 횟수 초과 ({limit})", "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요", headers=_RETRY_AFTER)


def ai_unavailable() -> dict[str, Any]:
    result = error("외부 AI 서비스를 쓸 수 없음. 이유는 `code`로 구분", model=AIErrorResponse, headers=_RETRY_AFTER)
    example = {"detail": "AI 사용량을 모두 썼습니다", "code": "ai_quota_exceeded"}
    result["content"] = {"application/json": {"example": example}}
    return result


def auth_errors(limit: str = "기기마다 1분에 120회") -> dict[int | str, dict[str, Any]]:
    """토큰이 필요한 API에서 공통으로 나는 오류"""
    return {
        401: error("토큰이 없거나 유효하지 않음", "인증이 필요합니다", headers=_WWW_AUTHENTICATE),
        429: rate_limited(limit),
    }


def install_openapi(app: FastAPI) -> None:
    """FastAPI가 만든 스펙에서 실제와 다른 부분만 바로잡는다."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = generate()
            for path in schema["paths"].values():
                for operation in path.values():
                    responses = operation["responses"] = dict(sorted(operation["responses"].items()))
                    if "422" not in responses:
                        continue
                    # 문자열 경로 변수만 받는 API는 검증에 실패할 일이 없는데도 422가 자동으로 붙는다.
                    params = operation.get("parameters", [])
                    if "requestBody" not in operation and all(p["schema"] == {"type": "string"} | {
                        k: v for k, v in p["schema"].items() if k in ("title", "description", "examples")
                    } for p in params):
                        del responses["422"]
                    else:
                        responses["422"]["description"] = "요청 형식이 올바르지 않음 (빠진 필드, 잘못된 타입이나 값)"
        return app.openapi_schema

    app.openapi = openapi
