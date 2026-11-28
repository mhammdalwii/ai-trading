from datetime import datetime, timedelta, timezone

from app.news import ForexFactoryProvider, MyfxbookProvider, NewsEvent, NewsFilter, NewsProvider, StaticProvider

NOW = datetime(2026, 11, 16, 13, 0, tzinfo=timezone.utc)

MYFXBOOK_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Forex Economic Calendar</title>
<item>
  <title>Non Farm Payrolls</title>
  <link>https://www.myfxbook.com/forex-economic-calendar/united-states/non-farm-payrolls</link>
  <pubDate>Mon, 16 Nov 2026 13:20:00 GMT</pubDate>
  <description>&lt;table&gt;&lt;tr&gt;&lt;td&gt;Impact&lt;/td&gt;&lt;td&gt;High&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;</description>
</item>
<item>
  <title>German Factory Orders MoM</title>
  <link>https://www.myfxbook.com/forex-economic-calendar/germany/factory-orders-mom</link>
  <pubDate>Mon, 16 Nov 2026 13:10:00 GMT</pubDate>
  <description>&lt;td&gt;Medium&lt;/td&gt;</description>
</item>
</channel></rss>"""

FF_SAMPLE = b"""[
 {"title":"CPI y/y","country":"GBP","date":"2026-11-16T08:15:00-05:00","impact":"High","forecast":"","previous":""},
 {"title":"Bank Holiday","country":"JPY","date":"2026-11-16T00:00:00-05:00","impact":"Holiday","forecast":"","previous":""}
]"""


def test_parse_myfxbook():
    ev = MyfxbookProvider.parse(MYFXBOOK_SAMPLE)
    assert [(e.currency, e.impact) for e in ev] == [("USD", "High"), ("EUR", "Medium")]
    assert ev[0].time == datetime(2026, 11, 16, 13, 20, tzinfo=timezone.utc)


def test_parse_forexfactory():
    ev = ForexFactoryProvider.parse(FF_SAMPLE)
    assert ev[0].currency == "GBP" and ev[0].impact == "High"
    assert ev[0].time == datetime(2026, 11, 16, 13, 15, tzinfo=timezone.utc)
    assert ev[1].impact == "Low"


def test_filter_window_and_currency():
    events = [
        NewsEvent(NOW + timedelta(minutes=25), "USD", "NFP", "High"),
        NewsEvent(NOW + timedelta(minutes=45), "GBP", "CPI", "High"),
        NewsEvent(NOW + timedelta(minutes=5), "EUR", "PMI", "Medium"),
    ]
    f = NewsFilter([StaticProvider(events)])
    assert f.check("XAUUSD", NOW)["blocked"] is True       # USD dalam 25 menit
    assert f.check("EURUSD", NOW)["blocked"] is True        # ikut USD
    assert f.check("GBPUSD", NOW + timedelta(minutes=-40))["blocked"] is False
    assert f.check("GBPUSD", NOW + timedelta(minutes=20))["blocked"] is True   # CPI 25 menit lagi
    assert f.check("GBPUSD", NOW + timedelta(minutes=80))["blocked"] is False  # sudah lewat 35 menit


def test_fallback_to_second_provider():
    class Broken(NewsProvider):
        name = "myfxbook"

        def fetch(self):
            raise OSError("blocked")

    f = NewsFilter([Broken(), StaticProvider([NewsEvent(NOW, "USD", "FOMC", "High")])])
    res = f.check("BTCUSD", NOW)
    assert res["blocked"] and res["source"] == "static" and res["error"] is None


def test_all_providers_fail_reports_error():
    class Broken(NewsProvider):
        name = "x"

        def fetch(self):
            raise OSError("down")

    res = NewsFilter([Broken()]).check("EURUSD", NOW)
    assert res["blocked"] is False and "down" in res["error"] and res["source"] is None


# ---------------------------------------------------------------- cache & backoff
import email.message  # noqa: E402
import json  # noqa: E402
import ssl  # noqa: E402
import urllib.error  # noqa: E402

from app.news import explain_error  # noqa: E402


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Flaky(NewsProvider):
    """Sumber uji: berhasil atau melempar error sesuai antrian, menghitung jumlah panggilan."""

    def __init__(self, name, results):
        self.name, self.results, self.calls = name, list(results), 0

    def fetch(self):
        self.calls += 1
        r = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(r, Exception):
            raise r
        return r


def http_429(retry_after=None):
    headers = email.message.Message()
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError("https://x", 429, "Too Many Requests", headers, None)


EV = [NewsEvent(NOW, "USD", "NFP", "High")]
SSL_ERR = urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] self-signed certificate"))


def test_success_cached_for_cache_seconds():
    clock, p = Clock(), Flaky("ff", [EV])
    f = NewsFilter([p], cache_seconds=3600, clock=clock)
    f.events(); clock.t += 3500; f.events()
    assert p.calls == 1
    clock.t += 200; f.events()
    assert p.calls == 2


def test_cache_file_survives_restart(tmp_path):
    path, clock = str(tmp_path / "news.json"), Clock()
    p1 = Flaky("forexfactory", [EV])
    NewsFilter([p1], cache_path=path, clock=clock).events()
    assert json.load(open(path))["source"] == "forexfactory"
    # Restart 10 menit kemudian: tidak memanggil sumber lagi (menghindari HTTP 429)
    clock.t += 600
    p2 = Flaky("forexfactory", [http_429()])
    f2 = NewsFilter([p2], cache_path=path, clock=clock)
    assert f2.check("XAUUSD", NOW)["blocked"] is True
    assert p2.calls == 0 and f2.source == "forexfactory" and f2.stale is False


def test_failure_keeps_last_good_calendar_as_stale():
    clock = Clock()
    p = Flaky("forexfactory", [EV, http_429()])
    f = NewsFilter([p], cache_seconds=60, clock=clock)
    f.events(); clock.t += 120
    res = f.check("EURUSD", NOW)
    assert res["blocked"] is True and res["stale"] is True and res["source"] == "forexfactory"
    assert "429" in res["error"]
    assert f.status()["fetched_at"] is not None


def test_429_backoff_respects_retry_after_and_minimum():
    clock = Clock()
    p = Flaky("forexfactory", [http_429(retry_after=900)])
    f = NewsFilter([p], retry_seconds=120, clock=clock)
    f.events()
    clock.t += 130; f.events()           # retry umum lewat, tapi sumber masih dijeda (Retry-After 900)
    assert p.calls == 1 and "dijeda" in f.error
    clock.t += 800; f.events()
    assert p.calls == 2


def test_429_without_header_waits_at_least_five_minutes():
    clock = Clock()
    p = Flaky("forexfactory", [http_429()])
    f = NewsFilter([p], retry_seconds=120, clock=clock)
    f.events(); clock.t += 250; f.events()   # masih dalam jeda 5 menit
    assert p.calls == 1
    clock.t += 130; f.events()               # 380 detik: jeda habis, dicoba lagi
    assert p.calls == 2


def test_backoff_grows_for_repeated_errors():
    clock = Clock()
    p = Flaky("myfxbook", [OSError("down")])
    f = NewsFilter([p], retry_seconds=120, clock=clock)
    f.events()                            # gagal 1 -> jeda 120 s
    clock.t += 121; f.events()            # gagal 2 -> jeda 240 s
    clock.t += 121; f.events()
    assert p.calls == 2
    clock.t += 121; f.events()
    assert p.calls == 3


def test_second_source_used_while_first_backed_off():
    clock = Clock()
    bad, good = Flaky("myfxbook", [SSL_ERR]), Flaky("forexfactory", [EV])
    f = NewsFilter([bad, good], cache_seconds=60, clock=clock)
    assert f.check("XAUUSD", NOW)["source"] == "forexfactory"
    clock.t += 61; f.events()
    assert bad.calls == 1 and good.calls == 2   # myfxbook masih dijeda, tidak dipanggil tiap menit


def test_ssl_error_message_is_actionable():
    msg = explain_error(SSL_ERR)
    assert "sertifikat SSL" in msg and "README" in msg
    assert "429" in explain_error(http_429())


def test_corrupt_cache_file_ignored(tmp_path):
    path = tmp_path / "news.json"
    path.write_text("{rusak")
    f = NewsFilter([Flaky("ff", [EV])], cache_path=str(path), clock=Clock())
    assert f.check("XAUUSD", NOW)["blocked"] is True


def test_ssl_verification_always_on():
    from app.news import make_ssl_context
    ctx = make_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
