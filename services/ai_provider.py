"""외부 AI(OpenAI 호환 서비스) 호출. 오류를 구분하고, 사용량을 다 썼을 때는 호출을 잠시 멈춘다."""

import asyncio
import logging
import math
import re
import time
from collections.abc import AsyncIterator
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from typing import Any

from openai import APIStatusError, AsyncOpenAI, OpenAIError

logger = logging.getLogger(__name__)

# 앱은 교정을 15초, 추천을 20초까지 기다린다. 두 번 시도해도 그 안에 끝나야 한다.
ATTEMPT_SECONDS = 6.0
MAX_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 0.5
# 이보다 오래 기다리라고 하면 다시 시도하지 않고 바로 실패로 응답한다.
MAX_RETRY_WAIT_SECONDS = 1.0

# Retry-After가 없을 때 호출을 멈추는 시간
PAUSE_SECONDS = 600.0
# 다시 확인했지만 시간 초과 등으로 회복을 알 수 없을 때
RECHECK_SECONDS = 60.0
MAX_PAUSE_SECONDS = 24 * 60 * 60.0
# 멈추지 않은 오류에서 앱에 알려 줄 재시도 간격
DEFAULT_RETRY_AFTER = 10

QUOTA = "quota"
KEY = "key"
RATE_LIMIT = "rate_limit"
UNAVAILABLE = "unavailable"

CODES = {
    QUOTA: "ai_quota_exceeded",
    KEY: "ai_unavailable",
    RATE_LIMIT: "ai_rate_limited",
    UNAVAILABLE: "ai_unavailable",
}


class AIError(Exception):
    def __init__(self, reason: str, retry_after: float | None = None, status: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.retry_after = retry_after

    @property
    def code(self) -> str:
        return CODES[self.reason]

    @property
    def retry_after_seconds(self) -> int:
        return max(1, math.ceil(self.retry_after)) if self.retry_after is not None else DEFAULT_RETRY_AFTER


def _retry_after(error: APIStatusError) -> float | None:
    value = error.response.headers.get("retry-after", "").strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, TypeError):
            return None
    return min(seconds, MAX_PAUSE_SECONDS) if math.isfinite(seconds) and seconds > 0 else None


def classify(error: Exception) -> AIError:
    """외부 오류의 본문은 구분에만 쓰고 남기지 않는다.

    NVIDIA는 크레딧이 떨어지면 402, 키를 거부하면 403을 준다. OpenAI는 사용량을 다 쓰면 429와
    insufficient_quota, 키를 거부하면 401을 준다.
    """
    if not isinstance(error, APIStatusError):
        return AIError(UNAVAILABLE)
    status = error.status_code
    wait = _retry_after(error)
    used_up = error.code != "rate_limit_exceeded" and bool(
        re.search(r"credit|quota", f"{error.code} {error.type} {error.body}", re.IGNORECASE)
    )
    if status == 402 or (status in (403, 429) and used_up):
        return AIError(QUOTA, wait, status)
    if status in (401, 403):
        return AIError(KEY, wait, status)
    if status == 429:
        return AIError(RATE_LIMIT, wait, status)
    return AIError(UNAVAILABLE, wait, status)


class AIProvider:
    """외부 서비스 하나. 이벤트 루프 하나에서만 쓰므로 await가 없는 구간은 서로 겹치지 않는다."""

    def __init__(self, name: str, *, api_key: str, base_url: str, model: str, attempts: int = MAX_ATTEMPTS) -> None:
        self.name = name
        self.model = model
        self.attempts = attempts
        # 재시도는 오류를 구분한 뒤 여기서 직접 한다.
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url, max_retries=0, timeout=ATTEMPT_SECONDS)
        self._paused: str | None = None
        self._paused_until = 0.0
        self._probing = False

    async def complete(self, **kwargs: Any) -> str:
        """완성된 글을 한 번에 받는다."""

        async def call() -> str:
            result = await self.client.chat.completions.create(model=self.model, **kwargs)
            return _not_empty(result.choices[0].message.content if result.choices else None)

        return await self._run(call)

    async def stream(self, **kwargs: Any) -> AsyncIterator[str]:
        """첫 글자를 받은 뒤 반환하므로, 시작하지 못한 실패는 여기서 AIError로 알 수 있다."""

        async def call() -> tuple[Any, AsyncIterator[str], str]:
            source = await self.client.chat.completions.create(model=self.model, stream=True, **kwargs)
            texts = _texts(source)
            try:
                return source, texts, _not_empty(await anext(texts, None))
            except BaseException:
                await source.close()
                raise

        source, texts, first = await self._run(call)

        async def body() -> AsyncIterator[str]:
            try:
                yield first
                async for text in texts:
                    yield text
            except Exception as e:
                # 이미 보내던 응답이라 연결만 끊는다. 서버 기록에 외부 오류의 본문이 남지 않게 한다.
                logger.warning("AI 응답이 중간에 끊김 (%s): %s", self.name, type(e).__name__)
                raise AIError(UNAVAILABLE) from None
            finally:
                await source.close()

        return body()

    async def _run(self, call: Any) -> Any:
        with self._gate() as probing:
            attempts = 1 if probing else self.attempts
            for attempt in range(1, attempts + 1):
                try:
                    async with asyncio.timeout(ATTEMPT_SECONDS):
                        return await call()
                except Exception as e:
                    error, kind = classify(e), type(e).__name__
                wait = error.retry_after if error.retry_after is not None else RETRY_DELAY_SECONDS
                if error.reason in (QUOTA, KEY) or attempt == attempts or wait > MAX_RETRY_WAIT_SECONDS:
                    logger.warning(
                        "AI 호출 실패 (%s): %s %s status=%s attempts=%d",
                        self.name, error.reason, kind, error.status, attempt,
                    )
                    raise error
                await asyncio.sleep(wait)

    @contextmanager
    def _gate(self):
        """멈춘 동안에는 바로 실패한다. 시간이 지나면 요청 하나만 보내 회복했는지 확인한다."""
        probing = self._paused is not None
        if probing:
            remaining = self._paused_until - time.monotonic()
            if remaining > 0 or self._probing:
                raise AIError(self._paused, max(remaining, 1.0))
            self._probing = True
        try:
            yield probing
        except AIError as error:
            self._on_error(error, probing)
            raise
        else:
            # 멈추기 전에 보낸 요청이 늦게 성공한 것은 회복으로 보지 않는다.
            if probing:
                logger.warning("AI 호출 재개 (%s)", self.name)
                self._paused = None
        finally:
            if probing:
                self._probing = False

    def _on_error(self, error: AIError, probing: bool) -> None:
        if error.reason in (QUOTA, KEY):
            if self._paused != error.reason:
                logger.error(
                    "AI %s (%s): status=%s. 외부 호출을 멈춥니다. 서비스의 사용량과 키를 확인하세요.",
                    "사용량 소진" if error.reason == QUOTA else "키 거부", self.name, error.status,
                )
            self._pause(error.reason, error.retry_after or PAUSE_SECONDS)
        elif self._paused in (QUOTA, KEY):
            if probing:
                self._pause(self._paused, error.retry_after or RECHECK_SECONDS)
        elif error.reason == RATE_LIMIT and error.retry_after is not None:
            self._pause(RATE_LIMIT, error.retry_after)
        elif probing:
            self._paused = None
        # 앱에는 실제로 멈춘 시간을 알려 준다.
        if self._paused == error.reason:
            error.retry_after = self._paused_until - time.monotonic()

    def _pause(self, reason: str, seconds: float) -> None:
        self._paused = reason
        self._paused_until = time.monotonic() + seconds


def _not_empty(text: str | None) -> str:
    if not text:
        raise OpenAIError("empty response")
    return text


async def _texts(source: Any) -> AsyncIterator[str]:
    async for chunk in source:
        if chunk.choices and chunk.choices[0].delta.content:
            yield chunk.choices[0].delta.content
