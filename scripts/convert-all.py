#!/usr/bin/env python3
"""Пакетная конвертация звука (AC3/DTS -> AAC) для локальной медиатеки.

Проходит все видео в библиотеке и просит localfilms подготовить файл
(конвертация идёт на месте, без дублей). Полезно после первой установки
или если файлы добавлены вручную.

  python3 scripts/convert-all.py
  python3 scripts/convert-all.py --base http://127.0.0.1:8099 \
      --init /opt/lampac-fixed/init.conf --media /mnt/media
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

VIDEO = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm",
         ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8099")
    ap.add_argument("--init", default="init.conf")
    ap.add_argument("--media", default="/mnt/media")
    args = ap.parse_args()

    conf = json.load(open(args.init, encoding="utf-8-sig"))
    uid = conf["accsdb"]["users"][0]["id"]
    base = args.base.rstrip("/")

    files = []
    for sub in ("films", "serials"):
        root = os.path.join(args.media, sub)
        for dirpath, _dirs, names in os.walk(root):
            for name in names:
                if os.path.splitext(name)[1].lower() in VIDEO:
                    files.append(os.path.join(dirpath, name))
    files.sort()

    print("files:", len(files), flush=True)
    done = 0
    for idx, path in enumerate(files, 1):
        rel = os.path.relpath(path, args.media)
        print(f"[{idx}/{len(files)}] {rel}", flush=True)
        url = (base + "/localfilms/api/prepare?"
               + urllib.parse.urlencode({"p": rel, "uid": uid}))
        deadline = time.time() + 3600
        while True:
            try:
                with urllib.request.urlopen(url, timeout=600) as r:
                    data = json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    print("  gone (уже сконвертирован)", flush=True)
                    done += 1
                    break
                print("  http error:", e.code, flush=True)
                time.sleep(5)
                continue
            except Exception as e:
                print("  request error:", repr(e), flush=True)
                time.sleep(5)
                continue
            if data.get("ready"):
                print("  ready:", data.get("reason"), flush=True)
                done += 1
                break
            if data.get("reason") == "error":
                print("  ERROR:", data.get("error"), flush=True)
                break
            if time.time() > deadline:
                print("  timeout", flush=True)
                break
            time.sleep(3)

    print(f"done: {done}/{len(files)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
