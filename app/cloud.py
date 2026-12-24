"""Queue producers for Vercel. Docker continues to consume the SQL queue directly."""

import asyncio
import os

from fastapi import HTTPException
from vercel.queue import QueueError, send

TOPIC = "tomato-dispatch"
MAX_IDLE_ATTEMPTS = 4


def serverless():
    default = "vercel" if os.getenv("VERCEL") == "1" else "docker"
    mode = os.getenv("DISPATCH_MODE", default)
    if mode not in ("docker", "vercel"):
        raise RuntimeError("Invalid DISPATCH_MODE")
    return mode == "vercel"


async def schedule(cur, oid):
    # Publish under the job lock. A callback arriving before commit waits for it.
    # The exact due time serves as a generation token, including after rollback.
    await cur.execute(
        """SELECT due_at, attempts,
        greatest(0,ceil(extract(epoch FROM due_at-clock_timestamp())))::integer AS delay
        FROM dispatch_jobs WHERE order_id=%s""",
        (oid,),
    )
    job = await cur.fetchone()
    if not job["due_at"] or job["attempts"] >= MAX_IDLE_ATTEMPTS:
        return
    payload = {"id": str(oid), "due": job["due_at"].isoformat()}
    try:
        async with asyncio.timeout(5):
            await send(TOPIC, payload, delay=job["delay"])
    except (TimeoutError, QueueError) as exc:
        # The surrounding transaction rolls back. Failed consumers get redelivered.
        raise HTTPException(503, "Dispatch queue unavailable") from exc


async def wake_waiting(cur, rider):
    # No background scans when a zone is empty. Rider activity re-arms parked jobs.
    # Skip locked jobs because a worker may already be waiting on this rider.
    await cur.execute(
        """
        SELECT j.order_id FROM dispatch_jobs j
        JOIN orders o ON o.id=j.order_id
        JOIN actors shop ON shop.id=o.restaurant_id
        JOIN actors r ON r.id=%s AND r.demo_id IS NOT DISTINCT FROM shop.demo_id
        WHERE j.attempts>=%s AND j.due_at IS NOT NULL AND o.status='READY'
          AND o.rider_id IS NULL AND ST_DWithin(shop.position,r.position,%s)
        ORDER BY j.due_at LIMIT 2 FOR UPDATE OF j SKIP LOCKED
    """,
        (
            rider,
            MAX_IDLE_ATTEMPTS,
            2 * int(os.getenv("DISPATCH_RADIUS_METERS", "5000")),
        ),
    )
    for job in await cur.fetchall():
        oid = job["order_id"]
        await cur.execute(
            "UPDATE dispatch_jobs SET attempts=0,due_at=clock_timestamp() WHERE order_id=%s",
            (oid,),
        )
        await schedule(cur, oid)
