# Tomato Live | Round 2 execution plan

**Scope** Five solo build days for the Python backend and web UI, 21–25 December 2026, IST. Reserve 26 Dec for verification and submission. Day 1 identity and demo checks passed locally. Public deployment is pending. Check a box after verifying the result. Each day, review the code personally, record AI assistance and test evidence, and commit actual progress.

**Submission target** 26 Dec, 8 PM IST. The supplied dashboard says 27 Dec at 11:59 PM IST. The [public rules, sections 2 and 4](https://acciojob.com/aiopen/rules) say 26 Dec at 11:59 PM IST. Verify the portal before submission and work to the earlier cutoff. Keep the service available through 31 Jan 2027. Links lock on submission.

**Scoring** The supplied brief splits the outcome equally between the project and walkthrough. Prioritize working live endpoints, reproducible tests and being able to explain every line. Ship a responsive web UI at / alongside Swagger UI at /docs.

## 1. Proposed design

Use Python 3.12 with FastAPI, Uvicorn, Pydantic for input validation and OpenAPI schemas, and PyJWT for authentication. Use Psycopg 3 with an async connection pool and parameterized SQL for PostgreSQL, PostGIS and the dispatch job table.

Run one always-on Docker container. Use FastAPI’s lifespan handler to start and shut down an asyncio dispatch worker and a dedicated PostgreSQL listener. Dispatch jobs survive restarts in PostgreSQL. Serve SSE through StreamingResponse without holding a database connection per customer.

Use managed persistent PostgreSQL. Confirm hosting supports PostGIS, long-lived HTTP streams, background work and the required uptime on day one. Provider and budget are undecided.

```text
Customer / restaurant / rider --> FastAPI --> auth + schema checks --> order transactions
Payment provider ---------------> raw body verifier ----------------> payment transaction
READY transaction --------------> PostgreSQL jobs --> worker --> offers <-- rider poll
Rider pings --------------------> latest positions       accept --> assignments
Committed order events + position notifications --> SSE gateway --> owning customer
Support question --> scoped read tools --> verified facts --> answer + ops reason
```

One database keeps the order update and job enqueue atomic. PostGIS handles distance filtering. The cost is extra database writes for moving riders and queue polling. Measure before adding a separate location store or message broker.

| Data | Invariant or index |
| --- | --- |
| actors, restaurants, customers, riders | Role and ownership from authenticated identity. Restaurant pickup position, positive rider capacity |
| rider_positions | One row per rider, geography point with GiST index, server received time, freshness index |
| orders, order_events | Customer, restaurant, drop-off, integer total, paid time, status, version and timestamped history |
| creation_keys | Unique customer and key, normalized request hash, original response, same transaction as order |
| payment_events | Unique provider event ID, order reference and amount. One successful payment per order |
| dispatch_jobs | One row per order, indexed due time, attempts and retry information |
| offers, assignments | Unique pending offer per order, expiry, rider history, unique assignment per order, index active work by rider |

### Web UI and demo flow

Serve Jinja2 templates, CSS and vanilla JavaScript modules from FastAPI on the same origin. Use Leaflet for the map with a permitted tile provider and visible attribution. Keep the timeline, ETA and last update usable if tiles fail. Use a tomato-red accent on a light background, clear status text, keyboard-accessible controls and mobile layouts.

| Screen | Main actions and evidence |
| --- | --- |
| / | Start a fresh demo, follow the steps for each role, open API docs |
| /customer | Choose a restaurant, set a drop-off pin, review the mock total, create an order, simulate payment, track progress and ask support questions |
| /restaurant | See the restaurant's incoming orders, payment state and available actions. Accept paid orders and mark them ready |
| /rider | Start or stop simulated five-second GPS pings, see offers with a server-based countdown, accept, confirm pickup and deliver |
| /admin | Show active orders, available riders, waiting orders and delay reasons. Require a separately provisioned admin token |

- [ ] Create isolated demo actors via the evaluation hook. Keep demo tokens in memory, switch roles within the demo and never expose admin access through the switcher. Support starting a new session after reload. Enforce ownership and roles on every API request.
- [ ] Add documented, role-scoped list endpoints for the restaurant queue and rider assignments, a read-only ops summary and a demo-only payment action. Restrict the action to the customer's own demo order, load its amount server-side and sign the actual webhook on the server. Keep signing secrets out of browser code.
- [ ] Use authenticated fetch for SSE. Show the latest rider pin, pickup and drop-off, status timeline, ETA, stale location and reconnect state. Label simulated movement clearly. Use real API responses for payment, assignment, tracking and support. Add an expiry timestamp to a separate UI response if needed to preserve the exact evaluation offers shape.
- [ ] Keep customer tracking subscribed during demo role changes. Show errors and pending actions, reuse the same idempotency key on creation retries and refresh after conflicts. Stop simulated pings and streams when the demo ends.

## 2. Delivery sequence

| Build day (IST) | Working demo to record before the daily commit |
| --- | --- |
| 21 Dec | Open the UI and API docs, provision actors and show a rejected cross-role request |
| 22 Dec | Retry checkout without duplicates, verify payment and advance the order to READY |
| 23 Dec | Show a rider moving, an offer expiring and a second rider accepting safely |
| 24 Dec | Track delivery in the browser and compare support answers with order events |
| 25 Dec | Replay the full demo on the live URL and attach race, browser and load test results |

If time runs short, defer batching and surge first. Protect the required API, working UI, tests and walkthrough rehearsal. Report unfinished items honestly.

### Day 1 · 21 Dec · Foundation and live environment

- [x] Initialize local Git, add ignore rules and bootstrap a Python virtual environment with FastAPI, Psycopg and test tooling.
- [ ] Arrange authenticated GitHub and hosting access. Python 3.12 and PostGIS now run locally in Docker.
- [x] Serve the responsive UI shell, demo session controls and navigation at /. Verify /docs remains available.
- [ ] Create a fresh public GitHub repo after unlock. Start with ignore rules, secret placeholders in .env.example, README.md, ARCHITECTURE.md and the AI usage log. Keep credentials and test signing values out of history.
- [x] Set up pip and requirements.txt, Alembic migrations, a local PostGIS database with Docker Compose, a Python Dockerfile and CI. Run Ruff, mypy and pytest with pytest-asyncio and HTTPX. Split modules by auth, orders, payments, locations, dispatch, tracking, support and evaluation.
- [ ] Deploy a minimal service with health and readiness checks, request IDs and redacted logs. Verify HTTPS, database persistence, spatial extension, worker heartbeat and an unbuffered stream through the public proxy.
- [x] Implement M1 JWT verification, role and resource checks, consistent errors, /docs and evaluation actors. Provision admin privately. Document test token acquisition without publishing credentials.

**Exit test** From a clean client, provision all three test roles, inspect docs, verify missing JWT, wrong role, cross-account access, malformed body and a disabled evaluation flag. Confirm the live deployment uses the enabled flag.

### Day 2 · 22 Dec · Orders and payments

- [x] Connect customer checkout, simulated payment and the restaurant queue to real order transitions.
- [x] Implement M2 creation, authenticated reads, idempotency, transitions, cancellation and event history. Enqueue READY work inside the transaction. HTTP never selects a rider.
- [x] Implement M6 raw-body webhook validation and atomic payment recording. Add a local signing helper that reads its secret from the environment.
- [x] Deploy locally and test concurrent duplicate creation, mismatched payloads, unpaid acceptance, invalid jumps, valid payment, replay, cancellation and READY job persistence after restart.

- [ ] Repeat on a public hosting environment. Local evidence includes 15 API tests, checkout through READY at two browser widths and two READY jobs preserved across an API restart.

**Exit test** A customer can create one order under retries. Only the owning restaurant can advance the paid order to READY in the normal flow. A forged payment leaves the order unchanged.

### Day 3 · 23 Dec · Locations and dispatch

- [x] Build the rider view with location simulation, offer countdown, acceptance and delivery controls.
- [x] Implement M3 position upserts, freshness filtering and nearest eligible rider selection. Test known distances, radius boundaries, ties and stale riders.
- [x] Implement M4 job claiming, timed offers, polling, acceptance, capacity release, expiry and retries as described below. Instrument queue age and time from READY to first offer.
- [x] Run G1 against a real database with separate connections and at least two workers. Deploy locally and repeat the critical races via HTTP.

- [ ] Repeat on public hosting. Local evidence includes 20 passing tests, delivery at both browser widths, an HTTP race with four orders for two slots, and reassignment after restarting the API with a pending offer.

**Exit test** Demonstrate nearest first, reassignment after 30 seconds, refusal of late acceptance, no duplicate assignment and no capacity breach. A waiting order gets an offer when capacity becomes available.

### Day 4 · 24 Dec · Tracking and support

- [x] Connect the live customer map, timeline, support panel and protected admin summary.
- [x] Implement M5 authorized SSE, live updates, ETA, heartbeat, reconnection and cleanup. Test with a local HTTP streaming client.
- [x] Implement M7 tool calls, deterministic fact checks, delay classification, graceful fallback and an admin view of delay counts. Keep provider keys server-side.
- [x] Test two customers simultaneously, stale GPS, cancelled and delivered orders, ambiguous questions, misleading prompts, provider outage and missing data.

- [ ] Repeat SSE tests through the public proxy after deployment. Local verification passed 23 tests and Chrome at 1280 and 390 pixels, including authorized and denied admin access. Local classification is active. Hosted tool selection and outages were mocked.

**Exit test** Watch a real order progress on the live stream. Compare support answers and ops labels against database events before and after a rider moves.

### Day 5 · 25 Dec · Load, bonus and documentation

- [x] Run Playwright browser tests on mobile and desktop widths. Complete the demo from checkout through delivery, including expiry, reconnect, denied admin access and a failed map request.
- [x] Build the G2 simulator in Python with asyncio and HTTPX and run both workload profiles below. Fix correctness issues before optimizing. Save a sanitized report with commit, environment, timings and invariant counts.
- [x] Implement and locally verify rate limits, two-stop routing and surge-aware dispatch.
- [ ] Repeat against the public deployment.
- [ ] Complete docs, check setup from a fresh clone, audit tracked files and Git history for secrets, rehearse the walkthrough and draft three submission lines from verified features.

**Local release record** [Benchmark results](BENCHMARK.md) and [walkthrough rehearsal and submission draft](WALKTHROUGH.md) are ready. The public repository was created on 21 December. Commits currently span 21–23 December. Keep recording genuine review and deployment work on later days. Public deployment, repeat checks against the public host and personal rehearsal remain open.

**Exit test** All mandatory checks pass on the live URL. Record any limitations accurately. Keep a known-good deployment available for rollback.

### 26 Dec · Release and submission

- [ ] Freeze features. Re-run public smoke tests, check background processing after restart and verify no sleeping, expiring credits or database shutdown before 31 Jan.
- [ ] Complete the release checklist in section 6 by 8 PM IST. Leave time for the walkthrough. Do not depend on 27 Dec.

## 3. API contract to freeze before implementation

Keep the paths, casing and keys below. Use the supplied brief as the source of truth. Where schemas are unspecified, document examples in OpenAPI and check for additional evaluator instructions before coding.

| Method and path | Identity and behavior |
| --- | --- |
| POST /api/eval/actors | Flag-gated fixture creation. Return usable JWTs, capacities and nearby actors. No admin issuance |
| POST /api/orders | Customer, required Idempotency-Key. Return id, status and total |
| POST /api/orders/:id/status | Authorized actor, requested status checked under lock |
| GET /api/orders/:id | Owner, relevant restaurant, assigned rider or admin. Include id, status and total |
| POST /api/riders/:id/location | Matching rider, validated lat and lng |
| GET /api/riders/:id/offers | Matching rider, only pending unexpired offers |
| POST /api/riders/:id/offers/:offerId/accept | Matching rider, atomic assignment |
| GET /api/orders/:id/track | Owning customer, bearer-authenticated SSE using fetch or curl |
| POST /api/payments/webhook | Provider signature over exact request bytes |
| POST /api/support/ask | Customer, scoped order lookup and grounded answer |
| GET /docs | Public interactive OpenAPI, bearer auth, examples and error schemas |

Exact fixture and payment shapes, with example values replacing placeholders. The first two lines form a request and response pair. The third is the rider offers response. The last is the webhook body.

```jsonl
{"riders":1,"restaurants":1,"customers":1,"near":{"lat":12.97,"lng":77.59},"rider_capacity":2}
{"riders":[{"id":"r","token":"...","capacity":2}],"restaurants":[{"id":"s","token":"..."}],"customers":[{"id":"c","token":"..."}]}
{"offers":[{"offer_id":"f","order_id":"o"}]}
{"id":"evt_1","type":"payment.succeeded","data":{"order_id":"o","amount":500}}
```

- Proposed inputs where unspecified include restaurant_id, total and dropoff coordinates for creation, status for transitions, order_id and question for support. Treat total as a mock quote in integer minor units. Confirm amount units and input fields against any further test examples. Seed initial positions at fixture creation and let them expire normally.
- Use a common JSON error envelope with error.code, error.message, request_id and optional field details. Document 400 validation, 401 authentication, 403 forbidden, 404 missing, 409 conflict and 429 throttling. Validate IDs, coordinate limits, bounded counts, positive amounts, header lengths and JWT expiry. Derive identity from tokens.
- The brief mentions exact tool names without listing them. Verify before freezing support tool names. Keep secrets in deployment settings, including the exact evaluation webhook secret supplied in the dashboard. Use isolated test data only.

## 4. Implementation rules and failure cases

### State and payment

1. Create PLACED with unpaid payment state. Under concurrent creation use a database uniqueness constraint. Identical retries return the stored response. Changed payload with the same customer and key returns 409.
2. Parse X-Signature as t=<unix seconds>,v1=<hex>. Verify HMAC-SHA256 over the timestamp, a dot and the original raw body using constant-time comparison. Reject malformed signatures, modified bytes and timestamps outside a proposed ±300 seconds.
3. Validate event type, order and exact amount. Lock the order and record success once. Reject duplicate event IDs and second successes without side effects, including simultaneous deliveries. Proposed replay response is 409 per the evaluation checklist. Test same ID, different ID, stale signature and wrong amount.
4. Payment permits the restaurant to move PLACED → ACCEPTED → READY. The assigned rider moves READY → PICKED_UP → DELIVERED. Offer acceptance records assignment separately. Reject skipped, reversed and unauthorized transitions.
5. Proposed cancellation policy allows customer cancellation while PLACED, restaurant cancellation before pickup and audited admin cancellation before pickup. Terminal states are CANCELLED and DELIVERED. Atomically close offers, release capacity and stop jobs. Record paid cancellation for mock refund review. Test against concurrent payment, pickup and acceptance.

### Dispatch under contention

1. Poll due jobs with FOR UPDATE SKIP LOCKED in short transactions. Use one lock order across all writers when applicable, job → order → rider → offer. Pre-create a dormant job at creation to simplify locking. Read candidate identifiers first and recheck mutable state after locking. Never wait 30 seconds inside a transaction.
2. Filter positions within a configurable radius (start at 5 km) of pickup using ST_DWithin. Require last_seen strictly newer than database time minus 60 seconds. Sort by distance then rider ID. Skip full riders. Lock the chosen rider and recheck freshness, distance and available slots. Count active assignments plus unexpired reservations against capacity.
3. Insert one pending offer, set expiry from the database clock and reschedule the job for 30 seconds later. On timeout expire the reservation and prefer the next eligible rider. Retry with bounded backoff if none qualify. Reset exclusions after a full pass with a cooldown. Recover due jobs after crashes.
4. For acceptance lock the same records and check ownership, READY, no assignment, rider freshness, capacity excluding this reservation, and current database wall time strictly before expiry **after lock waits**. Convert the reservation to an assignment and close the job atomically. Late or superseded offers return 409 even if the worker is delayed. Repeated successful acceptance by the same rider can return the existing assignment.
5. Serialize every capacity change on the rider row. Keep unique order constraints as a second defense. Retry transaction conflicts with a bounded policy. Track offline riders after assignment as stale for support. Avoid silently assigning a second rider.

**G1 test matrix** Synchronize competing requests with a barrier. Race two workers on one job, duplicate accepts, old versus new offers, multiple orders for capacity one and two, cancellation versus acceptance, and acceptance blocked across expiry. Kill and restart a worker. Assert assignment history, pending reservations and active capacity after each run. Include a real 30-second timeout test.

### Tracking and support

- Send an immediate snapshot, then named status, assignment and location events with order ID, version or sequence, timestamp, available coordinates and ETA. Persist order events. Use PostgreSQL LISTEN/NOTIFY after commit for wakeups and a dedicated listener to fan out updates. Subscribe before snapshot, discard older updates, resync after reconnect, send heartbeat comments and remove closed or slow clients.
- Estimate travel from rider to pickup plus pickup to drop-off before pickup, then rider to drop-off. Use configurable city speed and handling allowance. Recompute on pings and transitions. Label estimates, return unknown when required inputs are missing or stale, and stop ETA on terminal states. Test a fixed route, an approaching rider and silence past 60 seconds.
- Proposed AI tools are get_order_status, get_tracking_eta and classify_delay. Bind order access to the authenticated customer on the server. Let the model request tools through a restricted schema. Render status, timestamps, ETA and reason from validated tool results. Never accept a model-supplied identity or invented facts. Log tool names and timings without credentials or customer coordinates.
- Establish documented thresholds for kitchen delay, dispatch wait, stale location and long transit using timestamps and an expected delivery baseline. Include on-time and unknown outcomes. Explain observed evidence without guessing traffic or rider intent. Aggregate reason codes for admins. If AI is unavailable, use the same tools with a deterministic response and report fallback usage.

## 5. Load tests, scores and bonus priorities

- [x] G2 default run creates 200 orders and 100 moving riders. Use reproducible coordinates, JWTs, five-second pings, signed payments, restaurant transitions, offer polling, acceptance, tracking and delivery.
- [x] Evaluation run creates 300 orders over 120 seconds with 100 riders. At capacity two only 200 can be active at once. Complete deliveries to recycle slots, then drain the queue. Separately hold all slots full and verify excess orders wait safely. Isolate fixtures between runs.
- [x] Report attempted, successful, rejected and timed-out requests, unassigned backlog, p50/p95 offer latency, ping latency, stream lag and peak active load per rider. Target first offer within a few seconds when eligible capacity exists. Require zero double assignments, over-capacity incidents and unauthorized stream events. Inspect spatial query plans and database connection use. The evaluation workload implies about 20 pings per second, separate from order traffic.
- [x] Bonus 1 · Apply per-identity limits with separate allowances for location, offer polling and support. Use IP limits for public fixture creation. Test 429 and Retry-After without throttling normal evaluation traffic.
- [x] Bonus 2 · For capacity two, prefer compatible pickups and drop-offs within a documented detour limit among equally near candidates. Demonstrate two distinct orders, one route, correct ETA per stop and rejection of a third.
- [x] Bonus 3 · Expand search radius in measured high-demand zones when the initial radius has no eligible rider. Preserve nearest-first selection and hard capacity limits. Test normal and surge conditions. Treat the advertised +30 as a bonus category, with no assumed per-feature award.

| Project area | Points | Evidence to keep |
| --- | ---: | --- |
| API and auth | 10 | Public docs, schema and permission tests |
| State and idempotency | 15 | Transition matrix and parallel retry logs |
| Locations | 10 | Spatial query plan and offline boundary test |
| Dispatch | 20 | Race suite, worker recovery and load report |
| Tracking | 15 | Live stream transcript and ETA checks |
| Payments | 10 | Signed success, tamper and replay tests |
| AI support | 10 | Tool traces, scoped answers and delay examples |
| Engineering | 10 | CI, clean setup, deployment and documentation |

## 6. Release and walkthrough checklist

- [ ] README.md covers a step-by-step UI demo, setup, .env.example, migrations, test logins via fixture tokens, curl examples, webhook signing, SSE, simulator, tests, live URL, feature status, limitations and AI usage log. Record tool, task, suggestion, human review, corrections and verification for each use, including this planning session.
- [ ] ARCHITECTURE.md contains component and sequence diagrams, tables, indexes, transaction boundaries, failure recovery, scale estimates, trade-offs and how to move beyond one instance.
- [ ] Open the repo and live URL in incognito. Complete a fresh browser demo and independently exercise the API. Verify public history across five genuine work days, /docs, evaluator flag, correct deployment secret, complete signed order lifecycle, real tracking updates and both support questions. Check external uptime monitoring and rollback instructions.
- [ ] Prepare exactly three lines within 600 characters covering the implemented flow, concurrency guarantee and measured live evidence. Verify both URLs and only attest to work personally understood before locking the submission.
- [ ] Rehearse one 20-minute walkthrough with camera and mic ready. Spend 3 minutes on architecture, 5 on a live order, 5 on locks and expiry, 3 on location scaling and SSE, 2 on grounded support and 2 on a real bug and AI review. Be able to point to the SQL and tests behind each claim.

**Day 1 local evidence at the time** Python 3.12, PostGIS 16-3.5 image, Alembic upgrade, Docker Compose startup, readiness check, 10 API tests, Ruff, mypy and Chrome at 1280 and 390 pixels passed. CI is configured. Public GitHub, hosted checks and personal review remain pending. Verify worker heartbeat and proxy streaming when the worker and SSE are implemented on Days 3 and 4.
