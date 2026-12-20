# Git deployment

Clone the RAG repository to a clean checkout on the server. Run the following in that checkout for both the first build and updates.

```bash
git pull --ff-only origin main && bash deploy/update.sh
```

Every run fetches the latest commit of [s3dyeh/PDF main](https://github.com/s3dyeh/PDF/tree/main) into the RAG runtime's private Git cache. Run the same command after a PDF-only change, even when Git reports that RAG is already up to date. The hosted PDF service has its own deployment and stays untouched.

The build uses the exact RAG and PDF commits printed at the start. A failed fetch stops the update before Docker runs. Wait for `STAGE PASS` (React assets, API and a pgvector write and search), then `RAG ready`. The separate s3dyeh-rag Compose project has no published ports.

The runtime's `active` file stores the Docker tag `<rag-commit>-<pdf-commit>`. Keep the previous image available. If installation fails, the updater attempts to restore the previous API image, including older images tagged with a single RAG commit.

## First domain setup

Run the following in a root shell. Set RAG_HOST to the intended lower-case hostname, RAG_IP to the host IPv4 address and PROXY_ROOT to the existing proxy project directory before running the commands. Do not commit the values to Git. The proxy must use an Nginx container named nginx, mount nginx/default.conf into its conf.d directory and mount certbot/conf and certbot/www at /etc/letsencrypt and /var/www/certbot.

```bash
cd /opt/s3dyeh-rag-runtime
umask 077
printf '%s\n' "${RAG_HOST:?}" > domain
printf '%s\n' "${RAG_IP:?}" > address
printf '%s\n' "${PROXY_ROOT:?}" > proxy-root
bash domain.sh prepare
```

Check the backup location. Preparation connects the proxy to the isolated RAG network and adds one include to the existing configuration, then checks and reloads Nginx. Wait for HTTP ready before adding the DNS A record. After DNS resolves only to the intended IPv4 address, run the following in the runtime directory.

```bash
bash domain.sh enable
bash domain.sh check
```

Certbot uses an independent certificate directory. Read the terms before accepting. The verification checks that anonymous users receive 401, the authenticated API responds and the renewal timer is active. Use the login rag and read rag.password privately on the host. Keep .env and passwords outside Git. To configure automatic OpenAI indexing, edit OPENAI_API_KEY in the runtime .env and run the updater from the checkout. Treat the checkout as trusted code.

## Persistence

Keep both volumes, the runtime directory and its credentials. The active selection and conversation focus are transient. Text, pgvector data, graph files and review decisions may persist after clearing a chat. Back up both volumes together. A service restart clears active sessions. Run bash domain.sh reconnect in the runtime directory if Nginx is recreated. Use bash domain.sh check after a proxy change.

The pgvector profile requires OPENAI_API_KEY in the runtime .env. New uploads automatically send previously unseen released text to OpenAI. The deployment probe uses local vectors only. Verify the upload policy by checking for auto_index in the authenticated health response. Re-upload a small export to check that existing rows are reported with zero additional tokens.
