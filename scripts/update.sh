#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
else
  COMPOSE=(docker-compose)
fi

PROFILE=()
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
[ "${LOCAL_LIBRARY:-no}" = "yes" ] && PROFILE=(--profile localfilms)

if [ "${#PROFILE[@]}" -gt 0 ]; then
  "${COMPOSE[@]}" "${PROFILE[@]}" pull
  "${COMPOSE[@]}" "${PROFILE[@]}" up -d
else
  "${COMPOSE[@]}" pull
  "${COMPOSE[@]}" up -d
fi
