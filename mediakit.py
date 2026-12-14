#!/usr/bin/env python3
"""
mediakit.py - download and convert video and audio from one command-line tool.

Setup:
    pip install -U yt-dlp
    Install ffmpeg and make sure `ffmpeg` runs from your terminal.
        Windows: winget install ffmpeg
        macOS:   brew install ffmpeg
        Linux:   sudo apt install ffmpeg

Examples:
    python mediakit.py download "https://www.youtube.com/watch?v=XXXX" -t video -q 1080
    python mediakit.py download "https://www.facebook.com/.../videos/..." -t audio -f mp3
    python mediakit.py convert clip.mov -f mp4
    python mediakit.py convert song.wav -f mp3 -b 320k
    python mediakit.py convert video.mp4 -f mp3

Only download content you own, have permission to use, or that is licensed
for download. Each platform's terms of service still apply.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import yt_dlp
    from yt_dlp.utils import DownloadError
except ImportError:
    yt_dlp = None
    DownloadError = Exception

# ---- format tables -------------------------------------------------------

VIDEO_OUT = {
    # output format: ffmpeg codec options
    "mp4":  ["-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac"],
    "mkv":  ["-c:v", "libx264", "-crf", "23", "-c:a", "aac"],
    "mov":  ["-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-c:a", "libopus"],
    "avi":  ["-c:v", "mpeg4", "-q:v", "4", "-c:a", "mp3"],
    "m4v":  ["-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac"],
    "flv":  ["-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac"],
    "ts":   ["-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac"],
    "wmv":  ["-c:v", "wmv2", "-q:v", "5", "-c:a", "wmav2"],
}

AUDIO_OUT = {
    "mp3":  ["-c:a", "libmp3lame"],
    "m4a":  ["-c:a", "aac"],
    "aac":  ["-c:a", "aac"],
    "ogg":  ["-c:a", "libvorbis"],
    "opus": ["-c:a", "libopus"],
    "flac": ["-c:a", "flac"],
    "wav":  ["-c:a", "pcm_s16le"],
    "aiff": ["-c:a", "pcm_s16be"],
    "wma":  ["-c:a", "wmav2"],
}

LOSSY_AUDIO = {"mp3", "m4a", "aac", "ogg", "opus", "wma"}

# Names yt-dlp's audio extractor expects, keyed by our format names
YTDLP_AUDIO_CODEC = {
    "mp3": "mp3", "m4a": "m4a", "aac": "aac", "ogg": "vorbis",
    "opus": "opus", "flac": "flac", "wav": "wav",
}
YTDLP_VIDEO_OUT = {"mp4", "mkv", "webm", "mov"}


# ---- helpers -------------------------------------------------------------

def require_ffmpeg():
    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg not found. Install it and make sure it is on your PATH.")


# ---- download ------------------------------------------------------------

def cmd_download(args):
    if yt_dlp is None:
        sys.exit("yt-dlp is not installed. Run: pip install -U yt-dlp")
    require_ffmpeg()

    fmt = (args.format or ("mp4" if args.type == "video" else "mp3")).lower().lstrip(".")
    if args.type == "video" and fmt not in YTDLP_VIDEO_OUT:
        sys.exit(f"Video download format must be one of: {', '.join(sorted(YTDLP_VIDEO_OUT))}")
    if args.type == "audio" and fmt not in YTDLP_AUDIO_CODEC:
        sys.exit(f"Audio download format must be one of: {', '.join(YTDLP_AUDIO_CODEC)}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    opts = {
        "outtmpl": str(out_dir / "%(title).100s [%(id)s].%(ext)s"),
        "noplaylist": not args.playlist,
        "retries": 3,
        "fragment_retries": 3,
    }

    if args.type == "video":
        if args.quality:
            h = args.quality
            opts["format"] = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
        else:
            opts["format"] = "bestvideo+bestaudio/best"
        opts["merge_output_format"] = fmt
    else:
        opts["format"] = "bestaudio/best"
        pp = {"key": "FFmpegExtractAudio", "preferredcodec": YTDLP_AUDIO_CODEC[fmt]}
        if fmt in LOSSY_AUDIO:
            pp["preferredquality"] = str(args.bitrate).rstrip("kK")
        opts["postprocessors"] = [pp]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([args.url])
    except DownloadError:
        sys.exit("Download failed. If this is a YouTube or Facebook link, "
                 "update yt-dlp first: pip install -U yt-dlp")

    print(f"Saved to: {out_dir.resolve()}")


# ---- convert -------------------------------------------------------------

def cmd_convert(args):
    require_ffmpeg()
    src = Path(args.input)
    if not src.is_file():
        sys.exit(f"File not found: {src}")

    fmt = args.format.lower().lstrip(".")
    if fmt in VIDEO_OUT:
        codec_args = list(VIDEO_OUT[fmt])
    elif fmt in AUDIO_OUT:
        codec_args = ["-vn"] + AUDIO_OUT[fmt]   # drop any video stream
    else:
        sys.exit("Unsupported format.\n"
                 f"  Video: {', '.join(VIDEO_OUT)}\n"
                 f"  Audio: {', '.join(AUDIO_OUT)}")

    if args.bitrate and fmt not in {"wav", "flac"}:
        codec_args += ["-b:a", args.bitrate]

    out_dir = Path(args.out) if args.out else src.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"{src.stem}.{fmt}"
    if dst.resolve() == src.resolve():
        dst = out_dir / f"{src.stem}_converted.{fmt}"

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(src), *codec_args, str(dst)]
    print("Converting...")
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError:
        sys.exit("ffmpeg failed. The input may be missing a stream this format needs.")

    print(f"Saved: {dst.resolve()}")


# ---- CLI -----------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="Download and convert video and audio.")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("download", help="Download from YouTube, Facebook and other supported sites")
    d.add_argument("url", help="Link to the video or audio page")
    d.add_argument("-t", "--type", choices=["video", "audio"], default="video")
    d.add_argument("-f", "--format",
                   help="Output format. Video: mp4, mkv, webm. "
                        "Audio: mp3, m4a, aac, ogg, opus, flac, wav")
    d.add_argument("-q", "--quality", type=int,
                   help="Maximum video height, e.g. 720 or 1080")
    d.add_argument("-b", "--bitrate", default="192k",
                   help="Audio bitrate for lossy formats, e.g. 192k or 320k")
    d.add_argument("-o", "--out", default="downloads", help="Output folder")
    d.add_argument("--playlist", action="store_true", help="Download the whole playlist")
    d.set_defaults(func=cmd_download)

    c = sub.add_parser("convert", help="Convert a local video or audio file")
    c.add_argument("input", help="File to convert")
    c.add_argument("-f", "--format", required=True,
                   help="Target format, e.g. mp4, mov, mp3, m4a, wav")
    c.add_argument("-b", "--bitrate", default=None,
                   help="Audio bitrate, e.g. 192k or 320k")
    c.add_argument("-o", "--out", help="Output folder (default: same as input file)")
    c.set_defaults(func=cmd_convert)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
