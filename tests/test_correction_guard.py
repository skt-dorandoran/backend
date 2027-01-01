"""교정 결과 확인 테스트. 외부 API는 호출하지 않는다."""

import json
import unittest
from unittest.mock import AsyncMock, patch

# test_auth가 테스트용 환경변수를 지정하고 앱을 불러온다.
from test_auth import app, bearer, signed
from fastapi.testclient import TestClient

from routers.ai_router import ai_service
from services.ai_service import _model_options
from services.correction_guard import is_safe


class CorrectionGuardTest(unittest.TestCase):
    def test_accepts_restored_words(self):
        for raw, corrected in (
            ("오우에 가께요", "오후에 갈게요"),
            ("아호 시에 봐", "아홉 시에 봐"),
            ("이시비리에 마나", "21일에 만나"),
            ("마 처 워니야", "만 천 원이야"),
            ("오느 아 가래", "오늘 안 갈래"),
            ("2시에 가께", "두 시에 갈게"),
            ("열한 시에 가요", "11시에 가요"),
            ("수요이레 바", "수요일에 봐"),
            ("같은 문장이에요.", "같은 문장이에요"),
        ):
            with self.subTest(raw):
                self.assertTrue(is_safe(raw, corrected))

    def test_rejects_changed_values(self):
        for raw, corrected in (
            ("오전에 갈게요", "오후에 갈게요"),
            ("오저에 가께요", "오후에 갈게요"),
            ("세 시에 가께", "네 시에 갈게"),
            ("10시에 와", "열한 시에 와"),
            ("일요일에 바", "월요일에 봐"),
            ("사시 부", "삼십 분"),
            ("치마 워니야", "팔만 원이야"),
            ("안 머거", "먹어"),
            ("모 바써", "봤어"),
            ("머거써", "안 먹었어"),
            ("가께요", "내일 갈게요"),
            ("흐으 므어", "무엇을 도와드릴까요?"),
            ("가께요", ""),
        ):
            with self.subTest(raw):
                self.assertFalse(is_safe(raw, corrected))

    def test_returns_raw_text_when_rejected(self):
        client = TestClient(app, headers=bearer(signed()))
        for raw, answer, expected, confidence in (
            ("토요일에 가께요", "금요일에 갈게요", "토요일에 가께요", 0.2),
            ("토요일에 가께요", "토요일에 갈게요", "토요일에 갈게요", 0.9),
        ):
            reply = AsyncMock(return_value=json.dumps({"correctedText": answer, "confidence": 0.9}))
            with patch.object(type(ai_service), "_request", reply):
                result = client.post("/api/v1/ai/correct-speech", json={"callId": "c", "rawText": raw}).json()
            self.assertEqual((result["correctedText"], result["rawText"], result["confidence"]), (expected, raw, confidence))

    def test_only_correction_fixes_temperature(self):
        nvidia = "nvidia/model"
        self.assertEqual(_model_options(nvidia, temperature=0), {"reasoning_effort": "none", "temperature": 0})
        self.assertEqual(_model_options(nvidia, temperature=0.8), {"reasoning_effort": "none"})
        self.assertEqual(_model_options("gpt-6-luna", temperature=0), {"reasoning_effort": "none"})


if __name__ == "__main__":
    unittest.main()
