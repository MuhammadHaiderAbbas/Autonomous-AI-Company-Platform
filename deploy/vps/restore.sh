#!/bin/sh
# Load a backup made by backup.sh into ACOS's database. The database must already have ACOS's tables at the same
# version (the app creates them on start) and no data yet. From /opt/acos:
#
#   docker compose stop app
#   docker compose run --rm --entrypoint sh backup /restore.sh /backups/acos-<date>.tar.gz
#   docker compose start app
#
# Loading rows needs a role that row-level security does not apply to:
#   - With the local database, the postgres superuser is used automatically.
#   - With Supabase, set RESTORE_DATABASE_URL to the session pooler address with the postgres user, e.g.
#     docker compose run --rm -e RESTORE_DATABASE_URL='postgresql://postgres.<ref>:<password>@...:5432/postgres' ...
set -eu

archive=${1:?usage: restore.sh /backups/acos-<date>.tar.gz}
schema=${DATABASE_SCHEMA:-public}
case "$schema" in *[!a-z0-9_]* | "") echo "restore: DATABASE_SCHEMA must be a lowercase name" >&2; exit 1 ;; esac
if [ -n "${RESTORE_DATABASE_URL:-}" ]; then
	url=$RESTORE_DATABASE_URL
elif [ -n "${POSTGRES_PASSWORD:-}" ]; then
	url="postgresql://postgres:$POSTGRES_PASSWORD@db:5432/acos"
else
	echo "Set RESTORE_DATABASE_URL to an admin connection (see the top of this file)." >&2
	exit 1
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
tar -C "$work" -xzf "$archive"
q() { psql "$url" -XAt -v ON_ERROR_STOP=1 -v schema="$schema" "$@"; }

# The same schema version as the backup.
backup_version=$(tail -n +2 "$work/data/alembic_version.csv")
target_version=$(q -c "SELECT version_num FROM \"$schema\".alembic_version")
if [ "$backup_version" != "$target_version" ]; then
	echo "The backup is from version $backup_version but the database is at $target_version." >&2
	echo "Start this ACOS version once on an empty database, or restore into the matching version." >&2
	exit 1
fi

# Tables in an order that satisfies their foreign keys: parents before children.
order=$(q <<'SQL'
WITH RECURSIVE edges AS (
    SELECT c.relname AS child, p.relname AS parent
    FROM pg_constraint k
    JOIN pg_class c ON c.oid = k.conrelid
    JOIN pg_class p ON p.oid = k.confrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE k.contype = 'f' AND n.nspname = :'schema' AND c.oid <> p.oid
), depth(t, d) AS (
    SELECT tablename::text, 0 FROM pg_tables WHERE schemaname = :'schema'
    UNION ALL
    SELECT e.child::text, depth.d + 1 FROM depth JOIN edges e ON e.parent = depth.t WHERE depth.d < 50
)
SELECT t FROM depth GROUP BY t ORDER BY max(d), t;
SQL
)

# Rows the app creates for itself on start are not restored: the schema version, the runner's state (its salt only
# keys rate limits) and the rate-limit windows.
skip=" alembic_version runner_state rate_limits "
loaded=0
for table in $order; do
	case "$skip" in *" $table "*) continue ;; esac
	if [ -f "$work/data/$table.csv" ]; then loaded=$((loaded + 1)); fi
done
{
	echo "BEGIN;"
	echo "SET app.system = 'on';"
	for table in $order; do
		case "$skip" in *" $table "*) continue ;; esac
		[ -f "$work/data/$table.csv" ] || continue
		printf 'DO $$ BEGIN IF EXISTS (SELECT FROM "%s"."%s") THEN RAISE EXCEPTION %s; END IF; END $$;\n' \
			"$schema" "$table" "'$table already has data: restore into an empty database'"
		printf '\\copy "%s"."%s" FROM %s WITH (FORMAT csv, HEADER)\n' "$schema" "$table" "'$work/data/$table.csv'"
	done
	# Identity columns continue after the restored rows.
	cat <<SQL
SELECT format('SELECT setval(%L, coalesce((SELECT max(%I) FROM %I.%I), 0) + 1, false)',
              pg_get_serial_sequence(format('%I.%I', table_schema, table_name), column_name),
              column_name, table_schema, table_name)
FROM information_schema.columns WHERE table_schema = '$schema' AND is_identity = 'YES'
\\gexec
COMMIT;
SQL
} >"$work/restore.sql"
psql "$url" -X -q -v ON_ERROR_STOP=1 -f "$work/restore.sql" >/dev/null
echo "restore: loaded $loaded tables from $(basename "$archive")"
