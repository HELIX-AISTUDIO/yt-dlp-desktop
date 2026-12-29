# -*- coding: utf-8 -*-
"""yt-dlp desktop - a minimal, self-contained desktop front-end for yt-dlp."""
from __future__ import annotations

import base64
import contextlib
import contextvars
import ctypes
try:
    import ctypes.wintypes as _wintypes
except Exception:  # noqa: BLE001
    _wintypes = None
import glob
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path

from core import channels, choices, douyin, floating, xhs

from core.errors import (
    ANSI_RE,
    ERROR_HINTS,
    LOGIN_ERROR_KEYS,
    _HEADER_SECRET_RE,
    _QUERY_SECRET_RE,
    _RESERVED_WIN_RE,
    _cleanup_partial_files,
    _parse_sections_strict,
    _redact_deep,
    _redact_text,
    _valid_proxy_url,
    _validate_filename_template,
    classify_error,
    friendly_error,
    is_login_error,
    strip_ansi,
    trim_detail,
)
from core.win32 import (
    DEFAULT_WINDOW_HEIGHT,
    DEFAULT_WINDOW_WIDTH,
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    _GUID,
    _MONITORINFO,
    _RECT,
    _clamp_window_geom,
    _configure_user32_win64,
    _detect_tun_adapters,
    _get_monitor_work_areas as _win32_get_monitor_work_areas,
    _get_system_proxy,
    _get_system_proxy_bypass,
    _host_bypasses_proxy,
    _is_loopback_proxy,
    _normalize_system_proxy_entry,
    _parse_proxy_bypass,
    _proxy_endpoint_listening,
    _read_clipboard_text,
    _set_download_sleep_guard,
    _url_host_for_bypass,
    _windows_downloads_dir,
)
from core.media import (
    SAFE_MEDIA_OPEN_EXTS,
    sidecar_output,
    stop_live_process_gracefully,
    validate_safe_media_path,
    variant_template,
)
from core.auth import (
    ONLINE_VERIFY_PLATFORMS,
    check_platform_account,
    http_get_probe,
)

APP_NAME = "yt-dlp"
APP_VERSION = "1.7.0"
UPDATE_REPO = "HELIX-AISTUDIO/yt-dlp-desktop"
UPDATE_URL_PREFIX = f"https://github.com/{UPDATE_REPO}/releases/download/"
YTDLP_UPDATE_URL_PREFIX = "https://github.com/yt-dlp/yt-dlp/releases/download/"
VERSION_RE = re.compile(r"^\d{1,6}(?:\.\d{1,6}){0,3}(?:[-+][0-9A-Za-z.-]{1,30})?$")
MAX_ZIP_MEMBERS = 5000
MAX_ZIP_TOTAL = 600 * 1024 * 1024
MAX_ZIP_MEMBER = 200 * 1024 * 1024
MAX_EXTRACT_TEXT = 2 * 1024 * 1024
MAX_WS_FRAME = 4 * 1024 * 1024
BUSY_UPDATE_PHASES = {"checking", "downloading", "verifying", "extracting", "ready", "applying"}
DETACHED_PROCESS = 0x00000008 if os.name == "nt" else 0

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CREATE_NEW_PROCESS_GROUP = 0x00000200 if os.name == "nt" else 0

BROWSERS = ["edge", "chrome", "firefox", "brave", "vivaldi", "opera"]
BROWSER_LABELS = {
    "edge": "Edge", "chrome": "Chrome", "firefox": "Firefox",
    "brave": "Brave", "vivaldi": "Vivaldi", "opera": "Opera",
}

LOGIN_HINT_KEYS = ("bilibili", "youtube", "douyin", "tiktok", "xiaohongshu", "weibo",
                   "instagram", "twitter", "facebook", "netease", "qqmusic", "nicovideo")

# For these platforms the top quality is already reachable without login once the parsed result
# reaches the given height; only below that threshold does login help (so we don't nag users).
# Every other login-capable platform needs login to unlock its highest quality.
LOGIN_QUALITY_GATE = {"YouTube": 1440}

PLAYLIST_QUALITIES = [
    {"id": "auto", "label": "最佳画质（自动）", "height": 0, "selector": "bv*+ba/b", "size": 0},
    {"id": "h1080", "label": "最高 1080p", "height": 1080, "selector": "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b", "size": 0},
    {"id": "h720", "label": "最高 720p", "height": 720, "selector": "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b", "size": 0},
    {"id": "h480", "label": "最高 480p（省流量）", "height": 480, "selector": "bv*[height<=480]+ba/b[height<=480]/bv*+ba/b", "size": 0},
]


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", _app_dir()))
    p = base / rel
    if p.exists():
        return p
    return _app_dir() / rel


def _resolve_bin(name: str):
    """Locate a bundled or system binary (yt-dlp.exe, ffmpeg.exe, deno.exe ...)."""
    cands = []
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        # Packaged builds must only trust binaries shipped inside their own app dir.
        cands += [_app_dir() / "bin", _app_dir() / "_internal" / "bin", _app_dir() / "_internal", _app_dir()]
    else:
        cands.append(_app_dir() / "bin")
        cands.append(_app_dir() / "cli")
        for base in (_app_dir(), Path(__file__).resolve().parent, Path.cwd()):
            try:
                cands.append(base)
                cands.append(base / "cli")
                for p in base.parents:
                    cands.append(p)
                    cands.append(p / "cli")
            except OSError:
                pass
    seen = set()
    for c in cands:
        try:
            key = str(c)
            if key in seen:
                continue
            seen.add(key)
            f = c / name
            if f.is_file():
                return f.resolve()
        except OSError:
            continue
    return None


def _find_root():
    if getattr(sys, "frozen", False):
        starts = [_app_dir()]
    else:
        starts = [_app_dir(), Path.cwd()]
    for s in starts:
        try:
            for p in (s, *s.parents):
                if (p / "yt-dlp.exe").is_file():
                    return p
        except OSError:
            continue
    return None


_BUNDLED = bool(getattr(sys, "frozen", False))
ROOT = _find_root() or _app_dir()
YTDLP = _resolve_bin("yt-dlp.exe")
FFMPEG = _resolve_bin("ffmpeg.exe")
ARIA2C = _resolve_bin("aria2c.exe")
FFMPEG_DIR = (FFMPEG.parent if FFMPEG else (YTDLP.parent if YTDLP else ROOT))


def _find_aria2c():
    """Return bundled/system aria2c path for multi-connection HTTP downloads, or ''."""
    candidates = [ARIA2C]
    if not getattr(sys, "frozen", False):
        candidates.append(ROOT / "build_assets" / "aria2c.exe")
    try:
        candidates.append(_resolve_bin("aria2c.exe"))
    except Exception:  # noqa: BLE001
        pass
    try:
        candidates.append(shutil.which("aria2c") or shutil.which("aria2c.exe"))
    except Exception:  # noqa: BLE001
        pass
    for cand in candidates:
        try:
            if cand and Path(cand).is_file():
                return str(Path(cand).resolve())
        except Exception:  # noqa: BLE001
            continue
    return ""


def _default_output_dir() -> Path:
    """Pure path resolver for new users' default download folder (no disk writes at import time)."""
    dl_dir = _windows_downloads_dir()
    primary = dl_dir / "yt-dlp"
    try:
        if (dl_dir.exists() and not dl_dir.is_dir()) or (primary.exists() and not primary.is_dir()):
            return (_app_dir() / "downloads") if _BUNDLED else ((_find_root() or _app_dir()) / "downloads")
    except OSError:
        pass
    return primary


DEFAULT_OUTPUT_DIR = _default_output_dir()
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "yt-dlp-desktop"
LEGACY_DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "VideoGrab"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_PATH = DATA_DIR / "settings.json"
UI_STATE_PATH = DATA_DIR / "ui_state.json"
LOG_PATH = DATA_DIR / "app.log"


def _url_summary(url):
    try:
        u = urllib.parse.urlsplit(str(url or ""))
        if u.scheme in ("http", "https") and u.hostname:
            return f"{u.scheme}://{u.hostname}{u.path or '/'}"
    except Exception:  # noqa: BLE001
        pass
    return _redact_text(url)[:200]


def _valid_version(value):
    return bool(VERSION_RE.fullmatch(str(value or "").strip().lstrip("vV")))


def _valid_update_url(url):
    raw = str(url or "").strip()
    try:
        u = urllib.parse.urlsplit(raw)
    except Exception:  # noqa: BLE001
        return False
    return (
        u.scheme == "https"
        and (u.hostname or "").lower() == "github.com"
        and u.port in (None, 443)
        and not u.username and not u.password
        and not u.query and not u.fragment
        and raw.startswith(UPDATE_URL_PREFIX)
    )


def _valid_ytdlp_update_url(url):
    raw = str(url or "").strip()
    try:
        u = urllib.parse.urlsplit(raw)
    except Exception:  # noqa: BLE001
        return False
    return (
        u.scheme == "https"
        and (u.hostname or "").lower() == "github.com"
        and u.port in (None, 443)
        and not u.username and not u.password
        and not u.query and not u.fragment
        and raw.startswith(YTDLP_UPDATE_URL_PREFIX)
    )


def _safe_extract_zip(zip_path, dest, max_total=MAX_ZIP_TOTAL, max_members=MAX_ZIP_MEMBERS,
                      max_member=MAX_ZIP_MEMBER):
    """Extract a trusted update archive with explicit traversal, symlink and size limits."""
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) > max_members:
            raise RuntimeError("更新包文件数量超过限制")
        declared = 0
        clean_names = []
        for info in infos:
            raw = str(info.filename or "")
            name = raw.replace("\\", "/")
            if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                raise RuntimeError("更新包内存在绝对路径")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if any(p == ".." for p in parts):
                raise RuntimeError("更新包内存在路径穿越条目")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise RuntimeError("更新包内不允许符号链接")
            if info.file_size > max_member:
                raise RuntimeError("更新包单个文件过大")
            declared += int(info.file_size or 0)
            if declared > max_total:
                raise RuntimeError("更新包解压体积超过限制")
            clean_names.append((info, parts))
        total = 0
        for info, parts in clean_names:
            if not parts:
                continue
            target = dest.joinpath(*parts).resolve()
            if target != dest and dest not in target.parents:
                raise RuntimeError("更新包解压路径越界")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_total:
                        raise RuntimeError("更新包解压体积超过限制")
                    out.write(chunk)
    return dest


def _update_cache_items():
    """Only versioned artifacts created by our updater, never a user-selected directory."""
    base = DATA_DIR / "updates"
    if not base.is_dir() or base.is_symlink() or base.is_junction():
        return
    root = base.resolve()
    for item in root.iterdir():
        match = re.fullmatch(r"(stage-|update-)(v?\d+(?:\.\d+){2,3})(\.zip)?", item.name)
        if not match:
            continue
        try:
            if item.is_symlink() or item.is_junction() or item.resolve().parent != root:
                continue
            if match[1] == "update-" and match[3] and item.is_file():
                yield item
            elif match[1] == "stage-" and not match[3] and item.is_dir():
                yield item
        except (OSError, RuntimeError):
            continue


def _prune_update_cache(output_dir):
    """Caller holds the update lock or owns the only running update worker."""
    removed = freed = 0
    if (DATA_DIR / "updates" / "pending_version.txt").exists():
        return removed, freed
    try:
        output = Path(output_dir or DEFAULT_OUTPUT_DIR).resolve()
        for path in _update_cache_items():
            try:
                if output.is_relative_to(path):
                    continue
                if path.is_dir():
                    size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())
                    shutil.rmtree(path)
                else:
                    size = path.stat().st_size
                    path.unlink()
                freed += size
                removed += 1
            except OSError as e:
                log("deferred update cache cleanup:", path.name, str(e)[:80])
    except (OSError, RuntimeError) as e:
        log("cannot enumerate update cache:", str(e)[:80])
    return removed, freed


def load_ui_state():
    try:
        if UI_STATE_PATH.is_file():
            data = json.loads(UI_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception as e:  # noqa: BLE001
        log("load_ui_state failed:", str(e)[:80])
    return {}


def save_ui_state(data):
    try:
        UI_STATE_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log("save_ui_state failed:", str(e)[:80])


def log(*parts):
    try:
        try:
            if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2 * 1024 * 1024:
                bak1 = LOG_PATH.with_name(LOG_PATH.name + ".1")
                bak2 = LOG_PATH.with_name(LOG_PATH.name + ".2")
                if bak2.exists():
                    bak2.unlink()
                if bak1.exists():
                    bak1.replace(bak2)
                LOG_PATH.replace(bak1)
        except Exception:  # noqa: BLE001
            pass
        line = _redact_text(" ".join(str(p) for p in parts))
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] " + line + "\n")
    except Exception:
        pass


def _child_env():
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _restrict_acl(path):
    """Best-effort explicit DACL (current user + SYSTEM) for files containing cookies/accounts/settings."""
    if os.name != "nt":
        return
    try:
        if not Path(path).exists():
            return
        user = (os.environ.get("USERNAME") or "").strip()
        cmd = ["icacls", str(path), "/inheritance:r"]
        if user:
            cmd += ["/grant:r", f"{user}:(F)"]
        cmd += ["/grant:r", "*S-1-5-18:(F)"]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=CREATE_NO_WINDOW, timeout=10)
    except Exception:  # noqa: BLE001
        pass


_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS = 9


class _JobObjectBasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]


class _JobObjectExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobObjectBasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _WinJob:
    """Best-effort Windows Job Object so cancellation/timeout (or parent kill) terminates the whole process tree."""

    def __init__(self):
        self.handle = None
        self._k32 = None
        self.kill_on_close = False
        if os.name != "nt":
            return
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            k32.CreateJobObjectW.restype = ctypes.c_void_p
            k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            k32.AssignProcessToJobObject.restype = ctypes.c_bool
            k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k32.TerminateJobObject.restype = ctypes.c_bool
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.restype = ctypes.c_bool
            k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
            k32.SetInformationJobObject.restype = ctypes.c_bool
            self._k32 = k32
            self.handle = k32.CreateJobObjectW(None, None)
            if self.handle:
                info = _JobObjectExtendedLimitInformation()
                info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                self.kill_on_close = bool(k32.SetInformationJobObject(
                    self.handle, _JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS,
                    ctypes.byref(info), ctypes.sizeof(info),
                ))
        except Exception:  # noqa: BLE001
            self.handle = None
            self.kill_on_close = False

    def assign(self, proc):
        if not self.handle or not self._k32:
            return False
        try:
            handle = int(getattr(proc, "_handle", 0) or 0)
            if not handle:
                return False
            return bool(self._k32.AssignProcessToJobObject(self.handle, handle))
        except Exception:  # noqa: BLE001
            return False

    def terminate(self):
        if self.handle and self._k32:
            try:
                self._k32.TerminateJobObject(self.handle, 1)
            except Exception:  # noqa: BLE001
                pass

    def close(self):
        if self.handle and self._k32:
            try:
                self._k32.CloseHandle(self.handle)
            except Exception:  # noqa: BLE001
                pass
        self.handle = None
        self._k32 = None


def _attach_proc_job(proc):
    try:
        job = _WinJob()
        if job.handle:
            job.assign(proc)
            proc._job = job
            return job
        job.close()
    except Exception:  # noqa: BLE001
        pass
    return None


def _close_proc_job(proc):
    if proc is None:
        return
    job = getattr(proc, "_job", None)
    if job is not None:
        try:
            job.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc._job = None
        except Exception:  # noqa: BLE001
            pass


def _terminate_process(proc, timeout=6):
    """Terminate a Windows process tree; Job Object + taskkill, fall back to proc.kill."""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:  # noqa: BLE001
        pass
    job = getattr(proc, "_job", None)
    if job is not None:
        try:
            job.terminate()
        except Exception:  # noqa: BLE001
            pass
    pid = getattr(proc, "pid", None)
    if pid:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(int(pid))],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW, timeout=min(10, max(2, int(timeout))),
            )
        except Exception:  # noqa: BLE001
            pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.wait(timeout=max(1, int(timeout)))
    except Exception:  # noqa: BLE001
        pass


def run_capture(args, timeout=60, on_start=None):
    proc = None
    try:
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW, env=_child_env(),
            text=True, encoding="utf-8", errors="replace",
        )
        _attach_proc_job(proc)
        if on_start is not None:
            try:
                on_start(proc)
            except Exception:  # noqa: BLE001
                pass
        out_chunks = []
        err_chunks = []

        def _reader(stream, bucket):
            try:
                for chunk in iter(lambda: stream.read(4096), ""):
                    bucket.append(chunk)
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass

        t_out = threading.Thread(target=_reader, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_reader, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
        timed_out = False
        deadline = time.monotonic() + max(0.1, float(timeout))
        while proc.poll() is None:
            if time.monotonic() > deadline:
                timed_out = True
                _terminate_process(proc)
                break
            time.sleep(0.03)
        t_out.join(timeout=0.6)
        t_err.join(timeout=0.6)
        out = "".join(out_chunks) + "\n" + "".join(err_chunks)
        if timed_out:
            return -9, (out.rstrip() + "\nERROR: 操作超时（timeout）").strip()
        return (proc.returncode if proc.returncode is not None else -1), out
    except Exception as e:  # noqa: BLE001
        if proc is not None and proc.poll() is None:
            _terminate_process(proc)
        return -1, f"ERROR: {e}"
    finally:
        _close_proc_job(proc)


def detect_runtimes():
    runtimes = []
    seen = set()

    def add(name, path):
        if not path:
            return
        try:
            p = Path(path)
            if name not in seen and p.is_file():
                seen.add(name)
                runtimes.append({"name": name, "path": str(p.resolve())})
        except OSError:
            pass

    la = os.environ.get("LOCALAPPDATA", "")
    add("deno", _resolve_bin("deno.exe"))
    add("deno", shutil.which("deno"))
    if la:
        cands = sorted(Path(la).glob("Microsoft/WinGet/Packages/DenoLand.Deno*/deno.exe"))
        if cands:
            add("deno", cands[0])
    add("deno", Path.home() / ".deno" / "bin" / "deno.exe")
    add("deno", Path(la) / "deno" / "bin" / "deno.exe")
    add("node", _resolve_bin("node.exe"))
    add("node", shutil.which("node"))
    add("node", Path(r"C:\Program Files\nodejs\node.exe"))
    add("node", Path(r"C:\Program Files (x86)\nodejs\node.exe"))
    return runtimes


def _webview2_runtime_version():
    """Best-effort read of installed Edge WebView2 Runtime version from registry (never raises)."""
    if os.name != "nt":
        return ""
    try:
        import winreg
    except ImportError:
        return ""
    guid = r"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    roots = [
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
    ]
    for hive, sub in roots:
        try:
            with winreg.OpenKey(hive, sub) as key:
                pv = str(winreg.QueryValueEx(key, "pv")[0] or "").strip()
                if pv and pv != "0.0.0.0":
                    return pv
        except Exception:  # noqa: BLE001
            continue
    return ""


BROWSER_EXES = {
    "edge": "msedge.exe",
    "chrome": "chrome.exe",
    "firefox": "firefox.exe",
    "brave": "brave.exe",
    "vivaldi": "vivaldi.exe",
    "opera": "opera.exe",
}


def _browser_exe_paths(bid):
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    la = os.environ.get("LOCALAPPDATA", "")
    paths = {
        "edge": [rf"{pf86}\Microsoft\Edge\Application\msedge.exe", rf"{pf}\Microsoft\Edge\Application\msedge.exe"],
        "chrome": [rf"{pf}\Google\Chrome\Application\chrome.exe", rf"{pf86}\Google\Chrome\Application\chrome.exe",
                   rf"{la}\Google\Chrome\Application\chrome.exe"],
        "firefox": [rf"{pf}\Mozilla Firefox\firefox.exe", rf"{pf86}\Mozilla Firefox\firefox.exe",
                    rf"{la}\Mozilla Firefox\firefox.exe"],
        "brave": [rf"{pf}\BraveSoftware\Brave-Browser\Application\brave.exe",
                  rf"{pf86}\BraveSoftware\Brave-Browser\Application\brave.exe",
                  rf"{la}\BraveSoftware\Brave-Browser\Application\brave.exe"],
        "vivaldi": [rf"{la}\Vivaldi\Application\vivaldi.exe", rf"{pf}\Vivaldi\Application\vivaldi.exe"],
        "opera": [rf"{la}\Programs\Opera\opera.exe", rf"{pf}\Opera\opera.exe", rf"{pf86}\Opera\opera.exe"],
    }
    return paths.get(bid, [])


def _process_running(exe_name):
    try:
        p = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
            capture_output=True, timeout=10, creationflags=CREATE_NO_WINDOW,
        )
        raw = (p.stdout or b"").lower()
        return exe_name.lower().encode() in raw
    except Exception:  # noqa: BLE001
        return False


def browsers_info():
    """Return installed / running state for supported browsers."""
    out = []
    for bid in BROWSERS:
        installed = any(Path(p).is_file() for p in _browser_exe_paths(bid))
        running = _process_running(BROWSER_EXES[bid]) if installed else False
        out.append({
            "id": bid,
            "name": BROWSER_LABELS[bid],
            "installed": installed,
            "running": running,
            "readable_while_running": bid == "firefox",
        })
    return out


def human_size(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n < 1024:
        return f"{n:.0f} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
    return ""


def _to_float(v):
    try:
        s = str(v).strip().replace("%", "").replace(",", "")
        return float(s)
    except Exception:  # noqa: BLE001
        return None


def fmt_duration(sec):
    try:
        sec = int(float(sec))
    except (TypeError, ValueError):
        return ""
    if sec <= 0:
        return ""
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_date(v):
    if not v or len(str(v)) != 8:
        return ""
    s = str(v)
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def codec_label(v):
    s = (v or "").lower()
    if not s or s == "none":
        return ""
    if s.startswith(("avc", "h264")):
        return "H.264"
    if s.startswith(("hev", "hvc", "h265")):
        return "H.265"
    if s.startswith(("vp9", "vp09")):
        return "VP9"
    if s.startswith(("av01", "av1")):
        return "AV1"
    return s.split(".")[0].upper()[:8]


def pick_thumb(info):
    th = info.get("thumbnail")
    if not th:
        thumbs = info.get("thumbnails") or []
        if thumbs:
            th = thumbs[-1].get("url")
    th = str(th or "").strip()
    if th.startswith("http://"):
        th = "https://" + th[len("http://"):]
    if not re.match(r"^https://[^\s\"'<>]+$", th, re.I):
        return ""
    return th


def normalize_url(url):
    raw = str(url or "").strip().strip('"').strip("'")
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00", "\t")):
        return ""
    m = re.match(r"^(BV[0-9A-Za-z]{10})(\?.*)?$", raw)
    if m:
        return "https://www.bilibili.com/video/" + raw
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        try:
            u = urllib.parse.urlsplit(raw)
            if u.scheme.lower() not in ("http", "https") or not u.hostname:
                return ""
            if any(ch.isspace() for ch in raw):
                return ""
            return raw
        except Exception:  # noqa: BLE001
            return ""
    if re.match(r"^[\w-]+(\.[\w-]+)+(\S*)$", raw):
        return "https://" + raw
    return ""


def build_qualities(info):
    formats = info.get("formats") or []

    def has_audio_codec(f):
        # yt-dlp uses 'none' for explicitly absent audio; None means unknown (common on HLS audio groups).
        return f.get("acodec") != "none"

    def is_audio_only(f):
        vc = f.get("vcodec")
        if not has_audio_codec(f):
            return False
        return vc == "none" or (vc is None and f.get("acodec") is not None)

    audio_only = [f for f in formats if is_audio_only(f)]
    best_audio = None
    if audio_only:
        best_audio = max(
            audio_only,
            key=lambda a: ((a.get("abr") or 0),
                           (a.get("filesize") or a.get("filesize_approx") or 0),
                           1 if a.get("ext") == "m4a" else 0),
        )
    # Source has at least one audio-only stream or one progressive (audio+video) stream.
    source_has_audio = bool(audio_only) or any(
        has_audio_codec(f) and f.get("vcodec") not in (None, "none") for f in formats
    )

    def size_of(f):
        return f.get("filesize") or f.get("filesize_approx") or 0

    videos = [
        f for f in formats
        if f.get("vcodec") not in (None, "none") and f.get("height")
    ]
    if not videos:
        return [{"id": "auto", "label": "最佳画质（自动）", "height": 0, "selector": "bv*+ba/b", "size": 0}]

    heights = sorted({int(f["height"]) for f in videos if int(f.get("height") or 0) >= 100}, reverse=True)
    if not heights:
        return [{"id": "auto", "label": "最佳画质（自动）", "height": 0, "selector": "bv*+ba/b", "size": 0}]

    options = []
    for h in heights[:9]:
        cands = [f for f in videos if int(f.get("height") or 0) == h]

        def score(f):
            vc = (f.get("vcodec") or "").lower()
            ext = (f.get("ext") or "").lower()
            if ext == "mp4" and vc.startswith(("avc", "h264")):
                compat = 2
            elif vc.startswith(("avc", "h264")):
                compat = 1
            else:
                compat = 0
            return (f.get("tbr") or f.get("vbr") or 0, compat)

        best = max(cands, key=score)
        raw_fid = str(best.get("format_id") or "")
        fid_ok = bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", raw_fid))
        raw_aid = str((best_audio or {}).get("format_id") or "")
        aid_ok = bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", raw_aid))
        has_audio = has_audio_codec(best)
        vsize = size_of(best)
        if not fid_ok:
            # 'best' only matches formats with both audio and video; use bv* only when source truly has no audio.
            selector = (
                f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
                if source_has_audio else f"bv*[height<={h}]/bv*"
            )
            total = vsize
        elif has_audio:
            selector = f"{raw_fid}/best[height<={h}]/best"
            total = vsize
        elif source_has_audio:
            # Video-only format: EVERY '/' fallback must also carry audio (never bare {raw_fid}).
            # 'best' in yt-dlp only matches progressive audio+video formats.
            if best_audio and aid_ok:
                selector = f"{raw_fid}+{raw_aid}/{raw_fid}+ba/best[height<={h}]/best"
            else:
                selector = f"{raw_fid}+ba/best[height<={h}]/best"
            total = (vsize + size_of(best_audio)) if (best_audio and aid_ok and vsize) else vsize
        else:
            selector = f"{raw_fid}/best[height<={h}]/best"
            total = vsize
        tag = ""
        if h >= 2160:
            tag = " · 4K"
        elif h >= 1440:
            tag = " · 2K"
        parts = [f"{h}p{tag}", codec_label(best.get("vcodec")), (best.get("ext") or "").upper()]
        if total:
            parts.append("≈" + human_size(total))
        if not source_has_audio:
            parts.append("源无音轨")
        options.append({
            "id": f"h{h}",
            "label": " · ".join(p for p in parts if p),
            "height": h,
            "selector": selector,
            "size": int(total or 0),
            "source_has_audio": source_has_audio,
        })
    return options


DEFAULT_SETTINGS = {
    "output_dir": str(DEFAULT_OUTPUT_DIR),
    "theme": "light",
    "sidebar_collapsed": False,
    "autostart": False,
    "cookie_mode": "none",
    "browser": "edge",
    "cookies_file": "",
    "cookie_snapshot": "",
    "login_origin": "",
    "proxy": "",
    "use_system_proxy": True,
    "preferred_mode": "video",
    "preferred_quality": "best",
    "max_concurrent": 2,
    "fragments": 16,
    "download_engine": "auto",
    "subtitles": False,
    "audio_format": "mp3",
    "embed_thumbnail": True,
    "auto_check_update": True,
    "update_skipped_version": "",
    "onboarded": False,
    "schema_version": 2,
    "rate_limit": "",
    "auto_retry": True,
    "embed_subs": False,
    "sub_langs": "zh.*,en.*",
    "filename_template": "%(uploader).40B - %(title).150B.%(ext)s",
    "last_page": "download",
    "window_geom": {},
    "clip_ignored": [],
    "handled_urls": [],
    "profiles": {},
    "active_profiles": {},
    "clipboard_watch": True,
    "floating_enabled": True,
    "floating_position": {},
}


def _normalize_settings(s):
    if s.get("theme") not in ("dark", "light"):
        s["theme"] = "light"
    if s.get("rate_limit") not in ("", "1M", "3M", "5M", "10M"):
        s["rate_limit"] = ""
    s["auto_retry"] = bool(s.get("auto_retry", True))
    s["embed_subs"] = bool(s.get("embed_subs", False))
    s["clipboard_watch"] = bool(s.get("clipboard_watch", True))
    s["floating_enabled"] = bool(s.get("floating_enabled", True))
    s["floating_position"] = floating.placement(s.get("floating_position"))
    # Backend policy: always auto-follow Windows system proxy / TUN unless advanced callers opt out.
    s["use_system_proxy"] = True
    if s.get("download_engine") not in ("auto", "native"):
        s["download_engine"] = "auto"
    try:
        s["fragments"] = max(1, min(32, int(s.get("fragments", 16))))
    except Exception:  # noqa: BLE001
        s["fragments"] = 16
    if s.get("preferred_mode") not in ("video", "audio", "subs", "thumb"):
        s["preferred_mode"] = "video"
    if str(s.get("preferred_quality") or "") not in ("best", "2160", "1440", "1080", "720", "480"):
        s["preferred_quality"] = "best"
    else:
        s["preferred_quality"] = str(s.get("preferred_quality") or "best")
    raw_proxy = str(s.get("proxy") or "")
    s["proxy"] = raw_proxy.strip() if _valid_proxy_url(raw_proxy) else ""
    sl = str(s.get("sub_langs") or "").strip()[:80]
    s["sub_langs"] = sl or "zh.*,en.*"
    ft = str(s.get("filename_template") or "").strip()[:120]
    s["filename_template"] = ft if _validate_filename_template(ft) else DEFAULT_SETTINGS["filename_template"]
    if s.get("last_page") not in ("download", "platforms", "settings"):
        s["last_page"] = "download"
    geom = s.get("window_geom")
    s["window_geom"] = geom if isinstance(geom, dict) else {}
    for key, cap in (("clip_ignored", 80), ("handled_urls", 150)):
        arr = s.get(key)
        if not isinstance(arr, list):
            arr = []
        s[key] = [str(x)[:400] for x in arr if isinstance(x, str)][-cap:]
    for key in ("profiles", "active_profiles"):
        if not isinstance(s.get(key), dict):
            s[key] = {}
    try:
        s["schema_version"] = max(2, int(s.get("schema_version") or 2))
    except Exception:  # noqa: BLE001
        s["schema_version"] = 2
    return s


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    src = SETTINGS_PATH
    migrated = False
    existing = False
    try:
        if not src.is_file():
            legacy = LEGACY_DATA_DIR / "settings.json"
            if legacy.is_file():
                src = legacy
                migrated = True
        if src.is_file():
            data = json.loads(src.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                existing = True
                # existing installs without schema_version: don't surprise them with the first-run guide
                if "schema_version" not in data and "onboarded" not in data:
                    s["onboarded"] = True
                    migrated = True
                for k in DEFAULT_SETTINGS:
                    if k in data:
                        s[k] = data[k]
    except Exception as e:  # noqa: BLE001
        log("load settings failed:", e)
    if not s.get("output_dir"):
        s["output_dir"] = str(DEFAULT_OUTPUT_DIR)
    if s.get("theme") not in ("dark", "light"):
        s["theme"] = "light"
    # Normalise login state: browser mode requires a saved cookie snapshot; legacy unverified state is dropped.
    mode = s.get("cookie_mode")
    snapshot_ok = bool(s.get("cookie_snapshot")) and Path(s["cookie_snapshot"]).is_file()
    file_ok = bool(s.get("cookies_file")) and Path(s["cookies_file"]).is_file()
    if mode == "browser" and not snapshot_ok:
        s["cookie_mode"] = "none"
        s["cookie_snapshot"] = ""
    elif mode == "file" and not file_ok:
        s["cookie_mode"] = "none"
    else:
        # stale snapshot path -> clear
        if mode == "browser" and not snapshot_ok:
            s["cookie_snapshot"] = ""
    if s.get("cookie_mode") != "browser":
        s["cookie_snapshot"] = s.get("cookie_snapshot") or ""
    # login origin drives the UI wording: embedded = in-app login window, browser = system browser, file = manual cookies.txt
    if s.get("cookie_mode") == "none":
        s["login_origin"] = ""
    elif s.get("login_origin") not in ("embedded", "browser", "file"):
        if s.get("cookie_mode") == "browser":
            s["login_origin"] = "browser"
        else:
            try:
                same = Path(str(s.get("cookies_file") or "")).parent == DATA_DIR
            except Exception:  # noqa: BLE001
                same = False
            s["login_origin"] = "embedded" if same else "file"
    s = _normalize_settings(s)
    if migrated or existing and s.get("schema_version", 2) > 2:
        pass
    if migrated and save_settings_file(s):
        _restrict_acl(SETTINGS_PATH)
    return s


def save_settings_file(s):
    """Atomically persist settings JSON. Callers apply _restrict_acl after releasing _settings_lock.

    Returns True on success so callers never report false success.
    """
    tmp = SETTINGS_PATH.with_name(f"{SETTINGS_PATH.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS_PATH)
        return True
    except Exception as e:  # noqa: BLE001
        log("save settings failed:", e)
        try:
            tmp.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        return False


STAGE_NAMES = {
    "Merger": "正在合并音视频…",
    "ExtractAudio": "正在提取音频…",
    "VideoConvertor": "正在转换格式…",
    "FixupM3u8": "正在修复视频流…",
    "EmbedThumbnail": "正在写入封面…",
    "Metadata": "正在写入元数据…",
    "SubtitlesConvertor": "正在处理字幕…",
    "ModifyChapters": "正在处理章节…",
    "SplitChapters": "正在切分章节…",
}


DISK_MIN_FREE_BYTES = 100 * 1024 * 1024


def _existing_ancestor(path):
    try:
        p = Path(str(path))
        if p.exists():
            return p if p.is_dir() else p.parent
        for parent in p.parents:
            if parent.exists():
                return parent
    except OSError:
        pass
    return None


def _check_disk_space(out_dir, expected_bytes=0):
    """Pre-check free space on target drive before launching yt-dlp.
    Returns (ok, free_bytes, required_bytes). If disk_usage fails unexpectedly, fails open (ok=True).
    """
    try:
        exp = max(0, int(float(expected_bytes or 0)))
    except Exception:  # noqa: BLE001
        exp = 0
    required = (int(exp * 1.1) + DISK_MIN_FREE_BYTES) if exp > 0 else DISK_MIN_FREE_BYTES
    probe = _existing_ancestor(out_dir) if out_dir else None
    if probe is None:
        return True, 0, required
    try:
        usage = shutil.disk_usage(probe)
        free = int(usage.free)
        return (free >= required), free, required
    except Exception as e:  # noqa: BLE001
        log("disk space check failed:", str(e)[:120])
        return True, 0, required


def _find_ffprobe():
    if FFMPEG_DIR:
        cand = Path(FFMPEG_DIR) / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if cand.is_file():
            return str(cand)
    found = _resolve_bin("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if found:
        return str(found)
    return shutil.which("ffprobe") or ""


def _media_audio_stream_present(path):
    """Return True (audio stream present), False (valid media with video and ZERO audio streams),
    or None (cannot determine: missing file, ffprobe unavailable, probe failed)."""
    try:
        if not path:
            return None
        p = Path(str(path))
        if not p.is_file() or p.stat().st_size <= 0:
            return None
        fp = _find_ffprobe()
        if not fp:
            return None
        r = subprocess.run(
            [fp, "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(p)],
            capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW,
        )
        if r.returncode != 0:
            return None
        types = {ln.strip().lower() for ln in (r.stdout or b"").decode("utf-8", "replace").splitlines() if ln.strip()}
        if "audio" in types:
            return True
        if "video" in types:
            return False
    except Exception as e:  # noqa: BLE001
        log("audio stream probe failed:", str(e)[:100])
    return None


def _repair_video_selector(job):
    """Audio-merging selector used by auto-heal when a downloaded video unexpectedly has no audio."""
    sel = str(job.get("selector") or "")
    q = str(job.get("quality_label") or "")
    m = re.search(r"(\d{3,4})\s*p\b", q, re.I) or re.search(r"height<=\s*(\d{3,4})", sel, re.I)
    h = int(m.group(1)) if m else 0
    if 100 <= h <= 8640:
        return f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
    return "bv*+ba/b"


class DownloadManager:
    def __init__(self, api):
        self.api = api
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self.jobs = {}
        self.order = []
        self.pending = deque()
        self.running = 0
        self._sleep_guarded = False
        self._retry_timers = {}
        self.restored_count = 0
        self._persist_path = DATA_DIR / "jobs.json"
        self._load_history()
        threading.Thread(target=self._schedule_loop, daemon=True).start()

    def _sync_sleep_guard_locked(self):
        want = self.running > 0
        if want != bool(getattr(self, "_sleep_guarded", False)):
            self._sleep_guarded = want
            try:
                _set_download_sleep_guard(want)
            except Exception as e:  # noqa: BLE001
                log("sleep guard toggle failed:", repr(e))

    def _load_history(self):
        try:
            if not self._persist_path.is_file():
                return
            data = json.loads(self._persist_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return
            for raw in data:
                if not isinstance(raw, dict) or not raw.get("id") or not raw.get("url"):
                    continue
                if not isinstance(raw["id"], str) or raw["id"] in self.jobs:
                    continue
                j = {k: v for k, v in raw.items() if not str(k).startswith("_")}
                if xhs.is_share(j["url"]):
                    original = j["url"]
                    j["url"] = _url_summary(original)
                    protected = raw.get("_protected_share")
                    if isinstance(protected, str) and protected.startswith("dpapi:"):
                        try:
                            restored = _unprotect_profile_text(protected)
                            if xhs.is_share(restored) and _url_summary(restored) == j["url"]:
                                original = restored
                        except Exception:
                            pass
                    if j.get("status") not in ("done", "canceled"):
                        self._remember_share(j, original)
                    if j.get("status") == "error" and "no video formats found" in str(j.get("detail")).lower():
                        j.update(error=xhs.NO_SOURCE, error_kind="format", error_action="xhs")
                if j.get("status") == "error" and douyin.fallback_id(j["url"], str(j.get("detail"))):
                    j.update(error=douyin.GUIDE, error_kind="login", error_action="douyin")
                if channels.share_url(j.get("url")) and j.get("status") in ("queued", "running", "paused", "error"):
                    j.update(status="error", error="临时地址已过期，请点「重新解析」。", error_kind="channel",
                             error_action="channel", stage="", detail="", speed="", eta="")
                elif j.get("status") == "queued" and j.get("wait_live") and (j.get("scheduled_at") or 0) > time.time():
                    self.pending.append(j["id"])
                elif self._is_active(j):
                    j["status"] = "paused"
                    j["stage"] = "已暂停（上次退出时中断，点击继续可恢复）"
                    j["speed"] = j["eta"] = ""
                    self.restored_count += 1
                j.setdefault("error_kind", "")
                j.setdefault("error_action", "")
                j.setdefault("attempts", 0)
                j.setdefault("speed", "")
                j.setdefault("eta", "")
                j.setdefault("is_live", False)
                j["retrying"] = False
                self.jobs[j["id"]] = j
                self.order.append(j["id"])
        except Exception as e:  # noqa: BLE001
            log("load job history failed:", e)

    @staticmethod
    def _is_active(job):
        return job.get("status") in ("running", "queued") or (job.get("status") == "error" and bool(job.get("retrying")))

    def _public_jobs_locked(self, history_limit):
        # Bound completed history only. A playlist may itself contain 100 unfinished jobs.
        items = []
        for jid in self.order:
            job = self.jobs.get(jid)
            if not job:
                continue
            if job.get("status") in ("done", "canceled"):
                if history_limit <= 0:
                    continue
                history_limit -= 1
            items.append({k: v for k, v in job.items() if not str(k).startswith("_")})
        return items

    @staticmethod
    def _remember_share(job, url):
        job["_share_url"] = url
        job["url"] = _url_summary(url)
        if job["url"] != url:
            protected = _protect_profile_text(url)
            if protected.startswith("dpapi:"):
                job["_protected_share"] = protected

    def _persist_locked(self):
        try:
            items = self._public_jobs_locked(60)
            for item in items:
                if item.get("douyin_public"):
                    item["thumbnail"] = ""
                protected = self.jobs[item["id"]].get("_protected_share")
                if protected and item["status"] not in ("done", "canceled"):
                    item["_protected_share"] = protected
            tmp = self._persist_path.with_name(self._persist_path.name + ".tmp")
            tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            # Windows readers may briefly deny replacement of the old history file.
            for delay in (0.02, 0.05, 0.1, None):
                try:
                    os.replace(tmp, self._persist_path)
                    break
                except PermissionError:
                    if delay is None:
                        raise
                    time.sleep(delay)
            _restrict_acl(self._persist_path)
            return True
        except Exception as e:  # noqa: BLE001
            log("persist jobs failed:", str(e)[:80])
            return False

    def persist_now(self):
        with self.lock:
            return self._persist_locked()

    def pause_all_for_exit(self):
        with self.lock:
            for j in self.jobs.values():
                if not self._is_active(j):
                    continue
                if j.get("status") == "queued" and j.get("wait_live") and j.get("scheduled_at", 0) > time.time():
                    continue
                if j.get("status") == "running":
                    j["_pause"] = True
                self._cancel_retry_timer(j["id"])
                j["retrying"] = False
                j["status"] = "paused"
                j["stage"] = "已暂停（重启后可继续）"
                j["speed"] = j["eta"] = ""
            self._persist_locked()

    def has_active(self):
        with self.lock:
            return any(self._is_active(j) for j in self.jobs.values())

    def active_count(self):
        with self.lock:
            return sum(1 for j in self.jobs.values() if self._is_active(j))

    def _max_concurrent(self):
        try:
            return max(1, min(4, int(self.api._settings.get("max_concurrent", 2))))
        except Exception:  # noqa: BLE001
            return 2

    def _next_due_locked(self, now):
        # A future live recording must not consume a download slot or block ordinary jobs.
        for jid in list(self.pending):
            job = self.jobs.get(jid)
            if not job or job.get("status") != "queued":
                self.pending.remove(jid)
            elif (job.get("scheduled_at") or 0) <= now:
                self.pending.remove(jid)
                return jid
        return None

    def _schedule_loop(self):
        while True:
            with self.cv:
                while True:
                    if getattr(self.api, "_quitting", False):
                        return
                    if self.pending and self.running < self._max_concurrent():
                        jid = self._next_due_locked(time.time())
                        if jid:
                            break
                    self.cv.wait(timeout=0.5)
                self.running += 1
                self._sync_sleep_guard_locked()
            threading.Thread(target=self._run_job, args=(jid,), daemon=True).start()

    def _completed_files(self):
        if not hasattr(self, "_completed_index"):
            self._completed_index = choices.CompletedFiles(self._persist_path.with_name("completed-files.json"))
        return self._completed_index

    def add_job(self, spec, persist=True):
        if not isinstance(spec, dict):
            return None
        url = spec.get("url")
        if not isinstance(url, str) or not url.strip() or len(url) > 4096:
            return None
        url = url.strip()
        jid = uuid.uuid4().hex[:10]
        mode = spec.get("mode") if spec.get("mode") in ("video", "audio", "subs", "thumb") else "video"
        default_label = {"audio": "音频", "subs": "仅字幕", "thumb": "仅封面"}.get(mode, "最佳画质")
        est_size = 0
        for size_key in ("expected_bytes", "filesize", "size", "filesize_approx"):
            raw_sz = spec.get(size_key)
            if raw_sz:
                try:
                    iv = int(float(raw_sz))
                    if iv > 0:
                        est_size = iv
                        break
                except Exception:  # noqa: BLE001
                    pass
        job = {
            "id": jid,
            "url": url,
            "title": str(spec.get("title") or "未命名视频")[:500],
            "uploader": str(spec.get("uploader") or "")[:200],
            "thumbnail": str(spec.get("thumbnail") or "")[:2000],
            "mode": mode,
            "selector": str(spec.get("selector") or "bv*+ba/b")[:300],
            "quality_label": str(spec.get("quality_label") or default_label)[:120],
            "subtitles": bool(spec.get("subtitles")),
            "sections": str(spec.get("sections") or "").strip()[:40],
            "extractor": str(spec.get("extractor") or "")[:100],
            "expected_bytes": est_size,
            "is_live": bool(spec.get("is_live")),
            "media_id": str(spec.get("media_id") or "")[:180],
            "editing": mode == "video" and not spec.get("is_live") and bool(spec.get("editing")),
            "height": int(spec["height"]) if re.fullmatch(r"[0-9]{1,5}", str(spec.get("height"))) else 0,
            "chapter": str(spec.get("chapter") or "")[:80] if spec.get("sections") else "",
            "channel_codec": spec.get("channel_codec") if spec.get("channel_codec") in ("h264", "h265") else "",
            "wait_live": bool(spec.get("is_live") and spec.get("wait_live")),
            "scheduled_at": choices.schedule_time(spec.get("scheduled_at")) if spec.get("wait_live") else 0,
            "status": "queued",
            "stage": "",
            "percent": 0.0,
            "speed": "",
            "eta": "",
            "downloaded": 0,
            "total": 0,
            "filepath": "",
            "error": "",
            "detail": "",
            "error_kind": "",
            "error_action": "",
            "retrying": False,
            "attempts": int(spec.get("attempts") or 0),
            "created": time.time(),
        }
        with self.cv:
            if job["wait_live"] and job["scheduled_at"]:
                job["stage"] = datetime.fromtimestamp(job["scheduled_at"]).strftime("预约录制 · %m-%d %H:%M")
            if spec.get("_channel_info"):
                job["_channel_info"] = spec["_channel_info"]
            if spec.get("_resolved_info"):
                job["_resolved_info"] = spec["_resolved_info"]
                if spec["_resolved_info"].get("extractor_key") == "Douyin":
                    job["douyin_public"] = True
            if xhs.is_share(url):
                self._remember_share(job, url)
            settings = getattr(getattr(self, "api", None), "_settings", {}) or {}
            job["output_options"] = {k: settings[k] for k in choices.OUTPUT_OPTIONS if k in settings}
            if not job["is_live"]:
                key = choices.download_key(job, settings)
                job["download_key"] = key
                active = any((self._is_active(other) or other.get("status") == "paused")
                             and other.get("download_key") == key for other in self.jobs.values())
                saved = self._completed_files().lookup(key, settings.get("output_dir") or DEFAULT_OUTPUT_DIR)
                if active or saved:
                    if spec.get("skip_existing", True):
                        return ""
                    job["copy_suffix"] = jid[:6]
            elif job["wait_live"] and any(self._is_active(other) and other.get("url") == url
                                           and other.get("wait_live") and other.get("scheduled_at") == job["scheduled_at"]
                                           for other in self.jobs.values()):
                return ""
            self.jobs[jid] = job
            self.order.insert(0, jid)
            self.pending.append(jid)
            if persist:
                self._persist_locked()
            self.cv.notify_all()
        return jid

    def _cancel_retry_timer(self, jid):
        t = self._retry_timers.pop(jid, None)
        if t is not None:
            try:
                t.cancel()
            except Exception:  # noqa: BLE001
                pass

    def retry_job(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            if not j:
                return None
            if j.get("status") in ("paused", "error", "canceled"):
                return jid if self.resume_job(jid) else None
            spec = {k: j.get(k) for k in ("url", "title", "uploader", "thumbnail", "mode",
                                          "selector", "quality_label", "subtitles", "sections", "extractor", "expected_bytes", "is_live",
                                          "media_id", "editing", "height", "chapter", "wait_live", "scheduled_at", "channel_codec", "_channel_info")}
        return self.add_job(spec)

    def stop_live_job(self, jid):
        """Gracefully stop an active live-stream recording while keeping the already-recorded playable file."""
        proc = None
        with self.cv:
            job = self.jobs.get(jid)
            if not job or job.get("status") != "running":
                return False
            job["_stop_live"] = True
            job["stage"] = "正在停止并保存已录制内容…"
            proc = job.get("_proc")
        if proc is not None:
            threading.Thread(
                target=stop_live_process_gracefully,
                args=(proc, 5.0, _terminate_process),
                daemon=True,
            ).start()
        return True

    def cancel_job(self, jid):
        proc = None
        with self.cv:
            job = self.jobs.get(jid)
            if not job:
                return
            self._cancel_retry_timer(jid)
            job["retrying"] = False
            if job["status"] == "queued":
                job["status"] = "canceled"
                job["stage"] = ""
                self._persist_locked()
                self.cv.notify_all()
                return
            if job["status"] == "error":
                job["status"] = "canceled"
                job["stage"] = ""
                job["percent"] = 0.0
                job["speed"] = ""
                job["eta"] = ""
                job.pop("_auto", None)
                self._persist_locked()
                self.cv.notify_all()
                return
            if job["status"] != "running":
                return
            job["_cancel"] = True
            proc = job.get("_proc")
        if proc is not None:
            _terminate_process(proc)

    def dismiss_job(self, jid):
        proc = None
        with self.cv:
            job = self.jobs.get(jid)
            if not job:
                return
            self._cancel_retry_timer(jid)
            if job["status"] == "queued":
                job["_remove"] = True
                self.jobs.pop(jid, None)
                if jid in self.order:
                    self.order.remove(jid)
                try:
                    self.pending.remove(jid)
                except ValueError:
                    pass
                self._persist_locked()
                self.cv.notify_all()
                return
            if job["status"] == "running":
                job["_remove"] = True
                job["_cancel"] = True
                proc = job.get("_proc")
            else:
                self.jobs.pop(jid, None)
                if jid in self.order:
                    self.order.remove(jid)
                self._persist_locked()
                self.cv.notify_all()
                return
        if proc is not None:
            _terminate_process(proc)

    def pause_job(self, jid):
        return bool(self.bulk_action("pause_all", [jid]))

    def resume_job(self, jid, persist=True):
        with self.cv:
            job = self.jobs.get(jid)
            if not job:
                return False
            if job["status"] not in ("paused", "error", "canceled"):
                return False
            was = job["status"]
            if job.get("error_kind") == "disk" and job.get("output_options"):
                # A user who changed the destination to recover from a full disk expects the new location.
                job["output_options"]["output_dir"] = self.api._settings["output_dir"]
                if job.get("download_key"):
                    job["download_key"] = choices.download_key(job, self.api._settings)
            key = job.get("download_key")
            if key and any(other is not job and self._is_active(other) and other.get("download_key") == key
                           and other.get("copy_suffix") == job.get("copy_suffix") for other in self.jobs.values()):
                return False
            self._cancel_retry_timer(jid)
            job["status"] = "queued"
            job["stage"] = "排队中…"
            if job.get("wait_live") and job.get("scheduled_at", 0) > time.time():
                job["stage"] = datetime.fromtimestamp(job["scheduled_at"]).strftime("预约录制 · %m-%d %H:%M")
            job["error"] = ""
            job["error_kind"] = ""
            job["error_action"] = ""
            job["detail"] = ""
            job["retrying"] = False
            job["speed"] = ""
            job["eta"] = ""
            if was != "paused":
                job["percent"] = 0.0
                job["downloaded"] = 0
                job["total"] = 0
                job["filepath"] = ""
                job["attempts"] = 0
            job.pop("_cancel", None)
            job.pop("_pause", None)
            job.pop("_stop_live", None)
            job.pop("_remove", None)
            job.pop("_auto", None)
            if jid not in self.pending:
                self.pending.appendleft(jid)
            if persist:
                self._persist_locked()
                self.cv.notify_all()
        return True

    def _fire_auto_requeue(self, jid):
        with self.cv:
            # A canceled timer may already be waiting on the lock. Never consume a newer retry.
            if self._retry_timers.get(jid) is not threading.current_thread():
                return
            self._retry_timers.pop(jid)
            self._auto_requeue(jid)

    def _auto_requeue(self, jid):
        with self.cv:
            job = self.jobs.get(jid)
            if not job or job.get("status") != "error" or not job.get("retrying") or job.get("_remove") or job.get("_cancel"):
                return
            job["attempts"] = int(job.get("attempts") or 0) + 1
            job["status"] = "queued"
            job["stage"] = "自动重试中…"
            job["error"] = ""
            job["error_kind"] = ""
            job["error_action"] = ""
            job["retrying"] = False
            job["_auto"] = True
            if jid not in self.pending:
                self.pending.appendleft(jid)
            self._persist_locked()
            self.cv.notify_all()

    def bulk_action(self, action, job_ids=None):
        if job_ids is not None and not isinstance(job_ids, list):
            return 0
        selected = None if job_ids is None else {jid for jid in job_ids if isinstance(jid, str)}
        clear_status = {"clear_finished": "done", "clear_failed": "error", "clear_canceled": "canceled"}.get(action)
        count = 0
        procs = []
        # Recheck eligibility atomically. Do not wait on child processes or write the file per row.
        with self.cv:
            for jid in self.order:
                if selected is not None and jid not in selected:
                    continue
                j = self.jobs.get(jid)
                if not j or j.get("_remove"):
                    continue
                status = j.get("status")
                if action == "pause_all" and self._is_active(j):
                    if status == "running":
                        j["_pause"] = True
                        if j.get("_proc") is not None:
                            procs.append(j["_proc"])
                    else:
                        self._cancel_retry_timer(jid)
                        j.update(status="paused", stage="已暂停", retrying=False, speed="", eta="")
                    count += 1
                elif ((action == "resume_all" and status == "paused") or
                      (action == "retry_failed" and status == "error" and not j.get("retrying")
                       and j.get("error_action") != "channel")):
                    count += int(self.resume_job(jid, persist=False))
                elif clear_status and status == clear_status and not j.get("retrying"):
                    self.jobs.pop(jid)
                    count += 1
            if count:
                if clear_status:
                    self.order = [jid for jid in self.order if jid in self.jobs]
                self._persist_locked()
                self.cv.notify_all()
        for proc in procs:
            _terminate_process(proc)
        return count

    def clear_finished(self):
        return self.bulk_action("clear_finished")

    def kill_all(self):
        with self.lock:
            for jid in list(self._retry_timers):
                self._cancel_retry_timer(jid)
            procs = [j.get("_proc") for j in self.jobs.values() if j.get("_proc")]
        for p in procs:
            _terminate_process(p)

    def _cleanup_job_partials_locked(self, jid, job):
        target = job.get("_tmp_target")
        if not target:
            return 0
        other_targets = [
            o.get("_tmp_target")
            for k, o in self.jobs.items()
            if k != jid and isinstance(o, dict) and o.get("_tmp_target")
            and o.get("status") in ("running", "queued")
        ]
        if target in other_targets:
            return 0
        exclude_names = []
        for ot in other_targets:
            try:
                op = Path(str(ot))
                exclude_names.extend([op.name, op.name + ".part", op.name + ".ytdl"])
            except Exception:  # noqa: BLE001
                pass
        return _cleanup_partial_files(target, since=job.get("started") or 0, exclude_names=exclude_names)

    def _find_recorded_live_file(self, job):
        for cand in (job.get("filepath"), job.get("_tmp_target")):
            if not cand:
                continue
            try:
                p = Path(str(cand))
                if p.is_file() and p.stat().st_size > 0:
                    return p
                parent = p.parent
                if parent.is_dir() and p.stem:
                    esc = glob.escape(p.stem)
                    for ext in (".ts", ".mp4", ".mkv", ".flv", ".m4a", ".mp3"):
                        for hit in parent.glob(f"{esc}*{ext}"):
                            if hit.is_file() and hit.stat().st_size > 0:
                                return hit
            except Exception as e:  # noqa: BLE001
                log("find live recorded file failed:", str(e)[:80])
        return None

    def _run_job(self, jid):
        with self.lock:
            job = self.jobs.get(jid)
        if not job:
            with self.cv:
                self.running = max(0, self.running - 1)
                self._sync_sleep_guard_locked()
                self.cv.notify_all()
            return
        proc = None
        audio_bak = None
        audio_bak_target = None
        audio_state = ""
        channel = channels.share_url(job.get("url"))
        channel_info = job.get("_channel_info") if channel else None
        input_info = channel_info or job.get("_resolved_info")
        try:
            with self.lock:
                if self.jobs.get(jid) is not job or job.get("status") != "queued" or job.get("_remove") or job.get("_cancel"):
                    return
                if channel and not channel_info:
                    job.update(status="error", retrying=False, error_kind="channel", error_action="channel",
                               error="临时地址未保留，请点「重新解析」。", stage="")
                    return
                expected_bytes = 0 if job.get("mode") in ("subs", "thumb") else int(job.get("expected_bytes") or 0)
            out_dir = choices.job_settings(job, getattr(self.api, "_settings", None) or {}).get("output_dir") or DEFAULT_OUTPUT_DIR
            ok_space, free_b, need_b = _check_disk_space(out_dir, expected_bytes=expected_bytes)
            if not ok_space:
                msg = (
                    f"磁盘空间不足：目标盘剩余约 {human_size(free_b)}，预计至少需要 {human_size(need_b)}。"
                    "请清理磁盘或到设置中更改保存位置。"
                )
                with self.lock:
                    job["status"] = "error"
                    job["error"] = msg
                    job["detail"] = f"output_dir={_redact_text(str(out_dir))}\nfree={free_b}\nrequired={need_b}"
                    job["error_kind"] = "disk"
                    job["error_action"] = "output"
                    job["retrying"] = False
                    job["stage"] = ""
                    job["speed"] = ""
                    job["eta"] = ""
                    self._persist_locked()
                try:
                    self.api._tray_notify("下载失败", msg)
                except Exception:  # noqa: BLE001
                    pass
                return
            # Resumed jobs keep only the canonical public page, never the signed CDN address.
            if (not input_info and job.get("douyin_public") and job.get("media_id")
                    and douyin.video_id(job["url"]) == job["media_id"]):
                proxy = "" if job.get("_direct") else self.api._effective_proxy(url=job["url"])
                refreshed = douyin.public_info(job["media_id"], proxy, lambda: bool(
                    job.get("_remove") or job.get("_cancel") or job.get("_pause")))
                with self.lock:
                    if self.jobs.get(jid) is not job or job.get("status") != "queued":
                        return
                    if refreshed:
                        input_info = job["_resolved_info"] = refreshed
                        job["thumbnail"] = refreshed.get("thumbnail", "")
            for attempt_no in range(2):
                if attempt_no > 0:
                    with self.lock:
                        if self.jobs.get(jid) is not job or job.get("_remove") or job.get("_cancel") or job.get("_pause"):
                            break
                        job["selector"] = _repair_video_selector(job)
                        job["percent"] = 0.0
                        job["downloaded"] = 0
                        job["status"] = "queued"
                        job["stage"] = "正在补拉音轨…"
                        self._persist_locked()
                if not job.get("_direct"):
                    try:
                        if getattr(self.api, "_auto_proxy_dead", lambda: False)():
                            with self.lock:
                                job["_direct"] = True
                    except Exception:  # noqa: BLE001
                        pass
                cmd = self.api.build_download_cmd(job)
                with self.lock:
                    ok_status = (job.get("status") == "queued") if attempt_no == 0 else (job.get("status") in ("queued", "running"))
                    if self.jobs.get(jid) is not job or not ok_status or job.get("_remove") or job.get("_cancel"):
                        return
                    is_live = bool(job.get("is_live"))
                log("RUN", subprocess.list2cmdline(cmd))
                with self.lock:
                    ok_status2 = (job.get("status") == "queued") if attempt_no == 0 else (job.get("status") in ("queued", "running"))
                    if self.jobs.get(jid) is not job or not ok_status2 or job.get("_remove") or job.get("_cancel"):
                        return
                    job["status"] = "running"
                    job["retrying"] = False
                    job["stage"] = ("等待开播…" if job.get("wait_live") else "正在录制直播…") if is_live else ("正在补拉音轨…" if attempt_no else "正在连接…")
                    job["started"] = time.time()
                cflags = (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP) if is_live else CREATE_NO_WINDOW
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE if input_info else subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=cflags, env=_child_env(),
                )
                _attach_proc_job(proc)
                if input_info:
                    try:
                        proc.stdin.write(json.dumps(input_info, ensure_ascii=True) + "\n")
                        proc.stdin.close()
                    except BrokenPipeError:
                        pass
                with self.lock:
                    job["_proc"] = proc
                    need_stop = bool(job.get("_cancel") or job.get("_pause") or job.get("_remove")
                                     or job.get("status") != "running" or self.jobs.get(jid) is not job)
                    need_live_stop = bool(job.get("_stop_live"))
                if need_stop:
                    _terminate_process(proc)
                elif need_live_stop:
                    threading.Thread(
                        target=stop_live_process_gracefully,
                        args=(proc, 5.0, _terminate_process),
                        daemon=True,
                    ).start()
                tail = deque(maxlen=40)
                sidecar = ""
                assert proc.stdout is not None
                for raw in iter(proc.stdout.readline, ""):
                    with self.lock:
                        stop_now = bool(job.get("_cancel") or job.get("_pause") or job.get("_remove"))
                    if stop_now:
                        _terminate_process(proc)
                        break
                    line = raw.rstrip("\r\n")
                    if not line:
                        continue
                    tail.append(re.sub(r"https?://\S+", "[视频地址]", line) if input_info else line)
                    if line.startswith("@PROG|"):
                        parts = line.split("|")
                        if len(parts) >= 7:
                            pct = _to_float(parts[1])
                            speed = parts[2].strip()
                            eta = parts[3].strip()
                            dl = _to_float(parts[4])
                            tot = _to_float(parts[5]) or _to_float(parts[6])
                            with self.lock:
                                if pct is not None:
                                    job["percent"] = max(0.0, min(100.0, pct))
                                job["speed"] = "" if speed in ("", "NA", "Unknown") else speed
                                job["eta"] = "" if eta in ("", "NA", "Unknown") else eta
                                if dl:
                                    job["downloaded"] = dl
                                if tot:
                                    job["total"] = tot
                                if not job.get("_stop_live"):
                                    target_stage = "正在录制直播…" if job.get("is_live") else ("正在补拉音轨…" if attempt_no else "正在下载…")
                                    if job["stage"] != target_stage:
                                        job["stage"] = target_stage
                    elif line.startswith("@TMP|"):
                        parts = line.split("|")
                        if len(parts) >= 2:
                            # yt-dlp %(filename)s already includes the file extension.
                            base = parts[1].strip()
                            if base and base != "NA":
                                with self.lock:
                                    job["_tmp_target"] = base
                                    if is_live:
                                        job["stage"] = "正在录制直播…"
                    elif line.startswith("@SIDE|") and job.get("mode") in ("thumb", "subs"):
                        sidecar = sidecar_output(line.split("|", 1)[1], job["mode"], out_dir) or sidecar
                    elif line.startswith("@FILE|"):
                        p = line.split("|", 1)[1].strip()
                        with self.lock:
                            job["filepath"] = p
                    else:
                        m = re.match(r"^\[(Merger|ExtractAudio|VideoConvertor|FixupM3u8|EmbedThumbnail|Metadata|SubtitlesConvertor|ModifyChapters|SplitChapters)\]\s*", line)
                        if m:
                            with self.lock:
                                job["stage"] = STAGE_NAMES.get(m.group(1), "正在处理…")
                                job["percent"] = 100.0
                                job["speed"] = ""
                                job["eta"] = ""
                rc = proc.wait()
                if channel and rc == 0 and job["mode"] == "video" and _media_audio_stream_present(job.get("filepath")) is None:
                    rc = 1
                    tail.append("ERROR: 视频文件无法读取")
                if (
                    rc == 0 and not is_live and not channel and job.get("mode") == "video"
                    and not (job.get("_cancel") or job.get("_pause") or job.get("_remove") or job.get("_stop_live"))
                ):
                    with self.lock:
                        out_file = str(job.get("filepath") or job.get("_tmp_target") or "")
                    has_audio = _media_audio_stream_present(out_file)
                    if has_audio is False and attempt_no == 0 and out_file and Path(out_file).is_file():
                        try:
                            src_p = Path(out_file)
                            bak_p = src_p.with_name(src_p.name + ".noaudio.bak")
                            if bak_p.exists():
                                bak_p.unlink()
                            os.replace(src_p, bak_p)
                            audio_bak = bak_p
                            audio_bak_target = str(src_p)
                        except Exception as e:  # noqa: BLE001
                            log("stage silent file for audio repair failed:", str(e)[:100])
                            audio_bak = None
                            audio_bak_target = None
                            break
                        with self.lock:
                            job.pop("_tmp_target", None)
                            job["filepath"] = ""
                            self._persist_locked()
                        log("video output had no audio stream, auto-repairing with audio merge selector:", jid)
                        _close_proc_job(proc)
                        proc = None
                        continue
                    if attempt_no == 1:
                        if audio_bak is not None:
                            try:
                                if audio_bak.exists():
                                    audio_bak.unlink()
                            except Exception:  # noqa: BLE001
                                pass
                            audio_bak = None
                            audio_bak_target = None
                        if has_audio is False:
                            audio_state = "silent_source"
                        elif has_audio is True:
                            audio_state = "healed"
                break
            notify = None
            retry_delay = 0
            with self.lock:
                if job.get("_cancel") or job.get("_remove"):
                    job["status"] = "canceled"
                    job["stage"] = ""
                    job["speed"] = ""
                    job["eta"] = ""
                    job["percent"] = 0.0
                    job["retrying"] = False
                    self._cleanup_job_partials_locked(jid, job)
                elif job.get("_stop_live"):
                    job.pop("_stop_live", None)
                    job["speed"] = ""
                    job["eta"] = ""
                    job["retrying"] = False
                    recorded = self._find_recorded_live_file(job)
                    if recorded is not None:
                        job["status"] = "done"
                        job["filepath"] = str(recorded)
                        job["percent"] = 100.0
                        job["stage"] = "直播录制已停止并保存"
                        job["finished"] = time.time()
                        notify = ("直播录制已保存", job.get("title") or "")
                    else:
                        job["status"] = "canceled"
                        job["stage"] = "已停止录制（尚未写入有效视频内容）"
                        job["percent"] = 0.0
                elif job.get("_pause"):
                    job["status"] = "paused"
                    job["stage"] = "已暂停（可点击继续续传）"
                    job["speed"] = ""
                    job["eta"] = ""
                    job["retrying"] = False
                    job.pop("_pause", None)
                elif channel and rc != 0:
                    job.update(status="error", stage="", speed="", eta="", retrying=False,
                               error="视频号下载未完成，临时地址可能已过期。请点「重新解析」。",
                               error_kind="channel", error_action="channel", detail="")
                    job.pop("_channel_info", None)
                    notify = ("下载失败", job["error"])
                elif rc == 0 and job.get("wait_live") and not job.get("filepath"):
                    job.update(status="error", stage="", speed="", eta="", retrying=False,
                               error="没有录到直播内容。请确认这是支持预约的直播间链接。", error_kind="live")
                    notify = ("预约录制未完成", job["error"])
                elif rc == 0 and job.get("mode") in ("subs", "thumb") and not sidecar:
                    reason = ("没有生成 SRT 字幕，请检查视频是否有字幕以及所选字幕语言。"
                              if job["mode"] == "subs" else "没有生成 JPG 封面，请检查视频是否提供可用封面。")
                    job.update(status="error", error=reason, error_kind="no_output", error_action="",
                               filepath="", stage="", speed="", eta="", percent=0.0, retrying=False)
                    notify = ("下载失败", reason)
                elif rc == 0:
                    if sidecar:
                        job["filepath"] = sidecar
                    job.pop("_resolved_info", None)
                    job["status"] = "done"
                    job["percent"] = 100.0
                    job["stage"] = ""
                    job["speed"] = ""
                    job["eta"] = ""
                    job["retrying"] = False
                    job["finished"] = time.time()
                    job.pop("_channel_info", None)
                    if job.get("download_key") and job.get("filepath"):
                        try:
                            self._completed_files().remember(job["download_key"], job["filepath"], out_dir)
                        except (OSError, ValueError) as e:
                            log("could not save download record:", type(e).__name__)
                    if audio_state == "healed":
                        job["stage"] = "已自动补全音轨"
                        notify = ("下载完成（已补全音轨）", job.get("title") or "")
                    elif audio_state == "silent_source":
                        job["stage"] = "源无可用音轨（已保存画面）"
                        notify = ("下载完成（源无音轨）", job.get("title") or "")
                    else:
                        notify = ("下载完成", job.get("title") or "")
                else:
                    cls = classify_error("\n".join(tail))
                    if xhs.is_share(job["url"]) and cls["kind"] == "format" and "no video formats found" in "\n".join(tail).lower():
                        cls.update(friendly=xhs.NO_SOURCE, action="xhs")
                    detail = cls["detail"] or "\n".join(list(tail)[-8:])[:700]
                    job["detail"] = detail
                    job["error_kind"] = cls["kind"]
                    job["error_action"] = cls["action"]
                    job["speed"] = ""
                    job["eta"] = ""
                    try:
                        auto = bool(self.api._settings.get("auto_retry", True))
                    except Exception:  # noqa: BLE001
                        auto = True
                    attempts = int(job.get("attempts") or 0)
                    raw_tail = "\n".join(tail)
                    if "--downloader" in cmd and not job.get("_no_aria2") and "aria2" in raw_tail.lower():
                        job["_no_aria2"] = True
                    proxy_fallback = False
                    proxy_fail = cls["kind"] == "proxy" or (
                        cls["kind"] in ("network", "other") and _looks_like_proxy_transport_error(raw_tail)
                    )
                    if "--proxy" in cmd and not job.get("_direct") and proxy_fail:
                        try:
                            can_fb = bool(self.api._can_fallback_direct())
                        except Exception:  # noqa: BLE001
                            can_fb = False
                        if can_fb:
                            job["_direct"] = True
                            proxy_fallback = True
                    if (job.get("douyin_public") and job.get("_resolved_info")
                            and cls["kind"] in ("forbidden", "notfound", "format")):
                        job.pop("_resolved_info", None)
                        retry_delay = 1 if auto and attempts == 0 else 0
                        job.update(status="error", error="抖音分享页的视频地址暂不可用，请重新解析或登录抖音后重试。",
                                   retrying=bool(retry_delay), error_action="" if retry_delay else "douyin",
                                   stage="正在刷新抖音视频地址…" if retry_delay else "")
                    elif job.get("_resolved_info") and cls["kind"] in ("forbidden", "notfound", "format"):
                        # The CDN address expired. The next attempt may only refresh the original share once.
                        job.pop("_resolved_info", None)
                        retry_delay = 1 if auto else 0
                        job.update(status="error", error="小红书视频地址暂不可用，请重新解析完整分享链接。",
                                   retrying=bool(auto), error_action="" if auto else "xhs",
                                   stage="正在刷新小红书视频地址…" if auto else "")
                    elif proxy_fallback:
                        retry_delay = 1
                        job["status"] = "error"
                        job["retrying"] = True
                        job["error"] = cls["friendly"]
                        job["stage"] = "系统代理连接失败，1 秒后自动改用直连重试"
                    elif auto and cls["kind"] in ("network", "rate", "other") and attempts < 2:
                        retry_delay = 3 * (attempts + 1)
                        job["status"] = "error"
                        job["retrying"] = True
                        job["error"] = cls["friendly"]
                        job["stage"] = f"{retry_delay} 秒后自动重试（第 {attempts + 1} 次）"
                    else:
                        job["status"] = "error"
                        job["retrying"] = False
                        job["error"] = cls["friendly"]
                        job["stage"] = ""
                        self._cleanup_job_partials_locked(jid, job)
                        notify = ("下载失败", job["error"])
                self._persist_locked()
            if notify:
                try:
                    self.api._tray_notify(notify[0], notify[1])
                except Exception:  # noqa: BLE001
                    pass
            if retry_delay:
                with self.lock:
                    if (self.jobs.get(jid) is not job or job.get("status") != "error"
                            or not job.get("retrying") or job.get("_cancel") or job.get("_remove")):
                        return
                    timer = threading.Timer(retry_delay, self._fire_auto_requeue, args=(jid,))
                    timer.daemon = True
                    self._cancel_retry_timer(jid)
                    self._retry_timers[jid] = timer
                    timer.start()
        except Exception as e:  # noqa: BLE001
            log("job exception:", repr(e))
            with self.lock:
                job["status"] = "error"
                job["retrying"] = False
                job["error"] = "下载过程出现异常：" + str(e)
                job["detail"] = _redact_text(repr(e))
                job["error_kind"] = "other"
                job["error_action"] = ""
                job["stage"] = ""
                if not job.get("_pause") and not job.get("_cancel") and not job.get("_stop_live"):
                    self._cleanup_job_partials_locked(jid, job)
        finally:
            if audio_bak is not None:
                try:
                    if audio_bak.exists() and audio_bak_target:
                        target_p = Path(str(audio_bak_target))
                        if target_p.exists():
                            target_p.unlink()
                        os.replace(audio_bak, target_p)
                except Exception as e:  # noqa: BLE001
                    log("restore pre-repair video failed:", str(e)[:100])
            if proc is not None and proc.poll() is None:
                _terminate_process(proc)
            _close_proc_job(proc)
            with self.cv:
                job.pop("_proc", None)
                if job.get("_remove") and self.jobs.get(jid) is job:
                    self.jobs.pop(jid, None)
                    if jid in self.order:
                        self.order.remove(jid)
                self.running = max(0, self.running - 1)
                self._sync_sleep_guard_locked()
                self._persist_locked()
                self.cv.notify_all()

    def snapshot(self):
        with self.lock:
            jobs = self._public_jobs_locked(80)
            for item in jobs:
                item.pop("output_options", None)
                if self.jobs[item["id"]].get("_pause") and item.get("status") == "running":
                    item["pausing"] = True
            queued = sum(1 for i in self.pending if self.jobs.get(i, {}).get("status") == "queued")
            active = sum(1 for j in self.jobs.values() if self._is_active(j))
            return {"jobs": jobs, "queued": queued, "running": self.running, "active": active}


def _latest_ytdlp_version():
    last_err = None
    for _ in range(3):
        try:
            req = urllib.request.Request(
                "https://pypi.org/pypi/yt-dlp/json",
                headers={"User-Agent": "VideoGrab/1.0", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read()
            data = json.loads(raw.decode("utf-8"))
            v = (data.get("info") or {}).get("version")
            if v:
                return v, None
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(0.6)
    try:
        req = urllib.request.Request(
            "https://github.com/yt-dlp/yt-dlp/releases/latest",
            headers={"User-Agent": "VideoGrab/1.0"},
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            final = r.geturl()
        m = re.search(r"/releases/tag/([^/?#]+)$", final)
        if m:
            return m.group(1).lstrip("v"), None
    except Exception as e:  # noqa: BLE001
        last_err = e
    return None, last_err


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _download_file(url, dest, attempts=2, expected_sha256="", min_size=1_000_000):
    """Download a file and verify size/SHA-256 before returning success."""
    want = str(expected_sha256 or "").lower().strip()
    if want and not re.fullmatch(r"[0-9a-f]{64}", want):
        return False, RuntimeError("期望的 SHA-256 格式无效")
    if urllib.parse.urlsplit(str(url or "")).scheme != "https":
        return False, RuntimeError("仅允许 HTTPS 下载")
    last_err = None
    for _ in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "VideoGrab/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                expected = (r.headers.get("Content-Length") or "").strip()
                shutil.copyfileobj(r, f, length=256 * 1024)
            size = Path(dest).stat().st_size
            if expected.isdigit() and int(expected) != size:
                last_err = RuntimeError(f"下载不完整（{size}/{expected} 字节）")
                continue
            if size < min_size:
                last_err = RuntimeError("下载的文件过小")
                continue
            if want and not hmac.compare_digest(_sha256_file(dest), want):
                last_err = RuntimeError("下载文件 SHA-256 校验失败")
                continue
            return True, None
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(0.5)
    # fallback: system curl.exe (fixed System32 path, HTTPS only)
    curl = _curl_exe()
    if curl:
        for _ in range(2):
            try:
                p = subprocess.run(
                    [curl, "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
                     "--connect-timeout", "20", "--max-time", "300", "-o", dest, url],
                    capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=320,
                )
                if p.returncode == 0 and Path(dest).is_file() and Path(dest).stat().st_size >= min_size:
                    if want and not hmac.compare_digest(_sha256_file(dest), want):
                        last_err = RuntimeError("下载文件 SHA-256 校验失败")
                        continue
                    return True, None
                last_err = RuntimeError(f"curl 退出码 {p.returncode}")
            except Exception as e:  # noqa: BLE001
                last_err = e
    try:
        Path(dest).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return False, last_err


# ============================================================
# In-app login: dedicated WebView2 window + tiny CDP client
# ============================================================
EMBED_LOGIN = {
    "哔哩哔哩": (["SESSDATA"], ["bilibili.com"]),
    "YouTube": (["LOGIN_INFO", "SAPISID", "__Secure-3PSID"], ["youtube.com"]),
    "抖音": (["sessionid", "sessionid_ss", "sid_tt"], ["douyin.com"]),
    "小红书": (["web_session"], ["xiaohongshu.com"]),
    "微博": (["SUB"], ["weibo.com", "weibo.cn"]),
    "TikTok": (["sessionid", "sessionid_ss"], ["tiktok.com"]),
    "X（Twitter）": (["auth_token"], ["x.com", "twitter.com"]),
    "Instagram": (["sessionid"], ["instagram.com"]),
    "Facebook": (["c_user"], ["facebook.com"]),
    "Niconico": (["user_session"], ["nicovideo.jp"]),
    "网易云音乐": (["MUSIC_U"], ["music.163.com", "163.com"]),
    "QQ音乐": (["qm_keyst", "qqmusic_key"], ["qq.com"]),
}


def _platform_auth_fingerprint(cookies, platform_name):
    """Stable in-memory fingerprint of a platform's auth cookies (never persisted/logged)."""
    spec = EMBED_LOGIN.get(platform_name) or ([], [])
    names = set(spec[0] or [])
    now = time.time()
    entries = []
    for c in cookies or []:
        if not isinstance(c, dict):
            continue
        nm = str(c.get("name") or "")
        if nm not in names:
            continue
        exp = _to_float(c.get("expires")) or 0
        if exp > 0 and exp < now:
            continue
        entries.append([
            str(c.get("domain") or "").lower(),
            str(c.get("path") or "/"),
            nm,
            str(c.get("value") or ""),
        ])
    entries.sort()
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False).encode("utf-8")).hexdigest()


def _pick_port():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port
    except Exception:  # noqa: BLE001
        return 0


def _login_helper_cmd(url, port, platform, storage_dir):
    args = ["--login-helper", str(url), str(int(port)), f"登录 · {platform} — {APP_NAME}", str(storage_dir)]
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve()), *args]


def _login_helper_main(argv):
    """Isolated child process for in-app login: exposes CDP only while this window is alive."""
    try:
        url, port, title, storage = str(argv[0]), int(argv[1]), str(argv[2]), str(argv[3])
        import webview
        webview.settings["REMOTE_DEBUGGING_PORT"] = port
        win = webview.create_window(title, url=url, width=1040, height=780, min_size=(880, 600),
                                    background_color="#ffffff", text_select=True)
        state = {"closing": False}

        def _on_closing():
            if state["closing"]:
                return True
            state["closing"] = True

            def _later():
                time.sleep(1.4)
                try:
                    win.destroy()
                except Exception:  # noqa: BLE001
                    pass

            threading.Thread(target=_later, daemon=True).start()
            return False

        try:
            win.events.closing += _on_closing
        except Exception:  # noqa: BLE001
            pass
        webview.start(private_mode=False, storage_path=storage)
        return 0
    except Exception:  # noqa: BLE001
        return 1


class _MiniWS:
    """Minimal RFC6455 client, enough for localhost Chrome DevTools Protocol calls."""

    def __init__(self, url, timeout=8):
        if not url.startswith("ws://"):
            raise RuntimeError("unsupported ws url")
        hostport, path = url[5:].split("/", 1)
        host, port = hostport.split(":")
        if host.lower() not in ("127.0.0.1", "localhost"):
            raise RuntimeError("ws host not allowed")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("handshake closed")
            buf += chunk
        head, rest = buf.split(b"\r\n\r\n", 1)
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("ws handshake rejected")
        self.buf = rest
        self.id = 0

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise RuntimeError("ws closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode, payload=b""):
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_text(self):
        chunks = []
        while True:
            b0, b1 = self._read(2)
            fin = b0 & 0x80
            opcode = b0 & 0x0F
            masked = b1 & 0x80
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            if ln > MAX_WS_FRAME:
                raise RuntimeError("ws frame too large")
            mask = self._read(4) if masked else None
            payload = self._read(ln)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0x8:
                raise RuntimeError("ws closed by peer")
            if opcode in (0x1, 0x2, 0x0):
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", "replace")

    def call(self, method, params=None, timeout=8):
        self.id += 1
        mid = self.id
        self._send_frame(0x1, json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8"))
        deadline = time.time() + timeout
        while time.time() < deadline:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            try:
                self.sock.settimeout(max(0.1, remaining))
            except Exception:  # noqa: BLE001
                pass
            msg = json.loads(self._recv_text())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result") or {}
        raise RuntimeError("cdp timeout")

    def close(self):
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


def _clean_cookie_field(value, repl=" "):
    return re.sub(r"[\x00-\x1f\x7f]", repl, str(value or ""))


def _write_cookies_file(cookies, dest):
    """Write cookies as a Netscape cookies.txt that yt-dlp understands (atomic, field-sanitized)."""
    lines = ["# Netscape HTTP Cookie File", "# This file is generated by yt-dlp desktop. Do not edit.", ""]
    seen = set()
    for c in cookies or []:
        if not isinstance(c, dict):
            continue
        name = _clean_cookie_field(c.get("name") or "", " ").strip()
        value = _clean_cookie_field(c.get("value") or "", " ").replace("\t", " ")
        raw_domain = str(c.get("domain") or "").strip()
        if re.search(r"[\x00-\x1f\x7f\s]", raw_domain):
            continue
        domain = raw_domain.lower()
        if not name or not domain:
            continue
        if not re.fullmatch(r"\.?[a-z0-9.-]+", domain) or ".." in domain:
            continue
        path = _clean_cookie_field(c.get("path") or "/", " ").strip() or "/"
        key = (name, domain, path)
        if key in seen:
            continue
        seen.add(key)
        try:
            exp = int(float(c.get("expires") or 0))
        except Exception:  # noqa: BLE001
            exp = 0
        if exp < 0:
            exp = 0
        sub = "TRUE" if domain.startswith(".") else "FALSE"
        secure = "TRUE" if c.get("secure") else "FALSE"
        prefix = "#HttpOnly_" if c.get("httpOnly") else ""
        lines.append(f"{prefix}{domain}\t{sub}\t{path}\t{secure}\t{exp}\t{name}\t{value}")
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    _restrict_acl(target)
    return len(seen)


def _read_cookie_file(path):
    """Parse a Netscape cookies.txt file into a list of cookie dicts."""
    p = Path(str(path or ""))
    out = []
    if not path or not p.is_file():
        return out
    try:
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw.strip():
                continue
            http_only = raw.startswith("#HttpOnly_")
            if raw.startswith("#") and not http_only:
                continue
            line = raw[len("#HttpOnly_"):] if http_only else raw
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            out.append({"domain": parts[0], "path": parts[2] or "/", "secure": str(parts[3]).upper() == "TRUE",
                        "expires": _to_float(parts[4]) or 0, "name": parts[5], "value": parts[6], "httpOnly": http_only})
    except Exception as e:  # noqa: BLE001
        log("parse cookie snapshot failed:", e)
    return out


def _domain_matches(cookie_domain, domains):
    d = str(cookie_domain or "").lstrip(".").lower()
    for x in domains:
        if d == x or d.endswith("." + x):
            return True
    return False


PLATFORM_IDS = {
    "哔哩哔哩": "bilibili", "抖音": "douyin", "小红书": "xhs", "微博": "weibo", "YouTube": "youtube",
    "TikTok": "tiktok", "X（Twitter）": "x", "Instagram": "ig", "Facebook": "fb",
    "Niconico": "nico", "网易云音乐": "netease", "QQ音乐": "qqmusic",
}


def _valid_profile_id(profile_id):
    return bool(re.fullmatch(r"p[0-9A-Za-z]{1,20}", str(profile_id or "")))


def _profile_file(platform_name, profile_id):
    slug = PLATFORM_IDS.get(str(platform_name or ""))
    if not slug or not _valid_profile_id(profile_id):
        return None
    try:
        pdir = (DATA_DIR / "profiles").resolve()
        target = (pdir / f"{slug}_{profile_id}.json").resolve()
    except Exception:  # noqa: BLE001
        return None
    if target.parent != pdir:
        return None
    return target


def _dpapi_protect(data: bytes) -> bytes:
    if os.name != "nt" or not data:
        return data
    try:
        import ctypes.wintypes as wt

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, wt.DWORD, ctypes.POINTER(DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wt.BOOL
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        k32.LocalFree.restype = ctypes.c_void_p
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
        blob_out = DATA_BLOB()
        if not crypt32.CryptProtectData(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out)):
            return data
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            k32.LocalFree(blob_out.pbData)
    except Exception:  # noqa: BLE001
        return data


def _dpapi_unprotect(data: bytes) -> bytes:
    if os.name != "nt" or not data:
        return data
    try:
        import ctypes.wintypes as wt

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, wt.DWORD, ctypes.POINTER(DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wt.BOOL
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        k32.LocalFree.restype = ctypes.c_void_p
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
        blob_out = DATA_BLOB()
        if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out)):
            return data
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            k32.LocalFree(blob_out.pbData)
    except Exception:  # noqa: BLE001
        return data


def _protect_profile_text(text):
    raw = text.encode("utf-8")
    if os.name == "nt":
        enc = _dpapi_protect(raw)
        if enc != raw:
            return "dpapi:" + base64.b64encode(enc).decode("ascii")
    return text


def _unprotect_profile_text(text):
    if str(text or "").startswith("dpapi:"):
        return _dpapi_unprotect(base64.b64decode(text[6:])).decode("utf-8", "replace")
    return text


def _write_profile_record(platform_name, profile_id, prof):
    target = _profile_file(platform_name, profile_id)
    if target is None:
        raise ValueError("invalid profile id")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(_protect_profile_text(json.dumps(prof, ensure_ascii=False)), encoding="utf-8")
    os.replace(tmp, target)
    _restrict_acl(target)
    return target


def _read_profile_record(platform_name, profile_id):
    target = _profile_file(platform_name, profile_id)
    if target is None or not target.is_file():
        return None
    try:
        data = json.loads(_unprotect_profile_text(target.read_text(encoding="utf-8")))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


# ============================================================
# Link extraction (foreground clipboard prompt + batch paste)
# ============================================================
VIDEO_HOSTS = (
    "bilibili.com", "b23.tv", "bili2233.cn", "bilibili.tv", "youtube.com", "youtu.be",
    "douyin.com", "iesdouyin.com", "ixigua.com", "xiaohongshu.com", "xhslink.com",
    "weibo.com", "weibo.cn", "weibo.tv", "acfun.cn", "youku.com", "iqiyi.com", "v.qq.com",
    "qq.com", "sohu.com", "douyu.com", "huya.com", "zhihu.com", "baidu.com", "haokan.baidu.com",
    "tiktok.com", "x.com", "twitter.com", "t.co", "instagram.com", "facebook.com", "fb.watch",
    "twitch.tv", "reddit.com", "redd.it", "vimeo.com", "dailymotion.com", "nicovideo.jp",
    "music.163.com", "163.com", "soundcloud.com", "bandcamp.com", "kuaishou.com", "pipix.com",
    "pearvideo.com", "miaopai.com", "hongguoduanju.com", "novelquickapp.com",
)
_MEDIA_EXTS = (".mp4", ".m3u8", ".mpd", ".webm", ".flv", ".mkv", ".mov", ".ts")
HONGGUO_PAGE_HOSTS = ("hongguoduanju.com", "novelquickapp.com")
_URL_RE = re.compile(r"https?://[^\s<>\"'，。；！？、）】》\[\]]+", re.I)
_BV_RE = re.compile(r"\b(BV[0-9A-Za-z]{10})\b(\?[^\s<>\"'，。；！？、）】》\[\]]+)?")
_CLIP_ALIASES = {
    "b23.tv": "哔哩哔哩", "bili2233.cn": "哔哩哔哩", "bilibili.tv": "哔哩哔哩", "youtu.be": "YouTube",
    "v.douyin.com": "抖音", "xhslink.com": "小红书", "t.co": "X（Twitter）", "vm.tiktok.com": "TikTok",
    "vt.tiktok.com": "TikTok", "fb.watch": "Facebook", "redd.it": "Reddit", "b23.wtf": "哔哩哔哩",
    "hongguoduanju.com": "红果短剧", "novelquickapp.com": "红果短剧",
}


def _url_host(url):
    try:
        from urllib.parse import urlparse
        return (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def _is_hongguo_page_url(url):
    """Hongguo detail/player/share page URLs (not direct media URLs) have no yt-dlp extractor."""
    host = _url_host(url)
    if not host or not any(host == h or host.endswith("." + h) for h in HONGGUO_PAGE_HOSTS):
        return False
    clean = str(url or "").split("?", 1)[0].split("#", 1)[0].lower()
    return not clean.endswith(_MEDIA_EXTS)


def _is_supported_link(url):
    host = _url_host(url)
    if host and any(host == h or host.endswith("." + h) for h in VIDEO_HOSTS):
        return True
    low = (url or "").lower().split("?")[0].split("#")[0]
    return low.endswith(_MEDIA_EXTS)


def _extract_supported_links(text, limit=30):
    """Extract supported video links (and bare Bilibili BV ids) from arbitrary pasted text."""
    urls = []
    seen = set()
    seen_bv = set()
    for m in _URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(").,;:!?]}>'\"，。；：！？）】》")
        if not _is_supported_link(u):
            continue
        if u in seen:
            continue
        seen.add(u)
        urls.append(u)
        bm = _BV_RE.search(u)
        if bm:
            seen_bv.add(bm.group(1))
        if len(urls) >= limit:
            return urls
    for m in _BV_RE.finditer(_URL_RE.sub(" ", text or "")):
        bv = m.group(1)
        if not m.group(2) and bv in seen_bv:
            continue
        seen_bv.add(bv)
        u = "https://www.bilibili.com/video/" + bv + (m.group(2) or "").rstrip(").,;:!?")
        if u not in seen:
            seen.add(u)
            urls.append(u)
        if len(urls) >= limit:
            break
    return urls


# ============================================================
# Windows shell integration: taskbar pin + autostart
# ============================================================
_START_MENU_LNK = Path(os.environ.get("APPDATA") or str(Path.home())) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "yt-dlp.lnk"
_PINNED_LNK = Path(os.environ.get("APPDATA") or str(Path.home())) / "Microsoft" / "Internet Explorer" / "Quick Launch" / "User Pinned" / "TaskBar" / "yt-dlp.lnk"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _app_exe():
    if getattr(sys, "frozen", False):
        try:
            return str(Path(sys.executable).resolve())
        except Exception:  # noqa: BLE001
            return sys.executable
    return ""


def _taskbar_pinned():
    try:
        return _PINNED_LNK.is_file()
    except Exception:  # noqa: BLE001
        return False


def _autostart_get():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as k:
            v, _t = winreg.QueryValueEx(k, "yt-dlp")
            return bool(v)
    except Exception:  # noqa: BLE001
        return False


def _autostart_set(enabled):
    try:
        import winreg
        if enabled:
            exe = _app_exe()
            if not exe:
                return False, "当前是源码调试模式，正式版（yt-dlp.exe）才能设置开机自启动。"
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, "yt-dlp", 0, winreg.REG_SZ, f'"{exe}"')
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, "yt-dlp")
            except FileNotFoundError:
                pass
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:140]


def _create_shortcut(lnk_path, exe):
    def q(p):
        return "'" + str(p).replace("'", "''") + "'"
    ps = (
        "$ErrorActionPreference='Stop';"
        "$ws=New-Object -ComObject WScript.Shell;"
        f"$sc=$ws.CreateShortcut({q(lnk_path)});"
        f"$sc.TargetPath={q(exe)};"
        f"$sc.WorkingDirectory={q(Path(exe).parent)};"
        f"$sc.IconLocation={q(exe + ',0')};"
        "$sc.Description='yt-dlp';$sc.Save()"
    )
    try:
        Path(lnk_path).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW)
        return True
    except Exception as e:  # noqa: BLE001
        log("create shortcut failed:", e)
        return False


def _pin_to_taskbar():
    exe = _app_exe()
    if not exe:
        return {"ok": False, "pinned": False, "message": "当前是源码调试模式，请用正式版 yt-dlp.exe 固定到任务栏。"}
    if _taskbar_pinned():
        return {"ok": True, "pinned": True, "message": "yt-dlp 已固定在任务栏。"}
    try:
        _create_shortcut(_START_MENU_LNK, exe)
    except Exception:  # noqa: BLE001
        pass
    start_q = "'" + str(_START_MENU_LNK).replace("'", "''") + "'"
    ps = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"$start={start_q};"
        "$sh=New-Object -ComObject Shell.Application;"
        "$f=$sh.Namespace((Split-Path $start));"
        "$i=$f.ParseName('yt-dlp.lnk');"
        "$i.InvokeVerb('taskbarpin');"
        "Start-Sleep -Milliseconds 1600"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW)
    except Exception as e:  # noqa: BLE001
        log("pin invoke failed:", e)
    if _taskbar_pinned():
        return {"ok": True, "pinned": True, "message": "已固定到任务栏 ✓"}
    return {"ok": True, "pinned": False, "message": "已创建开始菜单快捷方式。请右键任务栏上的 yt-dlp 图标 → 选择「固定到任务栏」。"}


# ============================================================
# Cloud self-update (GitHub repo manifest + release assets)
# ============================================================
def _looks_like_proxy_transport_error(text):
    low = str(text or "").lower()
    hints = (
        "proxyerror", "unable to connect to proxy", "tunnel connection failed",
        "proxy authentication", "http error 407", "sockshttpsconnection",
        "sockshttpconnection", "socks5connection", "failed to establish a new connection",
        "winerror 10061", "connection refused", "connection reset", "connection aborted",
    )
    return any(h in low for h in hints)


def _ver_key(v):
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


_UNINSTALL_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\yt-dlp-desktop"


def _update_manifest_urls():
    urls = [
        f"https://github.com/{UPDATE_REPO}/releases/latest/download/version.json",
        f"https://raw.githubusercontent.com/{UPDATE_REPO}/main/version.json",
        f"https://cdn.jsdelivr.net/gh/{UPDATE_REPO}@main/version.json",
    ]
    override = (os.environ.get("YTDLP_UPDATE_MANIFEST_URL") or "").strip()
    if override.startswith("https://"):
        urls.insert(0, override)
    return urls


def _is_primary_manifest_url(url):
    return str(url or "").strip() == f"https://github.com/{UPDATE_REPO}/releases/latest/download/version.json"


_UPDATE_PROXY_CTX = contextvars.ContextVar("yt_dlp_update_proxy", default="")


@contextlib.contextmanager
def _update_proxy_scope(proxy):
    token = _UPDATE_PROXY_CTX.set(str(proxy or "").strip())
    try:
        yield
    finally:
        _UPDATE_PROXY_CTX.reset(token)


def _active_update_proxy():
    p = str(_UPDATE_PROXY_CTX.get() or "").strip()
    return p if p and _valid_proxy_url(p) else ""


def _curl_proxy_cfg_bytes(proxy):
    escaped = str(proxy or "").strip().replace("\\", "\\\\").replace('"', '\\"')
    return f'proxy = "{escaped}"\nnoproxy = ""\n'.encode("utf-8")


def _urllib_proxy_handler(proxy):
    if proxy and re.match(r"^https?://", proxy, re.I):
        return urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    return None


def _probe_update_url_reachable(url, timeout=5):
    """Lightweight HEAD reachability check for update_url without following external redirects.
    Returns True (2xx/3xx confirmed), False (explicit 404/410 missing asset), or None (network inconclusive)."""
    if not _valid_update_url(url):
        return False
    proxy = _active_update_proxy()
    curl = _curl_exe()
    if curl:
        try:
            cmd = [curl, "-sS", "-I", "--proto", "=https",
                   "--connect-timeout", "3", "--max-time", str(max(3, min(timeout, 6)))]
            run_kw = {"capture_output": True, "timeout": timeout + 4, "creationflags": CREATE_NO_WINDOW}
            if proxy:
                cmd += ["--config", "-"]
                run_kw["input"] = _curl_proxy_cfg_bytes(proxy)
            cmd += ["-o", os.devnull, "-w", "%{http_code}", "-A", f"yt-dlp-desktop/{APP_VERSION}", url]
            p = subprocess.run(cmd, **run_kw)
            code_txt = (p.stdout or b"").decode("ascii", "ignore").strip()
            if code_txt.isdigit():
                code = int(code_txt)
                if code in (200, 206, 301, 302, 303, 307, 308):
                    return True
                if code in (404, 410):
                    return False
        except Exception as e:  # noqa: BLE001
            log("curl probe update_url failed:", str(e)[:80])
    try:
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        handlers = [_NoRedirect]
        ph = _urllib_proxy_handler(proxy)
        if ph is not None:
            handlers.append(ph)
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, method="HEAD", headers={
            "User-Agent": f"yt-dlp-desktop/{APP_VERSION}",
            "Cache-Control": "no-cache",
        })
        try:
            with opener.open(req, timeout=max(3, min(timeout, 5))) as r:
                status = int(getattr(r, "status", 0) or r.getcode() or 0)
                if status in (200, 206, 301, 302, 303, 307, 308):
                    return True
                if status in (404, 410):
                    return False
        except urllib.error.HTTPError as he:
            if he.code in (301, 302, 303, 307, 308):
                return True
            if he.code in (404, 410):
                return False
    except Exception as e:  # noqa: BLE001
        log("urllib probe update_url failed:", str(e)[:90])
    return None


def _curl_exe():
    cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    if cand.is_file():
        return str(cand)
    if os.name != "nt":
        return shutil.which("curl") or shutil.which("curl.exe") or ""
    return ""


def _curl_bytes(url, timeout=8, max_bytes=512 * 1024):
    """Fetch a small HTTPS URL with the system curl.exe (schannel TLS)."""
    if not str(url or "").startswith("https://"):
        return b""
    curl = _curl_exe()
    if not curl:
        return b""
    proxy = _active_update_proxy()
    try:
        cmd = [curl, "-fsSL", "--proto", "=https", "--proto-redir", "=https",
               "--connect-timeout", "4", "--max-time", str(max(4, min(timeout, 8)))]
        run_kw = {"capture_output": True, "timeout": timeout + 6, "creationflags": CREATE_NO_WINDOW}
        if proxy:
            cmd += ["--config", "-"]
            run_kw["input"] = _curl_proxy_cfg_bytes(proxy)
        cmd += ["-A", f"yt-dlp-desktop/{APP_VERSION}", url]
        p = subprocess.run(cmd, **run_kw)
        if p.returncode == 0 and p.stdout and len(p.stdout) <= max_bytes:
            return p.stdout
    except Exception as e:  # noqa: BLE001
        log("curl fetch failed:", str(e)[:80])
    return b""


def _urllib_bytes(url, timeout=4, max_bytes=512 * 1024):
    if not str(url or "").startswith("https://"):
        return b""
    proxy = _active_update_proxy()
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": f"yt-dlp-desktop/{APP_VERSION}",
            "Cache-Control": "no-cache", "Pragma": "no-cache",
        })
        ph = _urllib_proxy_handler(proxy)
        if ph is not None:
            opener = urllib.request.build_opener(ph)
            with opener.open(req, timeout=timeout) as r:
                raw = r.read(max_bytes + 1)
        else:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(max_bytes + 1)
        return raw if len(raw) <= max_bytes else b""
    except Exception as e:  # noqa: BLE001
        log("urllib fetch failed:", str(e)[:90])
        return b""


def _validate_manifest_fields(info):
    if not isinstance(info, dict):
        return "清单格式错误"
    latest = str(info.get("version") or "").strip()
    if not _valid_version(latest):
        return "清单版本号无效"
    sha = str(info.get("sha256") or "").lower().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        return "清单缺少有效 sha256"
    if not _valid_update_url(info.get("update_url")):
        return "清单更新地址不受信任"
    try:
        size = int(info.get("update_size") or 0)
    except Exception:  # noqa: BLE001
        return "清单更新包大小无效"
    if size <= 0 or size > 160 * 1024 * 1024:
        return "清单更新包大小无效"
    return ""


def _fetch_update_manifest():
    """Fetch the newest manifest: curl.exe first (fast schannel TLS), urllib as fallback.
    Only HTTPS sources with complete, valid fields are accepted.
    Non-primary sources advertising a newer version are probed against update_url to reject stale 404 ghost tags."""
    last_err = "network unavailable"
    urls = _update_manifest_urls()
    rejected_urls = set()
    unverified_fallback = None
    t0 = time.time()
    for _pass in range(2):
        for url in urls:
            if url in rejected_urls:
                continue
            if time.time() - t0 > 14:
                return unverified_fallback if unverified_fallback else (None, last_err)
            raw = _curl_bytes(url, timeout=7) or _urllib_bytes(url, timeout=4)
            if not raw:
                continue
            try:
                data = json.loads(raw.decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                last_err = "invalid manifest"
                continue
            err = _validate_manifest_fields(data)
            if err:
                last_err = err
                continue
            latest = str(data.get("version") or "").strip()
            if not _is_primary_manifest_url(url) and _ver_key(latest) > _ver_key(APP_VERSION):
                reachable = _probe_update_url_reachable(data.get("update_url"), timeout=5)
                if reachable is False:
                    log("rejecting manifest with missing update_url (404/410):", url, latest)
                    last_err = "manifest asset unreachable (404)"
                    rejected_urls.add(url)
                    continue
                if reachable is None:
                    if unverified_fallback is None:
                        unverified_fallback = (data, url)
                    continue
            return data, url
    if unverified_fallback is not None:
        return unverified_fallback
    return None, last_err


def _http_download(url, progress=None, timeout=600, max_bytes=160 * 1024 * 1024, expected_size=0):
    """Download the update zip. Prefers system curl.exe with size polling; urllib fallback."""
    if not _valid_update_url(url):
        raise RuntimeError("非受信更新地址")
    proxy = _active_update_proxy()
    tmp_dir = DATA_DIR / "updates"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"_download-{uuid.uuid4().hex}.tmp"
    curl = _curl_exe()
    if curl:
        try:
            cmd = [curl, "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                   "--connect-timeout", "10", "--max-time", str(timeout), "--retry", "2"]
            popen_kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                        "creationflags": CREATE_NO_WINDOW}
            cfg_bytes = None
            if proxy:
                cmd += ["--config", "-"]
                popen_kw["stdin"] = subprocess.PIPE
                cfg_bytes = _curl_proxy_cfg_bytes(proxy)
            cmd += ["-A", f"yt-dlp-desktop/{APP_VERSION}", "-o", str(tmp), url]
            proc = subprocess.Popen(cmd, **popen_kw)
            if cfg_bytes is not None and getattr(proc, "stdin", None) is not None:
                try:
                    proc.stdin.write(cfg_bytes)
                    proc.stdin.close()
                except Exception:  # noqa: BLE001
                    pass
            t0 = time.time()
            last_size = -1
            too_big = False
            while proc.poll() is None:
                if time.time() - t0 > timeout + 15:
                    _terminate_process(proc)
                    break
                if tmp.is_file():
                    got = tmp.stat().st_size
                    if got > max_bytes:
                        too_big = True
                        _terminate_process(proc)
                        break
                    if progress and got != last_size:
                        last_size = got
                        progress(got, expected_size or got)
                time.sleep(0.25)
            rc = proc.returncode
            if too_big:
                raise RuntimeError("更新包超过大小限制")
            if rc == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                size = tmp.stat().st_size
                if size > max_bytes:
                    raise RuntimeError("更新包超过大小限制")
                if expected_size and size != int(expected_size):
                    raise RuntimeError(f"更新包大小与清单不一致（{size}/{expected_size} 字节）")
                if progress:
                    progress(size, expected_size or size)
                return tmp.read_bytes()
            log("curl download unsuccessful (rc=%s), trying urllib" % rc)
        except RuntimeError:
            raise
        except Exception as e:  # noqa: BLE001
            log("curl download failed:", str(e)[:100])
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
    req = urllib.request.Request(url, headers={
        "User-Agent": f"yt-dlp-desktop/{APP_VERSION}",
        "Cache-Control": "no-cache",
    })
    ph = _urllib_proxy_handler(proxy)
    resp = (urllib.request.build_opener(ph).open(req, timeout=25) if ph is not None
            else urllib.request.urlopen(req, timeout=25))
    with resp as r:
        total = int(r.headers.get("Content-Length") or 0) or int(expected_size or 0)
        chunks = []
        got = 0
        while True:
            b = r.read(65536)
            if not b:
                break
            got += len(b)
            if got > max_bytes:
                raise RuntimeError("更新包超过大小限制")
            chunks.append(b)
            if progress:
                progress(got, total)
        data = b"".join(chunks)
        if expected_size and len(data) != int(expected_size):
            raise RuntimeError(f"更新包大小与清单不一致（{len(data)}/{expected_size} 字节）")
        return data


def _sync_uninstall_display_version(version=None, exe_path=None):
    """Update HKCU Uninstall DisplayVersion ONLY if the uninstall key already exists
    and its InstallLocation matches the current executable's directory (never creates keys)."""
    if os.name != "nt":
        return False
    ver = str(APP_VERSION if version is None else version).strip().lstrip("vV")
    exe = str(_app_exe() if exe_path is None else exe_path).strip()
    if not ver or not _valid_version(ver) or not exe:
        return False
    try:
        cur_dir = os.path.normcase(os.path.normpath(os.path.abspath(str(Path(exe).parent))))
    except Exception:  # noqa: BLE001
        return False
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _UNINSTALL_REG_KEY,
            0,
            winreg.KEY_READ | winreg.KEY_SET_VALUE,
        ) as k:
            try:
                loc, _t = winreg.QueryValueEx(k, "InstallLocation")
            except FileNotFoundError:
                return False
            loc_str = str(loc or "").strip().strip('"')
            if not loc_str:
                return False
            reg_dir = os.path.normcase(os.path.normpath(os.path.abspath(loc_str)))
            if reg_dir != cur_dir:
                return False
            try:
                cur_disp, _dt = winreg.QueryValueEx(k, "DisplayVersion")
                if str(cur_disp or "").strip() == ver:
                    return True
            except FileNotFoundError:
                pass
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, ver)
            log("synced HKCU Uninstall DisplayVersion ->", ver)
            return True
    except FileNotFoundError:
        return False
    except Exception as e:  # noqa: BLE001
        log("sync uninstall DisplayVersion failed:", str(e)[:100])
        return False


def _pending_update_guard(api):
    """Startup update guard:
    1) Sync HKCU Uninstall DisplayVersion for packaged installs whose InstallLocation matches;
    2) Surface and consume one-shot last_update_error.txt produced by apply_update.ps1 rollbacks;
    3) Detect pending_version.txt when an update did not advance APP_VERSION and pause re-prompting."""
    try:
        exe = _app_exe()
        if exe:
            _sync_uninstall_display_version(APP_VERSION, exe)
    except Exception as e:  # noqa: BLE001
        log("uninstall DisplayVersion sync error:", str(e)[:100])

    consumed_err = False
    try:
        ef = DATA_DIR / "updates" / "last_update_error.txt"
        if ef.is_file():
            raw_err = ""
            try:
                raw_err = ef.read_text(encoding="utf-8-sig", errors="replace")
            finally:
                try:
                    ef.unlink(missing_ok=True)
                except Exception as ue:  # noqa: BLE001
                    log("remove last_update_error.txt failed:", str(ue)[:80])
            clean_err = re.sub(r"\s+", " ", raw_err).strip()
            safe_err = _redact_text(clean_err)[:160].strip()
            if safe_err.startswith("ROLLBACK_FAILED:"):
                api._rollback_failed = True
                detail = safe_err[len("ROLLBACK_FAILED:"):].strip()
                msg = (
                    f"上次自动更新失败且回滚未完成，如程序异常请重新安装：{detail}"
                    if detail else "上次自动更新失败且回滚未完成，如程序异常请重新安装。"
                )
            else:
                msg = (
                    f"上次自动更新失败并已自动回滚到原版本：{safe_err}"
                    if safe_err else "上次自动更新失败并已自动回滚到原版本，请稍后重试。"
                )
            log("consumed last_update_error:", safe_err or "(empty)")
            api._set_update(phase="error", message=msg)
            consumed_err = True
    except Exception as e:  # noqa: BLE001
        log("last update error guard failed:", str(e)[:100])

    try:
        pf = DATA_DIR / "updates" / "pending_version.txt"
        if not pf.is_file():
            return
        pending = pf.read_text(encoding="utf-8-sig", errors="replace").strip().lstrip("vV")
        if pending and _ver_key(pending) > _ver_key(APP_VERSION):
            try:
                pf.unlink(missing_ok=True)
            except Exception as ue:  # noqa: BLE001
                log("remove pending_version.txt failed:", str(ue)[:80])
            log("pending update did not change app version:", pending)
            s = dict(api._settings)
            s["update_skipped_version"] = pending
            api._settings = s
            if save_settings_file(s):
                _restrict_acl(SETTINGS_PATH)
            if not consumed_err:
                api._set_update(phase="error", message=f"更新后版本未变化（仍为 v{APP_VERSION}），已暂停对该版本的更新提示。")
        else:
            # Current app is already at or newer than pending_version.
            # Keep very fresh markers briefly while the updater's liveness window finishes; clean stale markers.
            try:
                age = time.time() - pf.stat().st_mtime
                if age >= 60:
                    pf.unlink(missing_ok=True)
            except Exception as ue:  # noqa: BLE001
                log("cleanup stale pending_version.txt failed:", str(ue)[:80])
    except Exception as e:  # noqa: BLE001
        log("pending update guard failed:", str(e)[:100])


WEBVIEW2_DOWNLOAD_URL = "https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/"


def _get_monitor_work_areas():
    return _win32_get_monitor_work_areas(log_fn=log)


def _show_webview2_dialog(title, message, offer_download=True):
    """Show a native Windows MessageBoxW dialog (safe when sys.stderr is None)."""
    res = 0
    if os.name == "nt":
        try:
            # MB_OKCANCEL(0x1) | MB_ICONWARNING(0x30) | MB_SETFOREGROUND(0x10000)
            flags = (0x00000001 if offer_download else 0x00000000) | 0x00000030 | 0x00010000
            res = int(ctypes.windll.user32.MessageBoxW(None, str(message), str(title), flags) or 0)
        except Exception as e:  # noqa: BLE001
            log("MessageBoxW failed:", repr(e))
            res = 0
    if offer_download and res == 1:  # IDOK == 1
        try:
            webbrowser.open(WEBVIEW2_DOWNLOAD_URL)
        except Exception as e:  # noqa: BLE001
            log("open WebView2 download URL failed:", repr(e))
    return res


def _show_single_instance_notice():
    """Inform the user when another instance holds the mutex but could not be brought to foreground."""
    if os.name != "nt":
        return 0
    try:
        # MB_OK(0x0) | MB_ICONINFORMATION(0x40) | MB_SETFOREGROUND(0x10000)
        return int(ctypes.windll.user32.MessageBoxW(
            None,
            f"{APP_NAME} 已在运行中，但未能自动唤醒主窗口。\n请查看系统托盘图标并右键点击「显示主窗口」。",
            f"{APP_NAME} 已在运行",
            0x00010040,
        ) or 0)
    except Exception as e:  # noqa: BLE001
        log("single instance notice dialog failed:", repr(e))
        return 0


def _main_hwnd_file() -> Path:
    return DATA_DIR / "main_window.hwnd"


def _window_process_path(hwnd):
    if os.name != "nt" or _wintypes is None:
        return ""
    try:
        wt = _wintypes
        user32 = ctypes.windll.user32
        _configure_user32_win64(user32)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        h = k32.OpenProcess(0x1000, False, pid.value)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value
        finally:
            k32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _record_main_hwnd(hwnd=None):
    """Best-effort record the main window HWND to DATA_DIR for fast tray-hidden reactivation."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        _configure_user32_win64(user32)
        target_hwnd = int(hwnd or 0)
        if not target_hwnd and _wintypes is not None:
            my_pid = os.getpid()
            found = []
            EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def _cb(h, _lp):
                try:
                    pid = _wintypes.DWORD(0)
                    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    if pid.value == my_pid:
                        n = user32.GetWindowTextLengthW(h)
                        if n:
                            buf = ctypes.create_unicode_buffer(n + 1)
                            user32.GetWindowTextW(h, buf, n + 1)
                            title = (buf.value or "").strip()
                            if title == APP_NAME and not title.startswith("登录 · "):
                                found.append(int(h))
                except Exception:  # noqa: BLE001
                    pass
                return True

            user32.EnumWindows(EnumProc(_cb), 0)
            if found:
                target_hwnd = found[0]
        if target_hwnd > 0:
            me = os.path.normcase(os.path.abspath(_app_exe() or sys.executable))
            payload = {"hwnd": target_hwnd, "pid": os.getpid(), "exe": me}
            _main_hwnd_file().write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return True
    except Exception as e:  # noqa: BLE001
        log("record main hwnd failed:", repr(e))
    return False


def _clear_main_hwnd():
    try:
        p = _main_hwnd_file()
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("pid") not in (None, os.getpid()):
                    return
            except Exception:  # noqa: BLE001
                pass
            p.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        log("clear main hwnd failed:", repr(e))


def _is_matching_main_window(user32, hwnd, me):
    """Verify hwnd is a main window of the same executable (allows hidden tray windows, excludes login helpers)."""
    try:
        if not hwnd:
            return False
        _configure_user32_win64(user32)
        is_win = getattr(user32, "IsWindow", None)
        if callable(is_win) and not is_win(hwnd):
            return False
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return False
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = (buf.value or "").strip()
        if title.startswith("登录 · ") or title != APP_NAME:
            return False
        exe = _window_process_path(hwnd)
        return bool(exe) and os.path.normcase(os.path.abspath(exe)) == me
    except Exception:  # noqa: BLE001
        return False


def _restore_and_focus_hwnd(user32, hwnd):
    """Restore a hidden (tray) or minimized window without un-maximizing a maximized window."""
    _configure_user32_win64(user32)
    SW_SHOWMAXIMIZED = 3
    SW_SHOW = 5
    SW_RESTORE = 9
    vis_fn = getattr(user32, "IsWindowVisible", None)
    iconic_fn = getattr(user32, "IsIconic", None)
    zoomed_fn = getattr(user32, "IsZoomed", None)
    is_visible = bool(vis_fn(hwnd)) if callable(vis_fn) else True
    is_iconic = bool(iconic_fn(hwnd)) if callable(iconic_fn) else False
    is_zoomed = bool(zoomed_fn(hwnd)) if callable(zoomed_fn) else False
    if is_zoomed:
        if not is_visible:
            user32.ShowWindow(hwnd, SW_SHOWMAXIMIZED)
    else:
        if not is_visible:
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.ShowWindow(hwnd, SW_RESTORE)
        elif is_iconic:
            user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)


def _activate_existing_instance():
    try:
        user32 = ctypes.windll.user32
        _configure_user32_win64(user32)
        me = os.path.normcase(os.path.abspath(_app_exe() or sys.executable))

        # Fast path: check recorded main window HWND in DATA_DIR (still strictly validated).
        try:
            hp = _main_hwnd_file()
            if hp.is_file():
                data = json.loads(hp.read_text(encoding="utf-8"))
                rec_hwnd = int((data or {}).get("hwnd") or 0) if isinstance(data, dict) else 0
                if rec_hwnd > 0 and _is_matching_main_window(user32, rec_hwnd, me):
                    _restore_and_focus_hwnd(user32, rec_hwnd)
                    return True
        except Exception as e:  # noqa: BLE001
            log("activate via recorded hwnd failed:", repr(e))

        # Fallback: EnumWindows across ALL top-level windows (including hidden tray windows),
        # strictly matching APP_NAME & same executable and excluding "登录 · " windows.
        found = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, lparam):
            if _is_matching_main_window(user32, hwnd, me):
                found.append(hwnd)
            return True

        user32.EnumWindows(EnumProc(_cb), 0)
        for hwnd in found:
            _restore_and_focus_hwnd(user32, hwnd)
            return True
    except Exception as e:  # noqa: BLE001
        log("activate existing instance failed:", repr(e))
    return False


def _cleanup_on_exit(api):
    """Run each shutdown cleanup step independently so one failure never skips the rest."""
    for step_name, fn in (
        ("pause_all_for_exit", lambda: api._manager.pause_all_for_exit()),
        ("kill_all", lambda: api._manager.kill_all()),
        ("release_sleep_guard", lambda: _set_download_sleep_guard(False)),
        ("embedded_login_cancel", lambda: api.embedded_login_cancel()),
        ("tray_stop", lambda: api._tray_stop()),
        ("clear_main_hwnd", _clear_main_hwnd),
    ):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            log(f"exit cleanup {step_name} failed:", repr(e))


class Api:
    def __init__(self):
        self._window = None
        self._cdp_port = 0
        self._login_state = None
        self._login_lock = threading.RLock()
        self._login_epoch = 0
        self._clip_ignored = set()
        self._clip_session_ignored = set()
        self._update_lock = threading.RLock()
        self._ytdlp_update_lock = threading.Lock()
        self._update_state = {"phase": "idle"}
        self._last_update_info = None
        self._settings_lock = threading.RLock()
        self._parse_lock = threading.RLock()
        self._parse_procs = {}
        self._parse_cancelled = set()
        self._channel_sources = {}
        self._resolved_sources = {}
        self._settings = load_settings()
        self._env_probe_lock = threading.Lock()
        self._env_probe_done = False
        self._runtimes = []
        self._ytdlp_version = ""
        self._ffmpeg_version = ""
        self._platforms = self._load_platforms()
        self._extractors = self._load_extractors()
        self._manager = DownloadManager(self)
        self._tray = None
        self._edge = None
        self._quitting = False
        self._restored_jobs = int(getattr(self._manager, "restored_count", 0) or 0)
        try:
            self._migrate_login_profiles()
        except Exception as e:  # noqa: BLE001
            log("migrate login profiles error:", str(e)[:100])
        _pending_update_guard(self)
        threading.Thread(target=self._probe_env_versions, daemon=True).start()
        threading.Thread(target=self._delayed_cleanup, daemon=True).start()

    def _probe_env_versions(self):
        """Probe JS runtimes, yt-dlp and ffmpeg versions asynchronously so first paint is instant."""
        runtimes = []
        yt_ver = ""
        ff_ver = ""
        try:
            runtimes = detect_runtimes()
        except Exception as e:  # noqa: BLE001
            log("detect_runtimes failed:", repr(e))
        try:
            if bool(YTDLP):
                code, out = run_capture([str(YTDLP), "--version"], timeout=20)
                yt_ver = strip_ansi(out).strip().splitlines()[-1].strip() if code == 0 and out.strip() else ""
        except Exception as e:  # noqa: BLE001
            log("probe yt-dlp version failed:", repr(e))
        try:
            ffmpeg = FFMPEG if (FFMPEG and FFMPEG.is_file()) else None
            if ffmpeg:
                code, out = run_capture([str(ffmpeg), "-version"], timeout=15)
                first = strip_ansi(out).strip().splitlines()[0] if out.strip() else ""
                m = re.search(r"ffmpeg version (\S+)", first)
                ff_ver = m.group(1).split("-")[0] if m else first[:30]
        except Exception as e:  # noqa: BLE001
            log("probe ffmpeg version failed:", repr(e))
        lock = getattr(self, "_env_probe_lock", None) or contextlib.nullcontext()
        with lock:
            self._runtimes = runtimes
            if yt_ver:
                self._ytdlp_version = yt_ver
            if ff_ver:
                self._ffmpeg_version = ff_ver
            self._env_probe_done = True

    def env_status(self):
        lock = getattr(self, "_env_probe_lock", None) or contextlib.nullcontext()
        with lock:
            return {
                "ok": True,
                "done": bool(getattr(self, "_env_probe_done", True)),
                "ytdlp_ok": bool(YTDLP),
                "ytdlp_version": self._ytdlp_version,
                "ffmpeg_ok": bool(FFMPEG and FFMPEG.is_file()),
                "ffmpeg_version": self._ffmpeg_version,
                "aria2_ok": bool(_find_aria2c()),
                "runtimes": list(self._runtimes or []),
            }

    def _delayed_cleanup(self):
        try:
            time.sleep(25)
            with self._update_lock:
                if self._update_state.get("phase") in BUSY_UPDATE_PHASES:
                    return
                pf = DATA_DIR / "updates" / "pending_version.txt"
                if pf.is_file():
                    try:
                        pending = pf.read_text(encoding="utf-8-sig", errors="replace").strip().lstrip("vV")
                        if not pending or _ver_key(pending) <= _ver_key(APP_VERSION):
                            pf.unlink(missing_ok=True)
                    except Exception:  # noqa: BLE001
                        pass
                _prune_update_cache(self._settings.get("output_dir"))
            # After 25s of stable runtime on a packaged build, clean up any stale updater leftovers if idle.
            exe = _app_exe()
            if exe and not pf.exists() and not getattr(self, "_rollback_failed", False):
                app_dir = Path(exe).parent
                for name in ("_internal.bak", ".upd-stage-tmp"):
                    p = app_dir / name
                    if p.is_dir():
                        try:
                            if time.time() - p.stat().st_mtime >= 20:
                                shutil.rmtree(p, ignore_errors=True)
                        except Exception:  # noqa: BLE001
                            pass
                for name in ("yt-dlp.exe.bak", "version.txt.bak"):
                    p = app_dir / name
                    if p.is_file():
                        try:
                            if time.time() - p.stat().st_mtime >= 20:
                                p.unlink(missing_ok=True)
                        except Exception:  # noqa: BLE001
                            pass
                # Clean stale failed-rollback remnants (_internal.failed-* / yt-dlp.exe.failed-*) once safe
                for p in list(app_dir.iterdir()):
                    try:
                        nm = p.name
                        if nm.startswith("_internal.failed-") and p.is_dir():
                            if time.time() - p.stat().st_mtime >= 20:
                                shutil.rmtree(p, ignore_errors=True)
                        elif nm.startswith("yt-dlp.exe.failed-") and p.is_file():
                            if time.time() - p.stat().st_mtime >= 20:
                                p.unlink(missing_ok=True)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass

    # ---------- static data ----------
    def _load_platforms(self):
        try:
            data = json.loads(_resource("platforms.json").read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log("load platforms failed:", e)
            return {"groups": []}
        for group in data.get("groups", []):
            if group.get("id") == "cn" and not any(i.get("name") == "微信视频号" for i in group.get("items", [])):
                group["items"].insert(2, {
                    "name": "微信视频号", "short": "视频号", "color": "#07c160",
                    "domain": "weixin.qq.com/sph", "match": ["微信视频号", "WeChatChannels"],
                    "note": "点击解析或按回车会把本条公开链接交给 MTO（v.mtotech.com）和腾讯元宝解析。可能记录链接及 IP，不发送账号或 Cookie。",
                })
        return data

    def _load_extractors(self):
        try:
            return json.loads(_resource("extractors.json").read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log("load extractors failed:", e)
            return {"total": 0, "broken": 0, "working": 0, "items": []}

    def _platforms_with_counts(self):
        names = [it["name"].lower() for it in self._extractors.get("items", []) if not it.get("broken")]
        groups = []
        for g in self._platforms.get("groups", []):
            items = []
            for it in g.get("items", []):
                it2 = dict(it)
                terms = [m.lower() for m in it.get("match", [])]
                it2["adapters"] = sum(1 for nm in names if any(t in nm for t in terms))
                items.append(it2)
            groups.append({"id": g.get("id"), "name": g.get("name"), "items": items})
        return groups

    # ---------- helpers ----------
    def _proxy_bypass_patterns(self):
        try:
            return _parse_proxy_bypass(_get_system_proxy_bypass())
        except Exception:  # noqa: BLE001
            return []

    def _url_bypasses_system_proxy(self, url):
        if not url:
            return False
        host = _url_host_for_bypass(url)
        if not host:
            return False
        try:
            return _host_bypasses_proxy(host, self._proxy_bypass_patterns())
        except Exception:  # noqa: BLE001
            return False

    def _effective_proxy(self, s=None, url=None):
        s = s or self._settings
        proxy = str(s.get("proxy") or "").strip()
        if proxy:
            # Manual proxy always wins (including deliberate global/rule routing decisions).
            return proxy
        if s.get("use_system_proxy", True):
            sys_p = _get_system_proxy()
            if sys_p and self._url_bypasses_system_proxy(url):
                return ""
            return sys_p
        return ""

    def _proxy_is_manual(self, s=None):
        s = s or self._settings
        return bool(str(s.get("proxy") or "").strip())

    def _can_fallback_direct(self, s=None):
        """Auto system proxy (local proxy software / TUN) may safely fall back to direct."""
        s = s or self._settings
        if self._proxy_is_manual(s):
            return False
        if not s.get("use_system_proxy", True):
            return False
        try:
            sys_p = str(_get_system_proxy() or "").strip()
        except Exception:  # noqa: BLE001
            sys_p = ""
        if not sys_p or not _valid_proxy_url(sys_p):
            return False
        try:
            if _is_loopback_proxy(sys_p):
                return True
            return bool(_detect_tun_adapters())
        except Exception:  # noqa: BLE001
            return False

    def _auto_proxy_dead(self, s=None):
        s = s or self._settings
        if not self._can_fallback_direct(s):
            return False
        try:
            sys_p = str(_get_system_proxy() or "").strip()
            if not sys_p:
                return False
            return not _proxy_endpoint_listening(sys_p)
        except Exception:  # noqa: BLE001
            return False

    def _network_profile(self):
        """Detect active network mode: system proxy (rule/global), TUN, or direct."""
        try:
            sys_proxy = str(_get_system_proxy() or "").strip()
        except Exception:  # noqa: BLE001
            sys_proxy = ""
        try:
            tun_adapters = _detect_tun_adapters()
        except Exception:  # noqa: BLE001
            tun_adapters = []
        alive = False
        if sys_proxy and _valid_proxy_url(sys_proxy):
            try:
                alive = _proxy_endpoint_listening(sys_proxy)
            except Exception:  # noqa: BLE001
                alive = False
        if sys_proxy and (alive or not tun_adapters):
            mode = "system"
            label = "系统代理（规则/全局模式由本机代理软件分流）"
            if tun_adapters:
                label += " + TUN 虚拟网卡"
            if not alive:
                label += "（代理端口暂未监听，下载失败时自动改用直连）"
        elif tun_adapters:
            mode = "tun"
            label = "TUN 透明代理（" + "、".join(tun_adapters[:2]) + "），直连流量自动经 TUN 转发"
        else:
            mode = "direct"
            label = "直连（未检测到系统代理或 TUN 虚拟网卡）"
        return {
            "mode": mode,
            "label": label,
            "system_proxy": sys_proxy,
            "system_proxy_alive": alive,
            "tun_active": bool(tun_adapters),
            "tun_adapters": tun_adapters,
        }

    def _update_proxy_candidates(self):
        """Ordered proxies for update checks/downloads: configured -> system -> direct('')."""
        out = []
        try:
            eff = str(self._effective_proxy() or "").strip()
        except Exception:  # noqa: BLE001
            eff = ""
        try:
            sys_p = str(_get_system_proxy() or "").strip()
        except Exception:  # noqa: BLE001
            sys_p = ""
        for p in (eff, sys_p):
            if p and _valid_proxy_url(p) and p not in out:
                out.append(p)
        out.append("")
        return out

    def detect_system_proxy(self):
        prof = self._network_profile()
        proxy = prof["system_proxy"]
        tun = prof["tun_adapters"]
        mode = prof["mode"]
        if mode == "tun":
            return {
                "ok": True, "proxy": "", "mode": "tun", "tun_active": True, "tun_adapters": tun,
                "message": "检测到 TUN 透明代理（" + "、".join(tun[:2]) + "）：无需填写代理，保持直连即可自动经 TUN 转发。",
            }
        if proxy:
            msg = f"已检测到系统代理：{proxy}"
            if tun:
                msg += f"；同时检测到 TUN 虚拟网卡（{'、'.join(tun[:2])}）"
            if not prof["system_proxy_alive"]:
                msg += "；该端口当前未监听，下载将自动回退直连/TUN"
            return {
                "ok": True, "proxy": proxy, "mode": "system",
                "proxy_alive": prof["system_proxy_alive"],
                "tun_active": bool(tun), "tun_adapters": tun, "message": msg,
            }
        return {
            "ok": False, "proxy": "", "mode": "direct", "tun_active": False, "tun_adapters": [],
            "message": "未检测到系统代理或 TUN 虚拟网卡（当前为直连模式）",
        }

    def net_args(self, s=None, url=None, disable_proxy=False):
        s = s or self._settings
        args = []
        mode = s.get("cookie_mode")
        if mode == "browser" and s.get("browser"):
            snap = s.get("cookie_snapshot") or ""
            if snap and Path(snap).is_file():
                args += ["--cookies", snap]
            else:
                args += ["--cookies-from-browser", s["browser"]]
        elif mode == "file" and s.get("cookies_file") and Path(s["cookies_file"]).is_file():
            args += ["--cookies", s["cookies_file"]]
        proxy = "" if disable_proxy else self._effective_proxy(s, url=url)
        if proxy:
            args += ["--proxy", proxy]
        for rt in list(self._runtimes or []):
            args += ["--js-runtimes", f"{rt['name']}:{rt['path']}"]
        args += ["--ffmpeg-location", str(FFMPEG_DIR)]
        return args

    def build_download_cmd(self, job):
        s = choices.job_settings(job, self._settings)
        out_dir = Path(s.get("output_dir") or DEFAULT_OUTPUT_DIR)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            log("mkdir output failed:", e)
        try:
            frag = max(1, min(32, int(s.get("fragments") or 16)))
        except Exception:  # noqa: BLE001
            frag = 16
        template = str(s.get("filename_template") or "")
        if not _validate_filename_template(template):
            template = DEFAULT_SETTINGS["filename_template"]
        mode = job.get("mode") or "video"
        sections = _parse_sections_strict(job.get("sections") or "") or ""
        preset = ""
        if mode == "video" and not job.get("is_live"):
            if job.get("channel_codec"):
                preset = str(job["channel_codec"]).upper()
            elif job.get("height"):
                preset = f"{int(job['height'])}p"
        elif job.get("wait_live"):
            preset = datetime.fromtimestamp(job.get("scheduled_at") or job.get("created") or time.time()).strftime("%Y%m%d-%H%M%S")
        template = variant_template(template, mode, sections, s.get("audio_format"), editing=job.get("editing"),
                                    chapter=job.get("chapter"), duplicate=job.get("copy_suffix"), preset=preset)
        channel = bool(job.get("_channel_info"))
        resolved_note = bool(job.get("_resolved_info"))
        args = [
            str(YTDLP), "--ignore-config", "--encoding", "utf-8",
            "--newline", "--progress", "--no-simulate",
            "--progress-template",
            "download:@PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|"
            "%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s",
            "--print", "before_dl:@TMP|%(filename)s|%(ext)s",
            "--print", "after_move:@FILE|%(filepath)s",
            "-P", str(out_dir),
            "-o", template,
            "--no-playlist", "--http-chunk-size", "10M", "--no-overwrites",
            "--concurrent-fragments", str(frag),
            "--retries", "10", "--fragment-retries", "10", "--socket-timeout", "20",
            "--no-mtime",
        ]
        rl = str(s.get("rate_limit") or "").strip()
        if rl:
            args += ["--limit-rate", rl]
        if channel or resolved_note:
            args += ["--no-plugin-dirs", "--no-cache-dir", "--ffmpeg-location", str(FFMPEG_DIR)]
            if resolved_note:
                proxy = "" if job.get("_direct") else self._effective_proxy(s, url=job["url"])
                if proxy or job.get("_direct"):
                    args += ["--proxy", proxy]
        else:
            args += self.net_args(s, url=job.get("url"), disable_proxy=bool(job.get("_direct")))
        langs = str(s.get("sub_langs") or "zh.*,en.*").strip() or "zh.*,en.*"
        # Multi-connection HTTP downloader (aria2c): saturate bandwidth on direct/HTTP progressive
        # media; DASH/HLS stay native with --concurrent-fragments. Never used for live/sections,
        # and SOCKS proxies stay on native yt-dlp (aria2c only supports HTTP proxy options).
        proxy_for_engine = "" if job.get("_direct") else self._effective_proxy(s, url=job.get("url"))
        socks_proxy = bool(re.match(r"^socks", str(proxy_for_engine or ""), re.I))
        if (
            s.get("download_engine", "auto") != "native"
            and not job.get("is_live") and not job.get("_no_aria2")
            and not channel and not resolved_note and not sections and not socks_proxy and mode in ("video", "audio")
        ):
            aria = _find_aria2c()
            if aria:
                args += ["--downloader", f"http,ftp:{aria}"]
                conns = max(1, min(16, frag))
                if conns != 16:
                    args += ["--downloader-args", f"aria2c:-x{conns} -s{conns} -j{conns}"]
        if mode == "subs":
            args += ["--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", langs, "--convert-subs", "srt"]
            args += ["--print", "after_video:@SIDE|%(requested_subtitles.:.filepath)j"]
        elif mode == "thumb":
            args += ["--skip-download", "--write-thumbnail", "--convert-thumbnails", "jpg"]
            args += ["--print", "after_video:@SIDE|%(thumbnails.:.filepath)j"]
        elif mode == "audio":
            afmt = s.get("audio_format", "mp3")
            if afmt == "m4a":
                args += ["-f", "ba[ext=m4a]/ba/b", "-x", "--audio-format", "m4a"]
            else:
                args += ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "0"]
            if s.get("embed_thumbnail", True) and not channel:
                args += ["--embed-thumbnail"]
            if sections:
                args += ["--download-sections", "*" + sections, "--force-keyframes-at-cuts"]
        else:
            selector = str(job.get("selector") or "bv*+ba/b")
            if not re.fullmatch(r"[A-Za-z0-9_.,:=<>\-\+\[\]/*() ]{1,300}", selector):
                selector = "bv*+ba/b"
            if job.get("editing") and not job.get("is_live"):
                height = job.get("height") or 0
                cap = f"[height<=?{height}]" if height else ""
                selector = "b" if channel else f"bv*{cap}+ba/b{cap}"
                args += ["-S", "vcodec:h264,acodec:aac,res,fps", "--remux-video", "mp4"]
            args += ["-f", selector, "--merge-output-format", "mp4"]
            if job.get("is_live"):
                args += ["--hls-use-mpegts", "--no-part"]
                if job.get("wait_live"):
                    args += ["--wait-for-video", "30-60", "--match-filters", "is_live"]
            if sections:
                args += ["--download-sections", "*" + sections, "--force-keyframes-at-cuts"]
            if job.get("subtitles", s.get("subtitles")):
                args += ["--write-subs", "--write-auto-subs", "--sub-langs", langs, "--convert-subs", "srt"]
                if s.get("embed_subs"):
                    args += ["--embed-subs"]
        args += ["--load-info-json", "-"] if channel or resolved_note else ["--", job.get("_share_url") or job["url"]]
        return args

    # ---------- job controls / bulk ----------
    def pause_job(self, job_id):
        return {"ok": bool(self._manager.pause_job(job_id))}

    def resume_job(self, job_id):
        return {"ok": bool(self._manager.resume_job(job_id))}

    def stop_live_job(self, job_id):
        return {"ok": bool(self._manager.stop_live_job(job_id))}

    def bulk_job_action(self, action, job_ids=None):
        n = self._manager.bulk_action(str(action or ""), job_ids)
        return {"ok": True, "count": int(n or 0)}

    def clipboard_read(self, user_initiated=False):
        if not user_initiated:
            return {"ok": False, "text": "", "message": "仅允许由用户主动粘贴触发读取剪贴板"}
        return {"ok": True, "text": _read_clipboard_text()}

    # ---------- network / settings utilities ----------
    def test_proxy(self, proxy=None):
        explicit = proxy is not None
        raw_proxy = str(proxy if explicit else (self._effective_proxy() or ""))
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_proxy):
            return {"ok": False, "message": "代理地址包含非法字符"}
        proxy = raw_proxy.strip()
        route = "proxy"
        tun_adapters = []
        if not proxy:
            if explicit:
                return {"ok": False, "message": "未设置代理（也未检测到系统代理）"}
            try:
                tun_adapters = _detect_tun_adapters()
            except Exception:  # noqa: BLE001
                tun_adapters = []
            route = "tun" if tun_adapters else "direct"
        elif not re.match(r"^(https?|socks5h?)://[^\s]+$", proxy, re.I):
            return {"ok": False, "message": "代理格式不正确，示例：http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"}
        curl = _curl_exe()
        if not curl:
            return {"ok": False, "message": "测试需要系统 curl，当前不可用"}
        cfg_bytes = None
        if proxy:
            escaped_proxy = proxy.replace("\\", "\\\\").replace('"', '\\"')
            cfg_bytes = f'proxy = "{escaped_proxy}"\n'.encode("utf-8")
        probes = (
            ("cn", "国内", "https://api.bilibili.com/x/web-interface/nav"),
            ("global", "海外", "https://www.gstatic.com/generate_204"),
        )
        results = {}

        def _probe_one(key, label, endpoint):
            try:
                t0 = time.time()
                cmd = [curl, "-sS", "-o", os.devnull, "-w", "%{http_code}"]
                if cfg_bytes is not None:
                    cmd += ["--config", "-"]
                cmd += ["--connect-timeout", "6", "--max-time", "8", endpoint]
                kw = {"capture_output": True, "timeout": 12, "creationflags": CREATE_NO_WINDOW}
                if cfg_bytes is not None:
                    kw["input"] = cfg_bytes
                p = subprocess.run(cmd, **kw)
                code = (p.stdout or b"").decode("utf-8", "replace").strip()
                ms = int((time.time() - t0) * 1000)
                if p.returncode == 0 and code in ("200", "204", "301", "302"):
                    results[key] = {"ok": True, "label": label, "ms": ms, "host": _url_host(endpoint), "error": ""}
                else:
                    err = _redact_text((p.stderr or b"").decode("utf-8", "replace").strip())[:80]
                    results[key] = {"ok": False, "label": label, "ms": ms, "host": _url_host(endpoint),
                                    "error": err or f"HTTP {code or '无响应'}"}
            except Exception as e:  # noqa: BLE001
                results[key] = {"ok": False, "label": label, "ms": 0, "host": _url_host(endpoint),
                                "error": _redact_text(str(e))[:80]}

        threads = [threading.Thread(target=_probe_one, args=item, daemon=True) for item in probes]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=14)

        parts = []
        any_ok = False
        last_err = ""
        for key, label, _ep in probes:
            r = results.get(key) or {"ok": False, "label": label, "ms": 0, "error": "超时"}
            if r["ok"]:
                any_ok = True
                parts.append(f"{label}可用 {r['ms']} ms")
            else:
                last_err = r.get("error") or ""
                parts.append(f"{label}不通")
        prefix = ""
        if route == "tun":
            prefix = "TUN 模式（经透明代理直连）："
        elif route == "direct":
            prefix = "当前直连："
        base = {"route": route, "proxy": proxy, "tun_active": bool(tun_adapters)}
        if any_ok:
            return {**base, "ok": True, "message": prefix + " · ".join(parts), "results": results}
        fail_label = "连接失败" if route != "proxy" else "代理连接失败"
        msg = prefix + fail_label + "（" + " · ".join(parts) + (f"：{last_err}" if last_err else "") + "）"
        if route == "direct":
            msg += "；如需访问海外站点，请在设置中填写代理或开启代理软件的规则/全局/TUN 模式"
        return {**base, "ok": False, "message": msg, "results": results}

    def reset_settings(self):
        keep = ("cookie_mode", "browser", "cookies_file", "cookie_snapshot", "login_origin", "profiles", "active_profiles")
        s = dict(DEFAULT_SETTINGS)
        with self._settings_lock:
            for k in keep:
                if k in self._settings:
                    s[k] = self._settings[k]
            s["output_dir"] = self._settings.get("output_dir") or str(DEFAULT_OUTPUT_DIR)
            s["onboarded"] = True
            s = _normalize_settings(s)
            if not save_settings_file(s):
                return {"ok": False, "message": "保存设置失败，已保留原设置", "settings": self._settings}
            self._settings = s
        _restrict_acl(SETTINGS_PATH)
        with self._manager.cv:
            self._manager.cv.notify_all()
        self._sync_floating()
        return {"ok": True, "settings": s}

    def cleanup_cache(self):
        with self._update_lock:
            phase = self._update_state.get("phase")
            if phase in BUSY_UPDATE_PHASES or (DATA_DIR / "updates" / "pending_version.txt").exists():
                return {"ok": False, "message": "更新进行中，暂不能清理更新缓存"}
            removed, freed = _prune_update_cache(self._settings.get("output_dir"))
        for name in ("app.log.1", "app.log.2"):
            f = DATA_DIR / name
            if f.is_file():
                try:
                    size = f.stat().st_size
                    f.unlink()
                    freed += size
                    removed += 1
                except Exception:  # noqa: BLE001
                    pass
        return {"ok": True, "removed": removed, "freed_bytes": freed,
                "message": f"已清理 {removed} 项 · {human_size(freed) if freed else '0 B'}"}

    def export_diagnostics(self):
        try:
            import webview
            path = self._window.create_file_dialog(
                webview.SAVE_DIALOG, save_filename=f"yt-dlp-diagnostics-{datetime.now():%Y%m%d-%H%M%S}.zip",
                file_types=("ZIP (*.zip)", "所有文件 (*.*)"),
            )
            if isinstance(path, (list, tuple)):
                path = path[0] if path else ""
            if not path:
                return {"ok": False, "message": "已取消"}
            skip_keys = ("proxy", "clip_ignored", "handled_urls", "cookies_file", "cookie_snapshot",
                         "profiles", "active_profiles", "window_geom", "floating_position", "update_skipped_version")
            safe = {k: v for k, v in self._settings.items() if k not in skip_keys}
            if safe.get("output_dir"):
                safe["output_dir"] = _redact_text(str(safe["output_dir"]))
            jobs_safe = []
            for j in self._manager.snapshot().get("jobs", []):
                jobs_safe.append({
                    "id": j.get("id"), "mode": j.get("mode"), "status": j.get("status"),
                    "percent": j.get("percent"), "error_kind": j.get("error_kind"),
                    "attempts": j.get("attempts"),
                })
            info = {
                "app_version": APP_VERSION, "frozen": bool(getattr(sys, "frozen", False)),
                "ytdlp_version": self._ytdlp_version, "ffmpeg_version": self._ffmpeg_version,
                "runtimes": [{"name": r.get("name")} for r in (self._runtimes or [])],
                "jobs": jobs_safe, "settings": safe,
            }
            info = _redact_deep(info)
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                for lf in (LOG_PATH, LOG_PATH.with_name(LOG_PATH.name + ".1"), LOG_PATH.with_name(LOG_PATH.name + ".2")):
                    if lf.is_file():
                        try:
                            txt = _redact_text(lf.read_text(encoding="utf-8", errors="replace"))
                        except Exception:  # noqa: BLE001
                            txt = ""
                        z.writestr(lf.name, txt)
                z.writestr("info.json", json.dumps(info, ensure_ascii=False, indent=2))
            return {"ok": True, "path": str(path), "message": "诊断包已导出（已脱敏）"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "导出失败：" + str(e)[:80]}

    def export_settings(self):
        try:
            import webview
            path = self._window.create_file_dialog(
                webview.SAVE_DIALOG, save_filename="yt-dlp-settings.json",
                file_types=("JSON (*.json)", "所有文件 (*.*)"),
            )
            if isinstance(path, (list, tuple)):
                path = path[0] if path else ""
            if not path:
                return {"ok": False, "message": "已取消"}
            skip = ("clip_ignored", "handled_urls", "proxy", "cookies_file", "cookie_snapshot",
                    "profiles", "active_profiles", "update_skipped_version", "window_geom", "floating_position")
            data = {k: v for k, v in self._settings.items() if k not in skip}
            if data.get("output_dir"):
                data["output_dir"] = _redact_text(str(data["output_dir"]))
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return {"ok": True, "message": "设置已导出（已移除代理凭据、Cookie 与账号信息）"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "导出失败：" + str(e)[:80]}

    def import_settings(self):
        try:
            import webview
            res = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=("JSON (*.json)", "所有文件 (*.*)"))
            if isinstance(res, (list, tuple)):
                res = res[0] if res else ""
            if not res:
                return {"ok": False, "message": "已取消"}
            data = json.loads(Path(res).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {"ok": False, "message": "设置文件格式不正确"}
            skip = ("profiles", "active_profiles", "cookies_file", "cookie_snapshot", "cookie_mode",
                    "login_origin", "browser", "onboarded", "schema_version", "window_geom", "floating_position", "clip_ignored",
                    "handled_urls", "output_dir", "filename_template", "update_skipped_version", "proxy")
            upd = {k: data[k] for k in DEFAULT_SETTINGS if k in data and k not in skip}
            result = self.save_settings(upd)
            if not result.get("ok"):
                return {"ok": False, "message": result.get("error") or "导入失败", "settings": self._settings}
            return {"ok": True, "message": "设置已导入", "settings": result["settings"]}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "导入失败：" + str(e)[:80]}

    # ---------- login health & multi-account profiles ----------
    def _http_get_json(self, url, cookie_header="", timeout=10):
        if not str(url or "").startswith("https://"):
            return None
        try:
            class _NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None

            hdrs = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
            if cookie_header:
                hdrs["Cookie"] = cookie_header
            req = urllib.request.Request(url, headers=hdrs)
            opener = urllib.request.build_opener(_NoRedirect)
            with opener.open(req, timeout=timeout) as r:
                return json.loads(r.read(512 * 1024).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            return None

    def _http_get_probe(self, url, cookie_header="", timeout=8, accept="application/json", extra_headers=None):
        return http_get_probe(url, cookie_header=cookie_header, timeout=timeout,
                              accept=accept, extra_headers=extra_headers)

    def _platform_account(self, platform_name, cookies):
        http_json = self._http_get_json if self is not None else None
        probe = self._http_get_probe if self is not None else http_get_probe
        return check_platform_account(platform_name, cookies, http_get_json=http_json, probe_fn=probe)

    def check_login_health(self):
        cookies = self._snapshot_cookies()
        out = {}
        now = time.time()
        for name in EMBED_LOGIN:
            domains = EMBED_LOGIN[name][1]
            dc = [c for c in cookies if _domain_matches(c.get("domain", ""), domains)]
            if not dc:
                continue
            try:
                ok, _n = self._embedded_check(cookies, name)
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                expired = any((_to_float(c.get("expires")) or 0) > 0 and (_to_float(c.get("expires")) or 0) < now for c in dc)
                out[name] = {"checked": True, "valid": False, "account": "", "reason": "expired" if expired else "missing_key"}
                continue
            out[name] = self._platform_account(name, cookies)
        return {"ok": True, "platforms": out}

    def _safe_pid(self, platform_name):
        return PLATFORM_IDS.get(platform_name) or "plat"

    def _save_platform_profile(self, platform_name, cookies, label=""):
        spec = EMBED_LOGIN.get(platform_name)
        if not spec:
            return None
        subset = [c for c in cookies if _domain_matches(c.get("domain", ""), spec[1])]
        if not subset:
            return None
        existing = list((self._settings.get("profiles") or {}).get(platform_name) or [])
        pid = "p" + str(int(time.time() * 1000))[-8:]
        label = (label or "").strip() or "账号"
        prof = {"id": pid, "label": label[:24], "saved_at": datetime.now().strftime("%m-%d %H:%M"), "cookies": subset}
        _write_profile_record(platform_name, pid, prof)
        existing = [p for p in existing if p.get("id") != pid] + [{"id": pid, "label": prof["label"], "saved_at": prof["saved_at"]}]
        profiles = dict(self._settings.get("profiles") or {})
        profiles[platform_name] = existing[-6:]
        active = dict(self._settings.get("active_profiles") or {})
        active[platform_name] = pid
        self.save_settings({"profiles": profiles, "active_profiles": active})
        return pid

    def _load_profile_cookies(self, platform_name, profile_id):
        prof = _read_profile_record(platform_name, profile_id)
        if not prof:
            return []
        cookies = prof.get("cookies") or []
        return cookies if isinstance(cookies, list) else []

    def _rebuild_snapshot_from_profiles(self):
        profiles = self._settings.get("profiles") or {}
        active = self._settings.get("active_profiles") or {}
        merged = []
        any_platform = False
        for name in EMBED_LOGIN:
            plist = profiles.get(name) or []
            if not plist:
                continue
            active_id = active.get(name) or (plist[-1]["id"] if plist else "")
            if not active_id:
                continue
            cookies = self._load_profile_cookies(name, active_id)
            if cookies:
                merged += cookies
                any_platform = True
        snap = DATA_DIR / "cookies.txt"
        if not any_platform:
            return self.save_settings({"cookie_mode": "none", "cookies_file": "", "login_origin": ""})["settings"]
        _write_cookies_file(merged, str(snap))
        return self.save_settings({"cookie_mode": "file", "cookies_file": str(snap), "login_origin": "embedded"})["settings"]

    def login_profiles(self):
        profiles = self._settings.get("profiles") or {}
        active = self._settings.get("active_profiles") or {}
        out = []
        for name in EMBED_LOGIN:
            plist = profiles.get(name) or []
            if not plist:
                continue
            items = []
            for p in plist:
                pid = p.get("id")
                f = _profile_file(name, pid)
                if f is not None and f.is_file():
                    items.append({"id": pid, "label": p.get("label") or "账号", "saved_at": p.get("saved_at") or "",
                                  "active": (active.get(name) or (plist[-1]["id"] if plist else "")) == pid})
            if items:
                out.append({"platform": name, "profiles": items})
        return {"ok": True, "platforms": out}

    def switch_profile(self, platform_name, profile_id):
        if platform_name not in EMBED_LOGIN or not _valid_profile_id(profile_id):
            return {"ok": False, "message": "账号不存在"}
        with self._login_lock:
            profiles = self._settings.get("profiles") or {}
            if not any(p.get("id") == profile_id for p in (profiles.get(platform_name) or [])):
                return {"ok": False, "message": "账号不存在"}
            if _profile_file(platform_name, profile_id) is None or not _profile_file(platform_name, profile_id).is_file():
                return {"ok": False, "message": "账号档案文件不存在"}
            self._bump_login_epoch()
            active = dict(self._settings.get("active_profiles") or {})
            active[platform_name] = profile_id
            self.save_settings({"active_profiles": active})
            saved = self._rebuild_snapshot_from_profiles()
        return {"ok": True, "settings": saved, "overview": self.login_overview()}

    def delete_profile(self, platform_name, profile_id):
        if platform_name not in EMBED_LOGIN or not _valid_profile_id(profile_id):
            return {"ok": False, "message": "账号不存在"}
        with self._login_lock:
            profiles = {k: list(v) for k, v in (self._settings.get("profiles") or {}).items()}
            plist = profiles.get(platform_name) or []
            if not any(p.get("id") == profile_id for p in plist):
                return {"ok": False, "message": "账号不存在"}
            self._bump_login_epoch()
            profiles[platform_name] = [p for p in plist if p.get("id") != profile_id]
            active = dict(self._settings.get("active_profiles") or {})
            if active.get(platform_name) == profile_id:
                active[platform_name] = (profiles[platform_name][-1]["id"] if profiles[platform_name] else "")
            f = _profile_file(platform_name, profile_id)
            if f is not None:
                try:
                    f.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
            self.save_settings({"profiles": profiles, "active_profiles": active})
            saved = self._rebuild_snapshot_from_profiles()
        return {"ok": True, "settings": saved, "overview": self.login_overview()}

    def _migrate_login_profiles(self):
        try:
            s = self._settings
            if s.get("cookie_mode") != "file" or s.get("login_origin") != "embedded":
                return
            if s.get("profiles"):
                return
            snap_path = Path(str(s.get("cookies_file") or ""))
            if not snap_path.is_file():
                return
            cookies = self._snapshot_cookies()
            if not cookies:
                return
            profiles = {}
            active = {}
            for name in EMBED_LOGIN:
                spec = EMBED_LOGIN[name]
                subset = [c for c in cookies if _domain_matches(c.get("domain", ""), spec[1])]
                if not subset:
                    continue
                ok, _n = self._embedded_check(subset, name)
                if not ok:
                    continue
                acct = self._platform_account(name, subset)
                label = (acct.get("account") or "").strip() or "当前账号"
                pid = "p" + str(int(time.time() * 1000))[-8:]
                prof = {"id": pid, "label": label[:24], "saved_at": datetime.now().strftime("%m-%d %H:%M"), "cookies": subset}
                _write_profile_record(name, pid, prof)
                profiles[name] = [{"id": pid, "label": prof["label"], "saved_at": prof["saved_at"]}]
                active[name] = pid
                time.sleep(0.002)
            if profiles:
                self.save_settings({"profiles": profiles, "active_profiles": active})
                log("migrated login profiles:", list(profiles.keys()))
        except Exception as e:  # noqa: BLE001
            log("migrate login profiles failed:", str(e)[:100])

    # ---------- tray / close ----------
    def _tray_image(self):
        try:
            from PIL import Image
            p = _resource("assets/app.png")
            if p.is_file():
                return Image.open(p).convert("RGBA").resize((64, 64))
        except Exception:  # noqa: BLE001
            pass
        try:
            from PIL import Image
            return Image.new("RGBA", (64, 64), (20, 20, 20, 255))
        except Exception:  # noqa: BLE001
            return None

    def _show_main(self):
        try:
            self._window.show()
            self._window.restore()
        except Exception:
            pass

    def _floating_candidate(self):
        if not self._settings.get("clipboard_watch", True):
            return "", "剪贴板识别已关"
        text = _read_clipboard_text()
        urls = _extract_supported_links(text, limit=2)
        if not urls:
            return "", "等待复制链接"
        if len(urls) != 1 or len(set(_URL_RE.findall(text))) > 1:
            return "", "请只复制一条链接"
        url = urls[0]
        sig = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
        if sig in self._clip_ignored or sig in self._settings.get("clip_ignored", []):
            return "", "此链接已忽略"
        if channels.share_url(url):
            return url, "微信视频号"
        platform = self._guess_platform(url) or {}
        label = platform.get("name") or _url_host(url)
        return url, (label if len(label) <= 10 else label[:9] + "…") + "链接"

    def _floating_accepted(self, url):
        # Suppress a second main-window prompt for the same copy, without storing the URL.
        self._last_floating_sig = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]

    def _set_floating(self, enabled):
        result = self.save_settings({"floating_enabled": bool(enabled)})
        if not result["ok"]:
            self._tray_notify("悬浮窗", "未能保存开关，请在设置中重试。")

    def _sync_floating(self):
        edge = getattr(self, "_edge", None)
        if edge:
            edge.sync()
        if getattr(self, "_tray", None):
            try:
                self._tray.update_menu()
            except Exception:
                pass

    def tray_setup(self):
        if self._tray is not None:
            return True
        try:
            import pystray
            img = self._tray_image()
            if img is None:
                return False

            def _show(icon=None, item=None):
                self._show_main()

            def _toggle_float(icon=None, item=None):
                self._set_floating(not self._settings.get("floating_enabled", True))

            def _quit(icon=None, item=None):
                self._close_action("quit")

            menu = pystray.Menu(
                pystray.MenuItem("显示主窗口", _show, default=True),
                pystray.MenuItem("单条下载悬浮窗", _toggle_float,
                                 checked=lambda item: self._settings.get("floating_enabled", True)),
                pystray.MenuItem("打开下载文件夹", lambda icon=None, item=None: self.open_output_dir()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出 yt-dlp", _quit),
            )
            self._tray = pystray.Icon("yt-dlp", img, "yt-dlp", menu)
            self._tray.run_detached()
            log("tray icon started")
            return True
        except Exception as e:  # noqa: BLE001
            log("tray setup failed:", str(e)[:100])
            self._tray = None
            return False

    def _tray_stop(self):
        if getattr(self, "_edge", None):
            self._edge.stop()
        tray = getattr(self, "_tray", None)
        if tray is not None:
            try:
                tray.stop()
            except Exception:  # noqa: BLE001
                pass
            self._tray = None

    def _tray_notify(self, title, msg):
        try:
            if self._tray is not None and msg:
                self._tray.notify(str(msg)[:120], str(title)[:40])
        except Exception:  # noqa: BLE001
            pass

    def save_window_geom(self, geom):
        if isinstance(geom, dict):
            try:
                clean = {k: int(geom.get(k)) for k in ("x", "y", "width", "height") if geom.get(k) is not None}
                if clean.get("width", 0) >= MIN_WINDOW_WIDTH and clean.get("height", 0) >= MIN_WINDOW_HEIGHT:
                    self.save_settings({"window_geom": clean})
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True}

    def close_action(self, action):
        return self._close_action(action)

    def _close_action(self, action):
        action = str(action or "").strip().lower()
        if action == "tray":
            win = getattr(self, "_window", None)
            if win is None:
                log("close_action(tray) failed: window unavailable")
                return {"ok": False, "message": "最小化到托盘失败"}
            # An early X can arrive before pystray has registered its icon.
            # Keep a taskbar button until there is a reliable way to restore the window.
            try:
                if getattr(self._tray, "visible", False) and win.hide() is not False:
                    return {"ok": True}
            except Exception as e:  # noqa: BLE001
                log("close_action(tray) hide failed:", repr(e))
            try:
                if win.minimize() is not False:
                    return {"ok": True}
            except Exception as e:  # noqa: BLE001
                log("close_action(tray) minimize failed:", repr(e))
            return {"ok": False, "message": "最小化到托盘失败"}
        if action == "quit":
            self._quitting = True
            try:
                self._manager.pause_all_for_exit()
            except Exception as e:  # noqa: BLE001
                log("close_action(quit) pause_all_for_exit failed:", repr(e))
            try:
                self._manager.persist_now()
            except Exception as e:  # noqa: BLE001
                log("close_action(quit) persist_now failed:", repr(e))
            try:
                self._tray_stop()
            except Exception as e:  # noqa: BLE001
                log("close_action(quit) tray_stop failed:", repr(e))

            def _do():
                time.sleep(0.15)
                try:
                    self.embedded_login_cancel()
                except Exception as e:  # noqa: BLE001
                    log("close_action(quit) embedded_login_cancel failed:", repr(e))
                try:
                    self._manager.kill_all()
                except Exception as e:  # noqa: BLE001
                    log("close_action(quit) kill_all failed:", repr(e))
                try:
                    _clear_main_hwnd()
                except Exception as e:  # noqa: BLE001
                    log("close_action(quit) clear_main_hwnd failed:", repr(e))
                try:
                    self._window.destroy()
                except Exception as e:  # noqa: BLE001
                    log("close_action(quit) destroy failed:", repr(e))
                    os._exit(0)

            threading.Thread(target=_do, daemon=True).start()
            return {"ok": True}
        return {"ok": True}

    # ---------- API exposed to JS ----------
    def bootstrap(self):
        interrupted = self._restored_jobs
        self._restored_jobs = 0
        return {
            "app": {"name": APP_NAME, "version": APP_VERSION},
            "root": str(ROOT),
            "ytdlp_ok": bool(YTDLP),
            "ytdlp_version": self._ytdlp_version,
            "ffmpeg_ok": bool(FFMPEG and FFMPEG.is_file()),
            "ffmpeg_version": self._ffmpeg_version,
            "aria2_ok": bool(_find_aria2c()),
            "runtimes": list(self._runtimes or []),
            "env_probing": not bool(getattr(self, "_env_probe_done", True)),
            "online_verify_platforms": list(ONLINE_VERIFY_PLATFORMS),
            "webview2_version": _webview2_runtime_version(),
            "settings": self._settings,
            "platforms": {"groups": self._platforms_with_counts()},
            "extractors": self._extractors,
            "browser_labels": BROWSER_LABELS,
            "login": self.login_overview(),
            "frozen": bool(getattr(sys, "frozen", False)),
            "autostart_enabled": _autostart_get(),
            "taskbar_pinned": _taskbar_pinned(),
            "defaults": DEFAULT_SETTINGS,
            "portable": _BUNDLED,
            "interrupted_jobs": interrupted,
            "ui": {"last_page": load_ui_state().get("last_page") or self._settings.get("last_page") or "download"},
        }

    def save_last_page(self, page):
        page = str(page or "download")
        if page not in ("download", "platforms", "settings"):
            page = "download"
        st = load_ui_state()
        st["last_page"] = page
        save_ui_state(st)
        return {"ok": True}

    def poll(self):
        snap = self._manager.snapshot()
        snap["floating_enabled"] = self._settings.get("floating_enabled", True)
        return snap

    def cancel_parse(self, token):
        token = str(token or "").strip()[:64]
        if not token:
            return {"ok": False, "message": "缺少解析任务标识"}
        with self._parse_lock:
            self._parse_cancelled.add(token)
            if len(self._parse_cancelled) > 200:
                self._parse_cancelled = set(list(self._parse_cancelled)[-100:])
            proc = self._parse_procs.get(token)
        if proc is not None:
            _terminate_process(proc)
        return {"ok": True}

    def _parse_channel(self, share, confirmed_share, token):
        if confirmed_share != share:
            return {"ok": False, "confirm_channel": True, "error_kind": "channel",
                    "error": "请单条打开链接，点击「解析」或按回车。"}
        try:
            record = channels.resolve_public_share(share)
        except channels.ChannelError as exc:
            return {"ok": False, "error_kind": "channel", "error": str(exc)}
        finally:
            with self._parse_lock:
                cancelled = token in self._parse_cancelled
                self._parse_cancelled.discard(token)
        if cancelled:
            return {"ok": False, "cancelled": True}
        ref = uuid.uuid4().hex
        with self._parse_lock:
            cache = self._channel_sources
            now = time.monotonic()
            for key in list(cache):
                if cache[key][0] <= now:
                    cache.pop(key)
            if len(cache) >= 32:
                cache.pop(next(iter(cache)))
            cache[ref] = (now + 1800, share, record)
        return {
            "ok": True, "kind": "video", "url": share, "extractor": "微信视频号",
            "media_id": record["id"], "title": record["title"], "uploader": record["uploader"],
            "channel_ref": ref, "has_subtitles": False, "has_thumbnail": False, "thumbnail": "",
            "qualities": [{"label": ("H.264" if codec == "h264" else "H.265") + " · MP4",
                           "channel_codec": codec, "selector": "b", "height": 0} for codec in record["sources"]],
        }

    def channel_preview(self, ref):
        # Accept only an existing in-memory reference, not an arbitrary URL from the page.
        with self._parse_lock:
            saved = self._channel_sources.get(str(ref or ""))
            if not saved or saved[0] <= time.monotonic():
                return ""
            record = saved[2]
        if record.get("preview"):
            return record["preview"]
        preview = channels.preview_image(record, FFMPEG)
        if preview:
            record["preview"] = preview
        return preview

    def parse_url(self, url, token=None, episode_range=None, confirmed_share=None):
        if not bool(YTDLP):
            return {"ok": False, "error": "未找到 yt-dlp.exe，无法解析。", "detail": f"期望位置：{YTDLP}"}
        url = normalize_url(url)
        if not url:
            return {"ok": False, "error": "请输入有效的视频链接（以 http:// 或 https:// 开头，或直接粘贴 B 站 BV 号）。", "detail": ""}
        token = str(token or "").strip()[:64]
        with self._parse_lock:
            if token and token in self._parse_cancelled:
                self._parse_cancelled.discard(token)
                return {"ok": False, "error": "已取消解析", "detail": "", "login": False,
                        "error_kind": "cancelled", "error_action": "", "cancelled": True}
        share = channels.share_url(url)
        if share:
            return self._parse_channel(share, confirmed_share, token)
        try:
            requested = choices.playlist_items(episode_range)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if _is_hongguo_page_url(url):
            return {
                "ok": False,
                "error": "红果短剧详情页/分享页暂不能直接解析下载（动态签名加密流）",
                "detail": (
                    "红果短剧的播放地址需官方客户端签名获取，正片视频采用加密分发，本工具不绕过平台加密保护，"
                    "因此详情页、播放页与分享短链不会进入 yt-dlp 解析。\n"
                    "可行替代方式：\n"
                    "1. 点击「打开红果网页版」，在浏览器或红果官方客户端中观看（上方链接已识别归类为红果短剧）。\n"
                    "2. 若你手上有公开未加密的 .mp4 / .m3u8 媒体直链（如公开宣传片直链），直接粘贴该直链即可正常解析下载。"
                ),
                "login": False,
                "error_kind": "unsupported",
                "error_action": "hongguo",
            }
        direct_first = False
        try:
            direct_first = bool(self._auto_proxy_dead())
        except Exception:  # noqa: BLE001
            direct_first = False
        net = self.net_args(url=url, disable_proxy=direct_first)
        used_proxy = "--proxy" in net
        log("PARSE", url)

        def _on_start(proc):
            with self._parse_lock:
                if token and token in self._parse_cancelled:
                    _terminate_process(proc)
                elif token:
                    self._parse_procs[token] = proc

        def _run_parse(net_args):
            selection = ["--playlist-items", ",".join(map(str, requested))] if requested else ["--playlist-end", "100"]
            cmd = [str(YTDLP), "--ignore-config", "--encoding", "utf-8", "-J", "--flat-playlist", *selection,
                   "--no-warnings", *net_args, "--", url]
            try:
                c, o = run_capture(cmd, timeout=40, on_start=_on_start)
            finally:
                if token:
                    with self._parse_lock:
                        self._parse_procs.pop(token, None)
            txt = strip_ansi(o)
            inf = None
            pos = txt.find("{")
            if pos >= 0:
                try:
                    inf = json.loads(txt[pos:])
                except Exception:  # noqa: BLE001
                    inf = None
            return c, txt, inf

        code, text, info = _run_parse(net)
        cancelled = False
        if token:
            with self._parse_lock:
                cancelled = token in self._parse_cancelled
        if (not isinstance(info, dict) and used_proxy and not cancelled and not direct_first
                and not douyin.fallback_id(url, text)
                and not (xhs.is_share(url) and "no video formats found" in text.lower())):
            can_fb = False
            try:
                can_fb = bool(self._can_fallback_direct())
            except Exception:  # noqa: BLE001
                can_fb = False
            if can_fb:
                log("PARSE retry via direct (system proxy failed)", url)
                net = self.net_args(url=url, disable_proxy=True)
                code, text, info = _run_parse(net)
                if token:
                    with self._parse_lock:
                        cancelled = token in self._parse_cancelled
        def _cancelled():
            with self._parse_lock:
                return bool(token and token in self._parse_cancelled)

        public_video = None
        if not cancelled and not isinstance(info, dict) and (work_id := douyin.fallback_id(url, text)):
            proxy = net[net.index("--proxy") + 1] if "--proxy" in net else ""
            public_video = douyin.public_info(work_id, proxy, _cancelled)
            if public_video:
                info = public_video
                url = f"https://www.douyin.com/video/{work_id}"
        note_reason = ""
        if not cancelled and xhs.is_share(url):
            empty = isinstance(info, dict) and not any(info.get(k) for k in ("formats", "url", "entries"))
            if empty or (not isinstance(info, dict) and classify_error(text)["kind"] in ("format", "unsupported")):
                proxy = net[net.index("--proxy") + 1] if "--proxy" in net else ""
                info, note_reason = xhs.public_fallback(url, proxy)
                note_reason = note_reason or "unavailable"
        if token:
            with self._parse_lock:
                cancelled = cancelled or token in self._parse_cancelled
                self._parse_cancelled.discard(token)
        if cancelled:
            return {"ok": False, "error": "已取消解析", "detail": "", "login": False,
                    "error_kind": "cancelled", "error_action": "", "cancelled": True}
        if not isinstance(info, dict):
            cls = classify_error(text)
            if note_reason == "image":
                return {"ok": False, "error_kind": "image", "error_action": "",
                        "error": "这是一篇小红书图文笔记，没有可下载的视频。请复制视频笔记的分享链接。"}
            if note_reason == "login":
                return {"ok": False, "error_kind": "login", "error_action": "xhs", "login": True,
                        "error": "小红书网页跳转到了登录页。请登录小红书后重试，或在原笔记点「分享 → 复制链接」重新粘贴。",
                        "detail": cls["detail"]}
            if xhs.is_share(url) and (note_reason or cls["kind"] == "format"):
                return {"ok": False, "error_kind": "format", "error_action": "xhs",
                        "error": xhs.NO_SOURCE, "detail": cls["detail"]}
            friendly, detail, kind, action = cls["friendly"], cls["detail"], cls["kind"], cls["action"]
            login = (kind == "login")
            if code == -9:
                friendly = "解析超时：请检查网络或代理设置后重试。"
                login = False
                kind, action = "network", "retry"
            return {"ok": False, "error": friendly, "detail": detail, "login": login,
                    "error_kind": kind, "error_action": action}
        if info.get("_type") in ("playlist", "multi_video"):
            return self._parse_playlist(info, url, requested)
        return self._parse_video(info, url, public_douyin=bool(public_video))

    def _parse_playlist(self, info, url, requested=None):
        entries = []
        for idx, e in enumerate(info.get("entries") or []):
            if not isinstance(e, dict):
                continue
            raw = e.get("webpage_url") or e.get("url")
            if raw == url and e.get("url"):
                raw = e["url"]
            if not raw and e.get("id"):
                raw = e.get("id")
            if not raw:
                continue
            u = urllib.parse.urljoin(url or "", str(raw))
            if not re.match(r"^https?://", u, re.I):
                continue
            th = e.get("thumbnail")
            if not th and e.get("thumbnails"):
                th = e["thumbnails"][-1].get("url")
            if th and th.startswith("http://"):
                th = "https://" + th[len("http://"):]
            number = e.get("playlist_index")
            if not isinstance(number, int) or number < 1:
                number = requested[idx] if requested and idx < len(requested) else idx + 1
            entries.append({
                "url": u,
                "media_id": str(e.get("id") or ""),
                "extractor": e.get("ie_key") or e.get("extractor_key") or "",
                "title": e.get("title") or "未命名视频",
                "uploader": e.get("uploader") or e.get("channel") or "",
                "duration": e.get("duration"),
                "duration_text": fmt_duration(e.get("duration")),
                "thumbnail": th or "",
                "index": number,
            })
        if not entries:
            return {"ok": False, "error": "该列表中没有可下载的视频条目（可能是频道主页/纯列表页）。", "detail": ""}
        last = max(e["index"] for e in entries)
        total = max(last, int(info.get("playlist_count") or info.get("n_entries") or 0))
        return {
            "ok": True,
            "kind": "playlist",
            "url": url, "range": bool(requested),
            "more": last < total or (not info.get("playlist_count") and len(entries) >= 100),
            "title": info.get("title") or "播放列表 / 合集",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "count": len(entries),
            "total": total,
            "truncated": bool(total and total > len(entries)),
            "entries": entries,
            "qualities": PLAYLIST_QUALITIES,
            "extractor": info.get("extractor_key") or info.get("extractor") or "",
        }

    def _parse_video(self, info, url, *, public_douyin=False):
        ext_key = info.get("extractor_key") or info.get("extractor") or ""
        s = self._settings
        note_ref = ""
        resolved = info if public_douyin else xhs.reusable_info(info, url)
        if resolved:
            note_ref = uuid.uuid4().hex
            with self._parse_lock:
                if not hasattr(self, "_resolved_sources"):
                    self._resolved_sources = {}
                now = time.monotonic()
                for k in list(self._resolved_sources):
                    if self._resolved_sources[k][0] <= now:
                        del self._resolved_sources[k]
                if len(self._resolved_sources) >= 64:
                    self._resolved_sources.pop(next(iter(self._resolved_sources)))
                self._resolved_sources[note_ref] = (now + 1800, url, resolved)
        qualities = build_qualities(info)
        if public_douyin:
            # The page gives the original frame size, not necessarily that of the public rendition.
            size = info["formats"][0].get("filesize", 0)
            label = "分享页视频 · MP4" + (" · ≈" + human_size(size) if size else "")
            qualities = [{"id": "auto", "height": 0, "selector": "b", "label": label, "size": size}]
        # Login is only suggested for platforms that need it to unlock their highest quality.
        hint_plat = self._login_platform_for_extractor(ext_key)
        login_hint = False
        if hint_plat and not public_douyin:
            logged = self._logged_in_platforms() if s.get("cookie_mode") != "none" else set()
            if hint_plat.get("name") not in logged:
                gate = LOGIN_QUALITY_GATE.get(hint_plat.get("name"), 0)
                max_h = max([int(q.get("height") or 0) for q in qualities] or [0])
                login_hint = not (gate and max_h >= gate)
        live = bool(info.get("is_live")) or info.get("live_status") in ("is_live", "is_upcoming")
        dur = info.get("duration")
        return {
            "ok": True,
            "kind": "video",
            "url": url if xhs.is_share(url) else (info.get("webpage_url") or url),
            "note_ref": note_ref,
            "media_id": str(info.get("id") or ""),
            "chapters": [] if live else choices.chapters(info),
            "release_timestamp": info.get("release_timestamp") if live else None,
            "title": info.get("title") or "未命名视频",
            "uploader": info.get("uploader") or info.get("channel") or info.get("creator") or "",
            "duration": dur,
            "duration_text": fmt_duration(dur),
            "thumbnail": pick_thumb(info),
            "extractor": ext_key,
            "view_count": info.get("view_count"),
            "upload_date": fmt_date(info.get("upload_date")),
            "is_live": live,
            "live_status": info.get("live_status") or "",
            "qualities": qualities,
            "has_subtitles": bool(info.get("subtitles")) or bool(info.get("automatic_captions")),
            "login_hint": login_hint,
            "login_platform": (hint_plat or {}).get("name") or "",
        }

    def start_downloads(self, items):
        if not bool(YTDLP):
            return {"ok": False, "error": "未找到 yt-dlp.exe，无法下载。"}
        if not isinstance(items, list) or not items:
            return {"ok": False, "error": "没有可下载的任务。"}
        if len(items) > 200:
            return {"ok": False, "error": "一次最多添加 200 个下载任务，请分批提交。"}
        prepared = []
        for it in items:
            if not isinstance(it, dict) or not isinstance(it.get("url"), str) or not it["url"].strip():
                continue
            it = dict(it)
            it.pop("_channel_info", None)
            it.pop("_resolved_info", None)
            public_id = douyin.video_id(it["url"])
            if it.get("note_ref") and (public_id or xhs.is_share(it["url"])) and not it.get("is_live") and it.get("mode") != "subs":
                with self._parse_lock:
                    cached = getattr(self, "_resolved_sources", {}).get(str(it["note_ref"]))
                if (cached and cached[0] > time.monotonic() and cached[1] == it["url"]
                        and cached[2]["id"] == it.get("media_id")):
                    it["_resolved_info"] = cached[2]
                    if public_id:
                        it["thumbnail"] = cached[2].get("thumbnail", "")
                elif public_id:
                    return {"ok": False, "error": "抖音视频地址已失效，请重新解析后下载。"}
            if it.get("wait_live"):
                try:
                    it["scheduled_at"] = choices.schedule_time(it.get("scheduled_at"))
                except (ValueError, TypeError, OverflowError):
                    return {"ok": False, "error": "请检查预约日期和时间。"}
                live_url = normalize_url(it["url"])
                if not live_url or not it.get("is_live") or it.get("mode") != "video" or it.get("sections"):
                    return {"ok": False, "error": "请使用有效的直播间链接预约录制。"}
                it["url"] = live_url
            share = channels.share_url(it["url"])
            if share:
                with self._parse_lock:
                    saved = self._channel_sources.get(str(it.get("channel_ref") or ""))
                if not saved or saved[0] <= time.monotonic() or saved[1] != share:
                    return {"ok": False, "error": "视频地址已过期，请点击「解析」刷新后再下载。"}
                if it.get("is_live") or it.get("mode") not in ("video", "audio"):
                    return {"ok": False, "error": "视频号公开分享仅支持视频或音频下载。"}
                codec = "h264" if it.get("editing") and "h264" in saved[2]["sources"] else it.get("channel_codec")
                try:
                    it["_channel_info"] = channels.media_info(saved[2], str(codec or ""))
                except channels.ChannelError as exc:
                    return {"ok": False, "error": str(exc)}
                it.update(url=share, channel_codec=codec, selector="b", media_id=saved[2]["id"],
                          extractor="微信视频号", subtitles=False, thumbnail="")
            if (isinstance(it, dict) and it.get("mode") not in ("thumb", "subs")
                    and _parse_sections_strict(it.get("sections")) is None):
                return {"ok": False, "error": "片段时间无效，未添加任务。示例 00:30-02:10，结束时间须晚于开始时间。"}
            prepared.append(it)
        ids = []
        duplicates = 0
        skipped_no_subs = 0
        default_subs = bool(self._settings.get("subtitles"))
        for it in prepared:
            if not isinstance(it, dict) or not it.get("url"):
                continue
            spec = dict(it)
            mode = spec.get("mode") if spec.get("mode") in ("video", "audio", "subs", "thumb") else "video"
            if mode == "subs" and spec.get("has_subtitles") is False:
                skipped_no_subs += 1
                continue
            spec.setdefault("subtitles", default_subs)
            jid = self._manager.add_job(spec, persist=False)
            if jid == "":
                duplicates += 1
            if jid:
                ids.append(jid)
        saved_queue = self._manager.persist_now() if ids else None
        if not ids and not duplicates:
            if skipped_no_subs:
                msg = "所选条目均无可用字幕，未创建下载任务"
                return {
                    "ok": False,
                    "ids": [],
                    "skipped_no_subs": skipped_no_subs,
                    "message": msg,
                    "error": msg,
                }
            return {"ok": False, "error": "没有可下载的任务。"}
        res = {"ok": True, "ids": ids}
        if saved_queue is False:
            res["warning"] = "任务已入队，但历史记录暂时无法保存。请勿立即退出。"
        if duplicates:
            res["skipped_existing"] = duplicates
        if skipped_no_subs:
            res["skipped_no_subs"] = skipped_no_subs
        return res

    def cancel_job(self, job_id):
        self._manager.cancel_job(job_id)
        return {"ok": True}

    def dismiss_job(self, job_id):
        self._manager.dismiss_job(job_id)
        return {"ok": True}

    def save_settings(self, new_settings):
        lock = getattr(self, "_settings_lock", None) or contextlib.nullcontext()
        with lock:
            s = dict(self._settings)
            if isinstance(new_settings, dict):
                for k in DEFAULT_SETTINGS:
                    if k in new_settings:
                        s[k] = new_settings[k]
                if "filename_template" in new_settings:
                    ft = str(new_settings.get("filename_template") or "").strip()
                    if not _validate_filename_template(ft):
                        return {"ok": False, "settings": self._settings,
                                "error": "文件名模板不安全或缺少 %(占位符)，禁止斜杠、..、盘符与保留名"}
                if "proxy" in new_settings:
                    raw_p = str(new_settings.get("proxy") or "")
                    if not _valid_proxy_url(raw_p):
                        return {"ok": False, "settings": self._settings,
                                "error": "代理格式不正确或包含非法控制字符，示例：http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"}
                    s["proxy"] = raw_p.strip()
                if "output_dir" in new_settings:
                    od = str(new_settings.get("output_dir") or "").strip()
                    if not od:
                        return {"ok": False, "settings": self._settings, "error": "保存位置不能为空"}
                    if Path(od).exists() and not Path(od).is_dir():
                        return {"ok": False, "settings": self._settings, "error": "保存位置不是文件夹"}
                    s["output_dir"] = od
                if new_settings.get("cookie_mode") == "file":
                    cf = str(new_settings.get("cookies_file") if "cookies_file" in new_settings else s.get("cookies_file") or "").strip()
                    if not cf or not Path(cf).is_file():
                        return {"ok": False, "settings": self._settings, "error": "cookies.txt 文件不存在或不可读"}
            try:
                s["max_concurrent"] = max(1, min(4, int(s.get("max_concurrent", 2))))
            except Exception:  # noqa: BLE001
                s["max_concurrent"] = 2
            try:
                s["fragments"] = max(1, min(32, int(s.get("fragments", 16))))
            except Exception:  # noqa: BLE001
                s["fragments"] = 16
            if s.get("download_engine") not in ("auto", "native"):
                s["download_engine"] = "auto"
            if s.get("audio_format") not in ("mp3", "m4a"):
                s["audio_format"] = "mp3"
            if s.get("cookie_mode") not in ("none", "browser", "file"):
                s["cookie_mode"] = "none"
            if s.get("browser") not in BROWSERS:
                s["browser"] = "edge"
            s["subtitles"] = bool(s.get("subtitles"))
            s["embed_thumbnail"] = bool(s.get("embed_thumbnail"))
            s["sidebar_collapsed"] = bool(s.get("sidebar_collapsed"))
            s["autostart"] = bool(s.get("autostart"))
            s["auto_check_update"] = bool(s.get("auto_check_update", True))
            s["update_skipped_version"] = str(s.get("update_skipped_version") or "")[:40]
            s["onboarded"] = bool(s.get("onboarded"))
            s["proxy"] = str(s.get("proxy") or "").strip()
            s["use_system_proxy"] = True
            s["cookies_file"] = s.get("cookies_file") or ""
            s["cookie_snapshot"] = s.get("cookie_snapshot") or ""
            if s.get("cookie_mode") == "none":
                s["login_origin"] = ""
            elif s.get("login_origin") not in ("embedded", "browser", "file"):
                if s.get("cookie_mode") == "browser":
                    s["login_origin"] = "browser"
                else:
                    try:
                        same = Path(str(s.get("cookies_file") or "")).parent == DATA_DIR
                    except Exception:  # noqa: BLE001
                        same = False
                    s["login_origin"] = "embedded" if same else "file"
            s["output_dir"] = s.get("output_dir") or str(DEFAULT_OUTPUT_DIR)
            if s.get("theme") not in ("dark", "light"):
                s["theme"] = "light"
            normalized = _normalize_settings(s)
            warnings = []
            if isinstance(new_settings, dict):
                for k in ("theme", "rate_limit", "filename_template", "sub_langs", "proxy", "max_concurrent", "fragments", "download_engine"):
                    if k in new_settings and normalized.get(k) != new_settings.get(k):
                        warnings.append(k)
            if not save_settings_file(normalized):
                return {"ok": False, "settings": self._settings, "error": "保存设置失败（磁盘或权限问题），已保留原设置"}
            self._settings = normalized
        _restrict_acl(SETTINGS_PATH)
        with self._manager.cv:
            self._manager.cv.notify_all()
        if isinstance(new_settings, dict) and ("floating_enabled" in new_settings or "clipboard_watch" in new_settings):
            self._sync_floating()
        result = {"ok": True, "settings": normalized}
        if warnings:
            result["warnings"] = warnings
        return result

    def choose_folder(self):
        try:
            import webview
            res = self._window.create_file_dialog(webview.FOLDER_DIALOG, directory=self._settings.get("output_dir") or str(ROOT))
            if res:
                return res[0] if isinstance(res, (list, tuple)) else str(res)
        except Exception as e:  # noqa: BLE001
            log("choose_folder failed:", e)
        return None

    def choose_cookies_file(self):
        try:
            import webview
            res = self._window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("Cookies 文本文件 (*.txt)", "所有文件 (*.*)"),
            )
            if res:
                return res[0] if isinstance(res, (list, tuple)) else str(res)
        except Exception as e:  # noqa: BLE001
            log("choose_cookies_file failed:", e)
        return None

    def open_url(self, url):
        if isinstance(url, str) and url.lower().startswith(("http://", "https://")):
            try:
                webbrowser.open(url)
                return True
            except Exception as e:  # noqa: BLE001
                log("open_url failed:", e)
        return False

    def set_autostart(self, enabled):
        enabled = bool(enabled)
        ok, err = _autostart_set(enabled)
        actual = _autostart_get()
        if ok:
            saved = self.save_settings({"autostart": actual})["settings"]
            msg = "已开启开机自启动：登录 Windows 后会自动启动 yt-dlp。" if actual else "已关闭开机自启动。"
            return {"ok": True, "enabled": actual, "message": msg, "settings": saved}
        return {"ok": False, "enabled": actual, "message": err or "设置开机自启动失败。"}

    def pin_taskbar(self):
        return _pin_to_taskbar()

    # ---------- cloud self-update ----------
    def check_update(self, manual=False):
        info, src = None, "network unavailable"
        for proxy in self._update_proxy_candidates():
            with _update_proxy_scope(proxy):
                info, src = _fetch_update_manifest()
            if info:
                if proxy:
                    log("update manifest fetched via proxy:", _url_host(proxy) or "proxy")
                break
        if not info:
            log("check_update failed:", src)
            with self._update_lock:
                self._last_update_info = None
            return {"ok": False, "current": APP_VERSION,
                    "message": "检查更新失败：当前网络无法访问 GitHub，或清单校验未通过。"}
        err = _validate_manifest_fields(info)
        if err:
            with self._update_lock:
                self._last_update_info = None
            return {"ok": False, "current": APP_VERSION, "message": f"更新清单校验失败：{err}"}
        latest = str(info.get("version") or "").strip()
        has_update = _ver_key(latest) > _ver_key(APP_VERSION)
        with self._update_lock:
            self._last_update_info = dict(info)
        return {
            "ok": True, "current": APP_VERSION, "latest": latest, "has_update": has_update,
            "notes": info.get("notes") or [], "published_at": info.get("published_at") or "",
            "update_url": info.get("update_url") or "",
            "download_url": info.get("download_url") or info.get("full_url") or "",
            "sha256": str(info.get("sha256") or "").lower(),
            "update_size": info.get("update_size") or 0, "full_size": info.get("full_size") or 0,
            "source": src, "repo": UPDATE_REPO,
            "is_frozen": bool(getattr(sys, "frozen", False)),
        }

    def _set_update(self, **kw):
        with self._update_lock:
            self._update_state = kw

    def start_update(self, force=False):
        try:
            active = self._manager.has_active()
        except Exception:  # noqa: BLE001
            active = False
        if active and not force:
            return {"ok": False, "needs_confirm": True,
                    "message": "有下载任务正在进行。继续更新会暂停并中断当前下载，请确认后再继续。"}
        with self._update_lock:
            st = self._update_state
            if st.get("phase") in BUSY_UPDATE_PHASES:
                return {"ok": True}
            cached = dict(self._last_update_info) if isinstance(getattr(self, "_last_update_info", None), dict) else None
            self._update_state = {"phase": "checking", "message": "正在获取最新版本信息…"}
        if not getattr(sys, "frozen", False):
            self._set_update(phase="error", message="当前是源码调试模式，仅正式版支持一键自动更新。")
            return {"ok": False, "message": "当前是源码调试模式，仅正式版支持一键自动更新。"}
        threading.Thread(target=self._update_worker, args=(cached,), daemon=True).start()
        return {"ok": True}

    def _update_worker(self, info=None):
        incomplete_stage = None
        try:
            if info is None:
                for proxy in self._update_proxy_candidates():
                    with _update_proxy_scope(proxy):
                        info, _src = _fetch_update_manifest()
                    if info:
                        break
            if not info:
                self._set_update(phase="error", message="检查更新失败：网络不可用、仓库暂未发布版本或清单校验失败。")
                return
            err = _validate_manifest_fields(info)
            if err:
                self._set_update(phase="error", message=f"更新清单校验失败：{err}")
                return
            latest = str(info.get("version") or "").strip()
            if _ver_key(latest) <= _ver_key(APP_VERSION):
                self._set_update(phase="uptodate", version=latest, message=f"已是最新版本 v{APP_VERSION}。")
                return
            url = str(info.get("update_url") or "").strip()
            want_sha = str(info.get("sha256") or "").lower().strip()
            total_hint = int(info.get("update_size") or 0)
            if not _valid_update_url(url) or not re.fullmatch(r"[0-9a-f]{64}", want_sha) or total_hint <= 0:
                self._set_update(phase="error", message="更新清单字段不完整或不受信任，已取消更新。")
                return
            up_dir = DATA_DIR / "updates"
            if up_dir.is_junction() or up_dir.is_symlink():
                self._set_update(phase="error", message="更新缓存目录不可用。")
                return
            up_dir = up_dir.resolve()
            up_dir.mkdir(parents=True, exist_ok=True)
            stage = up_dir / f"stage-{latest}"
            if stage.is_symlink() or stage.is_junction() or stage.resolve().parent != up_dir:
                self._set_update(phase="error", message="更新包路径越界，已取消更新。")
                return
            _prune_update_cache(self._settings.get("output_dir"))
            self._set_update(phase="downloading", version=latest, percent=0, downloaded=0, total=total_hint,
                             message=f"正在下载 v{latest} 更新包…")

            def _prog(got, total):
                with self._update_lock:
                    st = dict(self._update_state)
                    tot = total or st.get("total") or total_hint or 1
                    st.update(phase="downloading", downloaded=got, total=tot,
                              percent=min(99, int(got * 100 / max(1, tot))))
                    self._update_state = st

            data = None
            last_dl_err = None
            for proxy in self._update_proxy_candidates():
                try:
                    with _update_proxy_scope(proxy):
                        data = _http_download(url, progress=_prog, timeout=480, expected_size=total_hint)
                except Exception as e:  # noqa: BLE001
                    last_dl_err = e
                    data = None
                    continue
                if data:
                    break
            if not data:
                if last_dl_err is not None:
                    self._set_update(phase="error", message="下载更新包失败：" + _redact_text(str(last_dl_err))[:100])
                else:
                    self._set_update(phase="error", message="下载更新包失败（内容为空）。")
                return
            self._set_update(phase="verifying", version=latest, percent=100, message="正在校验更新包…")
            if len(data) != total_hint:
                self._set_update(phase="error",
                                 message=f"更新包大小与清单不一致（{len(data)}/{total_hint} 字节），已取消更新。")
                return
            got_sha = hashlib.sha256(data).hexdigest().lower()
            if not hmac.compare_digest(got_sha, want_sha):
                self._set_update(phase="error", message="更新包校验失败（sha256 不匹配），已取消更新。")
                return
            stage.mkdir(exist_ok=False)
            incomplete_stage = stage
            self._set_update(phase="extracting", version=latest, percent=100, message="正在解压更新包…")
            try:
                with io.BytesIO(data) as archive:
                    _safe_extract_zip(archive, stage)
            except Exception as e:  # noqa: BLE001
                self._set_update(phase="error", message="更新包解压失败：" + str(e)[:100])
                return
            root = stage
            if not (root / "yt-dlp.exe").is_file():
                cands = [p.parent for p in root.rglob("yt-dlp.exe")]
                if cands:
                    root = cands[0].resolve()
            root = root.resolve()
            if root != stage and stage not in root.parents:
                self._set_update(phase="error", message="更新包解压路径越界，已取消更新。")
                return
            internal = root / "_internal"
            if not (root / "yt-dlp.exe").is_file() or not internal.is_dir() or not any(p.is_file() for p in internal.rglob("*")):
                self._set_update(phase="error", message="更新包内容不完整（缺少 yt-dlp.exe 或有效的 _internal）。")
                return
            vfile = root / "version.txt"
            if not vfile.is_file():
                self._set_update(phase="error", message="更新包缺少 version.txt，已取消更新。")
                return
            pkg_ver = vfile.read_text(encoding="utf-8", errors="replace").strip().lstrip("vV")
            if not _valid_version(pkg_ver) or _ver_key(pkg_ver) != _ver_key(latest):
                self._set_update(phase="error", message=f"更新包版本不一致（包内 v{pkg_ver or '空'} ≠ 清单 v{latest}），已取消更新。")
                return
            incomplete_stage = None
            self._set_update(phase="ready", version=latest, percent=100, stage=str(root),
                             message=f"v{latest} 已就绪，正在重启更新…")
        except Exception as e:  # noqa: BLE001
            self._set_update(phase="error", message="更新失败：" + _redact_text(str(e))[:120])
        finally:
            if incomplete_stage is not None:
                shutil.rmtree(incomplete_stage, ignore_errors=True)

    def update_poll(self):
        with self._update_lock:
            return dict(self._update_state)

    def apply_update(self):
        with self._update_lock:
            st = dict(self._update_state)
            if st.get("phase") == "applying":
                return {"ok": False, "message": "更新正在应用中，请稍候…"}
            if st.get("phase") != "ready" or not st.get("stage"):
                return {"ok": False, "message": "更新尚未就绪，请先下载更新包。"}
            exe = _app_exe()
            if not exe:
                return {"ok": False, "message": "仅正式版支持自动更新。"}
            up_dir_real = (DATA_DIR / "updates").resolve()
            stage = Path(str(st["stage"])).resolve()
            version = str(st.get("version") or "")
            stage_root = up_dir_real / f"stage-{version}"
            if (not _valid_version(version) or stage_root.is_junction() or stage_root.is_symlink()
                    or not stage.is_relative_to(stage_root)):
                return {"ok": False, "message": "更新暂存路径越界，已取消应用。"}
            if not (stage / "yt-dlp.exe").is_file() or not (stage / "_internal").is_dir():
                self._update_state = {"phase": "error", "version": st.get("version") or "",
                                      "message": "更新暂存文件不完整，请重新下载更新。"}
                return {"ok": False, "message": "更新暂存文件不完整，请重新下载更新。"}
            self._update_state = {"phase": "applying", "version": st.get("version") or "",
                                  "percent": 100, "stage": str(stage), "message": "正在重启并应用更新…"}
        app_dir = Path(exe).parent
        up_dir = DATA_DIR / "updates"
        up_dir.mkdir(parents=True, exist_ok=True)
        script = up_dir / "apply_update.ps1"
        logf = up_dir / "apply_update.log"

        def q(p):
            return str(p).replace("'", "''")

        ps_template = """$ErrorActionPreference = 'Stop'
$log = '@LOG@'
$updDir = Split-Path -Parent $log
$pendingFile = Join-Path $updDir 'pending_version.txt'
$errFile = Join-Path $updDir 'last_update_error.txt'
$appDir = '@APPDIR@'
$exe = '@EXE@'
$stage = '@STAGE@'
function Log($m) { try { Add-Content -LiteralPath $log -Value ("[" + (Get-Date -Format 'HH:mm:ss') + "] " + $m) -Encoding UTF8 } catch {} }
function Write-ErrFile($m) {
  try {
    $clean = ([string]$m) -replace "[\\r\\n]+", " "
    if ($clean.Length -gt 240) { $clean = $clean.Substring(0, 240) }
    Set-Content -LiteralPath $errFile -Value $clean.Trim() -Encoding UTF8
  } catch {}
}
function Get-SameAppProcs($targetExe) {
  $res = @()
  try {
    $norm = [IO.Path]::GetFullPath($targetExe)
    foreach ($p in (Get-Process -ErrorAction SilentlyContinue)) {
      if ($p.Id -eq $PID) { continue }
      try {
        if ($p.Path -and ([IO.Path]::GetFullPath($p.Path) -ieq $norm)) { $res += $p }
      } catch {}
    }
  } catch {}
  return $res
}
function Remove-PathWithRetry($path, [switch]$Recurse) {
  for ($i = 0; $i -lt 3; $i++) {
    if (-not (Test-Path -LiteralPath $path)) { return $true }
    try {
      if ($Recurse) { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop }
      else { Remove-Item -LiteralPath $path -Force -ErrorAction Stop }
    } catch {
      if ($i -eq 2) { Log ("WARN: remove failed for " + (Split-Path -Leaf $path) + ": " + $_.Exception.Message) }
      Start-Sleep -Milliseconds 250
    }
  }
  return (-not (Test-Path -LiteralPath $path))
}
function Clear-DownloadedStage {
  # Only the verified updater directory, never the app or an unrelated sibling.
  try {
    $root = [IO.Path]::GetFullPath($updDir)
    $container = [IO.Path]::GetFullPath((Join-Path $root 'stage-@VER@'))
    if ([IO.Path]::GetDirectoryName($container) -ine $root) { return }
    $prefix = $container + [IO.Path]::DirectorySeparatorChar
    if ($stage -ine $container -and -not $stage.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { return }
    if ((Get-Item -LiteralPath $container -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { return }
    [void](Remove-PathWithRetry $container -Recurse)
  } catch { Log ("Deferred stage cleanup: " + $_.Exception.Message) }
}
function Start-AppProcess($exePath, $workDir) {
  # Use ProcessStartInfo directly to avoid PS 5.1 Start-Process wildcard expansion on [brackets] in WorkingDirectory
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $exePath
  $psi.WorkingDirectory = $workDir
  $psi.UseShellExecute = $false
  return [System.Diagnostics.Process]::Start($psi)
}

# Phase 1: wait for old process to exit. On timeout, NEVER launch a second instance.
try {
  $proc = Get-Process -Id @PID@ -ErrorAction SilentlyContinue
  if ($proc) {
    if (-not $proc.WaitForExit(@WAIT_EXIT_MS@)) {
      $tmsg = "old process still running after 20s"
      Log ("TIMEOUT: " + $tmsg)
      Write-ErrFile $tmsg
      exit 2
    }
  }
  $others = Get-SameAppProcs $exe
  if ($others.Count -gt 0) {
    $deadline = (Get-Date).AddMilliseconds(3000)
    while ((Get-Date) -lt $deadline) {
      $still = @()
      foreach ($op in $others) {
        try { $op.Refresh(); if (-not $op.HasExited) { $still += $op } } catch {}
      }
      if ($still.Count -eq 0) { break }
      Start-Sleep -Milliseconds 250
      $others = $still
    }
    $remain = Get-SameAppProcs $exe
    if ($remain.Count -gt 0) {
      $tmsg = "another instance in app directory is still running"
      Log ("TIMEOUT: " + $tmsg)
      Write-ErrFile $tmsg
      exit 2
    }
  }
} catch {
  $wmsg = "wait old process failed: " + $_.Exception.Message
  Log ("FATAL: " + $wmsg)
  Write-ErrFile $wmsg
  exit 2
}

Start-Sleep -Milliseconds 700
$oldInt = Join-Path $appDir '_internal'
$bakInt = Join-Path $appDir '_internal.bak'
$newInt = Join-Path $stage '_internal'
$newExe = Join-Path $stage 'yt-dlp.exe'
$newVerFile = Join-Path $stage 'version.txt'
$curVerFile = Join-Path $appDir 'version.txt'
$verBak = Join-Path $appDir 'version.txt.bak'
$keepBin = Join-Path $appDir '_bin_keep'
$exeBak = Join-Path $appDir 'yt-dlp.exe.bak'
$localStage = Join-Path $appDir '.upd-stage-tmp'
$localInt = Join-Path $localStage '_internal'
$localExe = Join-Path $localStage 'yt-dlp.exe'
$localVer = Join-Path $localStage 'version.txt'
$movedOld = $false
$movedExe = $false
$swappedExe = $false
$movedVer = $false
$swappedVer = $false
$hadOldBin = $false
$expectedBinFiles = @()
$newProc = $null

try {
  Log "replacing from $stage"
  try {
    # Normalize any legacy _bin_keep before preparing same-volume staging.
    $curBin = Join-Path $oldInt 'bin'
    if (Test-Path -LiteralPath $keepBin) {
      if ((Test-Path -LiteralPath $oldInt) -and (-not (Test-Path -LiteralPath $curBin))) {
        Move-Item -LiteralPath $keepBin -Destination $curBin -Force
      } elseif (Test-Path -LiteralPath $curBin) {
        Remove-Item -LiteralPath $keepBin -Recurse -Force -ErrorAction SilentlyContinue
      }
    }

    # Prepare same-volume staging inside $appDir\\.upd-stage-tmp so swaps never cross volumes.
    if (Test-Path -LiteralPath $localStage) {
      Remove-Item -LiteralPath $localStage -Recurse -Force
      if (Test-Path -LiteralPath $localStage) { throw "cannot clear stale same-volume staging directory" }
    }
    New-Item -ItemType Directory -Path $localStage -Force | Out-Null
    if (-not (Test-Path -LiteralPath $newInt)) { throw "staged _internal missing" }
    if (-not (Test-Path -LiteralPath $newExe)) { throw "staged yt-dlp.exe missing" }
    Copy-Item -LiteralPath $newInt -Destination $localInt -Recurse -Force
    Copy-Item -LiteralPath $newExe -Destination $localExe -Force
    if (Test-Path -LiteralPath $newVerFile) {
      Copy-Item -LiteralPath $newVerFile -Destination $localVer -Force
    }

    # Unchanged core binaries share disk blocks during the swap. Fall back to a copy on other filesystems.
    $srcBin = $null
    if (Test-Path -LiteralPath $curBin) { $srcBin = $curBin; $hadOldBin = $true }
    elseif (Test-Path -LiteralPath $keepBin) { $srcBin = $keepBin; $hadOldBin = $true }
    if ($srcBin) {
      $stagedBin = Join-Path $localInt 'bin'
      if (Test-Path -LiteralPath $stagedBin) {
        Remove-Item -LiteralPath $stagedBin -Recurse -Force
        if (Test-Path -LiteralPath $stagedBin) { throw "cannot clear staged bin directory" }
      }
      [void][IO.Directory]::CreateDirectory($stagedBin)
      foreach ($entry in (Get-ChildItem -LiteralPath $srcBin -Force -ErrorAction Stop)) {
        $dest = Join-Path $stagedBin $entry.Name
        if ($entry.PSIsContainer) {
          Copy-Item -LiteralPath $entry.FullName -Destination $dest -Recurse -Force
          continue
        }
        if ($entry.Name -in @('ffmpeg.exe','ffprobe.exe','deno.exe','yt-dlp.exe') -and
            -not ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -and
            -not [System.Management.Automation.WildcardPattern]::ContainsWildcardCharacters($dest)) {
          try {
            New-Item -ItemType HardLink -Path $dest -Target $entry.FullName -ErrorAction Stop | Out-Null
            continue
          } catch { Log ("Core copy fallback: " + $entry.Name) }
        }
        Copy-Item -LiteralPath $entry.FullName -Destination $dest -Force
      }
      if (Test-Path -LiteralPath (Join-Path $stagedBin 'bin')) { throw "nested bin directory detected in staged _internal" }
      $srcFiles = @(Get-ChildItem -LiteralPath $srcBin -File -ErrorAction Stop)
      foreach ($sf in $srcFiles) {
        $expectedBinFiles += $sf.Name
        $df = Join-Path $stagedBin $sf.Name
        if (-not (Test-Path -LiteralPath $df)) { throw ("staged core binary missing: " + $sf.Name) }
        if ((Get-Item -LiteralPath $df).Length -ne $sf.Length) { throw ("staged core binary size mismatch: " + $sf.Name) }
      }
    }
    if (-not (Test-Path -LiteralPath $localExe) -or ((Get-Item -LiteralPath $localExe).Length -le 0)) {
      throw "staged yt-dlp.exe invalid"
    }
    if (-not (Test-Path -LiteralPath $localInt)) { throw "same-volume staged _internal invalid" }

    # Clear stale backup paths strictly before atomic same-volume swap.
    if (Test-Path -LiteralPath $bakInt) {
      Remove-Item -LiteralPath $bakInt -Recurse -Force
      if (Test-Path -LiteralPath $bakInt) { throw "cannot clear stale _internal.bak" }
    }
    if (Test-Path -LiteralPath $exeBak) {
      Remove-Item -LiteralPath $exeBak -Force
      if (Test-Path -LiteralPath $exeBak) { throw "cannot clear stale yt-dlp.exe.bak" }
    }
    if (Test-Path -LiteralPath $verBak) {
      Remove-Item -LiteralPath $verBak -Force
      if (Test-Path -LiteralPath $verBak) { throw "cannot clear stale version.txt.bak" }
    }

    # Same-volume atomic swaps.
    if (Test-Path -LiteralPath $oldInt) {
      Move-Item -LiteralPath $oldInt -Destination $bakInt -Force
      if (Test-Path -LiteralPath $oldInt) { throw "failed to move old _internal aside" }
      $movedOld = $true
    }
    Move-Item -LiteralPath $localInt -Destination $oldInt -Force
    if (Test-Path -LiteralPath $exe) {
      Move-Item -LiteralPath $exe -Destination $exeBak -Force
      $movedExe = $true
    }
    Move-Item -LiteralPath $localExe -Destination $exe -Force
    $swappedExe = $true
    if (Test-Path -LiteralPath $curVerFile) {
      Move-Item -LiteralPath $curVerFile -Destination $verBak -Force
      $movedVer = $true
    }
    if (Test-Path -LiteralPath $localVer) {
      Move-Item -LiteralPath $localVer -Destination $curVerFile -Force
      $swappedVer = $true
    }
    try { Set-Content -LiteralPath $pendingFile -Value '@VER@' -Encoding UTF8 } catch {}
    Log "replaced ok; launching"
    $newProc = Start-AppProcess $exe $appDir
    $watchMs = @WATCH_MS@
    $watchStepMs = 500
    $alive = $false
    if ($newProc) {
      $stillUp = $true
      $waited = 0
      while ($waited -lt $watchMs) {
        Start-Sleep -Milliseconds $watchStepMs
        $waited += $watchStepMs
        try {
          $newProc.Refresh()
          if ($newProc.HasExited) {
            $ec = $null
            try { $ec = $newProc.ExitCode } catch {}
            if ($ec -eq 0) {
              Log "new process exited cleanly (rc=0)"
              $stillUp = $true
            } else {
              Log ("new process exited with code " + $ec)
              $stillUp = $false
            }
            break
          }
        } catch {
          $stillUp = $false
          break
        }
      }
      $alive = $stillUp
    }
    if (-not $alive) { throw "new process exited early" }
    Log "launched ok"
    Clear-DownloadedStage
    if ($movedOld -and (Test-Path -LiteralPath $bakInt)) { Remove-Item -LiteralPath $bakInt -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $exeBak) { Remove-Item -LiteralPath $exeBak -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $verBak) { Remove-Item -LiteralPath $verBak -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $localStage) { Remove-Item -LiteralPath $localStage -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $keepBin) { Remove-Item -LiteralPath $keepBin -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $pendingFile) { Remove-Item -LiteralPath $pendingFile -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $errFile) { Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue }
  } catch {
    $errMsg = $_.Exception.Message
    Log ("ERR: " + $errMsg)
    if ($newProc) { Start-Sleep -Milliseconds 300 }
    $rollbackOk = $true
    $rollbackDetail = ""
    try {
      if ($movedOld) {
        if (Test-Path -LiteralPath $oldInt) {
          [void](Remove-PathWithRetry $oldInt -Recurse)
        }
        if (Test-Path -LiteralPath $oldInt) {
          $failedInt = Join-Path $appDir ('_internal.failed-' + (Get-Date -Format 'yyyyMMddHHmmssfff'))
          try {
            Move-Item -LiteralPath $oldInt -Destination $failedInt -Force -ErrorAction Stop
            Log ("moved locked partial _internal aside to " + (Split-Path -Leaf $failedInt))
          } catch {
            Log ("ROLLBACK ERR: cannot remove or move locked _internal: " + $_.Exception.Message)
          }
        }
        if (Test-Path -LiteralPath $oldInt) {
          $rollbackOk = $false
          $rollbackDetail = "target _internal still exists and is locked; refusing nested rollback"
          Log ("ROLLBACK ERR: " + $rollbackDetail)
        } elseif (Test-Path -LiteralPath $bakInt) {
          Move-Item -LiteralPath $bakInt -Destination $oldInt -Force -ErrorAction Stop
          $destBin = Join-Path $oldInt 'bin'
          if ((-not (Test-Path -LiteralPath $destBin)) -and (Test-Path -LiteralPath $keepBin)) {
            Move-Item -LiteralPath $keepBin -Destination $destBin -Force -ErrorAction Stop
          }
          $intValid = (Test-Path -LiteralPath $oldInt) -and (-not (Test-Path -LiteralPath $bakInt)) -and (-not (Test-Path -LiteralPath (Join-Path $oldInt '_internal.bak')))
          if ($intValid -and $hadOldBin) {
            $intValid = (Test-Path -LiteralPath $destBin) -and (-not (Test-Path -LiteralPath (Join-Path $destBin 'bin')))
            if ($intValid) {
              foreach ($bf in $expectedBinFiles) {
                if (-not (Test-Path -LiteralPath (Join-Path $destBin $bf))) { $intValid = $false; break }
              }
            }
          }
          if ($intValid) {
            Log "rolled back _internal (with bin)"
          } else {
            $rollbackOk = $false
            $rollbackDetail = "restored _internal verification failed"
            Log ("ROLLBACK ERR: " + $rollbackDetail)
          }
        } else {
          $rollbackOk = $false
          $rollbackDetail = "_internal.bak missing during rollback"
          Log ("ROLLBACK ERR: " + $rollbackDetail)
        }
      }
      if ($movedExe -or $swappedExe) {
        if (Test-Path -LiteralPath $exeBak) {
          if (Test-Path -LiteralPath $exe) {
            if (-not (Remove-PathWithRetry $exe)) {
              $failedExe = Join-Path $appDir ('yt-dlp.exe.failed-' + (Get-Date -Format 'yyyyMMddHHmmssfff'))
              try { Move-Item -LiteralPath $exe -Destination $failedExe -Force -ErrorAction Stop } catch {}
            }
          }
          if (Test-Path -LiteralPath $exe) {
            $rollbackOk = $false
            $exeMsg = "cannot remove or move locked yt-dlp.exe during rollback"
            $rollbackDetail = if ($rollbackDetail) { $rollbackDetail + "; " + $exeMsg } else { $exeMsg }
            Log ("ROLLBACK ERR: " + $exeMsg)
          } else {
            Move-Item -LiteralPath $exeBak -Destination $exe -Force -ErrorAction Stop
            if ((-not (Test-Path -LiteralPath $exe)) -or (Test-Path -LiteralPath $exeBak)) {
              $rollbackOk = $false
              $exeMsg = "yt-dlp.exe rollback verification failed"
              $rollbackDetail = if ($rollbackDetail) { $rollbackDetail + "; " + $exeMsg } else { $exeMsg }
              Log ("ROLLBACK ERR: " + $exeMsg)
            }
          }
        } elseif ($swappedExe) {
          $rollbackOk = $false
          $exeMsg = "yt-dlp.exe.bak missing during rollback"
          $rollbackDetail = if ($rollbackDetail) { $rollbackDetail + "; " + $exeMsg } else { $exeMsg }
          Log ("ROLLBACK ERR: " + $exeMsg)
        }
      }
      if ($movedVer -and (Test-Path -LiteralPath $verBak)) {
        if (Test-Path -LiteralPath $curVerFile) { Remove-Item -LiteralPath $curVerFile -Force -ErrorAction SilentlyContinue }
        if (-not (Test-Path -LiteralPath $curVerFile)) { Move-Item -LiteralPath $verBak -Destination $curVerFile -Force -ErrorAction SilentlyContinue }
      } elseif ($swappedVer -and (Test-Path -LiteralPath $curVerFile)) {
        Remove-Item -LiteralPath $curVerFile -Force -ErrorAction SilentlyContinue
      }
    } catch {
      $rollbackOk = $false
      $rollbackDetail = $_.Exception.Message
      Log ("ROLLBACK ERR: " + $rollbackDetail)
    }
    if (Test-Path -LiteralPath $localStage) { Remove-Item -LiteralPath $localStage -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $pendingFile) { Remove-Item -LiteralPath $pendingFile -Force -ErrorAction SilentlyContinue }
    if (-not $rollbackOk) {
      Write-ErrFile ("ROLLBACK_FAILED: " + $(if ($rollbackDetail) { $rollbackDetail } else { $errMsg }))
      exit 1
    }
    Clear-DownloadedStage
    Write-ErrFile $errMsg
    try { [void](Start-AppProcess $exe $appDir) } catch { Log ("RESTART ERR: " + $_.Exception.Message) }
  }
} catch {
  $fmsg = $_.Exception.Message
  Log ("FATAL: " + $fmsg)
  Write-ErrFile $fmsg
  if ((Get-SameAppProcs $exe).Count -eq 0 -and (Test-Path -LiteralPath $exe)) {
    try { [void](Start-AppProcess $exe $appDir) } catch {}
  }
  exit 1
}
"""
        mapping = {
            "LOG": q(logf),
            "PID": str(os.getpid()),
            "APPDIR": q(app_dir),
            "STAGE": q(stage),
            "EXE": q(exe),
            "VER": q(st.get("version") or ""),
            "WAIT_EXIT_MS": "20000",
            "WATCH_MS": "12000",
        }
        ps_code = re.sub(
            r"@(LOG|PID|APPDIR|STAGE|EXE|VER|WAIT_EXIT_MS|WATCH_MS)@",
            lambda m: mapping[m.group(1)],
            ps_template,
        )
        pending_path = up_dir / "pending_version.txt"
        err_path = up_dir / "last_update_error.txt"
        for marker in (pending_path, err_path):
            try:
                marker.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
        try:
            script.write_text(ps_code, encoding="utf-8-sig")
        except Exception as e:  # noqa: BLE001
            self._set_update(phase="error", version=st.get("version") or "",
                             message="写入更新脚本失败：" + _redact_text(str(e))[:80])
            return {"ok": False, "message": "写入更新脚本失败：" + str(e)[:80]}
        try:
            subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as e:  # noqa: BLE001
            self._set_update(phase="error", version=st.get("version") or "",
                             message="启动更新脚本失败：" + _redact_text(str(e))[:80])
            return {"ok": False, "message": "启动更新脚本失败：" + str(e)[:80]}

        def _quit():
            time.sleep(0.6)
            self._quitting = True
            try:
                _clear_main_hwnd()
            except Exception as e:  # noqa: BLE001
                log("apply_update clear_main_hwnd failed:", str(e)[:100])
            try:
                self._manager.pause_all_for_exit()
            except Exception as e:  # noqa: BLE001
                log("apply_update pause_all_for_exit failed:", str(e)[:100])
            try:
                self.embedded_login_cancel()
            except Exception as e:  # noqa: BLE001
                log("apply_update embedded_login_cancel failed:", str(e)[:100])
            try:
                self._manager.kill_all()
            except Exception as e:  # noqa: BLE001
                log("apply_update kill_all failed:", str(e)[:100])
            try:
                self._tray_stop()
            except Exception as e:  # noqa: BLE001
                log("apply_update tray_stop failed:", str(e)[:100])
            try:
                if self._window is not None:
                    self._window.destroy()
                    time.sleep(4.0)
            except Exception as e:  # noqa: BLE001
                log("apply_update window destroy failed:", str(e)[:100])
            os._exit(0)

        threading.Thread(target=_quit, daemon=True).start()
        return {"ok": True, "message": "正在重启并应用更新…"}

    def _guess_platform(self, url):
        host = _url_host(url)
        name = ""
        for suf, nm in _CLIP_ALIASES.items():
            if host == suf or host.endswith("." + suf):
                name = nm
                break
        if name:
            for g in self._platforms.get("groups", []):
                for it in g.get("items", []):
                    if it.get("name") == name:
                        return it
        best = None
        best_len = 0
        host_labels = [p for p in host.split(".") if p]
        for g in self._platforms.get("groups", []):
            for it in g.get("items", []):
                dom = (it.get("domain") or "").lower()
                for t in [x.strip() for x in re.split(r"[/,，、\s]+", dom) if "." in x]:
                    if t and (host == t or host.endswith("." + t)) and len(t) > best_len:
                        best = it
                        best_len = len(t)
                for t in [str(x).lower() for x in it.get("match", [])]:
                    if t and t in host_labels and len(t) > best_len:
                        best = it
                        best_len = len(t)
        return best

    def extract_batch_links(self, text):
        raw = str(text or "")
        if len(raw) > MAX_EXTRACT_TEXT:
            return {"ok": False, "urls": [], "count": 0, "total": 0, "truncated": False,
                    "message": "文本过大（超过 2MB），请拆分后再解析。"}
        all_urls = _extract_supported_links(raw, limit=5000)
        if not all_urls:
            return {"ok": False, "urls": [], "count": 0, "total": 0, "truncated": False,
                    "message": "没有识别到支持的视频链接：请粘贴包含视频链接的网页文本或链接，或直接粘贴 B 站 BV 号。"}
        urls = all_urls[:30]
        return {"ok": True, "urls": urls, "count": len(urls), "total": len(all_urls),
                "truncated": len(all_urls) > len(urls)}

    def clipboard_peek(self):
        """Only called by the UI while its window is visible & focused."""
        if not self._settings.get("clipboard_watch", True):
            return {"ok": False, "disabled": True}
        text = _read_clipboard_text()
        if not text or not text.strip():
            return {"ok": False}
        urls = _extract_supported_links(text, limit=30)
        if not urls:
            return {"ok": False}
        handled = set(self._settings.get("handled_urls") or [])
        fresh = [u for u in urls if u not in handled]
        if not fresh:
            return {"ok": False, "ignored": True}
        urls = fresh
        sig = hashlib.sha256("\n".join(sorted(urls)).encode("utf-8")).hexdigest()[:32]
        ignored = set(self._settings.get("clip_ignored") or []) | self._clip_ignored
        if sig in ignored or sig in self._clip_session_ignored or sig == getattr(self, "_last_floating_sig", ""):
            return {"ok": False, "ignored": True}
        plat = self._guess_platform(urls[0])
        platform = None
        if plat:
            platform = {"name": plat.get("name") or "", "logo": plat.get("logo") or "", "color": plat.get("color") or ""}
        return {"ok": True, "urls": urls, "url": urls[0], "count": len(urls), "sig": sig, "platform": platform}

    def clipboard_dismiss(self, sig, urls=None, mode="ignore"):
        """mode: 'ignore' = never prompt again (persisted), 'handled' = link was parsed (persisted),
        'session' = just close this popup (forgotten on next launch)."""
        try:
            k = str(sig or "").strip()
            mode = str(mode or "ignore")
            if mode == "session":
                if k:
                    self._clip_session_ignored.add(k)
                return {"ok": True}
            saved = False
            with (getattr(self, "_settings_lock", None) or contextlib.nullcontext()):
                ign = list(self._settings.get("clip_ignored") or [])
                if mode == "ignore" and k:
                    self._clip_ignored.add(k)
                    if k not in ign:
                        ign.append(k)
                ign = ign[-80:]
                hl = list(self._settings.get("handled_urls") or [])
                if isinstance(urls, list):
                    for u in urls:
                        u = str(u or "").strip()
                        if u and u not in hl:
                            hl.append(u)
                hl = hl[-150:]
                self._settings["clip_ignored"] = ign
                self._settings["handled_urls"] = hl
                saved = save_settings_file(self._settings)
            if saved:
                _restrict_acl(SETTINGS_PATH)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True}

    def clipboard_clear_ignored(self):
        saved = False
        with (getattr(self, "_settings_lock", None) or contextlib.nullcontext()):
            self._last_floating_sig = ""
            self._clip_session_ignored.clear()
            self._clip_ignored.clear()
            self._settings["clip_ignored"] = []
            self._settings["handled_urls"] = []
            saved = save_settings_file(self._settings)
        if saved:
            _restrict_acl(SETTINGS_PATH)
        return {"ok": True}

    def open_output_dir(self):
        out = Path(self._settings.get("output_dir") or DEFAULT_OUTPUT_DIR)
        try:
            out.mkdir(parents=True, exist_ok=True)
            os.startfile(str(out))  # type: ignore[attr-defined]
            return True
        except Exception as e:  # noqa: BLE001
            log("open_output_dir failed:", e)
            return False

    def open_file(self, path):
        ok, resolved, err = validate_safe_media_path(path)
        if not ok or resolved is None:
            return {"ok": False, "message": err or "无法直接打开该文件"}
        try:
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            return {"ok": True, "path": str(resolved)}
        except Exception as e:  # noqa: BLE001
            log("open_file failed:", repr(e))
            return {"ok": False, "message": "无法调用默认播放器打开文件：" + _redact_text(str(e))[:80]}

    def reveal_file(self, path):
        try:
            raw = str(path or "")
            if raw and not any(ch in raw for ch in ("\r", "\n", "\x00")):
                p = Path(raw).resolve()
                if p.is_file():
                    explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
                    exe = str(explorer) if explorer.is_file() else "explorer.exe"
                    subprocess.Popen([exe, "/select,", str(p)], creationflags=CREATE_NO_WINDOW)
                    return True
        except Exception as e:  # noqa: BLE001
            log("reveal_file failed:", e)
        opened = bool(self.open_output_dir())
        return {
            "ok": False,
            "opened_dir": opened,
            "message": (
                "原文件已不存在或已被移动，已为你打开下载目录"
                if opened
                else "原文件已不存在或已被移动，且无法打开下载目录"
            ),
        }

    def _probe_browser_cookies(self, browser_id):
        """Use yt-dlp itself to verify cookies can be read from a browser, exporting to a random temp file."""
        # Local unreachable direct URL: cookie extraction + export happen before any web request,
        # so probing stays fast and works offline/proxy-free.
        probe = "http://127.0.0.1:9/probe.mp4"
        fd, tmp_name = tempfile.mkstemp(prefix="cookies.probe.", suffix=".txt", dir=str(DATA_DIR))
        os.close(fd)
        export_tmp = Path(tmp_name)
        try:
            export_tmp.unlink(missing_ok=True)
        except OSError:
            pass

        def _cleanup():
            try:
                export_tmp.unlink(missing_ok=True)
            except OSError:
                pass

        cmd = [
            str(YTDLP), "--ignore-config", "--encoding", "utf-8", "-v", "--simulate", "--no-warnings",
            "--proxy", "", "--cookies-from-browser", browser_id, "--cookies", str(export_tmp),
            "--socket-timeout", "5", "--retries", "0", "--print", "%(id)s", probe,
        ]
        code, out = run_capture(cmd, timeout=70)
        text = strip_ansi(out)
        low = text.lower()
        m = re.search(r"extracted\s+(\d+)\s+cookies", low)
        count = int(m.group(1)) if m else None
        exported = False
        try:
            exported = export_tmp.is_file() and export_tmp.stat().st_size > 60
        except OSError:
            exported = False
        if count is not None and count > 0:
            if exported:
                return {"ok": True, "code": "ok", "cookies": count, "export": str(export_tmp)}
            _cleanup()
            return {"ok": True, "code": "ok", "cookies": count, "export": ""}
        _cleanup()
        if "could not copy chrome cookie database" in low or "permissionerror" in low:
            return {"ok": False, "code": "browser_running"}
        if any(p in low for p in ("failed to decrypt", "dpapi", "unable to decrypt")):
            return {"ok": False, "code": "decrypt_failed"}
        if count == 0 or any(p in low for p in ("could not find", "no cookies found", "failed to get cookies", "cookiesnotfound")):
            return {"ok": False, "code": "not_found"}
        if code == 0:
            return {"ok": True, "code": "ok", "cookies": None, "export": ""}
        if any(p in low for p in ("unable to download webpage", "failed to resolve", "getaddrinfo", "timed out", "connection")):
            return {"ok": False, "code": "network", "detail": trim_detail(text)}
        return {"ok": False, "code": "error", "detail": trim_detail(text)}

    def _match_browser_cookies(self, exported, target=None):
        """Return {platform_name: [cookies]} for platforms with a valid login in exported cookies."""
        out = {}
        names = [target] if target in EMBED_LOGIN else list(EMBED_LOGIN)
        for name in names:
            spec = EMBED_LOGIN.get(name)
            if not spec:
                continue
            sub = [c for c in exported if _domain_matches(c.get("domain", ""), spec[1])]
            if not sub:
                continue
            try:
                ok, _n = self._embedded_check(sub, name)
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                out[name] = sub
        return out

    def _ordered_login_browsers(self, browser_id=None):
        try:
            infos = browsers_info()
        except Exception:  # noqa: BLE001
            infos = []
        installed = [b for b in infos if b.get("installed")]
        if browser_id:
            installed = [b for b in installed if b.get("id") == browser_id]
        # Try immediately readable / closed browsers first; running Chromium still gets a best-effort try.
        installed.sort(key=lambda b: (bool(b.get("running")) and not b.get("readable_while_running"),))
        return infos, installed

    def _login_baselines_store(self):
        store = getattr(self, "_login_auth_baselines", None)
        if not isinstance(store, dict):
            store = {}
            self._login_auth_baselines = store
        return store

    def _login_baseline_times(self):
        times = getattr(self, "_login_auth_baseline_times", None)
        if not isinstance(times, dict):
            times = {}
            self._login_auth_baseline_times = times
        return times

    def _clear_browser_baseline(self, browser_id):
        store = self._login_baselines_store()
        for p in list(store.keys()):
            d = store.get(p)
            if isinstance(d, dict):
                d.pop(browser_id, None)

    def _store_browser_baseline(self, browser, auth_fps):
        if not isinstance(auth_fps, dict) or not auth_fps:
            return
        bid = browser.get("id")
        if not bid:
            return
        store = self._login_baselines_store()
        times = self._login_baseline_times()
        self._clear_browser_baseline(bid)
        now = time.time()
        for pname, fp in auth_fps.items():
            if pname not in EMBED_LOGIN or not isinstance(fp, str):
                continue
            store.setdefault(pname, {})[bid] = fp
            times[pname] = now

    def _probe_browser_login(self, browser, target=None):
        """Try one browser: export cookies, match target/all platforms, always clean temp export."""
        bid = browser.get("id")
        res = self._probe_browser_cookies(bid)
        if not res.get("ok"):
            return {"ok": False, "code": res.get("code") or "error",
                    "detail": res.get("detail", ""), "running": bool(browser.get("running"))}
        exp = res.get("export") or ""
        exported = []
        try:
            if exp:
                exported = _read_cookie_file(exp)
        except Exception:  # noqa: BLE001
            exported = []
        finally:
            if exp:
                try:
                    Path(exp).unlink(missing_ok=True)
                except OSError:
                    pass
        if not exported:
            return {"ok": False, "code": "no_cookies"}
        auth_fps = {nm: _platform_auth_fingerprint(exported, nm) for nm in EMBED_LOGIN}
        matched = self._match_browser_cookies(exported, target)
        if not matched:
            return {"ok": False, "code": "target_missing" if target else "no_cookies",
                    "auth_fps": auth_fps}
        return {
            "ok": True, "code": "ok", "browser": browser, "matched": matched,
            "auth_fps": auth_fps,
            "cookies": res.get("cookies") or sum(len(v) for v in matched.values()),
        }

    def _dedupe_cookies(self, cookies):
        seen = set()
        out = []
        for c in cookies or []:
            key = (str(c.get("domain") or "").lower(), str(c.get("path") or "/"), str(c.get("name") or ""))
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
        return out

    def _capture_login_baseline(self, platform, browser_id=None):
        """Capture current target cookie fingerprints from readable local browsers."""
        target = platform if platform in EMBED_LOGIN else None
        _infos, installed = self._ordered_login_browsers(browser_id)
        for b in installed:
            hit = self._probe_browser_login(b, target=target)
            self._store_browser_baseline(b, hit.get("auth_fps"))
            if not hit.get("auth_fps"):
                self._clear_browser_baseline(b.get("id"))
        store = self._login_baselines_store()
        return dict(store.get(platform, {})) if platform else {}

    def _ensure_login_baseline(self, platform):
        times = self._login_baseline_times()
        store = self._login_baselines_store()
        ts = float(times.get(platform) or 0)
        if ts and time.time() - ts < 120 and platform in store:
            return dict(store.get(platform, {}))
        return self._capture_login_baseline(platform)

    def browser_login_baseline(self, platform):
        """Snapshot pre-login local browser auth state (used before opening system browser)."""
        target = str(platform or "").strip()
        if target not in EMBED_LOGIN:
            return {"ok": False, "message": "该平台暂不支持本机浏览器登录态检测。"}
        if not YTDLP:
            return {"ok": False, "message": "未找到 yt-dlp 核心组件，无法准备登录检测。"}
        self._capture_login_baseline(target)
        return {"ok": True}

    def _local_platform_login(self, platform, browser_id=None):
        """Find cookies for one platform in local browsers without saving anything."""
        target = platform if platform in EMBED_LOGIN else None
        _infos, installed = self._ordered_login_browsers(browser_id)
        errors = []
        for b in installed:
            hit = self._probe_browser_login(b, target=target)
            if hit.get("ok"):
                matched = hit.get("matched") or {}
                sub = matched.get(target) if target else None
                if sub:
                    return {"ok": True, "browser": b, "cookies": sub,
                            "count": len(sub), "errors": errors,
                            "auth_fp": (hit.get("auth_fps") or {}).get(target or "")}
            else:
                errors.append({"browser": b.get("id"), "name": b.get("name"),
                               "code": hit.get("code"), "running": bool(b.get("running"))})
        return {"ok": False, "errors": errors}

    def browser_login_scan(self, platform=None):
        """Scan installed local browsers and report which accounts/platforms are already logged in."""
        if not YTDLP:
            return {"ok": False, "detected": [], "browsers": [],
                    "message": "未找到 yt-dlp 核心组件，无法检测本机浏览器登录态。"}
        target = str(platform or "").strip() or None
        if target not in EMBED_LOGIN:
            target = None
        _infos, installed = self._ordered_login_browsers()
        detected = []
        browsers = []
        for b in installed:
            hit = self._probe_browser_login(b, target=target)
            self._store_browser_baseline(b, hit.get("auth_fps"))
            if not hit.get("auth_fps") and not hit.get("ok"):
                self._clear_browser_baseline(b.get("id"))
            item = {
                "id": b.get("id"), "name": b.get("name"),
                "running": bool(b.get("running")),
                "status": "ok" if hit.get("ok") else (hit.get("code") or "error"),
                "platforms": [],
            }
            if hit.get("ok"):
                for pname, sub in (hit.get("matched") or {}).items():
                    item["platforms"].append(pname)
                    detected.append({
                        "platform": pname, "browser": b.get("id"), "browser_name": b.get("name"),
                        "cookies": len(sub), "account": "",
                    })
            browsers.append(item)
        if detected:
            names = "、".join(f"{d['browser_name']} · {d['platform']}" for d in detected[:4])
            msg = f"检测到本机浏览器已登录：{names}"
        elif browsers and any(b["status"] == "decrypt_failed" for b in browsers):
            msg = "本机浏览器 Cookie 受系统加密（App-Bound Encryption）保护，无法直接读取，请使用应用内独立窗口登录或 cookies.txt。"
        elif browsers and all(b["status"] == "browser_running" for b in browsers):
            msg = "检测到浏览器正在运行且 Cookie 被占用，关闭浏览器窗口后可自动读取登录态。"
        else:
            msg = "未检测到本机浏览器已登录账号"
        return {"ok": True, "detected": detected, "browsers": browsers, "message": msg}

    def auto_login(self, platform=None, browser_id=None, only_new=False):
        """One-click login helper: try readable installed browsers, filter cookies to the target
        platform domains (or all logged-in platforms when no target) and save merged profiles.
        When only_new=True only accept auth cookies that changed since the captured baseline."""
        target = str(platform or "").strip()
        if not YTDLP:
            return {"ok": False, "code": "no_ytdlp", "message": "未找到 yt-dlp 核心组件，无法读取登录态。", "settings": self._settings}
        epoch = self._current_login_epoch()
        all_infos, installed = self._ordered_login_browsers(browser_id)
        if not installed:
            return {
                "ok": False, "code": "no_browser",
                "message": "没有检测到可用的浏览器（Edge / Chrome / Firefox 等）。可以改用 cookies.txt 文件方式。",
                "settings": self._settings,
            }
        errors = []
        baselines = self._login_baselines_store() if only_new else {}
        for b in installed:
            if epoch != self._current_login_epoch():
                return {"ok": False, "code": "canceled", "message": "登录操作已被取消或重置，未保存登录态。", "settings": self._settings}
            hit = self._probe_browser_login(b, target=target if target in EMBED_LOGIN else None)
            if hit.get("ok"):
                matched = hit.get("matched") or {}
                if only_new:
                    changed = {}
                    skip_codes = []
                    for nm, sub in matched.items():
                        fp = (hit.get("auth_fps") or {}).get(nm)
                        base = (baselines.get(nm) or {}).get(b.get("id"))
                        if base is None:
                            skip_codes.append("baseline_missing")
                        elif fp == base:
                            skip_codes.append("login_unchanged")
                        else:
                            changed[nm] = sub
                    if not changed:
                        code = "baseline_missing" if "baseline_missing" in skip_codes else "login_unchanged"
                        errors.append((b["name"], code, ""))
                        continue
                    matched = changed
                if target in EMBED_LOGIN:
                    platform_names = [target] if target in matched else []
                else:
                    platform_names = [nm for nm in EMBED_LOGIN if nm in matched]
                selected = self._dedupe_cookies(
                    [c for nm in platform_names for c in (matched.get(nm) or [])]
                )
                if not selected or not platform_names:
                    errors.append((b["name"], "target_missing" if target else "no_cookies", ""))
                    continue
                snapshot = ""
                saved_res = None
                stale = False
                lock = getattr(self, "_login_lock", None) or contextlib.nullcontext()
                with lock:
                    if epoch != getattr(self, "_login_epoch", 0):
                        stale = True
                    else:
                        try:
                            snap_path = DATA_DIR / "cookies.txt"
                            for nm in platform_names:
                                sub = self._dedupe_cookies(matched.get(nm) or [])
                                if not sub:
                                    continue
                                pid = self._save_platform_profile(nm, sub, f"{b['name']} 登录")
                                if not pid:
                                    raise RuntimeError(f"保存 {nm} 账号档案失败")
                            self._rebuild_snapshot_from_profiles()
                            snapshot = str(snap_path)
                            saved_res = self.save_settings({
                                "cookie_mode": "browser", "browser": b["id"], "cookie_snapshot": snapshot,
                                "login_origin": "browser",
                            })
                            if not saved_res.get("ok"):
                                snapshot = ""
                        except Exception as e:  # noqa: BLE001
                            log("save cookie snapshot failed:", e)
                            snapshot = ""
                if stale:
                    return {"ok": False, "code": "canceled", "message": "登录操作已被取消或重置，未保存登录态。", "settings": self._settings}
                if not snapshot or not saved_res:
                    errors.append((b["name"], "save_failed", ""))
                    continue
                saved = saved_res["settings"]
                total = hit.get("cookies") or len(selected)
                if target in EMBED_LOGIN:
                    what = f"{target}（{total} 条 Cookie）"
                elif platform_names:
                    shown = "、".join(platform_names[:3]) + ("等" if len(platform_names) > 3 else "")
                    what = f"{shown}（{total} 条 Cookie）"
                else:
                    what = f"（{total} 条 Cookie）"
                msg = f"已从 {b['name']} 读取到登录态{what}，仅保存目标平台域 Cookie 并合并到账号档案，高清与会员内容现在可以下载了。"
                detected = [{"platform": nm, "browser": b["id"], "browser_name": b["name"],
                             "cookies": len(matched.get(nm) or [])} for nm in platform_names]
                return {
                    "ok": True, "code": "ok", "browser": b["id"], "browser_name": b["name"],
                    "cookies": total, "platforms": platform_names, "detected": detected,
                    "snapshot": True, "message": msg, "settings": saved,
                }
            errors.append((b["name"], hit.get("code"), hit.get("detail", "")))
        decrypt_names = [name for name, code, _ in errors if code == "decrypt_failed"]
        if decrypt_names:
            return {
                "ok": False, "code": "decrypt_failed",
                "message": f"{'、'.join(decrypt_names)} 的 Cookie 受系统加密（App-Bound Encryption）保护，无法自动读取。请改用 cookies.txt 文件导出，或使用应用内独立登录窗口。",
                "settings": self._settings,
            }
        actual_running = {name for name, code, _ in errors if code == "browser_running"}
        blocked = [b for b in installed if b["name"] in actual_running]
        if blocked:
            names = "、".join(b["name"] for b in blocked)
            return {
                "ok": False, "code": "browser_running",
                "running": [{"id": b["id"], "name": b["name"]} for b in blocked],
                "message": f"{names} 正在运行，Cookie 文件被浏览器锁住了。请关闭 {names} 的所有窗口后，再点一次即可。",
                "settings": self._settings,
            }
        if errors and all(code in ("baseline_missing", "login_unchanged") for _, code, _ in errors):
            code = "baseline_missing" if any(c == "baseline_missing" for _, c, _ in errors) else "login_unchanged"
            who = target or "该平台"
            return {
                "ok": False, "code": code,
                "message": f"本机浏览器里的 {who} 登录态没有发生变化（可能仍是原有旧账号）。如已完成新账号登录请确认浏览器已保存 Cookie 后重试；如要使用原有账号，请直接点「使用本机…登录态」；如遇浏览器占用请先关闭浏览器。",
                "settings": self._settings,
            }
        if any(code == "target_missing" for _, code, _ in errors):
            who = target or "已登录平台"
            return {
                "ok": False, "code": "platform_not_found",
                "message": f"浏览器里没有找到 {who} 的登录 Cookie：请确认已在浏览器中登录 {who} 后再试一次。",
                "settings": self._settings,
            }
        if errors and all(code == "network" for _, code, _ in errors):
            return {
                "ok": False, "code": "network",
                "message": "读取登录态失败：网络不通。请检查网络连接（或代理设置）后重试。",
                "settings": self._settings,
            }
        return {
            "ok": False, "code": "no_cookies",
            "message": "还没有读到登录 Cookie。请确认已经在浏览器打开的网页里完成登录，然后再点「我已登录，读取登录态」。",
            "settings": self._settings,
        }

    # ---------- embedded (in-app) login ----------
    def _cdp_simple(self, method, params=None, timeout=6, port=None):
        port = int(port or self._cdp_port or 0)
        if not port:
            return None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2.5) as r:
                targets = json.load(r)
        except Exception:  # noqa: BLE001
            return None
        pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        pages.sort(key=lambda t: 0 if str(t.get("url", "")).startswith("http") else 1)
        for t in pages[:3]:
            ws_url = str(t.get("webSocketDebuggerUrl") or "")
            try:
                parsed = urllib.parse.urlsplit(ws_url)
                if parsed.scheme != "ws" or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost") or parsed.port != port:
                    continue
            except Exception:  # noqa: BLE001
                continue
            ws = None
            try:
                ws = _MiniWS(ws_url, timeout=timeout)
                return ws.call(method, params, timeout=timeout)
            except Exception as e:  # noqa: BLE001
                log("cdp call failed:", method, str(e)[:120])
            finally:
                if ws:
                    ws.close()
        return None

    def _embedded_cookies(self, port=None):
        res = self._cdp_simple("Network.getAllCookies", port=port)
        if res is None:
            return None
        cookies = res.get("cookies")
        return cookies if isinstance(cookies, list) else None

    def _embedded_check(self, cookies, platform_name):
        checks, domains = EMBED_LOGIN.get(platform_name, ([], []))
        if not domains:
            plat = None
            for g in self._platforms.get("groups", []):
                for it in g.get("items", []):
                    if it.get("name") == platform_name:
                        plat = it
            m = re.match(r"https?://([^/]+)", (plat or {}).get("login_url") or "")
            if m:
                parts = m.group(1).lower().split(".")
                domains = [".".join(parts[-2:])] if len(parts) >= 2 else [m.group(1).lower()]
        now = time.time()
        dc = []
        for c in cookies:
            if not _domain_matches(c.get("domain"), domains):
                continue
            exp = _to_float(c.get("expires")) or 0
            if exp > 0 and exp < now:
                continue  # expired cookie: no longer proves a login
            dc.append(c)
        names = {str(c.get("name")): str(c.get("value") or "") for c in dc}
        if checks:
            ok = any(names.get(n) for n in checks)
        else:
            ok = len(dc) >= 2
        return ok, len(dc)

    # ---------- per-platform login overview ----------
    def _snapshot_cookies(self):
        """Read the active cookies file (embedded/browser snapshot or manual cookies.txt)."""
        s = self._settings
        path = ""
        if s.get("cookie_mode") == "browser":
            path = s.get("cookie_snapshot") or ""
        elif s.get("cookie_mode") == "file":
            path = s.get("cookies_file") or ""
        if not path:
            return []
        return _read_cookie_file(path)

    def _logged_in_platforms(self):
        if self._settings.get("cookie_mode") not in ("browser", "file"):
            return set()
        cookies = self._snapshot_cookies()
        if not cookies:
            return set()
        found = set()
        for name in EMBED_LOGIN:
            try:
                ok, _n = self._embedded_check(cookies, name)
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                found.add(name)
        return found

    def _login_platform_for_extractor(self, ext_key):
        """Find the login-capable platform whose match term fits this extractor (longest term wins)."""
        low = (ext_key or "").lower()
        if not low:
            return None
        best = None
        best_len = 0
        for g in self._platforms.get("groups", []):
            for it in g.get("items", []):
                if it.get("name") not in EMBED_LOGIN:
                    continue
                for m in it.get("match", []):
                    ml = str(m).lower()
                    if ml and ml in low and len(ml) > best_len:
                        best = it
                        best_len = len(ml)
        return best

    def login_overview(self):
        s = self._settings
        mode = s.get("cookie_mode")
        active = mode in ("browser", "file")
        platforms = {}
        if active:
            logged = self._logged_in_platforms()
            if logged:
                cookies = self._snapshot_cookies()
                for name in EMBED_LOGIN:
                    if name in logged:
                        try:
                            platforms[name] = self._embedded_check(cookies, name)[1]
                        except Exception:  # noqa: BLE001
                            platforms[name] = 0
        origin = s.get("login_origin") or ""
        label = {
            "embedded": "应用内登录",
            "browser": BROWSER_LABELS.get(s.get("browser"), "浏览器"),
            "file": "cookies.txt",
        }.get(origin, "")
        return {"active": active, "origin": origin, "label": label, "platforms": platforms, "settings": s}

    def _current_login_epoch(self):
        with self._login_lock:
            return int(getattr(self, "_login_epoch", 0))

    def _bump_login_epoch(self):
        with self._login_lock:
            nxt = int(getattr(self, "_login_epoch", 0)) + 1
            self._login_epoch = nxt
            return nxt

    def _close_login_window(self, proc=None):
        if proc is None:
            with self._login_lock:
                s = self._login_state
                if not s:
                    return
                proc = s.get("proc")
                s["proc"] = None
                s["window"] = None
        if proc is not None:
            try:
                _terminate_process(proc)
            except Exception as e:  # noqa: BLE001
                log("stop login helper failed:", _redact_text(str(e))[:120])

    def embedded_login_start(self, platform_name):
        if self._window is None:
            return {"ok": False, "message": "主窗口尚未就绪，请稍后再试。"}
        plat = None
        for g in self._platforms.get("groups", []):
            for it in g.get("items", []):
                if it.get("name") == platform_name:
                    plat = it
                    break
        if not plat or not plat.get("login_url"):
            return {"ok": False, "message": "该平台暂不支持应用内登录。"}
        # Reserve this attempt before the slow browser scan. A cancel or a newer
        # start during that scan must win, even before we have a helper process.
        epoch = self._retire_login_session()
        try:
            baseline = self._ensure_login_baseline(platform_name)
        except Exception as e:  # noqa: BLE001
            log("capture login baseline failed:", _redact_text(str(e))[:120])
            baseline = {}
        port = _pick_port()
        if not port:
            return {"ok": False, "message": "无法分配本机调试端口，请重试。"}
        storage = DATA_DIR / "webview_login"
        storage.mkdir(parents=True, exist_ok=True)
        with self._login_lock:
            if self._current_login_epoch() != epoch:
                return {"ok": False, "code": "canceled", "message": "已取消登录。"}
            s = {"platform": platform_name, "result": None, "closed": False, "stop": False,
                 "started": time.time(), "window": None, "proc": None, "port": port,
                 "domain_cookies": 0, "epoch": epoch, "local_scan": True,
                 "local_scanning": False, "last_local_scan": 0.0,
                 "baseline": dict(baseline or {}),
                 "local_hint": "正在同步检测本机浏览器已登录账号，完成验证后会自动保存…"}
            self._login_state = s
        try:
            proc = subprocess.Popen(
                _login_helper_cmd(plat["login_url"], port, platform_name, storage),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as e:  # noqa: BLE001
            log("embedded login helper failed:", _redact_text(str(e))[:120])
            with self._login_lock:
                s["result"] = {"ok": False, "code": "window_failed", "message": "打开登录窗口失败：" + str(e)[:120]}
                s["closed"] = True
            return {"ok": False, "message": s["result"]["message"]}
        with self._login_lock:
            if self._login_state is not s or s.get("stop") or self._current_login_epoch() != epoch:
                stale_proc = proc
            else:
                s["proc"] = proc
                stale_proc = None
        if stale_proc is not None:
            self._close_login_window(stale_proc)
            return {"ok": False, "code": "canceled", "message": "已取消登录。"}
        threading.Thread(target=self._login_monitor, args=(s,), daemon=True).start()
        return {"ok": True}

    def _login_monitor(self, s):
        platform = s["platform"]
        port = s.get("port")
        epoch = s.get("epoch")
        if epoch is None:
            epoch = self._current_login_epoch()
        while True:
            with self._login_lock:
                if s.get("stop") or self._login_state is not s or int(getattr(self, "_login_epoch", 0)) != epoch:
                    return
                proc = s.get("proc")
            alive = proc is not None and proc.poll() is None
            if not alive:
                s["closed"] = True
            cookies = self._embedded_cookies(port) if alive else None
            if cookies is not None:
                ok, n = self._embedded_check(cookies, platform)
                s["domain_cookies"] = max(s.get("domain_cookies", 0), n)
                if ok:
                    self._embedded_success(s, cookies, platform, epoch=epoch)
                    return
            # If the user finished sign-in via an external browser (e.g. Google/Apple OAuth popup),
            # poll local browser cookies in a background thread and auto-finish when detected.
            if s.get("local_scan") and alive and not s.get("local_scanning"):
                now = time.time()
                if now - float(s.get("last_local_scan") or 0) >= 2.5:
                    s["last_local_scan"] = now
                    s["local_scanning"] = True
                    threading.Thread(target=self._monitor_local_browser_login,
                                     args=(s, platform, epoch), daemon=True).start()
            if s.get("closed"):
                with self._login_lock:
                    if (
                        not s.get("stop")
                        and self._login_state is s
                        and int(getattr(self, "_login_epoch", 0)) == epoch
                        and s.get("result") is None
                    ):
                        early = (time.time() - float(s.get("started") or 0)) < 10 and s.get("domain_cookies", 0) == 0
                        msg = ("登录窗口启动失败或立即关闭：请确认系统已安装 Microsoft Edge WebView2 Runtime，然后点「重新打开登录窗口」。"
                               if early else
                               f"登录窗口已关闭，但还没有检测到 {platform} 的登录状态（没有找到登录 Cookie）。点「重新打开登录窗口」再试一次即可。")
                        s["result"] = {"ok": False, "code": "closed", "message": msg}
                    s["stop"] = True
                return
            time.sleep(0.5)

    def _monitor_local_browser_login(self, s, platform, epoch):
        """Background scan of local browsers while the embedded login window is open.
        Only auto-completes when auth cookies actually changed since the pre-login baseline."""
        try:
            with self._login_lock:
                if s.get("stop") or s.get("result") is not None or self._login_state is not s or int(getattr(self, "_login_epoch", 0)) != epoch:
                    return
            found = self._local_platform_login(platform)
            if found.get("ok") and found.get("cookies"):
                browser = found.get("browser") or {}
                bname = browser.get("name") or "本机浏览器"
                fp = found.get("auth_fp")
                base_map = s.get("baseline") if isinstance(s.get("baseline"), dict) else {}
                has_base = browser.get("id") in base_map
                base_fp = base_map.get(browser.get("id"))
                if has_base and fp is not None and fp == base_fp:
                    hint = (f"检测到本机 {bname} 已有 {platform} 登录态（与打开登录窗口前相同，可能仍是旧账号）。"
                            f"如需使用旧账号请返回列表选择「使用本机 {bname} 登录态」；如正在登录新账号请完成登录。")
                    with self._login_lock:
                        if self._login_state is s and s.get("result") is None and not s.get("stop"):
                            s["local_hint"] = hint
                    return
                if not has_base:
                    hint = (f"检测到本机 {bname} 的 {platform} 登录态，但登录前无法读取该浏览器（可能正在运行或已加密）。"
                            f"如已完成本次登录，请点上方「我已完成登录，立即读取」确认使用。")
                    with self._login_lock:
                        if self._login_state is s and s.get("result") is None and not s.get("stop"):
                            s["local_hint"] = hint
                    return
                with self._login_lock:
                    if s.get("stop") or s.get("result") is not None or self._login_state is not s or int(getattr(self, "_login_epoch", 0)) != epoch:
                        return
                self._embedded_success(s, found["cookies"], platform, epoch=epoch,
                                       source_browser=browser, total_cookies=found.get("count"))
                return
            errs = found.get("errors") or []
            codes = [str(e.get("code") or "") for e in errs if isinstance(e, dict)]
            if "decrypt_failed" in codes:
                bad = []
                for e in errs:
                    if isinstance(e, dict) and e.get("code") == "decrypt_failed" and e.get("name") and e["name"] not in bad:
                        bad.append(e["name"])
                hint = ("、".join(bad) or "本机浏览器") + " 的 Cookie 受系统加密（App-Bound Encryption）保护，无法直接读取。请使用 cookies.txt 导出，或直接在独立窗口内完成登录。"
                with self._login_lock:
                    if self._login_state is s and s.get("result") is None and not s.get("stop"):
                        s["local_hint"] = hint
                        s["local_scan"] = False
                return
            running = [e for e in errs if isinstance(e, dict) and e.get("code") == "browser_running"]
            if running:
                names = "、".join(str(e.get("name") or "浏览器") for e in running)
                hint = (f"检测到 {names} 正在运行且 Cookie 文件被占用：如果已在浏览器完成验证，"
                        f"请关闭 {names} 窗口后软件会自动读取并完成登录。")
            else:
                hint = "正在同步检测本机浏览器已登录账号，完成验证后会自动保存…"
            with self._login_lock:
                if self._login_state is s and s.get("result") is None and not s.get("stop"):
                    s["local_hint"] = hint
        except Exception as e:  # noqa: BLE001
            log("local browser login scan failed:", _redact_text(str(e))[:120])
        finally:
            with self._login_lock:
                s["local_scanning"] = False

    def _embedded_success(self, s, cookies, platform, epoch=None, source_browser=None, total_cookies=None):
        with self._login_lock:
            if epoch is None:
                epoch = s.get("epoch")
                if epoch is None:
                    epoch = int(getattr(self, "_login_epoch", 0))
            cur_epoch = int(getattr(self, "_login_epoch", 0))
            if (
                s.get("stop")
                or s.get("result") is not None
                or self._login_state is not s
                or cur_epoch != epoch
            ):
                return s.get("result") or {"ok": False, "code": "canceled", "message": "已取消登录。"}

        # Run slow network account probe OUTSIDE _login_lock so logout/cancel never blocks.
        label = "账号"
        try:
            probe = self._platform_account(platform, cookies)
            label = (probe.get("account") or "").strip() or "账号"
        except Exception as e:  # noqa: BLE001
            log("platform account probe failed during login:", _redact_text(str(e))[:120])

        proc_to_close = None
        snap = DATA_DIR / "cookies.txt"
        with self._login_lock:
            cur_epoch = int(getattr(self, "_login_epoch", 0))
            if (
                s.get("stop")
                or s.get("result") is not None
                or self._login_state is not s
                or cur_epoch != epoch
            ):
                log("discarding stale login probe result:", f"epoch={epoch}", f"cur={cur_epoch}")
                return s.get("result") or {"ok": False, "code": "canceled", "message": "已取消登录。"}
            try:
                pid = self._save_platform_profile(platform, cookies, label)
                if pid:
                    saved = self._rebuild_snapshot_from_profiles()
                else:
                    _write_cookies_file(cookies, str(snap))
                    saved = self.save_settings({"cookie_mode": "file", "cookies_file": str(snap), "login_origin": "embedded"})["settings"]
            except Exception as e:  # noqa: BLE001
                s["result"] = {"ok": False, "code": "write_failed", "message": "保存登录态失败：" + str(e)[:120]}
                s["stop"] = True
                return s["result"]
            ok, n = self._embedded_check(cookies, platform)
            if total_cookies:
                n = max(n, int(total_cookies))
            if source_browser:
                src_name = source_browser.get("name") if isinstance(source_browser, dict) else str(source_browser)
                browser_name = f"{platform} · {src_name}"
                message = f"已从本机 {src_name} 读取到 {platform} 登录态（{n} 条 Cookie）"
            else:
                browser_name = f"{platform} · 应用内登录"
                message = f"已登录 {platform}（{n} 条 Cookie）"
            s["result"] = {
                "ok": True, "code": "ok", "cookies": n, "browser_name": browser_name,
                "source_browser": (source_browser.get("name") if isinstance(source_browser, dict) else source_browser) or "",
                "message": message,
                "settings": saved,
            }
            s["stop"] = True
            proc_to_close = s.get("proc")
            s["proc"] = None
            s["window"] = None
            res = s["result"]
        if proc_to_close is not None:
            self._close_login_window(proc_to_close)
        return res

    def embedded_login_poll(self):
        with self._login_lock:
            s = self._login_state
            if not s:
                return {"open": False, "result": None, "domain_cookies": 0, "waiting": False, "settings": self._settings}
            res = s.get("result")
            return {
                "open": bool(not s.get("closed") and res is None),
                "result": res,
                "domain_cookies": s.get("domain_cookies", 0),
                "waiting": bool(res is None),
                "local_hint": s.get("local_hint", ""),
                "settings": self._settings,
            }

    def embedded_login_finish(self):
        with self._login_lock:
            s = self._login_state
            if not s or s.get("result") is not None or s.get("stop"):
                res = (s or {}).get("result")
                if res and res.get("ok"):
                    return res
                return {"ok": False, "code": "not_open", "message": "登录窗口已关闭，请点「重新打开登录窗口」再试一次。"}
            epoch = s.get("epoch")
            if epoch is None:
                epoch = int(getattr(self, "_login_epoch", 0))
            port = s.get("port")
            platform = s["platform"]
        cookies = self._embedded_cookies(port)
        if cookies is None:
            return {"ok": False, "code": "read_failed", "keep_open": True,
                    "message": "暂时读取不到登录窗口的数据，请稍等两秒再点一次；仍然不行可以点下方「用系统浏览器登录（备选）」。"}
        ok, n = self._embedded_check(cookies, platform)
        s["domain_cookies"] = n
        if ok:
            return self._embedded_success(s, cookies, platform, epoch=epoch)
        # Manual finish also checks local browser login state (e.g. finished Google OAuth in Edge/Chrome).
        local = self._local_platform_login(platform)
        if local.get("ok") and local.get("cookies"):
            browser = local.get("browser") or {}
            bname = browser.get("name") or "本机浏览器"
            fp = local.get("auth_fp")
            base_map = s.get("baseline") if isinstance(s.get("baseline"), dict) else {}
            has_base = browser.get("id") in base_map
            base_fp = base_map.get(browser.get("id"))
            if has_base and fp is not None and fp == base_fp:
                return {
                    "ok": False, "code": "login_unchanged", "keep_open": not s.get("closed"),
                    "message": (f"检测到本机 {bname} 的 {platform} 登录态与打开独立窗口前相同（可能仍是旧账号）。"
                                f"如需使用该账号请返回选择「使用本机 {bname} 登录态」；如已登录新账号请完成后重试。"),
                }
            return self._embedded_success(s, local["cookies"], platform, epoch=epoch,
                                          source_browser=browser, total_cookies=local.get("count"))
        errs = [e for e in (local.get("errors") or []) if isinstance(e, dict)]
        codes = [str(e.get("code") or "") for e in errs]
        locked = [e.get("name") for e in errs if e.get("code") == "browser_running"]
        decrypted = [e.get("name") for e in errs if e.get("code") == "decrypt_failed"]
        extra = ""
        if decrypted:
            extra += f" 检测到 {'、'.join(str(x) for x in decrypted if x)} 的 Cookie 受系统加密（ABE）保护，无法直接读取；请改用 cookies.txt 导出或在独立窗口内完成登录。"
        if locked:
            extra += f" 检测到 {'、'.join(str(x) for x in locked if x)} 正在运行且占用 Cookie：如已在浏览器完成验证，请关闭该浏览器窗口后再点一次。"
        return {
            "ok": False, "code": "not_logged_in", "keep_open": not s.get("closed"),
            "message": f"还没有检测到 {platform} 的登录状态：请确认已在登录窗口中完成登录（例如扫码后等待页面跳转），然后再点一次。{extra}",
        }

    def _retire_login_session(self):
        proc_to_close = None
        with self._login_lock:
            epoch = self._bump_login_epoch()
            s = self._login_state
            if s:
                s["stop"] = True
                if s.get("result") is None:
                    s["result"] = {"ok": False, "code": "canceled", "message": "已取消登录。"}
                proc_to_close = s.get("proc")
                s["proc"] = None
                s["window"] = None
            self._login_state = None
        if proc_to_close is not None:
            self._close_login_window(proc_to_close)
        return epoch

    def embedded_login_cancel(self):
        self._retire_login_session()
        return {"ok": True}

    def logout(self):
        try:
            self.embedded_login_cancel()
        except Exception as e:  # noqa: BLE001
            log("logout cancel embedded login failed:", repr(e))
        with self._login_lock:
            self._bump_login_epoch()
            try:
                snap = self._settings.get("cookie_snapshot") or ""
                if snap and Path(snap).parent == DATA_DIR:
                    Path(snap).unlink(missing_ok=True)
                cf = self._settings.get("cookies_file") or ""
                if cf and Path(cf).parent == DATA_DIR:
                    Path(cf).unlink(missing_ok=True)
            except OSError:
                pass
            try:
                for p in DATA_DIR.glob("cookies.probe.*"):
                    p.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            try:
                shutil.rmtree(DATA_DIR / "profiles", ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass
            try:
                (DATA_DIR / "webview_clear.pending").write_text("1", encoding="utf-8")
                for name in ("webview_login", "webview"):
                    shutil.rmtree(DATA_DIR / name, ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass
            saved_res = self.save_settings({"cookie_mode": "none", "cookie_snapshot": "", "cookies_file": "",
                                            "login_origin": "", "profiles": {}, "active_profiles": {}})
            saved = saved_res.get("settings", self._settings)
        return {"ok": True, "settings": saved}

    def validate_cookies_file(self, path):
        raw = str(path or "")
        p = Path(raw)
        if not raw or not p.is_file():
            return {"ok": False, "count": 0, "platforms": [], "message": "文件不存在或不可读"}
        try:
            if p.stat().st_size > 20 * 1024 * 1024:
                return {"ok": False, "count": 0, "platforms": [], "message": "文件过大（超过 20MB）"}
        except OSError:
            return {"ok": False, "count": 0, "platforms": [], "message": "文件无法读取"}
        cookies = _read_cookie_file(raw)
        if not cookies:
            return {"ok": False, "count": 0, "platforms": [],
                    "message": "没有解析到有效 Cookie（需要 Netscape cookies.txt 的 7 列制表符格式）"}
        platforms = []
        for name in EMBED_LOGIN:
            if any(_domain_matches(c.get("domain", ""), EMBED_LOGIN[name][1]) for c in cookies):
                platforms.append(name)
        if not platforms:
            return {"ok": False, "count": len(cookies), "platforms": [],
                    "message": "文件中未识别到受支持的视频平台 Cookie"}
        return {"ok": True, "count": len(cookies), "platforms": platforms,
                "message": f"已识别 {len(cookies)} 条 Cookie，平台：{'、'.join(platforms)}（未做在线有效性校验）"}

    def test_cookies(self):
        s = self._settings
        if not bool(YTDLP):
            return {"ok": False, "message": "未找到 yt-dlp.exe。"}
        mode = s.get("cookie_mode")
        if mode == "none":
            return {"ok": False, "message": "当前未启用登录态：请先在上方选择「读取浏览器登录态」或「cookies.txt 文件」。"}
        if mode == "file" and not Path(s.get("cookies_file") or "").is_file():
            return {"ok": False, "message": "还没有选择有效的 cookies.txt 文件。"}
        cookies = self._snapshot_cookies()
        if not cookies:
            return {"ok": False, "message": "未能读取到有效 Cookie，请重新导入或登录。"}
        platforms = [name for name in EMBED_LOGIN
                     if any(_domain_matches(c.get("domain", ""), EMBED_LOGIN[name][1]) for c in cookies)]
        if not platforms:
            return {"ok": False, "message": "Cookie 中未识别到支持的平台。"}
        src = f"已读取 {BROWSER_LABELS.get(s.get('browser'), s.get('browser'))} Cookie" if mode == "browser" else "已使用 cookies.txt"
        probe = None
        label = platforms[0]
        if "哔哩哔哩" in platforms:
            probe, label = "https://www.bilibili.com/video/BV1GJ411x7h7", "哔哩哔哩"
        elif "YouTube" in platforms:
            probe, label = "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "YouTube"
        if not probe:
            return {"ok": True, "verified": False,
                    "message": f"Cookie 文件可读取（{len(cookies)} 条，平台：{'、'.join(platforms)}；{src}）。该平台暂不支持在线探测，不代表账号一定有效。"}
        cmd = [str(YTDLP), "--ignore-config", "--encoding", "utf-8", "--simulate", "--print", "%(resolution)s|%(id)s",
               *self.net_args(s), probe]
        code, out = run_capture(cmd, timeout=100)
        text = strip_ansi(out)
        low = text.lower()
        bad = ("could not copy chrome cookie database", "failed to decrypt",
               "could not find chrome cookies database", "could not find chromium cookies database",
               "could not find edge cookies database", "could not find brave cookies database",
               "could not find opera cookies database", "could not find vivaldi cookies database",
               "could not find firefox", "cookies database", "no cookies found",
               "failed to get cookies", "cookie database", "unable to open database")
        if any(p in low for p in bad):
            friendly, detail = friendly_error(text)
            return {"ok": False, "message": friendly, "detail": detail}
        if code != 0:
            friendly, detail = friendly_error(text)
            return {"ok": False, "message": friendly, "detail": detail}
        result = ""
        for line in text.splitlines():
            ln = line.strip()
            if "|" in ln and not ln.startswith(("[", "WARNING", "ERROR", "Deprecated")):
                if re.match(r"^[^|]*\|\s*[A-Za-z0-9_-]+\s*$", ln):
                    result = ln
        res = result.split("|")[0].strip() if result else ""
        return {"ok": True, "verified": False, "resolution": res,
                "message": f"Cookie 可读取（{len(cookies)} 条，平台：{label}；{src}）；{label} 测试视频解析成功{('，最高 ' + res) if res else ''}。注意：该结果不代表账号登录态一定有效。"}

    def update_ytdlp(self):
        if not bool(YTDLP):
            return {"ok": False, "message": "未找到 yt-dlp.exe。"}
        lock = getattr(self, "_ytdlp_update_lock", None)
        if lock is not None and not lock.acquire(blocking=False):
            return {"ok": False, "message": "正在更新 yt-dlp 核心，请稍候…"}
        try:
            return self._update_ytdlp_locked()
        finally:
            if lock is not None:
                lock.release()

    def _update_ytdlp_locked(self):
        try:
            if self._manager.has_active():
                return {"ok": False, "message": "有下载任务进行中，请稍后再更新 yt-dlp 核心。"}
        except Exception:  # noqa: BLE001
            pass
        cur = str(self._ytdlp_version or "").strip().lstrip("vV")
        if not cur and bool(YTDLP):
            try:
                code, out = run_capture([str(YTDLP), "--version"], timeout=15)
                cur = strip_ansi(out).strip().splitlines()[-1].strip().lstrip("vV") if code == 0 and out.strip() else ""
                if cur:
                    self._ytdlp_version = cur
            except Exception as e:  # noqa: BLE001
                log("update_ytdlp sync version check failed:", str(e)[:80])
        latest, err = _latest_ytdlp_version()
        if not latest:
            return {"ok": False, "message": f"检查更新失败（无法获取版本信息）：{err}"}
        latest = str(latest).strip().lstrip("vV")
        if not _valid_version(latest):
            return {"ok": False, "message": "获取到的 yt-dlp 版本号格式无效，已拒绝更新。"}
        if cur and _valid_version(cur) and _ver_key(latest) <= _ver_key(cur):
            return {"ok": True, "updated": False, "message": f"yt-dlp 已是最新版本（{cur}）。", "version": cur}
        target = Path(YTDLP).resolve()
        if not (target.parent.name.lower() == "bin" and target.parent.parent.name.lower() == "_internal"):
            return {"ok": False, "message": "仅支持更新随包内的 yt-dlp 核心（_internal/bin），已保留当前版本。"}
        url = f"{YTDLP_UPDATE_URL_PREFIX}{latest}/yt-dlp.exe"
        sums_url = f"{YTDLP_UPDATE_URL_PREFIX}{latest}/SHA2-256SUMS"
        if not _valid_ytdlp_update_url(url) or not _valid_ytdlp_update_url(sums_url):
            return {"ok": False, "message": "更新地址不受信任，已拒绝。"}
        sums_raw = _curl_bytes(sums_url, timeout=10, max_bytes=512 * 1024) or _urllib_bytes(sums_url, timeout=8, max_bytes=512 * 1024)
        expected = ""
        for line in sums_raw.decode("utf-8", "replace").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].strip().lstrip("*") == "yt-dlp.exe" and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
                expected = parts[0].lower()
                break
        if not expected:
            return {"ok": False, "message": "无法获取官方 SHA2-256SUMS 校验值，已拒绝更新核心并保留当前版本。"}
        try:
            fd, tmp_name = tempfile.mkstemp(prefix="yt-dlp.update.", suffix=".exe", dir=str(target.parent))
        except Exception as e:  # noqa: BLE001
            log("update_ytdlp create temp file failed:", str(e)[:120])
            return {"ok": False, "message": "无法在核心目录创建临时文件，已保留当前版本：" + _redact_text(str(e))[:100]}
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            ok, derr = _download_file(url, str(tmp), attempts=3, expected_sha256=expected)
            if not ok:
                return {"ok": False, "message": f"更新核心下载或 SHA-256 校验失败，已保留当前版本。（{_redact_text(str(derr))[:100]}）"}
            code, out = run_capture([str(tmp), "--version"], timeout=30)
            new_ver = strip_ansi(out).strip().splitlines()[-1].strip() if code == 0 and strip_ansi(out).strip() else ""
            if not _valid_version(new_ver) or new_ver.lstrip("vV") != latest:
                return {"ok": False, "message": f"核心版本校验失败（{new_ver or '空'} ≠ {latest}），已保留当前版本。"}
            backup = target.with_name(target.name + ".backup")
            backup_tmp = None
            try:
                bfd, btmp_name = tempfile.mkstemp(prefix="yt-dlp.backup.", suffix=".tmp", dir=str(target.parent))
                os.close(bfd)
                backup_tmp = Path(btmp_name)
                shutil.copy2(target, backup_tmp)
                if not backup_tmp.is_file() or backup_tmp.stat().st_size != target.stat().st_size:
                    raise OSError("核心备份文件不完整")
                os.replace(str(backup_tmp), str(backup))
                backup_tmp = None
            except Exception as e:  # noqa: BLE001
                log("update_ytdlp backup failed:", str(e)[:120])
                if backup_tmp is not None:
                    try:
                        backup_tmp.unlink(missing_ok=True)
                    except Exception:  # noqa: BLE001
                        pass
                return {"ok": False, "message": "无法创建核心备份，已取消更新并保留当前版本：" + _redact_text(str(e))[:100]}
            try:
                os.replace(str(tmp), str(target))
            except Exception as e:  # noqa: BLE001
                log("update_ytdlp replace failed:", str(e)[:120])
                rollback_err = None
                need_restore = True
                try:
                    if target.is_file() and backup.is_file() and target.stat().st_size == backup.stat().st_size:
                        if hmac.compare_digest(_sha256_file(target), _sha256_file(backup)):
                            need_restore = False
                except Exception:  # noqa: BLE001
                    need_restore = True
                if need_restore:
                    try:
                        if not backup.is_file():
                            raise FileNotFoundError("备份文件不存在")
                        os.replace(str(backup), str(target))
                    except Exception as re_err:  # noqa: BLE001
                        rollback_err = re_err
                        log("update_ytdlp rollback failed:", str(re_err)[:120])
                if rollback_err is not None:
                    return {
                        "ok": False,
                        "message": (
                            f"替换核心失败且自动回滚失败：{_redact_text(str(e))[:80]}；"
                            f"回滚错误：{_redact_text(str(rollback_err))[:60]}；"
                            f"备份路径：{_redact_text(str(backup))}"
                        ),
                        "backup": str(backup),
                    }
                return {"ok": False, "message": "替换核心失败，已保留原版本：" + _redact_text(str(e))[:100]}
            self._ytdlp_version = new_ver
            return {"ok": True, "updated": True, "message": f"已更新：{cur} → {new_ver}", "version": new_ver}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"更新失败：{_redact_text(str(e))[:120]}"}
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass


JS_API_WHITELIST = (
    "bootstrap", "env_status", "save_last_page", "poll", "parse_url", "cancel_parse", "extract_batch_links", "channel_preview",
    "start_downloads", "pause_job", "resume_job", "stop_live_job", "cancel_job", "dismiss_job",
    "bulk_job_action", "save_settings", "choose_folder", "choose_cookies_file",
    "validate_cookies_file", "open_url", "logout", "set_autostart", "pin_taskbar", "check_update",
    "start_update", "update_poll", "apply_update", "clipboard_peek", "clipboard_dismiss",
    "clipboard_clear_ignored", "clipboard_read", "login_overview", "check_login_health",
    "login_profiles", "switch_profile", "delete_profile", "auto_login", "browser_login_scan",
    "browser_login_baseline", "embedded_login_start",
    "embedded_login_poll", "embedded_login_finish", "embedded_login_cancel", "test_cookies",
    "detect_system_proxy", "test_proxy", "cleanup_cache", "export_diagnostics", "export_settings",
    "import_settings", "reset_settings", "close_action", "open_output_dir", "open_file",
    "reveal_file", "update_ytdlp",
)


class JsApiFacade:
    """Narrow pywebview bridge: exposes only methods explicitly allowed by JS_API_WHITELIST."""

    def __init__(self, api):
        self._api = api


def _make_bridge_method(name):
    def _call(self, *args, **kwargs):
        return getattr(self._api, name)(*args, **kwargs)
    _call.__name__ = name
    _call.__qualname__ = f"JsApiFacade.{name}"
    return _call


for _bridge_name in JS_API_WHITELIST:
    setattr(JsApiFacade, _bridge_name, _make_bridge_method(_bridge_name))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--login-helper":
        return _login_helper_main(sys.argv[2:])

    # Single instance guard: a second launch activates the existing window instead of stacking.
    _mutex = None
    if os.name == "nt":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            _mutex = k32.CreateMutexW(None, False, "Local\\yt-dlp-desktop-single-instance")
            if _mutex and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                k32.CloseHandle(_mutex)
                log("another instance is already running; activating it")
                activated = False
                for attempt in range(3):
                    if _activate_existing_instance():
                        activated = True
                        break
                    if attempt < 2:
                        time.sleep(0.2)
                if activated:
                    return 0
                log("another instance is already running, but failed to activate existing main window")
                _show_single_instance_notice()
                return 1
        except Exception as e:  # noqa: BLE001
            log("single instance mutex init failed:", repr(e))
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("yt-dlp.desktop")
        except Exception as e:  # noqa: BLE001
            log("set AppUserModelID failed:", repr(e))

    # Pre-check WebView2 Runtime availability on Windows before launching UI.
    if os.name == "nt" and not _webview2_runtime_version():
        log("WebView2 runtime not detected; prompting user to install Evergreen runtime")
        _show_webview2_dialog(
            "缺少 Microsoft Edge WebView2 运行时",
            "未检测到 Microsoft Edge WebView2 运行时，无法打开应用界面。\n\n"
            "点击「确定」立即打开微软官方 WebView2 Evergreen 下载页，安装完成后重新启动即可；\n"
            "点击「取消」退出。",
            offer_download=True,
        )
        return 1

    api = Api()
    # Pending profile cleanup from a previous logout: run before WebView2 starts and locks files.
    try:
        marker = DATA_DIR / "webview_clear.pending"
        if marker.is_file():
            for name in ("webview_login", "webview"):
                shutil.rmtree(DATA_DIR / name, ignore_errors=True)
            marker.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        log("webview pending clear failed:", repr(e))
    index = _resource("web/index.html")
    geom = api._settings.get("window_geom") or {}
    monitors = _get_monitor_work_areas()
    clamped = _clamp_window_geom(geom, monitors)
    win_w = clamped["width"]
    win_h = clamped["height"]
    win_x = clamped["x"]
    win_y = clamped["y"]
    min_w = min(MIN_WINDOW_WIDTH, win_w)
    min_h = min(MIN_WINDOW_HEIGHT, win_h)
    create_kwargs = dict(
        url=index.as_uri(),
        js_api=JsApiFacade(api),
        width=win_w,
        height=win_h,
        min_size=(min_w, min_h),
        background_color="#000000" if api._settings.get("theme") == "dark" else "#ffffff",
        text_select=True,
    )
    if win_x is not None and win_y is not None:
        create_kwargs["x"] = win_x
        create_kwargs["y"] = win_y

    def on_closing():
        if getattr(api, "_quitting", False):
            _cleanup_on_exit(api)
            return None
        try:
            w = api._window
            g = {"width": int(w.width), "height": int(w.height)}
            try:
                g["x"] = int(w.x)
                g["y"] = int(w.y)
            except Exception:  # noqa: BLE001
                pass
            if g != api._settings.get("window_geom"):
                api.save_window_geom(g)
        except Exception as e:  # noqa: BLE001
            log("save window_geom on closing failed:", repr(e))
        api._close_action("tray")
        return False

    def on_form_closing(sender, event):
        # WinForms also raises this event on logoff/shutdown. Only intercept a user close.
        if event.Cancel:
            return
        if str(event.CloseReason) != "UserClosing":
            api._quitting = True
        event.Cancel = on_closing() is False

    def attach_close_handler():
        try:
            api._window.native.FormClosing += on_form_closing
        except (AttributeError, TypeError):
            api._window.events.closing += on_closing

    def _post_start():
        try:
            _record_main_hwnd()
        except Exception as e:  # noqa: BLE001
            log("post_start record hwnd failed:", repr(e))
        try:
            api.tray_setup()
        except Exception as e:  # noqa: BLE001
            log("post_start tray_setup failed:", repr(e))
        if os.name == "nt" and not api._quitting:
            try:
                from core.floating_win import EdgeWindow
                api._edge = EdgeWindow(api, log)
                if not api._quitting:
                    api._edge.thread.start()
            except Exception as exc:
                log("floating startup failed:", type(exc).__name__)

    try:
        import webview
        window = webview.create_window(APP_NAME, **create_kwargs)
        api._window = window
        try:
            if os.name == "nt" and hasattr(window.events, "before_show"):
                window.events.before_show += attach_close_handler
            else:
                window.events.closing += on_closing
        except Exception as e:  # noqa: BLE001
            log("attach closing event failed:", repr(e))
        try:
            t = threading.Timer(1.2, _post_start)
            t.daemon = True
            t.start()
        except Exception as e:  # noqa: BLE001
            log("schedule post_start timer failed:", repr(e))
        # Persistent WebView2 profile: keeps the in-app login session between runs.
        webview.start(private_mode=False, storage_path=str(DATA_DIR / "webview"))
    except Exception as e:  # noqa: BLE001
        log("webview start failed:", repr(e))
        api._quitting = True
        _cleanup_on_exit(api)
        _show_webview2_dialog(
            "无法启动应用界面",
            "启动应用窗口失败，可能是系统缺少或损坏了 Microsoft Edge WebView2 运行时。\n\n"
            f"错误信息：{_redact_text(str(e))[:200]}\n\n"
            "点击「确定」打开微软官方 WebView2 Evergreen 下载页，点击「取消」退出。",
            offer_download=True,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
