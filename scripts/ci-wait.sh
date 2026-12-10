#!/usr/bin/env bash
# Ожидание готовности всех сервисов стека.
set -euo pipefail
cd "$(dirname "$0")/.."

wait_for() {
  local name="$1" url="$2" mode="${3:-200}" i
  for i in $(seq 1 120); do
    local code
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$url" || true)"
    if [ "$mode" = "any" ] && [ "$code" != "000" ]; then
      echo "ok  $name ($code)"; return 0
    fi
    if [ "$code" = "$mode" ]; then
      echo "ok  $name ($code)"; return 0
    fi
    sleep 2
  done
  echo "FAIL $name ($url -> $code)"; return 1
}

wait_for "lampac"        "http://127.0.0.1:9118/"              200
wait_for "hls-transcode" "http://127.0.0.1:8090/health"        200
wait_for "jackett"       "http://127.0.0.1:9117/UI/Dashboard"  200 any
wait_for "localfilms"    "http://127.0.0.1:8099/localfilms/health" 200

docker inspect -f 'lampac health={{.State.Health.Status}}' lampac 2>/dev/null || true
