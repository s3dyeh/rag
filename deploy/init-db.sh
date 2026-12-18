#!/bin/sh
set -eu
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1 -v app_password="$RAG_DB_PASSWORD" <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE USER rag_app PASSWORD :'app_password';
GRANT CONNECT ON DATABASE rag TO rag_app;
GRANT USAGE, CREATE ON SCHEMA public TO rag_app;
SQL
