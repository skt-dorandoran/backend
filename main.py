from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core import api_docs
from core.auth import AuthMiddleware, docs_auth
from core.body_limit import BodySizeLimitMiddleware
from core.settings import settings
from routers import auth_router, stt_router, voice_router, ai_router, crisis_router, call_router

app = FastAPI(
    title="T.mate API",
    summary="청각장애인을 위한 AI 통화 앱 T.mate의 백엔드",
    description=api_docs.DESCRIPTION,
    version="1.0.0",
    license_info=api_docs.LICENSE,
    openapi_tags=api_docs.TAGS,
    # 문서를 끄면 openapi.json도 만들지 않으므로 세 주소가 모두 404가 된다.
    openapi_url="/openapi.json" if settings.docs_enabled else None,
)
api_docs.install_openapi(app)

# 라우터 여기에 추가
# app.include_router(xxx_router.router)
# 인증은 AuthMiddleware가 모든 경로에 적용하므로 라우터마다 따로 추가하지 않아도 된다.
app.include_router(auth_router.router)
app.include_router(stt_router.router)
app.include_router(voice_router.router, dependencies=docs_auth)
app.include_router(ai_router.router, dependencies=docs_auth)
app.include_router(crisis_router.router, dependencies=docs_auth)
app.include_router(call_router.router, dependencies=docs_auth)

# 설정값 출력 (디버깅용)
# print(settings.ENV)

app.add_middleware(BodySizeLimitMiddleware, max_upload_bytes=settings.MAX_UPLOAD_MB * 1024 * 1024)
# 나중에 추가한 미들웨어가 먼저 실행된다. 본문을 받기 전에 인증부터 확인한다.
app.add_middleware(AuthMiddleware)

# 앱(Android)은 CORS 대상이 아니다. 웹 클라이언트가 필요하면 CORS_ALLOW_ORIGINS에 출처를 추가한다.
if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

@app.get(
    "/",
    tags=["system"],
    summary="서버 동작 확인",
    description="서버가 떠 있으면 고정된 문구를 반환합니다. 외부 서비스의 상태는 확인하지 않습니다.",
    operation_id="getHealth",
    response_model=str,
    response_description="서버가 동작 중",
    openapi_extra=api_docs.NO_AUTH,
)
def main():
    return "Goodbye Everyone, Hello SKT FLY AI!"


# ==============================
# Local Test APIs
# ==============================

# 테스트용 정적 파일 제공: 기존 @app.get("/") 대체
# from fastapi.responses import FileResponse

# @app.get("/")
# async def get_test_page():
#     return FileResponse("tools/index.html")

# @app.get("/")
# async def get_test_page():
#     return FileResponse("tools/index-2.html")