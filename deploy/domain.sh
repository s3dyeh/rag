#!/usr/bin/env bash
set -euo pipefail
umask 077
app=/opt/s3dyeh-rag-runtime
cd "$app"
site=$(cat domain)
ip=$(cat address)
dir=$(cat proxy-root)
[[ "$site" =~ ^[a-z0-9-]+([.][a-z0-9-]+)+$ && "$ip" =~ ^[0-9.]+$ && "$dir" = /* ]]
conf=$dir/nginx/default.conf
root=$dir/certbot/www
base=$dir/certbot/conf/s3dyeh-rag
net=s3dyeh-rag-proxy
file=$base/site.conf
inc='include /etc/letsencrypt/s3dyeh-rag/site.conf;'
exec 9>.deploy.lock
flock -n 9
cert() {
    certbot "$@" --config-dir "$base/acme" --work-dir "$app/work" --logs-dir "$app/logs" --cert-name "$site"
}
connect() {
    [[ $(docker network inspect "$net" -f '{{.Internal}}') == true ]]
    [[ $(docker network inspect "$net" -f '{{index .Labels "com.docker.compose.project"}}') == s3dyeh-rag ]]
    if ! docker network inspect "$net" -f '{{range .Containers}}{{println .Name}}{{end}}' | grep -Fx nginx >/dev/null; then
        docker network connect "$net" nginx
    fi
}
reload() { docker exec nginx nginx -t && docker exec nginx nginx -s reload; }
verify() {
    local status
    status=$(curl --noproxy '*' --resolve "$site:443:127.0.0.1" -sS -o /dev/null -w '%{http_code}' "https://$site/api/health") || return 1
    [[ $status == 401 ]] || return 1
    printf 'user = "rag:%s"\n' "$(cat rag.password)" | curl --noproxy '*' --resolve "$site:443:127.0.0.1" -fsS -K - "https://$site/api/health" | grep -F 'pgvector'
}
write_conf() {
    cat <<'HTTP'
server {
    listen 80;
    server_name RAG_HOSTNAME;
    location ^~ /.well-known/acme-challenge/ { root /var/www/certbot; try_files $uri =404; }
    location / { return 308 https://RAG_HOSTNAME$request_uri; }
}
server {
    listen 443 ssl;
    server_name RAG_HOSTNAME;
HTTP
    if [[ $1 == prepare ]]; then
        echo '    ssl_reject_handshake on; return 444;'
    else
        cat <<'HTTPS'
    ssl_certificate /etc/letsencrypt/s3dyeh-rag/acme/live/RAG_HOSTNAME/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/s3dyeh-rag/acme/live/RAG_HOSTNAME/privkey.pem;
    resolver 127.0.0.11 valid=15s ipv6=off;
    auth_basic "S3dyeh";
    auth_basic_user_file /etc/letsencrypt/s3dyeh-rag/users;
    client_max_body_size 129m;
    access_log off;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy no-referrer always;
    add_header Cache-Control "private, no-store" always;
    location / {
        set $rag_service s3dyeh-rag-api:8000;
        proxy_pass http://$rag_service;
        proxy_set_header Authorization "";
        proxy_set_header Host RAG_HOSTNAME;
        proxy_http_version 1.1;
        proxy_read_timeout 900s;
        proxy_send_timeout 900s;
        proxy_request_buffering off;
    }
HTTPS
    fi
    echo '}'
}
activate() {
    local mode=$1 first=0 backup
    backup=$(mktemp -d "$app/backup.XXXXXXXX")
    echo "Backup $backup"
    cp "$conf" "$backup/default.conf"
    if grep -Fxq "$inc" "$conf"; then
        cp "$file" "$backup/site.conf"
    else
        [[ $mode == prepare && ! -e "$file" ]]
        if docker exec nginx nginx -T 2>/dev/null | grep -F "$site" >/dev/null; then echo "Domain in use"; exit 1; fi
        first=1
    fi
    write_conf "$mode" | sed "s/RAG_HOSTNAME/$site/g" > "$base/site.new"
    cmp "$conf" "$backup/default.conf"
    mv "$base/site.new" "$file"
    if ((first)); then printf '\n%s\n' "$inc" >> "$conf"; fi
    cp "$conf" "$backup/candidate"
    if reload; then
        sleep 3
        if [[ $mode == enable ]]; then
            if verify; then return; fi
        elif curl --noproxy '*' --resolve "$site:80:127.0.0.1" -fsS -o /dev/null -w '%{redirect_url}' "http://$site/" | grep -Fx "https://$site/"; then return
        fi
    fi
    cmp "$conf" "$backup/candidate" || { echo 'Concurrent edit - inspect backup'; exit 1; }
    if ((first)); then
        cat "$backup/default.conf" > "$conf"
        mv "$file" "$backup/rejected"
    else
        cp "$backup/site.conf" "$file"
    fi
    reload
    echo 'Verification failed, configuration restored'
    exit 1
}
timer() {
    local unit=/etc/systemd/system/s3dyeh-rag-renew
    for f in "$unit.service" "$unit.timer"; do
      if [[ -e $f ]] && ! grep -q '^# Managed by s3dyeh-rag$' "$f"; then echo "Existing unit $f"; exit 1; fi
    done
    cat >"$unit.service" <<'SERVICE'
# Managed by s3dyeh-rag
[Unit]
Description=Renew RAG certificate
After=docker.service network-online.target
[Service]
Type=oneshot
ExecStart=/bin/bash /opt/s3dyeh-rag-runtime/domain.sh renew
SERVICE
    cat >"$unit.timer" <<'TIMER'
# Managed by s3dyeh-rag
[Unit]
Description=Check RAG certificate twice per day
[Timer]
OnCalendar=*-*-* 04,16:00:00
RandomizedDelaySec=30m
Persistent=true
[Install]
WantedBy=timers.target
TIMER
    chmod 644 "$unit.service" "$unit.timer"
    systemctl daemon-reload
    systemctl enable --now s3dyeh-rag-renew.timer
    systemctl is-active s3dyeh-rag-renew.timer
}
case "$1" in
    prepare|enable)
        docker exec nginx nginx -t
        docker exec nginx cat /etc/nginx/conf.d/default.conf | cmp - "$conf"
        [[ "$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q api)")" == healthy ]]
        connect
        mkdir -p "$base"
        chmod 711 "$base"
        if [[ $1 == prepare ]]; then
            if ! grep -Fxq "$inc" "$conf"; then activate prepare; fi
            echo "HTTP ready"
        else
            grep -Fxq "$inc" "$conf"
            python3 -c 'import socket,sys; a={s[4][0] for s in socket.getaddrinfo(sys.argv[1],443)};sys.exit(0 if a=={sys.argv[2]} else "Unexpected DNS "+str(a))' "$site" "$ip"
            cert certonly --webroot -w "$root" -d "$site" --keep-until-expiring
            grep -Eq '^[a-f0-9]{40}$' rag.password
            printf 'rag:%s\n' "$(openssl passwd -apr1 -stdin < rag.password)" > "$base/users"
            chmod 644 "$base/users"
            activate enable
            timer
            echo 'HTTPS PASS'
        fi ;;
    check) verify && systemctl is-active s3dyeh-rag-renew.timer ;;
    reconnect) connect ;;
    renew) connect; cert renew --quiet --deploy-hook 'docker exec nginx nginx -t && docker exec nginx nginx -s reload' ;;
    *) echo 'Expected prepare, enable, check, renew or reconnect'; exit 2 ;;
esac
