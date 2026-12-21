# Tomato Live architecture

## Day 1 implementation

```mermaid
flowchart LR
    Browser -->|HTML, CSS, JS| API[FastAPI]
    Evaluator -->|POST /api/eval/actors| API
    Browser -->|Bearer JWT| API
    API --> Auth[JWT and ownership checks]
    API --> Pool[Psycopg async pool]
    Auth --> Pool
    Pool --> DB[(PostgreSQL + PostGIS)]
    Alembic --> DB
```

One Uvicorn process serves static files and JSON. Startup runs migrations and checks the signing key. The lifespan handler owns a pool of 1–12 database connections. Each request gets a generated ID. Application logs include timing and status without headers or request bodies.

## Data model

Migration 001 creates actors. Each row has a UUID primary key, role, creation time, optional geography point and last-seen timestamp. Only riders have positive capacity. Fixture positions start at the supplied longitude and latitude. A partial GiST index covers rider points. Fixture provisioning uses a single transaction, so a failed insert rolls back the whole batch.

## Access and trade-offs

Evaluation mode creates three non-admin roles. A private CLI creates admins. A protected request verifies the signed token, issuer and expiration, then checks the subject and role against the database. The extra lookup means deleting an actor immediately invalidates access. Every profile read also checks the requested role and ID. Demo credentials live in browser memory and disappear on refresh.

Serving the UI from the API keeps a single origin. Local PostGIS uses emulation on ARM. The public evaluation route is for isolated test environments only. Limit fixture traffic and add a cleanup policy before sustained public use.

## Planned work

See PLAN.md for order state, payments, dispatch locking and tracking. READY will enqueue work in the same transaction as the status update. A separate worker will claim jobs and reserve rider capacity. Tracking will consume committed updates. These paths have no Day 1 implementation.
