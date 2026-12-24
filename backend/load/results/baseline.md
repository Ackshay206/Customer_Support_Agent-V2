# Load-test baseline

Stand-in models: 0.6 s per model call, 0.2 s per embedding. Reply times are seconds from sending the message to the last event, p50 / p95. Headers is the time to POST /chat's response headers, which grows when requests wait for a free thread.

| users | turns/s | failed | policy reply | credit reply | reply after interrupting | headers p95 (ms) |
|---|---|---|---|---|---|---|
| 10 | 1.1 | 0.0% | 2.7 / 2.8 | 5.2 / 5.3 | 3.5 / 3.6 | 26 |
| 50 | 5.6 | 0.0% | 2.7 / 2.8 | 5.1 / 5.3 | 3.5 / 3.6 | 40 |
| 100 | 11.3 | 0.0% | 2.7 / 2.8 | 5.1 / 5.3 | 3.5 / 3.5 | 59 |
| 200 | 22.0 | 0.0% | 2.7 / 2.9 | 5.2 / 5.4 | 3.5 / 3.7 | 120 |
| 300 | 28.7 | 0.0% | 3.9 / 5.4 | 6.8 / 8.6 | 4.7 / 6.5 | 710 |
| 400 | 21.4 | 0.0% | 10.0 / 15.0 | 18.0 / 20.0 | 12.0 / 16.0 | 3700 |
| 600 | 15.8 | 1.1% | 25.0 / 29.0 | 46.0 / 52.0 | 33.0 / 36.0 | 6200 |

Errors behind failed turns:
- 600 users: busy ×12
