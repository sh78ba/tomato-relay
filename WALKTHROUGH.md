# Tomato Relay walkthrough rehearsal

Use a local or deployed demo with synthetic actors. Verify the live URL in a private window before submitting. Never display tokens, environment values or payment keys during a screen share.

## Minutes 0–3 · Architecture

Open app/main.py and ARCHITECTURE.md. FastAPI starts a PostgreSQL connection pool, an asynchronous dispatch loop and a notification listener. One database stores orders, receipts, jobs, offers and the latest geography point. Explain why an atomic READY transaction avoids a lost dispatch job if the process crashes. The HTTP handler never searches for a rider.

## Minutes 3–8 · One complete order

1. Start the demo and place an order. Describe the unique customer and idempotency key in migration 002. Reusing a key with changed checkout fields returns 409.
2. Switch to Restaurant before paying and show that acceptance is unavailable. In app/payments.py, point out raw bytes, the five-minute signature tolerance, constant-time comparison and unique event and order IDs.
3. Switch back to Customer, simulate payment, then accept and mark ready as Restaurant. Show the offer deadline as Rider and accept. Confirm pickup and wait for a location change.
4. Ask both support questions. Compare answers with the displayed state and ETA. Deliver and confirm the terminal stream closes.

## Minutes 8–13 · Concurrency

**Can two workers assign one order?** Open app/dispatch.py and app/riders.py. Workers skip locked jobs. Acceptance serializes on the job and order, then locks the rider and offer. The database enforces at most one pending and one accepted offer for an order. Assignment and job closure commit together. Concurrent repeats return the same assignment.

**Can a rider exceed capacity?** Count active assignments plus unexpired pending offers. Lock the rider, then recheck in a fresh SQL statement. Each accepted reservation becomes one active assignment. Cancellation or delivery releases the slot. Show tests/test_dispatch.py and the saturation result in BENCHMARK.md.

**What if acceptance waits past 30 seconds?** The conditional UPDATE uses the database wall clock after lock waits. An expired offer returns 409 even if the worker is behind. The scheduled job then considers the next eligible rider. Show the test that holds a job lock across the deadline.

## Minutes 13–16 · Location and tracking

At 100 riders pinging every five seconds, expect roughly 20 writes per second. Overwrite the latest position and timestamp. A GiST geography index narrows the search and the query excludes fixes aged 60 seconds or more. No separate offline cleanup timer is needed. Consider write amplification and contention on the actor row before scaling to a larger fleet.

Trace the committed PostgreSQL notification through app/tracking.py. The owning customer receives a full snapshot and changes over SSE. Listener recovery and heartbeats cover missed signals. Before pickup the estimate includes travel to the restaurant and handling. A second compatible delivery includes the first stop in its ETA without exposing the first address. Estimates do not use road routing or traffic.

## Minutes 16–18 · Support and operations

Explain how the local intent classifier selects the primary tool. Optional provider output is restricted to allowlisted names. Customer identity comes from JWT verification. Database facts determine every status and ETA. Delay flags describe elapsed stage time and stale GPS. Only admins can request aggregate statistics.

## Minutes 18–20 · Verification and trade-offs

Review BENCHMARK.md, tests/test_bonus.py and the README AI usage log. Explain one concrete issue and how it was verified. For example, Chrome kept an SSE connection open when offline. Explicit offline handling now hides the last estimate and the browser test verifies recovery. Explain what you personally checked and what remains uncertain. Only claim remote results after running the remote checks.

## Three-line submission draft

Tomato Relay uses FastAPI and PostGIS to dispatch paid orders, stream rider locations and estimate delivery times.  
A database queue, expiring offers and row locks protect rider capacity and prevent double assignment.  
In local tests, 100 moving riders handled 300 orders submitted over two minutes with zero duplicate assignments or capacity violations.

## Deployment follow-up

The Docker worker claims due jobs by polling PostgreSQL. The Vercel function receives a private queue message containing an order ID and expected deadline. Explain how both use the same job lock and how the timestamp rejects delayed duplicates. Discuss why a job with no eligible rider stops retrying until a new location or capacity release, and why the browser reconnects to a fresh snapshot. Use the separate local emulation results in BENCHMARK.md when describing this mode.
