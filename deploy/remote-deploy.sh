#!/usr/bin/env bash
# Dijalankan di VPS oleh GitHub Actions (job "deploy"). Bisa juga dijalankan manual:
#   cd ~/ai-trading && APP_IMAGE=ghcr.io/mhammdalwii/ai-trading:latest bash deploy/remote-deploy.sh
# Token GHCR (opsional) dibaca dari stdin. File .env TIDAK pernah dikirim dari CI: buat sekali di VPS.
set -euo pipefail

: "${APP_IMAGE:?APP_IMAGE belum diisi}"
export APP_IMAGE
# Image MT5 (Wine 11). Kosong = tag latest di GHCR.
if [ -n "${MT5_IMAGE:-}" ]; then export MT5_IMAGE; fi

if [ ! -f .env ]; then
  echo "File .env belum ada di $(pwd). Salin dari .env.example lalu isi (lihat docs/DEPLOY.md)." >&2
  exit 1
fi

# Skrip start container mt5 dipasang lewat docker-compose; harus file (bukan folder) dan bisa dijalankan
if [ -f deploy/mt5-start.sh ]; then
  chmod 755 deploy/mt5-start.sh
elif grep -Eq '^COMPOSE_PROFILES=.*mt5' .env; then
  echo "deploy/mt5-start.sh belum ada di $(pwd)/deploy. Unduh dari repo (lihat docs/VPS-PRODUCTION.md)." >&2
  exit 1
fi

token=""
if [ ! -t 0 ]; then
  read -r token || true
fi
if [ -n "$token" ]; then
  printf '%s\n' "$token" | docker login ghcr.io -u "${GHCR_USER:-github}" --password-stdin >/dev/null
fi

echo "Menarik image $APP_IMAGE ${MT5_IMAGE:-}"
pull_status=0
# Semua service aktif (app, dan mt5 jika COMPOSE_PROFILES=mt5)
docker compose pull --quiet || pull_status=$?
if [ -n "$token" ]; then
  docker logout ghcr.io >/dev/null || true
fi
[ "$pull_status" -eq 0 ] || exit "$pull_status"

# Container mt5 ikut jalan jika COMPOSE_PROFILES=mt5 di .env; data/login MT5 tetap di volume.
docker compose up -d --remove-orphans

# File yang dipasang lewat bind mount berubah? Restart container-nya (compose tidak mendeteksinya).
restart_if_changed() {  # restart_if_changed FILE CONTAINER SERVICE
  [ -f "$1" ] && docker ps --format '{{.Names}}' | grep -qx "$2" || return 0
  local marker=".$(basename "$1").sha256" new_sum
  new_sum=$(sha256sum "$1" | cut -d' ' -f1)
  if [ "$(cat "$marker" 2>/dev/null || true)" != "$new_sum" ]; then
    echo "$1 berubah: restart container $3"
    docker compose restart "$3"
    printf '%s\n' "$new_sum" > "$marker"
  fi
}
[ -f .mt5-start.sha256 ] && [ ! -f .mt5-start.sh.sha256 ] && mv .mt5-start.sha256 .mt5-start.sh.sha256
restart_if_changed deploy/mt5-start.sh ai-trading-mt5 mt5
restart_if_changed deploy/Caddyfile ai-trading-caddy caddy

echo "Menunggu container app sehat..."
for _ in $(seq 1 30); do
  status=$(docker inspect -f '{{.State.Health.Status}}' ai-trading-app 2>/dev/null || echo unknown)
  if [ "$status" = "healthy" ]; then
    echo "Deploy selesai: $APP_IMAGE"
    docker image prune -f >/dev/null || true
    exit 0
  fi
  sleep 3
done

echo "Container app belum sehat setelah 90 detik. Log terakhir:" >&2
docker compose logs --tail 50 app >&2
exit 1
