"""
OpenAI 모델 시험: 서버와 같은 코드로 세 기능을 소수만 실제 호출한다. (요금 발생)

사용법: python tools/test_openai_model.py [--model 모델] [--count 2]
키는 환경변수나 .env의 OPENAI_API_KEY에서만 읽고 출력하지 않는다.
"""

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# .env의 빈 값이 환경변수를 덮어쓰므로 설정을 불러오기 전에 보관한다.
EXPORTED_KEY = os.getenv("OPENAI_API_KEY", "")

from core.settings import settings
from schemas.ai_schema import (
    ConversationMessage,
    CorrectSpeechRequest,
    GenerateResponseRequest,
    GenerateResponseResponse,
)
from services.ai_service import AIService

HISTORY = [
    ConversationMessage(role="other", text="안녕하세요, 도란치과입니다."),
    ConversationMessage(role="user", text="안녕하세요, 예약하려고 전화드렸어요."),
]
GENERATE = GenerateResponseRequest(
    callId="model-test", userSpeech="네, 언제로 예약해 드릴까요?", conversationHistory=HISTORY
)
CORRECT = CorrectSpeechRequest(
    callId="model-test", rawText="내이 오우 두시에 가고 시어요", conversationHistory=HISTORY
)


def record_usage(service: AIService) -> dict:
    """서비스가 보내는 요청은 그대로 두고 토큰 사용량만 따로 모은다."""
    last: dict = {}
    completions = service._providers[0].client.chat.completions
    create = completions.create

    async def wrapped(**kwargs):
        last.clear()
        if not kwargs.get("stream"):
            result = await create(**kwargs)
            last["usage"] = result.usage
            return result

        stream = await create(**kwargs, stream_options={"include_usage": True})

        class Recorded:
            close = stream.close

            async def __aiter__(self):
                async for chunk in stream:
                    if chunk.usage:
                        last["usage"] = chunk.usage
                    yield chunk

        return Recorded()

    completions.create = wrapped
    return last


def check_responses(result: GenerateResponseResponse) -> str:
    if len(result.responses) != 2 or not all(r.text.strip() for r in result.responses):
        raise ValueError(f"답변 2개가 필요하지만 {len(result.responses)}개를 받음")
    return " / ".join(r.text for r in result.responses)


async def generate(service: AIService) -> tuple[str, float | None]:
    return check_responses(await service.generate_response(GENERATE)), None


async def generate_stream(service: AIService) -> tuple[str, float | None]:
    start = time.perf_counter()
    body = b""
    first = None
    async for chunk in service.generate_response_stream(GENERATE):
        # 첫 조각은 서버가 만든 머리말이므로 두 번째 조각이 모델의 첫 출력이다.
        if body and first is None:
            first = time.perf_counter() - start
        body += chunk
    return check_responses(GenerateResponseResponse.model_validate_json(body)), first


async def correct(service: AIService) -> tuple[str, float | None]:
    result = await service.correct_speech(CORRECT)
    if not result.correctedText.strip():
        raise ValueError("교정 결과가 비어 있음")
    return f"{result.correctedText} (신뢰도 {result.confidence})", None


async def main() -> int:
    parser = argparse.ArgumentParser(description="OpenAI 모델 시험 (요금 발생)")
    parser.add_argument("--model", default=settings.OPENAI_MODEL)
    parser.add_argument("--count", type=int, default=2, choices=range(1, 6), help="기능별 호출 횟수")
    args = parser.parse_args()

    settings.OPENAI_MODEL = args.model
    settings.OPENAI_API_KEY = settings.OPENAI_API_KEY or EXPORTED_KEY
    if not settings.OPENAI_API_KEY:
        print("OPENAI_API_KEY가 없습니다. 환경변수나 .env에 넣어 주세요.")
        return 1

    settings.OPENAI_FALLBACK_API_KEY = ""  # 시험하려는 서비스만 부른다.
    service = AIService()
    last = record_usage(service)
    failed = 0
    print(f"모델: {args.model}")

    for name, call in (("답변 추천", generate), ("답변 추천 스트리밍", generate_stream), ("발화 교정", correct)):
        print(f"\n[{name}]")
        for i in range(1, args.count + 1):
            start = time.perf_counter()
            try:
                text, first = await call(service)
            except Exception as e:
                failed += 1
                # 오류 메시지에는 키 일부가 섞일 수 있어 종류와 코드만 출력한다.
                info = {k: getattr(e, k, None) for k in ("status_code", "code", "param")}
                reason = str(e) if type(e) is ValueError else {k: v for k, v in info.items() if v}
                print(f"  {i}. 실패 {type(e).__name__} {reason or ''}")
                continue

            elapsed = time.perf_counter() - start
            latency = f"{elapsed:.2f}초" + (f" (첫 출력 {first:.2f}초)" if first else "")
            usage = last.get("usage")
            tokens = "토큰 정보 없음"
            if usage:
                details = usage.completion_tokens_details
                reasoning = (details.reasoning_tokens if details else None) or 0
                tokens = f"입력 {usage.prompt_tokens}, 출력 {usage.completion_tokens} (추론 {reasoning})"
            print(f"  {i}. 성공 {latency} | {tokens}\n     {text}")

    print(f"\n결과: {'모두 성공' if not failed else f'{failed}회 실패'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
