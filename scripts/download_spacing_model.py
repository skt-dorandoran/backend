"""띄어쓰기 모델(PyKoSpacing 0.5)을 원본 저장소에서 받아 models/kospacing에 저장한다.

실행: python scripts/download_spacing_model.py
"""

import hashlib
from pathlib import Path

import httpx

COMMIT = "b32a889cbd10b006d2f4aba118f0cd5b677e2979"
BASE_URL = f"https://raw.githubusercontent.com/haven-jeon/PyKoSpacing/{COMMIT}"
MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "kospacing"

# 저장할 이름: (원본 경로, SHA-256)
FILES = {
    "c2v.dic": (
        "pykospacing/resources/dicts/c2v.dic",
        "f363b4d05f628f6a8db2a3bd2ef0ff2456ba8371664056a5ff01c83840da2c23",
    ),
    "weights.data": (
        "pykospacing/resources/models/variables/variables.data-00000-of-00001",
        "f2f89d427573bcccef6a64c216ff49ae0113b3cbb73925e2b6473b787d5402aa",
    ),
    "LICENSE": (
        "LICENSE",
        "c0fc51bccf7ffe80a80189ded9ba1da1d44c736f02b5d2c34bc0dd2d72e7b3bf",
    ),
}


def is_valid(content: bytes, sha256: str) -> bool:
    return hashlib.sha256(content).hexdigest() == sha256


def main() -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=60, transport=httpx.HTTPTransport(retries=3)) as client:
        for name, (source, sha256) in FILES.items():
            target = MODEL_DIR / name
            if target.exists() and is_valid(target.read_bytes(), sha256):
                print(f"{name}: 이미 있음")
                continue
            content = client.get(f"{BASE_URL}/{source}").raise_for_status().content
            if not is_valid(content, sha256):
                raise SystemExit(f"{name}: 받은 파일의 SHA-256이 다릅니다.")
            target.write_bytes(content)
            print(f"{name}: 저장")


if __name__ == "__main__":
    main()
