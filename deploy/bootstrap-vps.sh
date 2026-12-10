#!/usr/bin/env bash
# Persiapan VPS baru untuk produksi (Ubuntu 24.04 / 26.04, x86_64). Dijalankan sebagai ROOT.
#
#   Tahap 1:  bash bootstrap-vps.sh
#             update sistem, swap, firewall, fail2ban, update keamanan otomatis, Docker,
#             user "deploy" (bukan root) + kunci SSH laptop, folder ~/ai-trading.
#   Tahap 2:  bash bootstrap-vps.sh --kunci-ssh
#             SETELAH berhasil login sebagai user deploy di jendela lain: matikan login root
#             dan login password lewat SSH (hanya kunci SSH yang diterima).
#
# Aman dijalankan ulang. Panduan lengkap: docs/VPS-PRODUCTION.md
set -euo pipefail

DEPLOY_USER="${DEPLOY_USER:-deploy}"
SWAP_SIZE="${SWAP_SIZE:-4G}"
RAW="https://raw.githubusercontent.com/mhammdalwii/ai-trading/main"

info() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[!] %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m[x] %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Jalankan sebagai root (login: ssh root@IP_VPS)."
[ "$(uname -m)" = "x86_64" ] || die "MT5 di Wine hanya jalan di VPS x86_64 (amd64), bukan ARM."
. /etc/os-release
[ "${ID:-}" = "ubuntu" ] || warn "Skrip ini diuji untuk Ubuntu, terdeteksi: ${PRETTY_NAME:-?}"

home_dir() { getent passwd "$DEPLOY_USER" | cut -d: -f6; }

# Public key utuh? (kunci yang terpotong/terbelah saat disalin dari Command Prompt ditolak)
valid_key() {
  local f rc
  f="$(mktemp)"
  printf '%s\n' "$1" > "$f"
  ssh-keygen -l -f "$f" >/dev/null 2>&1 && rc=0 || rc=1
  rm -f "$f"
  return "$rc"
}

# Jumlah kunci login yang valid di authorized_keys, tanpa kunci deploy GitHub Actions
count_login_keys() {
  local n=0 line
  [ -f "$1" ] || { echo 0; return; }
  while IFS= read -r line; do
    case "$line" in ""|\#*|*github-actions-deploy*) continue ;; esac
    valid_key "$line" && n=$((n + 1))
  done < "$1"
  echo "$n"
}

lock_ssh() {
  local keys
  id "$DEPLOY_USER" >/dev/null 2>&1 || die "User $DEPLOY_USER belum ada. Jalankan tahap 1 dulu."
  keys="$(home_dir)/.ssh/authorized_keys"
  [ "$(count_login_keys "$keys")" -gt 0 ] || die "Tidak ada kunci SSH laptop yang valid di $keys. Tambahkan dulu (docs/VPS-PRODUCTION.md), kalau tidak Anda bisa terkunci di luar."
  cat <<MSG

PENTING: lanjutkan HANYA jika Anda sudah berhasil login di jendela terminal lain dengan:
    ssh -o PasswordAuthentication=no $DEPLOY_USER@IP_VPS
TANPA ditanya password login (hanya passphrase kunci, jika ada), dan "sudo -v" di sana berhasil.
Jika ditanya password atau muncul "Permission denied (publickey)", kunci laptop belum terpasang. Jangan tutup jendela root ini sampai tes ulang berhasil.
MSG
  read -r -p "Sudah berhasil login sebagai $DEPLOY_USER? (ketik ya): " ok
  [ "$ok" = "ya" ] || die "Dibatalkan. Tidak ada yang diubah."

  info "Mengunci SSH: root dan password dimatikan, hanya kunci SSH user $DEPLOY_USER"
  # Nama 00- agar dibaca lebih dulu dari 50-cloud-init.conf (di sshd, nilai pertama yang menang)
  cat > /etc/ssh/sshd_config.d/00-ai-trading.conf <<CONF
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AllowUsers $DEPLOY_USER
MaxAuthTries 4
CONF
  if ! sshd -t; then
    rm -f /etc/ssh/sshd_config.d/00-ai-trading.conf
    die "Konfigurasi SSH tidak valid, perubahan dibatalkan."
  fi
  systemctl restart ssh 2>/dev/null || systemctl restart sshd
  cat <<MSG

Selesai. Buka jendela terminal BARU dan tes:   ssh $DEPLOY_USER@IP_VPS
Jika berhasil, jendela root ini boleh ditutup. Mulai sekarang login selalu sebagai $DEPLOY_USER.
(Jika gagal: jendela ini masih terbuka, hapus /etc/ssh/sshd_config.d/00-ai-trading.conf lalu
 jalankan "systemctl restart ssh". Konsol web penyedia VPS juga tetap bisa dipakai.)
MSG
}

if [ "${1:-}" = "--kunci-ssh" ]; then
  lock_ssh
  exit 0
fi

export DEBIAN_FRONTEND=noninteractive

info "Update sistem dan pasang paket dasar"
apt-get update -y
apt-get -y -o Dpkg::Options::=--force-confold upgrade
apt-get install -y ca-certificates curl ufw fail2ban unattended-upgrades python3 nano

info "Update keamanan otomatis (tanpa restart otomatis)"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
CONF
systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true

info "fail2ban: blokir IP yang berulang kali gagal login SSH"
cat > /etc/fail2ban/jail.d/ai-trading.local <<'CONF'
[sshd]
enabled = true
backend = systemd
maxretry = 5
findtime = 10m
bantime = 1h
CONF
systemctl enable fail2ban >/dev/null 2>&1 || true
systemctl restart fail2ban || warn "fail2ban gagal start, cek: journalctl -u fail2ban"

if swapon --show | grep -q .; then
  info "Swap sudah ada, dilewati"
else
  info "Membuat swap $SWAP_SIZE (/swapfile)"
  fallocate -l "$SWAP_SIZE" /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=4096
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-ai-trading-swap.conf
  sysctl -q --system || true
fi

if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  info "Docker sudah terpasang: $(docker --version)"
else
  info "Memasang Docker Engine + compose (repo resmi Docker)"
  if ! curl -fsSL https://get.docker.com | sh; then
    warn "Repo resmi Docker gagal, memakai paket Ubuntu (docker.io)"
    apt-get install -y docker.io docker-compose-v2 || apt-get install -y docker.io docker-compose-plugin
  fi
fi
if [ ! -f /etc/docker/daemon.json ]; then
  # Batasi ukuran log container agar disk tidak penuh
  mkdir -p /etc/docker
  cat > /etc/docker/daemon.json <<'CONF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
CONF
fi
systemctl enable docker >/dev/null 2>&1 || true
systemctl restart docker
docker compose version >/dev/null || die "docker compose tidak tersedia."

info "Firewall: hanya SSH yang dibuka"
# Port dashboard (8000) dan layar MT5 (3000) di-bind ke 127.0.0.1 oleh docker-compose,
# jadi tidak terbuka ke internet dan dibuka lewat SSH tunnel.
ufw allow OpenSSH >/dev/null
ufw --force enable >/dev/null
ufw status | head -5

if id "$DEPLOY_USER" >/dev/null 2>&1; then
  info "User $DEPLOY_USER sudah ada"
else
  info "Membuat user $DEPLOY_USER"
  adduser --disabled-password --gecos "" "$DEPLOY_USER"
fi
usermod -aG sudo,docker "$DEPLOY_USER"
if [ "$(passwd -S "$DEPLOY_USER" | awk '{print $2}')" != "P" ]; then
  echo
  echo "Buat password untuk user $DEPLOY_USER (dipakai untuk perintah sudo, BUKAN untuk login SSH)."
  echo "Ketikan password tidak terlihat di layar, itu normal."
  until passwd "$DEPLOY_USER"; do echo "Coba lagi."; done
fi

HOME_DIR="$(home_dir)"
install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$HOME_DIR/.ssh"
KEYS="$HOME_DIR/.ssh/authorized_keys"
touch "$KEYS"
if [ -s /root/.ssh/authorized_keys ]; then
  info "Menyalin kunci SSH root ke user $DEPLOY_USER"
  while IFS= read -r line; do
    [ -n "$line" ] && ! grep -qxF "$line" "$KEYS" && printf '%s\n' "$line" >> "$KEYS"
  done < /root/.ssh/authorized_keys
fi
while [ "$(count_login_keys "$KEYS")" -eq 0 ]; do
  echo
  echo "Tempel PUBLIC key laptop Anda (SATU baris, diawali ssh-ed25519), lalu Enter."
  echo "Di Windows:  type %USERPROFILE%\\.ssh\\id_ed25519.pub   (PowerShell: type \$env:USERPROFILE\\.ssh\\id_ed25519.pub)"
  echo "Kosongkan lalu Enter untuk melewati (tahap --kunci-ssh tidak bisa jalan tanpa kunci ini)."
  read -r pub || pub=""
  pub="$(printf '%s' "$pub" | tr -d '\r' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
  if [ -z "$pub" ]; then
    warn "Dilewati: belum ada kunci SSH laptop untuk $DEPLOY_USER."
    break
  elif valid_key "$pub"; then
    printf '%s\n' "$pub" >> "$KEYS"
    echo "Kunci ditambahkan."
  else
    warn "Kunci tidak utuh (terpotong atau terbelah jadi beberapa baris saat disalin). Coba lagi."
    warn "Jika terus gagal: lewati (Enter), lalu ikuti cara 'Menambah kunci laptop' di docs/VPS-PRODUCTION.md."
  fi
done
chown "$DEPLOY_USER:$DEPLOY_USER" "$KEYS"
chmod 600 "$KEYS"

info "Menyiapkan folder $HOME_DIR/ai-trading"
install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$HOME_DIR/ai-trading" "$HOME_DIR/ai-trading/deploy"
for f in docker-compose.yml .env.example deploy/remote-deploy.sh deploy/mt5-start.sh deploy/setup-env.sh deploy/Caddyfile deploy/make-deploy-key.sh; do
  curl -fsSL "$RAW/$f" -o "$HOME_DIR/ai-trading/$f" || warn "Gagal mengunduh $f"
done
chown -R "$DEPLOY_USER:$DEPLOY_USER" "$HOME_DIR/ai-trading"

cat <<MSG

==================================================================
Tahap 1 selesai.
Langkah berikutnya (JANGAN tutup jendela root ini dulu):
  1. Buka jendela terminal BARU di laptop dan login (tes kunci, tanpa password):
        ssh -o PasswordAuthentication=no $DEPLOY_USER@IP_VPS
  2. Di sana tes sudo:   sudo -v
  3. Jika berhasil, kembali ke jendela root ini dan jalankan:
        bash bootstrap-vps.sh --kunci-ssh
Panduan: docs/VPS-PRODUCTION.md
==================================================================
MSG
