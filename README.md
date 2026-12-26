# Tomato Live

[Live demo](https://tomato-relay.vercel.app/) · [API docs](https://tomato-relay.vercel.app/docs) · [Readiness](https://tomato-relay.vercel.app/ready)

A food delivery backend with a browser demo. Days 1–5 implement identity, evaluation fixtures, checkout, payments, order transitions, rider GPS ingestion, asynchronous dispatch, live customer tracking, tool-based support and admin analytics. The header illustration is static. The interactive tracker opens below the demo after checkout. See [the build plan](PLAN.md) and [architecture](ARCHITECTURE.md).

**Deployment modes** Docker uses a persistent worker and PostgreSQL notifications. [Vercel with Neon](#vercel-with-neon) uses push queues, database-backed rate limits and bounded tracking streams. API paths and actor roles are identical.

## Start locally

Install Docker with Compose and Python 3. Run these commands from the project root.

```sh
python3 setup_env.py
docker compose up --build -d --wait
curl -fsS http://localhost:8000/ready
```

Run setup only once. It creates a private .env with random local credentials and enables the sandbox. See [.env.example](.env.example) for settings. If .env exists, keep it and skip the first command. The database runs on localhost port 55439. The image uses amd64 emulation on Apple Silicon. Stop with `docker compose down`. The named database volume persists.

Open [the demo](http://localhost:8000/) and click **Start demo**. Select each role to verify the account with the API. Ending a session clears in-memory browser credentials. Tokens expire after four hours and demo actor rows remain in PostgreSQL.

## Test logins and API

[Swagger UI](http://localhost:8000/docs) provides interactive requests. Create isolated customer, rider and restaurant test logins with this request.

```sh
curl -sS http://localhost:8000/api/eval/actors \
  -H 'Content-Type: application/json' \
  -d '{"riders":1,"restaurants":1,"customers":1,"near":{"lat":12.97,"lng":77.59},"rider_capacity":2}'
```

Copy one returned token into **Authorize** and try GET /api/me. GET /api/actors/{role}/{actor_id} requires both fields to match the caller. Try the restaurant ID with the rider token to see a 403. GET /api/admin/actors returns counts for admins. Generate a private test admin with `docker compose exec api python -m app.auth`. Each invocation adds an admin. Keep all tokens private.

GET /health checks process liveness. GET /ready checks database connectivity, PostGIS, the offers table and worker heartbeat. API errors include error.code, error.message and request_id matching the X-Request-ID header.

## Delivery demo

Click **Start demo**, choose a quantity and destination, then **Place order** and **Simulate payment**. Select **Restaurant** to accept the paid order and mark it ready. Switch to **Customer** to see READY. Refresh reloads the current role's latest 100 orders. Choose **Rider**, then **Accept offer**, **Confirm pickup** and **Mark delivered**. Return to Customer to see DELIVERED. The page sends simulated GPS updates every five seconds even while you switch roles. Pause GPS to test going offline. After 60 seconds of silence, new offers stop. Accepted orders remain assigned.

Each browser session uses POST /api/demo/actors with a separate dispatch group. Automated clients should continue to use POST /api/eval/actors. Evaluation actors share the same city and can match across fixture requests.

Existing Day 1 setups need PAYMENT_WEBHOOK_SECRET in .env. Generate a random local value with `openssl rand -hex 32` and recreate the API container after saving it. Fresh setups generate this automatically. The mock checkout trusts a client quote in paise. Production pricing would require a server-side catalog.

### Order contract

Use the customer token from the fixture and substitute the restaurant UUID. These commands assume BASE=http://localhost:8000 and CUSTOMER_TOKEN and RESTAURANT_ID set in your shell.

```sh
curl -sS "$BASE/api/orders" -H "Authorization: Bearer $CUSTOMER_TOKEN" \
  -H 'Idempotency-Key: checkout-1' -H 'Content-Type: application/json' \
  -d "{\"restaurant_id\":\"$RESTAURANT_ID\",\"total\":25000,\"dropoff\":{\"lat\":12.978,\"lng\":77.64}}"
```

- POST /api/orders returns 201. Retrying an identical checkout with the same customer and key returns the original PLACED snapshot. A changed quote or destination returns 409. Use GET /api/orders/{id} for the current state.
- GET /api/orders lists the caller's customer or restaurant orders. Only the owning customer, restaurant, assigned rider and admins can read an individual order.
- POST /api/orders/{id}/status takes `{"status":"ACCEPTED"}` or another target. The restaurant advances a paid PLACED order to ACCEPTED then READY. Only an assigned rider can advance READY to PICKED_UP then DELIVERED.
- Customers may cancel PLACED orders. Restaurants and admins may cancel before pickup. Use CANCELLED as the target. Paid cancellations flag refund_pending for review. No real funds move.

### Payment verification

Set ORDER_ID to the checkout ID. From the project root with the local environment activated, sign the exact bytes you send. Use the order's total for amount and a new event ID for each payment.

```sh
body=$(printf '{"id":"evt-%s","type":"payment.succeeded","data":{"order_id":"%s","amount":25000}}' "$ORDER_ID" "$ORDER_ID")
sig=$(printf '%s' "$body" | python -m app.payments)
curl -sS "$BASE/api/payments/webhook" -H 'Content-Type: application/json' \
  -H "X-Signature: $sig" --data-binary "$body"
```

The webhook accepts a timestamp within 300 seconds and verifies HMAC-SHA256 over the Unix timestamp, a dot and the raw body. Invalid signatures return 401. Duplicates, closed orders and amount mismatches return 409. A successful payment records paid_at. The restaurant must still accept the order. The customer-only POST /api/eval/orders/{id}/pay action uses the same verifier with a server-signed event in evaluation mode.

## Rider API and worker

Run the application with Docker Compose as above. In Docker mode the FastAPI lifespan starts one queue worker per process. No separate worker command is required. GET /ready checks the database and the worker heartbeat. Set DISPATCH_RADIUS_METERS to change the default 5000 m radius.

Set RIDER_ID and RIDER_TOKEN from the same evaluation actor response. Repeat the location POST every five seconds. When the restaurant marks an order READY, poll the offers endpoint and set OFFER_ID from the returned offer_id.

```sh
rider="$BASE/api/riders/$RIDER_ID"
curl -sS "$rider/location" -H "Authorization: Bearer $RIDER_TOKEN" \
  -H 'Content-Type: application/json' -d '{"lat":12.97,"lng":77.59}'
curl -sS "$rider/offers" -H "Authorization: Bearer $RIDER_TOKEN"
curl -sS -X POST "$rider/offers/$OFFER_ID/accept" -H "Authorization: Bearer $RIDER_TOKEN"
```

- GET /api/riders/{id}/offers returns only live reservations in the required format `{"offers":[{"offer_id":"…","order_id":"…"}]}`.
- Accept within 30 seconds. A successful response has rider_id set and status READY. Repeating that acceptance returns the existing assignment while the order remains uncancelled. Expired and cancelled offers return 409. A rider cannot accept someone else's offer.
- Use POST /api/orders/{id}/status with the rider token for PICKED_UP then DELIVERED. Delivery or cancellation releases the slot. Pending offers also reserve capacity.
- GET /api/riders/{id}/dashboard supplies server time, deadlines, online state and active orders for the rider UI. GET /api/admin/dispatch reports unassigned jobs including pending offers, oldest READY age and p95 first-offer seconds for the last hour. The percentile is null before any qualifying offer.

## Tracking and support

Checkout opens the live tracker. Select **Track** on another customer order to change the subscription. After rider acceptance look below the role controls for a rider pin, delivery estimate and timeline. Leave the order in PICKED_UP for several five-second pings to see the rider advance. The street background loads from OpenStreetMap. The pins, straight-line path and text still work without tiles. Tile requests reveal the approximate map area to the tile service.

Use an owning customer token. Open the stream in one terminal and send rider updates from another.

```sh
curl -N -H "Authorization: Bearer $CUSTOMER_TOKEN" "$BASE/api/orders/$ORDER_ID/track"
```

GET /api/orders/{id}/track returns text/event-stream. Every connection starts with a snapshot. Each status, assignment or location event contains the full current state including order_id, status, paid, rider_id, location, pickup, dropoff, last_seen, stale, eta_seconds, eta_minutes, timestamp and a connection-local sequence. Reconnect to get fresh state after a dropped connection. Heartbeats arrive after 10 seconds of inactivity. The server closes terminal streams. Use a proxy with buffering disabled and idle timeout above 10 seconds. Docker uses LISTEN and requires a session-capable PostgreSQL URL. Vercel uses a one-second snapshot refresh only while a client is subscribed.

The ETA is a straight-line estimate at CITY_SPEED_KMH (22 by default). Before pickup it includes travel to the restaurant, PICKUP_SECONDS (120 by default) and travel to the destination. After pickup only the final leg remains. Offline, unassigned and terminal orders have no estimate. No road traffic data is used.

```sh
curl -sS "$BASE/api/support/ask" -H "Authorization: Bearer $CUSTOMER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"order_id\":\"$ORDER_ID\",\"question\":\"Why is it late?\"}"
```

POST /api/support/ask also accepts “Where is my order?”. It returns answer, status, delay_reason, eta_seconds, tools, mode and order_id. A small local Naive Bayes classifier selects the primary tool. The three tools get_order_status, get_tracking_eta and classify_delay use the authenticated order. The answer is formatted by the server. This is a narrow intent classifier with fixed responses, not general-purpose chat.

For optional hosted tool selection, configure SUPPORT_MODEL_URL with a complete compatible chat completions URL, SUPPORT_MODEL with the model ID and SUPPORT_API_KEY if needed. The provider receives the question text and tool definitions. Do not include private data in questions. Errors and invalid tool names fall back to local routing. No provider credentials are needed in local mode.

### Operations

Open **Ops** and paste the privately issued admin token to load a snapshot. GET /api/admin/analytics reports active orders by stage and reason, plus total, online and available rider counts across the database. GET /api/admin/dispatch supplies the backlog and first-offer metrics. Tokens are cleared from the input on submission.

Delay reasons are observations against stage thresholds. The thresholds are 5 minutes from payment to acceptance, 20 minutes for preparation, 2 minutes waiting for assignment, 10 minutes for pickup after assignment and 30 minutes in transit. Stale GPS takes precedence after 60 seconds. Awaiting payment, within-threshold, missing evidence and closed orders have separate labels. A label does not establish a cause such as traffic.

## Simulator and bonus features

With the local API running and the Python environment activated, run the following commands separately. Only load-test an isolated instance you control. Each profile provisions fresh synthetic actors, signs payments using PAYMENT_WEBHOOK_SECRET, moves riders every five seconds, polls offers, completes deliveries and samples one SSE stream per ten orders. Fixtures and order history remain in the database.

```sh
python simulator.py --audit
python simulator.py --orders 300 --riders 100 --seconds 120 --audit
python simulator.py --orders 6 --riders 2 --seconds 2 --hold --audit
```

The default creates 200 orders with 100 riders over 40 seconds. The second profile spreads 300 submissions over two minutes and then drains. The third holds four slots full before allowing deliveries. Use --url for another controlled instance. Omit --audit unless DATABASE_URL points to that same database. Audit replays committed assignment and delivery events and checks rider capacity. See [benchmark evidence](BENCHMARK.md) and [walkthrough notes](WALKTHROUGH.md).

- **Batching** combines two active orders from the same pickup when drop-offs are within 1 km and capacity is two. Create and pay for two orders to the same address, mark both ready and accept both. The rider dashboard shows suggested route stops. Delivery order is advisory.
- **Surge** doubles the default 5 km search radius when three or more READY orders await assignment at one restaurant and no nearby candidate is available. The rider dashboard identifies expanded offers.
- **Rate limits** use token buckets per Docker process or shared PostgreSQL buckets on Vercel. Per-minute refill and burst sizes are 60 for actor creation by IP, 120 for GPS per identity, 600 for rider polling, 30 for support and 2400 for other authenticated calls. A rejected request receives HTTP 429 with Retry-After. Limits reset on restart.

## Development checks

With the local database running and Python 3.12 installed, run these commands from the project root. The Docker build installs only the application section of requirements.txt. Keep the development tools below the `# Development only` marker. Use a dedicated development database because tests insert demo fixtures.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m ruff check --select E4,E7,E9,F,I,UP --target-version py312 app migrations tests setup_env.py simulator.py
python -m mypy app
# Stop the separate Docker worker while testing both modes on one database.
docker compose stop api
python -m pytest -q -o asyncio_default_fixture_loop_scope=function
docker compose up -d --wait api
python -m playwright install chromium
python tests/browser.py
```

The API suite includes a real 30-second expiry test and concurrent worker checks at capacities one and two. Use the default 5000 m radius for distance tests. The browser test expects a running local API with evaluation enabled. Set BROWSER_CHANNEL=chrome to use installed Chrome. CI runs lint, type checking, migrations and API tests.

## Deployment

### Vercel with Neon

1. Use a fresh [Neon Postgres project with PostGIS support](https://neon.com/docs/extensions/postgis). Use the database owner for the first migration. The repository sets Vercel Functions to Singapore (sin1) to match Neon. If you choose another database region, update regions in vercel.json and redeploy. Obtain both [pooled and direct connection strings](https://neon.com/docs/connect/connection-pooling) for the same database and retain TLS settings.
2. Import the repository root into Vercel as FastAPI. Configure these **server-side environment variables before the first build**. Keep test data separate from production systems. Isolate preview deployments in their own database or disable preview builds. Every build runs migrations.
3. Deploy with the checked-in vercel.json settings. The install command reads the application section of requirements.txt. Python 3.12 is pinned in .python-version. pyproject.toml contains only the FastAPI entrypoint and [Python queue subscriber registration](https://vercel.com/docs/queues/python-sdk). No lockfile is required.
4. Confirm the deployment shows the FastAPI function and a queue consumer for tomato-dispatch. Use the normal Vercel queue identity for the deployed project. No queue keys belong in the browser. Use /health for periodic liveness checks. /ready explicitly checks PostgreSQL and can wake Neon. Avoid automated database keep-alives.
5. In a private browser window, check /docs, start a demo and verify payment, READY, a timed offer, acceptance, rider movement, support and delivery. Confirm the production URL is accessible without Vercel login. Wait 30 seconds on a fresh offer and verify a replacement. Inspect queue errors, Neon usage and the [Vercel quotas](https://vercel.com/docs/queues/pricing). Free quotas do not guarantee availability through January.

| Variable | Value |
| --- | --- |
| DATABASE_URL | Neon pooled postgresql:// connection string for web and queue functions |
| DATABASE_URL_UNPOOLED | Direct postgresql:// connection string for Alembic |
| DISPATCH_MODE | vercel. Selected automatically when VERCEL=1. Set explicitly for clarity |
| JWT_SECRET | Fresh random secret generated privately with openssl rand -hex 48 |
| ENABLE_EVAL | true on the competition deployment only |
| PAYMENT_WEBHOOK_SECRET | Exact signing value supplied in the competition dashboard |

**Idle behavior.** No worker loop, listener or scheduled cron runs on Vercel. No database connections are opened on startup. After four empty searches a waiting order stays durable until rider GPS activity or a released assignment wakes nearby jobs. Active browser demos send GPS every five seconds, so end the demo when finished. An open tracking client refreshes once per second and reconnects after four minutes. Use an isolated database per mode. A Docker worker pointed at the same database would also consume jobs.

**Local queue emulation.** On a dedicated database with migrations applied and the Docker API stopped, run the following from the activated project environment. The emulator exercises the real SDK subscriber locally without Vercel credentials. It stores messages in memory and should only be used for development.

```sh
python -m uvicorn --app-dir tests hosted_server:app --port 8127
# In another activated terminal
TEST_URL=http://127.0.0.1:8127 TEST_OFFER_EXPIRY=1 python tests/browser.py
python simulator.py --url http://127.0.0.1:8127 --orders 300 --riders 100 --seconds 120 --audit
```

### Persistent Docker service

Build the Dockerfile and run one persistent service connected to an isolated PostgreSQL database with PostGIS enabled. Provide DATABASE_URL as a postgresql:// URL, JWT_SECRET as a random secret of at least 32 characters and ENABLE_EVAL=true on the competition deployment. Keep evaluation disabled elsewhere. The hook is public when enabled. Use only synthetic data. Set PAYMENT_WEBHOOK_SECRET to the exact value from the competition dashboard in the hosting environment. The application listens on PORT or 8000 and runs Alembic before starting. Configure HTTPS and /ready health checks. Verify the browser flow and /docs in incognito after deployment. The public demo uses Vercel with Neon.

### Render option

1. Connect the public GitHub repository after pushing the tested revision. Create an always-on [Docker web service](https://render.com/docs/docker) and a persistent [PostGIS-capable PostgreSQL database](https://render.com/docs/postgresql-extensions) in the same region. Review costs before provisioning. The [free tier](https://render.com/docs/free) sleeps and its database expires after 30 days.
2. Set the private database URL and the variables above in the hosting dashboard. Use a direct, session-capable connection for LISTEN. Generate a fresh JWT_SECRET with `openssl rand -hex 48`. The Docker start command applies migrations. No separate queue service is necessary.
3. Use /ready for the platform health check. Keep at least one instance running through 31 January 2027. Check /docs, the order flow, valid and invalid signatures, SSE updates with curl -N, and both support questions on the public host. Enable uptime alerts. Retain the previous image and a database backup for rollback.

## AI usage log

| Stage | Assistance | Verification |
| --- | --- | --- |
| Planning | Codex organized the brief and proposed a Python and PostGIS design | Mapped API names and checklist to PLAN.md |
| Day 1 | Codex drafted the API, migration, UI, container configuration, tests and documentation | Local API tests, Ruff, mypy and two Chrome viewport checks. Personal walkthrough and review pending |
| Day 2 | Codex implemented checkout, payment verification, transition history, UI and tests | Local concurrency tests, two browser widths and API restart persistence verified. Public deployment pending |
| Day 3 | Codex implemented the spatial search, queue consumer, reservation and acceptance transactions, rider dashboard and race tests | Real PostgreSQL contention, delayed acceptance, container restart and browser delivery checks. Public testing pending |
| Day 4 | Codex implemented the SSE gateway, ETA, map, local intent model, optional provider integration, support tools and analytics | Local socket and browser tests, including cross-customer isolation, GPS loss and unavailable tiles. Provider responses simulated. Public proxy verification pending |
| Day 5 | Codex implemented the workload simulator, bonus policies, tests and release notes | Local benchmark, clean database migration and regression evidence in BENCHMARK.md. Personal review remains pending |
| Vercel adaptation | Codex added private queue subscriptions, Neon connection handling, shared limits and reconnectable SSE | Local Python builder and migration, SDK emulator, browser checks and clean database tests. Public API smoke test passed on 25 Dec 2026, including payment replay rejection, offer expiry, reassignment, support and delivery. No public load test performed |
| Deployment review | Codex configured Singapore and fixed rider clicks during dashboard refresh | Chrome at 1280px and 390px passed against the live API with the patched script loaded locally and extended timeouts. Verify region and latency after deployment |
