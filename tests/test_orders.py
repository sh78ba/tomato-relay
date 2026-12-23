import hmac
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from secrets import token_hex
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setenv("ENABLE_EVAL", "true")
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", token_hex(24))
    with TestClient(app) as client:
        p = {"lat": 12.9, "lng": 77.6}
        a = client.post(
            "/api/demo/actors",
            json=dict(customers=2, restaurants=2, riders=1, near=p, rider_capacity=2),
        ).json()
        customer, other = a["customers"]
        restaurant, foreign = a["restaurants"]
        rider = a["riders"][0]
        body = dict(restaurant_id=restaurant["id"], total=25000, dropoff=p)
        yield client, body, customer, other, restaurant, foreign, rider


def headers(user):
    return {"Authorization": "Bearer " + user["token"]}


def create(demo, key="test", user=None, **changes):
    client, body, customer, *_ = demo
    return client.post(
        "/api/orders",
        json=body | changes,
        headers=headers(user or customer) | {"Idempotency-Key": key},
    )


def change(client, user, oid, status):
    return client.post(
        f"/api/orders/{oid}/status", headers=headers(user), json={"status": status}
    ).status_code


def pay(client, oid, amount=25000, eid=None, offset=0, tamper=False):
    body = json.dumps(
        dict(
            id=eid or str(uuid4()),
            type="payment.succeeded",
            data=dict(order_id=oid, amount=amount),
        ),
        indent=2,
    ).encode()
    t = int(time.time()) + offset
    digest = hmac.digest(
        os.environ["PAYMENT_WEBHOOK_SECRET"].encode(),
        str(t).encode() + b"." + body,
        "sha256",
    ).hex()
    return client.post(
        "/api/payments/webhook",
        headers={
            "Content-Type": "application/json",
            "X-Signature": f"t={t},v1={digest}",
        },
        content=body + (b" " if tamper else b""),
    ).status_code


def race(*calls):
    start = Barrier(len(calls))

    def go(call):
        start.wait(timeout=10)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(go, calls))


def query(sql, oid):
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        return db.execute(sql, (oid,)).fetchone()[0]


def test_parallel_checkout(demo):
    c, body, customer, other, restaurant, foreign, rider = demo
    responses = race(*([lambda: create(demo)] * 8))
    assert all(r.status_code == 201 for r in responses)
    first = responses[0].json()
    assert all(r.json() == first for r in responses)
    assert create(demo, total=42).status_code == 409
    assert create(demo, user=other).json()["id"] != first["id"]
    assert create(demo, user=rider).status_code == 403
    assert (
        c.post("/api/orders", json=body, headers=headers(customer)).status_code == 422
    )
    assert create(demo, key="bad", total=-1).status_code == 422
    assert create(demo, key="bad", restaurant_id=rider["id"]).status_code == 404
    assert pay(c, first["id"]) == 200
    assert create(demo).json() == first


def test_signed_payments(demo):
    c, _, customer, other, restaurant, *_ = demo
    oid = create(demo).json()["id"]
    assert change(c, restaurant, oid, "ACCEPTED") == 409
    assert pay(c, oid, tamper=True) == 401
    assert pay(c, oid, offset=-301) == 401
    assert pay(c, oid, offset=600) == 401
    assert pay(c, oid, amount=1) == 409
    assert (
        c.get("/api/orders/" + oid, headers=headers(customer)).json()["paid_at"] is None
    )
    eid = str(uuid4())
    calls = [lambda: pay(c, oid, eid=eid)] * 4
    assert sorted(race(*calls)) == [200, 409, 409, 409]
    assert pay(c, oid) == 409
    second = create(demo, "second").json()["id"]
    assert pay(c, second, eid=eid) == 409
    assert query("SELECT count(*) FROM payment_events WHERE order_id=%s", oid) == 1


def test_permissions_and_route(demo, monkeypatch):
    c, _, customer, other, restaurant, foreign, rider = demo
    oid = create(demo).json()["id"]
    for user in (other, foreign, rider):
        assert c.get("/api/orders/" + oid, headers=headers(user)).status_code == 403
    assert c.get("/api/orders", headers=headers(foreign)).json() == []
    assert c.get("/api/orders", headers=headers(restaurant)).json()[0]["id"] == oid
    path = f"/api/eval/orders/{oid}/pay"
    assert c.post(path, headers=headers(other)).status_code == 403
    monkeypatch.setenv("ENABLE_EVAL", "false")
    assert c.post(path, headers=headers(customer)).status_code == 404
    monkeypatch.setenv("ENABLE_EVAL", "true")
    assert c.post(path, headers=headers(customer)).status_code == 200
    assert change(c, customer, oid, "ACCEPTED") == 403
    assert change(c, foreign, oid, "ACCEPTED") == 403
    assert change(c, restaurant, oid, "READY") == 409
    assert change(c, restaurant, oid, "ACCEPTED") == 200
    assert change(c, customer, oid, "CANCELLED") == 409
    assert change(c, restaurant, oid, "ACCEPTED") == 409
    calls = [lambda: change(c, restaurant, oid, "READY")] * 2
    assert sorted(race(*calls)) == [200, 409]
    assert query("SELECT due_at IS NOT NULL FROM dispatch_jobs WHERE order_id=%s", oid)
    assert change(c, rider, oid, "PICKED_UP") == 403
    path = "/api/riders/" + rider["id"] + "/offers"
    for _ in range(60):
        offers = c.get(path, headers=headers(rider)).json()["offers"]
        if offers:
            break
        time.sleep(0.1)
    assert offers[0]["order_id"] == oid
    assert (
        c.post(
            path + "/" + offers[0]["offer_id"] + "/accept", headers=headers(rider)
        ).status_code
        == 200
    )
    assert change(c, rider, oid, "DELIVERED") == 409
    assert change(c, rider, oid, "PICKED_UP") == 200
    assert change(c, restaurant, oid, "CANCELLED") == 409
    assert change(c, rider, oid, "DELIVERED") == 200
    assert change(c, rider, oid, "PICKED_UP") == 409
    assert query(
        "SELECT array_agg(kind ORDER BY seq) FROM order_events WHERE order_id=%s", oid
    ) == [
        "PLACED",
        "PAID",
        "ACCEPTED",
        "READY",
        "OFFERED",
        "ASSIGNED",
        "PICKED_UP",
        "DELIVERED",
    ]


def test_cancel_ready(demo):
    c, _, customer, _, restaurant, *_ = demo
    oid = create(demo).json()["id"]
    assert pay(c, oid) == 200
    for status in ["ACCEPTED", "READY", "CANCELLED"]:
        assert change(c, restaurant, oid, status) == 200
    assert not query(
        "SELECT due_at IS NOT NULL FROM dispatch_jobs WHERE order_id=%s", oid
    )
    assert c.get("/api/orders/" + oid, headers=headers(customer)).json()[
        "refund_pending"
    ]
    assert change(c, restaurant, oid, "READY") == 409


def test_cancel_payment_race(demo):
    c, _, customer, *_ = demo
    oid = create(demo).json()["id"]
    paid, cancelled = race(
        lambda: pay(c, oid), lambda: change(c, customer, oid, "CANCELLED")
    )
    assert cancelled == 200 and paid in (200, 409)
    order = c.get("/api/orders/" + oid, headers=headers(customer)).json()
    assert order["status"] == "CANCELLED"
    assert order["refund_pending"] == (paid == 200)
    assert pay(c, oid) == 409
