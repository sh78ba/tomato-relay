import os
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .auth import Identity, Role, authorize, current, issue

router = APIRouter(prefix="/api", tags=["Identities"])
User = Annotated[Identity, Depends(current)]


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class Fixtures(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    riders: int = Field(ge=0, le=1000)
    restaurants: int = Field(ge=0, le=1000)
    customers: int = Field(ge=0, le=1000)
    near: Point
    rider_capacity: int = Field(default=2, ge=1, le=100)


class Login(BaseModel):
    id: UUID
    token: str


class Rider(Login):
    capacity: int


class Actors(BaseModel):
    riders: list[Rider]
    restaurants: list[Login]
    customers: list[Login]


@router.post("/eval/actors")
async def fixtures(body: Fixtures, request: Request) -> Actors:
    """Create test identities only when ENABLE_EVAL is true."""
    return await provision(body, request, None)


@router.post("/demo/actors")
async def demo(body: Fixtures, request: Request) -> Actors:
    """Keep browser demos separate from other dispatch traffic."""
    return await provision(body, request, uuid4())


async def provision(body: Fixtures, request: Request, demo_id: UUID | None) -> Actors:
    if os.getenv("ENABLE_EVAL", "false").lower() != "true":
        raise HTTPException(404, "Evaluation disabled")
    await request.app.state.limits.check(
        "fixtures", request.client.host if request.client else "unknown", 60
    )
    rows = []
    result = Actors(riders=[], restaurants=[], customers=[])
    roles: list[Role] = ["rider", "restaurant", "customer"]
    for role in roles:
        for _ in range(getattr(body, role + "s")):
            actor = Identity(id=uuid4(), role=role)
            token = issue(actor)
            capacity = body.rider_capacity if role == "rider" else None
            rows.append(
                (
                    actor.id,
                    role,
                    capacity,
                    body.near.lng,
                    body.near.lat,
                    role == "rider",
                    demo_id,
                )
            )
            if role == "rider":
                result.riders.append(
                    Rider(id=actor.id, token=token, capacity=body.rider_capacity)
                )
            elif role == "restaurant":
                result.restaurants.append(Login(id=actor.id, token=token))
            else:
                result.customers.append(Login(id=actor.id, token=token))
    if rows:
        async with request.app.state.pool.connection() as db, db.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO actors(id,role,capacity,position,last_seen,demo_id)
                VALUES (%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,
                    CASE WHEN %s THEN now() END,%s)
            """,
                rows,
            )
    return result


@router.get("/me")
async def me(user: User) -> Identity:
    return user


@router.get("/actors/{role}/{actor_id}")
async def profile(role: Role, actor_id: UUID, user: User) -> Identity:
    authorize(user, role, actor_id)
    return user


@router.get("/admin/actors")
async def counts(request: Request, user: User) -> dict[str, int]:
    authorize(user, "admin")
    async with request.app.state.pool.connection() as db:
        rows = await (
            await db.execute("SELECT role,count(*) FROM actors GROUP BY role")
        ).fetchall()
    return dict(rows)


@router.get("/admin/dispatch", tags=["Dispatch"])
async def dispatch_metrics(request: Request, user: User):
    """Current backlog and first-offer latency for orders ready in the last hour."""
    authorize(user, "admin")
    async with request.app.state.pool.connection() as db:
        cur = await db.execute("""
          WITH timing AS (
            SELECT order_id, min(occurred_at) FILTER (WHERE kind='READY') AS ready,
              min(occurred_at) FILTER (WHERE kind='OFFERED') AS offered
            FROM order_events WHERE kind IN ('READY','OFFERED') GROUP BY order_id
          )
          SELECT count(*) FILTER (WHERE j.due_at IS NOT NULL),
            coalesce(max(extract(epoch FROM now()-ready)) FILTER (WHERE j.due_at IS NOT NULL),0),
            percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM offered-ready))
              FILTER (WHERE ready>=now()-interval '1 hour' AND offered IS NOT NULL)
          FROM timing JOIN dispatch_jobs j USING(order_id)""")
        waiting, oldest, p95 = await cur.fetchone()
        return {
            "unassigned": waiting,
            "oldest_ready_seconds": float(oldest),
            "first_offer_p95_seconds": p95,
        }
