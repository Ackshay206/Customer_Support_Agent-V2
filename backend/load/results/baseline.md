# Load-test baseline

Stand-in models: 0.6 s per model call, 0.2 s per embedding. Reply times are seconds from sending the message to the last event, p50 / p95. Headers is the time to POST /chat's response headers, which grows when requests wait for a free thread.

| users | turns/s | failed | policy reply | credit reply | reply after interrupting | headers p95 (ms) |
|---|---|---|---|---|---|---|
| 10 | 1.1 | 0.0% | 2.7 / 2.8 | 5.2 / 5.3 | 3.5 / 3.5 | 22 |
| 25 | 2.8 | 0.0% | 2.7 / 2.9 | 5.2 / 5.4 | 3.5 / 3.6 | 38 |
| 50 | 5.7 | 0.0% | 2.7 / 2.8 | 5.1 / 5.2 | 3.5 / 3.6 | 45 |
| 100 | 11.3 | 0.0% | 2.7 / 3.1 | 5.2 / 5.5 | 3.5 / 3.6 | 200 |
| 150 | 15.9 | 0.0% | 3.1 / 3.4 | 5.6 / 5.8 | 3.6 / 3.9 | 360 |
| 200 | 20.4 | 0.0% | 3.6 / 4.0 | 6.1 / 6.5 | 3.8 / 4.3 | 610 |
| 300 | 23.1 | 0.0% | 7.4 / 9.8 | 9.6 / 12.0 | 5.4 / 8.6 | 2300 |
| 400 | 20.8 | 0.0% | 15.0 / 18.0 | 17.0 / 20.0 | 5.6 / 14.0 | 6200 |
| 600 | 18.1 | 0.0% | 26.0 / 31.0 | 29.0 / 41.0 | 13.0 / 30.0 | 13000 |

No turn failed.
