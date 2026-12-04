#!/bin/sh
# Install a new ACOS image if there is one. The acos-update timer runs this every 10 minutes (docs/VPS.md).
set -eu
cd "$(dirname "$0")"

docker compose pull --quiet app

# Caddy and PostgreSQL come from Docker Hub, which allows few anonymous downloads per address. Check them once a day,
# and keep the copies already here if Docker Hub refuses.
if [ -z "$(find .last-full-pull -mmin -1440 2>/dev/null)" ]; then
	if docker compose pull --quiet; then
		touch .last-full-pull
	else
		echo "update: could not check Caddy and PostgreSQL for updates; trying again next time" >&2
	fi
fi

docker compose up -d --remove-orphans
docker image prune -f >/dev/null
