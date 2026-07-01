#!/usr/bin/env python3
"""Download a video via yt-dlp, or resolve a local file path.

Also fetches subtitles (manual first, then auto-generated) in VTT format so
transcribe.py can parse them without needing Whisper.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse


VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv"}


def is_url(source: str) -> bool:
    if source.startswith("-"):
        return False
    parsed = urlparse(source)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def resolve_local(path: str) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise SystemExit(f"File not found: {p}")
    if p.suffix.lower() not in VIDEO_EXTS:
        print(
            f"[watch] warning: {p.suffix} is not a known video extension, proceeding anyway",
            file=sys.stderr,
        )
    return {
        "video_path": str(p),
        "subtitle_path": None,
        "info": {"title": p.name, "url": str(p)},
        "downloaded": False,
    }


def _pick_subtitle(out_dir: Path) -> Path | None:
    candidates = sorted(out_dir.glob("video*.vtt"))
    if not candidates:
        return None
    preferred = [c for c in candidates if ".en" in c.name]
    return preferred[0] if preferred else candidates[0]


def _pick_video(out_dir: Path) -> Path | None:
    for ext in (".mp4", ".mkv", ".webm", ".mov"):
        for candidate in out_dir.glob(f"video*{ext}"):
            return candidate
    for candidate in out_dir.glob("video.*"):
        if candidate.suffix.lower() in VIDEO_EXTS:
            return candidate
    return None


# YouTube increasingly blocks the default web client (SABR streaming / "page
# needs to be reloaded" / HTTP 403) unless a PO token is supplied. Falling back
# to the mobile/TV player clients bypasses this without any login. We try each
# in turn until a video file lands. Empty string = yt-dlp's default clients.
_YT_CLIENT_STRATEGIES = [
    "",
    "youtube:player_client=android",
    "youtube:player_client=ios",
    "youtube:player_client=tv",
    "youtube:player_client=web_safari",
]


def download_url(url: str, out_dir: Path) -> dict:
    if shutil.which("yt-dlp") is None:
        raise SystemExit("yt-dlp is not installed. Install with: brew install yt-dlp")

    out_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(out_dir / "video.%(ext)s")

    def base_cmd(extractor_args: str) -> list[str]:
        cmd = [
            "yt-dlp",
            "-N", "8",
            "-f", "bv*[height<=720]+ba/b[height<=720]/bv+ba/b",
            "--merge-output-format", "mp4",
            "--write-info-json",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs", "en,en-US,en-GB,en-orig",
            "--sub-format", "vtt",
            "--convert-subs", "vtt",
            "--no-playlist",
            "--ignore-errors",
            "-o", output_template,
        ]
        if extractor_args:
            cmd += ["--extractor-args", extractor_args]
        cmd += ["--", url]
        return cmd

    # yt-dlp may exit non-zero if a subtitle variant fails (e.g. 429) even when
    # the video itself downloaded fine. Treat "video file present" as success.
    result = None
    video = None
    for i, strategy in enumerate(_YT_CLIENT_STRATEGIES):
        if strategy:
            print(f"[watch] retrying yt-dlp with {strategy}…", file=sys.stderr)
        result = subprocess.run(base_cmd(strategy), stdout=sys.stderr, stderr=sys.stderr)
        video = _pick_video(out_dir)
        if video is not None:
            break

    if video is None:
        raise SystemExit(
            f"yt-dlp did not produce a video file in {out_dir} "
            f"(tried {len(_YT_CLIENT_STRATEGIES)} player clients; "
            f"last exit {result.returncode if result else '?'})"
        )

    subtitle = _pick_subtitle(out_dir)
    info_path = out_dir / "video.info.json"
    info: dict = {}
    if info_path.exists():
        try:
            raw = json.loads(info_path.read_text(encoding="utf-8"))
            info = {
                "title": raw.get("title"),
                "uploader": raw.get("uploader") or raw.get("channel"),
                "duration": raw.get("duration"),
                "url": raw.get("webpage_url") or url,
            }
        except Exception as exc:
            print(f"[watch] info.json parse failed: {exc}", file=sys.stderr)
            info = {"url": url}

    return {
        "video_path": str(video),
        "subtitle_path": str(subtitle) if subtitle else None,
        "info": info or {"url": url},
        "downloaded": True,
    }


def download(source: str, out_dir: Path) -> dict:
    if is_url(source):
        return download_url(source, out_dir)
    return resolve_local(source)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: download.py <url-or-path> <out-dir>", file=sys.stderr)
        raise SystemExit(2)
    result = download(sys.argv[1], Path(sys.argv[2]))
    print(json.dumps(result, indent=2))
