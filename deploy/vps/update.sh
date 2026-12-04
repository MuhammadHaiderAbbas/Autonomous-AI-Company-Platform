#!/bin/sh
# Pull the newest ACOS image (built by GitHub Actions after CI passes) and restart only what changed.
# acos-update.timer runs this every 10 minutes; run it by hand to update now.
set -eu
cd "$(dirname "$0")"
docker compose pull --quiet
docker compose up -d --remove-orphans
docker image prune -f >/dev/null
