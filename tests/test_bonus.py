"""Bonus features use isolated actors so other test runs cannot claim their offers."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_dispatch import accept, group, path, ping, ready, wait_for
from test_orders import change, headers

from app.main import app
from app.tracking import snapshot


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ENABLE_EVAL", "true")
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", uuid4().hex)
    with TestClient(app) as c:
        yield c


def test_surge(client):
    c = client
    customer, shop, (r,) = group(c, 1)
    ping(c, r, 0.06)
    orders = [ready(c, customer, shop) for _ in range(3)]
    offer = wait_for(c, r)[0]
    assert c.get(path(r) + "/dashboard", headers=headers(r)).json()["offers"][0][
        "surge"
    ]
    assert accept(c, r, offer) == 200
    for oid in orders:
        assert change(c, shop, oid, "CANCELLED") == 200


def test_batch_tie_break(client):
    c = client
    customer, shop, riders = group(c, 2, 2)
    other, chosen = sorted(riders, key=lambda r: r["id"])
    ping(c, other, 0.01)
    first = ready(c, customer, shop)
    assert accept(c, chosen, wait_for(c, chosen)[0]) == 200
    ping(c, other)
    second = ready(c, customer, shop)
    assert accept(c, chosen, wait_for(c, chosen)[0]) == 200
    state = c.get(path(chosen) + "/dashboard", headers=headers(chosen)).json()
    assert state["route"] == [
        {"order_id": first, "stop_number": 1},
        {"order_id": second, "stop_number": 2},
    ]
    third = ready(c, customer, shop)
    assert wait_for(c, other)[0]["order_id"] == third
    for oid in (first, second, third):
        assert change(c, shop, oid, "CANCELLED") == 200


def test_second_stop_eta_is_private():
    now = datetime.now(UTC)
    row = dict(
        id=uuid4(),
        rider_id=uuid4(),
        lat=0,
        lng=0,
        shop_lat=0,
        shop_lng=0,
        dropoff={"lat": 0, "lng": 0.002},
        other_stop={"lat": 0.002, "lng": 0},
        paid_at=now,
        last_seen=now,
        observed_at=now,
        status="PICKED_UP",
    )
    result = snapshot(row | {"stop_number": 2})
    assert result["eta_seconds"] > snapshot(row | {"stop_number": 1})["eta_seconds"]
    assert "other_stop" not in result


def test_rate_limit(client):
    c = client
    customer, shop, (r,) = group(c, 1)
    oid = ready(c, customer, shop)

    def ask():
        return c.post(
            "/api/support/ask",
            headers=headers(customer),
            json={"order_id": oid, "question": "?"},
        )

    for _ in range(30):
        assert ask().status_code == 200
    response = ask()
    assert response.status_code == 429 and int(response.headers["Retry-After"]) >= 1
    assert response.json()["error"]["code"] == "rate_limited"
    assert c.get("/api/me", headers=headers(customer)).status_code == 200
    assert change(c, shop, oid, "CANCELLED") == 200
