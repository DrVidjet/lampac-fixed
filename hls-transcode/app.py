#!/usr/bin/env python3
"""HLS -> HLS transcoder: passthrough H.264/AAC, transcode HEVC/AC3 to H.264/AAC."""
import base64
import hashlib
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CACHE = os.environ.get("CACHE", "/cache")
PORT = int(os.environ.get("PORT", "8090"))
JOBS = {}
BAD_CODECS = re.compile(r"(hvc1|hev1|ac-3|ec-3|dtsc|dtsh|dtsl|dtse|dtsx)", re.I)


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


def master_codecs(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            txt = r.read(300000).decode("utf-8", "ignore")
        return " ".join(re.findall(r'CODECS="([^"]+)"', txt, re.I))
    except Exception:
        return ""


def start_job(url):
    jid = hashlib.sha1(url.encode()).hexdigest()[:16]
    d = os.path.join(CACHE, jid)
    os.makedirs(d, exist_ok=True)
    job = JOBS.get(jid)
    if job and job["proc"].poll() is None:
        return jid
    if os.path.exists(os.path.join(d, "index.m3u8")):
        return jid
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-y",
        "-i", url,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "160k",
        "-f", "hls", "-hls_time", "6", "-hls_list_size", "0",
        "-hls_segment_filename", os.path.join(d, "seg_%05d.ts"),
        os.path.join(d, "index.m3u8"),
    ]
    log = open(os.path.join(d, "ffmpeg.log"), "wb")
    JOBS[jid] = {"proc": subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=log), "url": url}
    return jid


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

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/health":
            self.send_response(200)
            self.cors()
            self.end_headers()
            self.wfile.write(b"ok")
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
            codecs = master_codecs(url)
            if "/ts/" in url and not codecs:
                self.redirect(url)
                return
            if codecs and not BAD_CODECS.search(codecs):
                self.redirect(url)
                return
            cleanup()
            jid = start_job(url)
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
            path = os.path.join(CACHE, jid, name)
            for _ in range(240):
                if os.path.exists(path) and os.path.getsize(path) > 0:
                    break
                job = JOBS.get(jid)
                if job and job["proc"].poll() is not None and not os.path.exists(path):
                    # ffmpeg упал — fail-open: отдаём оригинал
                    self.redirect(job["url"])
                    return
                time.sleep(0.5)
            if not os.path.exists(path):
                self.send_response(503)
                self.cors()
                self.end_headers()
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
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
