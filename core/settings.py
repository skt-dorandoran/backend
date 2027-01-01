import os
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path

def is_local() -> bool:
    """로컬 환경인지 확인"""
    # 1. CI 환경이면 무조건 로컬 아님
    if os.getenv("CI"):
        return False
    # 2. ENV 변수 확인 (없으면 로컬로 간주)
    env = os.getenv("ENV", "").lower()
    return env in ("", "local")

# 로컬일 때만 .env 로드
if is_local():
    from dotenv import load_dotenv
    # print("🔧 로컬 환경 감지: .env 파일을 로드합니다.")
    load_dotenv(dotenv_path=".env", override=True)
else:
    # print("☁️  프로덕션 환경 감지: 환경변수를 사용합니다.")
    pass

class Settings(BaseSettings):
    # ENV의 기본값을 동적으로 설정
    ENV: str = os.getenv("ENV") or "local"
    
    # Deepgram 설정
    DEEPGRAM_API_KEY: str = ""
    DEEPGRAM_MODEL: str = "nova-3"
    DEEPGRAM_LANGUAGE: str = "ko"
    DEEPGRAM_ENDPOINTING_MS: int = 300

    # OpenAI 설정
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-6-luna"
    # OpenAI와 호환되는 다른 서비스를 쓸 때만 바꾼다.
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    # 위 서비스가 실패할 때 쓸 예비 서비스. 키와 모델을 모두 넣어야 켜지며, 대화 글이 이 서비스로도 전송된다.
    OPENAI_FALLBACK_API_KEY: str = ""
    OPENAI_FALLBACK_MODEL: str = ""
    OPENAI_FALLBACK_BASE_URL: str = "https://api.openai.com/v1"

    # ElevenLabs 설정
    ELEVENLABS_API_KEY: str = ""
    ELEVENLABS_TTS_MODEL_ID: str = "eleven_multilingual_v2"
    ELEVENLABS_BASE_URL: str = "https://api.elevenlabs.io"

    # 다른 출처의 웹페이지에서 API를 부를 때만 필요 (쉼표로 구분, 비우면 허용 안 함)
    CORS_ALLOW_ORIGINS: str = ""

    # X-Forwarded-For를 믿을 프록시의 호스트 이름 (비우면 믿지 않음)
    TRUSTED_PROXY_HOST: str = ""

    # 업로드 요청 하나의 최대 크기 (MB)
    MAX_UPLOAD_MB: int = 50

    # 파일 업로드 디렉토리
    UPLOAD_DIR: Path = Path("uploads/voice_samples")

    # API 문서 화면(/docs, /redoc, /openapi.json). 비우면 로컬에서만 켠다.
    API_DOCS_ENABLED: bool | None = None

    # API 인증 (core/auth.py에서 값을 검사한다)
    AUTH_ENABLED: bool = True
    AUTH_SECRET: SecretStr = SecretStr("")
    # 앱에 입력할 접속 코드 (쉼표로 구분)
    AUTH_ACCESS_CODES: SecretStr = SecretStr("")

    # 통화 중계(TURN) 서버의 주소와 비밀 값. 비우면 앱에 ICE 서버를 알려 주지 않는다.
    TURN_HOST: str = ""
    TURN_SECRET: SecretStr = SecretStr("")

    model_config = SettingsConfigDict(
        env_file=".env" if is_local() else None,
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # 빈 값은 미설정으로 보고 기본값 사용
        extra="ignore",
        hide_input_in_errors=True,  # 설정 오류 메시지에 비밀 값이 찍히지 않게 한다
    )

    @field_validator("ELEVENLABS_BASE_URL")
    @classmethod
    def _normalize_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            return "https://api.elevenlabs.io"
        if not value.startswith(("http://", "https://")):
            value = f"https://{value}"
        return value

    @property
    def docs_enabled(self) -> bool:
        return is_local() if self.API_DOCS_ENABLED is None else self.API_DOCS_ENABLED

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ALLOW_ORIGINS.split(",") if o.strip()]

settings = Settings()

# 디버깅용 출력
# print(f"📍 현재 환경: {settings.ENV}")
# print(f"🔑 DEEPGRAM_API_KEY 설정됨: {bool(settings.DEEPGRAM_API_KEY)}")
# print(f"🔑 OPENAI_API_KEY 설정됨: {bool(settings.OPENAI_API_KEY)}")
# print(f"🔑 ELEVENLABS_API_KEY 설정됨: {bool(settings.ELEVENLABS_API_KEY)}")
