# Tomato Live

A food delivery backend with a browser demo. Days 1–3 implement identity, evaluation fixtures, checkout, payments, order transitions, rider GPS ingestion and asynchronous dispatch. The route illustration is static. Customer live tracking and AI support are pending. See [the build plan](PLAN.md) and [architecture](ARCHITECTURE.md).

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

GET /health checks process liveness. GET /ready checks database connectivity, PostGIS and the actors table. API errors include error.code, error.message and request_id matching the X-Request-ID header.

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

Run the application with Docker Compose as above. The FastAPI lifespan starts one queue worker per process. No separate worker command is required. GET /ready checks the database and the worker heartbeat. Set DISPATCH_RADIUS_METERS to change the default 5000 m radius.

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

## Development checks

With the local database running and Python 3.12 installed, run these commands from the project root. The Docker build installs only the application section of requirements.txt. Keep the development tools below the `# Development only` marker. Use a dedicated development database because tests insert demo fixtures.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m ruff check --select E4,E7,E9,F,I,UP --target-version py312 app migrations tests setup_env.py
python -m mypy app
python -m pytest -q -o asyncio_default_fixture_loop_scope=function
python -m playwright install chromium
python tests/browser.py
```

The API suite includes a real 30-second expiry test and concurrent worker checks at capacities one and two. Use the default 5000 m radius for distance tests. The browser test expects a running local API with evaluation enabled. Set BROWSER_CHANNEL=chrome to use installed Chrome. CI runs lint, type checking, migrations and API tests.

## Deployment

Build the Dockerfile and run one persistent service connected to an isolated PostgreSQL database with PostGIS enabled. Provide DATABASE_URL as a postgresql:// URL, JWT_SECRET as a random secret of at least 32 characters and ENABLE_EVAL=true on the competition deployment. Keep evaluation disabled elsewhere. The hook is public when enabled. Use only synthetic data. Set PAYMENT_WEBHOOK_SECRET to the exact value from the competition dashboard in the hosting environment. The application listens on PORT or 8000 and runs Alembic before starting. Configure HTTPS and /ready health checks. Verify the browser flow and /docs in incognito after deployment. Public hosting and uptime checks are pending.

## AI usage log

| Stage | Assistance | Verification |
| --- | --- | --- |
| Planning | Codex organized the brief and proposed a Python and PostGIS design | Mapped API names and checklist to PLAN.md |
| Day 1 | Codex drafted the API, migration, UI, container configuration, tests and documentation | Local API tests, Ruff, mypy and two Chrome viewport checks. Personal walkthrough and review pending |
| Day 2 | Codex implemented checkout, payment verification, transition history, UI and tests | Local concurrency tests, two browser widths and API restart persistence verified. Public deployment pending |
| Day 3 | Codex implemented the spatial search, queue consumer, reservation and acceptance transactions, rider dashboard and race tests | Real PostgreSQL contention, delayed acceptance, container restart and browser delivery checks. Public testing pending |
