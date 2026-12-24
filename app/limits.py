"""Per-process token buckets. No network round trip on the hot path."""

from math import ceil
from time import monotonic

from fastapi import HTTPException


class Limits:
    def __init__(self) -> None:
        self.buckets: dict[tuple, tuple[float, float]] = {}
        self.cleanup = monotonic()

    def check(self, scope, identity, limit):
        now = monotonic()
        if now - self.cleanup >= 60:
            self.buckets = {
                key: value for key, value in self.buckets.items() if now - value[1] < 60
            }
            self.cleanup = now
        key = (scope, identity)
        tokens, last = self.buckets.get(key, (limit, now))
        tokens = min(limit, tokens + (now - last) * limit / 60)
        if tokens < 1:
            raise HTTPException(
                429,
                "Too many requests",
                headers={"Retry-After": str(ceil((1 - tokens) * 60 / limit))},
            )
        self.buckets[key] = (tokens - 1, now)
