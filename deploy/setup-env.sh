#!/usr/bin/env bash
# Mengisi file .env produksi di VPS lewat tanya-jawab, tanpa perlu mengedit manual dengan nano.
# Jalankan sebagai user deploy:   cd ~/ai-trading && bash deploy/setup-env.sh
# Password/key diketik langsung di terminal VPS (tidak terlihat di layar) dan hanya disimpan di .env.
# Kosongkan jawaban (langsung Enter) untuk mempertahankan nilai yang sudah ada.
set -euo pipefail

cd "$(dirname "$0")/.."
RAW="https://raw.githubusercontent.com/mhammdalwii/ai-trading/main"

if [ ! -f .env ]; then
  [ -f .env.example ] || curl -fsSL "$RAW/.env.example" -o .env.example
  cp .env.example .env
  echo "File .env dibuat dari .env.example."
fi
chmod 600 .env

current() { grep -m1 "^$1=" .env | cut -d= -f2- | sed "s/^'\(.*\)'$/\1/" || true; }
has_value() { [ -n "$(current "$1")" ]; }

ask() {  # ask VAR "Pertanyaan" [rahasia]
  local var="$1" prompt="$2" secret="${3:-}" val shown
  if has_value "$var"; then
    if [ -n "$secret" ]; then shown="(sudah diisi)"; else shown="(sekarang: $(current "$var"))"; fi
  else
    shown="(kosong)"
  fi
  while :; do
    if [ -n "$secret" ]; then
      read -r -s -p "$prompt $shown: " val; echo
    else
      read -r -p "$prompt $shown: " val
    fi
    case "$val" in *"'"*) echo "Tanda kutip satu (') tidak didukung di .env, pakai nilai lain."; continue ;; esac
    break
  done
  [ -n "$val" ] && export "NEW_$var=$val"
  return 0
}

ask_password_twice() {  # ask_password_twice VAR "Pertanyaan"
  local var="$1" prompt="$2" a b
  while :; do
    read -r -s -p "$prompt (Enter = tidak diubah): " a; echo
    [ -z "$a" ] && return 0
    case "$a" in *"'"*) echo "Tanda kutip satu (') tidak didukung, pakai password lain."; continue ;; esac
    [ "${#a}" -ge 10 ] || { echo "Minimal 10 karakter."; continue; }
    read -r -s -p "Ulangi: " b; echo
    [ "$a" = "$b" ] && break
    echo "Tidak sama, ulangi."
  done
  export "NEW_$var=$a"
}

echo
echo "=== Akun MT5 (pakai akun DEMO dulu) ==="
ask MT5_LOGIN "Nomor login MT5"
ask MT5_SERVER "Nama server broker (contoh: NamaBroker-Demo)"
ask MT5_PASSWORD "Password akun MT5 (tidak terlihat)" rahasia

echo
echo "=== Layar MT5 di browser (http://localhost:3000 lewat SSH tunnel) ==="
ask VNC_USER "Username layar MT5"
if has_value VNC_PASSWORD; then
  ask_password_twice VNC_PASSWORD "Password layar MT5 baru (sudah diisi)"
else
  until [ -n "${NEW_VNC_PASSWORD:-}" ]; do ask_password_twice VNC_PASSWORD "Password layar MT5 (wajib, min. 10 karakter)"; done
fi

echo
echo "=== Login dashboard ==="
ask DASHBOARD_USERNAME "Username dashboard"
if has_value DASHBOARD_PASSWORD_HASH; then
  ask_password_twice DASHBOARD_PASSWORD "Password dashboard baru (sudah diisi)"
else
  until [ -n "${NEW_DASHBOARD_PASSWORD:-}" ]; do ask_password_twice DASHBOARD_PASSWORD "Password dashboard (wajib, min. 10 karakter)"; done
fi

echo
echo "=== Domain + HTTPS (opsional) ==="
echo "Isi domain yang DNS-nya sudah mengarah ke IP VPS ini (contoh: trading.domainanda.com)."
echo "Ketik - (tanda minus) untuk mematikan domain dan kembali ke SSH tunnel saja."
ask DOMAIN "Domain dashboard"

echo
echo "=== Claude AI (opsional, untuk panel Penjelasan AI) ==="
ask ANTHROPIC_API_KEY "ANTHROPIC_API_KEY (tidak terlihat, Enter = lewati)" rahasia

python3 - <<'PY'
import base64, hashlib, os, re, secrets

path = ".env"
lines = open(path, encoding="utf-8").read().splitlines()

def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

def current(key):
    for line in lines:
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip("'")
    return ""

updates = {
    # Nilai tetap untuk produksi VPS (MT5 di container Wine, dashboard hanya lewat SSH tunnel)
    "DATA_SOURCE": "mt5",
    "MT5_BRIDGE_HOST": "mt5",
    "MT5_BRIDGE_PORT": "8001",
    "APP_BIND": "127.0.0.1",
}
# Domain: "-" = matikan. Dengan domain, Caddy (profil https) membuka dashboard lewat HTTPS.
domain = os.environ.get("NEW_DOMAIN", current("DOMAIN")).strip().lower()
domain = re.sub(r"^https?://", "", domain).strip("/")
if domain in ("-", ""):
    domain = ""
elif not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", domain):
    print(f"Domain '{domain}' tidak valid, diabaikan. Contoh yang benar: trading.domainanda.com")
    domain = current("DOMAIN")
updates["DOMAIN"] = domain
updates["COMPOSE_PROFILES"] = "mt5,https" if domain else "mt5"
updates["SESSION_COOKIE_SECURE"] = "true" if domain else "false"
for key in ("MT5_LOGIN", "MT5_SERVER", "MT5_PASSWORD", "VNC_USER", "VNC_PASSWORD",
            "DASHBOARD_USERNAME", "ANTHROPIC_API_KEY"):
    val = os.environ.get("NEW_" + key)
    if val:
        updates[key] = val

pw = os.environ.get("NEW_DASHBOARD_PASSWORD")
if pw:
    # Sama dengan app/auth.py: pbkdf2_sha256:iterasi:salt:hash
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 600_000)
    updates["DASHBOARD_PASSWORD_HASH"] = ":".join(("pbkdf2_sha256", "600000", b64(salt), b64(digest)))
if not current("SESSION_SECRET"):
    updates["SESSION_SECRET"] = secrets.token_urlsafe(32)

def fmt(val: str) -> str:
    # Nilai berisi spasi, #, $ atau tanda kutip ganda dibungkus kutip satu agar dibaca apa adanya
    return val if re.fullmatch(r"[A-Za-z0-9._@:/+=,-]*", val) else f"'{val}'"

done = set()
out = []
for line in lines:
    key = line.split("=", 1)[0] if "=" in line and not line.lstrip().startswith("#") else None
    if key in updates:
        if key in done:
            continue  # buang baris dobel
        out.append(f"{key}={fmt(updates[key])}")
        done.add(key)
    else:
        out.append(line)
for key, val in updates.items():
    if key not in done:
        out.append(f"{key}={fmt(val)}")

tmp = path + ".tmp"
with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
    f.write("\n".join(out) + "\n")
os.replace(tmp, path)

missing = [k for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER", "VNC_PASSWORD",
                       "DASHBOARD_USERNAME", "DASHBOARD_PASSWORD_HASH")
           if not (updates.get(k) or current(k))]
print()
print(".env tersimpan (hanya bisa dibaca user ini).")
if domain:
    print(f"Dashboard akan bisa dibuka di https://{domain} (sertifikat HTTPS dibuat otomatis, 1-2 menit).")
if missing:
    print("Masih kosong:", ", ".join(missing), "- jalankan skrip ini lagi untuk mengisinya.")
PY

if docker ps --format '{{.Names}}' 2>/dev/null | grep -q '^ai-trading-app$'; then
  echo "Menerapkan .env baru:  docker compose up -d"
  docker compose up -d
fi
