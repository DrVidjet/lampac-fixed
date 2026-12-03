#!/usr/bin/env python3
"""Настройка qBittorrent для опциональной локальной медиатеки.

- ждёт WebUI;
- если в password-file есть рабочий пароль — использует его;
- иначе берёт временный пароль из `docker logs <container>` и задаёт свой;
- выставляет адрес/пути/очередь и создаёт категории films/serials.

Запускается install.sh, но можно и руками:
  python3 scripts/qbt-bootstrap.py --url http://127.0.0.1:8081 \
      --container lampac-fixed-qbittorrent \
      --password-file data/localfilms/qbt.pass --bind 0.0.0.0
"""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def request(base, path, data=None, cookie=None, timeout=20):
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
    headers = {"Referer": base, "Origin": base}
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(
        base + path, data=body, headers=headers,
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        sid = (resp.getheader("Set-Cookie") or "").split(";")[0]
        return resp.read(), (sid or cookie)


def login(base, password):
    try:
        _, cookie = request(base, "/api/v2/auth/login",
                            {"username": "admin", "password": password})
        return cookie if cookie and "=" in cookie else None
    except urllib.error.HTTPError:
        return None
    except Exception:
        return None


def wait_webui(base, seconds=120):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            request(base, "/api/v2/app/version", timeout=3)
            return True
        except urllib.error.HTTPError as e:
            # 401/403 = WebUI уже отвечает, просто просит авторизацию
            if e.code in (401, 403):
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def temp_password(container):
    if not container:
        return None
    try:
        out = subprocess.run(
            ["docker", "logs", "--tail", "300", container],
            capture_output=True, text=True, timeout=20,
        )
    except Exception:
        return None
    matches = re.findall(
        r"temporary password is provided for this session:\s*(\S+)",
        out.stdout + out.stderr,
    )
    return matches[-1] if matches else None


def docker_restart(container):
    if not container:
        return False
    try:
        subprocess.run(["docker", "restart", container], check=True,
                       stdout=subprocess.DEVNULL, timeout=120)
        return True
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("QBIT_URL", "http://127.0.0.1:8081"))
    ap.add_argument("--container", default=os.environ.get("QBIT_CONTAINER", ""))
    ap.add_argument("--password-file", default=os.environ.get(
        "QBIT_PASS_FILE", "data/localfilms/qbt.pass"))
    ap.add_argument("--bind", default=os.environ.get("QBIT_WEBUI_BIND", "0.0.0.0"))
    ap.add_argument("--save-path", default="/mnt/media/downloads")
    ap.add_argument("--temp-path", default="/mnt/media/downloads/incomplete")
    args = ap.parse_args()

    base = args.url.rstrip("/")
    if not wait_webui(base):
        print("qBittorrent WebUI не отвечает:", base, file=sys.stderr)
        return 1

    password = None
    if os.path.exists(args.password_file):
        password = open(args.password_file, encoding="utf-8").read().strip() or None
    if not password:
        password = os.environ.get("QBIT_PASS") or None

    cookie = login(base, password) if password else None
    if not cookie:
        tmp = temp_password(args.container)
        if not tmp:
            print("Не удалось войти в qBittorrent: нет рабочего пароля и временный "
                  "пароль не найден в docker logs", file=sys.stderr)
            return 1
        cookie = login(base, tmp)
        if not cookie:
            print("Временный пароль не подошёл", file=sys.stderr)
            return 1
        password = os.environ.get("QBIT_PASS") or secrets.token_urlsafe(18)
        request(base, "/api/v2/app/setPreferences",
                {"json": json.dumps({"web_ui_password": password})}, cookie)

    prefs = json.loads(request(base, "/api/v2/app/preferences", cookie=cookie)[0])

    desired = "*" if args.bind in ("", "*", "0.0.0.0") else args.bind
    changes = {
        "save_path": args.save_path,
        "temp_path": args.temp_path,
        "temp_path_enabled": True,
        "queueing_enabled": False,
    }
    restart = False
    if desired and prefs.get("web_ui_address") != desired:
        changes["web_ui_address"] = desired
        restart = True

    request(base, "/api/v2/app/setPreferences",
            {"json": json.dumps(changes)}, cookie)

    if restart and docker_restart(args.container):
        if not wait_webui(base):
            print("WebUI не поднялся после рестарта", file=sys.stderr)
            return 1
        cookie = login(base, password)
        if not cookie:
            print("После рестарта не удалось войти", file=sys.stderr)
            return 1

    for category, path in (("films", "/mnt/media/films"),
                           ("serials", "/mnt/media/serials")):
        try:
            request(base, "/api/v2/torrents/createCategory",
                    {"category": category, "savePath": path}, cookie)
        except urllib.error.HTTPError:
            pass

    os.makedirs(os.path.dirname(os.path.abspath(args.password_file)), exist_ok=True)
    with open(args.password_file, "w", encoding="utf-8") as f:
        f.write(password)
    os.chmod(args.password_file, 0o600)

    print("qBittorrent настроен:", base, "admin / пароль в", args.password_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
