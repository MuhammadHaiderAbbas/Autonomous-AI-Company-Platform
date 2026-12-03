#!/bin/sh
# Runs once, when the database volume is first created (docker-entrypoint-initdb.d).
# Creates the role the application uses. It must NOT be a superuser and must NOT have BYPASSRLS,
# otherwise PostgreSQL row-level security (the multi-company isolation) would not apply to it.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v app_password="$ACOS_DB_PASSWORD" <<'SQL'
CREATE ROLE acos LOGIN PASSWORD :'app_password' NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB;
CREATE DATABASE acos OWNER acos;
SQL
