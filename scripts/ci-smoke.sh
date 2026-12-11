#!/usr/bin/env bash
# Smoke-матрица стека: каждый сервис отдельно + связность и транскод.
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p artifacts

UID_="$(python3 -c 'import json;print(json.load(open("init.conf"))["accsdb"]["users"][0]["id"])')"
BASE="http://127.0.0.1:9118"
HLS="http://127.0.0.1:8090"
FAIL=0
ROWS=()

row() { ROWS+=("$1|${2//|//}|$3|$4"); }

# check <name> <expected> <method> <url> [data]
check() {
  local name="$1" exp="$2" method="$3" url="$4" data="${5:-}"
  local code
  if [ -n "$data" ]; then
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -X "$method" -H 'Content-Type: application/json' -d "$data" "$url")"
  else
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -X "$method" "$url")"
  fi
  local ok=0 e
  IFS="|" read -ra EXPS <<<"$exp"
  for e in "${EXPS[@]}"; do [ "$code" = "$e" ] && ok=1; done
  if [ "$ok" -eq 1 ]; then
    row "$name" "$exp" "$code" "ok"
  else
    row "$name" "$exp" "$code" "FAIL"; FAIL=1
  fi
}

# check_in <name> <container> <cmd...>
check_in() {
  local name="$1" c="$2"; shift 2
  if docker exec "$c" "$@" >/dev/null 2>&1; then
    row "$name" "0" "0" "ok"
  else
    row "$name" "0" "err" "FAIL"; FAIL=1
  fi
}

echo "== services =="
check "lampac /"                   200 GET  "$BASE/"
check "watchtogether.js"           200 GET  "$BASE/watchtogether.js"
check "tracks.js"                  200 GET  "$BASE/tracks.js"
check "hlsx.js (wwwroot)"          200 GET  "$BASE/hlsx.js"
check "gts-on.js (wwwroot)"        200 GET  "$BASE/gts-on.js"
check "watch_together UI"          200 GET  "$BASE/watch_together/"
check "hls-transcode /health"      200 GET  "$HLS/health"
check "jackett UI"                 200|301|302 GET  "http://127.0.0.1:9117/UI/Dashboard"
check "localfilms /health"         200 GET  "http://127.0.0.1:8099/localfilms/health"

echo "== auth / api =="
check "ts list without uid"        401 POST "$BASE/ts/torrents" '{"action":"list"}'
check "ts list with uid"           200 POST "$BASE/ts/torrents?uid=$UID_" '{"action":"list"}'
check "ts settings"                200 POST "$BASE/ts/settings?uid=$UID_" '{"action":"get"}'

echo "== interop =="
check_in "hls-transcode -> lampac" hls-transcode wget -q -O /dev/null http://127.0.0.1:9118/
check_in "localfilms -> lampac"    lampac-fixed-localfilms wget -q -O /dev/null http://127.0.0.1:9118/

echo "== transcode AVI -> HLS =="
FFMPEG="ffmpeg"
command -v ffmpeg >/dev/null 2>&1 || FFMPEG="docker exec hls-transcode ffmpeg"
$FFMPEG -hide_banner -loglevel error -y -f lavfi -i testsrc=size=320x240:rate=10 \
  -f lavfi -i sine=frequency=440 -t 10 -c:v mpeg4 -c:a libmp3lame -b:a 96k /tmp/ci-test.avi

python3 -m http.server 8123 --bind 0.0.0.0 --directory /tmp >/tmp/ci-http.log 2>&1 &
SRV=$!
sleep 1
TEST_IP="$(hostname -I | awk '{print $1}')"
B64="$(python3 -c 'import base64,sys;print(base64.b64encode(("http://%s:8123/ci-test.avi" % sys.argv[1]).encode()).decode())' "$TEST_IP")"
LOC="$(curl -s -D - -o /dev/null --max-time 15 "$HLS/play?url=$B64" | awk 'tolower($1)=="location:"{print $2}' | tr -d '\r')"
if [ -n "$LOC" ] && [ "${LOC#/}" != "$LOC" ]; then
  row "play redirect" "302 + /hls/" "ok" "ok"
else
  row "play redirect" "302 + /hls/" "${LOC:-none}" "FAIL"; FAIL=1
fi

code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 180 "$HLS$LOC")"
if [ "$code" = "200" ]; then row "transcoded m3u8" "200" "$code" "ok"; else row "transcoded m3u8" "200" "$code" "FAIL"; FAIL=1; fi

SEG="${LOC%index.m3u8}seg_00000.ts"
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 60 "$HLS$SEG")"
if [ "$code" = "200" ]; then row "transcoded segment" "200" "$code" "ok"; else row "transcoded segment" "200" "$code" "FAIL"; FAIL=1; fi

kill "$SRV" 2>/dev/null || true

echo
{
  echo "| Проверка | Ожидалось | Получено | Итог |"
  echo "|---|---|---|---|"
  for r in "${ROWS[@]}"; do
    IFS='|' read -r n e g s <<<"$r"
    echo "| $n | $e | $g | $s |"
  done
} | tee artifacts/smoke.md

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  { echo "## Smoke: стек lampac-fixed"; echo; cat artifacts/smoke.md; } >>"$GITHUB_STEP_SUMMARY"
fi

if [ "$FAIL" -ne 0 ]; then
  echo "SMOKE FAILED"
  exit 1
fi
echo "SMOKE OK"
