import logging
from io import BytesIO
from typing import Any

from elevenlabs.client import ElevenLabs


logger = logging.getLogger(__name__)


class ElevenLabsService:
    def __init__(self, api_key: str, base_url: str = "https://api.elevenlabs.io"):
        self.client = ElevenLabs(api_key=api_key, base_url=base_url)

    def create_voice_clone(self, name: str, file_bytes_list: list[bytes], description: str | None = None) -> str:
        files = [BytesIO(b) for b in file_bytes_list]
        extra = {} if description is None else {"description": description}
        try:
            voice = self.client.voices.ivc.create(
                name=name,
                files=files,
                **extra,
            )
        except Exception as e:
            # 구독/권한 문제(예: can_not_use_instant_voice_cloning)도 여기로 들어옴
            logger.error("ElevenLabs ivc.create failed: %s status=%s", type(e).__name__, getattr(e, "status_code", None))
            raise RuntimeError("음성 클론 모델 생성에 실패했습니다") from e

        return voice.voice_id

    def auth_check(self) -> dict[str, Any]:
        """
        ElevenLabs API Key 인증이 유효한지 간단히 확인:
        - voices 목록을 조회해보고 성공/실패를 반환
        """
        try:
            voices = self.client.voices.get_all()
            # SDK 반환 타입이 리스트/객체 모두 가능하므로 안전하게 처리
            count = None
            if isinstance(voices, list):
                count = len(voices)
            else:
                # 일부 SDK는 voices.voices 형태로 감싸서 반환
                inner = getattr(voices, "voices", None)
                if isinstance(inner, list):
                    count = len(inner)

            return {
                "ok": True,
                "voicesCount": count,
            }
        except Exception as e:
            return {
                "ok": False,
                "error": type(e).__name__,
            }
