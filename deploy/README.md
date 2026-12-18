# React and FastAPI on Contabo

This release runs as one private web application with a separate PostgreSQL 17 database and pgvector. The existing Nginx container terminates HTTPS and requires HTTP Basic authentication for the entire site. Only the RAG application joins its proxy network. Neither Compose service publishes a host port.

## Package

Run in the RAG checkout beside the matching PDF checkout on a machine with Python 3.13, uv and Node 22.12 or later.

```powershell
uv sync --locked --extra test
.venv/Scripts/python.exe -m pytest -q
npm --prefix web ci
npm --prefix web run build
.venv/Scripts/python.exe deploy/bundle.py
```

The bundle includes compiled React assets, the PDF library, Python source, pinned dependencies and deployment scripts. The build excludes samples, books, vector stores, model files and credentials. Transfer the resulting archive privately via SFTP to /root and verify the printed SHA-256 digest on the server.

## First installation

Use the designated Contabo host and the existing proxy mounts under /root/docker/frontend. Run as root. The directory creation intentionally fails if there is an existing deployment.

```bash
mkdir -m 700 /opt/s3dyeh-rag &&
cd /opt/s3dyeh-rag &&
tar -xzf /root/s3dyeh-rag.tar.gz &&
bash install.sh
```

Wait for STAGE PASS. The installer creates random credentials only on first installation. It verifies a write and a nearest-neighbour lookup through LightRAG. The database role used by the service has no superuser privileges.

## Connect the proxy

Before publishing, inspect the shared Nginx configuration and confirm that the intended certificate files and host mounts still match. Run the following command in /opt/s3dyeh-rag.

```bash
bash domain.sh prepare
```

This connects the proxy to the dedicated Docker network, backs up the mounted configuration, adds one include and verifies a graceful reload. During preparation the site redirects HTTP to HTTPS and rejects TLS handshakes. Keep the printed backup path. After HTTP ready, create an A record named `rag` at GoDaddy for 194.195.87.213. Leave other records unchanged. Check for conflicting IPv6 or CNAME records. Wait for DNS resolution before enabling TLS.

```bash
bash domain.sh enable
bash domain.sh check
```

Certbot uses an independent ACME directory and a systemd renewal timer. Read the terms before accepting. The user is `rag`. Read /opt/s3dyeh-rag/rag.password privately on the host. The .env file contains the database passwords. If desired, add OPENAI_API_KEY there and recreate only the api service with `docker compose up -d --no-deps --wait api`. Recreating it resets active chats. Uploads never request OpenAI embeddings by default.

## Maintenance

If Nginx itself is recreated, run `bash domain.sh reconnect` and `bash domain.sh check`. Keep the existing RAG project directory, .env, rag.password, pgdata and index volumes for future updates. Back up the database and index together. Source texts and embeddings can remain in these stores after a browser session ends. Removing a file from the active selection only clears the chat selection.

If needed, disable only this virtual host by removing the single RAG include from the mounted default.conf in place. Preserve subsequent edits to other sites. Check with `docker exec nginx nginx -t` before `docker exec nginx nginx -s reload`. Stop the RAG containers with `docker compose stop` from the RAG directory and disable the RAG renewal timer. Leave data volumes in place.
