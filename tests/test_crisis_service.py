"""이해 실패 감지 테스트. 외부 API는 부르지 않는다."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemas.crisis_schema import ComprehensionCheckRequest  # noqa: E402
from services.crisis_service import CrisisService  # noqa: E402


class CrisisServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_alert_after_two_different_keywords(self):
        CrisisService._call_states.clear()
        service = CrisisService()
        results = [
            await service.check_comprehension(
                ComprehensionCheckRequest(callId="c", text=text, timestamp=f"2026-01-01T12:00:0{i}+09:00")
            )
            for i, text in enumerate(("안녕하세요", "다시 말해주세요", "다시 말해주세요", "잘 안 들려요"))
        ]
        self.assertEqual([r.status for r in results], ["ok", "monitoring", "ok", "alert"])
        self.assertTrue(results[2].duplicateDetected)
        self.assertTrue(results[3].enableAiCorrection)


if __name__ == "__main__":
    unittest.main()
