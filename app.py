# -*- coding: utf-8 -*-
"""yt-dlp desktop - a minimal, self-contained desktop front-end for yt-dlp."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import webbrowser
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path

APP_NAME = "yt-dlp"
APP_VERSION = "1.3.4"
UPDATE_REPO = "HELIX-AISTUDIO/yt-dlp-desktop"
DETACHED_PROCESS = 0x00000008 if os.name == "nt" else 0

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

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
    if getattr(sys, "frozen", False):
        cands += [_app_dir() / "bin", _app_dir() / "_internal" / "bin"]
    cands.append(_app_dir() / "bin")
    for base in (_app_dir(), Path(__file__).resolve().parent):
        try:
            cands.extend([base, *base.parents])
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
FFMPEG_DIR = (FFMPEG.parent if FFMPEG else (YTDLP.parent if YTDLP else ROOT))
def _default_output_dir():
    base = (_app_dir() / "downloads") if _BUNDLED else ((_find_root() or _app_dir()) / "downloads")
    try:
        base.mkdir(parents=True, exist_ok=True)
        probe = base / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return base
    except Exception:  # noqa: BLE001
        fb = Path.home() / "Downloads" / "yt-dlp"
        try:
            fb.mkdir(parents=True, exist_ok=True)
        except Exception:  # noqa: BLE001
            pass
        return fb


DEFAULT_OUTPUT_DIR = _default_output_dir()
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "yt-dlp-desktop"
LEGACY_DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "VideoGrab"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_PATH = DATA_DIR / "settings.json"
UI_STATE_PATH = DATA_DIR / "ui_state.json"
LOG_PATH = DATA_DIR / "app.log"


def _redact_text(text):
    """Mask credentials embedded in proxy URLs and signed query parameters before logging/exporting."""
    t = str(text or "")
    t = re.sub(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)([^:@/\s]+):([^@/\s]+)@", r"\1***:***@", t)
    t = re.sub(r"(?i)([?&](?:token|sign|signature|sig|key|auth|expires|vd_source|ssig|stoken|access_token)=)[^&\s\"']+", r"\1***", t)
    return t


def load_ui_state():
    try:
        if UI_STATE_PATH.is_file():
            data = json.loads(UI_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:  # noqa: BLE001
        pass
    return {}


def save_ui_state(data):
    try:
        UI_STATE_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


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


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def _child_env():
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_capture(args, timeout=60):
    try:
        p = subprocess.run(
            args, capture_output=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW, env=_child_env(),
            encoding="utf-8", errors="replace",
        )
        out = (p.stdout or "") + "\n" + (p.stderr or "")
        return p.returncode, out
    except subprocess.TimeoutExpired:
        return -9, "ERROR: 操作超时（timeout）"
    except Exception as e:  # noqa: BLE001
        return -1, f"ERROR: {e}"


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
    if th and th.startswith("http://"):
        th = "https://" + th[len("http://"):]
    return th or ""


def normalize_url(url):
    url = (url or "").strip().strip('"').strip("'")
    if not url:
        return ""
    m = re.match(r"^(BV[0-9A-Za-z]{10})(\?.*)?$", url)
    if m:
        return "https://www.bilibili.com/video/" + url
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        return url
    if re.match(r"^[\w-]+(\.[\w-]+)+(\S*)$", url):
        return "https://" + url
    return ""


def build_qualities(info):
    formats = info.get("formats") or []
    audio_only = [
        f for f in formats
        if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
    ]
    best_audio = None
    if audio_only:
        best_audio = max(
            audio_only,
            key=lambda a: ((a.get("abr") or 0),
                           (a.get("filesize") or a.get("filesize_approx") or 0),
                           1 if a.get("ext") == "m4a" else 0),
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
        fid = str(best.get("format_id"))
        has_audio = best.get("acodec") not in (None, "none")
        vsize = size_of(best)
        if has_audio:
            selector = f"{fid}/best[height<={h}]/best"
            total = vsize
        elif best_audio:
            selector = f"{fid}+{best_audio['format_id']}/{fid}/best[height<={h}]/best"
            total = (vsize + size_of(best_audio)) if vsize else 0
        else:
            selector = f"{fid}/best[height<={h}]/best"
            total = vsize
        tag = ""
        if h >= 2160:
            tag = " · 4K"
        elif h >= 1440:
            tag = " · 2K"
        parts = [f"{h}p{tag}", codec_label(best.get("vcodec")), (best.get("ext") or "").upper()]
        if total:
            parts.append("≈" + human_size(total))
        options.append({
            "id": f"h{h}",
            "label": " · ".join(p for p in parts if p),
            "height": h,
            "selector": selector,
            "size": int(total or 0),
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
    "max_concurrent": 2,
    "fragments": 8,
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
}


def _normalize_settings(s):
    if s.get("theme") not in ("dark", "light"):
        s["theme"] = "light"
    if s.get("rate_limit") not in ("", "1M", "3M", "5M", "10M"):
        s["rate_limit"] = ""
    s["auto_retry"] = bool(s.get("auto_retry", True))
    s["embed_subs"] = bool(s.get("embed_subs", False))
    sl = str(s.get("sub_langs") or "").strip()[:80]
    s["sub_langs"] = sl or "zh.*,en.*"
    ft = str(s.get("filename_template") or "").strip()[:120]
    s["filename_template"] = ft if ft and "%(" in ft else DEFAULT_SETTINGS["filename_template"]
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
    if migrated:
        save_settings_file(s)
    return s


def save_settings_file(s):
    try:
        tmp = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".tmp")
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS_PATH)
    except Exception as e:  # noqa: BLE001
        log("save settings failed:", e)


ERROR_HINTS = [
    ("could not copy chrome cookie database",
     "浏览器正在运行，Cookie 文件被占用：请关闭浏览器后重试，或改用 cookies.txt 方式。"),
    ("failed to decrypt", "浏览器对 Cookie 做了加密保护，无法直接读取：请改用 cookies.txt 方式。"),
    ("could not find", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("no cookies found", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("failed to get cookies", "读取浏览器 Cookie 失败：请关闭浏览器后重试，或改用 cookies.txt。"),
    ("unsupported url", "该链接不受支持：yt-dlp 没有对应站点的解析器，页面中也没有可抓取的视频流。"),
    ("drm", "该视频受 DRM 版权保护（如流媒体 VIP 正片），无法下载。"),
    ("sign in to confirm", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("please sign in", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("login required", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("sign in if you", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("you need to log in", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("not a bot", "平台要求验证账号：点「一键登录」后再试，或更换网络。"),
    ("private video", "这是私密内容，需要先登录有权限的账号：点「一键登录」后再试。"),
    ("this video is private", "这是私密内容，需要先登录有权限的账号：点「一键登录」后再试。"),
    ("not available in your country", "该内容存在地区限制，请在设置中配置代理后重试。"),
    ("blocked it in your country", "该内容存在地区限制，请在设置中配置代理后重试。"),
    ("video unavailable", "视频不存在、已删除或当前地区不可用。"),
    ("requested format is not available", "所选清晰度不可用，请换一个清晰度或选择「最佳画质（自动）」。"),
    ("http error 403", "服务器拒绝访问（403）：可能需要登录 Cookie，或该链接已失效。"),
    ("http error 429", "请求过于频繁（429），请稍后再试。"),
    ("http error 404", "资源不存在（404）：链接可能已失效。"),
    ("unable to download webpage", "网络请求失败：请检查网络连接，或在设置中填写代理地址。"),
    ("failed to resolve", "无法解析域名：请检查网络连接或代理设置。"),
    ("getaddrinfo failed", "无法解析域名：请检查网络连接或代理设置。"),
    ("timed out", "网络超时：请检查网络连接或在设置中填写代理地址。"),
    ("timeout", "网络超时：请检查网络连接或在设置中填写代理地址。"),
    ("connection refused", "连接被拒绝：请检查网络连接或代理设置。"),
    ("connection reset", "连接被重置：请检查网络连接或代理设置。"),
    ("connection aborted", "连接中断：请检查网络连接或代理设置。"),
    ("proxyerror", "代理连接失败：请检查设置中的代理地址是否正确。"),
    ("unable to connect to proxy", "代理连接失败：请检查设置中的代理地址是否正确。"),
    ("this live event will begin", "直播尚未开始，暂时无法下载。"),
    ("premieres in", "首映尚未开始，暂时无法下载。"),
    ("is not a valid url", "链接格式无效，请输入完整的视频页面链接。"),
]


def classify_error(text):
    raw = strip_ansi(text or "")
    low = raw.lower()
    friendly = ""
    for key, msg in ERROR_HINTS:
        if key in low:
            friendly = msg
            break
    if not friendly:
        friendly = "解析/下载失败，请查看下方详情。"
    kind, action = "other", ""
    if any(k in low for k in ("drm", "protected by drm")):
        kind, action = "drm", ""
    elif any(k in low for k in ("sign in", "login required", "log in", "not a bot", "private video",
                                 "members-only", "members only", "no cookies found", "failed to decrypt", "cookie")):
        kind, action = "login", "login"
    elif any(k in low for k in ("not available in your country", "blocked it in your country", "not available from your location")):
        kind, action = "geo", "proxy"
    elif any(k in low for k in ("http error 429", "too many requests", "rate limit", "rate-limit")):
        kind, action = "rate", "retry"
    elif "unsupported url" in low:
        kind, action = "unsupported", ""
    elif any(k in low for k in ("no space left", "disk full", "not enough space")):
        kind, action = "disk", "settings"
    elif any(k in low for k in ("http error 404", "video unavailable", "removed by the uploader", "has been removed", "does not exist")):
        kind, action = "notfound", ""
    elif any(k in low for k in ("requested format is not available", "no video formats found")):
        kind, action = "format", "retry"
    elif any(k in low for k in ("timed out", "timeout", "unable to download webpage", "failed to resolve",
                                 "getaddrinfo", "connection refused", "connection reset", "connection aborted",
                                 "http error 5", "proxyerror", "unable to connect to proxy", "network is unreachable")):
        kind, action = "network", "retry"
    return {"friendly": friendly, "detail": trim_detail(raw), "kind": kind, "action": action}


def friendly_error(text):
    info = classify_error(text)
    return info["friendly"], info["detail"]


LOGIN_ERROR_KEYS = (
    "sign in to confirm", "please sign in", "login required", "sign in if you", "you need to log in",
    "not a bot", "private video", "this video is private", "could not copy chrome cookie database",
    "failed to decrypt", "could not find", "no cookies found", "failed to get cookies", "cookie database",
)


def is_login_error(text):
    low = strip_ansi(text or "").lower()
    return any(k in low for k in LOGIN_ERROR_KEYS)


def trim_detail(text, limit=700):
    t = strip_ansi(text or "").strip()
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    keep = [ln for ln in lines if ln.startswith(("ERROR", "WARNING"))]
    out = "\n".join(keep[-4:]) if keep else "\n".join(lines[-5:])
    return out[:limit]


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


class DownloadManager:
    def __init__(self, api):
        self.api = api
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self.jobs = {}
        self.order = []
        self.pending = deque()
        self.running = 0
        self._persist_path = DATA_DIR / "jobs.json"
        self._load_history()
        threading.Thread(target=self._schedule_loop, daemon=True).start()

    def _load_history(self):
        try:
            if not self._persist_path.is_file():
                return
            data = json.loads(self._persist_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return
            for raw in data[:60]:
                if not isinstance(raw, dict) or not raw.get("id") or not raw.get("url"):
                    continue
                j = {k: v for k, v in raw.items() if not str(k).startswith("_")}
                if j.get("status") in ("running", "queued"):
                    j["status"] = "paused"
                    j["stage"] = "已中断，可继续下载"
                j.setdefault("error_kind", "")
                j.setdefault("error_action", "")
                j.setdefault("attempts", 0)
                j.setdefault("speed", "")
                j.setdefault("eta", "")
                self.jobs[j["id"]] = j
                self.order.append(j["id"])
        except Exception as e:  # noqa: BLE001
            log("load job history failed:", e)

    def _persist_locked(self):
        try:
            items = []
            for jid in self.order[:60]:
                j = self.jobs.get(jid)
                if j:
                    items.append({k: v for k, v in j.items() if not str(k).startswith("_")})
            tmp = self._persist_path.with_name(self._persist_path.name + ".tmp")
            tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._persist_path)
        except Exception as e:  # noqa: BLE001
            log("persist jobs failed:", str(e)[:80])

    def persist_now(self):
        with self.lock:
            self._persist_locked()

    def pause_all_for_exit(self):
        with self.lock:
            for j in self.jobs.values():
                if j.get("status") == "queued":
                    j["status"] = "paused"
                    j["stage"] = "已中断，可继续下载"
                elif j.get("status") == "running":
                    j["_pause"] = True
            self._persist_locked()

    def has_active(self):
        with self.lock:
            return any(j.get("status") in ("running", "queued") for j in self.jobs.values())

    def active_count(self):
        with self.lock:
            return sum(1 for j in self.jobs.values() if j.get("status") in ("running", "queued"))

    def _max_concurrent(self):
        try:
            return max(1, min(4, int(self.api._settings.get("max_concurrent", 2))))
        except Exception:  # noqa: BLE001
            return 2

    def _schedule_loop(self):
        while True:
            with self.cv:
                while True:
                    while self.pending and self.jobs.get(self.pending[0], {}).get("status") != "queued":
                        self.pending.popleft()
                    if self.pending and self.running < self._max_concurrent():
                        break
                    self.cv.wait(timeout=0.5)
                jid = self.pending.popleft()
                self.running += 1
            threading.Thread(target=self._run_job, args=(jid,), daemon=True).start()

    def add_job(self, spec):
        jid = uuid.uuid4().hex[:10]
        mode = spec.get("mode") if spec.get("mode") in ("video", "audio", "subs", "thumb") else "video"
        default_label = {"audio": "音频", "subs": "仅字幕", "thumb": "仅封面"}.get(mode, "最佳画质")
        job = {
            "id": jid,
            "url": spec.get("url", ""),
            "title": spec.get("title") or "未命名视频",
            "uploader": spec.get("uploader") or "",
            "thumbnail": spec.get("thumbnail") or "",
            "mode": mode,
            "selector": spec.get("selector") or "bv*+ba/b",
            "quality_label": spec.get("quality_label") or default_label,
            "subtitles": bool(spec.get("subtitles")),
            "sections": str(spec.get("sections") or "").strip()[:40],
            "extractor": spec.get("extractor") or "",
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
            "attempts": int(spec.get("attempts") or 0),
            "created": time.time(),
        }
        with self.cv:
            self.jobs[jid] = job
            self.order.insert(0, jid)
            self.pending.append(jid)
            self._persist_locked()
            self.cv.notify_all()
        return jid

    def retry_job(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            if not j:
                return None
            spec = {k: j.get(k) for k in ("url", "title", "uploader", "thumbnail", "mode",
                                          "selector", "quality_label", "subtitles", "sections", "extractor")}
        return self.add_job(spec)

    def cancel_job(self, jid):
        with self.cv:
            job = self.jobs.get(jid)
            if not job:
                return
            if job["status"] == "queued":
                job["status"] = "canceled"
                job["stage"] = ""
                self._persist_locked()
                self.cv.notify_all()
                return
            if job["status"] != "running":
                return
            job["_cancel"] = True
            proc = job.get("_proc")
        if proc is not None:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=10,
                )
            except Exception as e:  # noqa: BLE001
                log("taskkill failed:", e)
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass

    def dismiss_job(self, jid):
        with self.cv:
            job = self.jobs.get(jid)
            if not job:
                return
            if job["status"] in ("running", "queued"):
                job["_remove"] = True
        if job and job["status"] in ("running", "queued"):
            self.cancel_job(jid)
            return
        with self.cv:
            self.jobs.pop(jid, None)
            if jid in self.order:
                self.order.remove(jid)
            self._persist_locked()

    def pause_job(self, jid):
        proc = None
        with self.cv:
            job = self.jobs.get(jid)
            if not job:
                return False
            if job["status"] == "queued":
                job["status"] = "paused"
                job["stage"] = "已暂停"
                self._persist_locked()
                self.cv.notify_all()
                return True
            if job["status"] != "running":
                return False
            job["_pause"] = True
            proc = job.get("_proc")
        if proc is not None:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=10)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        return True

    def resume_job(self, jid):
        with self.cv:
            job = self.jobs.get(jid)
            if not job:
                return False
            if job["status"] not in ("paused", "error", "canceled"):
                return False
            was = job["status"]
            job["status"] = "queued"
            job["stage"] = "排队中…"
            job["error"] = ""
            job["error_kind"] = ""
            job["error_action"] = ""
            job["detail"] = ""
            job["speed"] = ""
            job["eta"] = ""
            if was != "paused":
                job["percent"] = 0.0
                job["downloaded"] = 0
                job["total"] = 0
                job["filepath"] = ""
            job.pop("_cancel", None)
            job.pop("_pause", None)
            job.pop("_remove", None)
            if jid not in self.pending:
                self.pending.appendleft(jid)
            self._persist_locked()
            self.cv.notify_all()
        return True

    def _auto_requeue(self, jid):
        with self.cv:
            job = self.jobs.get(jid)
            if not job or job.get("status") != "error" or job.get("_remove"):
                return
            job["attempts"] = int(job.get("attempts") or 0) + 1
            job["status"] = "queued"
            job["stage"] = "自动重试中…"
            job["error"] = ""
            job["error_kind"] = ""
            job["error_action"] = ""
            job["_auto"] = True
            if jid not in self.pending:
                self.pending.appendleft(jid)
            self._persist_locked()
            self.cv.notify_all()

    def bulk_action(self, action):
        count = 0
        with self.lock:
            jobs = list(self.jobs.values())
        if action == "pause_all":
            for j in jobs:
                if j["status"] in ("running", "queued") and self.pause_job(j["id"]):
                    count += 1
        elif action == "resume_all":
            for j in jobs:
                if j["status"] == "paused" and self.resume_job(j["id"]):
                    count += 1
        elif action == "retry_failed":
            for j in jobs:
                if j["status"] == "error" and self.resume_job(j["id"]):
                    count += 1
        elif action == "clear_failed":
            for j in jobs:
                if j["status"] in ("error", "canceled"):
                    self.dismiss_job(j["id"])
                    count += 1
        elif action == "clear_finished":
            count = self.clear_finished()
        with self.lock:
            self._persist_locked()
        return count

    def clear_finished(self):
        n = 0
        with self.cv:
            for jid in list(self.order):
                j = self.jobs.get(jid)
                if j and j["status"] == "done" and not j.get("_remove"):
                    self.jobs.pop(jid, None)
                    self.order.remove(jid)
                    n += 1
            self._persist_locked()
        return n

    def kill_all(self):
        with self.lock:
            procs = [j.get("_proc") for j in self.jobs.values() if j.get("_proc")]
        for p in procs:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                               capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=8)
            except Exception:  # noqa: BLE001
                pass

    def _run_job(self, jid):
        job = self.jobs.get(jid)
        if not job:
            with self.cv:
                self.running = max(0, self.running - 1)
                self.cv.notify_all()
            return
        proc = None
        try:
            cmd = self.api.build_download_cmd(job)
            log("RUN", subprocess.list2cmdline(cmd))
            with self.lock:
                if job["status"] != "queued" or job.get("_remove"):
                    return
                job["status"] = "running"
                job["stage"] = "正在连接…"
                job["started"] = time.time()
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=CREATE_NO_WINDOW, env=_child_env(),
            )
            with self.lock:
                job["_proc"] = proc
            tail = deque(maxlen=40)
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, ""):
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                tail.append(line)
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
                            if job["stage"] != "正在下载…":
                                job["stage"] = "正在下载…"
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
            notify = None
            retry_delay = 0
            with self.lock:
                if job.get("_pause"):
                    job["status"] = "paused"
                    job["stage"] = "已暂停"
                    job["speed"] = ""
                    job["eta"] = ""
                elif job.get("_cancel"):
                    job["status"] = "canceled"
                    job["stage"] = ""
                elif rc == 0:
                    job["status"] = "done"
                    job["percent"] = 100.0
                    job["stage"] = ""
                    job["speed"] = ""
                    job["eta"] = ""
                    job["finished"] = time.time()
                    notify = ("下载完成", job.get("title") or "")
                else:
                    cls = classify_error("\n".join(tail))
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
                    if auto and cls["kind"] in ("network", "rate", "other") and attempts < 2:
                        retry_delay = 3 * (attempts + 1)
                        job["status"] = "error"
                        job["error"] = cls["friendly"]
                        job["stage"] = f"{retry_delay} 秒后自动重试（第 {attempts + 1} 次）"
                    else:
                        job["status"] = "error"
                        job["error"] = cls["friendly"]
                        job["stage"] = ""
                        notify = ("下载失败", job["error"])
                self._persist_locked()
            if notify:
                try:
                    self.api._tray_notify(notify[0], notify[1])
                except Exception:  # noqa: BLE001
                    pass
            if retry_delay and not job.get("_remove") and not job.get("_cancel"):
                threading.Timer(retry_delay, self._auto_requeue, args=(jid,)).start()
        except Exception as e:  # noqa: BLE001
            log("job exception:", repr(e))
            with self.lock:
                job["status"] = "error"
                job["error"] = "下载过程出现异常：" + str(e)
                job["detail"] = repr(e)
                job["error_kind"] = "other"
                job["error_action"] = ""
                job["stage"] = ""
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            with self.cv:
                job.pop("_proc", None)
                if job.get("_remove"):
                    self.jobs.pop(jid, None)
                    if jid in self.order:
                        self.order.remove(jid)
                self.running = max(0, self.running - 1)
                self._persist_locked()
                self.cv.notify_all()

    def snapshot(self):
        with self.lock:
            jobs = []
            for jid in self.order[:80]:
                j = self.jobs.get(jid)
                if not j:
                    continue
                jobs.append({k: v for k, v in j.items() if not k.startswith("_")})
            queued = sum(1 for i in self.pending if self.jobs.get(i, {}).get("status") == "queued")
            active = sum(1 for j in self.jobs.values() if j.get("status") in ("running", "queued"))
            return {"jobs": jobs, "queued": queued, "running": self.running, "active": active}


def _latest_ytdlp_version():
    import urllib.request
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


def _download_file(url, dest, attempts=2):
    import urllib.request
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
            if size < 1_000_000:
                last_err = RuntimeError("下载的文件过小")
                continue
            return True, None
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(0.5)
    # fallback: curl.exe (bundled with Windows 10 1803+ / 11)
    curl = None
    for cand in (shutil.which("curl"), str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe")):
        if cand and Path(cand).is_file():
            curl = cand
            break
    if curl:
        for _ in range(2):
            try:
                p = subprocess.run(
                    [curl, "-fsSL", "--retry", "2", "--connect-timeout", "20", "--max-time", "300", "-o", dest, url],
                    capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=320,
                )
                if p.returncode == 0 and Path(dest).is_file() and Path(dest).stat().st_size > 1_000_000:
                    return True, None
                last_err = RuntimeError(f"curl 退出码 {p.returncode}")
            except Exception as e:  # noqa: BLE001
                last_err = e
    return False, last_err


# ============================================================
# In-app login: dedicated WebView2 window + tiny CDP client
# ============================================================
EMBED_LOGIN = {
    "哔哩哔哩": (["SESSDATA"], ["bilibili.com"]),
    "YouTube": (["LOGIN_INFO", "SAPISID", "__Secure-3PSID"], ["youtube.com", "google.com"]),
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


def _pick_port():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port
    except Exception:  # noqa: BLE001
        return 0


class _MiniWS:
    """Minimal RFC6455 client, enough for localhost Chrome DevTools Protocol calls."""

    def __init__(self, url, timeout=8):
        if not url.startswith("ws://"):
            raise RuntimeError("unsupported ws url")
        hostport, path = url[5:].split("/", 1)
        host, port = hostport.split(":")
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


def _write_cookies_file(cookies, dest):
    """Write CDP cookies as a Netscape cookies.txt that yt-dlp understands."""
    lines = ["# Netscape HTTP Cookie File", "# This file is generated by yt-dlp desktop. Do not edit.", ""]
    seen = set()
    for c in cookies or []:
        name = str(c.get("name") or "").strip()
        value = str(c.get("value") or "")
        domain = str(c.get("domain") or "").strip()
        if not name or not domain:
            continue
        path = str(c.get("path") or "/") or "/"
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
        value = value.replace("\t", " ").replace("\r", "").replace("\n", "")
        lines.append(f"{prefix}{domain}\t{sub}\t{path}\t{secure}\t{exp}\t{name}\t{value}")
    Path(dest).write_text("\n".join(lines) + "\n", encoding="utf-8")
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
    "pearvideo.com", "miaopai.com",
)
_MEDIA_EXTS = (".mp4", ".m3u8", ".webm", ".flv", ".mkv", ".mov", ".ts")
_URL_RE = re.compile(r"https?://[^\s<>\"'，。；！？、）】》\[\]]+")
_BV_RE = re.compile(r"\b(BV[0-9A-Za-z]{10})\b")
_CLIP_ALIASES = {
    "b23.tv": "哔哩哔哩", "bili2233.cn": "哔哩哔哩", "bilibili.tv": "哔哩哔哩", "youtu.be": "YouTube",
    "v.douyin.com": "抖音", "xhslink.com": "小红书", "t.co": "X（Twitter）", "vm.tiktok.com": "TikTok",
    "vt.tiktok.com": "TikTok", "fb.watch": "Facebook", "redd.it": "Reddit", "b23.wtf": "哔哩哔哩",
}


def _url_host(url):
    try:
        from urllib.parse import urlparse
        return (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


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
    for m in _BV_RE.finditer(text or ""):
        bv = m.group(1)
        if bv in seen_bv:
            continue
        seen_bv.add(bv)
        u = "https://www.bilibili.com/video/" + bv
        if u not in seen:
            seen.add(u)
            urls.append(u)
        if len(urls) >= limit:
            break
    return urls


def _read_clipboard_text():
    """Read CF_UNICODETEXT from the Windows clipboard (called only while the window is focused)."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.CloseClipboard.restype = ctypes.c_int
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int
        for _ in range(4):
            if user32.OpenClipboard(None):
                try:
                    h = user32.GetClipboardData(13)  # CF_UNICODETEXT
                    if not h:
                        return ""
                    ptr = kernel32.GlobalLock(h)
                    if not ptr:
                        return ""
                    try:
                        text = ctypes.wstring_at(ptr)
                    finally:
                        kernel32.GlobalUnlock(h)
                    return (text or "")[:6000]
                finally:
                    user32.CloseClipboard()
            time.sleep(0.06)
    except Exception:  # noqa: BLE001
        return ""
    return ""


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


def _ensure_shortcuts():
    exe = _app_exe()
    if not exe:
        return
    marker = DATA_DIR / "shortcut_target.txt"
    try:
        last = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
    except Exception:  # noqa: BLE001
        last = ""
    try:
        if (not _START_MENU_LNK.is_file()) or last.lower() != exe.lower():
            _create_shortcut(_START_MENU_LNK, exe)
            marker.write_text(exe, encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log("ensure shortcuts failed:", e)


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


def _pin_via_ipinnedlist():
    """Pin the Start Menu shortcut via the undocumented IPinnedList3 interface.
    Works on Windows builds that still allow it; silently no-ops on hardened Windows 11 builds."""
    import ctypes
    import ctypes.wintypes as wt
    import uuid
    from ctypes import c_void_p, byref, POINTER, Structure, c_ubyte

    class GUID(Structure):
        _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", c_ubyte * 8)]

        def __init__(self, s):
            super().__init__()
            u = uuid.UUID(s.strip("{}"))
            b = u.bytes
            self.Data1 = u.time_low
            self.Data2 = u.time_mid
            self.Data3 = u.time_hi_version
            for i in range(8):
                self.Data4[i] = b[8 + i]

    ole32 = ctypes.WinDLL("ole32")
    shell32 = ctypes.WinDLL("shell32")
    ole32.CoInitializeEx(None, 0x2)
    p = c_void_p()
    ole32.CoCreateInstance.argtypes = [c_void_p, c_void_p, wt.DWORD, c_void_p, POINTER(c_void_p)]
    hr = ole32.CoCreateInstance(
        byref(GUID("{90AA3A4E-1CBA-4233-B8BB-535773D48449}")), None, 0x17,
        byref(GUID("{0DD79AE2-D156-45D4-9EEB-3B549769E940}")), byref(p),
    )
    if hr != 0 or not p.value:
        return False
    vtbl = ctypes.cast(p, POINTER(POINTER(c_void_p))).contents
    shell32.ILCreateFromPathW.restype = c_void_p
    shell32.ILCreateFromPathW.argtypes = [wt.LPCWSTR]
    pidl = shell32.ILCreateFromPathW(str(_START_MENU_LNK))
    if not pidl:
        return False
    F_IS = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_void_p)
    F_MOD = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_void_p, c_void_p, ctypes.c_int)

    def _call(idx, *args):
        return ctypes.WINFUNCTYPE(ctypes.c_long, *([c_void_p] * len(args)))(vtbl[idx])(p, *args)

    try:
        is_pinned = F_IS(vtbl[9])
        if is_pinned(p, pidl) == 0:
            return True
        modify = F_MOD(vtbl[16])
        modify(p, None, pidl, 34)
        time.sleep(0.7)
        return is_pinned(p, pidl) == 0
    finally:
        try:
            shell32.ILFree(c_void_p(pidl))
        except Exception:  # noqa: BLE001
            pass


def _auto_pin_taskbar():
    """Default behaviour: pin yt-dlp to the taskbar automatically (no user switch)."""
    exe = _app_exe()
    if not exe or _taskbar_pinned():
        return
    try:
        _ensure_shortcuts()
    except Exception:  # noqa: BLE001
        pass
    ok = False
    try:
        ok = _pin_via_ipinnedlist()
    except Exception as e:  # noqa: BLE001
        log("auto pin (ipinnedlist) failed:", str(e)[:140])
    if not ok:
        try:
            start_q = "'" + str(_START_MENU_LNK).replace("'", "''") + "'"
            ps = (
                "$ErrorActionPreference='SilentlyContinue';"
                "$sh=New-Object -ComObject Shell.Application;"
                f"$f=$sh.Namespace((Split-Path {start_q}));"
                "$i=$f.ParseName('yt-dlp.lnk');"
                "$i.InvokeVerb('taskbarpin')"
            )
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
            time.sleep(1.0)
            ok = _taskbar_pinned()
        except Exception:  # noqa: BLE001
            pass
    log("auto pin taskbar:", "ok" if ok else "not allowed by this Windows build")


# ============================================================
# Cloud self-update (GitHub repo manifest + release assets)
# ============================================================
def _ver_key(v):
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _update_manifest_urls():
    urls = [
        f"https://github.com/{UPDATE_REPO}/releases/latest/download/version.json",
        f"https://raw.githubusercontent.com/{UPDATE_REPO}/main/version.json",
        f"https://cdn.jsdelivr.net/gh/{UPDATE_REPO}@latest/version.json",
        f"https://cdn.jsdelivr.net/gh/{UPDATE_REPO}@main/version.json",
    ]
    override = (os.environ.get("YTDLP_UPDATE_MANIFEST_URL") or "").strip()
    if override:
        urls.insert(0, override)
    return urls


def _curl_exe():
    for cand in (shutil.which("curl"), shutil.which("curl.exe")):
        if cand:
            return cand
    cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    return str(cand) if cand.is_file() else ""


def _curl_bytes(url, timeout=8, max_bytes=512 * 1024):
    """Fetch a small URL with the system curl.exe (schannel TLS is more reliable than OpenSSL on some networks)."""
    curl = _curl_exe()
    if not curl:
        return b""
    try:
        p = subprocess.run(
            [curl, "-fsSL", "--connect-timeout", "4", "--max-time", str(max(4, min(timeout, 8))),
             "-A", f"yt-dlp-desktop/{APP_VERSION}", url],
            capture_output=True, timeout=timeout + 6, creationflags=CREATE_NO_WINDOW,
        )
        if p.returncode == 0 and p.stdout and len(p.stdout) <= max_bytes:
            return p.stdout
    except Exception as e:  # noqa: BLE001
        log("curl fetch failed:", str(e)[:80])
    return b""


def _urllib_bytes(url, timeout=4, max_bytes=512 * 1024):
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": f"yt-dlp-desktop/{APP_VERSION}",
            "Cache-Control": "no-cache", "Pragma": "no-cache",
        })
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(max_bytes + 1)
        return raw if len(raw) <= max_bytes else b""
    except Exception as e:  # noqa: BLE001
        log("urllib fetch failed:", str(e)[:90])
        return b""


def _fetch_update_manifest():
    """Fetch the newest manifest: curl.exe first (fast schannel TLS), urllib as fallback.
    Order: GitHub release asset -> raw main -> jsDelivr. Stops after a short time budget."""
    last_err = "network unavailable"
    urls = _update_manifest_urls()
    t0 = time.time()
    for _pass in range(2):
        for url in urls:
            if time.time() - t0 > 14:
                return None, last_err
            raw = _curl_bytes(url, timeout=7) or _urllib_bytes(url, timeout=4)
            if not raw:
                continue
            try:
                data = json.loads(raw.decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                last_err = "invalid manifest"
                continue
            if isinstance(data, dict) and data.get("version"):
                return data, url
            last_err = "invalid manifest"
    return None, last_err


def _http_download(url, progress=None, timeout=600, max_bytes=160 * 1024 * 1024, expected_size=0):
    """Download the update zip. Prefers curl.exe (file-size polling for progress); urllib fallback."""
    tmp_dir = DATA_DIR / "updates"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / "_download.tmp"
    curl = _curl_exe()
    if curl:
        try:
            if tmp.exists():
                tmp.unlink()
            proc = subprocess.Popen(
                [curl, "-fsSL", "--connect-timeout", "10", "--max-time", str(timeout), "--retry", "2",
                 "-A", f"yt-dlp-desktop/{APP_VERSION}", "-o", str(tmp), url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
            )
            t0 = time.time()
            last_size = -1
            while proc.poll() is None:
                if time.time() - t0 > timeout + 15:
                    proc.kill()
                    break
                if progress and tmp.is_file():
                    got = tmp.stat().st_size
                    if got != last_size:
                        last_size = got
                        progress(got, expected_size or got)
                time.sleep(0.35)
            rc = proc.returncode
            if rc == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                size = tmp.stat().st_size
                if size > max_bytes:
                    raise RuntimeError("更新包超过大小限制")
                if progress:
                    progress(size, expected_size or size)
                data = tmp.read_bytes()
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
                return data
            log("curl download unsuccessful (rc=%s), trying urllib" % rc)
        except Exception as e:  # noqa: BLE001
            log("curl download failed:", str(e)[:100])
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:  # noqa: BLE001
                pass
    req = urllib.request.Request(url, headers={
        "User-Agent": f"yt-dlp-desktop/{APP_VERSION}",
        "Cache-Control": "no-cache",
    })
    with urllib.request.urlopen(req, timeout=25) as r:
        total = int(r.headers.get("Content-Length") or 0) or expected_size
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
        return b"".join(chunks)


def _pending_update_guard(api):
    """If an update was applied but the app version did not change, stop re-prompting that version."""
    try:
        pf = DATA_DIR / "updates" / "pending_version.txt"
        if not pf.is_file():
            return
        pending = pf.read_text(encoding="utf-8", errors="replace").strip()
        try:
            pf.unlink()
        except Exception:  # noqa: BLE001
            pass
        if pending and _ver_key(pending) > _ver_key(APP_VERSION):
            log("pending update did not change app version:", pending)
            s = dict(api._settings)
            s["update_skipped_version"] = pending
            api._settings = s
            save_settings_file(s)
            api._set_update(phase="error", message=f"更新后版本未变化（仍为 v{APP_VERSION}），已暂停对该版本的更新提示。")
    except Exception as e:  # noqa: BLE001
        log("pending update guard failed:", str(e)[:100])


def _activate_existing_instance():
    try:
        import ctypes
        user32 = ctypes.windll.user32
        found = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, lparam):
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if "yt-dlp" in (buf.value or ""):
                        found.append(hwnd)
            return True

        user32.EnumWindows(EnumProc(_cb), 0)
        for hwnd in found:
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


class Api:
    def __init__(self):
        self._window = None
        self._cdp_port = 0
        self._login_state = None
        self._login_lock = threading.RLock()
        self._clip_ignored = set()
        self._clip_session_ignored = set()
        self._update_lock = threading.RLock()
        self._update_state = {"phase": "idle"}
        self._settings = load_settings()
        self._runtimes = detect_runtimes()
        self._ytdlp_version = ""
        self._ffmpeg_version = ""
        if bool(YTDLP):
            code, out = run_capture([str(YTDLP), "--version"], timeout=20)
            self._ytdlp_version = strip_ansi(out).strip().splitlines()[-1].strip() if code == 0 and out.strip() else ""
        ffmpeg = FFMPEG if (FFMPEG and FFMPEG.is_file()) else None
        if ffmpeg:
            code, out = run_capture([str(ffmpeg), "-version"], timeout=15)
            first = strip_ansi(out).strip().splitlines()[0] if out.strip() else ""
            m = re.search(r"ffmpeg version (\S+)", first)
            self._ffmpeg_version = m.group(1).split("-")[0] if m else first[:30]
        self._platforms = self._load_platforms()
        self._extractors = self._load_extractors()
        self._manager = DownloadManager(self)
        self._tray = None
        self._quitting = False
        try:
            self._migrate_login_profiles()
        except Exception as e:  # noqa: BLE001
            log("migrate login profiles error:", str(e)[:100])
        _pending_update_guard(self)
        threading.Thread(target=self._delayed_cleanup, daemon=True).start()

    def _delayed_cleanup(self):
        try:
            time.sleep(25)
            upd = DATA_DIR / "updates"
            if not upd.exists():
                return
            now = time.time()
            for pth in list(upd.iterdir()):
                try:
                    if pth.name == "pending_version.txt":
                        continue
                    if now - pth.stat().st_mtime < 3600:
                        continue
                    if pth.is_dir():
                        shutil.rmtree(pth, ignore_errors=True)
                    else:
                        pth.unlink(missing_ok=True)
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
    def net_args(self, s=None):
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
        proxy = (s.get("proxy") or "").strip()
        if proxy:
            args += ["--proxy", proxy]
        for rt in self._runtimes:
            args += ["--js-runtimes", f"{rt['name']}:{rt['path']}"]
        args += ["--ffmpeg-location", str(FFMPEG_DIR)]
        return args

    def build_download_cmd(self, job):
        s = self._settings
        out_dir = Path(s.get("output_dir") or DEFAULT_OUTPUT_DIR)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            log("mkdir output failed:", e)
        try:
            frag = max(1, min(32, int(s.get("fragments") or 8)))
        except Exception:  # noqa: BLE001
            frag = 8
        args = [
            str(YTDLP), "--ignore-config", "--encoding", "utf-8",
            "--newline", "--progress", "--no-simulate",
            "--progress-template",
            "download:@PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|"
            "%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s",
            "--print", "after_move:@FILE|%(filepath)s",
            "-P", str(out_dir),
            "-o", str(s.get("filename_template") or "%(uploader).40B - %(title).150B.%(ext)s"),
            "--no-playlist", "--http-chunk-size", "10M",
            "--concurrent-fragments", str(frag),
            "--retries", "10", "--fragment-retries", "10", "--socket-timeout", "20",
            "--no-mtime",
        ]
        rl = str(s.get("rate_limit") or "").strip()
        if rl:
            args += ["--limit-rate", rl]
        args += self.net_args(s)
        mode = job.get("mode") or "video"
        langs = str(s.get("sub_langs") or "zh.*,en.*").strip() or "zh.*,en.*"
        sections = str(job.get("sections") or "").strip()
        sec_ok = bool(sections and re.match(r"^\d{1,2}(:\d{2}){1,2}\s*-\s*\d{1,2}(:\d{2}){1,2}$", sections))
        if mode == "subs":
            args += ["--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", langs, "--convert-subs", "srt"]
        elif mode == "thumb":
            args += ["--skip-download", "--write-thumbnail", "--convert-thumbnails", "jpg"]
        elif mode == "audio":
            afmt = s.get("audio_format", "mp3")
            if afmt == "m4a":
                args += ["-f", "ba[ext=m4a]/ba/b", "-x", "--audio-format", "m4a"]
            else:
                args += ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "0"]
            if s.get("embed_thumbnail", True):
                args += ["--embed-thumbnail"]
            if sec_ok:
                args += ["--download-sections", "*" + re.sub(r"\s+", "", sections), "--force-keyframes-at-cuts"]
        else:
            args += ["-f", job.get("selector") or "bv*+ba/b", "--merge-output-format", "mp4"]
            if sec_ok:
                args += ["--download-sections", "*" + re.sub(r"\s+", "", sections), "--force-keyframes-at-cuts"]
            if job.get("subtitles") or s.get("subtitles"):
                args += ["--write-subs", "--write-auto-subs", "--sub-langs", langs, "--convert-subs", "srt"]
                if s.get("embed_subs"):
                    args += ["--embed-subs"]
        args += ["--", job["url"]]
        return args

    # ---------- job controls / bulk ----------
    def pause_job(self, job_id):
        return {"ok": bool(self._manager.pause_job(job_id))}

    def resume_job(self, job_id):
        return {"ok": bool(self._manager.resume_job(job_id))}

    def bulk_job_action(self, action):
        n = self._manager.bulk_action(str(action or ""))
        return {"ok": True, "count": int(n or 0)}

    def clipboard_read(self):
        return {"ok": True, "text": _read_clipboard_text()}

    # ---------- network / settings utilities ----------
    def test_proxy(self, proxy=None):
        proxy = str(proxy if proxy is not None else (self._settings.get("proxy") or "")).strip()
        if not proxy:
            return {"ok": False, "message": "未设置代理"}
        curl = _curl_exe()
        if not curl:
            return {"ok": False, "message": "测试需要系统 curl，当前不可用"}
        try:
            t0 = time.time()
            p = subprocess.run([curl, "-sS", "-o", os.devnull, "-w", "%{http_code}", "-x", proxy,
                                "--connect-timeout", "6", "--max-time", "10", "https://www.youtube.com/generate_204"],
                               capture_output=True, timeout=14, creationflags=CREATE_NO_WINDOW)
            code = (p.stdout or b"").decode("utf-8", "replace").strip()
            cost = time.time() - t0
            if p.returncode == 0 and code in ("200", "204", "301", "302"):
                return {"ok": True, "message": f"代理可用 · {int(cost * 1000)} ms"}
            err = (p.stderr or b"").decode("utf-8", "replace").strip()[:80]
            return {"ok": False, "message": "代理连接失败" + (f"：{err}" if err else "")}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "代理测试失败：" + str(e)[:60]}

    def reset_settings(self):
        keep = ("cookie_mode", "browser", "cookies_file", "cookie_snapshot", "login_origin", "profiles", "active_profiles")
        s = dict(DEFAULT_SETTINGS)
        for k in keep:
            if k in self._settings:
                s[k] = self._settings[k]
        s["output_dir"] = self._settings.get("output_dir") or str(DEFAULT_OUTPUT_DIR)
        s["onboarded"] = True
        s = _normalize_settings(s)
        self._settings = s
        save_settings_file(s)
        with self._manager.cv:
            self._manager.cv.notify_all()
        return {"ok": True, "settings": s}

    def cleanup_cache(self):
        freed = 0
        removed = 0
        upd = DATA_DIR / "updates"
        try:
            if upd.exists():
                for pth in list(upd.iterdir()):
                    try:
                        if pth.is_dir():
                            for f in pth.rglob("*"):
                                if f.is_file():
                                    freed += f.stat().st_size
                            shutil.rmtree(pth, ignore_errors=True)
                        else:
                            freed += pth.stat().st_size
                            pth.unlink(missing_ok=True)
                        removed += 1
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        for name in ("app.log.1", "app.log.2"):
            f = DATA_DIR / name
            if f.is_file():
                try:
                    freed += f.stat().st_size
                    f.unlink()
                    removed += 1
                except Exception:  # noqa: BLE001
                    pass
        return {"ok": True, "message": f"已清理 {removed} 项 · {max(1, freed // 1024)} KB"}

    def export_diagnostics(self):
        try:
            import webview
            import zipfile
            path = self._window.create_file_dialog(
                webview.SAVE_DIALOG, save_filename=f"yt-dlp-diagnostics-{datetime.now():%Y%m%d-%H%M%S}.zip",
                file_types=("ZIP (*.zip)", "所有文件 (*.*)"),
            )
            if isinstance(path, (list, tuple)):
                path = path[0] if path else ""
            if not path:
                return {"ok": False, "message": "已取消"}
            safe = {k: v for k, v in self._settings.items() if k not in ("proxy", "clip_ignored", "handled_urls")}
            if safe.get("cookies_file"):
                safe["cookies_file"] = Path(str(safe["cookies_file"])).name
            safe["cookie_snapshot"] = "***" if safe.get("cookie_snapshot") else ""
            info = {
                "app_version": APP_VERSION, "frozen": bool(getattr(sys, "frozen", False)),
                "ytdlp_version": self._ytdlp_version, "ffmpeg_version": self._ffmpeg_version,
                "runtimes": self._runtimes, "jobs": self._manager.snapshot(),
                "settings": safe,
            }
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                for lf in (LOG_PATH, LOG_PATH.with_name(LOG_PATH.name + ".1"), LOG_PATH.with_name(LOG_PATH.name + ".2")):
                    if lf.is_file():
                        try:
                            txt = _redact_text(lf.read_text(encoding="utf-8", errors="replace"))
                        except Exception:  # noqa: BLE001
                            txt = ""
                        z.writestr(lf.name, txt)
                z.writestr("info.json", json.dumps(info, ensure_ascii=False, indent=2))
            return {"ok": True, "path": str(path), "message": "诊断包已导出"}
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
            data = {k: v for k, v in self._settings.items() if k not in ("clip_ignored", "handled_urls")}
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return {"ok": True, "message": "设置已导出"}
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
                    "login_origin", "browser", "onboarded", "schema_version", "window_geom", "clip_ignored", "handled_urls")
            upd = {k: data[k] for k in DEFAULT_SETTINGS if k in data and k not in skip}
            saved = self.save_settings(upd)["settings"]
            return {"ok": True, "message": "设置已导入", "settings": saved}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "导入失败：" + str(e)[:80]}

    # ---------- login health & multi-account profiles ----------
    def _http_get_json(self, url, cookie_header="", timeout=10):
        curl = _curl_exe()
        if curl:
            try:
                cmd = [curl, "-fsSL", "--connect-timeout", "5", "--max-time", str(timeout), "-A",
                       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"]
                if cookie_header:
                    cmd += ["-H", f"Cookie: {cookie_header}"]
                cmd.append(url)
                p = subprocess.run(cmd, capture_output=True, timeout=timeout + 6, creationflags=CREATE_NO_WINDOW)
                if p.returncode == 0 and p.stdout:
                    return json.loads(p.stdout.decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                pass
        try:
            hdrs = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
            if cookie_header:
                hdrs["Cookie"] = cookie_header
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read(512 * 1024).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            return None

    def _platform_account(self, platform_name, cookies):
        if platform_name == "哔哩哔哩":
            pairs = [f"{c['name']}={c['value']}" for c in cookies
                     if _domain_matches(c.get("domain", ""), ["bilibili.com"])
                     and c.get("name") in ("SESSDATA", "bili_jct", "DedeUserID")]
            if not any(p.startswith("SESSDATA=") for p in pairs):
                return {"checked": True, "valid": False, "account": ""}
            data = self._http_get_json("https://api.bilibili.com/x/web-interface/nav", "; ".join(pairs))
            if isinstance(data, dict):
                d = data.get("data") or {}
                if data.get("code") == 0 and d.get("isLogin"):
                    return {"checked": True, "valid": True, "account": str(d.get("uname") or "")}
                if data.get("code") in (-101, -111):
                    return {"checked": True, "valid": False, "account": ""}
            return {"checked": False, "valid": None, "account": ""}
        return {"checked": False, "valid": None, "account": ""}

    def check_login_health(self):
        cookies = self._snapshot_cookies()
        out = {}
        for name in EMBED_LOGIN:
            if not any(_domain_matches(c.get("domain", ""), EMBED_LOGIN[name][1]) for c in cookies):
                continue
            try:
                ok, _n = self._embedded_check(cookies, name)
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                continue
            out[name] = self._platform_account(name, cookies)
        return {"ok": True, "platforms": out}

    def _safe_pid(self, platform_name):
        m = {"哔哩哔哩": "bilibili", "抖音": "douyin", "小红书": "xhs", "微博": "weibo", "YouTube": "youtube",
             "TikTok": "tiktok", "X（Twitter）": "x", "Instagram": "ig", "Facebook": "fb",
             "Niconico": "nico", "网易云音乐": "netease", "QQ音乐": "qqmusic"}
        return m.get(platform_name) or "plat"

    def _save_platform_profile(self, platform_name, cookies, label=""):
        spec = EMBED_LOGIN.get(platform_name)
        if not spec:
            return None
        subset = [c for c in cookies if _domain_matches(c.get("domain", ""), spec[1])]
        if not subset:
            return None
        pdir = DATA_DIR / "profiles"
        pdir.mkdir(parents=True, exist_ok=True)
        existing = list((self._settings.get("profiles") or {}).get(platform_name) or [])
        pid = "p" + str(int(time.time() * 1000))[-8:]
        label = (label or "").strip() or "账号"
        prof = {"id": pid, "label": label[:24], "saved_at": datetime.now().strftime("%m-%d %H:%M"), "cookies": subset}
        (pdir / f"{self._safe_pid(platform_name)}_{pid}.json").write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
        existing = [p for p in existing if p.get("id") != pid] + [{"id": pid, "label": prof["label"], "saved_at": prof["saved_at"]}]
        profiles = dict(self._settings.get("profiles") or {})
        profiles[platform_name] = existing[-6:]
        active = dict(self._settings.get("active_profiles") or {})
        active[platform_name] = pid
        self.save_settings({"profiles": profiles, "active_profiles": active})
        return pid

    def _load_profile_cookies(self, platform_name, profile_id):
        f = DATA_DIR / "profiles" / f"{self._safe_pid(platform_name)}_{profile_id}.json"
        try:
            return json.loads(f.read_text(encoding="utf-8")).get("cookies") or []
        except Exception:  # noqa: BLE001
            return []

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
                f = DATA_DIR / "profiles" / f"{self._safe_pid(name)}_{p['id']}.json"
                if f.is_file():
                    items.append({"id": p["id"], "label": p.get("label") or "账号", "saved_at": p.get("saved_at") or "",
                                  "active": (active.get(name) or (plist[-1]["id"] if plist else "")) == p["id"]})
            if items:
                out.append({"platform": name, "profiles": items})
        return {"ok": True, "platforms": out}

    def switch_profile(self, platform_name, profile_id):
        profiles = self._settings.get("profiles") or {}
        if not any(p.get("id") == profile_id for p in (profiles.get(platform_name) or [])):
            return {"ok": False, "message": "账号不存在"}
        active = dict(self._settings.get("active_profiles") or {})
        active[platform_name] = profile_id
        self.save_settings({"active_profiles": active})
        saved = self._rebuild_snapshot_from_profiles()
        return {"ok": True, "settings": saved, "overview": self.login_overview()}

    def delete_profile(self, platform_name, profile_id):
        profiles = {k: list(v) for k, v in (self._settings.get("profiles") or {}).items()}
        plist = profiles.get(platform_name) or []
        profiles[platform_name] = [p for p in plist if p.get("id") != profile_id]
        active = dict(self._settings.get("active_profiles") or {})
        if active.get(platform_name) == profile_id:
            active[platform_name] = (profiles[platform_name][-1]["id"] if profiles[platform_name] else "")
        try:
            (DATA_DIR / "profiles" / f"{self._safe_pid(platform_name)}_{profile_id}.json").unlink(missing_ok=True)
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
                pdir = DATA_DIR / "profiles"
                pdir.mkdir(parents=True, exist_ok=True)
                prof = {"id": pid, "label": label[:24], "saved_at": datetime.now().strftime("%m-%d %H:%M"), "cookies": subset}
                (pdir / f"{self._safe_pid(name)}_{pid}.json").write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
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

    def tray_setup(self):
        if self._tray is not None:
            return True
        try:
            import pystray
            img = self._tray_image()
            if img is None:
                return False

            def _show(icon=None, item=None):
                try:
                    self._window.show()
                    self._window.restore()
                except Exception:  # noqa: BLE001
                    pass

            def _quit(icon=None, item=None):
                self._close_action("quit")

            menu = pystray.Menu(
                pystray.MenuItem("显示主窗口", _show, default=True),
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
                if clean.get("width", 0) >= 900 and clean.get("height", 0) >= 600:
                    self.save_settings({"window_geom": clean})
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True}

    def close_action(self, action):
        return self._close_action(action)

    def _close_action(self, action):
        action = str(action or "").strip().lower()
        if action == "tray":
            try:
                self._window.hide()
            except Exception:  # noqa: BLE001
                pass
            self._tray_notify("yt-dlp 仍在后台运行", "下载将在后台继续，点击托盘图标恢复窗口")
            return {"ok": True}
        if action == "quit":
            self._quitting = True
            try:
                self._manager.pause_all_for_exit()
                self._manager.persist_now()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._tray_stop()
            except Exception:  # noqa: BLE001
                pass

            def _do():
                time.sleep(0.15)
                try:
                    self.embedded_login_cancel()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self._manager.kill_all()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self._window.destroy()
                except Exception:  # noqa: BLE001
                    os._exit(0)

            threading.Thread(target=_do, daemon=True).start()
            return {"ok": True}
        return {"ok": True}

    # ---------- API exposed to JS ----------
    def bootstrap(self):
        return {
            "app": {"name": APP_NAME, "version": APP_VERSION},
            "root": str(ROOT),
            "ytdlp_ok": bool(YTDLP),
            "ytdlp_version": self._ytdlp_version,
            "ffmpeg_ok": bool(FFMPEG and FFMPEG.is_file()),
            "ffmpeg_version": self._ffmpeg_version,
            "runtimes": self._runtimes,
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
        return self._manager.snapshot()

    def parse_url(self, url):
        if not bool(YTDLP):
            return {"ok": False, "error": "未找到 yt-dlp.exe，无法解析。", "detail": f"期望位置：{YTDLP}"}
        url = normalize_url(url)
        if not url:
            return {"ok": False, "error": "请输入有效的视频链接（以 http:// 或 https:// 开头，或直接粘贴 B 站 BV 号）。", "detail": ""}
        cmd = [str(YTDLP), "--ignore-config", "--encoding", "utf-8", "-J", "--flat-playlist", "--playlist-end", "100",
               "--no-warnings", *self.net_args(), url]
        log("PARSE", url)
        code, out = run_capture(cmd, timeout=180)
        info = None
        text = strip_ansi(out)
        start = text.find("{")
        if start >= 0:
            try:
                info = json.loads(text[start:])
            except Exception:  # noqa: BLE001
                info = None
        if not isinstance(info, dict):
            cls = classify_error(text)
            friendly, detail, kind, action = cls["friendly"], cls["detail"], cls["kind"], cls["action"]
            login = is_login_error(text) or kind == "login"
            if code == -9:
                friendly = "解析超时：请检查网络或代理设置后重试。"
                login = False
                kind, action = "network", "retry"
            return {"ok": False, "error": friendly, "detail": detail, "login": login,
                    "error_kind": kind, "error_action": action}
        if info.get("_type") in ("playlist", "multi_video"):
            return self._parse_playlist(info, url)
        return self._parse_video(info, url)

    def _parse_playlist(self, info, url):
        entries = []
        for idx, e in enumerate(info.get("entries") or []):
            if not e:
                continue
            u = e.get("url") or e.get("webpage_url")
            if not u and e.get("id") and e.get("ie_key"):
                u = e.get("id")
            if not u:
                continue
            th = e.get("thumbnail")
            if not th and e.get("thumbnails"):
                th = e["thumbnails"][-1].get("url")
            if th and th.startswith("http://"):
                th = "https://" + th[len("http://"):]
            entries.append({
                "url": u,
                "title": e.get("title") or "未命名视频",
                "uploader": e.get("uploader") or e.get("channel") or "",
                "duration": e.get("duration"),
                "duration_text": fmt_duration(e.get("duration")),
                "thumbnail": th or "",
                "index": idx + 1,
            })
        if not entries:
            return {"ok": False, "error": "该列表中没有可下载的视频条目（可能是频道主页/纯列表页）。", "detail": ""}
        total = info.get("playlist_count") or info.get("n_entries") or len(entries)
        return {
            "ok": True,
            "kind": "playlist",
            "title": info.get("title") or "播放列表 / 合集",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "count": len(entries),
            "total": total,
            "truncated": bool(total and total > len(entries)),
            "entries": entries,
            "qualities": PLAYLIST_QUALITIES,
            "extractor": info.get("extractor_key") or info.get("extractor") or "",
        }

    def _parse_video(self, info, url):
        ext_key = info.get("extractor_key") or info.get("extractor") or ""
        s = self._settings
        qualities = build_qualities(info)
        # Login is only suggested for platforms that need it to unlock their highest quality.
        hint_plat = self._login_platform_for_extractor(ext_key)
        login_hint = False
        if hint_plat:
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
            "url": info.get("webpage_url") or url,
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
        ids = []
        for it in items:
            if not isinstance(it, dict) or not it.get("url"):
                continue
            ids.append(self._manager.add_job(it))
        if not ids:
            return {"ok": False, "error": "没有可下载的任务。"}
        return {"ok": True, "ids": ids}

    def cancel_job(self, job_id):
        self._manager.cancel_job(job_id)
        return {"ok": True}

    def retry_job(self, job_id):
        jid = self._manager.retry_job(job_id)
        return {"ok": bool(jid), "id": jid}

    def dismiss_job(self, job_id):
        self._manager.dismiss_job(job_id)
        return {"ok": True}

    def clear_finished(self):
        self._manager.clear_finished()
        return {"ok": True}

    def save_settings(self, new_settings):
        s = dict(self._settings)
        if isinstance(new_settings, dict):
            for k in DEFAULT_SETTINGS:
                if k in new_settings:
                    s[k] = new_settings[k]
        try:
            s["max_concurrent"] = max(1, min(4, int(s.get("max_concurrent", 2))))
        except Exception:  # noqa: BLE001
            s["max_concurrent"] = 2
        try:
            s["fragments"] = max(1, min(32, int(s.get("fragments", 8))))
        except Exception:  # noqa: BLE001
            s["fragments"] = 8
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
        s["proxy"] = (s.get("proxy") or "").strip()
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
        s = _normalize_settings(s)
        self._settings = s
        save_settings_file(s)
        with self._manager.cv:
            self._manager.cv.notify_all()
        return {"ok": True, "settings": s}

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
        info, src = _fetch_update_manifest()
        if not info:
            log("check_update failed:", src)
            return {"ok": False, "current": APP_VERSION,
                    "message": "检查更新失败：当前网络无法访问 GitHub，稍后会自动重试。"}
        latest = str(info.get("version") or "").strip()
        has_update = _ver_key(latest) > _ver_key(APP_VERSION)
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

    def start_update(self):
        with self._update_lock:
            st = self._update_state
            if st.get("phase") in ("checking", "downloading", "verifying", "extracting", "ready"):
                return {"ok": True}
            self._update_state = {"phase": "checking", "message": "正在获取最新版本信息…"}
        if not getattr(sys, "frozen", False):
            self._set_update(phase="error", message="当前是源码调试模式，仅正式版支持一键自动更新。")
            return {"ok": False, "message": "当前是源码调试模式，仅正式版支持一键自动更新。"}
        threading.Thread(target=self._update_worker, daemon=True).start()
        return {"ok": True}

    def _update_worker(self):
        try:
            info, _src = _fetch_update_manifest()
            if not info:
                self._set_update(phase="error", message="检查更新失败：网络不可用或仓库暂未发布版本。")
                return
            latest = str(info.get("version") or "").strip()
            if _ver_key(latest) <= _ver_key(APP_VERSION):
                self._set_update(phase="uptodate", version=latest, message=f"已是最新版本 v{APP_VERSION}。")
                return
            url = str(info.get("update_url") or "").strip()
            if not url:
                self._set_update(phase="error", message="更新清单缺少 update_url，无法自动更新（可前往 GitHub Releases 手动下载）。")
                return
            up_dir = DATA_DIR / "updates"
            up_dir.mkdir(parents=True, exist_ok=True)
            zip_path = up_dir / f"update-{latest}.zip"
            total_hint = int(info.get("update_size") or 0)
            self._set_update(phase="downloading", version=latest, percent=0, downloaded=0, total=total_hint,
                             message=f"正在下载 v{latest} 更新包…")

            def _prog(got, total):
                with self._update_lock:
                    st = dict(self._update_state)
                    tot = total or st.get("total") or total_hint or 1
                    st.update(phase="downloading", downloaded=got, total=tot,
                              percent=min(99, int(got * 100 / max(1, tot))))
                    self._update_state = st

            data = _http_download(url, progress=_prog, timeout=480, expected_size=total_hint)
            if not data:
                self._set_update(phase="error", message="下载更新包失败（内容为空）。")
                return
            zip_path.write_bytes(data)
            want_sha = str(info.get("sha256") or "").lower().strip()
            if want_sha:
                self._set_update(phase="verifying", version=latest, percent=100, message="正在校验更新包…")
                got_sha = hashlib.sha256(data).hexdigest().lower()
                if got_sha != want_sha:
                    self._set_update(phase="error", message="更新包校验失败（sha256 不匹配），已取消更新。")
                    return
            stage = up_dir / f"stage-{latest}"
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir(parents=True, exist_ok=True)
            self._set_update(phase="extracting", version=latest, percent=100, message="正在解压更新包…")
            try:
                with zipfile.ZipFile(zip_path) as zf:
                    zf.extractall(stage)
            except Exception as e:  # noqa: BLE001
                self._set_update(phase="error", message="更新包解压失败：" + str(e)[:100])
                return
            root = stage
            if not (root / "yt-dlp.exe").is_file():
                cands = [p.parent for p in root.rglob("yt-dlp.exe")]
                if cands:
                    root = cands[0]
            if not (root / "yt-dlp.exe").is_file() or not (root / "_internal").is_dir():
                self._set_update(phase="error", message="更新包内容不完整（缺少 yt-dlp.exe 或 _internal）。")
                return
            vfile = root / "version.txt"
            if vfile.is_file():
                pkg_ver = vfile.read_text(encoding="utf-8", errors="replace").strip().lstrip("vV")
                if pkg_ver and _ver_key(pkg_ver) != _ver_key(latest):
                    self._set_update(phase="error", message=f"更新包版本不一致（包内 v{pkg_ver} ≠ 清单 v{latest}），已取消更新。")
                    return
            self._set_update(phase="ready", version=latest, percent=100, stage=str(root),
                             message=f"v{latest} 已就绪，正在重启更新…")
        except Exception as e:  # noqa: BLE001
            self._set_update(phase="error", message="更新失败：" + str(e)[:120])

    def update_poll(self):
        with self._update_lock:
            return dict(self._update_state)

    def apply_update(self):
        with self._update_lock:
            st = dict(self._update_state)
        if st.get("phase") != "ready" or not st.get("stage"):
            return {"ok": False, "message": "更新尚未就绪，请先下载更新包。"}
        exe = _app_exe()
        if not exe:
            return {"ok": False, "message": "仅正式版支持自动更新。"}
        stage = Path(st["stage"])
        app_dir = Path(exe).parent
        up_dir = DATA_DIR / "updates"
        script = up_dir / "apply_update.ps1"
        logf = up_dir / "apply_update.log"

        def q(p):
            return str(p).replace("'", "''")

        ps_template = """$ErrorActionPreference = 'Stop'
$log = '@LOG@'
function Log($m) { try { Add-Content -LiteralPath $log -Value ("[" + (Get-Date -Format 'HH:mm:ss') + "] " + $m) -Encoding UTF8 } catch {} }
try {
  $proc = Get-Process -Id @PID@ -ErrorAction SilentlyContinue
  if ($proc) { $proc.WaitForExit(20000) | Out-Null }
  Start-Sleep -Milliseconds 700
  $appDir = '@APPDIR@'
  $stage = '@STAGE@'
  $exe = '@EXE@'
  $oldInt = Join-Path $appDir '_internal'
  $bakInt = Join-Path $appDir '_internal.bak'
  $newInt = Join-Path $stage '_internal'
  $newExe = Join-Path $stage 'yt-dlp.exe'
  $keepBin = Join-Path $appDir '_bin_keep'
  $movedOld = $false
  $keptBin = $false
  $swapped = $false
  Log "replacing from $stage"
  try {
    if (Test-Path -LiteralPath $bakInt) { Remove-Item -LiteralPath $bakInt -Recurse -Force }
    if (Test-Path -LiteralPath $keepBin) { Remove-Item -LiteralPath $keepBin -Recurse -Force }
    $oldBin = Join-Path $oldInt 'bin'
    if (Test-Path -LiteralPath $oldBin) { Move-Item -LiteralPath $oldBin -Destination $keepBin -Force; $keptBin = $true }
    if (Test-Path -LiteralPath $oldInt) { Move-Item -LiteralPath $oldInt -Destination $bakInt -Force; $movedOld = $true }
    Move-Item -LiteralPath $newInt -Destination $oldInt -Force
    if ($keptBin -and (Test-Path -LiteralPath $keepBin)) {
      $destBin = Join-Path $oldInt 'bin'
      if (Test-Path -LiteralPath $destBin) { Remove-Item -LiteralPath $destBin -Recurse -Force -ErrorAction SilentlyContinue }
      Move-Item -LiteralPath $keepBin -Destination $destBin -Force
    }
    Copy-Item -LiteralPath $newExe -Destination $exe -Force
    $swapped = $true
    Log "replaced ok; launching"
    Start-Process -FilePath $exe -WorkingDirectory $appDir
    Log "launched"
    Start-Sleep -Milliseconds 1500
    if ($movedOld -and (Test-Path -LiteralPath $bakInt)) { Remove-Item -LiteralPath $bakInt -Recurse -Force -ErrorAction SilentlyContinue }
  } catch {
    Log ("ERR: " + $_.Exception.Message)
    if (-not $swapped) {
      try {
        if (Test-Path -LiteralPath $oldInt) { Remove-Item -LiteralPath $oldInt -Recurse -Force -ErrorAction SilentlyContinue }
        if ($movedOld -and (Test-Path -LiteralPath $bakInt)) { Move-Item -LiteralPath $bakInt -Destination $oldInt -Force; Log "rolled back" }
        if ($keptBin -and (Test-Path -LiteralPath $keepBin)) {
          $destBin = Join-Path $oldInt 'bin'
          if (-not (Test-Path -LiteralPath $destBin)) { Move-Item -LiteralPath $keepBin -Destination $destBin -Force }
        }
      } catch { Log ("ROLLBACK ERR: " + $_.Exception.Message) }
    }
    try { Start-Process -FilePath $exe -WorkingDirectory $appDir } catch {}
  }
} catch {
  Log ("FATAL: " + $_.Exception.Message)
}
"""
        ps_code = (ps_template.replace("@LOG@", q(logf)).replace("@PID@", str(os.getpid()))
                   .replace("@APPDIR@", q(app_dir)).replace("@STAGE@", q(stage)).replace("@EXE@", q(exe)))
        try:
            (up_dir / "pending_version.txt").write_text(str(st.get("version") or ""), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        try:
            script.write_text(ps_code, encoding="utf-8-sig")
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "写入更新脚本失败：" + str(e)[:80]}
        try:
            subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "启动更新脚本失败：" + str(e)[:80]}

        def _quit():
            time.sleep(0.6)
            try:
                self._manager.pause_all_for_exit()
            except Exception:  # noqa: BLE001
                pass
            try:
                self.embedded_login_cancel()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._manager.kill_all()
            except Exception:  # noqa: BLE001
                pass
            try:
                if self._tray is not None:
                    self._tray_stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                if self._window is not None:
                    self._window.destroy()
                    return
            except Exception:  # noqa: BLE001
                pass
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
        for g in self._platforms.get("groups", []):
            for it in g.get("items", []):
                toks = []
                dom = (it.get("domain") or "").lower()
                toks += [t.strip() for t in re.split(r"[/,，、\s]+", dom) if "." in t]
                toks += [str(x).lower() for x in it.get("match", [])]
                for t in toks:
                    if t and t in host and len(t) > best_len:
                        best = it
                        best_len = len(t)
        return best

    def extract_batch_links(self, text):
        all_urls = _extract_supported_links(text or "", limit=2000)
        if not all_urls:
            return {"ok": False, "urls": [], "count": 0, "total": 0, "truncated": False,
                    "message": "没有识别到支持的视频链接：请粘贴包含视频链接的网页文本或链接，或直接粘贴 B 站 BV 号。"}
        urls = all_urls[:30]
        return {"ok": True, "urls": urls, "count": len(urls), "total": len(all_urls),
                "truncated": len(all_urls) > len(urls)}

    def clipboard_peek(self):
        """Only called by the UI while its window is visible & focused, so copying links in the
        background never pops anything up."""
        text = _read_clipboard_text()
        if not text or not text.strip():
            return {"ok": False}
        urls = _extract_supported_links(text, limit=30)
        if not urls:
            return {"ok": False}
        sig = urls[0] + "|" + str(len(urls))
        ignored = set(self._settings.get("clip_ignored") or []) | self._clip_ignored
        if sig in ignored or sig in self._clip_session_ignored:
            return {"ok": False, "ignored": True}
        if len(urls) == 1 and urls[0] in set(self._settings.get("handled_urls") or []):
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
            ign = list(self._settings.get("clip_ignored") or [])
            if mode == "ignore" and k:
                self._clip_ignored.add(k)
                if k not in ign:
                    ign.append(k)
            ign = ign[-60:]
            hl = list(self._settings.get("handled_urls") or [])
            if isinstance(urls, list):
                for u in urls:
                    u = str(u or "").strip()
                    if u and u not in hl:
                        hl.append(u)
            hl = hl[-120:]
            self._settings["clip_ignored"] = ign
            self._settings["handled_urls"] = hl
            save_settings_file(self._settings)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True}

    def clipboard_clear_ignored(self):
        self._clip_session_ignored.clear()
        self._clip_ignored.clear()
        self._settings["clip_ignored"] = []
        self._settings["handled_urls"] = []
        save_settings_file(self._settings)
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

    def reveal_file(self, path):
        try:
            if path and Path(path).exists():
                subprocess.Popen(f'explorer /select,"{path}"', creationflags=CREATE_NO_WINDOW)
                return True
        except Exception as e:  # noqa: BLE001
            log("reveal_file failed:", e)
        return self.open_output_dir()

    def _probe_browser_cookies(self, browser_id):
        """Use yt-dlp itself to verify cookies can be read from a browser, exporting them to a temp file."""
        probe = "https://www.bilibili.com/video/BV1GJ411x7h7"
        export_tmp = DATA_DIR / "cookies.probe.txt"
        try:
            export_tmp.unlink(missing_ok=True)
        except OSError:
            pass
        cmd = [
            str(YTDLP), "--ignore-config", "--encoding", "utf-8", "-v", "--simulate",
            "--cookies-from-browser", browser_id, "--cookies", str(export_tmp),
            "--socket-timeout", "15", "--retries", "1", "--print", "%(id)s", probe,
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
            return {"ok": True, "code": "ok", "cookies": count, "export": str(export_tmp) if exported else ""}
        try:
            export_tmp.unlink(missing_ok=True)
        except OSError:
            pass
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

    def auto_login(self, platform=None):
        """One-click login helper: try every readable installed browser, snapshot its cookies and adopt it.
        When platform is given, only accept a snapshot that actually contains that platform's login cookie."""
        target = str(platform or "").strip()
        if not YTDLP:
            return {"ok": False, "code": "no_ytdlp", "message": "未找到 yt-dlp 核心组件，无法读取登录态。", "settings": self._settings}
        infos = browsers_info()
        installed = [b for b in infos if b["installed"]]
        if not installed:
            return {
                "ok": False, "code": "no_browser",
                "message": "没有检测到可用的浏览器（Edge / Chrome / Firefox 等）。可以改用 cookies.txt 文件方式。",
                "settings": self._settings,
            }
        errors = []
        for b in installed:
            if b["running"] and not b["readable_while_running"]:
                continue
            res = self._probe_browser_cookies(b["id"])
            if res.get("ok"):
                snapshot = ""
                exp = res.get("export") or ""
                exported = _read_cookie_file(exp) if exp else []
                if not exported:
                    errors.append((b["name"], "no_cookies", ""))
                    continue
                if target in EMBED_LOGIN:
                    try:
                        ok_t, _nt = self._embedded_check(exported, target)
                    except Exception:  # noqa: BLE001
                        ok_t = False
                    if not ok_t:
                        errors.append((b["name"], "target_missing", ""))
                        try:
                            Path(exp).unlink(missing_ok=True)
                        except OSError:
                            pass
                        continue
                elif not target:
                    found_any = False
                    for _nm in EMBED_LOGIN:
                        try:
                            if self._embedded_check(exported, _nm)[0]:
                                found_any = True
                                break
                        except Exception:  # noqa: BLE001
                            pass
                    if not found_any:
                        errors.append((b["name"], "no_cookies", ""))
                        try:
                            Path(exp).unlink(missing_ok=True)
                        except OSError:
                            pass
                        continue
                if exp and Path(exp).is_file():
                    try:
                        snap_path = DATA_DIR / "cookies.txt"
                        shutil.copy2(exp, snap_path)
                        snapshot = str(snap_path)
                    except Exception as e:  # noqa: BLE001
                        log("save cookie snapshot failed:", e)
                    try:
                        Path(exp).unlink(missing_ok=True)
                    except OSError:
                        pass
                saved = self.save_settings({
                    "cookie_mode": "browser", "browser": b["id"], "cookie_snapshot": snapshot,
                    "login_origin": "browser",
                })["settings"]
                msg = f"已从 {b['name']} 读取到登录态"
                if res.get("cookies"):
                    msg += f"（{res['cookies']} 条 Cookie）"
                msg += "，高清与会员内容现在可以下载了。"
                return {
                    "ok": True, "code": "ok", "browser": b["id"], "browser_name": b["name"],
                    "cookies": res.get("cookies"), "snapshot": bool(snapshot),
                    "message": msg, "settings": saved,
                }
            errors.append((b["name"], res.get("code"), res.get("detail", "")))
        blocked = [b for b in installed if b["running"] and not b["readable_while_running"]]
        if blocked:
            names = "、".join(b["name"] for b in blocked)
            return {
                "ok": False, "code": "browser_running",
                "running": [{"id": b["id"], "name": b["name"]} for b in blocked],
                "message": f"{names} 正在运行，Cookie 文件被浏览器锁住了。关闭 {names} 的所有窗口后，再点一次即可。",
                "settings": self._settings,
            }
        if any(code == "target_missing" for _, code, _ in errors):
            who = target or "已登录平台"
            return {
                "ok": False, "code": "platform_not_found",
                "message": f"浏览器里没有找到 {who} 的登录 Cookie：请确认已在浏览器中登录 {who} 后再试一次。",
                "settings": self._settings,
            }
        if any(code == "decrypt_failed" for _, code, _ in errors):
            return {
                "ok": False, "code": "decrypt_failed",
                "message": "浏览器对 Cookie 做了加密保护，无法直接读取。请点下方的「改用 cookies.txt 文件」。",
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
    def _cdp_simple(self, method, params=None, timeout=6):
        import urllib.request
        port = self._cdp_port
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
            ws = None
            try:
                ws = _MiniWS(t["webSocketDebuggerUrl"], timeout=timeout)
                return ws.call(method, params, timeout=timeout)
            except Exception as e:  # noqa: BLE001
                log("cdp call failed:", method, str(e)[:120])
            finally:
                if ws:
                    ws.close()
        return None

    def _embedded_cookies(self):
        res = self._cdp_simple("Network.getAllCookies")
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

    def _close_login_window(self):
        s = self._login_state
        w = s.get("window") if s else None
        if w is not None:
            s["window"] = None
            try:
                w.destroy()
            except Exception as e:  # noqa: BLE001
                log("destroy login window failed:", str(e)[:120])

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
        self.embedded_login_cancel()
        s = {"platform": platform_name, "result": None, "closed": False, "stop": False,
             "started": time.time(), "window": None, "domain_cookies": 0}
        self._login_state = s
        try:
            import webview
            w = webview.create_window(
                f"登录 · {platform_name} — yt-dlp",
                url=plat["login_url"], width=1040, height=780, min_size=(880, 600),
                background_color="#ffffff", text_select=True,
            )
        except Exception as e:  # noqa: BLE001
            log("embedded login window failed:", e)
            s["result"] = {"ok": False, "code": "window_failed", "message": "打开登录窗口失败：" + str(e)[:120]}
            s["closed"] = True
            return {"ok": False, "message": s["result"]["message"]}
        if w is None:
            s["result"] = {"ok": False, "code": "window_failed", "message": "打开登录窗口失败，请重试。"}
            s["closed"] = True
            return {"ok": False, "message": s["result"]["message"]}
        s["window"] = w

        def _on_closed(*_a):
            s["closed"] = True

        try:
            w.events.closed += _on_closed
        except Exception as e:  # noqa: BLE001
            log("bind login window closed failed:", e)
        threading.Thread(target=self._login_monitor, args=(s,), daemon=True).start()
        return {"ok": True}

    def _login_monitor(self, s):
        platform = s["platform"]
        while not s["stop"] and self._login_state is s:
            cookies = self._embedded_cookies()
            if cookies is not None:
                ok, n = self._embedded_check(cookies, platform)
                s["domain_cookies"] = max(s.get("domain_cookies", 0), n)
                if ok:
                    with self._login_lock:
                        if s.get("result") is not None:
                            return
                        self._embedded_success(s, cookies, platform)
                    return
            if s.get("closed"):
                cookies = self._embedded_cookies()
                if cookies is not None and not s["stop"]:
                    ok, n = self._embedded_check(cookies, platform)
                    s["domain_cookies"] = max(s.get("domain_cookies", 0), n)
                    if ok:
                        with self._login_lock:
                            if s.get("result") is None:
                                self._embedded_success(s, cookies, platform)
                        return
                with self._login_lock:
                    if s.get("result") is None:
                        s["result"] = {"ok": False, "code": "closed",
                                       "message": f"登录窗口已关闭，但还没有检测到 {platform} 的登录状态（没有找到登录 Cookie）。点「重新打开登录窗口」再试一次即可。"}
                s["stop"] = True
                return
            time.sleep(1.0)

    def _embedded_success(self, s, cookies, platform):
        snap = DATA_DIR / "cookies.txt"
        try:
            probe = self._platform_account(platform, cookies)
            label = (probe.get("account") or "").strip() or "账号"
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
        s["result"] = {
            "ok": True, "code": "ok", "cookies": n, "browser_name": f"{platform} · 应用内登录",
            "message": f"已登录 {platform}（{n} 条 Cookie）",
            "settings": saved,
        }
        s["stop"] = True
        self._close_login_window()
        return s["result"]

    def embedded_login_poll(self):
        s = self._login_state
        if not s:
            return {"open": False, "result": None, "domain_cookies": 0, "waiting": False, "settings": self._settings}
        res = s.get("result")
        return {
            "open": bool(not s.get("closed") and res is None),
            "result": res,
            "domain_cookies": s.get("domain_cookies", 0),
            "waiting": bool(res is None),
            "settings": self._settings,
        }

    def embedded_login_finish(self):
        s = self._login_state
        if not s or s.get("result") is not None:
            res = (s or {}).get("result")
            if res and res.get("ok"):
                return res
            return {"ok": False, "code": "not_open", "message": "登录窗口已关闭，请点「重新打开登录窗口」再试一次。"}
        cookies = self._embedded_cookies()
        if cookies is None:
            return {"ok": False, "code": "read_failed", "keep_open": True,
                    "message": "暂时读取不到登录窗口的数据，请稍等两秒再点一次；仍然不行可以点下方「用系统浏览器登录（备选）」。"}
        platform = s["platform"]
        ok, n = self._embedded_check(cookies, platform)
        s["domain_cookies"] = n
        if ok:
            with self._login_lock:
                if s.get("result") is None:
                    self._embedded_success(s, cookies, platform)
            return s.get("result") or {"ok": False, "code": "error", "message": "登录状态保存失败，请重试。"}
        return {
            "ok": False, "code": "not_logged_in", "keep_open": not s.get("closed"),
            "message": f"还没有检测到 {platform} 的登录状态：请确认已在登录窗口中完成登录（例如扫码后等待页面跳转），然后再点一次。",
        }

    def embedded_login_cancel(self):
        s = self._login_state
        if s:
            s["stop"] = True
            self._close_login_window()
            if s.get("result") is None:
                s["result"] = {"ok": False, "code": "canceled", "message": "已取消登录。"}
        self._login_state = None
        return {"ok": True}

    def logout(self):
        try:
            self.embedded_login_cancel()
        except Exception:  # noqa: BLE001
            pass
        try:
            snap = self._settings.get("cookie_snapshot") or ""
            if snap and Path(snap).parent == DATA_DIR:
                Path(snap).unlink(missing_ok=True)
            cf = self._settings.get("cookies_file") or ""
            if self._settings.get("login_origin") == "embedded" and cf and Path(cf).parent == DATA_DIR:
                Path(cf).unlink(missing_ok=True)
        except OSError:
            pass
        try:
            self._cdp_simple("Network.clearBrowserCookies", timeout=5)
        except Exception:  # noqa: BLE001
            pass
        try:
            shutil.rmtree(DATA_DIR / "profiles", ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
        saved = self.save_settings({"cookie_mode": "none", "cookie_snapshot": "", "login_origin": "",
                                    "profiles": {}, "active_profiles": {}})["settings"]
        return {"ok": True, "settings": saved}

    def test_cookies(self):
        s = self._settings
        if not bool(YTDLP):
            return {"ok": False, "message": "未找到 yt-dlp.exe。"}
        mode = s.get("cookie_mode")
        if mode == "none":
            return {"ok": False, "message": "当前未启用登录态：请先在上方选择「读取浏览器登录态」或「cookies.txt 文件」。"}
        if mode == "file" and not Path(s.get("cookies_file") or "").is_file():
            return {"ok": False, "message": "还没有选择有效的 cookies.txt 文件。"}
        probe = "https://www.bilibili.com/video/BV1GJ411x7h7"
        cmd = [str(YTDLP), "--ignore-config", "--encoding", "utf-8", "--simulate", "--print", "%(resolution)s|%(title).40s",
               *self.net_args(s), probe]
        code, out = run_capture(cmd, timeout=100)
        text = strip_ansi(out)
        low = text.lower()
        bad = ("could not copy chrome cookie database", "failed to decrypt", "could not find",
               "no cookies found", "failed to get cookies", "cookie database", "unable to open database")
        if any(p in low for p in bad):
            friendly, detail = friendly_error(text)
            return {"ok": False, "message": friendly, "detail": detail}
        if code == 0:
            result = ""
            for line in text.splitlines():
                ln = line.strip()
                if "|" in ln and not ln.startswith(("[", "WARNING", "ERROR", "Deprecated")):
                    result = ln
            res = result.split("|")[0].strip() if result else ""
            src = f"已读取 {BROWSER_LABELS.get(s.get('browser'), s.get('browser'))} Cookie" if mode == "browser" else "已使用 cookies.txt"
            return {"ok": True, "message": f"登录态可用！B 站测试视频当前最高解析到 {res or '成功'}（{src}）。", "resolution": res}
        friendly, detail = friendly_error(text)
        return {"ok": False, "message": friendly, "detail": detail}

    def update_ytdlp(self):
        if not bool(YTDLP):
            return {"ok": False, "message": "未找到 yt-dlp.exe。"}
        try:
            if self._manager.has_active():
                return {"ok": False, "message": "有下载任务进行中，请稍后再更新 yt-dlp 核心。"}
        except Exception:  # noqa: BLE001
            pass
        cur = self._ytdlp_version or ""
        latest, err = _latest_ytdlp_version()
        if not latest:
            return {"ok": False, "message": f"检查更新失败（无法获取版本信息）：{err}"}
        if latest == cur:
            return {"ok": True, "updated": False, "message": f"yt-dlp 已是最新版本（{cur}）。", "version": cur}
        url = f"https://github.com/yt-dlp/yt-dlp/releases/download/{latest}/yt-dlp.exe"
        tmp = DATA_DIR / "yt-dlp.update.exe"
        try:
            last_err = None
            new_ver = ""
            for _ in range(3):
                ok, derr = _download_file(url, str(tmp), attempts=2)
                if not ok:
                    last_err = derr
                    continue
                code, out = run_capture([str(tmp), "--version"], timeout=30)
                new_ver = strip_ansi(out).strip() if code == 0 else ""
                if new_ver and new_ver.startswith(latest.split(".")[0]):
                    break
                new_ver = ""
                last_err = "更新包校验失败"
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
            if not new_ver:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
                return {"ok": False, "message": f"更新包下载不完整或校验失败，已保留当前版本。（{last_err}）"}
            try:
                shutil.copy2(YTDLP, DATA_DIR / "yt-dlp.exe.backup")
            except Exception:  # noqa: BLE001
                pass
            shutil.copy2(tmp, YTDLP)
            tmp.unlink(missing_ok=True)
            self._ytdlp_version = new_ver
            return {"ok": True, "updated": True, "message": f"已更新：{cur} → {new_ver}", "version": new_ver}
        except Exception as e:  # noqa: BLE001
            try:
                tmp.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            return {"ok": False, "message": f"更新失败：{e}"}


def main():
    import webview

    # Single instance guard: a second launch activates the existing window instead of stacking.
    _mutex = None
    try:
        import ctypes
        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\yt-dlp-desktop-single-instance")
        if _mutex and ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            log("another instance is already running; activating it")
            _activate_existing_instance()
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("yt-dlp.desktop")
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        try:
            _ensure_shortcuts()
        except Exception as e:  # noqa: BLE001
            log("ensure shortcuts error:", e)

        def _pin_later():
            time.sleep(1.4)
            try:
                _auto_pin_taskbar()
            except Exception as e:  # noqa: BLE001
                log("auto pin error:", e)

        threading.Thread(target=_pin_later, daemon=True).start()
    api = Api()
    # Local debugging port lets us read cookies from the in-app login window via CDP.
    port = _pick_port()
    if port:
        try:
            webview.settings["REMOTE_DEBUGGING_PORT"] = port
            api._cdp_port = port
            log("CDP debugging port:", port)
        except Exception as e:  # noqa: BLE001
            log("set REMOTE_DEBUGGING_PORT failed:", e)
            api._cdp_port = 0
    index = _resource("web/index.html")
    geom = api._settings.get("window_geom") or {}
    win_w = 1260
    win_h = 860
    win_x = None
    win_y = None
    try:
        gw = int(geom.get("width") or 0)
        gh = int(geom.get("height") or 0)
        if gw >= 1040 and gh >= 720:
            win_w, win_h = min(gw, 5000), min(gh, 3500)
        gx, gy = geom.get("x"), geom.get("y")
        if gx is not None and gy is not None:
            import ctypes
            user32 = ctypes.windll.user32
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            gx, gy = int(gx), int(gy)
            if -gw + 200 < gx < sw - 160 and -40 < gy < sh - 120:
                win_x, win_y = gx, gy
    except Exception:  # noqa: BLE001
        pass
    create_kwargs = dict(
        url=index.as_uri(),
        js_api=api,
        width=win_w,
        height=win_h,
        min_size=(1040, 720),
        background_color="#000000" if api._settings.get("theme") == "dark" else "#ffffff",
        text_select=True,
    )
    if win_x is not None:
        create_kwargs["x"] = win_x
        create_kwargs["y"] = win_y
    window = webview.create_window(APP_NAME, **create_kwargs)
    api._window = window

    def on_closing():
        if getattr(api, "_quitting", False):
            try:
                api._manager.pause_all_for_exit()
                api._manager.kill_all()
            except Exception:  # noqa: BLE001
                pass
            try:
                api.embedded_login_cancel()
            except Exception:  # noqa: BLE001
                pass
            try:
                api._tray_stop()
            except Exception:  # noqa: BLE001
                pass
            return None
        try:
            if api._manager.has_active():
                try:
                    window.evaluate_js("window.__onCloseRequest && window.__onCloseRequest()")
                except Exception as e:  # noqa: BLE001
                    log("close hook js failed:", str(e)[:80])
                return False
        except Exception as e:  # noqa: BLE001
            log("close hook failed:", str(e)[:80])
        try:
            w = api._window
            g = {"width": int(w.width), "height": int(w.height)}
            try:
                g["x"] = int(w.x)
                g["y"] = int(w.y)
            except Exception:  # noqa: BLE001
                pass
            if g["width"] >= 900 and g["height"] >= 600:
                api._settings["window_geom"] = g
                save_settings_file(api._settings)
        except Exception:  # noqa: BLE001
            pass
        try:
            api._quitting = True
            api._manager.pause_all_for_exit()
            api._manager.kill_all()
            api.embedded_login_cancel()
            api._tray_stop()
        except Exception:  # noqa: BLE001
            pass
        return None

    try:
        window.events.closing += on_closing
    except Exception:  # noqa: BLE001
        pass
    try:
        threading.Timer(1.2, api.tray_setup).start()
    except Exception:  # noqa: BLE001
        pass
    # Persistent WebView2 profile: keeps the in-app login session between runs.
    webview.start(private_mode=False, storage_path=str(DATA_DIR / "webview"))


if __name__ == "__main__":
    main()
