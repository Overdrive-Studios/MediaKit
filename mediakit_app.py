#!/usr/bin/env python3
"""
mediakit_app.py - MediaKit desktop app.

The window is a native Mac window (WebKit) showing the page in web/index.html.
Python does the work: downloads with yt-dlp, conversions with ffmpeg.

Run from source (needs: pip install pywebview yt-dlp, plus ffmpeg):
    python mediakit_app.py

Packaged as a Mac app, yt-dlp and ffmpeg are bundled inside the app, and
yt-dlp is refreshed from its GitHub releases so downloads keep working.
"""

import os
import queue
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import webview

import mediakit as mk  # shared format tables

if getattr(sys, "frozen", False):
    BASE = Path(sys._MEIPASS)
    # Put bundled ffmpeg first on PATH so yt-dlp and the converter both find it.
    os.environ["PATH"] = str(BASE) + os.pathsep + os.environ.get("PATH", "")
else:
    BASE = Path(__file__).resolve().parent

WEB_INDEX = BASE / "web" / "index.html"
YTDLP_LATEST = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos"
UPDATE_EVERY_SECONDS = 24 * 60 * 60
YTDLP_VIDEO = ["mp4", "mkv", "webm", "mov"]
PROGRESS = re.compile(r"\[download\]\s+([\d.]+)%")


# ---- yt-dlp location and updates -------------------------------------------

def user_ytdlp_path():
    """Where the refreshed yt-dlp is stored (Mac)."""
    return Path.home() / "Library" / "Application Support" / "MediaKit" / "yt-dlp"


def ytdlp_command():
    """The program to run: the refreshed copy if there is one, else the bundled one."""
    updated = user_ytdlp_path()
    if updated.exists():
        return [str(updated)]
    if getattr(sys, "frozen", False):
        return [str(BASE / "yt-dlp")]
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    return [sys.executable, "-m", "yt_dlp"]


def ytdlp_version():
    try:
        r = subprocess.run(ytdlp_command() + ["--version"], capture_output=True, text=True, timeout=60)
        return r.stdout.strip() or "not found"
    except Exception:
        return "not found"


def _ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def update_ytdlp(log):
    """Download the latest yt-dlp and keep it only if it runs."""
    dest = user_ytdlp_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name("yt-dlp.part")

    log("Checking for the latest yt-dlp...")
    with urllib.request.urlopen(YTDLP_LATEST, timeout=60, context=_ssl_context()) as resp, \
            open(part, "wb") as f:
        shutil.copyfileobj(resp, f)
    part.chmod(0o755)

    result = subprocess.run([str(part), "--version"], capture_output=True, text=True, timeout=120)
    version = result.stdout.strip()
    if not version:
        part.unlink(missing_ok=True)
        raise RuntimeError("the downloaded yt-dlp did not run")
    os.replace(part, dest)
    log(f"yt-dlp is up to date: {version}")


def update_due():
    dest = user_ytdlp_path()
    return not dest.exists() or time.time() - dest.stat().st_mtime > UPDATE_EVERY_SECONDS


def auto_update(api):
    """Quietly refresh yt-dlp on launch, at most once a day."""
    if not update_due():
        return
    try:
        update_ytdlp(api._log)
    except Exception as e:
        api._log(f"Could not update yt-dlp automatically: {e}")


# ---- running yt-dlp and ffmpeg ---------------------------------------------

def build_ytdlp_args(url, kind, fmt, quality, bitrate, playlist, out):
    args = [
        "--newline",
        "--retries", "3",
        "--fragment-retries", "3",
        "-o", str(out / "%(title).100s [%(id)s].%(ext)s"),
        "--yes-playlist" if playlist else "--no-playlist",
    ]
    if kind == "video":
        if quality == "Best":
            fmt_expr = "bestvideo+bestaudio/best"
        else:
            h = int(quality)
            fmt_expr = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
        args += ["-f", fmt_expr, "--merge-output-format", fmt]
    else:
        args += ["-f", "bestaudio/best", "-x", "--audio-format", mk.YTDLP_AUDIO_CODEC[fmt]]
        if fmt in mk.LOSSY_AUDIO:
            args += ["--audio-quality", bitrate.upper()]  # e.g. 192K
    args.append(url)
    return args


def run_ytdlp(args, progress, log):
    proc = subprocess.Popen(ytdlp_command() + args, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    last = ""
    for raw in proc.stdout:
        line = raw.strip()
        if not line:
            continue
        m = PROGRESS.match(line)
        if m:
            progress(float(m.group(1)), re.sub(r"^\[download\]\s+", "", line))
            continue
        if line.startswith(("[ExtractAudio]", "[Merger]", "[FixupM4a]")):
            progress(None, "Processing with ffmpeg...")
        log(line)
        last = line
    if proc.wait() != 0:
        raise RuntimeError(last or "yt-dlp failed")


# ---- the object the page talks to -------------------------------------------

class Api:
    """Every public method here can be called from the page."""

    def __init__(self):
        self.events = queue.Queue()
        self.busy = False
        self.window = None
        self.out_dir = str(Path.home() / "Downloads" / "MediaKit")

    # Internal helpers (not exposed to the page)

    def _log(self, text):
        self.events.put({"type": "log", "text": text})

    def _run_job(self, kind, title, fn, *args):
        if self.busy:
            return {"ok": False, "error": "Wait for the current job to finish."}
        self.busy = True
        job_id = uuid.uuid4().hex

        def job(**fields):
            self.events.put({"type": "job", "id": job_id, "kind": kind, "title": title, **fields})

        def progress(pct=None, detail=None):
            job(status="running", pct=pct, detail=detail or "")

        def run():
            try:
                result = fn(progress, *args)
                job(status="done", pct=100, detail=result or "Done")
            except Exception as e:
                job(status="error", pct=None, detail=str(e))
            finally:
                self.busy = False

        job(status="running", pct=None, detail="Starting...")
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def _do_download(self, progress, url, kind, fmt, quality, bitrate, playlist):
        if shutil.which("ffmpeg") is None:
            raise RuntimeError("ffmpeg not found. Install it, or reinstall MediaKit.")
        out = Path(self.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        self._log(f"Starting: {url}")
        args = build_ytdlp_args(url, kind, fmt, quality, bitrate, playlist, out)
        run_ytdlp(args, progress, self._log)
        return f"Saved to {out}"

    def _do_convert(self, progress, src, fmt, bitrate):
        if shutil.which("ffmpeg") is None:
            raise RuntimeError("ffmpeg not found. Install it, or reinstall MediaKit.")
        if fmt in mk.VIDEO_OUT:
            codec = list(mk.VIDEO_OUT[fmt])
        else:
            codec = ["-vn"] + mk.AUDIO_OUT[fmt]
        if bitrate and fmt not in {"wav", "flac"}:
            codec += ["-b:a", bitrate]

        out = Path(self.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        dst = out / f"{src.stem}.{fmt}"
        if dst.resolve() == src.resolve():
            dst = out / f"{src.stem}_converted.{fmt}"

        progress(None, f"Converting to {fmt}...")
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), *codec, str(dst)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            lines = result.stderr.strip().splitlines()
            raise RuntimeError(f"ffmpeg failed: {lines[-1] if lines else 'unknown error'}")
        return f"Saved to {dst}"

    def _do_update(self, progress):
        update_ytdlp(self._log)
        return f"yt-dlp {ytdlp_version()}"

    # Called from the page

    def get_state(self):
        return {
            "outDir": self.out_dir,
            "ytdlp": ytdlp_version(),
            "ffmpeg": shutil.which("ffmpeg") is not None,
            "formats": {
                "video": YTDLP_VIDEO,
                "audio": list(mk.YTDLP_AUDIO_CODEC),
                "convert": list(mk.VIDEO_OUT) + list(mk.AUDIO_OUT),
            },
            "heights": ["Best", "2160", "1440", "1080", "720", "480"],
            "bitrates": ["128k", "192k", "256k", "320k"],
        }

    def poll(self):
        items = []
        try:
            while True:
                items.append(self.events.get_nowait())
        except queue.Empty:
            pass
        return items

    def download(self, url, kind, fmt, quality, bitrate, playlist):
        url = (url or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "error": "Paste a full link starting with https://"}
        short = url if len(url) <= 70 else url[:67] + "..."
        return self._run_job("download", short, self._do_download,
                             url, kind, fmt, quality, bitrate, playlist)

    def convert(self, src, fmt, bitrate):
        path = Path(src or "")
        if not path.is_file():
            return {"ok": False, "error": "Choose a file that exists."}
        return self._run_job("convert", f"Convert {path.name}", self._do_convert,
                             path, fmt, bitrate or None)

    def start_update(self):
        return self._run_job("update", "Update yt-dlp", self._do_update)

    def pick_folder(self):
        result = self.window.create_file_dialog(webview.FOLDER_DIALOG, directory=self.out_dir)
        if result:
            self.out_dir = result[0]
            return self.out_dir
        return None

    def pick_file(self):
        result = self.window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=False,
            file_types=("Media files (*.mp4;*.mov;*.mkv;*.webm;*.avi;*.mp3;*.m4a;*.aac;*.wav;*.flac;*.ogg;*.opus)",))
        return result[0] if result else None


def main():
    api = Api()
    window = webview.create_window(
        "MediaKit", url=str(WEB_INDEX), js_api=api,
        width=780, height=880, min_size=(660, 640), background_color="#f4f4f6",
    )
    api.window = window
    threading.Thread(target=auto_update, args=(api,), daemon=True).start()
    webview.start()


if __name__ == "__main__":
    main()
