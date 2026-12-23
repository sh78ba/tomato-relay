from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from app.auth import ISSUER, secret
from app.main import app

payload = {
    "riders": 1,
    "restaurants": 1,
    "customers": 2,
    "near": {"lat": 12.97, "lng": 77.59},
    "rider_capacity": 2,
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ENABLE_EVAL", "true")
    with TestClient(app) as c:
        yield c


def auth(token):
    return {"Authorization": "Bearer " + token}


def error(response, status):
    assert response.status_code == status, response.text[:200]
    data = response.json()
    assert data["error"]["code"] and data["error"]["message"]
    assert data["request_id"] == response.headers["x-request-id"]


def test_ready(client):
    for url in ["/health", "/ready", "/", "/docs", "/openapi.json"]:
        assert client.get(url).status_code == 200
    error(client.get("/missing"), 404)


def test_auth(client):
    result = client.post("/api/eval/actors", json=payload)
    assert result.status_code == 200
    data = result.json()
    assert set(data) == {"restaurants", "riders", "customers"}
    assert data["riders"][0]["capacity"] == 2
    for key, actors in data.items():
        assert len(actors) == payload[key]
        for actor in actors:
            assert set(actor) == (
                {"id", "token", "capacity"} if key == "riders" else {"id", "token"}
            )
            headers = auth(actor["token"])
            profile = {"id": actor["id"], "role": key[:-1]}
            assert client.get("/api/me", headers=headers).json() == profile
            assert (
                client.get(
                    f"/api/actors/{key[:-1]}/{actor['id']}", headers=headers
                ).json()
                == profile
            )
            error(client.get("/api/admin/actors", headers=headers), 403)
    first, second = data["customers"]
    error(
        client.get(
            "/api/actors/customer/" + second["id"], headers=auth(first["token"])
        ),
        403,
    )
    error(
        client.get("/api/actors/rider/" + first["id"], headers=auth(first["token"])),
        403,
    )


def test_invalid_jwt(client):
    error(client.get("/api/me"), 401)
    error(client.get("/api/me", headers=auth("broken")), 401)
    claims = dict(sub=str(uuid4()), role="admin", iss=ISSUER, exp=1, iat=0)
    error(client.get("/api/me", headers=auth(jwt.encode(claims, secret()))), 401)
    claims["exp"] = 4102444800
    error(client.get("/api/me", headers=auth(jwt.encode(claims, secret()))), 401)
    error(client.get("/api/me", headers=auth(jwt.encode(claims, "x" * 48))), 401)


def test_flag(client, monkeypatch):
    monkeypatch.delenv("ENABLE_EVAL", raising=False)
    error(client.post("/api/eval/actors", json=payload), 404)


@pytest.mark.parametrize(
    "changes",
    [
        {"riders": -1},
        {"customers": True},
        {"near": {"lat": 91, "lng": 0}},
        {"rider_capacity": 0},
        {"admin": 1},
    ],
)
def test_validation(client, changes):
    error(client.post("/api/eval/actors", json=payload | changes), 422)


def test_admin(client):
    import os

    import psycopg

    from app.auth import Identity, issue

    admin = Identity(id=uuid4(), role="admin")
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        conn.execute("INSERT INTO actors(id,role) VALUES (%s,'admin')", (admin.id,))
        try:
            response = client.get("/api/admin/actors", headers=auth(issue(admin)))
            assert response.json()["admin"] >= 1
            metrics = client.get("/api/admin/dispatch", headers=auth(issue(admin)))
            assert metrics.json()["unassigned"] >= 0
            stats = client.get(
                "/api/admin/analytics", headers=auth(issue(admin))
            ).json()
            assert sum(stats["delay_reasons"].values()) == stats["active_orders"]
            assert 0 <= stats["available"] <= stats["online"] <= stats["riders"]
        finally:
            conn.execute("DELETE FROM actors WHERE id=%s", (admin.id,))
