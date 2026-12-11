#!/usr/bin/env bash
# Подготовка окружения для CI: шаблон init.conf с секретами, каталоги, ffprobe.
set -euo pipefail
cd "$(dirname "$0")/.."

TOKEN="${TOKEN:-$(openssl rand -hex 16)}"
TSPASS="${TSPASS:-$(openssl rand -hex 8)}"

python3 - init.conf "$TOKEN" "$TSPASS" <<'PY'
import json, sys
p, token, tspass = sys.argv[1:4]
c = json.load(open(p, encoding="utf-8"))
for u in c.get("accsdb", {}).get("users", []):
    u["id"] = token
c.setdefault("TorrServer", {})["defaultPasswd"] = tspass
json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY

mkdir -p data/{cache,database,ts,dlna,cloudflare,jackett,qbittorrent,localfilms}
mkdir -p media/{torrents,hls-cache,films,serials,downloads/incomplete}
touch passwd

if [ ! -x data/ffprobe ]; then
  for url in \
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz" \
    "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"; do
    if curl -fsSL --retry 3 -o /tmp/ff.tar.xz "$url" && tar -tJf /tmp/ff.tar.xz >/dev/null 2>&1; then
      mkdir -p /tmp/ff.x
      tar -xJf /tmp/ff.tar.xz -C /tmp/ff.x
      cp "$(find /tmp/ff.x -type f -name ffprobe | head -1)" data/ffprobe
      chmod 755 data/ffprobe
      rm -rf /tmp/ff.x /tmp/ff.tar.xz
      break
    fi
  done
fi
test -x data/ffprobe || { echo "ffprobe download failed"; exit 1; }

sudo chown -R 1000:1000 data media 2>/dev/null || chown -R 1000:1000 data media
sudo chown 1000:1000 passwd 2>/dev/null || chown 1000:1000 passwd
sudo chmod 600 passwd 2>/dev/null || chmod 600 passwd

cat > .env <<EOF
TZ=Europe/Samara
MEDIA_PATH=$(pwd)/media
LOCAL_ORIGIN=http://127.0.0.1:9118
PUBLIC_HOSTS=
LOCAL_LIBRARY=yes
QBIT_WEBUI_PORT=8081
QBIT_WEBUI_BIND=127.0.0.1
LF_PORT=8099
EOF

echo "TOKEN=$TOKEN" > ci-secrets.env
echo "prepared: token=<hidden> ffprobe=$(test -x data/ffprobe && echo ok || echo missing)"
