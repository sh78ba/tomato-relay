"""Private Vercel Queue entrypoint, invoked independently of FastAPI."""

import os
from datetime import datetime
from uuid import UUID

from psycopg_pool import AsyncConnectionPool
from vercel.queue import subscribe

from .dispatch import dispatch_one


@subscribe(
    topic="tomato-dispatch",
    consumer_group="tomato-worker",
    retry_after=2,
    max_concurrency=8,
)
async def consume(payload: dict[str, str]) -> None:
    async with AsyncConnectionPool(
        os.environ["DATABASE_URL"],
        min_size=0,
        max_size=1,
        open=False,
        kwargs={"prepare_threshold": None},
    ) as pool:
        await dispatch_one(
            pool, UUID(payload["id"]), datetime.fromisoformat(payload["due"])
        )
