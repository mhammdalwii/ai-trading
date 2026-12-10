"""API backend AI Trading Dashboard (Langkah 1: data harga dari MT5)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import html
import secrets
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, quote

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from datetime import datetime, timedelta, timezone

from .ai_advisor import AIAdvisor
from .analysis import analyze
from .auth import COOKIE_NAME, LoginLimiter, SessionSigner, hash_problem, safe_next, verify_password
from .autotrade import AutoTrader
from .backtest import run_backtest
from .config import SYMBOLS, TIMEFRAMES, Settings, get_settings
from .data_sources import TIMEFRAME_MINUTES, DataSource, DataSourceError, create_source
from .models import CandleSet, HealthStatus, MultiTimeframe, Tick
from .news import ForexFactoryProvider, MyfxbookProvider, NewsFilter, NewsProvider, make_ssl_context
from .trading import TradeRejected, execute_signal, log_order, read_order_log

log = logging.getLogger("trading")

MAX_CANDLES = 1000
ANALYSIS_BARS = 300


def create_news_filter(settings: Settings) -> NewsFilter:
    available = {"myfxbook": MyfxbookProvider, "forexfactory": ForexFactoryProvider}
    context = make_ssl_context(settings.news_ca_bundle)
    providers: list[NewsProvider] = [
        available[name.strip()](context=context)
        for name in settings.news_sources.split(",") if name.strip() in available
    ]
    return NewsFilter(providers, window_minutes=settings.news_window_minutes,
                      cache_seconds=settings.news_cache_minutes * 60,
                      retry_seconds=int(settings.news_retry_minutes * 60),
                      cache_path=settings.news_cache_path or None)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not get_settings().auth_enabled:
        log.warning("Login dashboard NONAKTIF: isi DASHBOARD_USERNAME dan DASHBOARD_PASSWORD_HASH di .env")
    elif problem := hash_problem(get_settings().dashboard_password_hash):
        log.error("DASHBOARD_PASSWORD_HASH tidak valid (%s): login pasti gagal. "
                  "Buat ulang dengan `python -m app.auth`, cek dengan `python -m app.auth --check`.", problem)
    if getattr(app.state, "source", None) is None:
        settings = get_settings()
        source = create_source(settings)
        try:
            source.connect()
            log.info("Terhubung ke sumber data: %s", source.name)
        except DataSourceError as exc:
            log.error("%s", exc)
        app.state.source = source
    if getattr(app.state, "news", None) is None:
        app.state.news = create_news_filter(get_settings())
    if getattr(app.state, "ai", None) is None:
        app.state.ai = AIAdvisor(get_settings())
    if getattr(app.state, "auto", None) is None:
        source, news, settings = app.state.source, app.state.news, get_settings()
        app.state.auto = AutoTrader(source, settings, lambda sym: _analyze_symbol(sym, source, news))
        app.state.auto.start()
    yield
    app.state.auto.stop()
    app.state.auto = None
    app.state.source.shutdown()


app = FastAPI(title="AI Trading Dashboard API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Login dashboard: semua halaman & API wajib login (jika DASHBOARD_USERNAME/PASSWORD_HASH diisi)
# ---------------------------------------------------------------------------
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
PUBLIC_PATHS = {"/login", "/healthz", "/static/login.css", "/favicon.ico"}
_RANDOM_SECRET = secrets.token_urlsafe(32)
_signers: dict[tuple, SessionSigner] = {}
login_limiter = LoginLimiter()


def _settings_of(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


def _signer(settings: Settings) -> SessionSigner:
    key = (settings.session_secret or _RANDOM_SECRET, settings.dashboard_password_hash,
           int(settings.session_max_age_hours * 3600))
    if key not in _signers:
        _signers.clear()
        _signers[key] = SessionSigner(*key)
    return _signers[key]


def current_user(request: Request) -> str | None:
    settings = _settings_of(request)
    if not settings.auth_enabled:
        return None
    user = _signer(settings).verify(request.cookies.get(COOKIE_NAME))
    return user if user == settings.dashboard_username.strip() else None


@app.middleware("http")
async def login_required(request: Request, call_next):
    settings = _settings_of(request)
    path = request.url.path
    if not settings.auth_enabled or path in PUBLIC_PATHS or current_user(request):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Silakan login dulu", "login_required": True}, status_code=401)
    target = path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=303)


def _login_page(error: str = "", next_url: str = "/", username: str = "", status: int = 200) -> HTMLResponse:
    page = (FRONTEND_DIR / "login.html").read_text(encoding="utf-8")
    page = (page.replace("__ERROR__", f'<p class="error" role="alert">{html.escape(error)}</p>' if error else "")
                .replace("__NEXT__", html.escape(next_url, quote=True))
                .replace("__USERNAME__", html.escape(username, quote=True)))
    return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-store"})


NO_CACHE = {"Cache-Control": "no-cache"}  # browser wajib cek versi terbaru (pakai ETag, tetap cepat)


@app.middleware("http")
async def revalidate_frontend(request: Request, call_next):
    """Tanpa ini browser bisa memakai app.js/style.css versi lama dari cache setelah aplikasi diperbarui."""
    resp = await call_next(request)
    if request.url.path.startswith("/static/") and not request.url.path.startswith("/static/vendor/"):
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Cek hidup untuk Docker HEALTHCHECK (tanpa login, tanpa data akun)."""
    return {"ok": True}


@app.get("/login", include_in_schema=False)
def login_form(request: Request, next: str = "/"):
    if not _settings_of(request).auth_enabled or current_user(request):
        return RedirectResponse(safe_next(next), status_code=303)
    return _login_page(next_url=safe_next(next))


@app.post("/login", include_in_schema=False)
async def login_submit(request: Request):
    settings = _settings_of(request)
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8", "replace")).items()}
    username, password = form.get("username", ""), form.get("password", "")
    next_url = safe_next(form.get("next"))
    if not settings.auth_enabled:
        return RedirectResponse(next_url, status_code=303)
    ip = request.client.host if request.client else "?"
    wait = login_limiter.retry_after(ip)
    if wait:
        return _login_page(f"Terlalu banyak percobaan gagal. Coba lagi dalam {wait // 60 + 1} menit.",
                           next_url, username, status=429)
    username = username.strip()  # spasi tak sengaja (autofill / keyboard HP) tidak membuat login gagal
    user_ok = secrets.compare_digest(username.encode(), settings.dashboard_username.strip().encode())
    pass_ok = verify_password(password, settings.dashboard_password_hash)  # selalu dihitung: waktu respons sama
    if not (user_ok and pass_ok):
        login_limiter.failed(ip)
        # Alasan hanya ditulis di log server (bukan di halaman), agar pemilik tahu apa yang perlu diperbaiki
        reason = ("username tidak cocok dengan DASHBOARD_USERNAME" if not user_ok else
                  f"DASHBOARD_PASSWORD_HASH tidak valid ({hash_problem(settings.dashboard_password_hash)})"
                  if hash_problem(settings.dashboard_password_hash) else
                  "password tidak cocok dengan DASHBOARD_PASSWORD_HASH")
        log.warning("Login gagal dari %s: %s. Cek: python -m app.auth --check", ip, reason)
        return _login_page("Username atau password salah.", next_url, username, status=401)
    login_limiter.reset(ip)
    signer = _signer(settings)
    resp = RedirectResponse(next_url, status_code=303)
    resp.set_cookie(COOKIE_NAME, signer.create(username), max_age=signer.max_age, httponly=True,
                    samesite="lax", secure=settings.session_cookie_secure, path="/")
    return resp


@app.post("/logout", include_in_schema=False)
def logout(request: Request):
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@app.get("/api/auth/me")
def auth_me(request: Request):
    return {"auth_enabled": _settings_of(request).auth_enabled, "username": current_user(request)}


def get_source(request: Request) -> DataSource:
    return request.app.state.source


def get_news(request: Request) -> NewsFilter:
    return request.app.state.news


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _check_symbol(symbol: str) -> str:
    symbol = symbol.upper()
    if symbol not in SYMBOLS:
        raise HTTPException(404, f"Simbol '{symbol}' tidak didukung. Pilihan: {', '.join(SYMBOLS)}")
    return symbol


def _check_timeframe(timeframe: str) -> str:
    timeframe = timeframe.upper()
    if timeframe not in TIMEFRAME_MINUTES:
        raise HTTPException(400, f"Timeframe '{timeframe}' tidak dikenal. Pilihan: {', '.join(TIMEFRAME_MINUTES)}")
    return timeframe


def _require_connected(source: DataSource) -> None:
    if not source.is_connected():
        raise HTTPException(503, "Belum terhubung ke sumber data (MT5). Cek terminal MT5 dan file .env.")


@app.get("/api/health", response_model=HealthStatus)
def health(source: DataSource = Depends(get_source)):
    connected = source.is_connected()
    return HealthStatus(
        ok=connected,
        data_source=source.name,
        connected=connected,
        account=source.account_info() if connected else None,
        message=None if connected else "Tidak terhubung ke sumber data",
    )


@app.get("/api/symbols")
def symbols(source: DataSource = Depends(get_source)):
    return [{"symbol": s, "broker_symbol": source.settings.broker_symbol(s)} for s in SYMBOLS]


@app.get("/api/tick/{symbol}", response_model=Tick)
def tick(symbol: str, source: DataSource = Depends(get_source)):
    symbol = _check_symbol(symbol)
    _require_connected(source)
    try:
        return source.get_tick(symbol)
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/api/ticks", response_model=list[Tick])
def ticks(source: DataSource = Depends(get_source)):
    """Harga terkini untuk ke-7 pair. Pair yang tidak tersedia di broker (mis. ETHUSD di akun demo
    MetaQuotes) dilewati, supaya harga pair lain tetap tampil."""
    _require_connected(source)
    rows, errors = [], []
    for s in SYMBOLS:
        try:
            rows.append(source.get_tick(s))
        except DataSourceError as exc:
            errors.append(f"{s}: {exc}")
    if errors:
        log.warning("Harga tidak tersedia: %s", "; ".join(errors))
    if not rows and errors:
        raise HTTPException(502, "; ".join(errors))
    return rows


@app.get("/api/candles/{symbol}", response_model=CandleSet)
def candles(
    symbol: str,
    timeframe: str = Query("H1"),
    count: int = Query(300, ge=1, le=MAX_CANDLES),
    source: DataSource = Depends(get_source),
):
    symbol = _check_symbol(symbol)
    timeframe = _check_timeframe(timeframe)
    _require_connected(source)
    try:
        data = source.get_candles(symbol, timeframe, count)
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc
    return CandleSet(symbol=symbol, broker_symbol=source.settings.broker_symbol(symbol), timeframe=timeframe, candles=data)


@app.get("/api/mtf/{symbol}", response_model=MultiTimeframe)
def multi_timeframe(
    symbol: str,
    count: int = Query(300, ge=1, le=MAX_CANDLES),
    source: DataSource = Depends(get_source),
):
    """Data H4, H1, dan M15 sekaligus: bahan untuk analisis confluence di langkah 2."""
    symbol = _check_symbol(symbol)
    _require_connected(source)
    try:
        return MultiTimeframe(
            symbol=symbol,
            broker_symbol=source.settings.broker_symbol(symbol),
            tick=source.get_tick(symbol),
            timeframes={tf: source.get_candles(symbol, tf, count) for tf in TIMEFRAMES},
        )
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc


# ---------------------------------------------------------------------------
# Langkah 2: analisis, berita, backtest
# ---------------------------------------------------------------------------
def _analyze_symbol(symbol: str, source: DataSource, news: NewsFilter) -> dict:
    frames = {tf: source.get_frame(symbol, tf, ANALYSIS_BARS) for tf in TIMEFRAMES}
    tk = source.get_tick(symbol)
    result = analyze(symbol, frames, tk.bid, tk.ask, news.check(symbol, tk.time))
    out = result.as_dict()
    out["time"] = tk.time.isoformat()
    out["broker_symbol"] = tk.broker_symbol
    return out


@app.get("/api/analysis/{symbol}")
def analysis(symbol: str, source: DataSource = Depends(get_source), news: NewsFilter = Depends(get_news)):
    """Sinyal lengkap satu pair: arah, Entry, SL, TP1/TP2, Confidence Score, dan alasan tiap skor."""
    symbol = _check_symbol(symbol)
    _require_connected(source)
    try:
        return _analyze_symbol(symbol, source, news)
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/analysis")
def analysis_all(source: DataSource = Depends(get_source), news: NewsFilter = Depends(get_news)):
    """Ringkasan sinyal ke-7 pair, diurutkan dari Confidence Score tertinggi."""
    _require_connected(source)
    rows = []
    for s in SYMBOLS:
        try:
            r = _analyze_symbol(s, source, news)
            rows.append({k: r[k] for k in ("symbol", "signal", "direction", "confidence", "entry", "stop_loss",
                                           "take_profit_1", "take_profit_2", "auto_trade_eligible", "warnings")})
        except (DataSourceError, ValueError) as exc:
            rows.append({"symbol": s, "signal": "ERROR", "confidence": 0, "warnings": [str(exc)]})
    return sorted(rows, key=lambda r: r["confidence"], reverse=True)


@app.get("/api/news")
def news_calendar(news: NewsFilter = Depends(get_news), hours: int = Query(24, ge=1, le=168)):
    """Jadwal berita high impact untuk mata uang 7 pair dalam beberapa jam ke depan."""
    now = now_utc()
    currencies = {"USD", "EUR", "GBP", "JPY", "AUD"}
    events = [
        e.as_dict() for e in sorted(news.events(), key=lambda e: e.time)
        if e.impact == "High" and e.currency in currencies and now - news.window <= e.time <= now + timedelta(hours=hours)
    ]
    return {**news.status(), "events": events,
            "blocked_symbols": [s for s in SYMBOLS if news.check(s, now)["blocked"]]}


@app.get("/api/backtest/{symbol}")
def backtest(symbol: str, days: int = Query(30, ge=1, le=60), source: DataSource = Depends(get_source)):
    """Uji strategi di data historis (bisa butuh beberapa detik)."""
    symbol = _check_symbol(symbol)
    _require_connected(source)
    m15_bars = days * 96 + 400
    try:
        h4 = source.get_frame(symbol, "H4", m15_bars // 16 + 400)
        h1 = source.get_frame(symbol, "H1", m15_bars // 4 + 400)
        m15 = source.get_frame(symbol, "M15", m15_bars)
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc
    return run_backtest(symbol, h4, h1, m15, days=days)


# ---------------------------------------------------------------------------
# Langkah 3: eksekusi order & dashboard
# ---------------------------------------------------------------------------
def get_app_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


def require_token(
    settings: Settings = Depends(get_app_settings),
    x_dashboard_token: str | None = Header(default=None),
) -> None:
    if settings.dashboard_token and x_dashboard_token != settings.dashboard_token:
        raise HTTPException(401, "Token dashboard salah atau belum diisi")


class ExecuteRequest(BaseModel):
    volume: float | None = Field(default=None, gt=0, description="Lot; kosong = DEFAULT_LOT")
    take_profit: Literal["tp1", "tp2"] = "tp2"
    # Sinyal yang dilihat di layar. Jika sinyal terbaru berbeda, order dibatalkan.
    expected_signal: Literal["BUY", "SELL"]


@app.get("/api/config")
def ui_config(settings: Settings = Depends(get_app_settings), source: DataSource = Depends(get_source)):
    return {"default_lot": settings.default_lot, "max_lot": settings.max_lot, "data_source": source.name,
            "token_required": bool(settings.dashboard_token), "auth_enabled": settings.auth_enabled, "symbols": list(SYMBOLS)}


@app.post("/api/execute/{symbol}", dependencies=[Depends(require_token)])
def execute(symbol: str, body: ExecuteRequest, source: DataSource = Depends(get_source),
            news: NewsFilter = Depends(get_news), settings: Settings = Depends(get_app_settings)):
    """One-Click Trade: hitung ulang analisis, lalu buka posisi di MT5 dengan SL/TP dari analisis."""
    symbol = _check_symbol(symbol)
    _require_connected(source)
    try:
        fresh = _analyze_symbol(symbol, source, news)
    except (DataSourceError, ValueError) as exc:
        raise HTTPException(502, str(exc)) from exc
    if fresh["signal"] != body.expected_signal:
        msg = f"Sinyal berubah menjadi {fresh['signal']} (sebelumnya {body.expected_signal}). Order dibatalkan."
        log_order(settings, {"symbol": symbol, "side": body.expected_signal, "trigger": "manual",
                             "status": "rejected", "reason": msg, "confidence": fresh["confidence"]})
        raise HTTPException(409, msg)
    try:
        return execute_signal(source, settings, fresh, body.volume or settings.default_lot, body.take_profit)
    except TradeRejected as exc:
        raise HTTPException(409, str(exc)) from exc
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/api/positions")
def positions(source: DataSource = Depends(get_source)):
    _require_connected(source)
    try:
        return source.positions()
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/positions/{ticket}/close", dependencies=[Depends(require_token)])
def close_position(ticket: int, source: DataSource = Depends(get_source),
                   settings: Settings = Depends(get_app_settings)):
    _require_connected(source)
    try:
        result = source.close_position(ticket)
    except DataSourceError as exc:
        log_order(settings, {"ticket": ticket, "action": "close", "status": "rejected", "reason": str(exc)})
        raise HTTPException(502, str(exc)) from exc
    log_order(settings, {"ticket": ticket, "action": "close", "status": "closed", "result": result})
    return result


@app.get("/api/orders/log")
def order_log(limit: int = Query(50, ge=1, le=500), settings: Settings = Depends(get_app_settings)):
    return read_order_log(settings, limit)


# ---------------------------------------------------------------------------
# Langkah 4: Auto-Trigger
# ---------------------------------------------------------------------------
def get_auto(request: Request) -> AutoTrader:
    return request.app.state.auto


class AutoToggle(BaseModel):
    enabled: bool


@app.get("/api/auto")
def auto_status(auto: AutoTrader = Depends(get_auto)):
    return auto.status()


@app.post("/api/auto", dependencies=[Depends(require_token)])
def auto_toggle(body: AutoToggle, auto: AutoTrader = Depends(get_auto)):
    try:
        auto.set_enabled(body.enabled)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return auto.status()


# ---------------------------------------------------------------------------
# Penjelasan AI (Claude): hanya menjelaskan, tidak pernah mengirim order
# ---------------------------------------------------------------------------
class AIRequest(BaseModel):
    question: str | None = Field(default=None, max_length=500, description="Pertanyaan tambahan (opsional)")


def get_ai(request: Request) -> AIAdvisor:
    return request.app.state.ai


@app.get("/api/ai/status")
def ai_status(ai: AIAdvisor = Depends(get_ai)):
    return {"enabled": ai.enabled, "model": ai.settings.ai_model if ai.enabled else None}


@app.post("/api/ai/{symbol}", dependencies=[Depends(require_token)])
def ai_brief(symbol: str, body: AIRequest | None = None, source: DataSource = Depends(get_source),
             news: NewsFilter = Depends(get_news), ai: AIAdvisor = Depends(get_ai)):
    """Penjelasan naratif sinyal satu pair dari Claude (atau fallback otomatis jika API key kosong)."""
    symbol = _check_symbol(symbol)
    _require_connected(source)
    try:
        analysis_data = _analyze_symbol(symbol, source, news)
    except DataSourceError as exc:
        raise HTTPException(502, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"symbol": symbol, "signal": analysis_data["signal"], "confidence": analysis_data["confidence"],
            **ai.brief(analysis_data, body.question if body else None)}


# Dashboard web (file statis di folder frontend/)
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index(request: Request):
        # Nama user + tombol Keluar langsung dari server, jadi tetap tampil walau JavaScript lambat/gagal
        user = current_user(request)
        page = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
        page = (page.replace("__LOGOUT_CLASS__", "" if user else "hidden")
                    .replace("__USER__", html.escape(user or "")))
        return HTMLResponse(page, headers=NO_CACHE)
