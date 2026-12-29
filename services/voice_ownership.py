import logging
from collections import OrderedDict

import httpx
from fastapi import HTTPException

from core.settings import settings
from services.tts_service import is_valid_voice_id

logger = logging.getLogger(__name__)

OWNER_PREFIX = "tmate-owner:"


class VoiceNotFoundError(Exception):
    pass


class VoiceLookupError(Exception):
    pass


class VoiceOwnership:
    """음성 모델을 만든 기기만 쓰고 지울 수 있게 한다.

    DB가 없으므로 소유자는 ElevenLabs 음성의 description에 저장한다.
    (labels는 공식 문서에서 language, accent, gender, age 키만 안내해 쓰지 않는다)
    """

    MAX_CACHED = 10_000

    def __init__(self, api_key: str, base_url: str) -> None:
        self.api_key = api_key
        self.base_url = base_url
        # 소유자는 만든 뒤 바뀌지 않으므로 한 번 확인하면 다시 조회하지 않는다.
        self._owners: OrderedDict[str, str] = OrderedDict()

    @staticmethod
    def description_for(device_id: str) -> str:
        return OWNER_PREFIX + device_id

    def remember(self, voice_id: str, device_id: str) -> None:
        self._owners[voice_id] = device_id
        self._owners.move_to_end(voice_id)
        while len(self._owners) > self.MAX_CACHED:
            self._owners.popitem(last=False)

    def forget(self, voice_id: str) -> None:
        self._owners.pop(voice_id, None)

    async def require_owner(self, voice_id: str, device_id: str | None) -> None:
        """소유자가 아니거나 소유자 정보가 없으면 403. 인증을 끈 로컬 환경(None)에서는 확인하지 않는다."""
        if device_id is None:
            return
        if not is_valid_voice_id(voice_id):
            raise HTTPException(status_code=400, detail="voiceId 형식이 올바르지 않습니다")

        owner = self._owners.get(voice_id)
        if owner is None:
            owner = await self._fetch_owner(voice_id)
        if owner:
            self.remember(voice_id, owner)
        if owner != device_id:
            raise HTTPException(status_code=403, detail="이 음성 모델을 사용할 권한이 없습니다")

    async def _fetch_owner(self, voice_id: str) -> str | None:
        if not self.api_key:
            logger.error("ELEVENLABS_API_KEY is empty")
            raise VoiceLookupError
        try:
            async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
                resp = await client.get(
                    f"{self.base_url}/v1/voices/{voice_id}", headers={"xi-api-key": self.api_key}
                )
            if resp.status_code == 404 or (resp.status_code == 400 and "voice_not_found" in resp.text):
                raise VoiceNotFoundError
            resp.raise_for_status()
            description = resp.json().get("description") or ""
        except (httpx.HTTPError, ValueError, AttributeError) as e:
            status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
            logger.error("ElevenLabs get voice failed: %s status=%s", type(e).__name__, status)
            raise VoiceLookupError from None

        if not description.startswith(OWNER_PREFIX):
            return None
        return description.removeprefix(OWNER_PREFIX).strip() or None


voice_ownership = VoiceOwnership(
    api_key=settings.ELEVENLABS_API_KEY,
    base_url=settings.ELEVENLABS_BASE_URL,
)
