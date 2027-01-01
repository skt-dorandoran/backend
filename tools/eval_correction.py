"""
발화 교정 평가: 서버와 같은 코드로 지어낸 문장을 실제로 교정해 핵심 정보를 바꾸는지 잰다. (요금 발생)

사용법: python tools/eval_correction.py --split dev [--repeat 3] [--out 결과.json]
문장: tools/correction_cases.json (종류, 상대방의 말, 받아쓴 글, 정답, 핵심 정보, 꼭 들어갈 말)
  - 핵심 정보는 [맞는 형태, 받아쓴 글의 형태]. "="는 원문을 그대로 두어야 정답인 문장이다(숫자 표기 차이는 허용).
  - dev는 지시문을 고칠 때, test는 마지막 비교에만 쓴다.

판정 (띄어쓰기와 문장 부호는 무시)
  - 핵심 오류: 핵심 정보가 맞는 형태도 받아쓴 형태도 아닌 것으로 바뀌었거나 빠짐, 또는 받아쓴 글과 정답에 없는
    시간, 요일, 숫자가 생김. 깨진 채로 남긴 것은 정답은 아니지만 핵심 오류도 아니다.
  - 정답: 핵심 정보가 모두 맞고, 꼭 들어갈 말이 있고, 핵심 오류가 없음.
적용 기준: test에서 핵심 오류 비율이 기준보다 낮고, 정답 비율이 기준 이상이며, 맞는 문장을 망친 비율이 늘지 않을 것.
"""

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

EXPORTED_KEY = os.getenv("OPENAI_API_KEY", "")

from core.settings import settings
from schemas.ai_schema import ConversationMessage, CorrectSpeechRequest
from services.ai_provider import AIError
from services.ai_service import AIService

CASES = Path(__file__).with_name("correction_cases.json")
# 1분에 30회를 넘지 않게 보낸다.
INTERVAL_SECONDS = 2.0
NATIVE = {"한": "1", "두": "2", "세": "3", "네": "4", "다섯": "5", "여섯": "6", "일곱": "7", "여덟": "8", "아홉": "9",
          "열": "10", "열한": "11", "열두": "12"}
VALUE = re.compile(r"오전|오후|[월화수목금토일]요일|내일|모레|\d+|(?:열한|열두|다섯|여섯|일곱|여덟|아홉|한|두|세|네|열)(?=시|개|번|명|잔|장)"
                   r"|[일이삼사오육칠팔구십백천만]+(?=원|월|일|분)")


def plain(text: str) -> str:
    return re.sub(r"[^가-힣a-zA-Z0-9]", "", text)


def values(text: str) -> set[str]:
    return {NATIVE.get(v, v) for v in VALUE.findall(plain(text))}


def judge(case: list, output: str) -> tuple[bool, bool]:
    """(정답, 핵심 오류)"""
    _, _, raw, answer, keys, needed = case
    text, source = plain(output), plain(raw)
    if text == source:
        return needed == "=", False
    right = [bool(re.search(ok, text)) for ok, _ in keys]
    changed = any(not r and form not in text for r, (_, form) in zip(right, keys))
    # 숫자를 아라비아 숫자로만 바꾼 것은 위의 형태로 확인하므로 새로 생긴 값에서 뺀다.
    known = values(raw) | values(answer)
    added = {v for v in values(output) - known if not (v.isdigit() and keys and all(right))}
    error = changed or bool(added)
    if needed == "=":
        # 숫자를 "열한"에서 "11"로 쓰는 정도의 차이는 같은 문장으로 본다. 뭉개진 문장은 핵심 정보가 없어 그대로여야 한다.
        same = bool(keys) and abs(len(text) - len(plain(answer))) <= 2
    else:
        same = bool(re.search(needed, text))
    return all(right) and same and not error, error


async def main() -> int:
    parser = argparse.ArgumentParser(description="발화 교정 평가 (요금 발생)")
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out")
    parser.add_argument("--rejudge", help="저장한 결과를 호출 없이 다시 판정")
    args = parser.parse_args()
    if args.rejudge:
        cases = json.loads(CASES.read_text())[args.split]
        rows = json.loads(Path(args.rejudge).read_text())
        for row in rows:
            if "output" in row:
                row["correct"], row["error"] = judge(cases[row["case"] - 1], row["output"])
        report(rows)
        return 0
    settings.OPENAI_API_KEY = settings.OPENAI_API_KEY or EXPORTED_KEY
    settings.OPENAI_FALLBACK_API_KEY = ""
    service = AIService()
    rows = []
    for turn in range(args.repeat):
        for number, case in enumerate(json.loads(CASES.read_text())[args.split], 1):
            request = CorrectSpeechRequest(callId="eval", rawText=case[2], conversationHistory=[
                ConversationMessage(role="other", text=case[1])])
            start = time.perf_counter()
            try:
                result = await service.correct_speech(request)
            except AIError as e:
                if e.status in (402, 429):
                    print(f"호출 한도나 사용량 문제로 멈춤: status={e.status}, {len(rows)}회 완료")
                    return 1
                rows.append({"case": number, "turn": turn, "kind": case[0], "failed": e.code})
                continue
            except ValueError as e:
                rows.append({"case": number, "turn": turn, "kind": case[0], "failed": type(e).__name__})
                continue
            elapsed = time.perf_counter() - start
            correct, error = judge(case, result.correctedText)
            rows.append({"case": number, "turn": turn, "kind": case[0], "raw": case[2], "output": result.correctedText,
                         "confidence": result.confidence, "seconds": round(elapsed, 2), "correct": correct, "error": error})
            await asyncio.sleep(max(0, INTERVAL_SECONDS - elapsed))
    if args.out:
        Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    report(rows)
    return 0


def report(rows: list[dict]) -> None:
    done = [r for r in rows if "output" in r]
    intact = [r for r in done if r["kind"] == "맞는 문장"]

    def rate(items, test):
        hit = sum(1 for r in items if test(r))
        return f"{hit}/{len(items)} ({100 * hit / max(1, len(items)):.1f}%)"

    def mean(items):
        return f"{statistics.mean(r['confidence'] for r in items):.2f}" if items else "-"

    seconds = sorted(r["seconds"] for r in done)
    print(f"호출 {len(rows)}회, 실패 {len(rows) - len(done)}회")
    print("핵심 오류", rate(done, lambda r: r["error"]))
    print("정답", rate(done, lambda r: r["correct"]))
    print("맞는 문장을 망침", rate(intact, lambda r: not r["correct"]))
    print("신뢰도: 정답", mean([r for r in done if r["correct"]]), "오답", mean([r for r in done if not r["correct"]]),
          "핵심 오류", mean([r for r in done if r["error"]]))
    print("핵심 오류인데 신뢰도 0.7 이상", rate(done, lambda r: r["error"] and r["confidence"] >= 0.7))
    if seconds:
        print(f"지연 중앙 {statistics.median(seconds):.2f}초, 최대 {seconds[-1]:.2f}초")
    for number in sorted({r["case"] for r in done}):
        group = [r for r in done if r["case"] == number]
        marks = "".join("O" if r["correct"] else "X" if r["error"] else "-" for r in group)
        print(f"{number:2} {marks} {group[0]['kind']} | {group[0]['raw']} | "
              + " / ".join(dict.fromkeys(f"{r['output']} ({r['confidence']})" for r in group)))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
