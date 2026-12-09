# Image MT5 (Wine + MetaTrader 5 + layar KasmVNC) dengan Wine yang lebih baru.
#
# gmag11/metatrader5_vnc:2.3 memakai Wine 10.0. MT5 versi terbaru menolak jalan di Wine itu
# ("A debugger has been found running in your system"). Laporan pengguna: hilang di Wine 11.x
# yang lebih baru (https://www.mql5.com/en/forum/503128). Image ini hanya mengganti Wine;
# skrip start tetap deploy/mt5-start.sh (dipasang lewat docker-compose).
FROM gmag11/metatrader5_vnc:2.3

# devel = rilis pengembangan terbaru WineHQ (11.x); bisa diganti "stable" atau "staging" saat build
ARG WINE_BRANCH=devel

RUN set -eux; \
    mkdir -pm755 /etc/apt/keyrings; \
    wget -qO /etc/apt/keyrings/winehq-archive.key https://dl.winehq.org/wine-builds/winehq.key; \
    dpkg --add-architecture i386; \
    apt-get update; \
    apt-get purge -y winehq-stable wine-stable wine-stable-amd64 wine-stable-i386:i386; \
    # Repo i386 WineHQ kadang tertinggal satu versi dari amd64 (mis. 11.11 amd64, 11.10 i386).
    # Pakai versi terbaru yang tersedia untuk i386, dan pasang semua paket dengan versi itu.
    WINE_VER="$(apt-cache policy "wine-${WINE_BRANCH}-i386:i386" | awk '/Candidate:/ {print $2}')"; \
    echo "Memasang Wine ${WINE_BRANCH} ${WINE_VER}"; \
    apt-get install -y --install-recommends \
        "winehq-${WINE_BRANCH}=${WINE_VER}" "wine-${WINE_BRANCH}=${WINE_VER}" \
        "wine-${WINE_BRANCH}-amd64=${WINE_VER}" "wine-${WINE_BRANCH}-i386:i386=${WINE_VER}"; \
    wine --version; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/* /etc/apt/keyrings/winehq-archive.key
