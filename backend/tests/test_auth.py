import secrets
import time

import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import COOKIE_NAME, SessionSigner, check, hash_password, hash_problem, safe_next, verify_password
from app.config import Settings
from app.data_sources import MockSource
from app.main import app

# Kata sandi uji dibuat acak saat tes berjalan (tidak ada kredensial tertulis di kode)
USER = "pengguna-uji"
PASSWORD = secrets.token_urlsafe(12)
OTHER = secrets.token_urlsafe(12)
FAST_HASH = hash_password(PASSWORD, iterations=1_000)  # iterasi kecil agar tes cepat


def make_client(**overrides):
    settings = Settings(data_source="mock", dashboard_username=USER, dashboard_password_hash=FAST_HASH,
                        session_secret="tes-secret", news_sources="", **overrides)
    source = MockSource(settings)
    source.connect()
    app.state.source, app.state.settings = source, settings
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def client():
    main.login_limiter.reset("testclient")
    with make_client() as c:
        yield c
    main.login_limiter.reset("testclient")
    app.state.source = app.state.settings = app.state.news = None


def login(c, password=PASSWORD, next_url="/"):
    return c.post("/login", data={"username": USER, "password": password, "next": next_url})


# --------------------------------------------------------------- hash & sesi
def test_password_hash_roundtrip():
    stored = hash_password(PASSWORD, iterations=1_000)
    assert stored.startswith("pbkdf2_sha256:1000:") and PASSWORD not in stored and "$" not in stored
    assert verify_password(PASSWORD, stored)
    assert not verify_password(OTHER, stored)
    assert not verify_password(PASSWORD, "rusak")


def test_session_signer_rejects_tamper_and_expiry():
    s = SessionSigner("k", FAST_HASH, max_age_seconds=60)
    token = s.create(USER, now=1000)
    assert s.verify(token, now=1030) == USER
    assert s.verify(token, now=1061) is None  # kedaluwarsa
    assert s.verify(token[:-2] + "xx", now=1030) is None  # tanda tangan diubah
    # Ganti password = sesi lama tidak berlaku
    assert SessionSigner("k", hash_password(OTHER, iterations=1_000), 60).verify(token, now=1030) is None


@pytest.mark.parametrize("target,expected", [
    ("/", "/"), ("/docs", "/docs"), ("/?a=1", "/?a=1"), (None, "/"), ("", "/"),
    ("https://jahat.com", "/"), ("//jahat.com", "/"), ("/\\jahat.com", "/"), ("/login", "/"),
])
def test_safe_next_blocks_open_redirect(target, expected):
    assert safe_next(target) == expected


# --------------------------------------------------------------- redirect
def test_dashboard_redirects_to_login_when_not_logged_in(client):
    r = client.get("/")
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=%2F"


def test_deep_link_keeps_next(client):
    r = client.get("/docs")
    assert r.status_code == 303 and r.headers["location"] == "/login?next=%2Fdocs"


def test_api_returns_401_json_when_not_logged_in(client):
    for path in ("/api/health", "/api/analysis", "/api/config", "/api/orders/log"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.json()["login_required"] is True
    assert client.post("/api/auto", json={"enabled": True}).status_code == 401


def test_static_dashboard_assets_require_login(client):
    assert client.get("/static/app.js").status_code == 303


def test_public_paths_open(client):
    page = client.get("/login")
    assert page.status_code == 200 and 'name="password"' in page.text
    assert client.get("/static/login.css").status_code == 200
    assert client.get("/healthz").json() == {"ok": True}


# --------------------------------------------------------------- login
def test_login_success_redirects_to_dashboard(client):
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert COOKIE_NAME in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert client.get("/").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/auth/me").json() == {"auth_enabled": True, "username": USER}


def test_login_redirects_back_to_next(client):
    r = login(client, next_url="/docs")
    assert r.headers["location"] == "/docs"


def test_login_ignores_external_next(client):
    r = login(client, next_url="https://jahat.com/")
    assert r.headers["location"] == "/"


def test_login_page_redirects_when_already_logged_in(client):
    login(client)
    r = client.get("/login?next=/docs")
    assert r.status_code == 303 and r.headers["location"] == "/docs"


def test_wrong_password_rejected(client):
    r = login(client, password=OTHER)
    assert r.status_code == 401
    assert "Username atau password salah" in r.text
    assert COOKIE_NAME not in r.headers.get("set-cookie", "")
    assert client.get("/").status_code == 303


def test_wrong_username_rejected(client):
    r = client.post("/login", data={"username": "orang-lain", "password": PASSWORD})
    assert r.status_code == 401


def test_login_page_escapes_input(client):
    r = client.post("/login", data={"username": '"><script>x</script>', "password": "x", "next": "/"})
    assert "<script>x</script>" not in r.text


def test_forged_cookie_rejected(client):
    client.cookies.set(COOKIE_NAME, SessionSigner("secret-lain", FAST_HASH, 3600).create(USER))
    assert client.get("/").status_code == 303


def test_expired_session_redirects(client, monkeypatch):
    login(client)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 13 * 3600)
    assert client.get("/").status_code == 303
    assert client.get("/api/health").status_code == 401


def test_logout_clears_session(client):
    login(client)
    r = client.post("/logout")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/").status_code == 303


def test_brute_force_lockout(client):
    for _ in range(5):
        assert login(client, password=OTHER).status_code == 401
    r = login(client)  # password benar pun ditolak saat dikunci
    assert r.status_code == 429 and "Terlalu banyak percobaan" in r.text


def test_secure_cookie_flag():
    with make_client(session_cookie_secure=True) as c:
        main.login_limiter.reset("testclient")
        assert "secure" in login(c).headers["set-cookie"].lower()
    app.state.source = app.state.settings = app.state.news = None


def test_auth_disabled_when_not_configured():
    settings = Settings(data_source="mock", news_sources="")
    source = MockSource(settings)
    source.connect()
    app.state.source, app.state.settings = source, settings
    with TestClient(app, follow_redirects=False) as c:
        assert c.get("/").status_code == 200
        assert c.get("/api/health").status_code == 200
        assert c.get("/login").headers["location"] == "/"
        assert c.get("/api/config").json()["auth_enabled"] is False
    app.state.source = app.state.settings = app.state.news = None


# ------------------------------------------------- kesalahan isi .env yang umum
def test_hash_tolerates_common_copy_mistakes():
    # nama variabel tersalin dua kali, tanda kutip, spasi
    for stored in (f"DASHBOARD_PASSWORD_HASH={FAST_HASH}", f"'{FAST_HASH}'", f' "{FAST_HASH}" '):
        assert verify_password(PASSWORD, stored)
        assert hash_problem(stored) is None


@pytest.mark.parametrize("stored", ["", "rusak", FAST_HASH[:-10].rsplit(":", 1)[0], "bcrypt:1:2:3",
                                    FAST_HASH.replace(":", "$")])
def test_hash_problem_explains_invalid_hash(stored):
    assert hash_problem(stored)
    assert not verify_password(PASSWORD, stored)


def test_login_ignores_surrounding_spaces_in_username(client):
    r = client.post("/login", data={"username": f" {USER} ", "password": PASSWORD, "next": "/"})
    assert r.status_code == 303
    assert client.get("/").status_code == 200


def test_failed_login_logs_reason_without_secrets(client, caplog):
    with caplog.at_level("WARNING"):
        client.post("/login", data={"username": "orang-lain", "password": OTHER})
        login(client, password=OTHER)
    text = caplog.text
    assert "username tidak cocok" in text and "password tidak cocok" in text
    assert OTHER not in text and FAST_HASH not in text


def test_check_command(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for key in ("DASHBOARD_USERNAME", "DASHBOARD_PASSWORD_HASH", "SESSION_SECRET"):
        monkeypatch.delenv(key, raising=False)
    (tmp_path / ".env").write_text(f"DASHBOARD_USERNAME={USER}\nDASHBOARD_PASSWORD_HASH={FAST_HASH}\n")
    monkeypatch.setattr("getpass.getpass", lambda prompt="": PASSWORD)
    assert check() == 0
    assert "COCOK" in capsys.readouterr().out
    monkeypatch.setattr("getpass.getpass", lambda prompt="": OTHER)
    assert check() == 1
    (tmp_path / ".env").write_text(f"DASHBOARD_USERNAME={USER}\nDASHBOARD_PASSWORD_HASH=pbkdf2_sha256:1000\n")
    assert check() == 1
    assert "TIDAK VALID" in capsys.readouterr().out
    # salinan .env lama di folder atas (backend/.env vs .env di root) diberi peringatan
    (tmp_path / "app").mkdir()
    (tmp_path / ".env").write_text(f"DASHBOARD_PASSWORD_HASH={FAST_HASH}\n")
    monkeypatch.chdir(tmp_path / "app")
    (tmp_path / "app" / ".env").write_text(f"DASHBOARD_USERNAME={USER}\nDASHBOARD_PASSWORD_HASH=lama\n")
    assert check() == 1
    assert "BERBEDA" in capsys.readouterr().out


# ------------------------------------------------- nama user + tombol Keluar di dashboard
def test_dashboard_shows_username_and_logout(client):
    login(client)
    r = client.get("/")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert f'<span id="userName">{USER}</span>' in r.text
    assert 'id="logoutForm" class=""' in r.text and 'action="/logout"' in r.text
    assert "__USER__" not in r.text and "__LOGOUT_CLASS__" not in r.text


def test_dashboard_hides_logout_when_auth_disabled():
    settings = Settings(data_source="mock", news_sources="")
    source = MockSource(settings)
    source.connect()
    app.state.source, app.state.settings = source, settings
    with TestClient(app, follow_redirects=False) as c:
        r = c.get("/")
        assert 'id="logoutForm" class="hidden"' in r.text and "__USER__" not in r.text
    app.state.source = app.state.settings = app.state.news = None


def test_frontend_assets_not_served_stale(client):
    login(client)
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
