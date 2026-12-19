#!/usr/bin/env bash
set -euo pipefail
umask 077
cd /opt/s3dyeh-rag-runtime
: "${RAG_TAG:?Use deploy/update.sh from the Git checkout}"
exec 9>.deploy.lock
flock -n 9
if [[ ! -e .env ]]; then
    (set -C; printf 'DB_ADMIN=%s\nDB_PASS=%s\nOPENAI_API_KEY=\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" >.env)
fi
if [[ ! -e rag.password ]]; then
    (set -C; openssl rand -hex 20 > rag.password)
fi
chmod 600 .env rag.password
grep -Eq '^[a-f0-9]{40}$' rag.password
chmod 755 init-db.sh
# Use the credentials saved in the private runtime directory, even if the
# invoking SSH session still exports an older key.
unset OPENAI_API_KEY
docker compose config --quiet
docker compose up -d --no-build --wait --wait-timeout 200
docker compose exec -T api python - < probe.py
docker compose ps
echo 'STAGE PASS - private only'
