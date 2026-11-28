"""Login dashboard untuk satu pengguna: username + password (hash PBKDF2) dan cookie sesi bertanda tangan.

Login aktif jika DASHBOARD_USERNAME dan DASHBOARD_PASSWORD_HASH diisi di .env.
Buat hash password (password tidak pernah disimpan apa adanya):

    python -m app.auth                       # di folder backend/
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


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, digest = stored.strip().split(_SEP)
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


def main() -> None:
    from getpass import getpass

    first = getpass("Kata sandi baru dashboard (min. 8 karakter): ")
    if len(first) < 8:
        raise SystemExit("Kata sandi minimal 8 karakter.")
    if first != getpass("Ulangi kata sandi: "):
        raise SystemExit("Kata sandi tidak sama.")
    env_key = "DASHBOARD_PASSWORD_HASH"
    print("\nSalin baris ini ke file .env:\n")
    print(env_key, hash_password(first), sep="=")


if __name__ == "__main__":
    main()
