#!/usr/bin/env bash
# Membuat kunci SSH khusus GitHub Actions untuk deploy otomatis. Jalankan sebagai user deploy:
#   cd ~/ai-trading && bash deploy/make-deploy-key.sh [IP_VPS]
# Hasilnya ditampilkan SEKALI untuk disalin ke GitHub Secrets (VPS_SSH_KEY, VPS_KNOWN_HOSTS),
# lalu file private key dihapus dari VPS. Jangan tempel isinya ke chat mana pun.
set -euo pipefail

[ "$(id -u)" -ne 0 ] || { echo "Jalankan sebagai user deploy, bukan root." >&2; exit 1; }

host="${1:-$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<NF;i++) if ($i=="src") print $(i+1)}')}"
[ -n "$host" ] || { echo "IP VPS tidak terdeteksi. Jalankan: bash deploy/make-deploy-key.sh IP_VPS" >&2; exit 1; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
ssh-keygen -q -t ed25519 -N "" -C "github-actions-deploy $(date +%F)" -f "$tmp/key"

install -d -m 700 ~/.ssh
# "restrict": kunci ini hanya bisa menjalankan perintah/menyalin file, tanpa tunnel atau forwarding
printf 'restrict %s\n' "$(cat "$tmp/key.pub")" >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys

line() { printf '%*s\n' 70 '' | tr ' ' '-'; }
echo
echo "Kunci deploy dibuat dan sudah diizinkan untuk user $(whoami)."
echo
echo "1) Secret VPS_SSH_KEY  : salin SEMUA baris di antara garis (termasuk BEGIN dan END)"
line; cat "$tmp/key"; line
echo
echo "2) Secret VPS_KNOWN_HOSTS : salin semua baris di antara garis"
line
for f in /etc/ssh/ssh_host_ed25519_key.pub /etc/ssh/ssh_host_ecdsa_key.pub /etc/ssh/ssh_host_rsa_key.pub; do
  [ -r "$f" ] && printf '%s %s\n' "$host" "$(cut -d' ' -f1,2 "$f")"
done
line
echo
echo "3) Secret VPS_HOST = $host"
echo "4) Secret VPS_USER = $(whoami)"
echo
echo "File private key sudah dihapus dari VPS. Jika terlewat menyalin, jalankan skrip ini lagi."
