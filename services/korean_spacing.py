"""PyKoSpacing 0.5의 띄어쓰기 모델을 TensorFlow 없이 NumPy로 계산한다.

사전과 가중치는 저장소에 넣지 않고 scripts/download_spacing_model.py로 원본에서 받는다.
원본: https://github.com/haven-jeon/PyKoSpacing (GPL-3.0)
"""

import json
import re
from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "kospacing"

# 원본이 한 번에 처리하는 글자 수. 문장 앞뒤 표시를 더하면 모델 입력 길이가 된다.
CHUNK_CHARS = 198
INPUT_LENGTH = CHUNK_CHARS + 2

# 가중치 파일에 float32 값이 이 순서대로 빈틈없이 들어 있다. 그 뒤의 TensorFlow 정보는 읽지 않는다.
WEIGHT_SHAPES = {
    "embedding": (1951, 100),
    "conv1_kernel": (1, 100, 128), "conv1_bias": (128,),
    "conv2_kernel": (2, 100, 256), "conv2_bias": (256,),
    "conv3_kernel": (3, 100, 128), "conv3_bias": (128,),
    "conv4_kernel": (4, 100, 64), "conv4_bias": (64,),
    "conv5_kernel": (5, 100, 32), "conv5_bias": (32,),
    "norm_gamma": (608,), "norm_beta": (608,), "norm_mean": (608,), "norm_variance": (608,),
    "dense1_kernel": (608, 300), "dense1_bias": (300,),
    "dense2_kernel": (300, 150), "dense2_bias": (150,),
    "gru_kernel": (150, 150), "gru_recurrent_kernel": (50, 150), "gru_bias": (2, 150),
    "output_kernel": (50, 1), "output_bias": (1,),
}
NORM_EPSILON = 0.001


def _relu(x: np.ndarray) -> np.ndarray:
    return np.maximum(x, 0)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    # -80 아래는 결과가 사실상 0이고, 더 작으면 exp가 넘친다.
    return 1 / (1 + np.exp(-np.maximum(x, -80)))


class KoreanSpacing:
    def __init__(self, model_dir: Path = MODEL_DIR) -> None:
        sizes = [int(np.prod(shape)) for shape in WEIGHT_SHAPES.values()]
        try:
            self._vocab: dict[str, int] = json.loads((model_dir / "c2v.dic").read_text(encoding="utf-8"))
            values = np.fromfile(model_dir / "weights.data", dtype="<f4", count=sum(sizes))
        except FileNotFoundError as e:
            raise RuntimeError(
                "띄어쓰기 모델이 없습니다. python scripts/download_spacing_model.py를 먼저 실행하세요."
            ) from e

        if values.size != sum(sizes):
            raise RuntimeError("띄어쓰기 모델 파일의 크기가 맞지 않습니다. 모델을 다시 받으세요.")
        parts = np.split(values, np.cumsum(sizes)[:-1])
        w = {name: part.reshape(shape) for (name, shape), part in zip(WEIGHT_SHAPES.items(), parts)}

        # 배치 정규화는 입력과 무관하므로 곱할 값과 더할 값을 미리 구한다.
        self._norm_scale = w["norm_gamma"] / np.sqrt(w["norm_variance"] + np.float32(NORM_EPSILON))
        self._norm_offset = w["norm_beta"] - w["norm_mean"] * self._norm_scale
        self._w = w

    def __call__(self, text: str) -> str:
        chunks = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)]
        return "".join(map(self._space_chunk, chunks)).strip()

    def _space_chunk(self, chunk: str) -> str:
        # 모델은 문장을 «»로 감싸고 공백을 ^로 바꾼 글자로 학습했다.
        marked = f"«{chunk}»".replace(" ", "^")
        spaced = "".join(
            char + " " if probability > 0.5 else char
            for char, probability in zip(marked, self.probabilities(marked))
        )
        spaced = re.sub(r"\s+", " ", spaced.replace("^", " "))
        return spaced.replace("«", "").replace("»", "")

    def probabilities(self, marked: str) -> np.ndarray:
        """각 글자 뒤를 띄어 쓸 확률을 구한다."""
        w = self._w
        unknown = self._vocab["__ETC__"]
        ids = np.full(INPUT_LENGTH, self._vocab["__PAD__"])
        ids[:len(marked)] = [self._vocab.get(char, unknown) for char in marked]

        embedded = w["embedding"][ids]
        x = np.concatenate([self._conv(embedded, width) for width in range(1, 6)], axis=1)
        x = x * self._norm_scale + self._norm_offset
        x = _relu(x @ w["dense1_kernel"] + w["dense1_bias"])
        x = _relu(x @ w["dense2_kernel"] + w["dense2_bias"])
        x = self._gru(x)
        return _sigmoid(x @ w["output_kernel"] + w["output_bias"])[:len(marked), 0]

    def _conv(self, x: np.ndarray, width: int) -> np.ndarray:
        """출력 길이가 입력과 같은 1차원 합성곱. 채울 칸이 홀수면 뒤쪽에 하나 더 채운다."""
        before = (width - 1) // 2
        padded = np.pad(x, ((before, width - 1 - before), (0, 0)))
        kernel = self._w[f"conv{width}_kernel"]
        total = sum(padded[i:i + len(x)] @ kernel[i] for i in range(width))
        return _relu(total + self._w[f"conv{width}_bias"])

    def _gru(self, x: np.ndarray) -> np.ndarray:
        input_bias, recurrent_bias = self._w["gru_bias"]
        recurrent_kernel = self._w["gru_recurrent_kernel"]
        inputs = x @ self._w["gru_kernel"] + input_bias
        units = len(recurrent_kernel)

        state = np.zeros(units, dtype=np.float32)
        states = np.empty((len(x), units), dtype=np.float32)
        for i, current in enumerate(inputs):
            recurrent = state @ recurrent_kernel + recurrent_bias
            gates = _sigmoid(current[:2 * units] + recurrent[:2 * units])
            update, reset = gates[:units], gates[units:]
            candidate = np.tanh(current[2 * units:] + reset * recurrent[2 * units:])
            state = update * state + (1 - update) * candidate
            states[i] = state
        return states
