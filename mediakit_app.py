#!/usr/bin/env python3
"""
mediakit_app.py - desktop window for downloading and converting media.

Put this file in the same folder as mediakit.py, then run:
    python mediakit_app.py

Needs yt-dlp and ffmpeg (see the setup steps in mediakit.py).
Tkinter comes with Python on Windows and macOS. On Debian/Ubuntu:
    sudo apt install python3-tk
"""

import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

import mediakit as mk  # shared format tables

# When packaged as a Mac app, ffmpeg is bundled inside it. Put that folder
# first on PATH so yt-dlp and the converter both find it.
if getattr(sys, "frozen", False):
    os.environ["PATH"] = sys._MEIPASS + os.pathsep + os.environ.get("PATH", "")

try:
    import yt_dlp
    from yt_dlp.utils import DownloadError
except ImportError:
    yt_dlp = None
    DownloadError = Exception


class _QueueLogger:
    """Sends yt-dlp messages to the log window."""

    def __init__(self, q):
        self.q = q

    def debug(self, msg):
        if not msg.startswith("[debug]"):
            self.q.put(("log", msg))

    def info(self, msg):
        self.q.put(("log", msg))

    def warning(self, msg):
        self.q.put(("log", "Warning: " + msg))

    def error(self, msg):
        self.q.put(("log", "Error: " + msg))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("MediaKit")
        self.geometry("720x600")
        self.minsize(640, 540)

        self.log_q = queue.Queue()
        self.busy = False
        self.out_dir = tk.StringVar(value=str(Path.home() / "Downloads" / "MediaKit"))
        self.status = tk.StringVar(value="Ready")

        self._build_ui()
        self.after(100, self._drain)

    # ---- layout ----------------------------------------------------------

    def _build_ui(self):
        nb = ttk.Notebook(self)
        nb.pack(fill="x", padx=10, pady=(10, 4))
        dl_tab = ttk.Frame(nb, padding=12)
        cv_tab = ttk.Frame(nb, padding=12)
        nb.add(dl_tab, text="Download")
        nb.add(cv_tab, text="Convert")
        self._build_download(dl_tab)
        self._build_convert(cv_tab)

        bottom = ttk.Frame(self, padding=(10, 4))
        bottom.pack(fill="x")
        ttk.Label(bottom, text="Save to:").pack(side="left")
        ttk.Entry(bottom, textvariable=self.out_dir).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(bottom, text="Browse...", command=self._pick_folder).pack(side="left")

        self.log = scrolledtext.ScrolledText(self, height=12, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, padx=10, pady=6)

        ttk.Label(self, textvariable=self.status, anchor="w", padding=(10, 0, 10, 8)).pack(fill="x")

    def _build_download(self, f):
        f.columnconfigure(1, weight=1)
        self.url_var = tk.StringVar()
        self.kind = tk.StringVar(value="video")
        self.dl_fmt = tk.StringVar(value="mp4")
        self.quality = tk.StringVar(value="Best")
        self.bitrate = tk.StringVar(value="192k")
        self.playlist = tk.BooleanVar(value=False)

        ttk.Label(f, text="Link:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=self.url_var).grid(row=0, column=1, columnspan=3, sticky="ew", pady=4)

        ttk.Label(f, text="Type:").grid(row=1, column=0, sticky="w", pady=4)
        kinds = ttk.Frame(f)
        kinds.grid(row=1, column=1, columnspan=3, sticky="w")
        ttk.Radiobutton(kinds, text="Video", value="video", variable=self.kind,
                        command=self._on_kind).pack(side="left")
        ttk.Radiobutton(kinds, text="Audio", value="audio", variable=self.kind,
                        command=self._on_kind).pack(side="left", padx=12)

        ttk.Label(f, text="Format:").grid(row=2, column=0, sticky="w", pady=4)
        self.dl_fmt_box = ttk.Combobox(f, textvariable=self.dl_fmt, state="readonly", width=10,
                                       values=["mp4", "mkv", "webm"])
        self.dl_fmt_box.grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(f, text="Max height:").grid(row=2, column=2, sticky="e", padx=(12, 4))
        self.quality_box = ttk.Combobox(f, textvariable=self.quality, state="readonly", width=8,
                                        values=["Best", "2160", "1440", "1080", "720", "480"])
        self.quality_box.grid(row=2, column=3, sticky="w")

        ttk.Label(f, text="Audio bitrate:").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self.bitrate, state="readonly", width=8,
                     values=["128k", "192k", "256k", "320k"]).grid(row=3, column=1, sticky="w", pady=4)
        ttk.Checkbutton(f, text="Whole playlist", variable=self.playlist).grid(
            row=3, column=2, columnspan=2, sticky="w")

        self.dl_btn = ttk.Button(f, text="Download", command=self._on_download)
        self.dl_btn.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(12, 0))

    def _build_convert(self, f):
        f.columnconfigure(1, weight=1)
        self.src_var = tk.StringVar()
        self.conv_fmt = tk.StringVar(value="mp4")
        self.conv_bitrate = tk.StringVar(value="Default")

        ttk.Label(f, text="File:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=self.src_var).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Button(f, text="Browse...", command=self._pick_file).grid(row=0, column=2, padx=(6, 0))

        ttk.Label(f, text="Convert to:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self.conv_fmt, state="readonly", width=10,
                     values=list(mk.VIDEO_OUT) + list(mk.AUDIO_OUT)).grid(
            row=1, column=1, sticky="w", pady=4)

        ttk.Label(f, text="Audio bitrate:").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self.conv_bitrate, state="readonly", width=8,
                     values=["Default", "128k", "192k", "256k", "320k"]).grid(
            row=2, column=1, sticky="w", pady=4)

        self.conv_btn = ttk.Button(f, text="Convert", command=self._on_convert)
        self.conv_btn.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(12, 0))

    # ---- UI handlers -----------------------------------------------------

    def _on_kind(self):
        if self.kind.get() == "video":
            self.dl_fmt_box["values"] = ["mp4", "mkv", "webm"]
            self.dl_fmt.set("mp4")
            self.quality_box.configure(state="readonly")
        else:
            self.dl_fmt_box["values"] = list(mk.YTDLP_AUDIO_CODEC)
            self.dl_fmt.set("mp3")
            self.quality_box.configure(state="disabled")

    def _pick_folder(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get() or str(Path.home()))
        if d:
            self.out_dir.set(d)

    def _pick_file(self):
        f = filedialog.askopenfilename(title="Choose a video or audio file")
        if f:
            self.src_var.set(f)

    def _on_download(self):
        url = self.url_var.get().strip()
        if not url.startswith(("http://", "https://")):
            messagebox.showwarning("MediaKit", "Paste a full link starting with https://")
            return
        self._start(self._do_download, url, self.kind.get(), self.dl_fmt.get(),
                    self.quality.get(), self.bitrate.get(), self.playlist.get(),
                    Path(self.out_dir.get()))

    def _on_convert(self):
        src = Path(self.src_var.get().strip())
        if not src.is_file():
            messagebox.showwarning("MediaKit", "Choose a file that exists.")
            return
        bitrate = None if self.conv_bitrate.get() == "Default" else self.conv_bitrate.get()
        self._start(self._do_convert, src, self.conv_fmt.get(), bitrate, Path(self.out_dir.get()))

    # ---- background work ------------------------------------------------

    def _start(self, fn, *args):
        if self.busy:
            messagebox.showinfo("MediaKit", "Please wait for the current job to finish.")
            return
        self.busy = True
        self._set_buttons(False)
        self.status.set("Working...")

        def run():
            try:
                fn(*args)
            except Exception as e:  # show any failure in the log, keep the app running
                self.log_q.put(("log", f"Error: {e}"))
            finally:
                self.log_q.put(("end", None))

        threading.Thread(target=run, daemon=True).start()

    def _set_buttons(self, enabled):
        state = "normal" if enabled else "disabled"
        self.dl_btn.configure(state=state)
        self.conv_btn.configure(state=state)

    def _progress_hook(self, d):
        if d.get("status") == "downloading":
            pct = d.get("_percent_str", "").strip()
            speed = d.get("_speed_str", "").strip()
            self.log_q.put(("status", f"Downloading {pct}  {speed}"))
        elif d.get("status") == "finished":
            self.log_q.put(("status", "Processing with ffmpeg..."))

    def _do_download(self, url, kind, fmt, quality, bitrate, playlist, out):
        if yt_dlp is None:
            raise RuntimeError("yt-dlp is not installed. Run: pip install -U yt-dlp")
        if shutil.which("ffmpeg") is None:
            raise RuntimeError("ffmpeg not found. Install it and add it to your PATH.")

        out.mkdir(parents=True, exist_ok=True)
        opts = {
            "outtmpl": str(out / "%(title).100s [%(id)s].%(ext)s"),
            "noplaylist": not playlist,
            "retries": 3,
            "fragment_retries": 3,
            "logger": _QueueLogger(self.log_q),
            "progress_hooks": [self._progress_hook],
        }
        if kind == "video":
            if quality == "Best":
                opts["format"] = "bestvideo+bestaudio/best"
            else:
                h = int(quality)
                opts["format"] = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
            opts["merge_output_format"] = fmt
        else:
            opts["format"] = "bestaudio/best"
            pp = {"key": "FFmpegExtractAudio", "preferredcodec": mk.YTDLP_AUDIO_CODEC[fmt]}
            if fmt in mk.LOSSY_AUDIO:
                pp["preferredquality"] = bitrate.rstrip("kK")
            opts["postprocessors"] = [pp]

        self.log_q.put(("log", f"Starting: {url}"))
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except DownloadError:
            raise RuntimeError("Download failed. Check the link, or run: pip install -U yt-dlp")
        self.log_q.put(("log", f"Saved to: {out.resolve()}"))

    def _do_convert(self, src, fmt, bitrate, out):
        if shutil.which("ffmpeg") is None:
            raise RuntimeError("ffmpeg not found. Install it and add it to your PATH.")

        if fmt in mk.VIDEO_OUT:
            codec = list(mk.VIDEO_OUT[fmt])
        else:
            codec = ["-vn"] + mk.AUDIO_OUT[fmt]
        if bitrate and fmt not in {"wav", "flac"}:
            codec += ["-b:a", bitrate]

        out.mkdir(parents=True, exist_ok=True)
        dst = out / f"{src.stem}.{fmt}"
        if dst.resolve() == src.resolve():
            dst = out / f"{src.stem}_converted.{fmt}"

        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
               "-i", str(src), *codec, str(dst)]
        self.log_q.put(("status", "Converting..."))
        self.log_q.put(("log", f"Converting {src.name} to {fmt}"))
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            lines = result.stderr.strip().splitlines()
            detail = lines[-1] if lines else "unknown error"
            raise RuntimeError(f"ffmpeg failed: {detail}")
        self.log_q.put(("log", f"Saved: {dst.resolve()}"))

    # ---- main-thread queue pump ----------------------------------------

    def _drain(self):
        try:
            while True:
                kind, payload = self.log_q.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "status":
                    self.status.set(payload)
                elif kind == "end":
                    self.busy = False
                    self._set_buttons(True)
                    self.status.set("Ready")
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def _append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")


if __name__ == "__main__":
    App().mainloop()
