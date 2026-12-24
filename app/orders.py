from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import cloud
from .actors import Point, User
from .auth import Identity, authorize

router = APIRouter(prefix="/api/orders", tags=["Orders"])
Status = Literal["PLACED", "ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"]


class Checkout(BaseModel, extra="forbid"):
    restaurant_id: UUID
    total: int = Field(
        strict=True, gt=0, le=10**10, description="Mock quote in minor currency units"
    )
    dropoff: Point


class Change(BaseModel, extra="forbid"):
    status: Status


class Order(BaseModel):
    id: UUID
    customer_id: UUID
    restaurant_id: UUID
    rider_id: UUID | None
    total: int
    dropoff: Point
    status: Status
    created_at: datetime
    paid_at: datetime | None
    refund_pending: bool = False


def view(row) -> Order:
    return Order(
        **row,
        refund_pending=row["status"] == "CANCELLED" and row["paid_at"] is not None,
    )


async def event(cur, order_id, kind, actor_id=None):
    await cur.execute(
        "INSERT INTO order_events(order_id,kind,actor_id) VALUES(%s,%s,%s)",
        (order_id, kind, actor_id),
    )


async def fetch_order(cur, order_id: UUID, *, lock=False):
    sql = "SELECT * FROM orders WHERE id=%s"
    if lock:
        sql += " FOR UPDATE"
    row = await (await cur.execute(sql, (order_id,))).fetchone()
    if not row:
        raise HTTPException(404, "Order not found")
    return row


def check_read(row, user: Identity):
    if user.role != "admin" and row.get(user.role + "_id") != user.id:
        raise HTTPException(403, "Access denied")


@router.post("", status_code=201)
async def checkout(
    body: Checkout,
    request: Request,
    user: User,
    key: Annotated[
        str,
        Header(
            alias="Idempotency-Key", min_length=1, max_length=200, pattern=r"^[!-~]+$"
        ),
    ],
) -> Order:
    """Identical customer/key retries return the original PLACED snapshot."""
    authorize(user, "customer")
    point = body.dropoff.model_dump()
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        if not await (
            await cur.execute(
                """SELECT 1 FROM actors shop JOIN actors customer
                   ON shop.demo_id IS NOT DISTINCT FROM customer.demo_id
                   WHERE shop.id=%s AND shop.role='restaurant' AND customer.id=%s""",
                (body.restaurant_id, user.id),
            )
        ).fetchone():
            raise HTTPException(404, "Restaurant not found")
        row = await (
            await cur.execute(
                """
            INSERT INTO orders(id,customer_id,restaurant_id,total,dropoff,idempotency_key)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (customer_id,idempotency_key) DO NOTHING RETURNING *
        """,
                (uuid4(), user.id, body.restaurant_id, body.total, Jsonb(point), key),
            )
        ).fetchone()
        if row:
            await cur.execute(
                "INSERT INTO dispatch_jobs(order_id) VALUES(%s)", (row["id"],)
            )
            await event(cur, row["id"], "PLACED", user.id)
        else:
            # A separate statement sees the winning insert after a concurrent commit.
            row = await (
                await cur.execute(
                    "SELECT * FROM orders WHERE customer_id=%s AND idempotency_key=%s",
                    (user.id, key),
                )
            ).fetchone()
            if (row["restaurant_id"], row["total"], row["dropoff"]) != (
                body.restaurant_id,
                body.total,
                point,
            ):
                raise HTTPException(
                    409, "Idempotency key reused for different checkout"
                )
            row.update(status="PLACED", paid_at=None, rider_id=None)
        return view(row)


@router.get("")
async def recent(request: Request, user: User) -> list[Order]:
    """The most recent 100 orders for this customer or restaurant."""
    if user.role not in ("customer", "restaurant"):
        raise HTTPException(403, "Access denied")
    column = "customer_id" if user.role == "customer" else "restaurant_id"
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        await cur.execute(
            f"SELECT * FROM orders WHERE {column}=%s ORDER BY created_at DESC LIMIT 100",
            (user.id,),
        )
        return [view(row) for row in await cur.fetchall()]


@router.get("/{id}")
async def get_order(id: UUID, request: Request, user: User) -> Order:
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        row = await fetch_order(cur, id)
        check_read(row, user)
        return view(row)


def check_transition(row, user: Identity, target: Status):
    check_read(row, user)
    current = row["status"]
    if target == "CANCELLED":
        if user.role == "rider":
            raise HTTPException(403, "Riders cannot cancel orders")
        if current not in ("PLACED", "ACCEPTED", "READY") or (
            user.role == "customer" and current != "PLACED"
        ):
            raise HTTPException(409, "Cancellation window closed")
        return
    if target == "PLACED":
        raise HTTPException(409, "Cannot return to PLACED")
    if target in ("ACCEPTED", "READY"):
        authorize(user, "restaurant", row["restaurant_id"])
    else:
        authorize(user, "rider", row["rider_id"])
    if not row["paid_at"]:
        raise HTTPException(409, "Payment required")
    next_state = {
        "PLACED": "ACCEPTED",
        "ACCEPTED": "READY",
        "READY": "PICKED_UP",
        "PICKED_UP": "DELIVERED",
    }
    if next_state.get(current) != target:
        raise HTTPException(409, "Illegal order transition")


@router.post("/{id}/status")
async def transition(id: UUID, body: Change, request: Request, user: User) -> Order:
    """Restaurant accepts paid orders and marks READY. Only the assigned rider can pick up or deliver."""
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        # Keep the same job -> order lock order as the dispatch worker.
        await cur.execute(
            "SELECT order_id FROM dispatch_jobs WHERE order_id=%s FOR UPDATE", (id,)
        )
        row = await fetch_order(cur, id, lock=True)
        check_transition(row, user, body.status)
        if row["rider_id"]:
            await cur.execute(
                "SELECT id FROM actors WHERE id=%s FOR NO KEY UPDATE",
                (row["rider_id"],),
            )
        row = await (
            await cur.execute(
                "UPDATE orders SET status=%s WHERE id=%s RETURNING *", (body.status, id)
            )
        ).fetchone()
        await event(cur, id, body.status, user.id)
        if body.status == "READY":
            await cur.execute(
                "UPDATE dispatch_jobs SET due_at=clock_timestamp() WHERE order_id=%s",
                (id,),
            )
            if request.app.state.hosted:
                await cloud.schedule(cur, id)
        elif body.status == "CANCELLED":
            await cur.execute(
                "UPDATE offers SET status='CANCELLED' WHERE order_id=%s AND status='PENDING'",
                (id,),
            )
            await cur.execute(
                "UPDATE dispatch_jobs SET due_at=NULL WHERE order_id=%s", (id,)
            )
            if row["paid_at"]:
                await event(cur, id, "REFUND_PENDING", user.id)
        if (
            request.app.state.hosted
            and body.status in ("CANCELLED", "DELIVERED")
            and row["rider_id"]
        ):
            await cloud.wake_waiting(cur, row["rider_id"])
        return view(row)
