FROM node:24-bookworm-slim AS frontend
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html web/src.jsx web/style.css ./
COPY realknowledgehub_rag/ui/ /src/realknowledgehub_rag/ui/
RUN npm run build && cp /src/realknowledgehub_rag/ui/Noto-LICENSE.txt dist/

FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 HF_HUB_OFFLINE=1
WORKDIR /srv/RealKnowledgeHub-RAG
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libstdc++6 ca-certificates && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir uv==0.10.9
COPY pyproject.toml uv.lock ./
COPY pdf/pyproject.toml ../RealKnowledgeHub-PDF/
RUN uv sync --frozen --no-dev --no-cache --no-install-project --no-install-package realsoft-pdf --no-install-package gradio
ENV PATH=/srv/RealKnowledgeHub-RAG/.venv/bin:$PATH
COPY pdf/realsoft_pdf ./realsoft_pdf
COPY realknowledgehub_rag ./realknowledgehub_rag
COPY --from=frontend /src/web/dist ./web/dist
RUN mkdir /data && chown 10001:10001 /data && chmod -R a+rX realsoft_pdf realknowledgehub_rag web
USER 10001:10001
RUN python -c "import asyncpg,pgvector;from realknowledgehub_rag.api import create_app,WEB;assert (WEB/'index.html').is_file();create_app()"
CMD ["python","-m","uvicorn","realknowledgehub_rag.api:create_app","--factory","--host","0.0.0.0","--port","8000","--no-access-log","--no-proxy-headers"]
