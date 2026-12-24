"""Run an isolated delivery workload against a Tomato Live instance you control."""

import argparse
import asyncio
import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime
from time import monotonic, time
from uuid import uuid4

import httpx
import psycopg
from dotenv import load_dotenv

from app.payments import sign


def percentiles(values):
    if not values:
        return None
    data = sorted(values)
    return {
        f"p{p}": round(data[math.ceil(len(data) * p / 100) - 1], 2) for p in (50, 95)
    }


def audit(ids):
    """Replay committed assignments and releases in event sequence order."""
    load = Counter()
    assigned = set()
    offers = []
    peak = duplicates = overflow = 0
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        events = db.execute(
            """SELECT e.order_id,o.rider_id,e.kind,r.capacity
            FROM order_events e JOIN orders o ON o.id=e.order_id
            JOIN actors r ON r.id=o.rider_id
            WHERE e.order_id=ANY(%s::uuid[]) AND kind IN ('ASSIGNED','DELIVERED')
            ORDER BY e.seq""",
            (ids,),
        ).fetchall()
        for oid, rid, kind, capacity in events:
            if kind == "ASSIGNED":
                duplicates += oid in assigned
                assigned.add(oid)
                load[rid] += 1
                peak = max(peak, load[rid])
                overflow += load[rid] > capacity
            else:
                load[rid] -= 1
        offers = [
            float(row[0])
            for row in db.execute(
                """SELECT 1000*extract(epoch FROM min(f.offered_at)-e.occurred_at)
            FROM order_events e JOIN offers f ON f.order_id=e.order_id
            WHERE e.order_id=ANY(%s::uuid[]) AND e.kind='READY' GROUP BY e.seq""",
                (ids,),
            )
        ]
    return dict(
        assigned=len(assigned),
        peak_load=peak,
        duplicate_assignments=duplicates,
        capacity_violations=overflow,
        unreleased=sum(load.values()),
        ready_to_offer_ms=percentiles(offers),
    )


async def simulate(args):
    metrics = Counter()
    samples = defaultdict(list)
    created = {}
    delivered = set()
    claimed = set()
    stop = asyncio.Event()
    gate = asyncio.Event()
    center = {"lat": 12.97, "lng": 77.59}
    async with httpx.AsyncClient(
        base_url=args.url,
        timeout=15,
        limits=httpx.Limits(max_connections=180, max_keepalive_connections=120),
    ) as client:

        def auth(who):
            return {"Authorization": "Bearer " + who["token"]} if who else {}

        async def send(method, path, who=None, body=None, extra=None):
            start = monotonic()
            metrics["attempted"] += 1
            try:
                response = await client.request(
                    method,
                    path,
                    headers=auth(who) | (extra or {}),
                    **(
                        {"content": body} if isinstance(body, bytes) else {"json": body}
                    ),
                )
            except httpx.TimeoutException:
                metrics["timeouts"] += 1
                raise
            if not response.is_success:
                metrics["rejected"] += 1
                raise RuntimeError(f"{method} {path} returned {response.status_code}")
            metrics["successful"] += 1
            if path.endswith("/location"):
                samples["ping_ms"].append((monotonic() - start) * 1000)
            return response.json()

        actors = await send(
            "POST",
            "/api/demo/actors",
            body=dict(
                riders=args.riders,
                restaurants=1,
                customers=args.orders,
                near=center,
                rider_capacity=2,
            ),
        )
        shop = actors["restaurants"][0]
        start = monotonic()

        async def wait_until(deadline):
            await asyncio.sleep(max(0, deadline - monotonic()))

        async def gps(index, rider):
            tick = 0
            while not stop.is_set():
                await wait_until(start + index / args.riders + tick * 5)
                if stop.is_set():
                    break
                angle = 2 * math.pi * index / args.riders + tick * 0.1
                await send(
                    "POST",
                    f"/api/riders/{rider['id']}/location",
                    rider,
                    {
                        "lat": center["lat"] + 0.003 * math.sin(angle),
                        "lng": center["lng"] + 0.003 * math.cos(angle),
                    },
                )
                tick += 1

        async def track(oid, customer):
            metrics["attempted"] += 1
            async with client.stream(
                "GET", f"/api/orders/{oid}/track", headers=auth(customer)
            ) as stream:
                stream.raise_for_status()
                metrics["successful"] += 1
                async for line in stream.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = json.loads(line[6:])
                    if data["order_id"] != oid:
                        metrics["wrong_stream"] += 1
                        raise RuntimeError("Unrelated order in stream")
                    samples["stream_lag_ms"].append(
                        (time() - datetime.fromisoformat(data["timestamp"]).timestamp())
                        * 1000
                    )
                    if data["status"] == "DELIVERED":
                        metrics["streams_completed"] += 1
                        return
                raise RuntimeError("Stream ended before delivery")

        async def status(oid, actor, state):
            return await send(
                "POST", f"/api/orders/{oid}/status", actor, {"status": state}
            )

        async def place(i, customer, tasks):
            await wait_until(start + i * args.seconds / args.orders)
            order = await send(
                "POST",
                "/api/orders",
                customer,
                dict(
                    restaurant_id=shop["id"],
                    total=500,
                    dropoff=dict(lat=12.98 + i % 5 * 0.0005, lng=77.60),
                ),
                {"Idempotency-Key": str(uuid4())},
            )
            oid = order["id"]
            created[oid] = customer
            if i % 10 == 0:
                tasks.create_task(track(oid, customer))
            raw = json.dumps(
                dict(
                    id=str(uuid4()),
                    type="payment.succeeded",
                    data=dict(order_id=oid, amount=500),
                )
            ).encode()
            await send(
                "POST",
                "/api/payments/webhook",
                body=raw,
                extra={"Content-Type": "application/json", "X-Signature": sign(raw)},
            )
            await status(oid, shop, "ACCEPTED")
            await status(oid, shop, "READY")
            samples["ready_at"].append(monotonic() - start)

        async def deliver(oid, rider):
            await gate.wait()
            await asyncio.sleep(1)
            await status(oid, rider, "PICKED_UP")
            await asyncio.sleep(2)
            await status(oid, rider, "DELIVERED")
            final = await send("GET", "/api/orders/" + oid, created[oid])
            if final["rider_id"] != rider["id"] or final["status"] != "DELIVERED":
                raise RuntimeError("Final assignment mismatch")
            delivered.add(oid)
            if len(delivered) == args.orders:
                stop.set()

        async def poll(index, rider, tasks):
            base = f"/api/riders/{rider['id']}/offers"
            await wait_until(start + index / args.riders)
            while not stop.is_set():
                for offer in (await send("GET", base, rider))["offers"]:
                    oid = offer["order_id"]
                    if oid not in created or oid in claimed:
                        raise RuntimeError("Unexpected or duplicate offer")
                    claimed.add(oid)
                    await send(
                        "POST", base + "/" + offer["offer_id"] + "/accept", rider
                    )
                    tasks.create_task(deliver(oid, rider))
                await asyncio.sleep(1)

        if not args.hold:
            gate.set()
        async with asyncio.timeout(args.seconds + 100), asyncio.TaskGroup() as tasks:
            for i, rider in enumerate(actors["riders"]):
                tasks.create_task(gps(i, rider))
                tasks.create_task(poll(i, rider, tasks))
            jobs = [
                tasks.create_task(place(i, c, tasks))
                for i, c in enumerate(actors["customers"])
            ]
            await asyncio.gather(*jobs)
            if args.hold:
                while len(claimed) < 2 * args.riders:
                    await asyncio.sleep(0.2)
                await asyncio.sleep(2)
                if len(claimed) != 2 * args.riders:
                    raise RuntimeError("Capacity exceeded before release")
                metrics["waiting_at_capacity"] = len(created) - len(claimed)
                gate.set()
            await stop.wait()
            elapsed = monotonic() - start
    report = dict(
        orders=args.orders,
        riders=args.riders,
        window_seconds=args.seconds,
        last_ready_seconds=round(max(samples["ready_at"]), 2),
        elapsed_seconds=round(elapsed, 2),
        delivered=len(delivered),
        backlog=len(created) - len(delivered),
        pings=len(samples["ping_ms"]),
        ping_ms=percentiles(samples["ping_ms"]),
        stream_lag_ms=percentiles(samples["stream_lag_ms"]),
        **{
            name: metrics[name]
            for name in (
                "attempted",
                "successful",
                "rejected",
                "timeouts",
                "streams_completed",
                "wrong_stream",
            )
        },
    )
    if args.hold:
        report["waiting_at_capacity"] = metrics["waiting_at_capacity"]
    if args.audit:
        report.update(audit(list(created)))
    print(json.dumps(report, indent=2))
    if args.audit and (
        report["assigned"] != args.orders
        or any(
            report[k]
            for k in ("duplicate_assignments", "capacity_violations", "unreleased")
        )
    ):
        raise RuntimeError("Database audit failed")


if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--seconds", type=float, default=40)
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Check assignments in the matching DATABASE_URL",
    )
    parser.add_argument(
        "--hold",
        action="store_true",
        help="Wait at full capacity before allowing delivery",
    )
    config = parser.parse_args()
    if (
        not 1 <= config.orders <= 1000
        or not 1 <= config.riders <= 1000
        or config.seconds < 0
    ):
        parser.error("Use 1–1000 orders and riders and nonnegative seconds")
    if config.hold and config.orders <= config.riders * 2:
        parser.error("Hold needs more orders than available slots")
    asyncio.run(simulate(config))
