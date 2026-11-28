"""Filter berita high impact (News Filter Guardrail).

Sumber utama: RSS kalender ekonomi Myfxbook. Myfxbook tidak punya API resmi, jadi formatnya
bisa berubah. Jika gagal, dipakai cadangan kalender ForexFactory (JSON mingguan).

Agar tidak diblokir sumber (HTTP 429), kalender terakhir yang berhasil disimpan ke file
(NEWS_CACHE_PATH) dan dipakai lagi saat aplikasi restart, dan sumber yang gagal diberi jeda
(backoff) sebelum dicoba lagi.
"""
from __future__ import annotations

import json
import logging
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape

log = logging.getLogger("trading.news")

MYFXBOOK_RSS = "https://www.myfxbook.com/rss/forex-economic-calendar-events"
FOREXFACTORY_JSON = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
USER_AGENT = "Mozilla/5.0 (compatible; ai-trading-dashboard/0.2)"

# Mata uang yang dipengaruhi tiap pair. Emas & crypto dihargai dalam USD.
SYMBOL_CURRENCIES = {
    "XAUUSD": ("USD",),
    "BTCUSD": ("USD",),
    "ETHUSD": ("USD",),
    "EURUSD": ("EUR", "USD"),
    "GBPUSD": ("GBP", "USD"),
    "USDJPY": ("USD", "JPY"),
    "AUDUSD": ("AUD", "USD"),
}

# Slug negara di URL Myfxbook -> mata uang
_COUNTRY_CURRENCY = {
    "united-states": "USD", "euro-area": "EUR", "eurozone": "EUR", "germany": "EUR", "france": "EUR",
    "italy": "EUR", "spain": "EUR", "united-kingdom": "GBP", "japan": "JPY", "australia": "AUD",
    "canada": "CAD", "new-zealand": "NZD", "switzerland": "CHF", "china": "CNY",
}


@dataclass(frozen=True)
class NewsEvent:
    time: datetime
    currency: str
    title: str
    impact: str  # "High", "Medium", "Low"

    def as_dict(self) -> dict:
        return {"time": self.time.isoformat(), "currency": self.currency, "title": self.title, "impact": self.impact}


class NewsProvider(ABC):
    name: str

    @abstractmethod
    def fetch(self) -> list[NewsEvent]: ...


def make_ssl_context(ca_bundle: str = "") -> ssl.SSLContext:
    """Konteks SSL dengan verifikasi sertifikat SELALU aktif.

    ca_bundle (NEWS_CA_BUNDLE) = file PEM tambahan yang dipercaya, misalnya sertifikat root
    antivirus / proxy kantor yang memeriksa HTTPS. Sertifikat bawaan sistem tetap dipakai.
    """
    ctx = ssl.create_default_context()
    if ca_bundle:
        ctx.load_verify_locations(cafile=ca_bundle)
    return ctx


def _http_get(url: str, timeout: float = 10, context: ssl.SSLContext | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:  # noqa: S310 - URL tetap
        return resp.read()


def explain_error(exc: Exception) -> str:
    """Pesan error yang bisa ditindaklanjuti, bukan hanya teks mentah dari urllib."""
    text = str(exc)
    if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
        return "HTTP 429: terlalu banyak request, sumber membatasi sementara"
    if "CERTIFICATE_VERIFY_FAILED" in text or isinstance(exc, ssl.SSLCertVerificationError):
        return ("sertifikat SSL tidak tepercaya (koneksi kemungkinan disadap antivirus/proxy, "
                "atau situs diblokir ISP). Lihat bagian Kalender berita di README")
    return text


def _normalize_impact(text: str) -> str | None:
    m = re.search(r"\b(high|medium|moderate|low)\b", text, re.I)
    if not m:
        return None
    word = m.group(1).lower()
    return {"high": "High", "medium": "Medium", "moderate": "Medium", "low": "Low"}[word]


class MyfxbookProvider(NewsProvider):
    name = "myfxbook"

    def __init__(self, url: str = MYFXBOOK_RSS, context: ssl.SSLContext | None = None):
        self.url = url
        self.context = context

    @staticmethod
    def parse(xml_bytes: bytes) -> list[NewsEvent]:
        root = ET.fromstring(xml_bytes)
        events: list[NewsEvent] = []
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = item.findtext("link") or ""
            pub = item.findtext("pubDate")
            desc = unescape(item.findtext("description") or "")
            if not pub:
                continue
            try:
                when = parsedate_to_datetime(pub).astimezone(timezone.utc)
            except (TypeError, ValueError):
                continue
            impact = _normalize_impact(re.sub(r"<[^>]+>", " ", desc)) or "Low"
            currency = None
            m = re.search(r"economic-calendar/([a-z-]+)/", link)
            if m:
                currency = _COUNTRY_CURRENCY.get(m.group(1))
            if currency is None:
                m = re.search(r"\b(USD|EUR|GBP|JPY|AUD|CAD|NZD|CHF|CNY)\b", f"{title} {desc}")
                currency = m.group(1) if m else None
            if currency:
                events.append(NewsEvent(when, currency, title, impact))
        return events

    def fetch(self) -> list[NewsEvent]:
        return self.parse(_http_get(self.url, context=self.context))


class ForexFactoryProvider(NewsProvider):
    name = "forexfactory"

    def __init__(self, url: str = FOREXFACTORY_JSON, context: ssl.SSLContext | None = None):
        self.url = url
        self.context = context

    @staticmethod
    def parse(raw: bytes) -> list[NewsEvent]:
        out = []
        for row in json.loads(raw):
            try:
                when = datetime.fromisoformat(row["date"]).astimezone(timezone.utc)
            except (KeyError, ValueError):
                continue
            impact = _normalize_impact(row.get("impact", "")) or "Low"
            out.append(NewsEvent(when, row.get("country", ""), row.get("title", ""), impact))
        return out

    def fetch(self) -> list[NewsEvent]:
        return self.parse(_http_get(self.url, context=self.context))


class StaticProvider(NewsProvider):
    """Untuk tes / mode simulasi."""

    name = "static"

    def __init__(self, events: list[NewsEvent] | None = None):
        self.events = events or []

    def fetch(self) -> list[NewsEvent]:
        return list(self.events)


class NewsFilter:
    """Ambil kalender dari beberapa sumber (urut prioritas).

    - Hasil berhasil dipakai `cache_seconds` (default 1 jam) dan disimpan ke `cache_path`,
      jadi restart aplikasi tidak langsung memanggil sumber lagi.
    - Jika semua sumber gagal, kalender terakhir yang berhasil tetap dipakai (stale) dan
      dicoba lagi setelah `retry_seconds`.
    - Sumber yang gagal diberi jeda bertingkat. HTTP 429 mengikuti Retry-After, minimal 5 menit.
    """

    def __init__(self, providers: list[NewsProvider], window_minutes: int = 30, cache_seconds: int = 3600,
                 retry_seconds: int = 120, cache_path: str | None = None, max_stale_days: float = 7,
                 clock=time.time):
        self.providers = providers
        self.window = timedelta(minutes=window_minutes)
        self.cache_seconds = cache_seconds
        self.retry_seconds = retry_seconds
        self.cache_path = cache_path
        self.max_stale_seconds = max_stale_days * 86400
        self.clock = clock
        self._lock = threading.Lock()
        self._events: list[NewsEvent] = []
        self._fetched_at = 0.0      # kapan data terakhir berhasil diambil (epoch)
        self._next_refresh = 0.0    # kapan boleh mencoba lagi (epoch)
        self._last_source: str | None = None
        self._backoff: dict[str, tuple[float, float]] = {}  # nama sumber -> (boleh dicoba lagi, jeda terakhir)
        self.source: str | None = None
        self.error: str | None = None
        self.stale = False
        self._load_cache()

    # ------------------------------------------------------------ cache file
    def _load_cache(self) -> None:
        if not self.cache_path or not self.providers or not os.path.exists(self.cache_path):
            return
        try:
            with open(self.cache_path, encoding="utf-8") as fh:
                data = json.load(fh)
            events = [NewsEvent(datetime.fromisoformat(e["time"]), e["currency"], e["title"], e["impact"])
                      for e in data["events"]]
            fetched_at, source = float(data["fetched_at"]), data["source"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("Cache kalender %s tidak bisa dibaca: %s", self.cache_path, exc)
            return
        if self.clock() - fetched_at > self.max_stale_seconds:
            return
        self._events, self._fetched_at, self._last_source = events, fetched_at, source
        self._next_refresh = fetched_at + self.cache_seconds
        self.source, self.stale = source, False
        log.info("Kalender berita dimuat dari cache (%s, %d berita)", source, len(events))

    def _save_cache(self) -> None:
        if not self.cache_path:
            return
        try:
            os.makedirs(os.path.dirname(self.cache_path) or ".", exist_ok=True)
            tmp = f"{self.cache_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"source": self._last_source, "fetched_at": self._fetched_at,
                           "events": [e.as_dict() for e in self._events]}, fh)
            os.replace(tmp, self.cache_path)
        except OSError as exc:
            log.warning("Cache kalender %s tidak bisa disimpan: %s", self.cache_path, exc)

    # ------------------------------------------------------------ ambil data
    def _delay_after(self, name: str, exc: Exception) -> float:
        prev = self._backoff.get(name, (0.0, 0.0))[1]
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                wait = float(retry_after) if retry_after else 0.0
            except ValueError:
                wait = 0.0
            return min(max(wait, 300.0, prev * 2), 3600.0)
        return min(max(self.retry_seconds, prev * 2), 1800.0)

    def _refresh(self) -> None:
        now = self.clock()
        if not self.providers:
            self.source, self.error, self.stale, self._events = "disabled", None, False, []
            self._fetched_at, self._next_refresh = now, now + self.cache_seconds
            return
        errors = []
        for p in self.providers:
            until, _ = self._backoff.get(p.name, (0.0, 0.0))
            if now < until:
                errors.append(f"{p.name}: dijeda, dicoba lagi dalam {int((until - now) // 60) + 1} menit")
                continue
            try:
                events = p.fetch()
            except Exception as exc:  # noqa: BLE001 - sumber eksternal, apa pun bisa gagal
                delay = self._delay_after(p.name, exc)
                self._backoff[p.name] = (now + delay, delay)
                msg = explain_error(exc)
                log.warning("Gagal ambil kalender dari %s: %s (jeda %d detik)", p.name, msg, delay)
                errors.append(f"{p.name}: {msg}")
                continue
            self._backoff.pop(p.name, None)
            self._events, self._last_source, self._fetched_at = events, p.name, now
            self.source, self.error, self.stale = p.name, None, False
            self._next_refresh = now + self.cache_seconds
            self._save_cache()
            return
        self.error = "; ".join(errors)
        self._next_refresh = now + self.retry_seconds
        if self._last_source and now - self._fetched_at <= self.max_stale_seconds:
            # Pakai kalender terakhir yang berhasil: lebih baik daripada filter berita mati
            self.source, self.stale = self._last_source, True
        else:
            self.source, self.stale, self._events = None, False, []

    def events(self) -> list[NewsEvent]:
        with self._lock:
            if self.clock() >= self._next_refresh:
                self._refresh()
            return list(self._events)

    def status(self) -> dict:
        return {"source": self.source, "error": self.error, "stale": self.stale,
                "fetched_at": datetime.fromtimestamp(self._fetched_at, timezone.utc).isoformat()
                if self._fetched_at else None}

    def check(self, symbol: str, now: datetime) -> dict:
        currencies = SYMBOL_CURRENCIES.get(symbol, ())
        upcoming = [
            e for e in self.events()
            if e.impact == "High" and e.currency in currencies and abs(e.time - now) <= self.window
        ]
        return {
            "blocked": bool(upcoming),
            "events": [e.as_dict() for e in sorted(upcoming, key=lambda e: e.time)],
            "source": self.source,
            "error": self.error,
            "stale": self.stale,
        }
