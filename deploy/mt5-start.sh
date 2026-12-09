#!/bin/bash
# Pengganti /Metatrader/start.sh di image gmag11/metatrader5_vnc (dipasang lewat docker-compose).
#
# Kenapa: start.sh bawaan menjalankan server lewat paket "mt5linux" di Python Linux. Versi terbaru
# mt5linux (1.1.x) memakai sintaks Python 3.12, sedangkan container memakai Python 3.11, sehingga
# server port 8001 gagal start (SyntaxError) dan dashboard tidak bisa bicara ke MT5.
# Dashboard hanya butuh server RPyC "classic" di Python Windows (Wine) yang bisa "import MetaTrader5",
# jadi skrip ini menjalankannya langsung tanpa mt5linux.
#
# Langkah: Mono -> MT5 -> Python Windows -> MetaTrader5 + rpyc 6 -> jalankan MT5 + server RPyC,
# dan menyalakan ulang keduanya otomatis jika tertutup/crash.

export WINEPREFIX=/config/.wine
export WINEDEBUG=-all
mt5file="$WINEPREFIX/drive_c/Program Files/MetaTrader 5/terminal64.exe"
port="${MT5_SERVER_PORT:-8001}"
mt5_lib_version="${MT5_LIB_VERSION:-5.0.36}"
mono_url="https://dl.winehq.org/wine/wine-mono/10.3.0/wine-mono-10.3.0-x86.msi"
python_url="https://www.python.org/ftp/python/3.9.13/python-3.9.13.exe"
mt5setup_url="https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe"

log() { echo "[mt5-start] $*"; }

if [ ! -e "$WINEPREFIX/drive_c/windows/mono" ]; then
  log "[1/6] Memasang Mono..."
  curl -fsSL -o "$WINEPREFIX/drive_c/mono.msi" "$mono_url"
  WINEDLLOVERRIDES=mscoree=d wine msiexec /i "$WINEPREFIX/drive_c/mono.msi" /qn
  rm -f "$WINEPREFIX/drive_c/mono.msi"
else
  log "[1/6] Mono sudah ada."
fi

if [ ! -e "$mt5file" ]; then
  log "[2/6] Mengunduh dan memasang MetaTrader 5..."
  wine reg add "HKEY_CURRENT_USER\\Software\\Wine" /v Version /t REG_SZ /d "win10" /f
  curl -fsSL -o "$WINEPREFIX/drive_c/mt5setup.exe" "$mt5setup_url"
  wine "$WINEPREFIX/drive_c/mt5setup.exe" /auto
  rm -f "$WINEPREFIX/drive_c/mt5setup.exe"
else
  log "[2/6] MetaTrader 5 sudah terpasang."
fi

if ! wine python --version >/dev/null 2>&1; then
  log "[3/6] Memasang Python Windows di Wine..."
  curl -fsSL -o /tmp/python-installer.exe "$python_url"
  wine /tmp/python-installer.exe /quiet InstallAllUsers=1 PrependPath=1
  rm -f /tmp/python-installer.exe
else
  log "[3/6] Python Windows sudah ada."
fi

# rpyc versi 6 harus sama dengan versi di container app (backend/requirements.txt: rpyc>=6,<7).
# numpy<2: library MetaTrader5 5.0.36 dikompilasi untuk numpy 1.x; dengan numpy 2 muncul
# "ImportError: numpy.core.multiarray failed to import".
wine_libs_ok() {
  wine python -c "import MetaTrader5, rpyc, sys; sys.exit(0 if rpyc.__version__.startswith('6.') else 1)" >/dev/null 2>&1
}
if wine_libs_ok; then
  log "[4/6] Library MetaTrader5 + rpyc 6 sudah ada."
else
  log "[4/6] Memasang library MetaTrader5 + numpy 1.x + rpyc 6 di Python Windows..."
  wine python -m pip install --no-cache-dir --upgrade pip
  wine python -m pip install --no-cache-dir "MetaTrader5==$mt5_lib_version" "numpy<2" "rpyc>=6,<7"
  if wine_libs_ok; then
    log "[4/6] Library terpasang dan bisa dimuat."
  else
    log "[4/6] GAGAL: library MetaTrader5 belum bisa dimuat. Detail:"
    wine python -c "import MetaTrader5" 2>&1 | tail -3
  fi
fi

# MT5 tetap menyala: dibuka ulang jika tertutup atau crash
(
  while true; do
    # [4] agar grep tidak menemukan dirinya sendiri
    if [ -e "$mt5file" ] && ! grep -qs 'terminal6[4]\.exe' /proc/[0-9]*/cmdline; then
      log "[5/6] Menjalankan MetaTrader 5..."
      wine "$mt5file" ${MT5_CMD_OPTIONS:-} >/dev/null 2>&1 &
    fi
    sleep 30
  done
) &

# Server RPyC classic di Python Windows. Hanya untuk jaringan internal Docker (port tidak dipublish).
(
  while true; do
    log "[6/6] Server RPyC MT5 jalan di port $port"
    wine python -c "
from rpyc.core import SlaveService
from rpyc.utils.server import ThreadedServer
ThreadedServer(SlaveService, hostname='0.0.0.0', port=$port, reuse_addr=True).start()
"
    log "Server RPyC berhenti (kode $?), dijalankan ulang dalam 10 detik..."
    sleep 10
  done
) &

sleep 20
if ss -tln 2>/dev/null | grep -q ":$port "; then
  log "Siap: server RPyC MT5 mendengarkan di port $port."
else
  log "Server RPyC belum terdengar di port $port; cek log ini lagi dalam 1 menit."
fi
