"""JWT identities are checked against the database on every protected request."""

import os
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

import jwt
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

load_dotenv()
Role = Literal["customer", "rider", "restaurant", "admin"]
ISSUER = "tomato-live"
bearer = HTTPBearer(auto_error=False)


class Identity(BaseModel):
    id: UUID
    role: Role


def secret() -> str:
    key = os.environ.get("JWT_SECRET", "")
    if len(key) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 characters")
    return key


def issue(actor: Identity) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(actor.id),
            "role": actor.role,
            "iss": ISSUER,
            "iat": now,
            "exp": now + timedelta(hours=4),
        },
        secret(),
        algorithm="HS256",
    )


async def current(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Identity:
    if credentials is None:
        raise HTTPException(401, "Bearer token required")
    try:
        claims = jwt.decode(
            credentials.credentials,
            secret(),
            algorithms=["HS256"],
            issuer=ISSUER,
            options={"require": ["sub", "exp", "iat", "role"]},
        )
        request.state.expires = int(claims["exp"])
        actor = Identity(id=claims["sub"], role=claims["role"])
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
        raise HTTPException(401, "Invalid or expired token") from None
    path = request.url.path
    if path.endswith("/location"):
        await request.app.state.limits.check("location", actor.id, 120)
    elif path.endswith(("/offers", "/dashboard")):
        await request.app.state.limits.check("poll", actor.id, 600)
    elif path == "/api/support/ask":
        await request.app.state.limits.check("support", actor.id, 30)
    else:
        await request.app.state.limits.check("api", actor.id, 2400)
    async with request.app.state.pool.connection() as db:
        row = await (
            await db.execute("SELECT role FROM actors WHERE id=%s", (actor.id,))
        ).fetchone()
    if not row or row[0] != actor.role:
        raise HTTPException(401, "Unknown identity")
    return actor


def authorize(actor: Identity, role: Role, owner: UUID | None = None):
    if actor.role != role or (owner is not None and owner != actor.id):
        raise HTTPException(403, "Access denied")


if __name__ == "__main__":
    # Run privately on the server. No public admin creation endpoint.
    import psycopg

    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        admin = Identity(id=uuid4(), role="admin")
        db.execute("INSERT INTO actors(id,role) VALUES (%s,'admin')", (admin.id,))
    print(issue(admin))
