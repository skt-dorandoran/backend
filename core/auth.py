import hashlib
import hmac
import secrets
import time

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPBearer
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from core.rate_limit import RateLimiter
from core.settings import is_local, settings

ALGORITHM = "HS256"
TOKEN_TTL_SECONDS = 90 * 24 * 60 * 60
MIN_SECRET_BYTES = 32
MIN_ACCESS_CODE_LENGTH = 12

REGISTER_PATH = "/api/v1/auth/register"
CLONE_PATH = "/api/v1/voice/clone"

# 인증 없이 열어 둘 경로. 여기에 없는 경로는 새로 추가한 라우트까지 모두 토큰이 필요하다.
PUBLIC_PATHS = frozenset({
    "/",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/openapi.json",
    REGISTER_PATH,
})


def _access_codes() -> list[str]:
    return [c.strip() for c in settings.AUTH_ACCESS_CODES.get_secret_value().split(",") if c.strip()]


def check_auth_settings() -> None:
    """인증 설정이 잘못되면 서버를 띄우지 않는다. 메시지에 설정값을 담지 않는다."""
    if not settings.AUTH_ENABLED:
        if not is_local():
            raise RuntimeError("AUTH_ENABLED=false는 로컬 개발(ENV=local)에서만 쓸 수 있습니다")
        return

    if len(settings.AUTH_SECRET.get_secret_value().encode()) < MIN_SECRET_BYTES:
        raise RuntimeError(
            f"AUTH_SECRET이 없거나 {MIN_SECRET_BYTES}바이트보다 짧습니다. README의 '인증' 항목을 참고해 설정하세요"
        )
    codes = _access_codes()
    if not codes:
        raise RuntimeError("AUTH_ACCESS_CODES가 비어 있습니다. README의 '인증' 항목을 참고해 설정하세요")
    if any(len(code) < MIN_ACCESS_CODE_LENGTH for code in codes):
        raise RuntimeError(f"AUTH_ACCESS_CODES의 접속 코드는 각각 {MIN_ACCESS_CODE_LENGTH}자 이상이어야 합니다")


check_auth_settings()

# 인증을 끈 로컬 환경에서는 비밀 값이 없어도 등록 API가 동작하도록 임시 값을 쓴다.
_secret = settings.AUTH_SECRET.get_secret_value() or secrets.token_hex(MIN_SECRET_BYTES)
_code_hashes = [hashlib.sha256(code.encode()).digest() for code in _access_codes()]


def is_valid_access_code(code: str) -> bool:
    if not settings.AUTH_ENABLED:
        return True
    digest = hashlib.sha256(code.strip().encode()).digest()
    # 어느 코드와 얼마나 비슷한지 응답 시간으로 드러나지 않도록 전부 비교한다.
    matched = False
    for expected in _code_hashes:
        matched |= hmac.compare_digest(digest, expected)
    return matched


def new_device_id() -> str:
    return secrets.token_hex(16)


def create_access_token(device_id: str) -> str:
    now = int(time.time())
    payload = {"sub": device_id, "iat": now, "exp": now + TOKEN_TTL_SECONDS}
    return jwt.encode(payload, _secret, algorithm=ALGORITHM)


def verify_access_token(token: str) -> str | None:
    """유효한 토큰이면 기기 ID(sub)를, 아니면 None을 반환한다."""
    try:
        # options는 호출할 때마다 새로 만든다. (PyJWT가 넘겨받은 dict를 수정하는 문제: GHSA-gvp8-978c-rx2q)
        payload = jwt.decode(token, _secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError:
        return None
    return payload["sub"] or None


def get_device_id(request: Request) -> str | None:
    """AuthMiddleware가 확인한 기기 ID. 인증을 끈 로컬 환경에서는 None이다."""
    return getattr(request.state, "device_id", None)


# 실제 검사는 AuthMiddleware가 한다. 이 의존성은 /docs에 토큰 입력란을 표시하는 용도다.
docs_auth = [Depends(HTTPBearer(auto_error=False, bearerFormat="JWT", description="등록 API로 받은 accessToken"))]


class AuthMiddleware:
    """공개 경로를 뺀 모든 HTTP와 WebSocket 요청의 토큰과 기기별 호출 횟수를 확인한다."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        # 앱은 사용자가 버튼을 누를 때만 API를 부르고, 통화를 시작할 때 WebSocket을 2개 연다.
        self.request_limiter = RateLimiter(120, 60)
        self.websocket_limiter = RateLimiter(30, 60)
        # 음성 클론은 비용이 크고 만들 수 있는 개수가 정해져 있어 따로 제한한다.
        self.clone_limiter = RateLimiter(20, 60 * 60)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or not settings.AUTH_ENABLED or scope["path"] in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return

        scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
        device_id = verify_access_token(token.strip()) if scheme.lower() == "bearer" else None
        # WebSocket이면 연결을 수락하지 않고 같은 HTTP 응답으로 거부한다.
        if device_id is None:
            response = JSONResponse(
                {"detail": "인증이 필요합니다"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
            await response(scope, receive, send)
            return

        if scope["type"] == "websocket":
            limiter = self.websocket_limiter
        elif scope["path"] == CLONE_PATH:
            limiter = self.clone_limiter
        else:
            limiter = self.request_limiter
        retry_after = limiter.hit(device_id)
        if retry_after:
            response = JSONResponse(
                {"detail": "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요"},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
            await response(scope, receive, send)
            return

        scope.setdefault("state", {})["device_id"] = device_id
        await self.app(scope, receive, send)
