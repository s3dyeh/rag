#!/usr/bin/env bash
# Build the committed app and its pinned PDF dependency, never the live PDF checkout.
set -euo pipefail
umask 077
repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$repo"
git diff --quiet HEAD -- deploy realknowledgehub_rag web pyproject.toml uv.lock || { echo 'Commit or review local changes first'; exit 1; }
runtime=/opt/s3dyeh-rag-runtime
pdf=6c7e6f17b956b0c91e62577289606b6181031432
revision=$(git rev-parse HEAD)
mkdir -p -m 700 "$runtime"
exec 8>"$runtime/update.lock"
flock -n 8
if [[ ! -d "$runtime/pdf.git" ]]; then
    git init --bare -q "$runtime/pdf.git"
fi
if ! git --git-dir="$runtime/pdf.git" cat-file -e "$pdf^{commit}" 2>/dev/null; then
    git --git-dir="$runtime/pdf.git" fetch --depth 1 https://github.com/s3dyeh/PDF.git "$pdf"
fi
context=$(mktemp -d "$runtime/release.XXXXXXXX")
git archive HEAD web realknowledgehub_rag pyproject.toml uv.lock deploy | tar -x -C "$context"
mkdir "$context/pdf"
git --git-dir="$runtime/pdf.git" archive "$pdf" pyproject.toml realsoft_pdf | tar -x -C "$context/pdf"
cp "$context/deploy/Dockerfile" "$context/deploy/.dockerignore" "$context/"
chmod -R a+rX "$context/pdf" "$context/realknowledgehub_rag" "$context/web"
export RAG_TAG="$revision"
docker build --tag "s3dyeh-rag:$revision" "$context"
cd "$runtime"
for f in compose.yaml domain.sh probe.py init-db.sh install.sh; do
    install -m 700 "$context/deploy/$f" "$f"
done
previous=$(cat active 2>/dev/null || true)
if bash install.sh; then
    echo "$revision" > active
    echo "RAG ready $revision"
else
    if [[ "$previous" =~ ^[0-9a-f]{40}$ && "$previous" != "$revision" ]]; then
        echo "Restoring previous RAG image $previous"
        RAG_TAG="$previous" docker compose up -d --no-deps --no-build --wait api
    fi
    exit 1
fi
