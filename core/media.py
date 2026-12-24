# -*- coding: utf-8 -*-
"""Safe media file launch (whitelist extensions only) and graceful live stream recording stop."""
from __future__ import annotations

import ctypes
import os
import signal
import time
from pathlib import Path

# Only allow opening passive media / subtitle / cover files directly; NEVER executables/scripts/shortcuts.
SAFE_MEDIA_OPEN_EXTS = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv",
    ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".flac", ".wav", ".wma",
    ".srt", ".vtt", ".ass", ".ssa", ".lrc",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp",
})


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
