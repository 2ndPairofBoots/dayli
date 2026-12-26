"""Import one explicitly permitted, finite YouTube excerpt into the local index."""

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit
import uuid


MAX_SECONDS = 600
MAX_BYTES = 256 * 1024**2
_busy = threading.Lock()


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 86400


def _run(tool, args, timeout, failure):
    executable = shutil.which(tool)
    if not executable:
        raise ValueError(f"{tool} is unavailable on the local server. Use local footage or manual splits.")
    try:
        # Never return downloader logs, signed media URLs or command lines to the browser.
        result = subprocess.run(
            [executable, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=timeout, check=True,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("YouTube import timed out. Try a shorter clip or local footage.") from None
    except (OSError, subprocess.CalledProcessError):
        raise ValueError(failure) from None
    return result.stdout


def _resolve(video_id):
    # Resolve only a single direct MP4. Do not let yt-dlp spawn a second downloader:
    # the FFmpeg process below has its own hard time and file-size limits.
    failure = "No accessible MP4 for this video. Use permitted local footage or manual splits."
    raw = _run("yt-dlp", [
        "--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-remote-components",
        "--no-cookies", "--no-cookies-from-browser", "--no-playlist", "--xff", "never",
        "--socket-timeout", "10", "--retries", "1", "--extractor-retries", "1",
        "--skip-download", "--dump-single-json", "--format",
        "bv*[protocol=https][ext=mp4][vcodec^=avc1][width<=1280][height<=720][fps<=60]",
        "--", "https://www.youtube.com/watch?v=" + video_id,
    ], 45, failure)
    try:
        meta = json.loads(raw)
        url = meta["url"]
        target = urlsplit(url)
        duration = meta["duration"]
        if not (
            meta["id"] == video_id and meta.get("_type", "video") == "video"
            and meta.get("availability") in ("public", "unlisted")
            and meta.get("live_status") in ("not_live", "was_live")
            and not meta.get("has_drm") and meta.get("protocol") == "https"
            and target.scheme == "https" and target.path == "/videoplayback"
            and re.fullmatch(r"[a-zA-Z0-9-]+\.googlevideo\.com", target.netloc)
            and _number(duration) and duration > 0
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError("Use one public or unlisted recording, not a live or restricted video.") from None
    return url, duration


def _fetch(url, path, start, length, at_end):
    # Stream-copy from the preceding keyframe. Retain source PTS so the normal
    # excerpt importer can perform an exact seek without guessing the GOP length.
    _run("ffmpeg", [
        "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "https,tls,tcp",
        "-rw_timeout", "15000000", "-tls_verify", "1", "-f", "mov",
        "-ss", str(start), "-t", str(length + 1), "-i", url,
        "-copyts", "-avoid_negative_ts", "disabled", "-map", "0:v:0",
        "-c:v", "copy", "-fs", str(MAX_BYTES), str(path),
    ], 120, "YouTube transfer failed. Retry or use permitted local footage.")
    if not path.is_file() or not 0 < path.stat().st_size < MAX_BYTES:
        raise ValueError("Clip empty or over 256 MiB. Select a shorter interval.")
    raw = _run("ffprobe", [
        "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
        "-show_entries", "stream=start_time,duration,nb_frames,width,height", "-of", "json",
        str(path),
    ], 15, "Cannot read the downloaded clip. Try local footage.")
    try:
        stream = json.loads(raw)["streams"][0]
        origin = float(stream["start_time"])
        span = float(stream["duration"])
        # YouTube can round the displayed full video duration up to whole seconds.
        tolerance = 1 if at_end else 0.25
        if not (
            -0.1 <= origin <= start + 0.05 and start - origin <= 30
            and length - tolerance <= origin + span - start <= length + 2
            and 2 <= int(stream["nb_frames"]) <= 61 * (length + 32)
            and 0 < stream["width"] <= 1280 and 0 < stream["height"] <= 720
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        raise ValueError("Incomplete or unsupported clip. Check the interval or use local footage.") from None
    return origin


def import_youtube(data, media, make_proxy):
    if not isinstance(data, dict) or data.get("permission") is not True:
        raise ValueError("Confirm permission to download and analyze this video.")
    video_id = data.get("videoId")
    if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Provide one valid YouTube video ID.")
    start, length = data.get("start"), data.get("duration")
    if not (_number(start) and _number(length) and 1 <= length <= MAX_SECONDS):
        raise ValueError("Choose a start in video seconds and a duration of 1–600 seconds.")
    if not _busy.acquire(blocking=False):
        raise ValueError("Another YouTube import is in progress. Try again when it finishes.")
    try:
        url, duration = _resolve(video_id)
        if duration - start < 1:
            raise ValueError("Select a start at least one second before the end of this video.")
        length = min(length, duration - start)
        with tempfile.TemporaryDirectory(dir=media) as folder:
            path = Path(folder) / "excerpt.mp4"
            origin = _fetch(url, path, start, length, at_end=length == duration - start)
            clip = make_proxy(path, uuid.uuid4().hex, None, max(0, start - origin), start + length - origin)
            for frame in clip["frames"]:
                frame["pts"] += origin
            return clip
    finally:
        _busy.release()
