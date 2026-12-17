#!/usr/bin/env bash
# The load-test baseline: the same mix of simulated customers at each user count, against a running stack
# (STUB_MODELS=true docker compose up --build). Locust's CSVs go to load/runs/; python -m load.report reads them.
# Stats reset once every user has started, so each row is steady state, not the ramp up.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p runs
for users in ${USERS:-10 25 50 100 150 200}; do
  uvx --from locust==2.48.0 locust -f locustfile.py --headless --host "${HOST:-http://localhost:8000}" \
    --users "$users" --spawn-rate 20 --run-time "${RUN_TIME:-100s}" --reset-stats --csv "runs/u$users" --only-summary
done
