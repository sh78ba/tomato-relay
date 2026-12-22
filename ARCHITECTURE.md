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

## Day 2 transactions

```mermaid
flowchart LR
    Customer -->|Idempotency-Key| Checkout
    Checkout --> Orders[(orders)]
    Provider -->|raw body and signature| Verifier
    Verifier --> Receipts[(payment_events)]
    Verifier --> Orders
    Restaurant -->|status| State[Transition checks]
    State --> Orders
    State --> Jobs[(dispatch_jobs)]
    State --> History[(order_events)]
    Jobs -. Day 3 .-> Worker
```

Migration 002 creates one orders row per customer and key. A conflict waits for the winning insert. A separate read compares the immutable restaurant, total and drop-off fields. Reconstructing the original creation response avoids an extra response table. If editable orders are added later, store the original snapshot separately.

Each checkout creates a dormant dispatch_jobs row and a PLACED event in the same transaction. Status changes lock the job then the order, validate the caller and current state, and append a timestamped event. READY sets due_at in this transaction. Cancellation clears due_at and records REFUND_PENDING when paid. There is no rider selection in HTTP. The Day 3 worker must share the lock order and handle offer release on cancellation.

A signed payment locks the order before checking status and amount. Unique event IDs prevent replay across orders and unique order IDs prevent two successful receipts. Receipt, paid_at and PAID event commit together. If cancellation wins the lock, payment is rejected. If payment wins, cancellation records refund review. The payment path never acquires a job lock.

## Planned work

See PLAN.md for the worker, capacity reservations, location ingestion, tracking and support.
