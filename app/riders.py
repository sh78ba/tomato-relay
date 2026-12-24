from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from psycopg.rows import dict_row
from pydantic import BaseModel

from . import cloud
from .actors import Point, User
from .auth import authorize
from .dispatch import AVAILABLE, lock_rider
from .orders import Order, event, fetch_order, view

router = APIRouter(prefix="/api/riders", tags=["Riders"])


class Location(Point):
    last_seen: datetime


@router.post("/{id}/location")
async def location(id: UUID, body: Point, user: User, request: Request) -> Location:
    """Replace the current geography point. Server time determines freshness."""
    authorize(user, "rider", id)
    async with request.app.state.pool.connection() as db:
        cur = await db.execute(
            """UPDATE actors SET position=ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,
              last_seen=clock_timestamp() WHERE id=%s RETURNING last_seen""",
            (body.lng, body.lat, id),
        )
        seen = (await cur.fetchone())[0]
        if request.app.state.hosted:
            async with db.cursor(row_factory=dict_row) as jobs:
                await cloud.wake_waiting(jobs, id)
        return Location(**body.model_dump(), last_seen=seen)


class Offer(BaseModel):
    offer_id: UUID
    order_id: UUID


class Offers(BaseModel):
    offers: list[Offer]


PENDING = """ FROM offers WHERE rider_id=%s AND status='PENDING'
    AND expires_at>clock_timestamp() ORDER BY expires_at"""


@router.get("/{id}/offers")
async def offers(id: UUID, user: User, request: Request) -> Offers:
    authorize(user, "rider", id)
    async with request.app.state.pool.connection() as db:
        cur = await db.execute("SELECT id,order_id" + PENDING, (id,))
        return Offers(
            offers=[Offer(offer_id=i, order_id=o) for i, o in await cur.fetchall()]
        )


@router.get("/{id}/dashboard")
async def dashboard(id: UUID, user: User, request: Request):
    """Richer browser view without altering the evaluation offers response."""
    authorize(user, "rider", id)
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        await cur.execute(
            """SELECT capacity,last_seen,clock_timestamp() AS server_time,
            last_seen>clock_timestamp()-interval '60 seconds' AS online FROM actors WHERE id=%s""",
            (id,),
        )
        state = await cur.fetchone()
        await cur.execute(
            "SELECT id AS offer_id,order_id,expires_at,surge" + PENDING, (id,)
        )
        state["offers"] = await cur.fetchall()
        await cur.execute(
            "SELECT * FROM orders WHERE rider_id=%s AND status IN ('READY','PICKED_UP') ORDER BY created_at",
            (id,),
        )
        state["orders"] = [view(row) for row in await cur.fetchall()]
        await cur.execute(
            """SELECT p.order_id,p.stop_number FROM paired_stops p
          JOIN orders o ON o.id=p.order_id WHERE o.rider_id=%s ORDER BY p.stop_number""",
            (id,),
        )
        state["route"] = await cur.fetchall()
        return state


@router.post("/{id}/offers/{offerId}/accept")
async def accept(id: UUID, offerId: UUID, user: User, request: Request) -> Order:
    """Lock job, order, rider and offer, then convert one live reservation to an assignment."""
    authorize(user, "rider", id)
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        await cur.execute(
            "SELECT order_id FROM offers WHERE id=%s AND rider_id=%s", (offerId, id)
        )
        ref = await cur.fetchone()
        if not ref:
            raise HTTPException(404, "Offer not found")
        oid = ref["order_id"]
        await cur.execute(
            "SELECT order_id FROM dispatch_jobs WHERE order_id=%s FOR UPDATE", (oid,)
        )
        row = await fetch_order(cur, oid, lock=True)
        await lock_rider(cur, id)
        await cur.execute(
            "SELECT status FROM offers WHERE id=%s FOR UPDATE", (offerId,)
        )
        status = (await cur.fetchone())["status"]
        if (
            status == "ACCEPTED"
            and row["rider_id"] == id
            and row["status"] != "CANCELLED"
        ):
            return view(row)
        if status != "PENDING" or row["status"] != "READY" or row["rider_id"]:
            raise HTTPException(409, "Offer is closed")
        await cur.execute(
            """SELECT id FROM actors r WHERE id=%(id)s
            AND last_seen>clock_timestamp()-interval '60 seconds' AND """
            + AVAILABLE,
            {"id": id, "exclude": offerId},
        )
        if not await cur.fetchone():
            raise HTTPException(409, "Rider is offline or full")
        await cur.execute(
            """UPDATE offers SET status='ACCEPTED'
            WHERE id=%s AND status='PENDING' AND expires_at>clock_timestamp()""",
            (offerId,),
        )
        if cur.rowcount != 1:
            raise HTTPException(409, "Offer expired")
        await cur.execute(
            "UPDATE orders SET rider_id=%s WHERE id=%s RETURNING *", (id, oid)
        )
        assigned = await cur.fetchone()
        await cur.execute(
            "UPDATE dispatch_jobs SET due_at=NULL WHERE order_id=%s", (oid,)
        )
        await event(cur, oid, "ASSIGNED", id)
        return view(assigned)
