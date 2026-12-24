# Local release check · 23 December 2026

Tested the Day 5 working tree based on commit 4697070. The release changes were uncommitted at measurement time. One local Docker API process, PostgreSQL 16 with PostGIS 3.5, Python 3.12 client on the same Mac. These are local measurements. The public host has not been measured.

| Measurement | Default | Evaluation pace | Saturation |
| --- | ---: | ---: | ---: |
| Orders / riders | 200 / 100 | 300 / 100 | 6 / 2 |
| Submission window (s) | 40 | 120 | 2 |
| Final READY (s) | 39.83 | 119.62 | 1.71 |
| All delivered (s) | 43.74 | 123.24 | 11.28 |
| Delivered / remaining | 200 / 0 | 300 / 0 | 6 / 0 |
| Successful / attempted HTTP requests | 6,861 / 6,861 | 17,148 / 17,148 | 79 / 79 |
| Rejections / timeouts | 0 / 0 | 0 / 0 | 0 / 0 |
| Duplicate assignments / capacity violations | 0 / 0 | 0 / 0 | 0 / 0 |
| Peak carried / allowed per rider | 2 / 2 | 2 / 2 | 2 / 2 |
| Unreleased slots | 0 | 0 | 0 |
| READY to first offer p50 / p95 (ms) | 132.11 / 247.12 | 136.38 / 252.01 | 232.03 / 6,418.56 |
| GPS writes | 900 | 2,500 | 6 |
| GPS round trip p50 / p95 (ms) | 4.70 / 14.30 | 4.81 / 9.80 | 21.50 / 110.07 |
| Completed customer streams / wrong-order events | 20 / 0 | 30 / 0 | 1 / 0 |
| SSE snapshot to client p50 / p95 (ms) | 1.38 / 3.38 | 1.78 / 4.91 | 8.62 / 87.62 |

## Interpretation

The simulator uses isolated demo groups, one restaurant per profile, distinct customers, five-second simulated circular GPS paths and offer polling about once a second. It samples one stream per ten orders. The submission window covers order creation. Deliveries continue afterwards. Pickup and delivery are accelerated. SSE timing measures the database snapshot timestamp to client receipt on the same machine, excluding the wait for a notification. The wrong-order check compares the order ID on each received event. Authorization is independently exercised by tests/test_live.py.

The audit queries only the run's orders. It counts ASSIGNED events and replays assignments and deliveries in sequence order for each rider. The saturation check withheld delivery until all four slots were occupied. Two orders waited, explaining its higher first-offer latency. See the [commands in README](README.md#simulator-and-bonus-features).

A local EXPLAIN of the 5 km ST_DWithin filter used a bitmap index scan on rider_geo. A sample during the 300-order run showed 11 PostgreSQL connections to the project database, including the inspection query. This was not a peak measurement. The 200-order run overlapped isolated regression testing on the same machine.

## Other checks

31 API and integration tests passed after applying migrations to a fresh temporary database from a local clone with the Day 5 changes overlaid. Tests cover two workers, lock waits across the 30-second deadline, status races, signed payment replay, SSE isolation, expired GPS, rate limiting, expanded search, paired route selection and privacy. Starlette issued a deprecation warning about its HTTPX test client. The hosted model path is mocked. Public URL, proxy buffering and long-term availability remain unverified.

Chrome passed at widths of 1280 and 390 pixels. The desktop run used TEST_OFFER_EXPIRY=1 to let an offer expire and wait for a replacement. Browser coverage also includes offline recovery, denied admin access and blocked mobile map tiles.

## Vercel mode · 25 December 2026

Local verification on the working tree based on 4697070 plus Day 5 commit b25254c and the deployment changes. This run used the official Python queue SDK's embedded dispatcher, local Uvicorn and an isolated PostGIS database. It did not use hosted Vercel or Neon infrastructure.

- 36 tests passed against an empty migrated database. New checks cover lazy health, duplicate and early messages, rollback on publish failure, parked jobs and shared rate buckets.
- The local Vercel Python builder produced the FastAPI function, web files and private queue subscriber. The configured build command upgraded a disposable database to migration 006.
- Chrome passed at 1280 and 390 pixels in both Docker and queue-emulated mode. The latter included real offer expiry. A separate six-order test held two orders waiting at capacity, then delivered all six.
- With 100 moving riders, 300 orders reached READY by 119.64 seconds. All were delivered by 123.10 seconds. 16,735 requests succeeded with no rejections or timeouts. Thirty sampled streams closed on completion with no wrong-order events. The audit found zero duplicate assignments, zero capacity violations and zero unreleased slots. Peak load was two.
- READY to first offer measured 201.78 ms p50 and 311.67 ms p95. For 2,500 GPS writes the round trip measured 17.43 ms p50 and 441.86 ms p95. SSE snapshot-to-client times were 1.82 ms p50 and 15.47 ms p95. This excludes up to a polling interval before the snapshot. Local build work overlapped part of this run. These are individual runs, not a controlled comparison between deployment modes.
