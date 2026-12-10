# Produksi di VPS: langkah demi langkah

Panduan ini untuk VPS Ubuntu **24.04 / 26.04 x86_64** yang baru dibeli dan masih login sebagai `root`.
Hasil akhirnya:

- VPS aman: login root dan password SSH dimatikan, firewall hanya membuka SSH, fail2ban, update keamanan otomatis, swap.
- Dashboard + MT5 (Wine) jalan 24 jam di Docker, dan otomatis diperbarui setiap ada push ke `main`.
- Dashboard dan layar MT5 **tidak terbuka ke internet**. Anda membukanya dari laptop lewat SSH tunnel.

Ganti `IP_VPS` di semua perintah dengan IP VPS Anda. Perintah dengan judul **Laptop** diketik di
PowerShell/Terminal laptop, **VPS (root)** dan **VPS (deploy)** di jendela SSH ke VPS.

> Jangan pernah menempel password, API key, atau private key ke chat. Semuanya diketik langsung di
> terminal VPS atau di halaman GitHub Secrets.

Yang perlu disiapkan: nomor login + password + nama server **akun demo** MT5, API key Anthropic
(opsional), dan akses **Settings** di repo GitHub `mhammdalwii/ai-trading` (untuk mengisi Secrets).

---

## Langkah 1. Buat kunci SSH di laptop (sekali saja)

**Laptop** (Windows PowerShell, Mac, atau Linux sama):

```powershell
ssh-keygen -t ed25519
```

Tekan Enter untuk lokasi default. Isi passphrase (disarankan) atau Enter untuk kosong. Lalu tampilkan
**public key** (aman dibagikan, ini bukan rahasia):

```powershell
# Windows PowerShell
type $env:USERPROFILE\.ssh\id_ed25519.pub
# Mac / Linux
cat ~/.ssh/id_ed25519.pub
```

Biarkan jendela ini terbuka. Baris yang diawali `ssh-ed25519 ...` akan ditempel di Langkah 2.

## Langkah 2. Siapkan VPS (sebagai root)

**VPS (root)**:

```bash
ssh root@IP_VPS
curl -fsSLO https://raw.githubusercontent.com/mhammdalwii/ai-trading/main/deploy/bootstrap-vps.sh
bash bootstrap-vps.sh
```

Skrip ini (sekitar 3 sampai 5 menit) akan:

1. Update sistem, pasang firewall `ufw` (hanya SSH), `fail2ban`, dan update keamanan otomatis.
2. Membuat swap 4 GB.
3. Memasang Docker + docker compose, dengan batas ukuran log.
4. Membuat user `deploy` (bukan root). Anda diminta **membuat password** untuk user ini. Password ini
   hanya untuk perintah `sudo`, tidak untuk login SSH. Ketikan tidak terlihat, itu normal.
5. Meminta **public key** laptop: tempel baris `ssh-ed25519 ...` dari Langkah 1 lalu Enter.
6. Menyiapkan folder `/home/deploy/ai-trading`.

## Langkah 3. Tes login user deploy, lalu kunci SSH

**Jangan tutup jendela root.** Buka jendela terminal **baru** di laptop:

```bash
ssh -o PasswordAuthentication=no deploy@IP_VPS
sudo -v          # masukkan password user deploy dari Langkah 2
```

`-o PasswordAuthentication=no` memastikan yang dites benar-benar **kunci SSH**. Tanpa itu, jika kunci
laptop belum terpasang, SSH diam-diam meminta password user deploy, login tetap berhasil, dan Anda
baru terkunci di luar setelah `--kunci-ssh`. Jika muncul `Permission denied (publickey)`, ikuti
[Menambah kunci laptop](#menambah-kunci-laptop-atau-pemulihan-permission-denied-publickey) dulu.

Jika keduanya berhasil, kembali ke **jendela root** dan jalankan:

```bash
bash bootstrap-vps.sh --kunci-ssh
```

Ketik `ya`. Sekarang login root dan login dengan password lewat SSH dimatikan. Tes sekali lagi di
jendela baru: `ssh deploy@IP_VPS`. Jika berhasil, jendela root boleh ditutup. Mulai sekarang selalu
login sebagai `deploy`.

> Jika terkunci: lihat [Menambah kunci laptop](#menambah-kunci-laptop-atau-pemulihan-permission-denied-publickey).

## Langkah 4. Isi file `.env` (password akun hanya di sini)

**VPS (deploy)**:

```bash
cd ~/ai-trading
bash deploy/setup-env.sh
```

Skrip bertanya satu per satu: login/server/password MT5 **demo**, username + password layar MT5
(VNC), username + password dashboard, dan `ANTHROPIC_API_KEY` (boleh dikosongkan). Password tidak
terlihat saat diketik. Skrip otomatis membuat hash password dashboard, `SESSION_SECRET`, dan mengisi
`DATA_SOURCE=mt5`, `MT5_BRIDGE_HOST=mt5`, `COMPOSE_PROFILES=mt5`, `APP_BIND=127.0.0.1`.

Ingat username dan password layar MT5 serta dashboard. Untuk mengubah nilai nanti, jalankan skrip
yang sama lagi (Enter = nilai lama dipertahankan). Pengaturan lain (lot, Auto-Trigger, dll.) bisa
diubah dengan `nano .env`, lalu `docker compose up -d`.

## Langkah 5. Kunci deploy untuk GitHub Actions

**VPS (deploy)**:

```bash
cd ~/ai-trading
bash deploy/make-deploy-key.sh
```

Skrip menampilkan 4 nilai. Buka GitHub repo `mhammdalwii/ai-trading` >
**Settings > Secrets and variables > Actions > New repository secret**, lalu buat:

| Secret | Isi |
|---|---|
| `VPS_SSH_KEY` | Blok private key (dari `-----BEGIN` sampai `END ... KEY-----`) |
| `VPS_KNOWN_HOSTS` | Baris-baris known hosts dari skrip |
| `VPS_HOST` | IP VPS |
| `VPS_USER` | `deploy` |

Private key langsung dihapus dari VPS setelah ditampilkan. Jika terlewat, jalankan skripnya lagi.
Kunci ini dibatasi (`restrict`): hanya untuk menjalankan deploy, tidak bisa membuat tunnel.

## Langkah 6. Deploy pertama

Di GitHub: tab **Actions > CI/CD > Run workflow** (branch `main`) > **Run workflow**.
Tunggu tiga job hijau: **Tes**, **Build image**, **Deploy ke VPS** (sekitar 5 menit).

Container `mt5` pertama kali memasang Wine + MT5 + Python, **sekitar 5 sampai 15 menit**. Pantau di
**VPS (deploy)**:

```bash
cd ~/ai-trading
docker compose ps
docker compose logs -f mt5        # Ctrl+C untuk keluar dari log
```

Siap jika log menampilkan `[mt5-start] Siap: server RPyC MT5 mendengarkan di port 8001.`
Skrip start MT5 di container (`deploy/mt5-start.sh`) juga membuka ulang MT5 dan server RPyC otomatis
jika tertutup atau crash.

## Langkah 7. Buka dashboard dan layar MT5 lewat SSH tunnel

**Laptop** (biarkan jendela ini terbuka selama memakai dashboard):

```bash
ssh -N -L 8000:localhost:8000 -L 3000:localhost:3000 deploy@IP_VPS
```

Jendela terlihat diam, itu normal. Sekarang di browser laptop:

1. **http://localhost:3000**: layar MT5. Login dengan username/password layar MT5 dari Langkah 4.
2. Di MT5: **File > Login to Trade Account**, pilih server broker, login akun **demo**.
3. Klik **Algo Trading** di toolbar sampai hijau, lalu **Tools > Options > Expert Advisors** >
   centang **Allow algorithmic trading**.
4. Lihat **Market Watch**. Jika simbol punya akhiran (misalnya `XAUUSD.m`), isi `SYMBOL_SUFFIX` di
   `.env` (`nano ~/ai-trading/.env`), lalu `docker compose up -d`.

Pengaturan MT5 tersimpan di volume Docker, jadi tidak hilang saat deploy berikutnya.

## Langkah 8. Verifikasi

**VPS (deploy)**:

```bash
curl -s http://127.0.0.1:8000/healthz; echo     # harus menjawab, berarti dashboard hidup
docker compose ps                                # app = healthy, mt5 = Up
```

Lalu dari browser laptop (tunnel Langkah 7 masih terbuka): **http://localhost:8000** > login >
buka **http://localhost:8000/api/health**. Yang benar: `data_source` = `mt5-bridge` dan `connected` = `true`.

Lalu di dashboard: harga 7 pair bergerak, panel berita terisi, panel Penjelasan AI menjawab (jika
API key diisi). Coba satu order **0.01 lot di akun demo** dengan One-Click Execute, lalu cek di MT5.
Biarkan Auto-Trigger OFF sampai beberapa minggu uji demo.

---

## Pemakaian sehari-hari

```bash
ssh deploy@IP_VPS
cd ~/ai-trading
docker compose ps                    # status container
docker compose logs --tail 100 app   # log dashboard
docker compose restart app           # restart dashboard (Auto-Trigger kembali OFF)
bash deploy/setup-env.sh             # ubah password/akun
sudo apt update && sudo apt upgrade  # update manual (update keamanan sudah otomatis)
```

Update aplikasi: cukup merge/push ke `main`, GitHub Actions men-deploy sendiri.
Rollback ke versi lama: `APP_IMAGE=ghcr.io/mhammdalwii/ai-trading:<sha-commit> bash deploy/remote-deploy.sh`.

Jika kernel diperbarui, VPS kadang minta restart (`cat /var/run/reboot-required`). Restart di luar
jam trading dengan `sudo reboot`; semua container otomatis jalan lagi.

## Menambah kunci laptop (atau pemulihan "Permission denied (publickey)")

Dipakai jika kunci laptop gagal ditempel di Langkah 2 (misalnya terbelah jadi dua baris saat disalin
dari Command Prompt), saat ganti laptop, atau jika `ssh deploy@IP_VPS` menjawab
`Permission denied (publickey)`.

**1. Konsol web penyedia VPS** (misalnya Hostinger: hPanel > VPS > Kelola > **Browser terminal**).
Login sebagai `root` dengan password root (bisa direset dari panel penyedia). Konsol ini tidak
terpengaruh oleh pengaturan SSH.

```bash
# cek kunci yang terpasang: kolom kedua harus 68 untuk ssh-ed25519 utuh
awk '{print $1, length($2), $NF}' /home/deploy/.ssh/authorized_keys
fail2ban-client unban --all            # lepas blokir IP Anda jika sudah banyak gagal
# sementara izinkan login password untuk user deploy
sed -i 's/^PasswordAuthentication no/PasswordAuthentication yes/' /etc/ssh/sshd_config.d/00-ai-trading.conf
systemctl restart ssh
```

**2. Laptop** (Command Prompt). Kunci dikirim langsung lewat SSH, tanpa salin-tempel:

```bat
type %USERPROFILE%\.ssh\id_ed25519.pub | ssh deploy@IP_VPS "cat >> ~/.ssh/authorized_keys"
```

Masukkan password user deploy. Lalu tes kunci (harus masuk **tanpa** ditanya password):

```bat
ssh -o PasswordAuthentication=no deploy@IP_VPS
```

**3. Konsol web lagi**, setelah tes berhasil, matikan lagi login password:

```bash
sed -i 's/^PasswordAuthentication yes/PasswordAuthentication no/' /etc/ssh/sshd_config.d/00-ai-trading.conf
systemctl restart ssh
```

## Pakai domain + HTTPS (tanpa SSH tunnel)

Dengan domain, dashboard bisa dibuka dari laptop atau HP di `https://domain-anda` tanpa SSH tunnel.
Sertifikat HTTPS dibuat dan diperpanjang otomatis oleh Caddy (Let's Encrypt). Login dashboard tetap
wajib, dan setelah 5 kali salah password dari satu IP, IP itu dikunci 15 menit.
**Layar MT5 (port 3000) tetap tidak dibuka ke internet**: untuk membukanya, tetap pakai tunnel
`ssh -N -L 3000:localhost:3000 deploy@IP_VPS`.

1. **Di panel penyedia domain** (tempat membeli domain), buka pengaturan DNS dan buat record:

   | Type | Name / Host | Value / Points to | TTL |
   |---|---|---|---|
   | `A` | `@` (domain utama) atau `trading` (subdomain) | `IP_VPS` | default |

   Hapus record `A`/`AAAA` lain dengan nama yang sama jika ada. Tunggu 5 sampai 30 menit, lalu cek dari
   **Laptop**: `nslookup domain-anda` harus menampilkan `IP_VPS`.

2. **VPS (deploy)**: buka port HTTP/HTTPS di firewall.

   ```bash
   sudo ufw allow 80/tcp && sudo ufw allow 443
   ```

3. **VPS (deploy)**: isi domain di `.env`.

   ```bash
   cd ~/ai-trading && bash deploy/setup-env.sh
   ```

   Tekan Enter di semua pertanyaan, kecuali **Domain dashboard**: isi `domain-anda` (tanpa `https://`).
   Skrip mengisi `DOMAIN`, `COMPOSE_PROFILES=mt5,https`, `SESSION_COOKIE_SECURE=true`, lalu menyalakan Caddy.

4. Tunggu 1 sampai 2 menit, lalu buka **https://domain-anda** di browser. Jika belum bisa:

   ```bash
   docker compose logs --tail 30 caddy
   ```

   Pesan seperti `no such host` / `NXDOMAIN` / `timeout during connect` berarti DNS belum mengarah ke
   VPS atau port 80/443 tertutup. Setelah DNS benar: `docker compose restart caddy`.

Mematikan domain: jalankan `bash deploy/setup-env.sh` dan isi `-` di pertanyaan domain, lalu
`docker compose stop caddy`.

## Opsional: buka dari HP tanpa SSH tunnel

SSH tunnel paling aman dan tidak butuh domain. Jika ingin membuka dari HP, ada dua pilihan, dan
keduanya butuh langkah tambahan (minta bantuan sebelum mengubah `APP_BIND`, karena Docker melewati
aturan `ufw`):

- **Tailscale** (VPN pribadi, gratis untuk satu orang): dashboard hanya bisa dibuka dari perangkat Anda.
- **Domain + HTTPS** (reverse proxy Caddy): lihat bagian [Pakai domain + HTTPS](#pakai-domain--https-tanpa-ssh-tunnel) di atas.
