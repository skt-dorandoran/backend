from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.auth import AuthMiddleware, docs_auth
from core.body_limit import BodySizeLimitMiddleware
from core.settings import settings
from routers import auth_router, stt_router, voice_router, ai_router, crisis_router

app = FastAPI(
    title="Backend API Server",
    description="API server for handling backend requests",
    version="1.0.0"
)

# 라우터 여기에 추가
# app.include_router(xxx_router.router)
# 인증은 AuthMiddleware가 모든 경로에 적용하므로 라우터마다 따로 추가하지 않아도 된다.
app.include_router(auth_router.router)
app.include_router(stt_router.router)
app.include_router(voice_router.router, dependencies=docs_auth)
app.include_router(ai_router.router, dependencies=docs_auth)
app.include_router(crisis_router.router, dependencies=docs_auth)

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

@app.get("/")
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