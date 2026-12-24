"""Each job runs in one short transaction. No transaction waits out an offer."""

import asyncio
import logging
import os
import time
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from vercel.queue import RetryAfter

from . import cloud
from .orders import event, fetch_order

RADIUS = int(os.getenv("DISPATCH_RADIUS_METERS", "5000"))
log = logging.getLogger("uvicorn.error")

# Count both carried orders and reservations. Recheck in a new statement
# after locking the rider so a concurrent commit is visible at READ COMMITTED.
AVAILABLE = """
    r.capacity >
      (SELECT count(*) FROM orders WHERE rider_id=r.id AND status IN ('READY','PICKED_UP'))
      + (SELECT count(*) FROM offers WHERE rider_id=r.id AND status='PENDING'
          AND expires_at>clock_timestamp() AND id IS DISTINCT FROM %(exclude)s::uuid)
"""
NEARBY = (
    """
    FROM actors r JOIN actors shop ON shop.id=%(shop)s
    WHERE r.role='rider' AND r.demo_id IS NOT DISTINCT FROM shop.demo_id
      AND r.last_seen>clock_timestamp()-interval '60 seconds'
      AND ST_DWithin(r.position,shop.position,%(radius)s)
      AND """
    + AVAILABLE
)


async def lock_rider(cur, rider_id):
    await cur.execute(
        "SELECT id FROM actors WHERE id=%s FOR NO KEY UPDATE", (rider_id,)
    )


async def find_rider(cur, order, radius):
    params = {
        "shop": order["restaurant_id"],
        "radius": radius,
        "drop": Jsonb(order["dropoff"]),
        "order": order["id"],
        "exclude": None,
    }
    # Prefer untried riders. After a pass, repeat in oldest-offer order.
    await cur.execute(
        """
        SELECT r.id, (SELECT max(expires_at) FROM offers
          WHERE order_id=%(order)s AND rider_id=r.id) AS last_expiry
        """
        + NEARBY
        + """
        ORDER BY last_expiry NULLS FIRST, ST_Distance(r.position,shop.position),
          (r.capacity=2 AND EXISTS (
            SELECT 1 FROM orders o WHERE o.rider_id=r.id AND o.status='READY'
            AND o.restaurant_id=shop.id AND ST_DWithin(drop_point(o.dropoff),drop_point(%(drop)s),1000)
          )) DESC, r.id
        LIMIT 1""",
        params,
    )
    candidate = await cur.fetchone()
    if not candidate:
        return None
    rider = candidate["id"]
    await lock_rider(cur, rider)
    await cur.execute(
        "SELECT r.id "
        + NEARBY
        + """
        AND r.id=%(rider)s
        AND NOT EXISTS (SELECT 1 FROM offers WHERE order_id=%(order)s AND rider_id=r.id
          AND expires_at>clock_timestamp()-interval '2 seconds')""",
        params | {"rider": rider},
    )
    return rider if await cur.fetchone() else None


async def dispatch_one(pool, order_id=None, expected_due=None) -> bool:
    async with pool.connection() as db, db.cursor(row_factory=dict_row) as cur:
        if order_id is None:
            await cur.execute("""SELECT order_id FROM dispatch_jobs WHERE due_at<=statement_timestamp()
                ORDER BY due_at LIMIT 1 FOR UPDATE SKIP LOCKED""")
            job = await cur.fetchone()
            if not job:
                return False
            oid = job["order_id"]
        else:
            oid = order_id
            await cur.execute(
                "SELECT due_at FROM dispatch_jobs WHERE order_id=%s FOR UPDATE", (oid,)
            )
            job = await cur.fetchone()
            if not job or not job["due_at"] or job["due_at"] != expected_due:
                return False
            await cur.execute(
                "SELECT extract(epoch FROM %s::timestamptz-clock_timestamp()) AS remaining",
                (expected_due,),
            )
            remaining = float((await cur.fetchone())["remaining"])
            if remaining > 0:
                raise RetryAfter(max(1, remaining))
        await process_locked(cur, oid)
        if order_id is not None:
            await cloud.schedule(cur, oid)
        return True


async def process_locked(cur, oid):
    order = await fetch_order(cur, oid, lock=True)
    if order["status"] != "READY" or order["rider_id"]:
        await cur.execute(
            "UPDATE dispatch_jobs SET due_at=NULL WHERE order_id=%s", (oid,)
        )
        return
    await cur.execute(
        """UPDATE offers SET status='EXPIRED'
        WHERE order_id=%s AND status='PENDING' AND expires_at<=clock_timestamp()""",
        (oid,),
    )
    if cur.rowcount:
        await event(cur, oid, "OFFER_EXPIRED")
    rider = await find_rider(cur, order, RADIUS)
    surge = False
    if rider is None:
        # Three or more unassigned ready orders at the same pickup.
        await cur.execute(
            """SELECT count(*)>=3 AS busy FROM orders
            WHERE restaurant_id=%s AND status='READY' AND rider_id IS NULL""",
            (order["restaurant_id"],),
        )
        if (await cur.fetchone())["busy"]:
            rider = await find_rider(cur, order, RADIUS * 2)
            surge = bool(rider)
    if rider is None:
        await cur.execute(
            """UPDATE dispatch_jobs SET due_at=clock_timestamp()+
            interval '1 second' * LEAST(3, attempts+1), attempts=attempts+1
            WHERE order_id=%s""",
            (oid,),
        )
        return
    await cur.execute(
        "INSERT INTO offers(id,order_id,rider_id,surge) VALUES(%s,%s,%s,%s) RETURNING expires_at",
        (uuid4(), oid, rider, surge),
    )
    expiry = (await cur.fetchone())["expires_at"]
    await cur.execute(
        "UPDATE dispatch_jobs SET due_at=%s, attempts=0 WHERE order_id=%s",
        (expiry, oid),
    )
    await event(cur, oid, "OFFERED")
    return


async def worker(app):
    while True:
        try:
            processed = await dispatch_one(app.state.pool)
            app.state.heartbeat = time.monotonic()
            if not processed:
                await asyncio.sleep(0.25)
        except Exception as exc:
            # Rollback leaves the durable job due for another attempt.
            log.error("Dispatch failed: %s", type(exc).__name__)
            await asyncio.sleep(1)
