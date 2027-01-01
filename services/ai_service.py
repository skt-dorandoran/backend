import json
import logging
import time
from datetime import datetime
from functools import cached_property
from zoneinfo import ZoneInfo
from collections.abc import AsyncIterator
from typing import Any

from core.settings import settings
from schemas.ai_schema import (
    ConversationMessage,
    GenerateResponseRequest,
    GenerateResponseResponse,
    ResponseItem,
    CorrectSpeechRequest,
    CorrectSpeechResponse,
)
from services.ai_provider import UNAVAILABLE, AIError, AIProvider

logger = logging.getLogger(__name__)


SYSTEM_PROMPT = """
당신은 청각 장애인을 위한 실시간 통화 어시스턴트입니다.
상대방의 발화를 분석하고, 사용자가 선택할 수 있는 자연스럽고 다양한 답변 2개를 생성합니다.

# 답변 생성 원칙
- 2개의 답변은 각기 **다른 맥락이나 의도**를 가진 선택지
- 상황에 따라 다양한 관점에서 적절한 응답 제시
- 모든 답변은 동등한 가치를 가지며, 사용자가 상황에 맞게 선택

# 답변 예시
상대방: "무엇을 도와드릴까요?"
→ 답변1: "예약 시간 문의드려요."
→ 답변2: "진료확인서 발급 방법 알려주세요."

# 답변 특징
- 짧고 명확하게 (1-2문장)
- 자연스러운 한국어 구어체
- 각 답변은 서로 다른 요구사항이나 질문 표현
- 상황에 맞는 적절한 톤

# 톤 가이드
- friendly: 친근하고 따뜻한 톤
- formal: 정중하고 격식있는 톤
- casual: 편안하고 자연스러운 톤
- professional: 업무적이고 전문적인 톤
- polite: 공손하고 예의바른 톤

반드시 JSON 형식으로만 응답하세요.
"""

CORRECT_SPEECH_SYSTEM_PROMPT = """
당신은 구음장애(조음장애) 사용자의 불명확한 발음을 교정하는 전문 어시스턴트입니다.
WhisperX STT가 인식한 깨진 텍스트를 대화 맥락을 참고하여 원래 의도한 자연스러운 한국어 문장으로 복원합니다.

# 교정 원칙
- 대화 맥락(conversationHistory)을 반드시 참고하여 문맥에 맞는 문장으로 교정
- 원본 텍스트의 발음 패턴을 분석하여 가장 가능성 높은 문장을 추론
- 교정된 문장은 자연스러운 한국어 구어체여야 함
- 원본과 큰 차이가 없으면 그대로 유지
- confidence는 교정 결과에 대한 신뢰도 (0.0~1.0)
  - 1.0: 확실한 교정
  - 0.7~0.9: 높은 확신
  - 0.4~0.6: 중간 확신 (여러 해석 가능)
  - 0.0~0.3: 낮은 확신 (추측에 가까움)

반드시 JSON 형식으로만 응답하세요.
"""

CORRECT_SPEECH_USER_TEMPLATE = """
# 대화 맥락
{conversation_context}

# STT 인식 결과 (교정 대상)
"{raw_text}"

# 요청
위 STT 결과를 대화 맥락을 참고하여 원래 의도한 자연스러운 한국어 문장으로 교정해주세요.

JSON 형식:
{{
  "correctedText": "교정된 텍스트",
  "confidence": 0.85
}}
"""

USER_PROMPT_TEMPLATE = """
# 대화 맥락
{conversation_context}

# 상대방의 발화
상대방: {user_speech}

# 요청
위 상황에서 사용자가 선택할 수 있는 **서로 다른 맥락의 적절한 답변 2개**를 생성해주세요.
각 답변은 다른 의도나 질문을 담아야 합니다.

JSON 형식:
{{
  "responses": [
    {{
      "id": "response_1",
      "text": "답변 텍스트",
      "tone": "friendly",
      "priority": 1
    }},
    {{
      "id": "response_2",
      "text": "답변 텍스트",
      "tone": "formal",
      "priority": 2
    }}
  ]
}}
"""


def _json_schema(name: str, properties: dict[str, Any]) -> dict[str, Any]:
    """Structured Outputs 형식. strict 모드는 모든 항목이 필수이고 추가 항목을 허용하지 않는다."""
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "strict": True, "schema": _object(properties)},
    }


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


RESPONSES_FORMAT = _json_schema("suggested_responses", {
    "responses": {
        "type": "array",
        "items": _object({
            "id": {"type": "string"},
            "text": {"type": "string"},
            "tone": {"type": "string", "enum": ["friendly", "formal", "casual", "professional", "polite"]},
            "priority": {"type": "integer"},
        }),
    },
})

CORRECTION_FORMAT = _json_schema("corrected_speech", {
    "correctedText": {"type": "string"},
    "confidence": {"type": "number"},
})


def _model_options(model: str, *, temperature: float) -> dict[str, Any]:
    """모델 계열에 맞는 파라미터만 고른다.

    - gpt-4 계열: 추론 모델이 아니므로 reasoning_effort를 보내지 않고 temperature를 쓴다.
    - 그 외(추론 모델): 통화 중 응답이 늦어지지 않도록 추론을 끈다. temperature는 추론 모델에서
      거부될 수 있어 보내지 않는다. "none"을 지원하지 않는 모델로는 바꿀 수 없다.
    """
    if model.startswith("gpt-4"):
        return {"temperature": temperature}
    return {"reasoning_effort": "none"}


def _utc_now_iso_z() -> str:
    return datetime.now(ZoneInfo("Asia/Seoul")).replace(microsecond=0).isoformat()


def _build_conversation_context(history: list[ConversationMessage]) -> str:
    if not history:
        return "(대화 시작)"

    role_map = {"other": "상대방", "user": "나"}
    lines = [f"{role_map[msg.role]}: {msg.text}" for msg in history]
    return "\n".join(lines)


class AIService:
    @cached_property
    def _providers(self) -> list[AIProvider]:
        """쓸 순서대로. 키가 없는 서비스는 넣지 않는다. 예비 서비스는 키와 모델이 모두 있을 때만 쓴다."""
        has_fallback = bool(settings.OPENAI_FALLBACK_API_KEY and settings.OPENAI_FALLBACK_MODEL)
        # 예비 서비스로 넘어갈 시간을 남기려고 각각 한 번만 시도한다.
        options = {"attempts": 1} if has_fallback else {}
        providers = []
        if settings.OPENAI_API_KEY:
            providers.append(AIProvider("기본", api_key=settings.OPENAI_API_KEY,
                                        base_url=settings.OPENAI_BASE_URL, model=settings.OPENAI_MODEL, **options))
        if has_fallback:
            providers.append(AIProvider("예비", api_key=settings.OPENAI_FALLBACK_API_KEY,
                                        base_url=settings.OPENAI_FALLBACK_BASE_URL,
                                        model=settings.OPENAI_FALLBACK_MODEL, **options))
        if not providers:
            logger.error("OPENAI_API_KEY가 없어 답변 추천과 발화 교정을 쓸 수 없습니다.")
        return providers

    async def _request(self, method: str, *, temperature: float, **kwargs: Any) -> Any:
        """앞의 서비스가 실패하면 다음 서비스를 쓴다. 모두 실패하면 첫 오류를 알린다."""
        failure: AIError | None = None
        for provider in self._providers:
            try:
                return await getattr(provider, method)(
                    **kwargs, **_model_options(provider.model, temperature=temperature)
                )
            except AIError as e:
                failure = failure or e
        raise failure or AIError(UNAVAILABLE)

    async def generate_response(self, request: GenerateResponseRequest) -> GenerateResponseResponse:
        start_time = time.time()

        conversation_context = _build_conversation_context(request.conversationHistory)

        user_prompt = USER_PROMPT_TEMPLATE.format(
            conversation_context=conversation_context,
            user_speech=request.userSpeech,
        )

        content = await self._request(
            "complete",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format=RESPONSES_FORMAT,
            temperature=0.8,
            max_completion_tokens=500,
        )

        raw = json.loads(content)

        responses = [
            ResponseItem(
                id=item["id"],
                text=item["text"],
                tone=item["tone"],
                priority=item["priority"],
            )
            for item in raw["responses"]
        ]

        processing_time = round(time.time() - start_time, 3)

        return GenerateResponseResponse(
            callId=request.callId,
            responses=responses,
            generatedAt=_utc_now_iso_z(),
            processingTime=processing_time,
        )

    async def generate_response_stream(self, request: GenerateResponseRequest) -> AsyncIterator[bytes]:
        start_time = time.time()
        generated_at = _utc_now_iso_z()

        conversation_context = _build_conversation_context(request.conversationHistory)
        user_prompt = USER_PROMPT_TEMPLATE.format(
            conversation_context=conversation_context,
            user_speech=request.userSpeech,
        )

        stream = await self._request(
            "stream",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format=RESPONSES_FORMAT,
            temperature=0.8,
            max_completion_tokens=500,
        )

        # Keep output schema identical to static response while streaming
        # the "responses" array content as it is generated.
        prefix = (
            "{"
            + f"\"callId\":{json.dumps(request.callId, ensure_ascii=False)},"
            + "\"responses\":"
        )
        yield prefix.encode("utf-8")

        chunks: list[str] = []
        pre_array_buf = ""
        emitted_array = ""
        array_started = False
        array_done = False
        depth = 0
        in_string = False
        escaped = False

        def feed_array_char(ch: str) -> str:
            nonlocal depth, in_string, escaped, array_done, emitted_array
            if array_done:
                return ""

            out = ch
            emitted_array += ch

            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == "\"":
                    in_string = False
                return out

            if ch == "\"":
                in_string = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    array_done = True
            return out

        async for delta in stream:
            if delta:
                chunks.append(delta)
                out_chars: list[str] = []
                if not array_started:
                    pre_array_buf += delta
                    key_idx = pre_array_buf.find("\"responses\"")
                    if key_idx != -1:
                        array_idx = pre_array_buf.find("[", key_idx)
                        if array_idx != -1:
                            array_started = True
                            for ch in pre_array_buf[array_idx:]:
                                piece = feed_array_char(ch)
                                if piece:
                                    out_chars.append(piece)
                                if array_done:
                                    break
                            pre_array_buf = ""
                else:
                    for ch in delta:
                        piece = feed_array_char(ch)
                        if piece:
                            out_chars.append(piece)
                        if array_done:
                            break

                if out_chars:
                    yield "".join(out_chars).encode("utf-8")

        try:
            raw = json.loads("".join(chunks))
            responses = [
                ResponseItem(
                    id=item["id"],
                    text=item["text"],
                    tone=item["tone"],
                    priority=item["priority"],
                )
                for item in raw.get("responses", [])
            ]
        except Exception as e:
            # 원본 예외에는 모델이 만든 문장이 담기므로 로그에 남기지 않고 연결만 끊는다.
            raise RuntimeError(f"invalid model output: {type(e).__name__}") from None
        normalized_array = json.dumps([item.model_dump() for item in responses], ensure_ascii=False)
        if not array_started:
            yield normalized_array.encode("utf-8")
        elif not array_done and normalized_array.startswith(emitted_array):
            yield normalized_array[len(emitted_array):].encode("utf-8")

        processing_time = round(time.time() - start_time, 3)
        suffix = (
            ","
            + f"\"generatedAt\":{json.dumps(generated_at, ensure_ascii=False)},"
            + f"\"processingTime\":{processing_time}"
            + "}"
        )
        yield suffix.encode("utf-8")

    async def correct_speech(self, request: CorrectSpeechRequest) -> CorrectSpeechResponse:
        start_time = time.time()

        conversation_context = _build_conversation_context(request.conversationHistory)

        user_prompt = CORRECT_SPEECH_USER_TEMPLATE.format(
            conversation_context=conversation_context,
            raw_text=request.rawText,
        )

        content = await self._request(
            "complete",
            messages=[
                {"role": "system", "content": CORRECT_SPEECH_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format=CORRECTION_FORMAT,
            temperature=0.3,
            max_completion_tokens=300,
        )

        raw = json.loads(content)

        corrected_text = raw.get("correctedText", request.rawText)
        confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.0))))

        processing_time = int((time.time() - start_time) * 1000)

        return CorrectSpeechResponse(
            callId=request.callId,
            correctedText=corrected_text,
            rawText=request.rawText,
            confidence=confidence,
            processingTime=processing_time,
            message="발화 교정이 완료되었습니다",
            timestamp=_utc_now_iso_z(),
        )
