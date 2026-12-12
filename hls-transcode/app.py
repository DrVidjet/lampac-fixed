#!/usr/bin/env python3
"""HLS -> HLS transcoder: passthrough H.264/AAC, transcode HEVC/AC3 to H.264/AAC.

Правила отдачи:
- источник всегда берём через внутренний origin (LOCAL_ORIGIN): публичное имя
  (домен или IP:8080) внутри контейнера часто указывает на себя же, где 443/8080
  никто не слушает, поэтому ffmpeg по публичному URL получал Connection refused;
- хост «своего» сайта берём из заголовка Host запроса /play, дополнительные
  алиасы можно перечислить в PUBLIC_HOSTS (через запятую);
- если в мастере нет CODECS (media playlist, progressive, /ts/), кодеки
  определяются через ffprobe, и только реально совместимый поток отдаётся как
  есть (никакого слепого passthrough);
- при падении ffmpeg отдаём 502, а не оригинал: раньше fail-open отдавал HEVC
  в hls.js, из-за чего клиент падал с manifestIncompatibleCodecsError.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

CACHE = os.environ.get("CACHE", "/cache")
PORT = int(os.environ.get("PORT", "8090"))
MAX_JOBS = int(os.environ.get("MAX_JOBS", "3"))
IDLE_TIMEOUT = int(os.environ.get("IDLE_TIMEOUT", "90"))
JOBS = {}

# Внутренний origin lampac (контейнеры в network_mode: host -> 127.0.0.1).
LOCAL_ORIGIN = os.environ.get("LOCAL_ORIGIN", "http://127.0.0.1:9118").rstrip("/")
PUBLIC_HOSTS = {
    h.strip().lower()
    for h in os.environ.get("PUBLIC_HOSTS", "").split(",")
    if h.strip()
}

SAFE_CODECS = re.compile(r"^(avc1|avc3|h264|mp4a|mp3)", re.I)
PROBE_CACHE = {}


def cleanup():
    now = time.time()
    try:
        names = os.listdir(CACHE)
    except FileNotFoundError:
        return
    for n in names:
        p = os.path.join(CACHE, n)
        try:
            if now - os.path.getmtime(p) > 7200:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def local_url(url, request_host=""):
    """Публичный адрес -> внутренний origin (схема/хост/порт)."""
    try:
        p = urllib.parse.urlsplit(url)
        hosts = set(PUBLIC_HOSTS)
        if request_host:
            hosts.add(request_host.split(":")[0].strip().lower())
        if p.hostname and p.hostname.lower() in hosts:
            base = urllib.parse.urlsplit(LOCAL_ORIGIN)
            return urllib.parse.urlunsplit((base.scheme, base.netloc, p.path, p.query, p.fragment))
    except Exception:
        pass
    return url


def master_codecs(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            txt = r.read(300000).decode("utf-8", "ignore")
        return " ".join(re.findall(r'CODECS="([^"]+)"', txt, re.I))
    except Exception as e:
        print("master_codecs: %s: %s" % (e.__class__.__name__, e), file=sys.stderr, flush=True)
        return ""


def probe_codecs(url):
    """ffprobe по первым мегабайтам: список codec_name потоков."""
    key = hashlib.sha1(url.encode()).hexdigest()
    if key in PROBE_CACHE:
        return PROBE_CACHE[key]
    names = []
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-probesize", "3M", "-analyzeduration", "3M",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0", url],
            capture_output=True, text=True, timeout=40,
        )
        names = [l.strip() for l in r.stdout.splitlines() if l.strip()]
    except Exception as e:
        print("probe_codecs: %s: %s" % (e.__class__.__name__, e), file=sys.stderr, flush=True)
        names = []
    PROBE_CACHE[key] = names
    return names


def needs_transcode(src, codecs):
    if codecs:
        parts = [c for c in re.split(r"[,\s]+", codecs) if c]
        return any(not SAFE_CODECS.match(c) for c in parts)
    # CODECS нет: media playlist / progressive / /ts/ -> спрашиваем ffprobe.
    names = probe_codecs(src)
    if not names:
        return True  # не смогли определить — безопаснее транскодировать
    return any(not SAFE_CODECS.match(n) for n in names)


def start_job(url, request_host=""):
    src = local_url(url, request_host)
    jid = hashlib.sha1(url.encode()).hexdigest()[:16]
    d = os.path.join(CACHE, jid)
    os.makedirs(d, exist_ok=True)
    job = JOBS.get(jid)
    if job and job["proc"].poll() is None:
        job["last"] = time.time()
        return jid
    # Готовый плейлист (закрыт #EXT-X-ENDLIST) отдаём повторно как VOD:
    # перемотка и пауза работают, повторный транскод не нужен.
    pl = os.path.join(d, "index.m3u8")
    if os.path.exists(pl):
        try:
            with open(pl, encoding="utf-8", errors="ignore") as f:
                if "#EXT-X-ENDLIST" in f.read():
                    return jid
        except OSError:
            pass
    # Иначе это остатки упавшей/убитой задачи: плейлист не растёт, hls.js
    # получает fatal manifestLoadError и плеер висит. Чистим и стартуем заново.
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-y",
        "-user_agent", "Mozilla/5.0",
        "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
        "-progress", "pipe:1", "-nostats",
        "-i", src,
        "-map", "0:v:0", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "160k",
        "-f", "hls", "-hls_time", "6", "-hls_list_size", "0",
        "-hls_segment_filename", os.path.join(d, "seg_%05d.ts"),
        os.path.join(d, "index.m3u8"),
    ]
    log = open(os.path.join(d, "ffmpeg.log"), "wb")
    # Лимит параллельных задач: самую старую по последнему обращению гасим.
    active = [j for j, v in JOBS.items() if v["proc"].poll() is None]
    if len(active) >= MAX_JOBS:
        oldest = min(active, key=lambda j: JOBS[j].get("last", 0))
        try:
            JOBS[oldest]["proc"].kill()
        except Exception:
            pass
        JOBS.pop(oldest, None)
        print("job limit: killed %s" % oldest, file=sys.stderr, flush=True)
    JOBS[jid] = {
        "proc": subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log),
        "dir": d,
        "url": url,
        "last": time.time(),
        "pos": 0.0,
        "done": False,
        "ended": 0.0,
    }
    threading.Thread(target=read_progress, args=(JOBS[jid],), daemon=True).start()
    return jid


def finalize_playlist(d):
    """Закрываем плейлист: без #EXT-X-ENDLIST клиент считает поток живым и висит."""
    if not d:
        return
    p = os.path.join(d, "index.m3u8")
    try:
        with open(p, "r+", encoding="utf-8") as f:
            txt = f.read()
            if not txt or "#EXT-X-ENDLIST" in txt:
                return
            if not txt.endswith("\n"):
                txt += "\n"
            f.seek(0)
            f.write(txt + "#EXT-X-ENDLIST\n")
            f.truncate()
    except OSError:
        pass


def read_progress(job):
    """Читаем поток -progress: позиция транскода в секундах, флаг завершения."""
    stream = job["proc"].stdout
    if stream is None:
        return
    for raw in iter(stream.readline, b""):
        line = raw.decode("utf-8", "ignore").strip()
        if line.startswith("out_time_us="):
            try:
                job["pos"] = max(job["pos"], int(line.split("=", 1)[1]) / 1000000.0)
            except ValueError:
                pass
        elif line.startswith("out_time="):
            try:
                h, m, s = line.split("=", 1)[1].split(":")
                job["pos"] = max(job["pos"], int(h) * 3600 + int(m) * 60 + float(s))
            except ValueError:
                pass
        elif line == "progress=end":
            job["done"] = True
            job["ended"] = time.time()
    finalize_playlist(job.get("dir"))
    try:
        stream.close()
    except Exception:
        pass


def job_by_query(q):
    jid = (q.get("jid") or [""])[0]
    if jid:
        return jid
    raw = (q.get("url") or [""])[0]
    url = raw
    if raw and not raw.startswith("http"):
        try:
            url = base64.b64decode(raw).decode()
        except Exception:
            url = ""
    return hashlib.sha1(url.encode()).hexdigest()[:16] if url else ""


def stop_job(jid):
    job = JOBS.pop(jid, None)
    if not job:
        return False
    try:
        if job["proc"].poll() is None:
            job["proc"].kill()
            job["proc"].wait(timeout=5)
    except Exception:
        pass
    return True


def watchdog():
    """Гасим транскоды, к которым давно не обращались (зритель ушёл), и reap'им зомби."""
    while True:
        time.sleep(10)
        now = time.time()
        for jid in list(JOBS):
            job = JOBS.get(jid)
            if not job:
                continue
            if job["proc"].poll() is not None:
                if not job.get("ended"):
                    job["ended"] = now
                # завершённый job держим 5 минут: /status должен отдать позицию
                if now - job["ended"] > 300:
                    JOBS.pop(jid, None)
                continue
            if now - job.get("last", 0) > IDLE_TIMEOUT:
                try:
                    job["proc"].kill()
                    job["proc"].wait(timeout=5)
                except Exception:
                    pass
                JOBS.pop(jid, None)
                print("idle: killed %s" % jid, file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,HEAD,OPTIONS")

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.end_headers()

    def redirect(self, location):
        self.send_response(302)
        self.cors()
        self.send_header("Location", location)
        self.end_headers()

    def fail(self, msg):
        self.send_response(502)
        self.cors()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write((msg + "\n").encode())

    def pipe_media(self, url):
        """Проксирование mp4 с Range: источник без CORS играет от нашего домена."""
        headers = {"User-Agent": "Mozilla/5.0"}
        rng = self.headers.get("Range")
        if rng:
            headers["Range"] = rng
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r:
                self.send_response(getattr(r, "status", 200))
                self.cors()
                for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    v = r.headers.get(h)
                    if v:
                        self.send_header(h, v)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                shutil.copyfileobj(r, self.wfile)
        except urllib.error.HTTPError as e:
            self.send_response(e.code)
            self.cors()
            self.end_headers()
        except Exception:
            self.send_response(502)
            self.cors()
            self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/health":
            self.send_response(200)
            self.cors()
            self.end_headers()
            self.wfile.write(b"ok")
            return

        if u.path == "/duration":
            q = urllib.parse.parse_qs(u.query)
            raw = q.get("url", [""])[0]
            url = raw
            if not raw.startswith("http"):
                try:
                    url = base64.b64decode(raw).decode()
                except Exception:
                    url = ""
            if not url.startswith("http"):
                self.send_response(400)
                self.cors()
                self.end_headers()
                return
            host = self.headers.get("Host", "")
            src = local_url(url, host)
            try:
                r = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                     "-of", "default=nw=1:nk=1", src],
                    capture_output=True, text=True, timeout=30,
                )
                dur = float((r.stdout or "0").strip() or 0)
            except Exception:
                dur = 0
            self.send_response(200)
            self.cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            body = ('{"duration":%s}' % (("%.3f" % dur) if dur > 0 else "0")).encode()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if u.path == "/raw":
            q = urllib.parse.parse_qs(u.query)
            raw = q.get("url", [""])[0]
            url = raw
            if not raw.startswith("http"):
                try:
                    url = base64.b64decode(raw).decode()
                except Exception:
                    url = ""
            if not url.startswith("http"):
                self.send_response(400)
                self.cors()
                self.end_headers()
                return
            self.pipe_media(url)
            return

        if u.path == "/status":
            q = urllib.parse.parse_qs(u.query)
            jid = job_by_query(q)
            job = JOBS.get(jid) if jid else None
            if job and job["proc"].poll() is None:
                job["last"] = time.time()  # зритель жив: держим транскод
            active = bool(job and job["proc"].poll() is None)
            pos = job.get("pos", 0.0) if job else 0.0
            body = json.dumps({
                "jid": jid,
                "active": active,
                "position": round(pos, 2),
                "done": bool(job and job.get("done")),
            }).encode()
            self.send_response(200)
            self.cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if u.path == "/stop":
            q = urllib.parse.parse_qs(u.query)
            jid = job_by_query(q)
            killed = stop_job(jid) if jid else False
            body = json.dumps({"ok": True, "stopped": killed}).encode()
            self.send_response(200)
            self.cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if u.path == "/play":
            q = urllib.parse.parse_qs(u.query)
            raw = q.get("url", [""])[0]
            url = raw
            if not raw.startswith("http"):
                try:
                    url = base64.b64decode(raw).decode()
                except Exception:
                    url = ""
            if not url.startswith("http"):
                self.send_response(400)
                self.cors()
                self.end_headers()
                return
            host = self.headers.get("Host", "")
            src = local_url(url, host)
            codecs = master_codecs(src)
            if not needs_transcode(src, codecs):
                self.redirect(url)
                return
            cleanup()
            jid = start_job(url, host)
            self.redirect("/hls/%s/index.m3u8" % jid)
            return

        if u.path.startswith("/hls/"):
            parts = u.path.split("/")
            if len(parts) < 4:
                self.send_response(404)
                self.cors()
                self.end_headers()
                return
            jid, name = parts[2], parts[3]
            if "/" in name or name.startswith("."):
                self.send_response(400)
                self.cors()
                self.end_headers()
                return
            job = JOBS.get(jid)
            if job:
                job["last"] = time.time()
            path = os.path.join(CACHE, jid, name)
            for _ in range(240):
                if os.path.exists(path) and os.path.getsize(path) > 0:
                    break
                job = JOBS.get(jid)
                if job and job["proc"].poll() is not None and not os.path.exists(path):
                    # ffmpeg упал: оригинал не отдаём — он несовместим по кодекам
                    tail = ""
                    try:
                        with open(os.path.join(CACHE, jid, "ffmpeg.log"), "rb") as f:
                            tail = f.read()[-400:].decode("utf-8", "ignore")
                    except OSError:
                        pass
                    print("transcode failed %s: %s" % (jid, tail.replace("\n", " ")[:400]), file=sys.stderr, flush=True)
                    self.fail("transcode failed")
                    return
                time.sleep(0.5)
            if not os.path.exists(path):
                self.fail("transcode timeout")
                return
            ctype = "application/vnd.apple.mpegurl" if name.endswith(".m3u8") else "video/mp2t"
            size = os.path.getsize(path)
            self.send_response(200)
            self.cors()
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(size))
            self.end_headers()
            with open(path, "rb") as f:
                shutil.copyfileobj(f, self.wfile)
            return

        self.send_response(404)
        self.cors()
        self.end_headers()


if __name__ == "__main__":
    os.makedirs(CACHE, exist_ok=True)
    threading.Thread(target=watchdog, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
