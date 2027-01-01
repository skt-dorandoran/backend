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
from services.correction_guard import is_safe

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
당신은 발음이 부정확한 사용자의 말을 받아쓴 글을 바로잡는 도우미입니다.
받아쓴 글은 소리가 빠지거나 비슷한 소리로 바뀌어 있습니다. 사용자가 실제로 한 말을 소리에 맞게 되살립니다.
교정한 문장은 통화 상대에게 그대로 전달됩니다. 틀린 시간이나 숫자를 전하는 것은 깨진 글을 그대로 두는 것보다 훨씬 나쁩니다.

# 교정 방법
- 받아쓴 글을 앞에서부터 한 어절씩, 소리가 가장 비슷한 말로 바꿉니다. 빠진 받침이나 바뀐 자음을 채우는 정도로만 고칩니다.
- 어절을 빼거나 더하지 않고, 어순과 말투를 유지합니다.
- 이미 뜻이 통하는 말은 그대로 둡니다.

# 바꾸면 안 되는 것
- 시각, 오전/오후, 날짜, 요일, 금액, 전화번호, 개수, 사람과 장소 이름, "안"/"못"/"아니" 같은 부정
- 이런 말이 또렷이 적혀 있으면 상대방의 말과 달라도 그대로 둡니다. 사용자는 상대방과 다른 답을 할 수 있습니다.
- 깨져 있으면 소리가 비슷한 말로만 되살립니다. 어떤 값인지 확실하지 않으면 그 부분은 받아쓴 그대로 둡니다.
- 받아쓴 글에 없는 시간, 숫자, 이름을 넣지 않습니다.

# 대화 맥락
- 소리가 비슷한 후보가 여러 개일 때 고르는 데만 씁니다.
- 상대방의 말을 옮겨 적거나, 상대방의 질문에 대신 답하지 않습니다.
- 소리만으로 무슨 말인지 알 수 없으면 받아쓴 글을 그대로 돌려줍니다.

# 예시
- 상대방 "어제 뭐 했어?" / 받아쓴 글 "치구르 마나써" → "친구를 만났어"
- 상대방 "버스로 오세요?" / 받아쓴 글 "지하처로 가요" → "지하철로 가요"
- 상대방 "어디가 아프세요?" / 받아쓴 글 "크으 다므 스흐" → "크으 다므 스흐"

# confidence
- 0.9 이상: 모든 어절을 소리만으로 확실히 알 수 있음
- 0.6~0.8: 일부 어절을 맥락으로 골랐음
- 0.5 이하: 시간, 숫자, 이름, 부정 중 하나라도 확실하지 않음
- 0.2 이하: 무슨 말인지 알 수 없어 그대로 둠

반드시 JSON 형식으로만 응답하세요.
"""

CORRECT_SPEECH_USER_TEMPLATE = """
# 대화 맥락 (참고만)
{conversation_context}

# 받아쓴 글 (교정 대상)
"{raw_text}"

# 요청
받아쓴 글을 소리에 맞게 교정해주세요. 확실하지 않은 부분은 그대로 둡니다.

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
    - "nvidia/..."처럼 OpenAI가 아닌 모델: 결과가 매번 달라지면 안 되는 발화 교정(0)에만 temperature를 보낸다.
    """
    if model.startswith("gpt-4"):
        return {"temperature": temperature}
    if temperature == 0 and "/" in model:
        return {"reasoning_effort": "none", "temperature": 0}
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
            temperature=0,
            max_completion_tokens=300,
        )

        raw = json.loads(content)

        corrected_text = raw.get("correctedText", request.rawText)
        confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.0))))
        if not is_safe(request.rawText, corrected_text):
            # 앱은 신뢰도를 보지 않으므로, 낮추기만 하지 않고 받아쓴 글을 돌려준다.
            logger.info("발화 교정 결과를 쓰지 않음: 시간, 숫자, 부정이 바뀌었거나 다른 문장임")
            corrected_text, confidence = request.rawText, min(confidence, 0.2)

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
