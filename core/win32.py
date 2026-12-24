# -*- coding: utf-8 -*-
"""Windows platform helpers: Win64 ctypes, Downloads known folder, sleep guard, system proxy, monitors, clipboard."""
from __future__ import annotations

import ctypes
try:
    import ctypes.wintypes as _wintypes
except Exception:  # noqa: BLE001
    _wintypes = None
import os
import re
import time
import urllib.request
from pathlib import Path

from core.errors import _valid_proxy_url

MIN_WINDOW_WIDTH = 1000
MIN_WINDOW_HEIGHT = 640
DEFAULT_WINDOW_WIDTH = 1260
DEFAULT_WINDOW_HEIGHT = 860

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_uint32),
    ]


def _configure_user32_win64(user32):
    """Ensure 64-bit safe ctypes argtypes/restype on real Win32 user32 DLL (no-op for test mocks)."""
    if user32 is None or _wintypes is None or not isinstance(user32, ctypes.CDLL):
        return
    wt = _wintypes
    specs = {
        "GetMonitorInfoW": ([ctypes.c_void_p, ctypes.c_void_p], wt.BOOL),
        "EnumDisplayMonitors": ([ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p], wt.BOOL),
        "SystemParametersInfoW": ([wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT], wt.BOOL),
        "IsWindow": ([ctypes.c_void_p], wt.BOOL),
        "IsWindowVisible": ([ctypes.c_void_p], wt.BOOL),
        "IsIconic": ([ctypes.c_void_p], wt.BOOL),
        "IsZoomed": ([ctypes.c_void_p], wt.BOOL),
        "ShowWindow": ([ctypes.c_void_p, ctypes.c_int], wt.BOOL),
        "SetForegroundWindow": ([ctypes.c_void_p], wt.BOOL),
        "GetWindowTextLengthW": ([ctypes.c_void_p], ctypes.c_int),
        "GetWindowTextW": ([ctypes.c_void_p, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
        "GetWindowThreadProcessId": ([ctypes.c_void_p, ctypes.POINTER(wt.DWORD)], wt.DWORD),
        "GetForegroundWindow": ([], ctypes.c_void_p),
        "EnumWindows": ([ctypes.c_void_p, ctypes.c_void_p], wt.BOOL),
        "MessageBoxW": ([ctypes.c_void_p, wt.LPCWSTR, wt.LPCWSTR, wt.UINT], ctypes.c_int),
    }
    for name, (argtypes, restype) in specs.items():
        try:
            fn = getattr(user32, name, None)
            if fn is not None and hasattr(fn, "argtypes"):
                fn.argtypes = argtypes
                fn.restype = restype
        except Exception:  # noqa: BLE001
            pass


def _windows_downloads_dir() -> Path:
    """Resolve the user's real Downloads folder via SHGetKnownFolderPath(FOLDERID_Downloads)."""
    if os.name == "nt":
        try:
            shell32 = ctypes.windll.shell32
            ole32 = ctypes.windll.ole32
            folder_id = _GUID(
                0x374DE290, 0x123F, 0x4565,
                (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B),
            )
            ptr = ctypes.c_void_p()
            fn = shell32.SHGetKnownFolderPath
            fn.argtypes = [ctypes.POINTER(_GUID), ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            fn.restype = ctypes.c_long
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole32.CoTaskMemFree.restype = None
            hr = fn(ctypes.byref(folder_id), 0x00004000, None, ctypes.byref(ptr))
            try:
                if hr == 0 and ptr.value:
                    val = ctypes.wstring_at(ptr.value).strip()
                    if val:
                        return Path(val)
            finally:
                if ptr.value:
                    ole32.CoTaskMemFree(ptr)
        except Exception:  # noqa: BLE001
            pass
    return Path.home() / "Downloads"


def _set_download_sleep_guard(prevent_sleep: bool) -> bool:
    """Prevent Windows automatic system sleep (screen can still turn off) while downloads run."""
    if os.name != "nt":
        return False
    try:
        k32 = ctypes.windll.kernel32
        fn = k32.SetThreadExecutionState
        fn.argtypes = [ctypes.c_uint32]
        fn.restype = ctypes.c_uint32
        flags = (_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED) if prevent_sleep else _ES_CONTINUOUS
        return bool(fn(flags))
    except Exception:  # noqa: BLE001
        return False


def _normalize_system_proxy_entry(raw: str) -> str:
    """Convert Windows Internet Settings ProxyServer value into a clean http/socks5 URL."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if "=" in s and ";" in s:
        parts = {}
        for seg in s.split(";"):
            if "=" in seg:
                k, v = seg.split("=", 1)
                parts[k.strip().lower()] = v.strip()
        for k in ("https", "http", "socks"):
            if parts.get(k):
                scheme = "socks5" if k == "socks" else "http"
                val = parts[k]
                if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", val):
                    val = f"{scheme}://{val}"
                return val if _valid_proxy_url(val) else ""
        return ""
    if "=" in s and "://" not in s:
        k, v = s.split("=", 1)
        scheme = "socks5" if k.strip().lower().startswith("socks") else "http"
        val = f"{scheme}://{v.strip()}"
        return val if _valid_proxy_url(val) else ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", s):
        s = "http://" + s
    return s if _valid_proxy_url(s) else ""


def _get_system_proxy() -> str:
    """Detect active Windows system proxy (registry Internet Settings first, then env/urllib fallback)."""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as k:
                enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
                if int(enabled or 0) == 1:
                    server, _ = winreg.QueryValueEx(k, "ProxyServer")
                    norm = _normalize_system_proxy_entry(str(server or ""))
                    if norm:
                        return norm
        except Exception:  # noqa: BLE001
            pass
    try:
        proxies = urllib.request.getproxies() or {}
        for key in ("https", "http", "all", "socks"):
            val = proxies.get(key)
            if val:
                norm = _normalize_system_proxy_entry(str(val))
                if norm:
                    return norm
    except Exception:  # noqa: BLE001
        pass
    return ""


def _get_monitor_work_areas(log_fn=None):
    """Collect rcWork rectangles of all active monitors on Windows (primary first)."""
    if os.name != "nt":
        return []
    monitors = []
    try:
        user32 = ctypes.windll.user32
        _configure_user32_win64(user32)
        MonitorEnumProc = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_RECT), ctypes.c_void_p
        )

        def _cb(hmon, _hdc, _lprc, _lparam):
            try:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    rc = mi.rcWork
                    if rc.right > rc.left and rc.bottom > rc.top:
                        monitors.append({
                            "left": int(rc.left),
                            "top": int(rc.top),
                            "right": int(rc.right),
                            "bottom": int(rc.bottom),
                            "primary": bool(mi.dwFlags & 1),
                        })
            except Exception:  # noqa: BLE001
                pass
            return 1

        user32.EnumDisplayMonitors(None, None, MonitorEnumProc(_cb), 0)
    except Exception as e:  # noqa: BLE001
        if callable(log_fn):
            log_fn("EnumDisplayMonitors failed:", repr(e))
    if not monitors:
        try:
            user32 = ctypes.windll.user32
            _configure_user32_win64(user32)
            rc = _RECT()
            if user32.SystemParametersInfoW(48, 0, ctypes.byref(rc), 0) and rc.right > rc.left and rc.bottom > rc.top:
                monitors.append({
                    "left": int(rc.left), "top": int(rc.top),
                    "right": int(rc.right), "bottom": int(rc.bottom), "primary": True,
                })
        except Exception:  # noqa: BLE001
            pass
    if not monitors:
        try:
            user32 = ctypes.windll.user32
            sw, sh = int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
            if sw > 0 and sh > 0:
                monitors.append({"left": 0, "top": 0, "right": sw, "bottom": sh, "primary": True})
        except Exception:  # noqa: BLE001
            pass
    monitors.sort(key=lambda m: (not m.get("primary", False), m["left"], m["top"]))
    return monitors


def _clamp_window_geom(geom, monitors, default_w=DEFAULT_WINDOW_WIDTH, default_h=DEFAULT_WINDOW_HEIGHT,
                       min_w=MIN_WINDOW_WIDTH, min_h=MIN_WINDOW_HEIGHT):
    """Validate & clamp saved/default window geometry against monitor rcWork rectangles.

    Supports negative coordinates on secondary monitors (e.g. left monitor), requires visible
    intersection >= 240x160 and title bar top inside [rcWork.top, rcWork.bottom - 60], and falls
    back to centered on the primary monitor's rcWork when invalid or absent.
    """
    norm = []
    for idx, m in enumerate(monitors or []):
        try:
            if isinstance(m, dict):
                left, top = int(m["left"]), int(m["top"])
                right, bottom = int(m["right"]), int(m["bottom"])
                pri = bool(m.get("primary", idx == 0))
            elif isinstance(m, (tuple, list)) and len(m) >= 4:
                left, top, right, bottom = int(m[0]), int(m[1]), int(m[2]), int(m[3])
                pri = (idx == 0)
            else:
                continue
            if right > left and bottom > top:
                norm.append({"left": left, "top": top, "right": right, "bottom": bottom, "primary": pri})
        except Exception:  # noqa: BLE001
            continue

    g = geom if isinstance(geom, dict) else {}
    try:
        gw = int(g.get("width") or 0)
        gh = int(g.get("height") or 0)
    except Exception:  # noqa: BLE001
        gw, gh = 0, 0
    if gw >= min_w and gh >= min_h:
        cand_w, cand_h = min(gw, 5000), min(gh, 3500)
    else:
        cand_w, cand_h = int(default_w), int(default_h)

    if not norm:
        return {"width": cand_w, "height": cand_h, "x": None, "y": None}

    primary = next((m for m in norm if m["primary"]), norm[0])

    gx_raw, gy_raw = g.get("x"), g.get("y")
    has_pos = gx_raw is not None and gy_raw is not None
    gx = gy = None
    if has_pos:
        try:
            gx, gy = int(gx_raw), int(gy_raw)
        except Exception:  # noqa: BLE001
            has_pos = False

    if has_pos:
        best = None
        best_area = 0
        for m in norm:
            work_w = m["right"] - m["left"]
            work_h = m["bottom"] - m["top"]
            fit_w = min(cand_w, work_w)
            fit_h = min(cand_h, work_h)
            if not (m["top"] <= gy <= m["bottom"] - 60):
                continue
            inter_w = min(gx + fit_w, m["right"]) - max(gx, m["left"])
            inter_h = min(gy + fit_h, m["bottom"]) - max(gy, m["top"])
            if inter_w >= 240 and inter_h >= 160:
                area = inter_w * inter_h
                if area > best_area:
                    best_area = area
                    best = (fit_w, fit_h, gx, gy)
        if best is not None:
            return {"width": int(best[0]), "height": int(best[1]), "x": int(best[2]), "y": int(best[3])}

    p_w = primary["right"] - primary["left"]
    p_h = primary["bottom"] - primary["top"]
    win_w = min(cand_w, p_w)
    win_h = min(cand_h, p_h)
    win_x = primary["left"] + max(0, (p_w - win_w) // 2)
    win_y = primary["top"] + max(0, (p_h - win_h) // 2)
    return {"width": int(win_w), "height": int(win_h), "x": int(win_x), "y": int(win_y)}


def _read_clipboard_text():
    """Read CF_UNICODETEXT from the Windows clipboard (called only while the window is focused)."""
    if os.name != "nt":
        return ""
    try:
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
