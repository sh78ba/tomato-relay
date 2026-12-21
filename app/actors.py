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
    if os.getenv("ENABLE_EVAL", "false").lower() != "true":
        raise HTTPException(404, "Evaluation disabled")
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
                INSERT INTO actors(id,role,capacity,position,last_seen)
                VALUES (%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,
                    CASE WHEN %s THEN now() END)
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
