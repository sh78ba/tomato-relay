"""Customer-scoped snapshots and a shared PostgreSQL notification listener."""

import asyncio
import json
import logging
import math
import os
import time
from collections import defaultdict
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from psycopg.rows import dict_row

from .actors import User
from .auth import authorize

router = APIRouter(tags=["Tracking"])
TERMINAL = {"DELIVERED", "CANCELLED"}
SPEED = float(os.getenv("CITY_SPEED_KMH", "22"))
HANDLING = int(os.getenv("PICKUP_SECONDS", "120"))
if not 0 < SPEED <= 150 or HANDLING < 0:
    raise ValueError("Invalid ETA settings")


class Gateway:
    def __init__(self) -> None:
        self.clients: dict[str, set[asyncio.Event]] = defaultdict(set)

    async def listen(self):
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    os.environ["DATABASE_URL"], autocommit=True
                ) as db:
                    await db.execute("LISTEN tomato_tracking")
                    for group in self.clients.values():
                        for signal in group:
                            signal.set()
                    async for note in db.notifies():
                        for signal in self.clients.get(note.payload, ()):
                            signal.set()
            except psycopg.Error:
                logging.getLogger("uvicorn.error").warning(
                    "Tracking listener reconnecting"
                )
                await asyncio.sleep(1)


# The state timestamp comes from durable order history, independent of GPS pings.
FACTS = """
SELECT p.stop_number,p.other_stop,o.id,o.customer_id,o.status,o.rider_id,o.paid_at,o.created_at,o.dropoff,
  statement_timestamp() AS observed_at,r.last_seen,
  ST_Y(shop.position::geometry) AS shop_lat, ST_X(shop.position::geometry) AS shop_lng,
  ST_Y(r.position::geometry) AS lat, ST_X(r.position::geometry) AS lng,
  (SELECT max(occurred_at) FROM order_events WHERE order_id=o.id AND kind=o.status) AS since,
  (SELECT max(occurred_at) FROM order_events WHERE order_id=o.id AND kind='ASSIGNED') AS assigned_at
FROM orders o JOIN actors shop ON shop.id=o.restaurant_id LEFT JOIN actors r ON r.id=o.rider_id LEFT JOIN paired_stops p ON p.order_id=o.id
"""


async def facts(pool, oid, customer):
    async with pool.connection() as db, db.cursor(row_factory=dict_row) as cur:
        await cur.execute(FACTS + " WHERE o.id=%s", (oid,))
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Order not found")
    if row["customer_id"] != customer:
        raise HTTPException(403, "Access denied")
    return row


def distance(a, b):
    lat1, lat2 = map(math.radians, (a["lat"], b["lat"]))
    dlon = math.radians(b["lng"] - a["lng"])
    hav = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1, hav)))


def stale(row):
    return (
        not row["last_seen"]
        or (row["observed_at"] - row["last_seen"]).total_seconds() >= 60
    )


def snapshot(row):
    status = row["status"]
    active = bool(row["rider_id"]) and status not in TERMINAL
    offline = active and stale(row)
    shop = (
        None
        if row["shop_lat"] is None
        else {"lat": row["shop_lat"], "lng": row["shop_lng"]}
    )
    location = None
    eta = None
    if active and not offline and row["lat"] is not None:
        location = {"lat": row["lat"], "lng": row["lng"]}
        via = row.get("other_stop") if row.get("stop_number") == 2 else None

        def remaining(start):
            if via:
                return distance(start, via) + distance(via, row["dropoff"])
            return distance(start, row["dropoff"])

        if status == "PICKED_UP":
            eta = math.ceil(remaining(location) * 3600 / SPEED)
        elif shop:
            km = distance(location, shop) + remaining(shop)
            eta = math.ceil(km * 3600 / SPEED) + HANDLING
    return dict(
        order_id=row["id"],
        stop_number=row.get("stop_number"),
        status=status,
        paid=bool(row["paid_at"]),
        pickup=shop,
        dropoff=row["dropoff"],
        rider_id=row["rider_id"],
        location=location,
        last_seen=row["last_seen"] if active else None,
        stale=offline,
        eta_seconds=eta,
        eta_minutes=math.ceil(eta / 60) if eta is not None else None,
    )


def change_name(previous, current):
    if not previous:
        return "snapshot"
    if previous["status"] != current["status"] or previous["paid"] != current["paid"]:
        return "status"
    if previous["rider_id"] != current["rider_id"]:
        return "assignment"
    return "location"


class Events(StreamingResponse):
    media_type = "text/event-stream"

    async def stream_response(self, send):
        # A stalled network send must not keep a subscription alive indefinitely.
        async def bounded_send(message):
            async with asyncio.timeout(15):
                await send(message)

        try:
            await super().stream_response(bounded_send)
        finally:
            await self.body_iterator.aclose()


@router.get("/api/orders/{id}/track", response_class=Events)
async def track(id: UUID, request: Request, user: User):
    """Bearer-authenticated SSE. Reconnecting always produces a fresh full snapshot."""
    authorize(user, "customer")
    pool = request.app.state.pool
    await facts(pool, id, user.id)
    hosted = request.app.state.hosted
    clients = None if hosted else request.app.state.gateway.clients
    key = str(id)

    async def stream():
        signal = asyncio.Event()
        if clients is not None:
            clients[key].add(signal)
        opened = time.monotonic()
        last_send = opened
        previous = None
        sequence = 0
        try:
            while time.time() < request.state.expires:
                if hosted and time.monotonic() - opened >= 240:
                    break
                signal.clear()
                row = await facts(pool, id, user.id)
                current = snapshot(row)
                if current != previous:
                    sequence += 1
                    name = change_name(previous, current)
                    data = json.dumps(
                        current
                        | {"timestamp": row["observed_at"], "sequence": sequence},
                        default=str,
                    )
                    yield f"id: {sequence}\nevent: {name}\ndata: {data}\n\n"
                    previous = current
                    last_send = time.monotonic()
                elif time.monotonic() - last_send >= 10:
                    last_send = time.monotonic()
                    yield ": heartbeat\n\n"
                if current["status"] in TERMINAL:
                    break
                # A pooled Neon URL cannot hold LISTEN state across transactions.
                # Only an open customer stream refreshes in hosted mode.
                if hosted:
                    await asyncio.sleep(1)
                    continue
                timeout = 10.0
                if current["last_seen"] and not current["stale"]:
                    age = (row["observed_at"] - current["last_seen"]).total_seconds()
                    timeout = min(timeout, max(0.05, 60 - age))
                try:
                    await asyncio.wait_for(signal.wait(), timeout)
                except TimeoutError:
                    pass
        finally:
            if clients is not None:
                clients[key].discard(signal)
                if not clients[key]:
                    del clients[key]

    return Events(
        stream(), headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"}
    )
