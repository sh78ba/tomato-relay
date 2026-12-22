import hmac
import os
import re
import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from .actors import User
from .auth import authorize
from .orders import Order, event, fetch_order, view

router = APIRouter(prefix="/api", tags=["Payments"])


class PaymentData(BaseModel, extra="forbid"):
    order_id: UUID
    amount: int = Field(strict=True, gt=0, le=10**10)


class Payment(BaseModel, extra="forbid"):
    id: str = Field(min_length=1, max_length=200, pattern=r"^[!-~]+$")
    type: Literal["payment.succeeded"]
    data: PaymentData


def signature(raw: bytes, timestamp: int) -> str:
    key = os.getenv("PAYMENT_WEBHOOK_SECRET")
    if not key:
        raise HTTPException(503, "Webhook signing is not configured")
    message = str(timestamp).encode() + b"." + raw
    return hmac.digest(key.encode(), message, "sha256").hex()


def sign(raw: bytes) -> str:
    now = int(time.time())
    return f"t={now},v1={signature(raw, now)}"


async def process(request: Request, payment: Payment, raw: bytes, header: str) -> Order:
    parts = re.fullmatch(r"t=([1-9][0-9]{0,11}),v1=([a-fA-F0-9]{64})", header)
    if not parts or abs(int(time.time()) - int(parts[1])) > 300:
        raise HTTPException(401, "Missing, malformed or expired signature")
    if not hmac.compare_digest(signature(raw, int(parts[1])), parts[2].lower()):
        raise HTTPException(401, "Invalid signature")
    data = payment.data
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        row = await fetch_order(cur, data.order_id, lock=True)
        if row["paid_at"] or row["status"] != "PLACED":
            raise HTTPException(409, "Order already paid or closed")
        if row["total"] != data.amount:
            raise HTTPException(409, "Payment amount mismatch")
        await cur.execute(
            """INSERT INTO payment_events(event_id,order_id,amount)
            VALUES(%s,%s,%s) ON CONFLICT DO NOTHING""",
            (payment.id, data.order_id, data.amount),
        )
        if cur.rowcount != 1:
            raise HTTPException(409, "Duplicate payment event")
        row = await (
            await cur.execute(
                "UPDATE orders SET paid_at=clock_timestamp() WHERE id=%s RETURNING *",
                (data.order_id,),
            )
        ).fetchone()
        await event(cur, data.order_id, "PAID")
        return view(row)


@router.post("/payments/webhook")
async def webhook(
    request: Request,
    payment: Payment,
    x_signature: Annotated[
        str,
        Header(
            alias="X-Signature", description="t=<unix seconds>,v1=<hex HMAC-SHA256>"
        ),
    ] = "",
) -> Order:
    """Verify timestamp plus a dot plus the exact raw request body. Replays return 409."""
    return await process(request, payment, await request.body(), x_signature)


@router.post("/eval/orders/{id}/pay")
async def simulate(id: UUID, request: Request, user: User) -> Order:
    """Evaluation only. Sign the authenticated customer's stored quote server-side."""
    if os.getenv("ENABLE_EVAL", "false").lower() != "true":
        raise HTTPException(404, "Evaluation disabled")
    authorize(user, "customer")
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        row = await fetch_order(cur, id)
        authorize(user, "customer", row["customer_id"])
    payment = Payment(
        id=str(uuid4()),
        type="payment.succeeded",
        data=PaymentData(order_id=id, amount=row["total"]),
    )
    raw = payment.model_dump_json().encode()
    return await process(request, payment, raw, sign(raw))


if __name__ == "__main__":
    import sys

    print(sign(sys.stdin.buffer.read()))
