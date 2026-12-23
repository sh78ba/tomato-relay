"""Tool selection may use a model. Only server-side facts enter the answer."""

import logging
import math
import os
import re
import time
from collections import Counter
from uuid import UUID

import httpx
from fastapi import APIRouter, Request
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from .actors import User
from .auth import authorize
from .tracking import FACTS, TERMINAL, facts, snapshot, stale

router = APIRouter(tags=["Support"])
log = logging.getLogger("uvicorn.error")


class Question(BaseModel, extra="forbid"):
    order_id: UUID
    question: str = Field(min_length=1, max_length=500, pattern=r"\S")


def get_order_status(row):
    return row["status"]


def get_tracking_eta(row):
    return snapshot(row)


def classify_delay(row):
    status = row["status"]
    if status in TERMINAL:
        return "closed"
    if status == "PLACED" and not row["paid_at"]:
        return "awaiting_payment"
    if row["rider_id"] and stale(row):
        return "stale_gps"
    start = row["since"]
    if status == "PLACED":
        start = row["paid_at"]
    if status == "READY" and row["rider_id"]:
        start = row["assigned_at"]
    if start is None:
        return "unknown"
    minutes = (row["observed_at"] - start).total_seconds() / 60
    if status == "PLACED" and minutes >= 5:
        return "restaurant_acceptance"
    if status == "ACCEPTED" and minutes >= 20:
        return "kitchen_delay"
    if status == "READY":
        if not row["rider_id"] and minutes >= 2:
            return "dispatch_wait"
        if row["rider_id"] and minutes >= 10:
            return "pickup_wait"
    if status == "PICKED_UP" and minutes >= 30:
        return "long_transit"
    return "within_threshold"


REASONS = {
    "closed": "This order is closed.",
    "awaiting_payment": "Payment has not been confirmed.",
    "stale_gps": "There is no fresh rider location. I cannot verify a delay.",
    "restaurant_acceptance": "At least 5 minutes have passed since payment without restaurant acceptance.",
    "kitchen_delay": "The restaurant accepted at least 20 minutes ago and has not marked the order ready.",
    "dispatch_wait": "The order has been ready for at least 2 minutes without a rider assignment.",
    "pickup_wait": "A rider was assigned at least 10 minutes ago and pickup is still pending.",
    "long_transit": "The order has been in transit for at least 30 minutes.",
    "within_threshold": "The current stage has not exceeded its delay threshold.",
    "unknown": "There is not enough timing data to confirm a delay.",
}
TOOLS = {
    "get_order_status": get_order_status,
    "get_tracking_eta": get_tracking_eta,
    "classify_delay": classify_delay,
}

# Small local multinomial Naive Bayes intent router.
EXAMPLES = {
    "get_tracking_eta": "where is my order where rider location track delivery eta when when will arrive arrival how far time left driver map coming",
    "classify_delay": "why is my order late why delay delayed taking so long slow waiting overdue reason still stuck late",
    "get_order_status": "what is my order status update state paid cancelled delivered accepted ready payment",
}


def words(text):
    return re.findall("[a-z]+", text.lower())


COUNTS = {name: Counter(words(samples)) for name, samples in EXAMPLES.items()}
VOCAB = set().union(*COUNTS.values())


def local_tool(question):
    tokens = [w for w in words(question) if w in VOCAB]
    if not tokens:
        return "get_order_status"

    def likelihood(name):
        counts = COUNTS[name]
        return sum(
            math.log((counts[w] + 1) / (counts.total() + len(VOCAB))) for w in tokens
        )

    return max(COUNTS, key=likelihood)


async def choose(question):
    url = os.getenv("SUPPORT_MODEL_URL")
    model = os.getenv("SUPPORT_MODEL")
    if url and model:
        try:
            tools = [
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "parameters": {
                            "type": "object",
                            "properties": {},
                            "additionalProperties": False,
                        },
                    },
                }
                for name in TOOLS
            ]
            headers = {}
            if key := os.getenv("SUPPORT_API_KEY"):
                headers["Authorization"] = "Bearer " + key
            async with httpx.AsyncClient(timeout=3) as client:
                response = await client.post(
                    url,
                    headers=headers,
                    json={
                        "model": model,
                        "messages": [
                            {
                                "role": "system",
                                "content": "Choose the appropriate order support tool. Never supply arguments.",
                            },
                            {"role": "user", "content": question},
                        ],
                        "tools": tools,
                        "tool_choice": "required",
                    },
                )
                response.raise_for_status()
                name = response.json()["choices"][0]["message"]["tool_calls"][0][
                    "function"
                ]["name"]
                if isinstance(name, str) and name in TOOLS:
                    return name, "provider"
        except (httpx.HTTPError, ValueError, TypeError, IndexError, KeyError):
            log.warning("Support provider unavailable, using local classifier")
        return local_tool(question), "fallback"
    return local_tool(question), "local"


@router.post("/api/support/ask")
async def ask(body: Question, user: User, request: Request):
    """Ask about your own order. The model can select tools but cannot write status or ETA."""
    authorize(user, "customer")
    pool = request.app.state.pool
    row = await facts(pool, body.order_id, user.id)
    start = time.monotonic()
    tool, mode = await choose(body.question)
    if mode != "local":
        row = await facts(pool, body.order_id, user.id)
    # All answers include verified status and structured evidence, even on a misclassification.
    calls = list(dict.fromkeys([tool, *TOOLS]))
    results = {name: TOOLS[name](row) for name in calls}
    status = results["get_order_status"]
    state = results["get_tracking_eta"]
    reason = results["classify_delay"]
    answer = [f"Order status: {status}."]
    if tool == "classify_delay" or reason in ("awaiting_payment", "stale_gps"):
        answer.append(REASONS[reason])
    if state["location"] and tool == "get_tracking_eta":
        loc = state["location"]
        answer.append(f"Rider at {loc['lat']:.5f}, {loc['lng']:.5f}.")
    elif status == "READY" and not row["rider_id"]:
        answer.append("Waiting for a rider to accept.")
    if state["eta_minutes"] is not None:
        answer.append(f"Estimated arrival in about {state['eta_minutes']} min.")
    elif status not in TERMINAL:
        answer.append("No reliable ETA yet.")
    if tool == "get_order_status":
        answer.append("Ask where your order is or why it is late for more detail.")
    log.info(
        "support mode=%s tools=%s ms=%.1f",
        mode,
        ",".join(calls),
        (time.monotonic() - start) * 1000,
    )
    return {
        "order_id": body.order_id,
        "status": status,
        "answer": " ".join(answer),
        "delay_reason": reason,
        "eta_seconds": state["eta_seconds"],
        "tools": calls,
        "mode": mode,
    }


@router.get("/api/admin/analytics")
async def analytics(user: User, request: Request):
    """Aggregate active stages and delay reasons without exposing customer details."""
    authorize(user, "admin")
    async with (
        request.app.state.pool.connection() as db,
        db.cursor(row_factory=dict_row) as cur,
    ):
        await cur.execute(FACTS + " WHERE o.status NOT IN ('DELIVERED','CANCELLED')")
        rows = await cur.fetchall()
        await cur.execute("""
        SELECT count(*) AS riders,
          count(*) FILTER (WHERE last_seen>now()-interval '60 seconds') AS online,
          count(*) FILTER (WHERE last_seen>now()-interval '60 seconds' AND capacity>
            (SELECT count(*) FROM orders WHERE rider_id=r.id AND status IN ('READY','PICKED_UP'))+
            (SELECT count(*) FROM offers WHERE rider_id=r.id AND status='PENDING' AND expires_at>now())) AS available
        FROM actors r WHERE role='rider'""")
        riders = await cur.fetchone()
    return {
        "active_orders": len(rows),
        "stages": Counter(row["status"] for row in rows),
        "delay_reasons": Counter(classify_delay(row) for row in rows),
        **riders,
    }
