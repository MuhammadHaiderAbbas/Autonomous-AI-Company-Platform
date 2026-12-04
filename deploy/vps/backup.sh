#!/bin/sh
# Nightly backup of ACOS's database (the backup service in compose.yml). Each backup is one file in ./backups:
#   acos-<date>.tar.gz = schema.sql (pg_dump --schema-only) + data/<table>.csv
# Backups are kept for 14 days. restore.sh loads one back (docs/VPS.md).
#
# The data is read in one psql session with ACOS's system scope switched on. Row-level security applies to ACOS's own
# role, and a plain pg_dump as that role would fail. This works through Supabase's pooler too.
# Run once instead of nightly with: sh backup.sh --once
set -eu

url=$(printf '%s' "${DATABASE_URL:?DATABASE_URL is not set}" | sed -e 's#^postgresql+asyncpg://#postgresql://#' -e 's#^postgres://#postgresql://#')
schema=${DATABASE_SCHEMA:-public}
case "$schema" in *[!a-z0-9_]* | "") echo "backup: DATABASE_SCHEMA must be a lowercase name" >&2; exit 1 ;; esac

backup_once() {
	stamp=$(date -u +%Y%m%d-%H%M%S)
	work=$(mktemp -d /backups/.work-XXXXXX)
	trap 'rm -rf "$work"' EXIT
	mkdir "$work/data"
	pg_dump --schema-only --no-owner --no-privileges --schema="$schema" --file="$work/schema.sql" "$url"
	tables=$(echo "SELECT tablename FROM pg_tables WHERE schemaname = :'schema' ORDER BY 1" |
		psql "$url" -XAt -v ON_ERROR_STOP=1 -v schema="$schema")
	{
		echo "SET app.system = 'on';"
		for table in $tables; do
			printf '\\copy (SELECT * FROM "%s"."%s") TO %s WITH (FORMAT csv, HEADER)\n' \
				"$schema" "$table" "'$work/data/$table.csv'"
		done
	} >"$work/copy.sql"
	psql "$url" -X -q -v ON_ERROR_STOP=1 -f "$work/copy.sql"
	rm "$work/copy.sql"
	tar -C "$work" -czf "/backups/acos-$stamp.tar.gz.part" schema.sql data
	mv "/backups/acos-$stamp.tar.gz.part" "/backups/acos-$stamp.tar.gz"
	rm -rf "$work"
	trap - EXIT
	echo "backup: wrote acos-$stamp.tar.gz ($(du -h "/backups/acos-$stamp.tar.gz" | cut -f1), $(echo "$tables" | wc -w) tables)"
	find /backups -name 'acos-*.tar.gz' -mtime +14 -delete
}

if [ "${1:-}" = --once ]; then
	backup_once
	exit 0
fi

sleep 120  # let the app start (and migrate) first
while true; do
	if backup_once; then
		sleep 86400
	else
		echo "backup: failed; trying again in an hour" >&2
		sleep 3600
	fi
done
