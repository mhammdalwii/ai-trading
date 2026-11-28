"""Login dashboard untuk satu pengguna: username + password (hash PBKDF2) dan cookie sesi bertanda tangan.

Login aktif jika DASHBOARD_USERNAME dan DASHBOARD_PASSWORD_HASH diisi di .env.
Buat hash password (password tidak pernah disimpan apa adanya):

    python -m app.auth                       # di folder backend/
    python -m app.auth --check               # cek .env + password jika login selalu gagal
    docker compose run --rm app python -m app.auth
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass, field

HASH_ALGO = "pbkdf2_sha256"
HASH_ITERATIONS = 600_000
COOKIE_NAME = "dashboard_session"
# Pemisah ":" (bukan "$") agar tidak dianggap variabel oleh docker compose saat membaca .env
_SEP = ":"


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str, *, iterations: int = HASH_ITERATIONS, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return _SEP.join((HASH_ALGO, str(iterations), _b64e(salt), _b64e(digest)))


HASH_ENV_KEY = "DASHBOARD_PASSWORD_HASH"


def clean_hash(stored: str) -> str:
    """Rapikan kesalahan salin yang umum: spasi, tanda kutip, atau nama variabel ikut tersalin dua kali
    (DASHBOARD_PASSWORD_HASH=DASHBOARD_PASSWORD_HASH=pbkdf2_sha256:...)."""
    text = (stored or "").strip().strip("'\"").strip()
    while text.startswith(HASH_ENV_KEY + "="):
        text = text[len(HASH_ENV_KEY) + 1:].strip().strip("'\"").strip()
    return text


def hash_problem(stored: str) -> str | None:
    """Penjelasan singkat jika isi DASHBOARD_PASSWORD_HASH bukan hash yang valid, None jika formatnya benar."""
    text = clean_hash(stored)
    if not text:
        return "kosong"
    parts = text.split(_SEP)
    if len(parts) != 4:
        return (f"harus 4 bagian dipisah ':' (pbkdf2_sha256:iterasi:salt:hash), ditemukan {len(parts)}. "
                "Kemungkinan terpotong atau tercampur teks lain saat disalin")
    algo, iterations, salt, digest = parts
    if algo != HASH_ALGO:
        return f"harus diawali '{HASH_ALGO}:'"
    if not iterations.isdigit() or int(iterations) < 1:
        return "jumlah iterasi bukan angka"
    try:
        if len(_b64d(salt)) < 8 or len(_b64d(digest)) != 32:
            return "salt/hash terpotong"
    except (ValueError, TypeError):
        return "salt/hash berisi karakter yang tidak valid"
    return None


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, digest = clean_hash(stored).split(_SEP)
        if algo != HASH_ALGO:
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), _b64d(salt), int(iterations))
        return hmac.compare_digest(calc, _b64d(digest))
    except (ValueError, TypeError):
        return False


class SessionSigner:
    """Cookie sesi = data (username, waktu kedaluwarsa) + tanda tangan HMAC-SHA256.

    Kunci HMAC ikut memakai hash password, jadi semua sesi lama otomatis tidak berlaku
    begitu password diganti.
    """

    def __init__(self, secret: str, password_hash: str, max_age_seconds: int):
        self._key = hashlib.sha256(f"{secret}|{password_hash}".encode()).digest()
        self.max_age = max_age_seconds

    def _sign(self, payload: str) -> str:
        return _b64e(hmac.new(self._key, payload.encode(), hashlib.sha256).digest())

    def create(self, username: str, now: float | None = None) -> str:
        exp = int((now or time.time()) + self.max_age)
        payload = _b64e(json.dumps({"u": username, "exp": exp}, separators=(",", ":")).encode())
        return f"{payload}.{self._sign(payload)}"

    def verify(self, token: str | None, now: float | None = None) -> str | None:
        """Username jika cookie sah dan belum kedaluwarsa, selain itu None."""
        if not token or "." not in token:
            return None
        payload, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, self._sign(payload)):
            return None
        try:
            data = json.loads(_b64d(payload))
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("exp", 0) < (now or time.time()):
            return None
        return data.get("u")


@dataclass
class LoginLimiter:
    """Batasi tebak password: terlalu banyak gagal dari satu IP = dikunci sementara."""

    max_failures: int = 5
    window_seconds: int = 15 * 60
    _fails: dict[str, list[float]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _recent(self, ip: str, now: float) -> list[float]:
        items = [t for t in self._fails.get(ip, []) if now - t < self.window_seconds]
        self._fails[ip] = items
        return items

    def retry_after(self, ip: str, now: float | None = None) -> int:
        """Detik tunggu jika IP sedang dikunci, 0 jika boleh mencoba."""
        now = now or time.time()
        with self._lock:
            items = self._recent(ip, now)
            if len(items) < self.max_failures:
                return 0
            return max(1, int(self.window_seconds - (now - items[0])))

    def failed(self, ip: str, now: float | None = None) -> None:
        now = now or time.time()
        with self._lock:
            self._recent(ip, now).append(now)

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)


def safe_next(target: str | None) -> str:
    """Hanya izinkan redirect ke halaman di dashboard ini (cegah open redirect)."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    if target.startswith("/login") or target.startswith("/logout"):
        return "/"
    return target


def check() -> int:
    """`python -m app.auth --check`: cek isi .env yang benar-benar dibaca aplikasi, tanpa menampilkan rahasia."""
    import os
    from getpass import getpass
    from pathlib import Path

    from .config import Settings

    env_file = Path(".env").resolve()
    print(f"Folder kerja : {Path.cwd()}")
    print(f"File .env    : {env_file} ({'ada' if env_file.exists() else 'TIDAK ADA'})")
    print("  Jalankan perintah ini dari folder yang sama dengan saat menjalankan uvicorn.")
    other = env_file.parent.parent / ".env"
    if env_file.exists() and other.exists():
        from dotenv import dotenv_values

        here, there = dotenv_values(env_file), dotenv_values(other)
        diff = [k for k in ("DASHBOARD_USERNAME", HASH_ENV_KEY) if (here.get(k) or "") != (there.get(k) or "")]
        if diff:
            print(f"  PERHATIAN: {other} berisi {', '.join(diff)} yang BERBEDA. Aplikasi hanya membaca {env_file}.")
    for key in ("DASHBOARD_USERNAME", HASH_ENV_KEY, "SESSION_SECRET"):
        if key in os.environ:
            print(f"  PERHATIAN: {key} juga diset sebagai environment variable Windows/terminal; "
                  "nilai itu MENGALAHKAN isi .env.")
    s = Settings()
    ok = True
    user = s.dashboard_username
    if not user:
        print("DASHBOARD_USERNAME : KOSONG")
        ok = False
    else:
        note = " (ada spasi di awal/akhir!)" if user != user.strip() else ""
        print(f"DASHBOARD_USERNAME : '{user}' ({len(user)} karakter){note}")
    problem = hash_problem(s.dashboard_password_hash)
    if problem:
        print(f"{HASH_ENV_KEY} : TIDAK VALID, {problem}")
        print("  Jalankan ulang `python -m app.auth`, lalu ganti SELURUH baris DASHBOARD_PASSWORD_HASH= di .env dengan baris hasilnya.")
        ok = False
    else:
        note = " (dirapikan otomatis: ada kutip/spasi/nama variabel ganda)" if clean_hash(
            s.dashboard_password_hash) != s.dashboard_password_hash else ""
        print(f"{HASH_ENV_KEY} : format benar{note}")
    print(f"SESSION_SECRET     : {'terisi' if s.session_secret else 'kosong (login ulang tiap restart)'}")
    if not ok:
        return 1
    if verify_password(getpass("\nKetik password dashboard untuk dicek (tidak ditampilkan): "),
                       s.dashboard_password_hash):
        print("Password COCOK dengan hash di .env. Restart uvicorn agar isi .env terbaru dipakai.")
        return 0
    print("Password TIDAK COCOK dengan hash di .env. Buat hash baru dengan `python -m app.auth`.")
    return 1


def main() -> None:
    import sys
    from getpass import getpass

    if "--check" in sys.argv[1:]:
        raise SystemExit(check())
    first = getpass("Kata sandi baru dashboard (min. 8 karakter): ")
    if len(first) < 8:
        raise SystemExit("Kata sandi minimal 8 karakter.")
    if first != getpass("Ulangi kata sandi: "):
        raise SystemExit("Kata sandi tidak sama.")
    print(f"\nGanti baris {HASH_ENV_KEY}= di file .env dengan baris ini (satu baris utuh, jangan ditambah):\n")
    print(HASH_ENV_KEY, hash_password(first), sep="=")
    print("\nLalu restart uvicorn. Cek hasilnya: python -m app.auth --check")


if __name__ == "__main__":
    main()
