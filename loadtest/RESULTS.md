# Load test results (13 Dec 2026)

`loadtest/k6.js`: signed-in shoppers (home, shop, product, category, search,
my orders, add to cart), 1-3 s think time, 10 s ramp + 30-40 s hold.
Machine: 2 CPU cores running Gunicorn, PostgreSQL 16, Redis 7 **and** k6
itself, so absolute numbers are pessimistic; the comparison is what counts.
Same database for both runs, `DEBUG=False`.

| Version | VUs | req/s | errors | p95 all | p95 home | p95 shop | p95 product | p95 add to cart |
|---|---|---|---|---|---|---|---|---|
| before (2 workers, as deployed) | 50 | 57 | 0% | 1313 ms | 1377 ms | 1351 ms | 1331 ms | 1016 ms |
| before, 5 workers | 50 | 57 | 0% | 1306 ms | 1408 ms | 1291 ms | 1263 ms | 824 ms |
| **after** | 50 | **112** | 0% | **390 ms** | **405 ms** | **411 ms** | **361 ms** | **300 ms** |
| before (2 workers, as deployed) | 100 | 52 | 0% | 3858 ms | 4296 ms | 4106 ms | 4050 ms | 2199 ms |
| before, 5 workers | 100 | 45 | 0% | 4065 ms | 4519 ms | 4208 ms | 4086 ms | 2834 ms |
| **after** | 100 | **95** | 0% | **2242 ms** | 2515 ms | 2434 ms | 2223 ms | 991 ms |
| after | 200 | 71 | 0% | 7890 ms | 9962 ms | 9707 ms | 6908 ms | 2533 ms |

Notes
- Error rate stayed 0% at every level, including 200 VUs.
- At 100+ VUs this 2-core box is CPU-bound (k6 itself shares it): requests
  wait for a free worker. Server-side time per request (from the JSON access
  log) stayed at p95 50-80 ms; the rest is queueing. More cores = more
  workers (2 x CPU + 1) = proportionally more throughput.
- Slowest endpoint before: the home page (67 ms of CPU per render). Fixed by
  caching its rendered body ({% cachedfragment %}, CSRF token and CSP nonce
  still per request): 67 ms -> 8.5 ms per render.
- Login is the slowest single request (~0.6 s) by design: Django's password
  hashing is deliberately expensive and was not changed.
- Tried 2 threads per worker (gthread): slower on 2 cores, so the default stays 1.
