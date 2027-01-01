"""발화 교정 결과가 시간, 숫자, 요일, 부정을 바꾸지 않았는지 확인한다.

받아쓴 글은 "오우"(오후)처럼 소리가 빠지거나 비슷한 소리로 바뀌어 있다. 그래서 글자가 아니라 소리를 비교한다.
빠진 받침을 채운 정도면 받아들이고, 다른 값이 됐거나 전혀 다른 문장이면 거절한다.
"""

import re
from functools import lru_cache

INITIALS = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
VOWELS = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
FINALS = ["", *"ㄱㄲ", "ㄱㅅ", "ㄴ", "ㄴㅈ", "ㄴㅎ", "ㄷ", "ㄹ", "ㄹㄱ", "ㄹㅁ", "ㄹㅂ", "ㄹㅅ", "ㄹㅌ", "ㄹㅍ", "ㄹㅎ",
          *"ㅁㅂ", "ㅂㅅ", *"ㅅㅆㅇㅈㅊㅋㅌㅍㅎ"]
# 발음이 부정확할 때 서로 바뀌기 쉬운 소리
SIMILAR = ("ㄱㄲㅋ", "ㄷㄸㅌ", "ㅂㅃㅍ", "ㅅㅆㅈㅉㅊ", "ㄴㄹㄷ", "ㅁㅂ", "ㅐㅔㅒㅖ", "ㅓㅗ", "ㅜㅡ", "ㅕㅛ", "ㅏㅑ", "ㅝㅓㅗ", "ㅘㅏ", "ㅚㅙㅞㅔ", "ㅢㅣ")

SINO = "공일이삼사오육칠팔구"
NATIVE = ["", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉"]
NATIVE_TENS = ["", "열", "스물", "서른", "마흔", "쉰"]
NATIVE_NUMBER = r"(?:열|스물|서른|마흔|쉰)?(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉)|열|스무|서른|마흔|쉰"
VALUE = re.compile(
    r"\d+(?:시|개|번|명|분|잔|장|살|마리|병|원|월|일|층|호|년|만|천)?|오전|오후|[월화수목금토일]요일|그저께|어제|내일|모레"
    rf"|[이삼사오육칠팔구]십(?![일이삼사오육칠팔구]*(?:원|월|일|분|층|호|년))|(?:{NATIVE_NUMBER})(?:시|개|번|명|분|잔|장|살|마리|병)"
    r"|[영공일이삼사오육칠팔구십백천만]+(?:원|월|일(?![이삼사오육칠팔구공영])|분|층|호|년)"
)
NEGATIVE = re.compile(r"(?:^|\s)(?:안|못)(?=\s|[가-힣])|않|지\s?마|지\s?말|아니|없|싫")
# 받침이 빠지거나 소리가 바뀐 "안", "못", "-지 마"
BROKEN_NEGATIVE = re.compile(r"(?:^|\s)[아모](?=\s)|[지치]\s?마")

MAX_VALUE_COST = 0.3
MAX_TEXT_COST = 0.35


def is_safe(raw: str, corrected: str) -> bool:
    """교정한 문장을 써도 되면 True. False면 받아쓴 글을 그대로 쓴다."""
    source, result = _plain(raw), _plain(corrected)
    if not result or source == result:
        return bool(result)
    before, after = _values(raw), _values(corrected)
    # 또렷이 적힌 값은 그대로 있어야 한다.
    if any(not _same_value(value, after, result) for value in before):
        return False
    # 새로 나온 값은 받아쓴 글에 비슷한 소리가 있어야 한다.
    sounds = _sounds(source)
    for value in after:
        if not _same_value(value, before, source) and not any(_is_heard(r, sounds) for r in _readings(value)):
            return False
    negative, broken = NEGATIVE.search(raw), BROKEN_NEGATIVE.search(raw)
    limit = MAX_TEXT_COST
    if NEGATIVE.search(corrected):
        if not negative and not broken:
            limit /= 2  # 없던 부정이 생겼으면 소리가 거의 같을 때만 받아들인다.
    elif negative or (broken and not BROKEN_NEGATIVE.search(corrected)):
        return False
    return _cost(_sounds(_spell(corrected)), _sounds(_spell(raw))) <= limit


def _is_heard(value: str, sounds: str) -> bool:
    """받아쓴 글에 비슷한 소리가 있고, 더 비슷한 다른 값("사시"라면 "삼십"보다 "사십")이 없으면 True."""
    target = _sounds(value)
    cost, end = _closest(target, sounds)
    if cost > MAX_VALUE_COST:
        return False
    # 문장의 다른 곳에 있는 값과 섞이지 않게 같은 자리에서만 겨룬다.
    _, length = _closest(target[::-1], sounds[:end][::-1])
    place = sounds[end - length:end]
    return all(_closest(_sounds(rival), place)[0] >= cost for rival in _rivals(value))


@lru_cache(maxsize=512)
def _rivals(value: str) -> tuple[str, ...]:
    """한 자리만 다른 값들"""
    if value in ("오전", "오후"):
        return ("오전", "오후")
    if value.endswith("요일"):
        return tuple(f"{day}요일" for day in "월화수목금토일")
    native = re.match(r"(열|스물|서른|마흔|쉰)?(한|두|세|네|다섯|여섯|일곱|여덟|아홉)(?=\D)", value)
    if native:
        return tuple((native[1] or "") + name + value[native.end():] for name in NATIVE[1:])
    # 단위로 쓰인 마지막 "일"은 숫자가 아니다.
    last = len(value) - 1 if value.endswith("일") and len(value) > 1 else len(value)
    return tuple(value[:i] + digit + value[i + 1:] for i in range(last) if value[i] in SINO[1:] for digit in SINO[1:])


def _plain(text: str) -> str:
    return re.sub(r"[^가-힣a-zA-Z0-9]", "", text)


def _values(text: str) -> list[str]:
    """시간, 숫자, 요일. 단어 중간에서 우연히 만들어진 것은 빼려고 어절의 시작에서만 찾는다."""
    text = re.sub(r"(?<=\d)[,-](?=\d)", "", text)
    starts, plain = set(), ""
    for word in text.split():
        starts.add(len(plain))
        plain += _plain(word)
    found, end = [], 0
    for match in VALUE.finditer(plain):
        if match.start() in starts or match.start() == end or match[0].isdigit() or match[0] in ("오전", "오후"):
            found.append(match[0])
            end = match.end()
    return found


def _same_value(value: str, others: list[str], text: str) -> bool:
    readings = set(_readings(value))
    return value in text or any(readings & set(_readings(other)) for other in others)


@lru_cache(maxsize=512)
def _readings(value: str) -> tuple[str, ...]:
    """숫자를 읽는 방법들. 11은 "일일", "십일", "열한"으로 읽는다."""
    match = re.match(r"\d+", value)
    if not match:
        return (value,)
    unit, value = value[match.end():], match[0]
    number, digits = int(value), "".join(SINO[int(d)] for d in value)
    readings = [digits, digits.replace("공", "영")]
    if 0 < number < 10**8:
        readings += [_sino(number)]
    if 0 < number < 60:
        readings += [NATIVE_TENS[number // 10] + NATIVE[number % 10]]
    return tuple(reading + unit for reading in readings)


def _sino(number: int) -> str:
    if number >= 10000:
        high = number // 10000
        return ("" if high == 1 else _sino(high)) + "만" + (_sino(number % 10000) if number % 10000 else "")
    text = ""
    for unit, name in ((1000, "천"), (100, "백"), (10, "십"), (1, "")):
        digit, number = divmod(number, unit)
        if digit:
            text += ("" if digit == 1 and name else SINO[digit]) + name
    return text


def _spell(text: str) -> str:
    """전체 문장을 비교할 때 쓸 읽는 대로의 글. 시각과 개수는 고유어로 읽는다."""
    text = re.sub(r"(?<=\d)[,-](?=\d)", "", text)

    def read(match: re.Match) -> str:
        readings = _readings(match[1])
        native = match[2] in ("시", "개", "번", "명", "잔", "장", "살") and len(readings) == 4
        return readings[3 if native else 0 if match[1].startswith("0") or len(readings) < 3 else 2] + match[2]

    return _plain(re.sub(r"(\d+)\s*([가-힣]?)", read, text))


def _sounds(text: str) -> str:
    """소리의 나열. 소리 없는 첫 "ㅇ"은 빼서 "십일"과 "시빌"을 같게 본다."""
    sounds = []
    for char in text:
        code = ord(char) - 0xAC00
        if not 0 <= code < 11172:
            sounds.append(char)
            continue
        initial = INITIALS[code // 588]
        sounds += [initial if initial != "ㅇ" else "", VOWELS[code % 588 // 28], FINALS[code % 28]]
    return "".join(sounds)


def _replace_cost(a: str, b: str) -> float:
    if a == b:
        return 0.0
    return 0.5 if any(a in group and b in group for group in SIMILAR) else 1.5


def _rows(target: str, source: str, anywhere: bool) -> list[float]:
    row = [0.0 if anywhere else 0.5 * i for i in range(len(source) + 1)]
    for sound in target:
        # 자음은 쉽게 빠지지만 모음이 빠지는 일은 드물다.
        missing = 1.5 if sound in VOWELS else 0.5
        previous, row = row, [row[0] + missing]
        for i, heard in enumerate(source, 1):
            row.append(min(previous[i] + missing, row[i - 1] + 0.5, previous[i - 1] + _replace_cost(sound, heard)))
    return row


def _cost(target: str, source: str) -> float:
    """source의 소리로 target을 만들 때 달라지는 정도. 0이면 같다."""
    return _rows(target, source, anywhere=False)[-1] / max(1, len(target))


def _closest(target: str, source: str) -> tuple[float, int]:
    """source에서 target과 가장 비슷한 곳의 (달라지는 정도, 끝 위치)"""
    row = _rows(target, source, anywhere=True)
    return min(row) / max(1, len(target)), row.index(min(row))
