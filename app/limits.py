"""Per-process or database-backed token buckets."""

from math import ceil
from time import monotonic

from fastapi import HTTPException


class Limits:
    def __init__(self) -> None:
        self.buckets: dict[tuple, tuple[float, float]] = {}
        self.cleanup = monotonic()

    async def check(self, scope, identity, limit):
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


class SharedLimits:
    """One atomic refill and debit per key across all Vercel instances."""

    def __init__(self, pool):
        self.pool = pool
        self.cleanup = monotonic()

    async def check(self, scope, identity, limit):
        async with self.pool.connection() as db:
            # Negative values down to -1 represent a rejected debit. Restore that
            # debit before the next refill, without extending the wait on retries.
            result = await db.execute(
                """
                INSERT INTO request_buckets AS b(scope,identity,tokens,touched)
                VALUES (%s,%s,%s-1,statement_timestamp())
                ON CONFLICT(scope,identity) DO UPDATE SET
                    tokens=LEAST(%s, b.tokens+CASE WHEN b.tokens<0 THEN 1 ELSE 0 END
                        + GREATEST(0,extract(epoch FROM excluded.touched-b.touched)) * %s / 60.0)-1,
                    touched=GREATEST(excluded.touched,b.touched)
                RETURNING tokens""",
                (scope, str(identity), limit, limit, limit),
            )
            remaining = (await result.fetchone())[0]
            now = monotonic()
            if now - self.cleanup > 60:
                self.cleanup = now
                await db.execute(
                    "DELETE FROM request_buckets WHERE touched<now()-interval '5 minutes'"
                )
        if remaining < 0:
            raise HTTPException(
                429,
                "Too many requests",
                headers={"Retry-After": str(ceil(-remaining * 60 / limit))},
            )
