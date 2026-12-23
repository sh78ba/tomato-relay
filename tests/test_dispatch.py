"""Real PostgreSQL contention tests with concurrent worker loops and HTTP requests."""

import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import AsyncConnectionPool
from test_orders import change, headers, query, race

from app.dispatch import dispatch_one
from app.main import app

CENTER = {"lat": 12.97, "lng": 77.59}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ENABLE_EVAL", "true")
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", uuid4().hex)
    with TestClient(app) as c:
        yield c


def group(c, n=2, capacity=1):
    r = c.post(
        "/api/demo/actors",
        json={
            "near": CENTER,
            "restaurants": 1,
            "customers": 1,
            "riders": n,
            "rider_capacity": capacity,
        },
    )
    a = r.json()
    return a["customers"][0], a["restaurants"][0], a["riders"]


def ready(c, customer, restaurant):
    r = c.post(
        "/api/orders",
        headers=headers(customer) | {"Idempotency-Key": str(uuid4())},
        json={"restaurant_id": restaurant["id"], "total": 500, "dropoff": CENTER},
    )
    oid = r.json()["id"]
    assert (
        c.post(f"/api/eval/orders/{oid}/pay", headers=headers(customer)).status_code
        == 200
    )
    for status in ("ACCEPTED", "READY"):
        assert change(c, restaurant, oid, status) == 200
    return oid


def path(r):
    return "/api/riders/" + r["id"]


def ping(c, r, delta=0):
    assert (
        c.post(
            path(r) + "/location",
            headers=headers(r),
            json=CENTER | {"lat": CENTER["lat"] + delta},
        ).status_code
        == 200
    )


def pending(c, r):
    return c.get(path(r) + "/offers", headers=headers(r)).json()["offers"]


def wait_for(c, r, n=1, timeout=7):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        offers = pending(c, r)
        if len(offers) == n:
            return offers
        time.sleep(0.1)
    pytest.fail(f"Expected {n} offers, got {offers}")


def accept(c, r, offer):
    return c.post(
        path(r) + "/offers/" + offer["offer_id"] + "/accept", headers=headers(r)
    ).status_code


def test_distance_expiry_and_reassignment(client):
    c = client
    customer, shop, (near, far, offline, outside) = group(c, 4)
    ping(c, near, 0.001)
    ping(c, far, 0.003)
    ping(c, outside, 0.1)
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.execute(
            "UPDATE actors SET last_seen=now()-interval '60 seconds' WHERE id=%s",
            (offline["id"],),
        )
    assert not c.get(path(offline) + "/dashboard", headers=headers(offline)).json()[
        "online"
    ]
    assert (
        c.post(path(near) + "/location", headers=headers(far), json=CENTER).status_code
        == 403
    )
    assert (
        c.post(
            path(near) + "/location", headers=headers(near), json=CENTER | {"lat": 91}
        ).status_code
        == 422
    )
    oid = ready(c, customer, shop)
    first = wait_for(c, near)[0]
    assert set(first) == {"offer_id", "order_id"} and first["order_id"] == oid
    assert accept(c, far, first) == 404
    assert not pending(c, outside)
    # Hold the job lock until the original 30-second window closes.
    with (
        psycopg.connect(os.environ["DATABASE_URL"]) as db,
        ThreadPoolExecutor(1) as pool,
    ):
        db.execute(
            "SELECT order_id FROM dispatch_jobs WHERE order_id=%s FOR UPDATE", (oid,)
        )
        left = db.execute(
            "SELECT extract(epoch FROM expires_at-clock_timestamp()) FROM offers WHERE id=%s",
            (first["offer_id"],),
        ).fetchone()[0]
        assert 20 < float(left) <= 30
        time.sleep(float(left) - 0.8)
        late = pool.submit(accept, c, near, first)
        time.sleep(1)
        db.commit()
        assert late.result() == 409
    second = wait_for(c, far)[0]
    assert second["order_id"] == oid
    assert race(lambda: accept(c, near, first), lambda: accept(c, far, second)) == [
        409,
        200,
    ]
    assert query("SELECT rider_id::text FROM orders WHERE id=%s", oid) == far["id"]


async def competing_worker(stop):
    async with AsyncConnectionPool(
        os.environ["DATABASE_URL"], min_size=1, max_size=2, open=False
    ) as pool:
        while not stop.is_set():
            if not await dispatch_one(pool):
                await asyncio.sleep(0.03)


@pytest.mark.parametrize("capacity", [1, 2])
def test_parallel_capacity_and_release(client, capacity):
    c = client
    customer, shop, (r,) = group(c, 1, capacity)
    stop = Event()
    with ThreadPoolExecutor(1) as pool:
        extra = pool.submit(asyncio.run, competing_worker(stop))
        try:
            orders = race(*([lambda: ready(c, customer, shop)] * (capacity + 2)))
            offers = wait_for(c, r, capacity)
            calls = [lambda o=o: accept(c, r, o) for o in offers]
            assert race(*(calls + calls)) == [200] * (capacity * 2)
            assert (
                query("SELECT count(*) FROM orders WHERE rider_id=%s", r["id"])
                == capacity
            )
            assert (
                query(
                    "SELECT count(*) FROM order_events WHERE actor_id=%s AND kind='ASSIGNED'",
                    r["id"],
                )
                == capacity
            )
            assert not pending(c, r)
            for step in ("PICKED_UP", "DELIVERED"):
                assert change(c, r, offers[0]["order_id"], step) == 200
            next_offer = wait_for(c, r)[0]
            assert next_offer["order_id"] not in {o["order_id"] for o in offers}
            assert accept(c, r, next_offer) == 200
            assert (
                query(
                    "SELECT count(*) FROM orders WHERE rider_id=%s AND status='READY'",
                    r["id"],
                )
                == capacity
            )
            for oid in orders:
                if oid != offers[0]["order_id"]:
                    assert change(c, shop, oid, "CANCELLED") == 200
        finally:
            stop.set()
            extra.result(timeout=5)


def test_cancel_vs_accept_and_radius(client):
    c = client
    customer, shop, (r,) = group(c, 1)
    ping(c, r, 0.1)
    oid = ready(c, customer, shop)
    for _ in range(50):
        if query("SELECT attempts FROM dispatch_jobs WHERE order_id=%s", oid) > 0:
            break
        time.sleep(0.1)
    assert query("SELECT attempts FROM dispatch_jobs WHERE order_id=%s", oid) > 0
    assert not pending(c, r)
    ping(c, r)
    offer = wait_for(c, r)[0]
    cancelled, accepted = race(
        lambda: change(c, shop, oid, "CANCELLED"), lambda: accept(c, r, offer)
    )
    assert cancelled == 200 and accepted in (200, 409)
    assert accept(c, r, offer) == 409
    assert not pending(c, r)
    assert query("SELECT status FROM orders WHERE id=%s", oid) == "CANCELLED"
    assert query("SELECT due_at FROM dispatch_jobs WHERE order_id=%s", oid) is None


def test_radius_boundary_and_tie_break(client):
    c = client
    customer, shop, riders = group(c, 3)
    first, second, outside = sorted(riders, key=lambda rider: rider["id"])
    # Construct precise geodesic distances with PostGIS, with the two
    # eligible riders at identical positions just inside the 5 km limit.
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        for rider, meters in ((first, 4999), (second, 4999), (outside, 5001)):
            db.execute(
                """UPDATE actors SET position=ST_Project(position,%s,0)
                WHERE id=%s""",
                (meters, rider["id"]),
            )
    oid = ready(c, customer, shop)
    assert wait_for(c, first)[0]["order_id"] == oid
    assert not pending(c, second)
    assert change(c, shop, oid, "CANCELLED") == 200
    assert not pending(c, first)
