#!/bin/sh
# Creates a dedicated database and role for n8n on first start of the Postgres volume.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  CREATE EXTENSION IF NOT EXISTS vector;
  CREATE USER ${N8N_DB_USER} WITH PASSWORD '${N8N_DB_PASSWORD}';
  CREATE DATABASE ${N8N_DB_NAME} OWNER ${N8N_DB_USER};
EOSQL
