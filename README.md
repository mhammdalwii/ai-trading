# AI Trading Dashboard

Dashboard trading pribadi untuk 7 pair (XAUUSD, BTCUSD, ETHUSD, EURUSD, GBPUSD, USDJPY, AUDUSD)
yang terhubung ke satu akun MetaTrader 5.

## Rencana

1. **Fondasi & koneksi MT5** (selesai): backend FastAPI yang menarik harga real-time
   dan candle H4/H1/M15 dari MT5.
2. **Mesin analisis & Confidence Score** (selesai): EMA 50/200, S/R, Order Block, Fibonacci 0.618,
   RSI, MACD, SL/TP berbasis ATR (RR 1:1.5 sampai 1:2), filter berita high impact ±30 menit.
3. **Web dashboard & One-Click Trade** (selesai): tombol "Execute to MT5".
4. **Auto-Trigger & pengaman** (selesai di versi ini): eksekusi otomatis saat skor di atas 80%, batas lot dan posisi, log order.

## Kebutuhan

- Windows 10/11 (atau VPS Windows). Library resmi `MetaTrader5` untuk Python **hanya berjalan di Windows**.
- Terminal MetaTrader 5 dari broker Anda, sudah login ke akun demo, dan **dibiarkan terbuka**.
- Di MT5: Tools > Options > Expert Advisors > centang **Allow algorithmic trading**.
- Python 3.11 atau lebih baru.

Tanpa MT5 pun Anda bisa mencoba API dengan `DATA_SOURCE=mock` (data simulasi).

## Instalasi (Windows, PowerShell)

```powershell
git clone https://github.com/mhammdalwii/ai-trading.git
cd ai-trading\backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy ..\.env.example .env
notepad .env     # isi DATA_SOURCE=mt5, MT5_LOGIN, MT5_PASSWORD, MT5_SERVER
uvicorn app.main:app --reload
```

Lalu buka **http://127.0.0.1:8000** untuk dashboard, atau http://127.0.0.1:8000/docs untuk mencoba semua endpoint.

## Penjelasan AI (Claude)

Panel **Penjelasan AI** di dashboard meminta Claude menjelaskan sinyal pair yang dipilih: kenapa skornya
tinggi atau rendah, risiko berita, dan 3 langkah yang disarankan. Anda juga bisa mengetik pertanyaan.

- Isi `ANTHROPIC_API_KEY` di `.env` (model default `claude-opus-5-5`, atur dengan `AI_MODEL` dan `AI_EFFORT`).
- Tanpa API key, panel tetap jalan dengan penjelasan otomatis berbasis aturan.
- AI **hanya menjelaskan**. Angka Entry/SL/TP tetap dari mesin analisis, dan AI tidak bisa mengirim order.
- Klik ulang untuk pair dan pertanyaan yang sama dalam `AI_CACHE_SECONDS` tidak memanggil API lagi.

| Endpoint | Fungsi |
|---|---|
| `POST /api/ai/{symbol}` | Penjelasan sinyal: `{"question": "aman entry sekarang?"}` (opsional) |
| `GET /api/ai/status` | Apakah Claude aktif dan model yang dipakai |

## Docker, VPS, dan CI/CD

Aplikasi bisa dijalankan dengan Docker dan dideploy otomatis ke VPS Linux lewat GitHub Actions.
Karena MT5 hanya ada di Windows, di VPS Linux terminal MT5 dijalankan di container Wine terpisah
dan dashboard terhubung ke sana lewat `MT5_BRIDGE_HOST`.

```bash
cp .env.example .env          # DATA_SOURCE=mock untuk mencoba
docker compose up -d --build  # buka http://localhost:8000
```

Uji dulu di komputer sendiri: [docs/LOCAL-TEST.md](docs/LOCAL-TEST.md) (mode simulasi, Claude, MT5 demo,
dan skrip `scripts/smoke_test.py`). Setelah lulus, lanjut ke VPS:
[docs/DEPLOY.md](docs/DEPLOY.md) (pilihan VPS, GitHub Secrets, login MT5 di container).
VPS baru: ikuti [docs/VPS-PRODUCTION.md](docs/VPS-PRODUCTION.md) langkah demi langkah.

## Dashboard

- Kiri: 7 pair dengan harga, sinyal, dan Confidence Score (diperbarui tiap 30 detik, harga tiap 3 detik).
- Tengah: grafik M15/H1/H4 dengan EMA 50/200 serta garis Entry, SL, TP1, TP2.
- Panel sinyal: Entry, SL, TP, peringatan berita, dan alasan tiap skor.
- **Execute to MT5**: pilih lot dan target (TP1 atau TP2), konfirmasi, lalu order market dikirim ke MT5.
- Bawah: posisi terbuka (bisa ditutup), jadwal berita high impact, dan log order.

### Pengaman eksekusi

- Saat tombol ditekan, server **menghitung ulang analisis**. Jika sinyal sudah berubah, order dibatalkan.
- Order hanya dikirim jika sinyal BUY/SELL (bukan WAIT & SEE / NO TRADE).
- Lot dibulatkan ke step broker dan ditolak jika di atas `MAX_LOT`.
- SL/TP dicek sisi dan jaraknya terhadap stop level broker.
- Semua order (berhasil maupun ditolak) dicatat di `backend/data/orders.jsonl`.
- Di MT5, tombol **Algo Trading** di toolbar harus aktif, kalau tidak order akan ditolak dengan pesan yang jelas.
- Order dari dashboard memakai magic number `MAGIC_NUMBER` sehingga mudah dibedakan di MT5.
- Server hanya mendengarkan di `127.0.0.1` secara default. Jika dibuka dari perangkat lain, aktifkan **Login dashboard** (di bawah) dan isi `DASHBOARD_TOKEN`.

### Kalender berita

Kalender high impact diambil dari Myfxbook, dengan ForexFactory sebagai cadangan. Hasil terakhir yang
berhasil disimpan di `NEWS_CACHE_PATH` dan dipakai lagi saat aplikasi restart, sehingga sumber tidak
dipanggil berulang-ulang. Kalender diambil ulang tiap `NEWS_CACHE_MINUTES` menit (default 60).
Jika semua sumber gagal, dashboard tetap memakai kalender terakhir dengan label **"Berita: data cache"**.
Sumber yang gagal dijeda dulu: 2 menit dan seterusnya naik bertahap, sedangkan HTTP 429 minimal 5 menit
(atau sesuai `Retry-After`).

Cek status: buka `http://127.0.0.1:8000/api/news`, lalu lihat `source`, `stale` dan `error`.

| Error | Arti | Solusi |
|---|---|---|
| `forexfactory: HTTP 429` | Terlalu sering meminta data (misalnya sering restart) | Tunggu. Cache dan jeda otomatis mencegahnya terulang |
| `myfxbook: sertifikat SSL tidak tepercaya` / `CERTIFICATE_VERIFY_FAILED ... self-signed` | Ada yang "menyadap" HTTPS di antara komputer dan Myfxbook | Lihat di bawah |

Mencari penyebab error sertifikat: buka https://www.myfxbook.com/rss/forex-economic-calendar-events di
browser **di komputer yang sama**.

- **Browser menampilkan halaman blokir atau peringatan keamanan** (misalnya halaman blokir ISP):
  situsnya diblokir jaringan Anda. Ganti DNS (misalnya 1.1.1.1), pakai VPN, atau pakai ForexFactory saja
  dengan `NEWS_SOURCES=forexfactory`.
- **Browser membuka normal tanpa peringatan**: antivirus (fitur "HTTPS scanning" / "Web Shield") atau proxy
  kantor memeriksa koneksi HTTPS dengan sertifikatnya sendiri. Matikan fitur itu untuk Python/Docker,
  atau ekspor sertifikat root-nya ke file `.pem`, lalu isi `NEWS_CA_BUNDLE=C:\path\antivirus-root.pem`.
  Di Docker, file itu harus dipasang ke container (volume), lalu `NEWS_CA_BUNDLE` diisi dengan path di dalam container.

Verifikasi SSL tidak pernah dimatikan, karena tanpanya data berita bisa dipalsukan pihak ketiga.

### Login dashboard

Dashboard bisa dikunci dengan username dan password (satu pengguna). Setelah aktif, setiap halaman
dan API yang dibuka tanpa login diarahkan ke `/login`, lalu kembali ke dashboard setelah login berhasil.

1. Buat hash password (password asli tidak pernah disimpan):
   ```bash
   cd backend
   python -m app.auth          # Docker: docker compose run --rm app python -m app.auth
   ```
2. Isi di `.env`:
   ```
   DASHBOARD_USERNAME=lukman
   DASHBOARD_PASSWORD_HASH=pbkdf2_sha256:600000:...   # hasil langkah 1
   SESSION_SECRET=...   # python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
3. Restart aplikasi, buka http://127.0.0.1:8000, login. Tombol **Keluar** ada di kanan atas.

- Sesi berlaku `SESSION_MAX_AGE_HOURS` jam (default 12) dalam cookie HttpOnly bertanda tangan HMAC.
- Mengganti password otomatis mengeluarkan semua sesi lama.
- 5 kali salah password dari satu IP = dikunci 15 menit.
- Jika dibuka lewat HTTPS, isi `SESSION_COOKIE_SECURE=true`.
- `DASHBOARD_TOKEN` tetap bisa dipakai sebagai lapisan kedua untuk aksi trading.
- Smoke test dengan login aktif: `python scripts/smoke_test.py --user lukman --password RAHASIA`.

**Login selalu gagal (401)?** Jalankan `python -m app.auth --check` dari folder yang sama dengan
`uvicorn` (biasanya `backend`). Perintah ini menunjukkan file `.env` mana yang dibaca, apakah format
hash benar, apakah ada salinan `.env` lain yang isinya berbeda, lalu mengecek password Anda terhadap
hash tersebut tanpa menampilkannya. Log server juga menyebut alasannya (username atau password tidak cocok).
Setiap kali `.env` diubah, restart `uvicorn`.

### Nama simbol broker

Banyak broker memberi akhiran pada simbol, misalnya `XAUUSD.m` atau `BTCUSD#`.
Cek di Market Watch MT5, lalu atur di `.env`:

```
SYMBOL_SUFFIX=.m
SYMBOL_MAP={"XAUUSD": "GOLD"}
```

`SYMBOL_MAP` menimpa `SYMBOL_SUFFIX` untuk simbol tertentu.

## Endpoint

| Endpoint | Fungsi |
|---|---|
| `GET /api/health` | Status koneksi dan info akun (saldo, equity, leverage) |
| `GET /api/symbols` | 7 pair beserta nama simbolnya di broker |
| `GET /api/ticks` | Harga bid/ask terkini ke-7 pair |
| `GET /api/tick/{symbol}` | Harga bid/ask satu pair |
| `GET /api/candles/{symbol}?timeframe=H1&count=300` | Candle satu timeframe (maks 1000) |
| `GET /api/mtf/{symbol}?count=300` | Candle H4, H1, M15 sekaligus untuk analisis |
| `GET /api/analysis` | Ringkasan sinyal ke-7 pair, urut dari Confidence Score tertinggi |
| `GET /api/analysis/{symbol}` | Sinyal lengkap: Entry, SL, TP1, TP2, Confidence Score, dan alasan tiap skor |
| `GET /api/news?hours=24` | Jadwal berita high impact dan pair yang sedang diblokir |
| `GET /api/backtest/{symbol}?days=30` | Uji strategi di data historis (maks 60 hari) |
| `POST /api/execute/{symbol}` | One-Click Trade: `{"expected_signal": "BUY", "volume": 0.01, "take_profit": "tp2"}` |
| `GET /api/positions` | Posisi terbuka di akun |
| `POST /api/positions/{ticket}/close` | Tutup posisi |
| `GET /api/orders/log` | Riwayat order dari dashboard |

## Cara kerja analisis

| Faktor | Timeframe | Bobot |
|---|---|---|
| Tren EMA 50/200 (harga > EMA50 > EMA200 untuk bullish) | H4 | 20 |
| Tren EMA 50/200 | H1 | 15 |
| Harga di golden zone Fibonacci (0.5 sampai 0.65, sekitar 0.618) | H1 | 15 (7.5 jika di 0.382 sampai 0.786) |
| Dekat Support (untuk BUY) / Resistance (untuk SELL) | H4 + H1 | 10 |
| Di area Order Block searah tren | H4 + H1 | 10 |
| MACD cross / histogram menguat searah tren | M15 | 15 |
| RSI 50 sampai 70 (BUY) atau 30 sampai 50 (SELL) | M15 | 15 |

- **Arah**: diambil dari tren H4. Jika H4 netral, dipakai H1. Jika H4 dan H1 berlawanan, tidak ada sinyal.
- **Sinyal BUY/SELL** keluar jika MACD dan RSI M15 sama-sama mendukung dan skor minimal 60.
- **SL** = 1.5 x ATR(14) M15 dari harga entry (minimal 3x spread). **TP1** = 1.5R, **TP2** = 2R.
- **Berita**: jika ada berita high impact untuk mata uang pair itu dalam ±30 menit, sinyal menjadi
  **WAIT & SEE** dan skor dikurangi 40. Jika kalender gagal diambil, skor dikurangi 10 dan muncul peringatan.
- **auto_trade_eligible** bernilai true jika sinyal BUY/SELL dengan skor di atas 80 (dipakai di langkah 4).

### Sumber berita

Myfxbook tidak punya API resmi, jadi aplikasi membaca RSS kalender mereka. Jika gagal, aplikasi
otomatis memakai kalender ForexFactory sebagai cadangan. Atur urutannya di `.env` dengan `NEWS_SOURCES`.

## Tes

```bash
cd backend
pytest
```

Tes memakai data simulasi dan modul MT5 palsu, jadi bisa dijalankan di OS apa pun.

## Auto-Trigger

Saklar **Auto-Trigger** ada di pojok kanan atas dashboard. Setelah dinyalakan (dengan konfirmasi), sistem
mengecek semua pair setiap `AUTO_INTERVAL_SECONDS` dan membuka posisi **tanpa konfirmasi** jika:

- Sinyal BUY/SELL dengan Confidence Score **di atas** `AUTO_MIN_CONFIDENCE` (default 80).
- Tidak ada berita high impact ±30 menit (WAIT & SEE).
- Belum ada posisi di pair itu, dan total posisi dari dashboard kurang dari `AUTO_MAX_OPEN_POSITIONS`.
- Sudah lewat `AUTO_COOLDOWN_MINUTES` sejak auto-trade terakhir di pair itu.
- Spread tidak lebih dari `AUTO_MAX_SPREAD_RATIO` x jarak SL.

Pengaman tambahan:

- Jumlah auto-trade per hari **tidak dibatasi**.
- **Selalu OFF saat aplikasi baru dijalankan.** Harus dinyalakan manual setiap kali.
- **Kill switch**: jika equity turun `AUTO_MAX_DAILY_LOSS_PERCENT` dari equity awal hari, Auto-Trigger mati sendiri.
- **Akun real ditolak** kecuali `ALLOW_AUTO_ON_REAL_ACCOUNT=true`. Uji minimal beberapa minggu di akun demo dulu.
- Auto-trade memakai lot `AUTO_LOT` (tetap dibatasi `MAX_LOT`) dan target TP2 (1:2).
- Panel Auto-Trigger menampilkan alasan keputusan per pair, dan setiap order bertanda `[AUTO]` di log.
- Auto-Trigger berjalan di dalam backend, jadi PC/VPS dan MT5 harus tetap menyala. Untuk 24 jam, pakai VPS Windows.

| Endpoint | Fungsi |
|---|---|
| `GET /api/auto` | Status, aturan, keputusan terakhir per pair, aktivitas |
| `POST /api/auto` | Nyalakan/matikan: `{"enabled": true}` |

## Lisensi pihak ketiga

Grafik memakai [TradingView Lightweight Charts](https://github.com/tradingview/lightweight-charts) (Apache 2.0),
disertakan di `frontend/vendor/` agar dashboard tetap jalan tanpa internet.

## Keamanan

- File `.env` berisi password akun dan **tidak boleh di-commit** (sudah ada di `.gitignore`).
- Selalu uji di akun demo sebelum memakai akun real.
