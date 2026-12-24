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
    Jobs --> Worker
```

Migration 002 creates one orders row per customer and key. A conflict waits for the winning insert. A separate read compares the immutable restaurant, total and drop-off fields. Reconstructing the original creation response avoids an extra response table. If editable orders are added later, store the original snapshot separately.

Each checkout creates a dormant dispatch_jobs row and a PLACED event in the same transaction. Status changes lock the job then the order, validate the caller and current state, and append a timestamped event. READY sets due_at in this transaction. Cancellation clears due_at and records REFUND_PENDING when paid. There is no rider selection in HTTP. Cancellation closes pending offers and excludes the order from active load.

A signed payment locks the order before checking status and amount. Unique event IDs prevent replay across orders and unique order IDs prevent two successful receipts. Receipt, paid_at and PAID event commit together. If cancellation wins the lock, payment is rejected. If payment wins, cancellation records refund review. The payment path never acquires a job lock.

## Day 3 dispatch

```mermaid
sequenceDiagram
    participant API
    participant DB as PostgreSQL
    participant W as Async worker
    participant R as Rider
    API->>DB: Commit READY and job due time together
    W->>DB: Claim due job with SKIP LOCKED
    W->>DB: Find nearest eligible rider and lock rider row
    W->>DB: Recheck capacity, insert pending offer, schedule expiry
    R->>API: Poll offers
    alt Rider accepts in time
        API->>DB: Lock job, order, rider, offer
        API->>DB: Check deadline and load, assign rider and stop job
    else Offer expires
        W->>DB: Expire offer and select next eligible rider
    end
```

### Why two workers cannot overbook

A job row serializes dispatch, status changes and acceptance for an order. The single rider_id on orders holds its assignment. Migration 003 adds partial unique indexes for one pending and one accepted offer per order. Workers take a rider row lock before reserving a slot. A fresh statement under READ COMMITTED counts active READY and PICKED_UP assignments plus pending offers whose expiry is in the future. Two workers selecting the same rider serialize here. A worker that loses the last slot reschedules its job.

Acceptance takes locks in job → order → rider → offer order. It checks load excluding its own reservation, then compares expiry to clock_timestamp() in the update. A transaction started before expiry can therefore lose the offer while waiting. Acceptance, the rider ID, the assignment event and job deactivation commit together. A crash rolls back partial work. The persisted due time drives recovery after a restart.

### Location writes and retry policy

Each rider has a single PostGIS geography point and server timestamp on actors. Pings overwrite the row instead of appending history. The partial GiST index supports ST_DWithin around the restaurant. Search excludes stale riders at 60 seconds, then prefers untried eligible riders by distance and UUID. After all candidates have been tried, the oldest previous offer has priority with a two-second cooldown. The default radius is 5 km. Idle workers poll every 250 ms. Jobs without capacity retry in one to three seconds.

At five-second intervals 100 riders produce about 20 writes per second. This is an estimate. Each write updates the spatial index and can contend with a short rider lock. Measure write latency, queue age and the spatial query plan before moving location writes to a dedicated store. The heartbeat fails readiness after 15 seconds without a successful worker iteration. Admin metrics currently aggregate the event history on demand.

## Day 4 tracking and support

```mermaid
flowchart LR
    GPS[Rider ping] --> DB[(PostgreSQL)]
    Update[Order update] --> DB
    DB -->|NOTIFY after commit| Gateway[Listener per API process]
    Gateway -->|Wake matching streams| Snap[Customer snapshot]
    Snap -->|SSE| Browser[Map and timeline]
    Question --> Auth[Verify customer and ownership]
    Auth --> Router[Local classifier or provider]
    Router --> Tools[Scoped read tools]
    DB --> Tools
    Tools --> Answer[Server-rendered facts]
    Tools --> Ops[Delay classifications]
```

Migration 004 emits only order UUIDs. The actor trigger looks up active assignments through the active load index. Each process holds one dedicated LISTEN connection. Each customer subscription has a single wake-up flag. Slow readers coalesce updates, so a snapshot always reflects current state and intermediate updates may be skipped. Order history remains in order_events. No streaming client holds a pool connection between reads.

The gateway checks ownership before opening a stream, registers before its initial snapshot and rechecks on each refresh. On listener recovery it wakes all local subscribers. A timed refresh covers missed notifications and expires stale GPS even without a ping. Every connection has its own sequence. Reconnect starts from current state. A terminal order hides location and closes the stream. A 15-second network send timeout limits blocked clients.

Tracking and support share a query for order fields, pickup geography, last rider fix and transition times. Haversine distance drives ETA. The map projects the coordinates into Web Mercator and draws a straight line. Geographic distance underestimates detours and does not model traffic.

Support checks ownership before any external request. A local bag-of-words model uses smoothed token frequencies from small example sets. An optional model may choose one of three tool names. Provider text and arguments never enter SQL or set facts. The selected tool runs first, then the remaining tools supply structured evidence. The server formats the response. Admin analytics uses the same delay classifier across active orders, so aggregation cost grows with the active set. The dashboard is a point-in-time view.


## Day 5 dispatch policies

A restaurant with three or more unassigned READY orders triggers a second search up to twice the base radius if the primary search finds no rider. Rate, freshness and capacity constraints are unchanged. The offer records whether this expanded search was used. Demand is per restaurant, not a city-wide forecast.

Migration 005 defines a view of pairs with the same restaurant, one capacity-two rider, two active assignments and destinations within one kilometre of each other. Among equally distant candidates, an existing compatible READY assignment wins a tie. Both orders retain independent state transitions. The dashboard suggests oldest order first. A second stop's estimate includes the first destination while both are active. This sequence is advisory and does not enforce physical delivery order.

The token buckets in app/limits.py refill using a monotonic clock. They are scoped to a single process and reset at restart. Use a shared limiter or gateway for a multi-instance deployment. Each additional instance needs pool capacity plus one LISTEN connection. Dispatch workers can share PostgreSQL because claims and updates use database locks. Partition or archive terminal event history and aggregate analytics incrementally if admin queries become expensive.

## Vercel and Neon

In Vercel mode an order transition locks the job and updates its due time. It publishes an order ID and that exact timestamp before committing. The subscriber locks the same job, so a fast delivery must wait for the transition to finish. If publishing fails, the update rolls back and the caller receives an error. A publication that survived a rollback has a mismatched timestamp and does nothing. This avoids a gap between committing READY and sending a wake-up, at the cost of waiting on a bounded queue call while holding locks. The HTTP route never performs the rider search.

The subscriber handles one job. It checks the timestamp after obtaining the lock, requests redelivery if early, then uses the same spatial search, reservations and expiry checks as Docker. Before committing an offer it schedules a delayed message for the offer deadline. A late callback cannot extend the rider's acceptance window. Acceptance or cancellation clears due_at, making old messages harmless. A failed subscriber rolls back for queue retry. After four searches without available riders the job parks. Location updates or slot release re-arm up to two nearby waiting orders using SKIP LOCKED. There is no periodic recovery sweep. If a queue loses a message or exhausts retries, inspect overdue jobs and queue logs before replaying the matching message.

Hosted API processes have a lazy pool of up to five connections. A subscriber opens at most one. Runtime prepared statements are disabled for transaction pooling. Alembic uses the direct URL. Shared rate limits use a PostgreSQL upsert for atomic refill and debit. The hosted tracking gateway reads state on demand once per second per active stream, then rotates the connection after 240 seconds. The browser reconnects and receives a complete snapshot. This saves idle compute and adds database reads and up to roughly one polling interval of tracking delay. A long-running open demo can still consume database and function quotas.
