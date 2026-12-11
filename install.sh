#!/usr/bin/env bash
#
# Turnkey bootstrap for the lampac-fixed stack.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/DrVidjet/lampac-fixed/main/install.sh | sudo bash
#
# Environment:
#   INSTALL_DIR=/opt/lampac-fixed   where files are installed
#   MEDIA_PATH=/mnt/media           host directory mounted as /mnt/media
#   TZ=Europe/Samara                container timezone
#
set -euo pipefail

REPO="${REPO:-DrVidjet/lampac-fixed}"
BRANCH="${BRANCH:-main}"
INSTALL_DIR="${INSTALL_DIR:-/opt/lampac-fixed}"
MEDIA_PATH="${MEDIA_PATH:-/mnt/media}"
TZ="${TZ:-Europe/Samara}"

# Optional local library: ask | yes | no (see README)
LOCAL_LIBRARY="${LOCAL_LIBRARY:-}"
QBIT_WEBUI_PORT="${QBIT_WEBUI_PORT:-8081}"
QBIT_WEBUI_BIND="${QBIT_WEBUI_BIND:-0.0.0.0}"
LF_PORT="${LF_PORT:-8099}"

log()  { printf '\033[1;32m[lampac-fixed]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[lampac-fixed]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[lampac-fixed]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root (sudo bash install.sh)"

# --- previous answers (re-run) ----------------------------------------------
if [ -f "$INSTALL_DIR/.env" ]; then
  _cli_local_library="${LOCAL_LIBRARY:-}"
  set -a
  # shellcheck disable=SC1090
  . "$INSTALL_DIR/.env"
  set +a
  [ -n "$_cli_local_library" ] && LOCAL_LIBRARY="$_cli_local_library"
fi
LOCAL_LIBRARY="${LOCAL_LIBRARY:-ask}"

# --- base dependencies -------------------------------------------------------
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq curl ca-certificates tar python3 openssl >/dev/null
fi
for bin in curl tar python3; do
  command -v "$bin" >/dev/null 2>&1 || die "missing dependency: $bin"
done

# --- docker ------------------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  log "Docker not found, installing via get.docker.com"
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  die "docker compose plugin not found"
fi

# --- download release tree ---------------------------------------------------
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
log "Downloading ${REPO}@${BRANCH}"
curl -fsSL "https://github.com/${REPO}/archive/refs/heads/${BRANCH}.tar.gz" \
  | tar -xz -C "$TMP" --strip-components=1

mkdir -p "$INSTALL_DIR"
for item in docker-compose.yml nginx plugins modules overrides scripts hls-transcode localfilms; do
  rm -rf "$INSTALL_DIR/$item"
  cp -a "$TMP/$item" "$INSTALL_DIR/$item"
done
[ -f "$TMP/README.md" ] && cp -a "$TMP/README.md" "$INSTALL_DIR/README.md"

# Keep an existing init.conf and secrets on re-run.
if [ ! -f "$INSTALL_DIR/init.conf" ]; then
  cp -a "$TMP/init.conf" "$INSTALL_DIR/init.conf"
  FIRST_INSTALL=1
else
  FIRST_INSTALL=0
fi

# --- secrets -----------------------------------------------------------------
rand_hex() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$1"
  else
    head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'
  fi
}

read -r TOKEN TSPASS < <(python3 - "$INSTALL_DIR/init.conf" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
users = c.get("accsdb", {}).get("users") or [{}]
print(users[0].get("id", ""), c.get("TorrServer", {}).get("defaultPasswd", ""))
PY
)

[ -n "${TOKEN:-}" ] && [ "$TOKEN" != "__TOKEN__" ] || TOKEN="$(rand_hex 16)"
[ -n "${TSPASS:-}" ] && [ "$TSPASS" != "__TORRSERVER_PASSWORD__" ] || TSPASS="$(rand_hex 8)"

python3 - "$INSTALL_DIR/init.conf" "$TOKEN" "$TSPASS" <<'PY'
import json, sys
p, token, tspass = sys.argv[1:4]
c = json.load(open(p, encoding="utf-8"))
for u in c.get("accsdb", {}).get("users", []):
    u["id"] = token
c.setdefault("TorrServer", {})["defaultPasswd"] = tspass
json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY

# --- sleep-resume plugin (общий для всех источников) --------------------------
python3 - "$INSTALL_DIR/init.conf" <<'PY'
import json, sys
p = sys.argv[1]
c = json.load(open(p, encoding="utf-8"))
plugins = c.setdefault("LampaWeb", {}).setdefault("customPlugins", [])
url = "{localhost}/resume.js"
if not any((x or {}).get("url") == url for x in plugins):
    plugins.append({"url": url, "status": 1,
                    "name": "Продолжение после сна", "author": "local"})
json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY

# --- directories and permissions --------------------------------------------
mkdir -p "$INSTALL_DIR"/data/{cache,database,ts,dlna,cloudflare,jackett}
mkdir -p "$MEDIA_PATH/torrents" "$MEDIA_PATH/hls-cache"
touch "$INSTALL_DIR/passwd"
chown -R 1000:1000 "$INSTALL_DIR/data"
chown 1000:1000 "$INSTALL_DIR/passwd"
chmod 600 "$INSTALL_DIR/passwd"
chown 1000:1000 "$MEDIA_PATH/torrents" 2>/dev/null || true

# --- ffprobe for the Tracks module (static build) ----------------------------
if [ ! -x "$INSTALL_DIR/data/ffprobe" ]; then
  case "$(uname -m)" in
    x86_64|amd64)
      log "Downloading static ffprobe (Tracks)"
      for url in \
        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz" \
        "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"; do
        curl -fsSL --retry 3 -o /tmp/ffprobe.tar.xz "$url" || continue
        tar -tJf /tmp/ffprobe.tar.xz >/dev/null 2>&1 || continue
        mkdir -p /tmp/ffprobe.x
        tar -xJf /tmp/ffprobe.tar.xz -C /tmp/ffprobe.x 2>/dev/null || true
        src="$(find /tmp/ffprobe.x -type f -name ffprobe | head -1)"
        [ -n "$src" ] && cp "$src" "$INSTALL_DIR/data/ffprobe" \
          && chmod 755 "$INSTALL_DIR/data/ffprobe"
        rm -rf /tmp/ffprobe.x /tmp/ffprobe.tar.xz
        [ -x "$INSTALL_DIR/data/ffprobe" ] && break
      done
      [ -x "$INSTALL_DIR/data/ffprobe" ] || warn "ffprobe download failed; Tracks will return empty"
      ;;
    *)
      warn "ffprobe not fetched for $(uname -m); Tracks will return empty"
      ;;
  esac
fi

# --- optional local library --------------------------------------------------
if [ "$LOCAL_LIBRARY" = "ask" ]; then
  if [ -r /dev/tty ]; then
    printf '\033[1;36m[lampac-fixed]\033[0m Установить локальную медиатеку (qBittorrent + кнопки «Скачать»/«Локально» в Lampa)? [y/N] '
    read -r _answer < /dev/tty || _answer=""
    case "${_answer:-n}" in
      [yY]*) LOCAL_LIBRARY=yes ;;
      *)     LOCAL_LIBRARY=no ;;
    esac
  else
    LOCAL_LIBRARY=no
  fi
fi

cat > "$INSTALL_DIR/.env" <<EOF
TZ=${TZ}
MEDIA_PATH=${MEDIA_PATH}
LOCAL_ORIGIN=${LOCAL_ORIGIN:-http://127.0.0.1:9118}
PUBLIC_HOSTS=${PUBLIC_HOSTS:-}
LOCAL_LIBRARY=${LOCAL_LIBRARY}
QBIT_WEBUI_PORT=${QBIT_WEBUI_PORT}
QBIT_WEBUI_BIND=${QBIT_WEBUI_BIND}
LF_PORT=${LF_PORT}
EOF

PROFILE=()
if [ "$LOCAL_LIBRARY" = "yes" ]; then
  log "Local library enabled (qBittorrent + localfilms)"
  mkdir -p "$MEDIA_PATH"/{films,serials,downloads/incomplete}
  mkdir -p "$INSTALL_DIR/data/qbittorrent" "$INSTALL_DIR/data/localfilms"
  python3 - "$INSTALL_DIR/init.conf" <<'PY'
import json, sys
p = sys.argv[1]
c = json.load(open(p, encoding="utf-8"))
plugins = c.setdefault("LampaWeb", {}).setdefault("customPlugins", [])
url = "{localhost}/localfilms-boot.js"
if not any((x or {}).get("url") == url for x in plugins):
    plugins.append({"url": url, "status": 1,
                    "name": "Локальная медиатека", "author": "local"})
json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
  PROFILE=(--profile localfilms)
else
  # Не рекламируем клиентам выключенную функцию: убираем запись плагина.
  python3 - "$INSTALL_DIR/init.conf" <<'PY'
import json, sys
p = sys.argv[1]
try:
    c = json.load(open(p, encoding="utf-8"))
except Exception:
    sys.exit(0)
plugins = c.get("LampaWeb", {}).get("customPlugins") or []
keep = [x for x in plugins
        if not str((x or {}).get("url", "")).endswith(("/localfilms-boot.js", "/localfilms.js"))]
if len(keep) != len(plugins):
    c["LampaWeb"]["customPlugins"] = keep
    json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
fi

# --- start -------------------------------------------------------------------
cd "$INSTALL_DIR"
log "Starting containers"
if [ "${#PROFILE[@]}" -gt 0 ]; then
  "${COMPOSE[@]}" "${PROFILE[@]}" up -d
else
  "${COMPOSE[@]}" up -d
fi

log "Waiting for lampac on 127.0.0.1:9118"
ready=0
for _ in $(seq 1 90); do
  code="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9118/ || true)"
  if [ "$code" != "000" ]; then ready=1; break; fi
  sleep 2
done
[ "$ready" -eq 1 ] || warn "lampac did not answer in time; check: docker logs lampac"

# --- TorrServer defaults -----------------------------------------------------
python3 - "$TOKEN" <<'PY' || warn "TorrServer tuning skipped (will retry on next start)"
import json, sys, time, urllib.parse, urllib.request
token = sys.argv[1]
url = "http://127.0.0.1:9118/ts/settings?token=" + urllib.parse.quote(token)

def call(payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)

cur = None
for _ in range(60):
    try:
        cur = call({"action": "get"})
        break
    except Exception:
        time.sleep(2)

if cur:
    cur.update({
        "UseDisk": False,
        "PreloadCache": 100,
        "CacheSize": 134217728,
        "TorrentsSavePath": "/mnt/media/torrents",
        "ReaderReadAHead": 95,
        "ConnectionsLimit": 25,
    })
    call({"action": "set", "sets": cur})
PY

# --- optional qBittorrent bootstrap -----------------------------------------
if [ "$LOCAL_LIBRARY" = "yes" ]; then
  log "Configuring qBittorrent"
  python3 "$INSTALL_DIR/scripts/qbt-bootstrap.py" \
    --url "http://127.0.0.1:${QBIT_WEBUI_PORT}" \
    --container lampac-fixed-qbittorrent \
    --password-file "$INSTALL_DIR/data/localfilms/qbt.pass" \
    --bind "$QBIT_WEBUI_BIND" \
    || warn "qBittorrent: автологин не удался, см. docker logs lampac-fixed-qbittorrent"
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -n "${IP:-}" ] || IP="127.0.0.1"

cat <<EOF

$(printf '\033[1;32m')Готово.$(printf '\033[0m')

Lampa web:            http://${IP}:9118
Каталог установки:    ${INSTALL_DIR}
accsdb токен:         ${TOKEN}
TorrServer пароль:    ${TSPASS}

Вход в Lampa: "Вход по паролю" -> токен выше.
TorrServer: логин = токен, пароль = TorrServer пароль (если вводите вручную).

Наружу — только reverse proxy (nginx/Caddy); 9118 и 9085 напрямую не публикуйте.
Смените токен/пароль в ${INSTALL_DIR}/init.conf, если нужно.
EOF

if [ "$LOCAL_LIBRARY" = "yes" ]; then
cat <<EOF

$(printf '\033[1;32m')Локальная медиатека.$(printf '\033[0m')

qBittorrent WebUI:    http://${IP}:${QBIT_WEBUI_PORT}  (логин admin, пароль в ${INSTALL_DIR}/data/localfilms/qbt.pass)
Фильмы/сериалы:       ${MEDIA_PATH}/films и ${MEDIA_PATH}/serials
Включить в Lampa:     Настройки -> Расширения -> «Локальная медиатека» -> перезапуск приложения
EOF
else
cat <<EOF

$(printf '\033[1;33m')Локальная медиатека не установлена.$(printf '\033[0m')
Включить: LOCAL_LIBRARY=yes bash install.sh (или ответить y при переустановке)
EOF
fi
