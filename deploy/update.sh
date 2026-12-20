#!/usr/bin/env bash
# Resolve PDF main once per deployment in the RAG runtime's separate Git cache.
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
if [[ ! -d "$runtime/pdf.git" ]]; then
    git init --bare -q "$runtime/pdf.git"
fi
pdf_git=(git --git-dir="$runtime/pdf.git")
"${pdf_git[@]}" fetch --no-tags --depth=1 https://github.com/s3dyeh/PDF.git refs/heads/main
pdf=$("${pdf_git[@]}" rev-parse --verify 'FETCH_HEAD^{commit}')
echo "RAG $revision | PDF $pdf"
# A PDF-only release must leave the previous RAG image available for rollback.
export RAG_TAG="$revision-$pdf"
context=$(mktemp -d "$runtime/release.XXXXXXXX")
git archive "$revision" web realknowledgehub_rag pyproject.toml uv.lock deploy | tar -x -C "$context"
mkdir "$context/pdf"
"${pdf_git[@]}" archive "$pdf" pyproject.toml s3dyeh | tar -x -C "$context/pdf"
cp "$context/deploy/Dockerfile" "$context/deploy/.dockerignore" "$context/"
chmod -R a+rX "$context/pdf" "$context/realknowledgehub_rag" "$context/web"
docker build --label "org.opencontainers.image.revision=$revision" --label "pdf.revision=$pdf" \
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
