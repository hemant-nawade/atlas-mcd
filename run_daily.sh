#!/usr/bin/env bash
# Atlas daily job without Docker/systemd (cron):  30 2 * * *  /opt/atlas/run_daily.sh
# collect -> load -> snapshot -> integrity check -> publish. V1: no --allow-prototype (non-commercial sources stay off).
cd "$(dirname "$0")" && source .venv/bin/activate && python -m atlas.scheduler --once
