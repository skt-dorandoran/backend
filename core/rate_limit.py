import math
import time
from collections import OrderedDict


class RateLimiter:
    """키마다 seconds초에 limit번까지 허용한다. (토큰 버킷)

    한 번에 limit번까지 몰아서 쓸 수 있고, 쓴 만큼 시간이 지나면서 다시 채워진다.
    기록은 이 프로세스의 메모리에만 있어 재시작하면 사라지고, 프로세스를 여러 개 띄우면 각각 따로 센다.
    """

    def __init__(self, limit: int, seconds: float, max_keys: int = 10_000) -> None:
        self.limit = limit
        self.refill_per_second = limit / seconds
        self.max_keys = max_keys
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def hit(self, key: str) -> int:
        """호출을 한 번 기록한다. 허용하면 0, 넘었으면 다시 시도할 때까지 남은 초를 반환한다."""
        now = time.monotonic()
        tokens, updated = self._buckets.pop(key, (float(self.limit), now))
        tokens = min(self.limit, tokens + (now - updated) * self.refill_per_second)
        allowed = tokens >= 1
        if allowed:
            tokens -= 1

        self._buckets[key] = (tokens, now)
        # 키가 계속 늘지 않도록 가장 오래 쓰지 않은 것부터 버린다.
        while len(self._buckets) > self.max_keys:
            self._buckets.popitem(last=False)

        return 0 if allowed else math.ceil((1 - tokens) / self.refill_per_second)
