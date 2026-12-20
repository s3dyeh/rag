#!/usr/bin/env bash
# Build the committed RAG revision with its locked PyPI dependencies.
set -euo pipefail
umask 077
repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$repo"
runtime=/opt/s3dyeh-rag-runtime
mkdir -p -m 700 "$runtime"
exec 8>"$runtime/update.lock"
flock -n 8
revision=$(git rev-parse --verify 'HEAD^{commit}')
git diff --quiet "$revision" -- deploy realknowledgehub_rag web pyproject.toml uv.lock || { echo 'Commit or review local changes first'; exit 1; }
echo "RAG $revision"
export RAG_TAG="$revision"
context=$(mktemp -d "$runtime/release.XXXXXXXX")
git archive "$revision" web realknowledgehub_rag pyproject.toml uv.lock deploy | tar -x -C "$context"
cp "$context/deploy/Dockerfile" "$context/deploy/.dockerignore" "$context/"
chmod -R a+rX "$context/realknowledgehub_rag" "$context/web"
docker build --label "org.opencontainers.image.revision=$revision" \
    --tag "s3dyeh-rag:$RAG_TAG" "$context"
cd "$runtime"
for f in compose.yaml domain.sh probe.py init-db.sh install.sh; do
    install -m 700 "$context/deploy/$f" "$f"
done
previous=$(cat active 2>/dev/null || true)
unset OPENAI_API_KEY
if bash install.sh; then
    echo "$RAG_TAG" > active.new
    mv active.new active
    echo "RAG ready $RAG_TAG"
else
    if [[ "$previous" =~ ^[0-9a-f]{40}(-[0-9a-f]{40})?$ && "$previous" != "$RAG_TAG" ]]; then
        echo "Restoring previous RAG image $previous"
        RAG_TAG="$previous" docker compose up -d --no-deps --no-build --pull never --wait api
    fi
    exit 1
fi
