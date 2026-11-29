"""The screen: a web page served to this computer only."""
import json
import os
import re
import secrets
import shutil
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from PIL import Image

from . import __version__, engine, record
from .analyze import analyze
from .decoders import REGISTRY
from .iqsource import open_recording, RecordingError, ALL_EXTENSIONS

WEB = os.path.join(os.path.dirname(__file__), "web")
STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/logo.svg": ("logo.svg", "image/svg+xml")}
TYPES = {".wav": "audio/wav", ".png": "image/png", ".json": "application/json",
         ".html": "text/html; charset=utf-8", ".txt": "text/plain; charset=utf-8"}


class App:
    def __init__(self, home):
        self.home = os.path.abspath(home)
        self.lock = threading.Lock()
        self.busy, self.stage, self.progress, self.error = False, "", 0.0, None
        self.rec = self.analysis = self.session = None
        self.version = 0

    def status(self):
        with self.lock:
            rec, analysis = self.rec, self.analysis
            return {"busy": self.busy, "stage": self.stage, "progress": self.progress, "error": self.error,
                    "version": self.version,
                    "recording": engine.recording_info(rec) if rec else None,
                    "checks": {d.key: d.check(rec) for d in REGISTRY} if rec else None,
                    "signals": [s.as_dict() for s in analysis.signals] if analysis else [],
                    "session": self.session}

    def say(self, stage, fraction):
        self.stage, self.progress = stage, fraction

    def start(self, job):
        """Run one job in the background. False if one is already running."""
        with self.lock:
            if self.busy:
                return False
            self.busy, self.error, self.stage, self.progress = True, None, "Starting", 0.0
            self.version += 1

        def work():
            try:
                job()
            except (RecordingError, record.RecordError) as e:
                self.error = str(e)
            except Exception as e:
                self.error = f"Something went wrong: {type(e).__name__}: {e}"
            finally:
                with self.lock:
                    self.busy = False
                    self.version += 1

        threading.Thread(target=work, daemon=True).start()
        return True

    def open(self, path, overrides):
        with self.lock:
            self.rec = self.analysis = self.session = None
        self.say("Opening", 0.0)
        rec = open_recording(path, overrides)
        analysis = analyze(rec, lambda f: self.say("Looking for signals", f))
        png = os.path.join(self.home, "current_waterfall.png")
        os.makedirs(self.home, exist_ok=True)
        Image.fromarray(analysis.image).save(png)
        with self.lock:
            self.rec, self.analysis = rec, analysis

    def record(self, body):
        folder = os.path.join(self.home, "recordings")
        self.say("Recording", 0.0)
        path = record.record(body.get("freq"), body.get("rate", 1024000), body.get("seconds", 30),
                             body.get("gain", "auto"), folder, bool(body.get("offset", True)),
                             progress=lambda f: self.say("Recording", f))
        self.open(path, {})

    def decode(self, enabled, options):
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(self.rec.name))[:60]
        base = os.path.join(self.home, "sessions", f"{time.strftime('%Y%m%d_%H%M%S')}_{stem}")
        outdir, n = base, 1
        while os.path.exists(outdir):
            n += 1
            outdir = f"{base}_{n}"
        with self.lock:
            self.session = None
        session = engine.run(self.rec, self.analysis, outdir, enabled, options, self.say)
        with self.lock:
            self.session = session

    def browse(self, folder):
        folder = os.path.abspath(os.path.expanduser(folder or "~"))
        if not os.path.isdir(folder):
            folder = os.path.expanduser("~")
        dirs, files = [], []
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir():
                            dirs.append({"name": e.name, "path": e.path})
                        elif e.name.lower().endswith(ALL_EXTENSIONS):
                            files.append({"name": e.name, "path": e.path, "size": e.stat().st_size})
                    except OSError:
                        continue
        except OSError as e:
            return {"dir": folder, "parent": os.path.dirname(folder), "dirs": [], "files": [],
                    "error": f"This folder cannot be read: {e.strerror}"}
        key = lambda item: item["name"].lower()
        return {"dir": folder, "parent": os.path.dirname(folder), "dirs": sorted(dirs, key=key),
                "files": sorted(files, key=key), "error": None}


class Handler(BaseHTTPRequestHandler):
    server_version = "AirScribe"
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", kind="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def fail(self, code, message):
        self.reply(code, {"error": message})

    def allowed(self, url):
        """Only this computer's own page may talk to the app."""
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.fail(403, "Wrong host")
            return False
        if url.path.startswith("/api/"):
            given = self.headers.get("X-Token") or parse_qs(url.query).get("t", [""])[0]
            if not secrets.compare_digest(given.encode(), self.server.token.encode()):
                self.fail(403, "This page is out of date. Open the address AirScribe printed.")
                return False
        return True

    def send_file(self, path, kind, download=None):
        size = os.path.getsize(path)
        start, end, code, headers = 0, size - 1, 200, {"Accept-Ranges": "bytes"}
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2]) if m[2] else end, end)
            else:
                start = max(0, size - int(m[2]))
            if start > end:
                return self.reply(416, headers={"Content-Range": f"bytes */{size}"})
            code, headers["Content-Range"] = 206, f"bytes {start}-{end}/{size}"
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{download}"'
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                block = f.read(min(left, 1 << 16))
                if not block:
                    break
                try:
                    self.wfile.write(block)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(block)

    def do_GET(self):
        url = urlparse(self.path)
        if not self.allowed(url):
            return
        app = self.server.app
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path in STATIC:
            name, kind = STATIC[url.path]
            return self.send_file(os.path.join(WEB, name), kind)
        if url.path == "/api/info":
            return self.reply(200, {"version": __version__, "home": os.path.expanduser("~"),
                                    "presets": record.PRESETS, "can_record": bool(shutil.which("rtl_sdr")),
                                    "decoders": [{"key": d.key, "label": d.label, "hint": d.hint}
                                                 for d in REGISTRY]})
        if url.path == "/api/status":
            return self.reply(200, app.status())
        if url.path == "/api/browse":
            return self.reply(200, app.browse(query.get("dir")))
        if url.path == "/api/waterfall":
            png = os.path.join(app.home, "current_waterfall.png")
            if app.analysis and os.path.isfile(png):
                return self.send_file(png, "image/png")
        session = app.session
        if session and url.path in ("/api/file", "/api/report"):
            name = "report.html" if url.path == "/api/report" else query.get("name", "")
            path = os.path.join(session["folder"], name)
            if name and name == os.path.basename(name) and os.path.isfile(path):
                kind = TYPES.get(os.path.splitext(name)[1], "application/octet-stream")
                download = "airscribe-report.html" if url.path == "/api/report" else None
                return self.send_file(path, kind, download)
        self.fail(404, "Not found")

    def do_POST(self):
        url = urlparse(self.path)
        if not self.allowed(url):
            return
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.fail(415, "Expected JSON")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 1_000_000:
                raise ValueError
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.fail(400, "The request could not be read")
        app = self.server.app
        if url.path == "/api/open":
            path, over = str(body.get("path", "")), body.get("overrides") or {}
            job = lambda: app.open(path, over if isinstance(over, dict) else {})
        elif url.path == "/api/record":
            job = lambda: app.record(body)
        elif url.path == "/api/decode":
            if not app.rec or not app.analysis:
                return self.fail(409, "Open a recording first")
            enabled, options = body.get("enabled") or [], body.get("options") or {}
            if not isinstance(enabled, list) or not isinstance(options, dict):
                return self.fail(400, "The request could not be read")
            job = lambda: app.decode(enabled, options)
        else:
            return self.fail(404, "Not found")
        if not app.start(job):
            return self.fail(409, "Please wait for the current job to finish")
        self.reply(202, {"ok": True})


def make_server(port=0, home=None):
    home = home or os.environ.get("AIRSCRIBE_HOME") or os.path.expanduser("~/AirScribe")
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.app, server.token = App(home), secrets.token_urlsafe(24)
    return server, server.token


def serve(port=0, open_browser=True):
    server, token = make_server(port)
    address = f"http://127.0.0.1:{server.server_address[1]}/#{token}"
    print(f"AirScribe is running.\n\n  {address}\n\nPress Ctrl+C to stop.", flush=True)
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
