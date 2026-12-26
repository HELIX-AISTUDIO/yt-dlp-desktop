# -*- coding: utf-8 -*-
"""Safe media file launch (whitelist extensions only) and graceful live stream recording stop."""
from __future__ import annotations

import ctypes
import json
import os
import re
import signal
import time
from pathlib import Path

from core.choices import canonical_sections

# Only allow opening passive media / subtitle / cover files directly; NEVER executables/scripts/shortcuts.
SAFE_MEDIA_OPEN_EXTS = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv",
    ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".flac", ".wav", ".wma",
    ".srt", ".vtt", ".ass", ".ssa", ".lrc",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp",
})


def sidecar_output(payload, mode, output_dir):
    """Return a real file reported by this yt-dlp run, never a guessed video stem."""
    extensions = {"subs": {".srt"}, "thumb": {".jpg", ".jpeg"}}.get(mode)
    if not extensions:
        return ""
    try:
        paths = json.loads(payload)
        root = Path(output_dir).resolve()
    except (ValueError, TypeError, OSError, RuntimeError):
        return ""
    if not isinstance(paths, list):
        return ""
    for raw in paths:
        if not isinstance(raw, str) or not raw:
            continue
        try:
            path = (root / raw).resolve()
            if (path.is_relative_to(root) and path.suffix.lower() in extensions
                    and path.is_file() and path.stat().st_size > 0):
                return str(path)
        except (ValueError, OSError, RuntimeError):
            continue
    return ""


def variant_template(template, mode, sections, audio_format, *, editing=False, chapter="", duplicate="", preset=""):
    """Keep clips and audio conversion inputs separate from full-length video files."""
    tags = []
    if mode == "audio":
        tags.append("M4A" if audio_format == "m4a" else "MP3")
    elif mode == "video" and editing:
        tags.append("剪辑")
    if preset:
        tags.append(preset)
    if chapter:
        clean = re.sub(r'[\\/:*?"<>|%\x00-\x1f]+', "_", chapter).replace("..", "_")
        tags.append(clean.strip(" .")[:28])
    if sections and mode in ("video", "audio"):
        tags.append(canonical_sections(sections).replace("-", "_").replace(":", "-").replace(".", "-"))
    if duplicate:
        tags.append("副本-" + duplicate)
    if not tags:
        return template
    suffix = " [" + " ".join(tags) + "]"
    stem, dot, ext = template.rpartition(".")
    if dot and (ext == "%(ext)s" or "." + ext.lower() in SAFE_MEDIA_OPEN_EXTS):
        return stem + suffix + dot + ext
    return template + suffix + ".%(ext)s"


def validate_safe_media_path(raw_path: str) -> tuple[bool, Path | None, str]:
    """Validate that raw_path points to an existing regular file with an allowed passive media extension."""
    raw = str(raw_path or "").strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        return False, None, "文件路径无效"
    try:
        p = Path(raw).resolve()
    except Exception:  # noqa: BLE001
        return False, None, "文件路径无法解析"
    if not p.is_file():
        return False, None, "原文件已不存在或已被移动"
    ext = p.suffix.lower()
    if ext not in SAFE_MEDIA_OPEN_EXTS:
        return False, None, f"出于安全考虑，不支持直接打开 {ext or '未知'} 类型文件，请使用「打开文件夹」查看"
    return True, p, ""


def stop_live_process_gracefully(proc, wait_seconds: float = 5.0, fallback_kill=None) -> bool:
    """Attempt graceful stop (CTRL_BREAK_EVENT / SIGINT) so yt-dlp/ffmpeg finalizes playable container index."""
    if proc is None:
        return True
    try:
        if proc.poll() is not None:
            return True
    except Exception:  # noqa: BLE001
        return True

    signaled = False
    try:
        if os.name == "nt":
            # Requires child created with CREATE_NEW_PROCESS_GROUP; CTRL_BREAK_EVENT asks yt-dlp/ffmpeg to finalize cleanly.
            k32 = ctypes.windll.kernel32
            k32.GenerateConsoleCtrlEvent.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
            k32.GenerateConsoleCtrlEvent.restype = ctypes.c_int
            CTRL_BREAK_EVENT = 1
            if k32.GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, int(proc.pid)):
                signaled = True
        else:
            proc.send_signal(signal.SIGINT)
            signaled = True
    except Exception:  # noqa: BLE001
        signaled = False

    if signaled:
        deadline = time.monotonic() + max(0.5, float(wait_seconds))
        while time.monotonic() < deadline:
            try:
                if proc.poll() is not None:
                    return True
            except Exception:  # noqa: BLE001
                return True
            time.sleep(0.15)

    if callable(fallback_kill):
        fallback_kill(proc)
    else:
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass
    return False
