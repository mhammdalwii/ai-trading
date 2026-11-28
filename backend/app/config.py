"""Konfigurasi aplikasi, dibaca dari environment / file .env."""
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 7 pair utama sesuai spesifikasi
SYMBOLS: tuple[str, ...] = (
    "XAUUSD",
    "BTCUSD",
    "ETHUSD",
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "AUDUSD",
)

# Timeframe yang dipakai strategi multi-timeframe
TIMEFRAMES: tuple[str, ...] = ("H4", "H1", "M15")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    data_source: Literal["mt5", "mock"] = "mock"

    mt5_login: int | None = None
    mt5_password: str | None = None
    mt5_server: str | None = None
    mt5_path: str | None = None
    # Isi jika MT5 berjalan di container Wine (VPS Linux): host/port server RPyC mt5linux.
    # Kosong = pakai library MetaTrader5 lokal (Windows).
    mt5_bridge_host: str = ""
    mt5_bridge_port: int = 8001
    mt5_bridge_timeout_seconds: float = 60.0

    # Urutan sumber kalender berita, dipisah koma: myfxbook, forexfactory, none
    news_sources: str = "myfxbook,forexfactory"
    news_window_minutes: int = 30
    # Kalender terakhir yang berhasil disimpan di sini, dipakai ulang saat restart / sumber gagal
    news_cache_path: str = "data/news_cache.json"
    news_cache_minutes: int = 60  # kalender jarang berubah; jangan ambil terlalu sering (ForexFactory membatasi)
    news_retry_minutes: float = 2  # jeda sebelum mencoba lagi setelah semua sumber gagal
    # File PEM sertifikat CA tambahan (antivirus / proxy kantor yang memeriksa HTTPS). Verifikasi SSL tetap aktif.
    news_ca_bundle: str = ""

    # Eksekusi order
    default_lot: float = 0.01
    max_lot: float = 1.0  # batas keras: order di atas ini selalu ditolak
    trade_deviation_points: int = 20  # toleransi slippage
    magic_number: int = 20261116  # penanda order dari dashboard ini di MT5
    # Jika diisi, semua aksi trading wajib menyertakan token ini (disarankan saat dipasang di VPS)
    dashboard_token: str = ""
    order_log_path: str = "data/orders.jsonl"

    # Login dashboard (satu pengguna). Aktif jika username DAN hash password diisi.
    # Buat hash: python -m app.auth
    dashboard_username: str = ""
    dashboard_password_hash: str = ""
    # Kunci tanda tangan cookie sesi. Kosong = kunci acak, semua orang harus login ulang tiap restart.
    session_secret: str = ""
    session_max_age_hours: float = 12.0
    # true jika dashboard dibuka lewat HTTPS (cookie hanya dikirim lewat koneksi aman)
    session_cookie_secure: bool = False

    @property
    def auth_enabled(self) -> bool:
        return bool(self.dashboard_username and self.dashboard_password_hash)

    # Auto-Trigger (langkah 4). Saklar selalu OFF saat aplikasi baru dijalankan.
    auto_min_confidence: float = 80.0  # eksekusi hanya jika skor DI ATAS nilai ini
    auto_lot: float = 0.01
    auto_interval_seconds: int = 60
    auto_max_open_positions: int = 3
    auto_cooldown_minutes: int = 60  # jeda per pair setelah auto-trade
    auto_max_daily_loss_percent: float = 3.0  # kill switch: auto mati jika equity turun segini dari awal hari
    auto_max_spread_ratio: float = 0.25  # lewati jika spread > 25% jarak SL
    auto_symbols: str = ",".join(SYMBOLS)
    allow_auto_on_real_account: bool = False  # akun real ditolak kecuali diizinkan eksplisit

    # Penjelasan AI (Claude). Kosongkan ANTHROPIC_API_KEY = penjelasan otomatis berbasis aturan.
    anthropic_api_key: str = ""
    ai_model: str = "claude-opus-5-5"
    ai_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    ai_cache_seconds: int = 120  # klik ulang dalam jeda ini tidak memanggil API lagi

    symbol_suffix: str = ""
    symbol_map: dict[str, str] = Field(default_factory=dict)

    def broker_symbol(self, symbol: str) -> str:
        """Nama simbol standar (XAUUSD) -> nama simbol di broker (XAUUSD.m)."""
        if symbol in self.symbol_map:
            return self.symbol_map[symbol]
        return f"{symbol}{self.symbol_suffix}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
