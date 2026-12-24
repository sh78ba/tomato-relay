import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_dispatch import accept, group, pending, ping, ready
from test_orders import change, headers, query
from vercel.queue import RetryAfter

from app import cloud
from app.limits import SharedLimits
from app.main import app
from app.subscriber import consume


@pytest.fixture
def hosted(monkeypatch):
    messages = []

    async def capture(topic, payload, delay):
        assert topic == cloud.TOPIC
        messages.append((payload, delay))

    monkeypatch.setenv("DISPATCH_MODE", "vercel")
    monkeypatch.setenv("ENABLE_EVAL", "true")
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", uuid4().hex)
    monkeypatch.setattr(cloud, "send", capture)
    with TestClient(app) as client:
        yield client, messages


def test_no_idle_connections(hosted):
    c, _ = hosted
    assert c.get("/health").status_code == 200
    assert app.state.pool.get_stats()["pool_size"] == 0
    assert c.get("/ready").status_code == 200


def test_message_idempotency(hosted):
    c, messages = hosted
    owner, shop, (r,) = group(c, 1)
    oid = ready(c, owner, shop)
    message, delay = messages.pop()
    assert delay == 0 and message["id"] == oid
    assert not pending(c, r)

    async def concurrent():
        await asyncio.gather(consume(message), consume(message))

    asyncio.run(concurrent())
    assert len(messages) == 1
    expiry, delay = messages.pop()
    assert 29 <= delay <= 30
    with pytest.raises(RetryAfter):
        asyncio.run(consume(expiry))
    offers = pending(c, r)
    assert len(offers) == 1
    assert accept(c, r, offers[0]) == 200
    asyncio.run(consume(expiry))
    assert not messages
    assert change(c, r, oid, "PICKED_UP") == 200
    assert change(c, r, oid, "DELIVERED") == 200


def test_park_and_wake(hosted, monkeypatch):
    c, messages = hosted
    monkeypatch.setattr(cloud, "MAX_IDLE_ATTEMPTS", 1)
    owner, shop, (r,) = group(c, 1)
    ping(c, r, 0.2)
    oid = ready(c, owner, shop)
    asyncio.run(consume(messages.pop()[0]))
    assert not messages
    ping(c, r)
    asyncio.run(consume(messages.pop()[0]))
    assert pending(c, r)[0]["order_id"] == oid
    assert change(c, shop, oid, "CANCELLED") == 200
    asyncio.run(consume(messages.pop()[0]))
    assert not messages and not pending(c, r)


def test_rejected_publication_rolls_back(hosted, monkeypatch):
    c, messages = hosted
    owner, shop, _ = group(c)
    oid = c.post(
        "/api/orders",
        headers=headers(owner) | {"Idempotency-Key": "new"},
        json={
            "restaurant_id": shop["id"],
            "total": 500,
            "dropoff": {"lat": 0, "lng": 0},
        },
    ).json()["id"]
    assert (
        c.post(f"/api/eval/orders/{oid}/pay", headers=headers(owner)).status_code == 200
    )
    assert change(c, shop, oid, "ACCEPTED") == 200

    async def fail(*args, **kwargs):
        raise TimeoutError

    with monkeypatch.context() as m:
        m.setattr(cloud, "send", fail)
        assert change(c, shop, oid, "READY") == 503
    assert query("SELECT status FROM orders WHERE id=%s", oid) == "ACCEPTED"
    assert change(c, shop, oid, "READY") == 200
    assert messages


def test_shared_buckets(hosted):
    c, _ = hosted
    key = uuid4()
    first = SharedLimits(app.state.pool)
    other = SharedLimits(app.state.pool)
    c.portal.call(first.check, "test", key, 1)
    with pytest.raises(HTTPException) as exc:
        c.portal.call(other.check, "test", key, 1)
    assert exc.value.status_code == 429
