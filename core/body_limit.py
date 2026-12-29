from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

TOO_LARGE = "요청 크기가 허용 범위를 넘었습니다"


class BodySizeLimitMiddleware:
    """요청 본문 크기를 제한한다. 파일 업로드(multipart) 외의 요청은 1MB까지만 받는다."""

    DEFAULT_MAX_BYTES = 1024 * 1024

    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        self.app = app
        self.max_upload_bytes = max_upload_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        is_upload = headers.get("content-type", "").lower().startswith("multipart/form-data")
        limit = self.max_upload_bytes if is_upload else self.DEFAULT_MAX_BYTES

        content_length = headers.get("content-length", "")
        if content_length.isdecimal() and int(content_length) > limit:
            await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)
            return

        # Content-Length 없이 나눠 보내는 요청은 실제로 받은 크기로 확인한다.
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        await self.app(scope, limited_receive, send)
