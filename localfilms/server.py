#!/usr/bin/env python3
"""localfilms — qBittorrent-мост и локальная медиатека для Lampac/Lampa.

Слушает 0.0.0.0:8099, снаружи доступен только через nginx (/localfilms/).
Авторизация: ?uid=<accsdb id из init.conf> или заголовок X-Uid.
"""

import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.environ.get("MEDIA_ROOT", "/mnt/media")
ROOTS = {"film": os.path.join(BASE, "films"), "serial": os.path.join(BASE, "serials")}
SCAN_ROOTS = [ROOTS["film"], ROOTS["serial"]]
STATE_DIR = os.environ.get("LF_STATE_DIR", "/opt/docker/localfilms")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
LAMPAC_INIT = os.environ.get("LAMPAC_INIT", "/opt/docker/lampac/init.conf")
QBT = os.environ.get("QBT_URL", "http://127.0.0.1:8080").rstrip("/")
QBT_TAG = "localfilms"
PORT = int(os.environ.get("LF_PORT", "8099"))
QBT_PASS_FILE = os.environ.get("QBT_PASS_FILE", os.path.join(STATE_DIR, "qbt.pass"))
FFMPEG = os.environ.get("LF_FFMPEG", "/opt/docker/localfilms/bin/ffmpeg")
FFPROBE = os.environ.get("LF_FFPROBE", "/opt/docker/localfilms/bin/ffprobe")
SAFE_MP4_AUDIO = {"aac", "mp3"}   # можно копировать в MP4 без перекодирования
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
SAFE_VIDEO_COPY = {"h264", "av1"}
META_NAME = ".localfilms.json"

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv", ".flv"}
SUB_EXT = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx"}
ALLOWED_EXT = VIDEO_EXT | SUB_EXT

UP_STATES = {"uploading", "stalledUP", "queuedUP", "pausedUP", "stoppedUP", "forcedUP", "checkingUP"}

_lock = threading.Lock()
_state = {"pending": {}, "recent": {}}
_scan_cache = {"ts": 0, "films": [], "serials": []}

log_lock = threading.Lock()


def log(*a):
    with log_lock:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- auth / state

_token_cache = {"ts": 0, "token": None, "enabled": True}


def lampac_auth():
    now = time.time()
    if _token_cache["token"] and now - _token_cache["ts"] < 30:
        return _token_cache["token"], _token_cache["enabled"]
    token, enabled = None, True
    try:
        with open(LAMPAC_INIT, encoding="utf-8-sig") as f:
            conf = json.load(f)
        accs = conf.get("accsdb") or {}
        enabled = bool(accs.get("enable", False))
        users = accs.get("users") or []
        if users:
            token = users[0].get("id")
    except Exception as e:
        log("token read failed:", e)
    _token_cache.update(ts=now, token=token, enabled=enabled)
    return token, enabled


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _state["pending"] = data.get("pending", {}) or {}
            _state["recent"] = data.get("recent", {}) or {}
    except FileNotFoundError:
        pass
    except Exception as e:
        log("state load failed:", e)


def save_state():
    tmp = STATE_FILE + ".tmp"
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_state, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
        try:
            os.chmod(STATE_FILE, 0o600)
        except Exception:
            pass
    except Exception as e:
        log("state save failed:", e)


# ---------------------------------------------------------------- позиции просмотра

POS_FILE = os.path.join(STATE_DIR, "positions.json")
_positions = {}
_pos_lock = threading.Lock()


def load_positions():
    try:
        with open(POS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            with _pos_lock:
                _positions.update({k: v for k, v in data.items() if isinstance(v, dict)})
    except FileNotFoundError:
        pass
    except Exception as e:
        log("positions load failed:", e)


def save_positions():
    tmp = POS_FILE + ".tmp"
    with _pos_lock:
        snapshot = dict(_positions)
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False)
        os.replace(tmp, POS_FILE)
        try:
            os.chmod(POS_FILE, 0o600)
        except Exception:
            pass
    except Exception as e:
        log("positions save failed:", e)


def pos_for(rel):
    with _pos_lock:
        p = dict(_positions.get(rel) or {})
    try:
        return {"time": round(float(p.get("time") or 0), 1),
                "duration": round(float(p.get("duration") or 0), 1),
                "updated": int(p.get("updated") or 0)}
    except (TypeError, ValueError):
        return {"time": 0.0, "duration": 0.0, "updated": 0}


def set_pos(rel, t, duration):
    t = max(0.0, float(t or 0))
    duration = max(0.0, float(duration or 0))
    if duration > 0 and t > duration:
        t = duration
    with _pos_lock:
        if t < 5 and not (duration > 0 and duration - t < 5):
            _positions.pop(rel, None)  # почти с нуля — позицию не храним
        else:
            _positions[rel] = {"time": round(t, 1), "duration": round(duration, 1),
                               "updated": int(time.time())}
    save_positions()
    return pos_for(rel)


def with_positions(item, kind):
    if not item:
        return item
    out = dict(item)
    if kind == "film":
        out.update(pos_for(out.get("path") or ""))
    else:
        out["episodes"] = [dict(e, **pos_for(e.get("path") or ""))
                           for e in item.get("episodes") or []]
    return out


# ---------------------------------------------------------------- qBittorrent

_qbt = {"cookie": None}


def qbt_password():
    try:
        with open(QBT_PASS_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return os.environ.get("QBT_PASS", "")


def qbt(path, data=None, method=None, headers=None, timeout=40, _retry=True):
    url = QBT + path
    h = {"Referer": QBT, "Origin": QBT}
    body = None
    if isinstance(data, dict):
        body = urllib.parse.urlencode(data).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = data
    if headers:
        h.update(headers)
    if _qbt["cookie"]:
        h["Cookie"] = _qbt["cookie"]
    req = urllib.request.Request(url, data=body, headers=h,
                                 method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            sc = r.getheader("Set-Cookie") or ""
            if "=" in sc and not sc.startswith("="):
                _qbt["cookie"] = sc.split(";", 1)[0]
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            _qbt["cookie"] = None
            if _retry and not path.endswith("/auth/login") and qbt_login():
                return qbt(path, data, method, headers, timeout, _retry=False)
        raise


def qbt_login():
    password = qbt_password()
    if not password:
        log("qbt password file missing")
        return False
    try:
        qbt("/api/v2/auth/login", {"username": "admin", "password": password},
            _retry=False)
        return True
    except Exception as e:
        log("qbt login failed:", repr(e))
        return False


def qbt_login_if_needed():
    try:
        qbt("/api/v2/app/version")
        return True
    except Exception:
        pass
    return qbt_login()


def qbt_json(path, data=None):
    raw = qbt(path, data)
    return json.loads(raw.decode("utf-8"))


def qbt_torrents(tag=QBT_TAG):
    q = "/api/v2/torrents/info"
    if tag:
        q += "?tag=" + urllib.parse.quote(tag)
    try:
        return qbt_json(q) or []
    except Exception as e:
        log("qbt torrents failed:", e)
        return []


def infohash(text):
    if not text:
        return None
    m = re.search(r"urn:btih:([0-9a-zA-Z]{32,40})", text)
    if not m:
        return None
    h = m.group(1).lower()
    if len(h) == 32:
        import base64
        try:
            return base64.b32decode(h.upper()).hex()
        except Exception:
            return h
    return h


def qbt_add(url, savepath, kind, title, year, tmdb, poster, original=""):
    poster = (poster or "").split("?")[0]
    cat = "films" if kind == "film" else "serials"
    fields = {
        "savepath": savepath,
        "category": cat,
        "tags": QBT_TAG,
        "autoTMM": "false",
        "contentLayout": "Subfolder",
        "paused": "false",
        "rename": "",
    }
    data = dict(fields)
    if url.startswith("magnet:"):
        data["urls"] = url
        qbt("/api/v2/torrents/add", data)
    else:
        blob = fetch_torrent(url)
        multipart_add(blob, fields)
    ih = infohash(url)
    hash_ = None
    for _ in range(20):
        for t in qbt_torrents():
            if ih and infohash(t.get("magnet_uri", "")) == ih:
                hash_ = t["hash"]
                break
        if hash_:
            break
        time.sleep(0.5)
    if not hash_:
        newest = sorted(qbt_torrents(), key=lambda t: t.get("added_on", 0), reverse=True)
        for t in newest:
            if t["hash"] not in _state["pending"]:
                hash_ = t["hash"]
                break
    if not hash_:
        raise RuntimeError("torrent not found after add")
    with _lock:
        _state["pending"][hash_] = {
            "kind": kind, "title": title, "original": original, "year": year,
            "tmdb": tmdb, "poster": poster, "added": int(time.time()),
            "savepath": savepath,
        }
        save_state()
    return hash_


def fetch_torrent(url):
    parts = urllib.parse.urlsplit(url)
    candidates = []
    if parts.hostname and parts.hostname.endswith("vidjet-soft.ru"):
        # изнутри LXC публичный адрес может не резолвиться/не ходить (hairpin):
        # тот же путь отдаёт lampac на локальном порту
        local = "http://127.0.0.1:9118" + parts.path
        if parts.query:
            local += "?" + parts.query
        candidates.append((local, {"Host": parts.netloc}))
    candidates.append((url, {}))
    last = None
    for target, extra in candidates:
        try:
            headers = {"User-Agent": "localfilms/1.0"}
            headers.update(extra)
            req = urllib.request.Request(target, headers=headers)
            with urllib.request.urlopen(req, timeout=45) as r:
                blob = r.read(20 * 1024 * 1024)
            if blob[:1] != b"d":
                raise RuntimeError("not a torrent file")
            return blob
        except Exception as e:
            last = e
    raise RuntimeError(f"torrent fetch failed: {last}")


def multipart_add(blob, fields):
    boundary = "----lf" + uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(("--" + boundary + "\r\n").encode())
        parts.append((f'Content-Disposition: form-data; name="{k}"\r\n\r\n').encode())
        parts.append(str(v).encode() + b"\r\n")
    parts.append(("--" + boundary + "\r\n").encode())
    parts.append(b'Content-Disposition: form-data; name="torrents"; filename="a.torrent"\r\n')
    parts.append(b"Content-Type: application/x-bittorrent\r\n\r\n")
    parts.append(blob + b"\r\n")
    parts.append(("--" + boundary + "--\r\n").encode())
    body = b"".join(parts)
    qbt("/api/v2/torrents/add", body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})


# ---------------------------------------------------------------- naming / moving

def normalize(text):
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", str(text)).lower()
    text = re.sub(r"[\u0300-\u036f]", "", text)
    text = re.sub(r"[^0-9a-zа-яё]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def safe_name(text, fallback="Untitled"):
    text = (text or "").replace("/", "-").replace("\\", "-")
    text = re.sub(r"[\x00-\x1f]", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    return (text[:120] or fallback).strip(" .")


SE_RE = [
    re.compile(r"(?i)\bs(\d{1,2})[ ._-]*(?:e|ep)(\d{1,4})\b"),
    re.compile(r"(?i)\b(\d{1,2})x(\d{1,4})\b"),
    re.compile(r"(?i)\bseason[ ._-]*(\d{1,2})[ ._-]*episode[ ._-]*(\d{1,4})\b"),
    re.compile(r"(?i)\bсезон[ ._-]*(\d{1,2})[ ._-]*серия[ ._-]*(\d{1,4})\b"),
    re.compile(r"(?i)\b(\d{1,2})[ ._-]*серия\b"),
]
SEASON_DIR_RE = re.compile(r"(?i)^(season|сезон|s)[ ._-]*(\d{1,2})$")


def parse_se(path):
    base = os.path.basename(path)
    for rx in SE_RE[:4]:
        m = rx.search(base)
        if m and m.lastindex == 2:
            return int(m.group(1)), int(m.group(2))
    parent = os.path.basename(os.path.dirname(path))
    pm = SEASON_DIR_RE.match(parent)
    m = SE_RE[4].search(base)
    if m:
        # "NN серия" без номера сезона: берём сезон из родительской папки
        return (int(pm.group(2)) if pm else None), int(m.group(1))
    if pm:
        return int(pm.group(2)), None
    return None


def is_video(name):
    return os.path.splitext(name)[1].lower() in VIDEO_EXT


def collect_files(root):
    out = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in VIDEO_EXT or ext in SUB_EXT:
                out.append(os.path.join(dirpath, f))
    return out


def unique_path(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{stem}.{i}{ext}"):
        i += 1
    return f"{stem}.{i}{ext}"


def move_file(src, dst_dir):
    os.makedirs(dst_dir, exist_ok=True)
    dst = unique_path(os.path.join(dst_dir, os.path.basename(src)))
    try:
        os.rename(src, dst)
    except OSError:
        shutil.move(src, dst)


def move_into(src, base_dir, kind):
    """Раскладывает содержимое завершённого торрента в каноническую папку."""
    os.makedirs(base_dir, exist_ok=True)
    if os.path.isfile(src):
        if is_video(src) or os.path.splitext(src)[1].lower() in SUB_EXT:
            dst = base_dir
            if kind == "serial":
                se = parse_se(src)
                if se and se[0]:
                    dst = os.path.join(base_dir, f"Season {se[0]:02d}")
            move_file(src, dst)
        return
    for dirpath, _dirs, files in os.walk(src):
        for f in files:
            p = os.path.join(dirpath, f)
            ext = os.path.splitext(f)[1].lower()
            if ext not in VIDEO_EXT and ext not in SUB_EXT:
                continue
            dst = base_dir
            if kind == "serial":
                se = parse_se(p)
                if se and se[0]:
                    dst = os.path.join(base_dir, f"Season {se[0]:02d}")
                else:
                    rel = os.path.relpath(dirpath, src)
                    if rel != "." and SEASON_DIR_RE.match(os.path.basename(rel)):
                        dst = os.path.join(base_dir, rel)
            move_file(p, dst)
    shutil.rmtree(src, ignore_errors=True)


def target_dir(meta, torrent_name):
    kind = meta.get("kind", "film")
    title = meta.get("title") or torrent_name or "Untitled"
    year = meta.get("year")
    label = safe_name(f"{title} ({year})" if year else title)
    return os.path.join(ROOTS[kind], label)


def write_meta(folder, meta):
    data = {
        "title": meta.get("title"),
        "original": meta.get("original"),
        "year": meta.get("year"),
        "tmdb": meta.get("tmdb"),
        "kind": meta.get("kind"),
        "poster": meta.get("poster"),
        "added": int(time.time()),
        "hash": meta.get("hash"),
    }
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, META_NAME), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception as e:
        log("meta write failed:", e)


# ---------------------------------------------------------------- worker

def finish_torrent(t, meta):
    hash_ = t["hash"]
    kind = meta.get("kind", "film")
    content = t.get("content_path") or os.path.join(t.get("save_path", ""), t.get("name", ""))
    if not content or not os.path.exists(content):
        log("content missing for", hash_, content)
        return
    try:
        qbt("/api/v2/torrents/stop", {"hashes": hash_})
    except Exception:
        pass
    base = target_dir(meta, t.get("name"))
    log("move", content, "->", base)
    move_into(content, base, kind)
    meta = dict(meta, hash=hash_)
    write_meta(base, meta)

    def convert_folder(folder):
        for item in collect_files(folder):
            if not is_video(item):
                continue
            try:
                convert_blocking(item)
            except Exception as e:
                log("convert error:", repr(e))
    threading.Thread(target=convert_folder, args=(base,), daemon=True).start()

    try:
        qbt("/api/v2/torrents/delete", {"hashes": hash_, "deleteFiles": "false"})
    except Exception as e:
        log("delete torrent failed:", e)
    with _lock:
        _state["pending"].pop(hash_, None)
        _state["recent"][hash_] = {
            "title": meta.get("title"), "kind": kind, "folder": base,
            "finished": int(time.time()),
        }
        save_state()
    _scan_cache["ts"] = 0


def worker():
    time.sleep(5)
    while True:
        try:
            torrents = qbt_torrents()
            alive = {t["hash"] for t in torrents}
            with _lock:
                pending = dict(_state["pending"])
            for t in torrents:
                if t.get("progress", 0) < 0.999:
                    continue
                if t.get("state") not in UP_STATES:
                    continue
                meta = pending.get(t["hash"])
                if not meta:
                    continue
                if t.get("amount_left", 0) > 0:
                    continue
                finish_torrent(t, meta)
            # подчистить записи по удалённым вручную торрентам (с задержкой 5 мин)
            now = int(time.time())
            with _lock:
                for h, meta in list(_state["pending"].items()):
                    if h not in alive and now - meta.get("added", now) > 300:
                        log("pending dropped (torrent gone):", h)
                        _state["pending"].pop(h, None)
                save_state()
        except Exception as e:
            log("worker error:", repr(e))
        try:
            cleanup_parts()
        except Exception:
            pass
        time.sleep(10)


# ---------------------------------------------------------------- library

VIDEO_SET = VIDEO_EXT


def rel_to_base(path):
    return os.path.relpath(path, BASE)


def read_meta(folder):
    try:
        with open(os.path.join(folder, META_NAME), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def scan_library(force=False):
    now = time.time()
    if not force and now - _scan_cache["ts"] < 60:
        return _scan_cache
    films, serials = [], []
    for name in sorted(os.listdir(ROOTS["film"])):
        folder = os.path.join(ROOTS["film"], name)
        if not os.path.isdir(folder):
            continue
        files = [p for p in collect_files(folder) if is_video(p)]
        if not files:
            continue
        meta = read_meta(folder)
        main = max(files, key=lambda p: os.path.getsize(p))
        films.append({
            "kind": "film",
            "title": meta.get("title") or name,
            "original": meta.get("original"),
            "folder": name,
            "year": meta.get("year"),
            "tmdb": meta.get("tmdb"),
            "poster": meta.get("poster"),
            "path": rel_to_base(main),
            "size": os.path.getsize(main),
            "files": [{"path": rel_to_base(p), "size": os.path.getsize(p)} for p in sorted(files)],
        })
    for name in sorted(os.listdir(ROOTS["serial"])):
        folder = os.path.join(ROOTS["serial"], name)
        if not os.path.isdir(folder):
            continue
        files = [p for p in collect_files(folder) if is_video(p)]
        if not files:
            continue
        meta = read_meta(folder)
        episodes = []
        for p in sorted(files):
            se = parse_se(p)
            episodes.append({
                "path": rel_to_base(p),
                "season": se[0] if se else None,
                "episode": se[1] if se else None,
                "size": os.path.getsize(p),
            })
        serials.append({
            "kind": "serial",
            "title": meta.get("title") or name,
            "original": meta.get("original"),
            "folder": name,
            "year": meta.get("year"),
            "tmdb": meta.get("tmdb"),
            "poster": meta.get("poster"),
            "episodes": episodes,
            "files": [e["path"] for e in episodes],
            "size": sum(e["size"] for e in episodes),
        })
    _scan_cache.update(ts=now, films=films, serials=serials)
    return _scan_cache


def find_item(kind, tmdb, title, original, year):
    lib = scan_library()
    pool = lib["films"] if kind == "film" else lib["serials"]
    if tmdb:
        for it in pool:
            if str(it.get("tmdb") or "") == str(tmdb):
                return it
    wanted = {normalize(title), normalize(original)} - {""}
    if not wanted:
        return None
    best, best_score = None, 0
    for it in pool:
        names = {normalize(it.get("title")), normalize(it.get("folder"))}
        score = 0
        for w in wanted:
            for n in names:
                if not n:
                    continue
                if w == n:
                    score = max(score, 100)
                elif w in n or n in w:
                    score = max(score, 60)
        if score and year and str(it.get("year") or "") == str(year):
            score += 5
        if score > best_score:
            best, best_score = it, score
    return best if best_score >= 60 else None


# ---------------------------------------------------------------- audio (AC3 -> AAC)

_probe_cache = {}
_convert_mutex = threading.Lock()      # один ffmpeg за раз
_conv_map = {}                         # старый путь -> новый путь после конвертации
_convert_fail = {}                     # путь -> (время, код ошибки)


def ffprobe_info(path):
    st = os.stat(path)
    cached = _probe_cache.get(path)
    if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
        return cached[2]
    try:
        raw = subprocess.run(
            [FFPROBE, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", path],
            capture_output=True, timeout=90,
        ).stdout
        data = json.loads(raw or b"{}")
    except Exception as e:
        log("ffprobe failed:", e)
        data = {}
    streams = data.get("streams") or []
    video = next((x for x in streams if x.get("codec_type") == "video"), {})
    audios = []
    for x in streams:
        if x.get("codec_type") != "audio":
            continue
        tags = x.get("tags") or {}
        audios.append({
            "index": x.get("index"),
            "codec": (x.get("codec_name") or "").lower(),
            "lang": (tags.get("language") or "").lower(),
            "title": tags.get("title") or "",
            "channels": x.get("channels") or 0,
        })
    subtitles = []
    for x in streams:
        if x.get("codec_type") != "subtitle":
            continue
        tags = x.get("tags") or {}
        subtitles.append({
            "index": x.get("index"),
            "codec": (x.get("codec_name") or "").lower(),
            "lang": (tags.get("language") or "").lower(),
            "title": tags.get("title") or "",
        })
    info = {
        "video": (video.get("codec_name") or "").lower(),
        "duration": float((data.get("format") or {}).get("duration") or 0),
        "audios": audios,
        "subtitles": subtitles,
    }
    _probe_cache[path] = (st.st_mtime, st.st_size, info)
    return info


def pick_audio(info):
    audios = info.get("audios") or []
    if not audios:
        return None
    for a in audios:
        if a.get("lang") in ("rus", "ru"):
            return a
    return audios[0]


def needs_audio_fix(info):
    audios = info.get("audios") or []
    if not audios or info.get("video") not in SAFE_VIDEO_COPY:
        return False
    # перекодируем, если хотя бы одна дорожка не подходит для MP4
    return any(a.get("codec") not in SAFE_MP4_AUDIO for a in audios)


def conversion_target(path):
    base, ext = os.path.splitext(path)
    return path if ext.lower() == ".mp4" else base + ".mp4"


def cache_key(path, audio):
    st = os.stat(path)
    raw = f"{path}|{st.st_mtime_ns}|{st.st_size}|{audio['index']}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _convert_locked(path):
    """Перекодирует только звук в AAC и заменяет исходный файл.

    Дубликатов не остаётся: .mkv заменяется на .mp4, старая версия удаляется.
    Вызывать под _convert_mutex.
    """
    if not path or not os.path.isfile(path):
        return path
    info = ffprobe_info(path)
    audios = info.get("audios") or []
    if not audios or not needs_audio_fix(info):
        return path

    target = conversion_target(path)
    if target != path and os.path.exists(target):
        # уже есть правильная версия — исходник убираем
        try:
            os.remove(path)
        except OSError:
            pass
        _conv_map[path] = target
        return target

    tmp = path + ".lfpart"
    # Сохраняем ВСЕ аудиодорожки: совместимые копируем, остальные -> AAC.
    cmd = [
        FFMPEG, "-hide_banner", "-loglevel", "warning", "-y",
        "-i", path,
        "-map", "0:v:0", "-map", "0:a",
        "-c:v", "copy",
    ]
    for i, a in enumerate(audios):
        if a.get("codec") in SAFE_MP4_AUDIO:
            cmd += [f"-c:a:{i}", "copy"]
        else:
            cmd += [f"-c:a:{i}", "aac", f"-b:a:{i}", "192k",
                    f"-ac:a:{i}", "2"]

    # текстовые субтитры сохраняем в MP4 как mov_text
    text_subs = [x for x in (info.get("subtitles") or [])
                 if x.get("codec") in TEXT_SUBS]
    for sub in text_subs:
        cmd += ["-map", f"0:{sub['index']}"]
    if text_subs:
        cmd += ["-c:s", "mov_text"]

    cmd += ["-map_metadata", "0", "-movflags", "+faststart", "-f", "mp4", tmp]
    log_path = path + ".lfconv.log"
    try:
        with open(log_path, "wb") as logf:
            rc = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                                stderr=logf, timeout=6 * 3600).returncode
    except Exception as e:
        log("convert failed:", path, repr(e))
        rc = -1
    if rc != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) < 1024:
        log("convert failed:", os.path.basename(path), "rc=", rc)
        _convert_fail[path] = (time.time(), rc)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return path
    os.replace(tmp, target)
    if target != path:
        try:
            os.remove(path)
        except OSError:
            pass

    # внешние .srt рядом с файлом (VLC подхватывает автоматически)
    base = os.path.splitext(target)[0]
    for i, sub in enumerate(text_subs):
        lang = sub.get("lang") or ("s%d" % i)
        out_srt = f"{base}.{lang}.srt"
        try:
            subprocess.run(
                [FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                 "-i", target, "-map", f"0:{sub['index']}", "-c:s", "srt", out_srt],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=600,
            )
        except Exception as e:
            log("subtitle extract failed:", os.path.basename(out_srt), repr(e))
    try:
        os.remove(log_path)
    except OSError:
        pass
    _conv_map[path] = target
    _convert_fail.pop(path, None)
    _probe_cache.pop(path, None)
    log("audio converted:", rel_to_base(target))
    return target


def _convert_async(path):
    try:
        _convert_locked(path)
    finally:
        _convert_mutex.release()


def convert_blocking(path):
    _convert_mutex.acquire()
    try:
        return _convert_locked(path)
    finally:
        _convert_mutex.release()


def _play_rel(path):
    return "/localfilms/play?p=" + urllib.parse.quote(rel_to_base(path))


def prepare_media(rel, path):
    if not os.path.isfile(path):
        new = _conv_map.get(path)
        if new and os.path.isfile(new):
            return {"ready": True, "url": _play_rel(new), "reason": "converted"}
        return {"ready": False, "reason": "not found"}

    info = ffprobe_info(path)
    audio = pick_audio(info)
    if not info.get("video") or not audio or not needs_audio_fix(info):
        return {"ready": True, "url": _play_rel(path), "reason": "direct"}

    failed = _convert_fail.get(path)
    if failed and time.time() - failed[0] < 120:
        return {"ready": False, "reason": "error",
                "error": f"ffmpeg rc={failed[1]}"}

    if not _convert_mutex.acquire(blocking=False):
        return {"ready": False, "reason": "queued", "audio": audio}
    threading.Thread(target=_convert_async, args=(path,), daemon=True).start()
    return {"ready": False, "reason": "converting", "audio": audio}


def cleanup_parts(days=2):
    limit = time.time() - days * 86400
    for root in SCAN_ROOTS:
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                if not name.endswith((".lfpart", ".lfconv.log")):
                    continue
                full = os.path.join(dirpath, name)
                try:
                    if os.path.getmtime(full) < limit:
                        os.remove(full)
                except OSError:
                    pass


def migrate_legacy_cache():
    """Переносит старый .lf-cache в библиотеку (без дубликатов)."""
    legacy = os.path.join(BASE, ".lf-cache")
    if not os.path.isdir(legacy):
        return
    try:
        for root in SCAN_ROOTS:
            for dirpath, _dirs, files in os.walk(root):
                for name in files:
                    path = os.path.join(dirpath, name)
                    if not is_video(path):
                        continue
                    try:
                        info = ffprobe_info(path)
                        audio = pick_audio(info)
                        if not audio:
                            continue
                        cached = os.path.join(legacy, cache_key(path, audio) + ".mp4")
                        if not os.path.exists(cached) or os.path.getsize(cached) == 0:
                            continue
                        target = conversion_target(path)
                        os.replace(cached, target)
                        if target != path:
                            os.remove(path)
                        _conv_map[path] = target
                    except Exception:
                        continue
    finally:
        shutil.rmtree(legacy, ignore_errors=True)


# ---------------------------------------------------------------- HTTP
# ---------------------------------------------------------------- HTTP


def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "localfilms/1.0"

    def log_message(self, fmt, *args):
        pass

    # -- helpers
    def send_json(self, obj, code=200):
        body = json_bytes(obj)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def auth_ok(self, q):
        token, enabled = lampac_auth()
        if not enabled or not token:
            return True
        uid = (q.get("uid") or [""])[0] or self.headers.get("X-Uid", "")
        return uid == token

    def body_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            text = raw.decode("utf-8")
            if text.lstrip().startswith("{"):
                return json.loads(text)
            return {k: v[0] for k, v in urllib.parse.parse_qs(text).items()}
        except Exception:
            return {}

    # -- routing
    def do_GET(self):
        self.route("GET")

    def do_HEAD(self):
        self.route("HEAD")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        try:
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            q = urllib.parse.parse_qs(u.query)

            if path in ("/localfilms/health", "/health"):
                return self.send_json({"ok": True, "qbt": bool(qbt_torrents() or True)})

            if not path.startswith("/localfilms/"):
                return self.send_json({"error": "not found"}, 404)

            if not self.auth_ok(q):
                return self.send_json({"error": "forbidden"}, 403)

            if path == "/localfilms/api/library":
                lib = scan_library(force=q.get("fresh") == ["1"])
                def brief(it):
                    return {k: it.get(k) for k in ("kind", "title", "original", "folder", "year", "tmdb", "poster", "size")}
                return self.send_json({
                    "films": [brief(f) for f in lib["films"]],
                    "serials": [brief(s) for s in lib["serials"]],
                })

            if path == "/localfilms/api/find":
                kind = (q.get("kind") or ["film"])[0]
                kind = "serial" if kind in ("serial", "tv", "series") else "film"
                item = find_item(kind,
                                 (q.get("tmdb") or [""])[0],
                                 (q.get("title") or [""])[0],
                                 (q.get("original") or [""])[0],
                                 (q.get("year") or [""])[0])
                if item:
                    item = with_positions(item, kind)
                return self.send_json({"found": bool(item), "item": item})

            if path == "/localfilms/api/position":
                data = {k: v[0] for k, v in q.items()}
                if method in ("POST", "DELETE"):
                    data.update(self.body_json())
                full = self.resolve_media(data.get("path") or data.get("p") or "")
                if not full:
                    return self.send_json({"ok": False, "error": "not found"}, 404)
                rel = rel_to_base(full)
                if method == "DELETE" or str(data.get("reset") or "") == "1":
                    with _pos_lock:
                        _positions.pop(rel, None)
                    save_positions()
                    return self.send_json({"ok": True, "item": pos_for(rel)})
                try:
                    t = float(data.get("time") or 0)
                    dur = float(data.get("duration") or 0)
                except (TypeError, ValueError):
                    return self.send_json({"ok": False, "error": "bad time"}, 400)
                return self.send_json({"ok": True, "item": set_pos(rel, t, dur)})

            if path == "/localfilms/api/download" and method == "POST":
                data = self.body_json()
                link = data.get("magnet") or data.get("url") or ""
                if not link:
                    return self.send_json({"ok": False, "error": "no magnet"}, 400)
                kind = data.get("kind")
                kind = "serial" if kind in ("serial", "tv", "series") else "film"
                title = (data.get("title") or "").strip()
                year = str(data.get("year") or "").strip()
                tmdb = str(data.get("tmdb") or "").strip()
                poster = data.get("poster") or ""
                original = (data.get("original") or "").strip()
                try:
                    hash_ = qbt_add(link, ROOTS[kind], kind, title, year, tmdb,
                                    poster, original)
                    return self.send_json({"ok": True, "hash": hash_})
                except Exception as e:
                    log("download add failed:", repr(e))
                    return self.send_json({"ok": False, "error": str(e)}, 500)

            if path == "/localfilms/api/downloads" and method == "DELETE":
                hash_ = (q.get("hash") or [""])[0]
                if not hash_:
                    return self.send_json({"ok": False, "error": "no hash"}, 400)
                delete_files = q.get("files") == ["1"]
                try:
                    qbt("/api/v2/torrents/delete",
                        {"hashes": hash_, "deleteFiles": "true" if delete_files else "false"})
                except Exception as e:
                    log("delete failed:", e)
                with _lock:
                    _state["pending"].pop(hash_, None)
                    _state["recent"].pop(hash_, None)
                    save_state()
                _scan_cache["ts"] = 0
                return self.send_json({"ok": True})

            if path == "/localfilms/api/prepare":
                rel = (q.get("p") or [""])[0]
                full = self.resolve_media(rel)
                if not full:
                    # клиент мог запросить файл до конвертации (.mkv -> .mp4)
                    alt = _conv_map.get(os.path.join(BASE, rel))
                    if alt and os.path.isfile(alt) and \
                       os.path.splitext(alt)[1].lower() in ALLOWED_EXT:
                        full = alt
                        rel = rel_to_base(alt)
                if not full:
                    return self.send_json({"ready": False, "reason": "not found"}, 404)
                return self.send_json(prepare_media(rel, full))

            if path == "/localfilms/api/downloads":
                items = []
                for t in qbt_torrents():
                    meta = _state["pending"].get(t["hash"]) or _state["recent"].get(t["hash"]) or {}
                    items.append({
                        "hash": t["hash"],
                        "name": t.get("name"),
                        "title": meta.get("title") or t.get("name"),
                        "original": meta.get("original") or "",
                        "tmdb": meta.get("tmdb") or "",
                        "year": meta.get("year") or "",
                        "kind": meta.get("kind"),
                        "progress": round(t.get("progress", 0) * 100, 1),
                        "state": t.get("state"),
                        "size": t.get("size"),
                        "downloaded": t.get("completed"),
                        "speed": t.get("dlspeed"),
                        "eta": t.get("eta"),
                    })
                return self.send_json({"items": items})

            if path == "/localfilms/play" or path == "/localfilms/sub":
                rel = (q.get("p") or [""])[0]
                full = self.resolve_media(rel)
                if not full:
                    return self.send_json({"error": "file not found"}, 404)
                return self.stream_file(full)

            return self.send_json({"error": "not found"}, 404)
        except Exception as e:
            log("http error:", repr(e))
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass

    # -- media
    def resolve_media(self, rel):
        if not rel:
            return None
        full = os.path.realpath(os.path.join(BASE, rel))
        allowed = [os.path.realpath(r) + os.sep for r in SCAN_ROOTS]
        if not any(full.startswith(a) for a in allowed):
            return None
        if not os.path.isfile(full):
            return None
        if os.path.splitext(full)[1].lower() not in ALLOWED_EXT:
            return None
        return full

    def stream_file(self, full):
        size = os.path.getsize(full)
        log("play:", self.client_address[0], "range=" + str(self.headers.get("Range")),
            "size=" + str(size))
        start, end = 0, size - 1
        code = 200
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(size - 1, int(m.group(2)))
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        remaining = end - start + 1
        sent = 0
        try:
            with open(full, "rb") as f:
                f.seek(start)
                while remaining > 0:
                    chunk = f.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    sent += len(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError) as e:
            log("play aborted:", type(e).__name__, "sent=" + str(sent))
        log("play done:", "sent=" + str(sent), "of=" + str(end - start + 1))


def main():
    os.makedirs(ROOTS["film"], exist_ok=True)
    os.makedirs(ROOTS["serial"], exist_ok=True)
    load_state()
    load_positions()
    qbt_login_if_needed()
    threading.Thread(target=migrate_legacy_cache, daemon=True).start()
    threading.Thread(target=worker, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    log(f"localfilms listening on :{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
