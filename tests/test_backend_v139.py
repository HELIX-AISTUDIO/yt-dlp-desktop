# -*- coding: utf-8 -*-
"""Regression tests for VideoGrab v1.3.9 backend lifecycle, security, and window geometry fixes."""
import ast
import ctypes
import io
import json
import os
import subprocess
import symtable
import sys
import threading
import time
import types
from collections import deque
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


# ============================================================
# Helpers
# ============================================================
def _cookie(name, value, domain=".bilibili.com", expires=None, **kw):
    data = {
        "name": name, "value": value, "domain": domain, "path": "/",
        "secure": True, "httpOnly": True,
        "expires": expires if expires is not None else time.time() + 86400,
    }
    data.update(kw)
    return data


def _bare_manager(tmp_path):
    mgr = object.__new__(app.DownloadManager)
    mgr.lock = threading.RLock()
    mgr.cv = threading.Condition(mgr.lock)
    mgr.jobs = {}
    mgr.order = []
    mgr.pending = deque()
    mgr.running = 0
    mgr._retry_timers = {}
    mgr.restored_count = 0
    mgr._persist_path = tmp_path / "jobs.json"
    return mgr


class _FakeEvents:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self


class _FakeWindow:
    def __init__(self, width=1260, height=860, x=100, y=100):
        self.width = width
        self.height = height
        self.x = x
        self.y = y
        self.events = types.SimpleNamespace(closing=_FakeEvents())
        self.hidden = False
        self.destroyed = False

    def hide(self):
        self.hidden = True
        return True

    def destroy(self):
        self.destroyed = True

    def evaluate_js(self, code):
        return None


def _make_fake_user32(windows):
    """Build an isolated fake user32 object operating solely on an in-memory window list."""
    by_hwnd = {w["hwnd"]: w for w in windows}
    calls = {"show": [], "fg": [], "enum": 0}

    class FakeUser32:
        def IsWindow(self, hwnd):
            return 1 if hwnd in by_hwnd else 0

        def IsWindowVisible(self, hwnd):
            w = by_hwnd.get(hwnd)
            return 1 if (w and w.get("visible")) else 0

        def GetWindowTextLengthW(self, hwnd):
            w = by_hwnd.get(hwnd)
            return len(w["title"]) if w else 0

        def GetWindowTextW(self, hwnd, buf, nmax):
            w = by_hwnd.get(hwnd)
            if not w:
                return 0
            text = w["title"][: max(0, nmax - 1)]
            buf.value = text
            return len(text)

        def EnumWindows(self, cb, lparam):
            calls["enum"] += 1
            for w in windows:
                if not cb(w["hwnd"], lparam):
                    break
            return 1

        def ShowWindow(self, hwnd, cmd):
            calls["show"].append((hwnd, cmd))
            w = by_hwnd.get(hwnd)
            if w is not None and cmd in (5, 9):
                w["visible"] = True
            return 1

        def SetForegroundWindow(self, hwnd):
            calls["fg"].append(hwnd)
            return 1

    return FakeUser32(), calls


def _make_fake_kernel32(last_error=0, mutex_handle=12345):
    closed = []

    class FakeFn:
        def __init__(self, impl):
            self._impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self._impl(*args)

    class FakeK32:
        def __init__(self):
            self.CreateMutexW = FakeFn(lambda sa, owned, name: mutex_handle)
            self.CloseHandle = FakeFn(lambda h: closed.append(h) or 1)

    return FakeK32(), closed, last_error


# ============================================================
# B-01: AST zero local import shadowing + Mutex & AppUserModelID
# ============================================================
def test_b01_ast_no_local_import_shadowing_and_main_ctypes_global():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    st = symtable.symtable(src, "app.py", "exec")

    main_tbl = next(c for c in st.get_children() if c.get_name() == "main")
    ct_sym = main_tbl.lookup("ctypes")
    assert ct_sym.is_global() and not ct_sym.is_local(), "ctypes in main() must stay global"

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            earliest = {}
            for sub in ast.walk(node):
                if sub is node:
                    continue
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    for alias in sub.names:
                        nm = alias.asname or alias.name.split(".")[0]
                        assert nm != "ctypes", f"local ctypes import found in {node.name} at L{sub.lineno}"
                        if nm not in earliest or sub.lineno < earliest[nm]:
                            earliest[nm] = sub.lineno
            for nm, import_ln in earliest.items():
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, ast.Name)
                        and sub.id == nm
                        and isinstance(sub.ctx, ast.Load)
                        and sub.lineno < import_ln
                    ):
                        pytest.fail(f"use-before-local-import of {nm} in {node.name}: L{sub.lineno} < L{import_ln}")


def test_b01_main_mutex_already_exists_and_logs_failures(monkeypatch, api_env):
    if os.name != "nt":
        pytest.skip("Windows-only Win32 mutex test")

    # 1. ERROR_ALREADY_EXISTS activates existing instance without instantiating Api or webview
    fk32, closed, _ = _make_fake_kernel32(last_error=183, mutex_handle=777)
    monkeypatch.setattr(app.ctypes, "WinDLL", lambda name, **kw: fk32 if name == "kernel32" else None)
    monkeypatch.setattr(app.ctypes, "get_last_error", lambda: 183)
    activate_calls = []
    monkeypatch.setattr(app, "_activate_existing_instance", lambda: activate_calls.append(1) or True)
    monkeypatch.setattr(app, "Api", lambda: pytest.fail("must not instantiate Api on second launch"))
    monkeypatch.setattr(app, "sys", types.SimpleNamespace(**{**sys.__dict__, "argv": ["yt-dlp.exe"]}))

    rc = app.main()
    assert rc == 0
    assert closed == [777]
    assert len(activate_calls) == 1

    # 2. Mutex & AppUserModelID failures are logged (not silently swallowed)
    logs = []
    monkeypatch.setattr(app, "log", lambda *a: logs.append(" ".join(str(x) for x in a)))

    def broken_windll(name, **kw):
        raise OSError("simulated kernel32 failure")

    class BrokenShell32:
        def SetCurrentProcessExplicitAppUserModelID(self, app_id):
            raise OSError("simulated shell32 failure")

    monkeypatch.setattr(app.ctypes, "WinDLL", broken_windll)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(shell32=BrokenShell32(), user32=types.SimpleNamespace()))
    monkeypatch.setattr(app, "_webview2_runtime_version", lambda: "")
    monkeypatch.setattr(app, "_show_webview2_dialog", lambda *a, **kw: 2)

    rc2 = app.main()
    assert rc2 == 1
    assert any("mutex" in m.lower() for m in logs)
    assert any("appusermodelid" in m.lower() for m in logs)


def test_b01_main_sets_app_user_model_id_on_normal_start(monkeypatch, api_env, dummy_api):
    if os.name != "nt":
        pytest.skip("Windows-only Win32 test")

    fk32, _, _ = _make_fake_kernel32(last_error=0, mutex_handle=888)
    aumids = []

    class FakeShell32:
        def SetCurrentProcessExplicitAppUserModelID(self, app_id):
            aumids.append(app_id)
            return 0

    monkeypatch.setattr(app.ctypes, "WinDLL", lambda name, **kw: fk32)
    monkeypatch.setattr(app.ctypes, "get_last_error", lambda: 0)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(shell32=FakeShell32(), user32=types.SimpleNamespace()))
    monkeypatch.setattr(app, "_webview2_runtime_version", lambda: "131.0.2903.99")
    monkeypatch.setattr(app, "_get_monitor_work_areas", lambda: [{"left": 0, "top": 0, "right": 1920, "bottom": 1040, "primary": True}])
    monkeypatch.setattr(app, "Api", lambda: dummy_api)

    started = []
    fake_win = _FakeWindow()
    fake_wv = types.SimpleNamespace(
        create_window=lambda title, **kw: fake_win,
        start=lambda **kw: started.append(kw),
    )
    monkeypatch.setitem(sys.modules, "webview", fake_wv)
    monkeypatch.setattr(app.threading, "Timer", lambda *a, **kw: types.SimpleNamespace(daemon=True, start=lambda: None))
    monkeypatch.setattr(sys, "argv", ["yt-dlp.exe"])

    rc = app.main()
    assert rc == 0
    assert aumids == ["yt-dlp.desktop"]
    assert len(started) == 1


# ============================================================
# B-02: Single-instance activation for tray-hidden main window
# ============================================================
def test_b02_activate_existing_instance_restores_hidden_tray_main_window(monkeypatch, api_env):
    me = os.path.normcase(os.path.abspath(sys.executable))
    windows = [{"hwnd": 101, "title": app.APP_NAME, "visible": False, "exe": me}]
    fake_u32, calls = _make_fake_user32(windows)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(user32=fake_u32))
    monkeypatch.setattr(app, "_app_exe", lambda: me)
    monkeypatch.setattr(app, "_window_process_path", lambda hwnd: me if hwnd == 101 else "")

    assert app._activate_existing_instance() is True
    assert windows[0]["visible"] is True
    assert (101, 5) in calls["show"] and (101, 9) in calls["show"]
    assert calls["fg"] == [101]


def test_b02_activate_existing_instance_excludes_login_helper_window(monkeypatch, api_env):
    me = os.path.normcase(os.path.abspath(sys.executable))
    windows = [
        {"hwnd": 201, "title": "登录 · 哔哩哔哩", "visible": True, "exe": me},
        {"hwnd": 202, "title": app.APP_NAME, "visible": False, "exe": me},
    ]
    fake_u32, calls = _make_fake_user32(windows)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(user32=fake_u32))
    monkeypatch.setattr(app, "_app_exe", lambda: me)
    monkeypatch.setattr(app, "_window_process_path", lambda hwnd: me)

    assert app._activate_existing_instance() is True
    assert calls["fg"] == [202]
    assert all(h != 201 for h, _ in calls["show"])

    # When ONLY login helper window exists, must NOT activate it.
    only_login = [{"hwnd": 201, "title": "登录 · 哔哩哔哩", "visible": True, "exe": me}]
    fake_u32_2, calls2 = _make_fake_user32(only_login)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(user32=fake_u32_2))
    assert app._activate_existing_instance() is False
    assert calls2["fg"] == [] and calls2["show"] == []


def test_b02_activate_existing_instance_fast_path_recorded_hwnd(monkeypatch, api_env):
    me = os.path.normcase(os.path.abspath(sys.executable))
    windows = [{"hwnd": 303, "title": app.APP_NAME, "visible": False, "exe": me}]
    fake_u32, calls = _make_fake_user32(windows)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(user32=fake_u32))
    monkeypatch.setattr(app, "_app_exe", lambda: me)
    monkeypatch.setattr(app, "_window_process_path", lambda hwnd: me if hwnd == 303 else "")

    (api_env / "main_window.hwnd").write_text(json.dumps({"hwnd": 303, "pid": 99999, "exe": me}), encoding="utf-8")
    assert app._activate_existing_instance() is True
    assert calls["enum"] == 0, "fast path should activate recorded hwnd without EnumWindows"
    assert calls["fg"] == [303]


def test_b02_main_mutex_retries_activation_and_notifies_on_failure(monkeypatch, api_env):
    if os.name != "nt":
        pytest.skip("Windows-only Win32 test")

    fk32, _, _ = _make_fake_kernel32(last_error=183, mutex_handle=555)
    monkeypatch.setattr(app.ctypes, "WinDLL", lambda name, **kw: fk32)
    monkeypatch.setattr(app.ctypes, "get_last_error", lambda: 183)
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "argv", ["yt-dlp.exe"])

    # Succeeds on 3rd attempt -> silent return 0, no notice dialog
    attempts = []
    notices = []
    monkeypatch.setattr(app, "_activate_existing_instance", lambda: attempts.append(1) or (len(attempts) == 3))
    monkeypatch.setattr(app, "_show_single_instance_notice", lambda: notices.append(1) or 1)
    assert app.main() == 0
    assert len(attempts) == 3 and notices == []

    # All 3 attempts fail -> log + notice + return 1 (never launches a second window)
    attempts.clear()
    logs = []
    monkeypatch.setattr(app, "log", lambda *a: logs.append(" ".join(str(x) for x in a)))
    monkeypatch.setattr(app, "_activate_existing_instance", lambda: attempts.append(1) or False)
    monkeypatch.setattr(app, "Api", lambda: pytest.fail("must not launch second instance"))
    assert app.main() == 1
    assert len(attempts) == 3
    assert len(notices) == 1
    assert any("failed to activate" in m.lower() for m in logs)


# ============================================================
# B-06: _login_epoch prevents late probe resurrection
# ============================================================
def test_b06_late_probe_after_logout_does_not_resurrect_login_state(dummy_api, api_env, monkeypatch):
    dummy_api._login_epoch = 1
    cookies = [_cookie("SESSDATA", "FAKE_SECRET"), _cookie("bili_jct", "abc")]
    probe_entered = threading.Event()
    release_probe = threading.Event()

    def slow_probe(platform, cks):
        probe_entered.set()
        release_probe.wait(timeout=5)
        return {"checked": True, "valid": True, "account": "SlowUser", "reason": ""}

    monkeypatch.setattr(dummy_api, "_platform_account", slow_probe)
    monkeypatch.setattr(dummy_api, "_embedded_cookies", lambda port=None: cookies)

    class FakeHelperProc:
        def __init__(self):
            self.alive = True

        def poll(self):
            return None if self.alive else 0

    proc = FakeHelperProc()
    monkeypatch.setattr(app, "_terminate_process", lambda p: setattr(p, "alive", False))

    s = {
        "platform": "哔哩哔哩", "result": None, "closed": False, "stop": False,
        "started": time.time(), "window": None, "proc": proc, "port": 19999,
        "domain_cookies": 0, "epoch": dummy_api._login_epoch,
    }
    dummy_api._login_state = s

    t = threading.Thread(target=dummy_api._login_monitor, args=(s,), daemon=True)
    t.start()
    assert probe_entered.wait(timeout=3), "monitor must enter slow _platform_account probe"

    # logout() must NOT block on slow network probe
    t0 = time.monotonic()
    res = dummy_api.logout()
    elapsed = time.monotonic() - t0
    assert res["ok"] is True
    assert elapsed < 1.0, f"logout blocked on slow probe ({elapsed:.2f}s)"
    assert dummy_api._settings["cookie_mode"] == "none"
    assert s["result"]["code"] == "canceled"
    assert dummy_api._login_epoch > 1

    # Release slow probe and wait for monitor thread to finish
    release_probe.set()
    t.join(timeout=3)
    assert not t.is_alive()

    # Stale probe must NOT resurrect cookie_mode, cookies.txt, profiles, or overwrite canceled result
    assert dummy_api._settings["cookie_mode"] == "none"
    assert not (api_env / "cookies.txt").exists()
    assert not (api_env / "profiles").exists()
    assert s["result"]["ok"] is False and s["result"]["code"] == "canceled"


def test_b06_late_finish_discarded_after_cancel_and_profile_ops_bump_epoch(dummy_api, api_env, monkeypatch):
    dummy_api._login_epoch = 0
    cookies1 = [_cookie("SESSDATA", "A1"), _cookie("bili_jct", "j1")]
    cookies2 = [_cookie("SESSDATA", "A2"), _cookie("bili_jct", "j2")]
    p1 = dummy_api._save_platform_profile("哔哩哔哩", cookies1, "账号1")
    time.sleep(0.01)
    p2 = dummy_api._save_platform_profile("哔哩哔哩", cookies2, "账号2")
    assert p1 and p2 and p1 != p2

    # switch_profile and delete_profile must increment _login_epoch
    e0 = dummy_api._login_epoch
    assert dummy_api.switch_profile("哔哩哔哩", p1)["ok"] is True
    assert dummy_api._login_epoch == e0 + 1

    # Simulate slow embedded_login_finish interrupted by embedded_login_cancel
    probe_entered = threading.Event()
    release_probe = threading.Event()

    def slow_probe(platform, cks):
        probe_entered.set()
        release_probe.wait(timeout=5)
        return {"checked": True, "valid": True, "account": "LateFinishUser", "reason": ""}

    monkeypatch.setattr(dummy_api, "_platform_account", slow_probe)
    monkeypatch.setattr(dummy_api, "_embedded_cookies", lambda port=None: [_cookie("SESSDATA", "LATE")])

    e_login = dummy_api._bump_login_epoch()
    s = {
        "platform": "哔哩哔哩", "result": None, "closed": False, "stop": False,
        "started": time.time(), "window": None, "proc": None, "port": 18888,
        "domain_cookies": 0, "epoch": e_login,
    }
    dummy_api._login_state = s

    out_box = []
    t = threading.Thread(target=lambda: out_box.append(dummy_api.embedded_login_finish()), daemon=True)
    t.start()
    assert probe_entered.wait(timeout=3)

    # Cancel while finish is waiting for probe
    dummy_api.embedded_login_cancel()
    release_probe.set()
    t.join(timeout=3)
    assert out_box and out_box[0]["ok"] is False and out_box[0]["code"] == "canceled"
    assert s["result"]["code"] == "canceled"
    # Active profile remains p1, untouched by discarded login
    assert dummy_api._settings["active_profiles"]["哔哩哔哩"] == p1

    e_before_del = dummy_api._login_epoch
    assert dummy_api.delete_profile("哔哩哔哩", p2)["ok"] is True
    assert dummy_api._login_epoch == e_before_del + 1


# ============================================================
# B-11: WebView2 missing & webview.start() exception native MessageBoxW
# ============================================================
def test_b11_show_webview2_dialog_idok_vs_cancel(monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows-only MessageBoxW test")

    opened = []
    box_calls = []

    class FakeUser32:
        def __init__(self, ret):
            self.ret = ret

        def MessageBoxW(self, hwnd, text, title, flags):
            box_calls.append((title, text, flags))
            return self.ret

    monkeypatch.setattr(app.webbrowser, "open", lambda u: opened.append(u) or True)

    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(user32=FakeUser32(1)))
    assert app._show_webview2_dialog("标题", "内容", offer_download=True) == 1
    assert opened == [app.WEBVIEW2_DOWNLOAD_URL]
    assert box_calls[-1][2] & 0x31 == 0x31  # MB_OKCANCEL | MB_ICONWARNING

    opened.clear()
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(user32=FakeUser32(2)))
    assert app._show_webview2_dialog("标题", "内容", offer_download=True) == 2
    assert opened == []


def test_b11_main_missing_webview2_and_start_exception_when_stderr_none(monkeypatch, api_env, dummy_api):
    if os.name != "nt":
        pytest.skip("Windows-only test")

    fk32, _, _ = _make_fake_kernel32(last_error=0, mutex_handle=901)
    monkeypatch.setattr(app.ctypes, "WinDLL", lambda name, **kw: fk32)
    monkeypatch.setattr(app.ctypes, "get_last_error", lambda: 0)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(
        shell32=types.SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=lambda x: 0),
        user32=types.SimpleNamespace(),
    ))
    monkeypatch.setattr(sys, "argv", ["yt-dlp.exe"])
    monkeypatch.setattr(sys, "stderr", None)  # simulate PyInstaller --windowed

    # Case 1: WebView2 runtime version missing
    dialogs = []
    logs = []
    monkeypatch.setattr(app, "log", lambda *a: logs.append(" ".join(str(x) for x in a)))
    monkeypatch.setattr(app, "_webview2_runtime_version", lambda: "")
    monkeypatch.setattr(app, "_show_webview2_dialog", lambda t, m, offer_download=True: dialogs.append((t, m, offer_download)) or 2)

    assert app.main() == 1
    assert len(dialogs) == 1 and "WebView2" in dialogs[0][0] and dialogs[0][2] is True
    assert any("webview2" in x.lower() for x in logs)

    # Case 2: webview.start raises runtime exception
    dialogs.clear()
    logs.clear()
    monkeypatch.setattr(app, "_webview2_runtime_version", lambda: "131.0.0.0")
    monkeypatch.setattr(app, "_get_monitor_work_areas", lambda: [{"left": 0, "top": 0, "right": 1280, "bottom": 672, "primary": True}])
    monkeypatch.setattr(app, "Api", lambda: dummy_api)

    def boom_start(**kw):
        raise RuntimeError("WebViewException: Edge WebView2 failed to initialize")

    fake_wv = types.SimpleNamespace(create_window=lambda title, **kw: _FakeWindow(), start=boom_start)
    monkeypatch.setitem(sys.modules, "webview", fake_wv)
    monkeypatch.setattr(app.threading, "Timer", lambda *a, **kw: types.SimpleNamespace(daemon=True, start=lambda: None))

    assert app.main() == 1
    assert len(dialogs) == 1 and "WebView2" in dialogs[0][1] and dialogs[0][2] is True
    assert any("webview start failed" in x.lower() for x in logs)


# ============================================================
# U-01: Multi-monitor negative coords & 150% DPI window geometry
# ============================================================
def test_u01_clamp_window_geom_150_dpi_and_multimonitor_matrix():
    # 1920x1080 @ 150% DPI logical work area ~ 1280x672
    dpi150 = [{"left": 0, "top": 0, "right": 1280, "bottom": 672, "primary": True}]
    g_def = app._clamp_window_geom({}, dpi150)
    assert g_def["width"] <= 1280 and g_def["height"] <= 672
    assert g_def["width"] == 1260 and g_def["height"] == 672
    assert 0 <= g_def["x"] and g_def["x"] + g_def["width"] <= 1280
    assert 0 <= g_def["y"] and g_def["y"] + g_def["height"] <= 672

    # Saved minimum 1000x640 restores cleanly on 150% DPI
    g_min = app._clamp_window_geom({"width": 1000, "height": 640, "x": 40, "y": 10}, dpi150)
    assert g_min == {"width": 1000, "height": 640, "x": 40, "y": 10}

    # Below 1000x640 falls back to default size (clamped)
    g_small = app._clamp_window_geom({"width": 950, "height": 620, "x": 40, "y": 10}, dpi150)
    assert g_small["width"] == 1260 and g_small["height"] == 672

    # Dual monitors with real left secondary monitor (negative X)
    dual = [
        {"left": 0, "top": 0, "right": 1920, "bottom": 1040, "primary": True},
        {"left": -1920, "top": 0, "right": 0, "bottom": 1040, "primary": False},
    ]
    g_left = app._clamp_window_geom({"width": 1260, "height": 860, "x": -1500, "y": 80}, dual)
    assert g_left == {"width": 1260, "height": 860, "x": -1500, "y": 80}

    # Single primary monitor: reject dead zones, thin slivers, and offscreen titlebars
    single = [{"left": 0, "top": 0, "right": 1920, "bottom": 1040, "primary": True}]
    expected_center = {"width": 1260, "height": 860, "x": 330, "y": 90}

    # Dead zone x=-1050 (only 210px intersection < 240)
    assert app._clamp_window_geom({"width": 1260, "height": 860, "x": -1050, "y": 100}, single) == expected_center
    # Right edge only 170px visible (< 240)
    assert app._clamp_window_geom({"width": 1260, "height": 860, "x": 1750, "y": 500}, single) == expected_center
    # Title bar above top edge (y=-38 < top=0)
    assert app._clamp_window_geom({"width": 1260, "height": 860, "x": 100, "y": -38}, single) == expected_center
    # Title bar buried below bottom-60 (y=990 > 980)
    assert app._clamp_window_geom({"width": 1260, "height": 860, "x": 100, "y": 990}, single) == expected_center


def test_u01_save_window_geom_and_main_min_size_unified(dummy_api, api_env, monkeypatch):
    # save_window_geom uses unified (1000, 640) threshold
    dummy_api.save_window_geom({"width": 999, "height": 640, "x": 10, "y": 10})
    assert dummy_api._settings["window_geom"] == {}
    dummy_api.save_window_geom({"width": 1000, "height": 639, "x": 10, "y": 10})
    assert dummy_api._settings["window_geom"] == {}
    dummy_api.save_window_geom({"width": 1000, "height": 640, "x": -1500, "y": 50})
    assert dummy_api._settings["window_geom"] == {"width": 1000, "height": 640, "x": -1500, "y": 50}

    # main() passes min_size=(1000, 640) and clamps height to 150% DPI rcWork
    if os.name == "nt":
        fk32, _, _ = _make_fake_kernel32(last_error=0, mutex_handle=902)
        monkeypatch.setattr(app.ctypes, "WinDLL", lambda name, **kw: fk32)
        monkeypatch.setattr(app.ctypes, "get_last_error", lambda: 0)
        monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(
            shell32=types.SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=lambda x: 0),
            user32=types.SimpleNamespace(),
        ))
        monkeypatch.setattr(app, "_webview2_runtime_version", lambda: "131.0.0.0")
    dummy_api._settings["window_geom"] = {}
    monkeypatch.setattr(app, "_get_monitor_work_areas", lambda: [{"left": 0, "top": 0, "right": 1280, "bottom": 672, "primary": True}])
    monkeypatch.setattr(app, "Api", lambda: dummy_api)
    captured = {}
    fake_win = _FakeWindow(width=1000, height=640, x=20, y=15)

    def fake_create(title, **kw):
        captured.update(kw)
        return fake_win

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=fake_create, start=lambda **kw: None))
    monkeypatch.setattr(app.threading, "Timer", lambda *a, **kw: types.SimpleNamespace(daemon=True, start=lambda: None))
    monkeypatch.setattr(sys, "argv", ["yt-dlp.exe"])

    assert app.main() == 0
    assert captured["min_size"] == (1000, 640)
    assert captured["height"] == 672 and captured["width"] == 1260

    # Verify on_closing also enforces unified (1000, 640)
    on_closing = fake_win.events.closing.handlers[0]
    dummy_api._quitting = False
    fake_win.width, fake_win.height = 950, 620
    on_closing()
    assert dummy_api._settings["window_geom"] == {}

    dummy_api._quitting = False
    fake_win.width, fake_win.height = 1000, 640
    on_closing()
    assert dummy_api._settings["window_geom"] == {"width": 1000, "height": 640, "x": 20, "y": 15}


# ============================================================
# U-03: Batch subtitles-only mode skips items without subtitles
# ============================================================
def test_u03_start_downloads_subs_skips_no_subtitles(dummy_api, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    dummy_api._manager = _bare_manager(tmp_path)
    dummy_api._manager.api = dummy_api

    # Partial skip
    r1 = dummy_api.start_downloads([
        {"url": "https://example.test/v1", "mode": "subs", "has_subtitles": True},
        {"url": "https://example.test/v2", "mode": "subs", "has_subtitles": False},
        {"url": "https://example.test/v3", "mode": "subs", "has_subtitles": False},
    ])
    assert r1["ok"] is True
    assert len(r1["ids"]) == 1
    assert r1["skipped_no_subs"] == 2
    assert len(dummy_api._manager.jobs) == 1

    # All skipped
    r2 = dummy_api.start_downloads([
        {"url": "https://example.test/v4", "mode": "subs", "has_subtitles": False},
        {"url": "https://example.test/v5", "mode": "subs", "has_subtitles": False},
    ])
    assert r2["ok"] is False
    assert r2["ids"] == []
    assert r2["skipped_no_subs"] == 2
    assert r2["message"] == "所选条目均无可用字幕，未创建下载任务"
    assert len(dummy_api._manager.jobs) == 1

    # Video mode with has_subtitles=False is NOT skipped; subs mode without has_subtitles key is NOT skipped
    r3 = dummy_api.start_downloads([
        {"url": "https://example.test/v6", "mode": "video", "has_subtitles": False},
        {"url": "https://example.test/v7", "mode": "subs"},
    ])
    assert r3["ok"] is True and len(r3["ids"]) == 2
    assert "skipped_no_subs" not in r3


# ============================================================
# B-07: test_proxy passes credentials via stdin --config -
# ============================================================
def test_b07_test_proxy_uses_stdin_config_no_secrets_in_argv(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "_curl_exe", lambda: "curl.exe")
    seen = []

    def fake_run(argv, **kw):
        seen.append((list(argv), kw))
        return types.SimpleNamespace(returncode=0, stdout=b"200", stderr=b"")

    monkeypatch.setattr(app.subprocess, "run", fake_run)
    secret_proxy = r'http://alice:P@ss"w\ord123@127.0.0.1:7890'
    res = dummy_api.test_proxy(secret_proxy)
    assert res["ok"] is True
    assert len(seen) == 2
    for argv, kw in seen:
        joined = " ".join(argv)
        assert "--config" in argv and "-" in argv
        assert "-x" not in argv
        assert "alice" not in joined and "P@ss" not in joined and "127.0.0.1:7890" not in joined
        assert isinstance(kw.get("input"), bytes)
        cfg = kw["input"].decode("utf-8")
        assert cfg == 'proxy = "http://alice:P@ss\\"w\\\\ord123@127.0.0.1:7890"\n'

    # Rejects control chars / newlines / invalid schemes without spawning curl
    seen.clear()
    for bad in ("http://127.0.0.1:7890\nurl = http://evil", "http://127.0.0.1:7890\r", "http://127.0.0.1:7890\x00", "ftp://127.0.0.1:21"):
        r = dummy_api.test_proxy(bad)
        assert r["ok"] is False
    assert seen == []


# ============================================================
# B-08: SHGetKnownFolderPath(FOLDERID_Downloads) & zero import disk write
# ============================================================
def test_b08_windows_downloads_dir_known_folder_and_fallback(monkeypatch, tmp_path):
    if os.name != "nt":
        pytest.skip("Windows-only SHGetKnownFolderPath test")

    redirected = str(tmp_path / "OneDrive" / "Downloads")
    buf = ctypes.create_unicode_buffer(redirected)
    buf_addr = ctypes.addressof(buf)
    freed = []

    def fake_known_folder(rfid_ref, flags, token, ptr_ref):
        # Verify FOLDERID_Downloads GUID {374DE290-123F-4565-9164-39C4925E467B}
        guid = rfid_ref._obj
        assert guid.Data1 == 0x374DE290
        assert guid.Data2 == 0x123F
        assert guid.Data3 == 0x4565
        assert list(guid.Data4) == [0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B]
        ptr_ref._obj.value = buf_addr
        return 0

    def fake_free(ptr):
        freed.append(ptr.value if hasattr(ptr, "value") else ptr)

    shell32 = types.SimpleNamespace(SHGetKnownFolderPath=fake_known_folder)
    ole32 = types.SimpleNamespace(CoTaskMemFree=fake_free)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(shell32=shell32, ole32=ole32))

    assert app._windows_downloads_dir() == Path(redirected)
    assert app._default_output_dir() == Path(redirected) / "yt-dlp"
    assert freed == [buf_addr, buf_addr]
    assert not (Path(redirected) / "yt-dlp").exists(), "_default_output_dir must not mkdir"

    # Failure falls back to Path.home() / "Downloads"
    fake_home = tmp_path / "fallback_home"
    monkeypatch.setattr(app.Path, "home", classmethod(lambda cls: fake_home))
    shell32_fail = types.SimpleNamespace(SHGetKnownFolderPath=lambda *a: -2147024894)
    monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(shell32=shell32_fail, ole32=ole32))
    assert app._windows_downloads_dir() == fake_home / "Downloads"
    assert app._default_output_dir() == fake_home / "Downloads" / "yt-dlp"
    assert not (fake_home / "Downloads").exists()


def test_b08_import_app_performs_zero_downloads_dir_creation(tmp_path):
    la = tmp_path / "localappdata"
    up = tmp_path / "userprofile"
    la.mkdir()
    up.mkdir()
    env = os.environ.copy()
    env["LOCALAPPDATA"] = str(la)
    env["USERPROFILE"] = str(up)
    env["HOME"] = str(up)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
        "import app; "
        "print(str(app.DEFAULT_OUTPUT_DIR))"
    )
    p = subprocess.run([sys.executable, "-B", "-c", code], env=env, capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    assert not (up / "Downloads").exists()
    assert not (up / "Downloads" / "yt-dlp").exists()
    assert not (up / "Downloads" / "yt-dlp" / ".write_test").exists()


# ============================================================
# B-09: Disk space pre-check & partial cleanup on non-cancel error
# ============================================================
def test_b09_check_disk_space_thresholds_and_nonexistent_subdir(tmp_path, monkeypatch):
    missing_dir = tmp_path / "does" / "not" / "exist" / "yet"
    probed = []

    def fake_usage(free_bytes):
        def _u(p):
            probed.append(Path(p))
            return types.SimpleNamespace(total=10**12, used=10**12 - free_bytes, free=free_bytes)
        return _u

    # No expected_bytes: requires 100MB safety margin
    monkeypatch.setattr(app.shutil, "disk_usage", fake_usage(99 * 1024 * 1024))
    ok, free, need = app._check_disk_space(missing_dir, 0)
    assert ok is False and need == 100 * 1024 * 1024 and probed[-1] == tmp_path

    monkeypatch.setattr(app.shutil, "disk_usage", fake_usage(100 * 1024 * 1024))
    ok, _, _ = app._check_disk_space(missing_dir, 0)
    assert ok is True

    # expected_bytes = 500MB -> requires int(500MB * 1.1) + 100MB = 650MB
    exp = 500 * 1024 * 1024
    want = int(exp * 1.1) + 100 * 1024 * 1024
    monkeypatch.setattr(app.shutil, "disk_usage", fake_usage(want - 1))
    ok, _, need = app._check_disk_space(tmp_path, exp)
    assert ok is False and need == want

    monkeypatch.setattr(app.shutil, "disk_usage", fake_usage(want))
    ok, _, _ = app._check_disk_space(tmp_path, exp)
    assert ok is True


def test_b09_run_job_aborts_before_popen_when_disk_full(tmp_path, monkeypatch):
    mgr = _bare_manager(tmp_path)
    out_dir = tmp_path / "dl"
    out_dir.mkdir()
    notified = []

    class FakeApi:
        _settings = {"output_dir": str(out_dir), "auto_retry": False}

        def build_download_cmd(self, job):
            return ["fake-ytdlp", job["url"]]

        def _tray_notify(self, t, m):
            notified.append((t, m))

    mgr.api = FakeApi()
    jid = mgr.add_job({"url": "https://example.test/big", "title": "big", "filesize": 1024 * 1024 * 1024}, persist=False)
    assert mgr.jobs[jid]["expected_bytes"] == 1024 * 1024 * 1024

    monkeypatch.setattr(
        app.shutil, "disk_usage",
        lambda p: types.SimpleNamespace(total=2 * 1024**3, used=2 * 1024**3 - 50 * 1024**2, free=50 * 1024**2),
    )
    monkeypatch.setattr(app, "_restrict_acl", lambda p: None)
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **kw: pytest.fail("must not spawn yt-dlp when disk is low"))

    mgr._run_job(jid)
    job = mgr.jobs[jid]
    assert job["status"] == "error"
    assert job["error_kind"] == "disk"
    assert job["error_action"] == "output"
    assert "磁盘空间不足" in job["error"]
    assert notified


def test_b09_run_job_cleans_partials_on_final_error_not_on_retry_or_pause(tmp_path, monkeypatch):
    # 1. Final failure (auto_retry=False) cleans .part/.ytdl/.part-Frag* while keeping completed & other files
    target = tmp_path / "video.mp4"
    target.write_bytes(b"completed-file-never-touch")
    p1 = tmp_path / "video.mp4.part"
    p2 = tmp_path / "video.mp4.part-Frag3"
    p3 = tmp_path / "video.mp4.ytdl"
    other = tmp_path / "other.mp4.part"
    for f in (p1, p2, p3, other):
        f.write_bytes(b"data")

    class FailingProc:
        pid = 88101

        def __init__(self, out_text):
            self.stdout = io.StringIO(out_text)

        def poll(self):
            return 1

        def wait(self):
            return 1

        def kill(self):
            pass

    mgr = _bare_manager(tmp_path)

    class FakeApi:
        _settings = {"output_dir": str(tmp_path), "auto_retry": False}

        def build_download_cmd(self, job):
            return ["fake-ytdlp"]

        def _tray_notify(self, *a):
            pass

    mgr.api = FakeApi()
    jid = mgr.add_job({"url": "https://example.test/fail", "mode": "video"}, persist=False)
    monkeypatch.setattr(app, "_check_disk_space", lambda *a, **kw: (True, 10**10, 10**8))
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **kw: FailingProc(f"@TMP|{target}|mp4\nERROR: HTTP Error 403\n"))
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)

    mgr._run_job(jid)
    assert mgr.jobs[jid]["status"] == "error"
    assert target.exists(), "completed target file must never be deleted"
    assert other.exists(), "other task's partial file must never be deleted"
    assert not p1.exists() and not p2.exists() and not p3.exists()

    # 2. Auto-retry scheduled -> partial preserved for resume
    p_retry = tmp_path / "retry.mp4.part"
    p_retry.write_bytes(b"keep-for-retry")
    mgr.api._settings["auto_retry"] = True
    jid2 = mgr.add_job({"url": "https://example.test/net", "mode": "video"}, persist=False)
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **kw: FailingProc(f"@TMP|{tmp_path / 'retry.mp4'}|mp4\nERROR: timed out\n"))
    mgr._run_job(jid2)
    mgr._cancel_retry_timer(jid2)
    assert p_retry.exists(), "auto-retrying job must preserve partial for resume"


# ============================================================
# B-12: Isolated exit cleanup & close_action("tray") verification
# ============================================================
def test_b12_cleanup_on_exit_and_on_closing_isolated(dummy_api, api_env, monkeypatch):
    called = []
    logs = []
    monkeypatch.setattr(app, "log", lambda *a: logs.append(" ".join(str(x) for x in a)))

    def fail_pause():
        called.append("pause")
        raise RuntimeError("pause boom")

    def fail_kill():
        called.append("kill")
        raise OSError("kill boom")

    monkeypatch.setattr(dummy_api._manager, "pause_all_for_exit", fail_pause)
    monkeypatch.setattr(dummy_api._manager, "kill_all", fail_kill)
    monkeypatch.setattr(dummy_api, "embedded_login_cancel", lambda: called.append("login_cancel"))
    monkeypatch.setattr(dummy_api, "_tray_stop", lambda: called.append("tray_stop"))

    app._cleanup_on_exit(dummy_api)
    assert called == ["pause", "kill", "login_cancel", "tray_stop"]
    assert any("pause_all_for_exit" in m for m in logs)
    assert any("kill_all" in m for m in logs)

    # Also verify both branches of main()'s on_closing handler
    if os.name == "nt":
        fk32, _, _ = _make_fake_kernel32(last_error=0, mutex_handle=903)
        monkeypatch.setattr(app.ctypes, "WinDLL", lambda name, **kw: fk32)
        monkeypatch.setattr(app.ctypes, "get_last_error", lambda: 0)
        monkeypatch.setattr(app.ctypes, "windll", types.SimpleNamespace(
            shell32=types.SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=lambda x: 0),
            user32=types.SimpleNamespace(),
        ))
        monkeypatch.setattr(app, "_webview2_runtime_version", lambda: "131.0.0.0")
    monkeypatch.setattr(app, "_get_monitor_work_areas", lambda: [{"left": 0, "top": 0, "right": 1920, "bottom": 1040, "primary": True}])
    monkeypatch.setattr(app, "Api", lambda: dummy_api)
    fake_win = _FakeWindow()
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=lambda t, **kw: fake_win, start=lambda **kw: None))
    monkeypatch.setattr(app.threading, "Timer", lambda *a, **kw: types.SimpleNamespace(daemon=True, start=lambda: None))
    monkeypatch.setattr(sys, "argv", ["yt-dlp.exe"])
    assert app.main() == 0

    on_closing = fake_win.events.closing.handlers[0]
    dummy_api._tray = types.SimpleNamespace(visible=True)
    for active in (False, True):
        called.clear()
        fake_win.hidden = False
        monkeypatch.setattr(dummy_api._manager, "has_active", lambda: active)
        monkeypatch.setattr(fake_win, "evaluate_js", lambda code: called.append("dialog"))
        assert on_closing() is False
        assert fake_win.hidden and not dummy_api._quitting and not called
    dummy_api._quitting = True
    assert on_closing() is None
    assert called == ["pause", "kill", "login_cancel", "tray_stop"]

    if os.name == "nt":
        # Simulate the actual WinForms callbacks, including an OS shutdown, without signing out.
        fake_win.native = types.SimpleNamespace(FormClosing=_FakeEvents())
        fake_win.events.before_show = _FakeEvents()
        dummy_api._quitting = False
        assert app.main() == 0
        fake_win.events.before_show.handlers[0]()
        native_close = fake_win.native.FormClosing.handlers[0]
        called.clear()
        event = types.SimpleNamespace(Cancel=False, CloseReason="UserClosing")
        native_close(fake_win, event)
        assert event.Cancel and not called
        event = types.SimpleNamespace(Cancel=False, CloseReason="WindowsShutDown")
        native_close(fake_win, event)
        assert not event.Cancel and dummy_api._quitting
        assert called == ["pause", "kill", "login_cancel", "tray_stop"]


def test_b12_close_action_tray_verifies_hide(dummy_api, monkeypatch):
    notified = []
    dummy_api._tray = types.SimpleNamespace(visible=True)
    monkeypatch.setattr(dummy_api, "_tray_notify", lambda t, m: notified.append((t, m)))

    # 1. Window unavailable
    dummy_api._window = None
    r1 = dummy_api.close_action("tray")
    assert r1 == {"ok": False, "message": "最小化到托盘失败"}
    assert notified == []

    # 2. hide() raises
    def broken_hide():
        raise RuntimeError("invalid hwnd")

    dummy_api._window = types.SimpleNamespace(hide=broken_hide)
    r2 = dummy_api.close_action("tray")
    assert r2 == {"ok": False, "message": "最小化到托盘失败"}
    assert notified == []

    # 3. hide() returns False
    dummy_api._window = types.SimpleNamespace(hide=lambda: False)
    r3 = dummy_api.close_action("tray")
    assert r3 == {"ok": False, "message": "最小化到托盘失败"}
    assert notified == []

    # 4. hide() succeeds
    dummy_api._window = types.SimpleNamespace(hide=lambda: None)
    r4 = dummy_api.close_action("tray")
    assert r4 == {"ok": True}
    assert notified == []


def test_close_falls_back_to_taskbar_if_tray_not_ready_or_hide_fails(dummy_api):
    events = []
    dummy_api._window = types.SimpleNamespace(
        hide=lambda: events.append("hide") or False, minimize=lambda: events.append("minimize"))
    for tray in (None, types.SimpleNamespace(visible=False), types.SimpleNamespace(visible=True)):
        dummy_api._tray = tray
        assert dummy_api.close_action("tray") == {"ok": True}
        assert not dummy_api._quitting
    assert events == ["minimize", "minimize", "hide", "minimize"]


# ============================================================
# U-06: Error classification tightening & 412 / live / notfound
# ============================================================
def test_u06_could_not_find_not_login_and_parse_url_consistent(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))

    # Generic "Could not find video player..." must NOT trigger login
    generic_err = "ERROR: [generic] Could not find video player configuration in page"
    cls = app.classify_error(generic_err)
    assert cls["kind"] == "other" and cls["action"] == ""
    assert "Cookie" not in cls["friendly"] and "登录" not in cls["friendly"]
    assert app.is_login_error(generic_err) is False

    monkeypatch.setattr(app, "run_capture", lambda *a, **kw: (1, generic_err))
    pr = dummy_api.parse_url("https://example.test/video/1")
    assert pr["ok"] is False and pr["login"] is False and pr["error_kind"] == "other"

    # Specific browser cookie database error MUST trigger login consistently
    for cookie_err in (
        "ERROR: Could not find chrome cookies database in C:\\Users\\x",
        "ERROR: Could not find firefox cookies database",
        "ERROR: Could not find edge cookies database",
    ):
        cls_c = app.classify_error(cookie_err)
        assert cls_c["kind"] == "login" and cls_c["action"] == "login"
        assert app.is_login_error(cookie_err) is True
        monkeypatch.setattr(app, "run_capture", lambda *a, **kw: (1, cookie_err))
        prc = dummy_api.parse_url("https://example.test/video/2")
        assert prc["login"] is True and prc["error_kind"] == "login" and prc["error_action"] == "login"

    # DRM overrides login even if text contains a login keyword -> parse_url login stays consistent with error_kind
    drm_mixed = "ERROR: This video is DRM protected; please sign in"
    monkeypatch.setattr(app, "run_capture", lambda *a, **kw: (1, drm_mixed))
    prd = dummy_api.parse_url("https://example.test/video/drm")
    assert prd["error_kind"] == "drm" and prd["login"] is False


def test_u06_http_412_and_live_and_notfound_contract():
    c412 = app.classify_error("ERROR: Unable to download webpage: HTTP Error 412: Precondition Failed")
    assert c412["kind"] == "network" and c412["action"] == "retry"
    assert "412" in c412["friendly"] and "风控" in c412["friendly"]
    assert "代理" not in c412["friendly"]

    c_pre = app.classify_error("ERROR: Unable to download webpage: Precondition Failed")
    assert c_pre["kind"] == "network" and c_pre["action"] == "retry" and "412" in c_pre["friendly"]

    c_live = app.classify_error("ERROR: This live event will begin in 2 hours.")
    assert c_live["kind"] == "live" and c_live["action"] == "retry"

    c_404 = app.classify_error("ERROR: HTTP Error 404: Not Found")
    assert c_404["kind"] == "notfound" and c_404["action"] == "retry"

    c_unavail = app.classify_error("ERROR: Video unavailable")
    assert c_unavail["kind"] == "notfound" and c_unavail["action"] == "retry"


# ============================================================
# U-11: reveal_file returns True on existing file, honest dict on missing/invalid
# ============================================================
def test_u11_reveal_file_existing_vs_missing_and_invalid(dummy_api, tmp_path, monkeypatch):
    existing = tmp_path / "done.mp4"
    existing.write_bytes(b"ok")
    popen_calls = []
    monkeypatch.setattr(app.subprocess, "Popen", lambda args, **kw: popen_calls.append(args))
    assert dummy_api.reveal_file(str(existing)) is True
    assert len(popen_calls) == 1

    # Missing file, output dir opens successfully
    monkeypatch.setattr(dummy_api, "open_output_dir", lambda: True)
    r_miss = dummy_api.reveal_file(str(tmp_path / "deleted.mp4"))
    assert r_miss == {
        "ok": False,
        "opened_dir": True,
        "message": "原文件已不存在或已被移动，已为你打开下载目录",
    }

    # Invalid path (contains newline) and open_output_dir fails
    monkeypatch.setattr(dummy_api, "open_output_dir", lambda: False)
    r_bad = dummy_api.reveal_file("C:\\bad\npath.mp4")
    assert r_bad == {
        "ok": False,
        "opened_dir": False,
        "message": "原文件已不存在或已被移动，且无法打开下载目录",
    }


# ============================================================
# Round 2 Backend Fixes (F-03 ~ F-12)
# ============================================================
def test_r2_f03_auto_login_respects_login_epoch_on_concurrent_logout(dummy_api, api_env, monkeypatch):
    exp_file = api_env / "probe_export.txt"
    exp_file.write_text(".bilibili.com\tTRUE\t/\tFALSE\t2099999999\tSESSDATA\tFAKE_VAL\n", encoding="utf-8")
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")
    monkeypatch.setattr(app, "browsers_info", lambda: [{"id": "edge", "name": "Edge", "installed": True, "running": False, "readable_while_running": True}])

    def slow_probe(_bid):
        # User hits logout while browser cookie probe is running
        dummy_api.logout()
        return {"ok": True, "code": "ok", "cookies": 1, "export": str(exp_file)}

    monkeypatch.setattr(dummy_api, "_probe_browser_cookies", slow_probe)
    res = dummy_api.auto_login("哔哩哔哩")
    assert res["ok"] is False and res["code"] == "canceled"
    assert dummy_api._settings.get("cookie_mode") == "none"
    assert not (api_env / "cookies.txt").exists(), "stale auto_login must not resurrect cookies.txt after logout"
    assert not exp_file.exists(), "probe temp file must still be cleaned up"


def test_r2_f04_save_settings_and_normalize_reject_proxy_control_chars(dummy_api):
    prev = dummy_api._settings.get("proxy", "")
    for bad in ("http://127.0.0.1:7890\x00evil", "http://127.0.0.1:7890\r\nX:1", "http://127.0.0.1:7890\x7f"):
        r = dummy_api.save_settings({"proxy": bad})
        assert r["ok"] is False
        assert dummy_api._settings.get("proxy") == prev
    norm = app._normalize_settings({"proxy": "http://127.0.0.1:7890\x00bad"})
    assert norm["proxy"] == ""


def test_r2_f05_cleanup_partials_escapes_brackets_cleans_split_streams_and_preserves_siblings(tmp_path):
    # 1) Brackets in filename ([4K] ...) must be escaped and cleaned
    bracket_target = tmp_path / "[4K] 演示视频.mp4"
    bp1 = tmp_path / "[4K] 演示视频.mp4.part"
    bp2 = tmp_path / "[4K] 演示视频.f140.m4a.part"
    bp1.write_bytes(b"p1")
    bp2.write_bytes(b"p2")
    removed = app._cleanup_partial_files(bracket_target)
    assert removed == 2
    assert not bp1.exists() and not bp2.exists()

    # 2) video.mp4 failure cleans video.f140.m4a.part but NEVER deletes sibling video.hd.mp4.part
    target = tmp_path / "video.mp4"
    target.write_bytes(b"final")
    own_p = tmp_path / "video.mp4.part"
    own_f140 = tmp_path / "video.f140.m4a.part"
    own_f137 = tmp_path / "video.f137.mp4.part-Frag2"
    sibling = tmp_path / "video.hd.mp4.part"
    for f in (own_p, own_f140, own_f137, sibling):
        f.write_bytes(b"x")
    removed2 = app._cleanup_partial_files(target)
    assert removed2 == 3
    assert not own_p.exists() and not own_f140.exists() and not own_f137.exists()
    assert sibling.exists(), "sibling job partial video.hd.mp4.part must survive"
    assert target.exists(), "final file must survive"


def test_r2_f06_user32_win64_argtypes_accept_high_handles():
    if os.name != "nt":
        pytest.skip("Windows-only ctypes check")
    user32 = ctypes.windll.user32
    app._configure_user32_win64(user32)
    big_hwnd = 0x180001234
    # Must NOT raise ctypes.ArgumentError / OverflowError on 64-bit handles > 0x7FFFFFFF
    assert user32.IsWindow(big_hwnd) == 0
    assert user32.GetWindowTextLengthW(big_hwnd) == 0
    assert user32.IsZoomed(big_hwnd) == 0


def test_r2_f07_ast_zero_local_import_shadowing_for_all_top_level_imports():
    src = Path(app.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    top_names = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                top_names.add(alias.asname or alias.name)
    shadows = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                if sub is node:
                    continue
                if isinstance(sub, ast.Import):
                    for alias in sub.names:
                        root = (alias.asname or alias.name).split(".")[0]
                        if root in top_names:
                            shadows.append((node.name, sub.lineno, alias.name))
    assert shadows == [], f"Unexpected local imports shadowing top-level modules: {shadows}"


def test_r2_f08_restore_preserves_maximized_window_state():
    calls = []

    class FakeUser32:
        def IsWindowVisible(self, h):
            return True

        def IsIconic(self, h):
            return False

        def IsZoomed(self, h):
            return True

        def ShowWindow(self, h, cmd):
            calls.append(("ShowWindow", h, cmd))
            return 1

        def SetForegroundWindow(self, h):
            calls.append(("SetForegroundWindow", h))
            return 1

    app._restore_and_focus_hwnd(FakeUser32(), 42)
    assert ("ShowWindow", 42, 9) not in calls, "maximized visible window must NOT receive SW_RESTORE(9)"
    assert ("SetForegroundWindow", 42) in calls

    # Hidden maximized window restores with SW_SHOWMAXIMIZED(3), not SW_RESTORE(9)
    calls.clear()

    class HiddenZoomedUser32(FakeUser32):
        def IsWindowVisible(self, h):
            return False

    app._restore_and_focus_hwnd(HiddenZoomedUser32(), 43)
    assert ("ShowWindow", 43, 3) in calls
    assert ("ShowWindow", 43, 9) not in calls


def test_r2_f10_disk_precheck_before_mkdir_and_f12_compound_error_hints(tmp_path, monkeypatch):
    # F-10: low disk space aborts before creating missing subdir and uses error_action="output"
    target_dir = tmp_path / "never_create_me" / "nested"
    mgr = _bare_manager(tmp_path)

    class FakeApi:
        _settings = {"output_dir": str(target_dir), "auto_retry": False}

        def build_download_cmd(self, job):
            pytest.fail("build_download_cmd (and its mkdir) must not run when disk space precheck fails")

        def _tray_notify(self, *a):
            pass

    mgr.api = FakeApi()
    jid = mgr.add_job({"url": "https://example.test/v", "filesize": 500 * 1024 * 1024}, persist=False)
    monkeypatch.setattr(app.shutil, "disk_usage", lambda p: types.SimpleNamespace(total=10**9, used=10**9 - 1024, free=1024))
    mgr._run_job(jid)
    assert mgr.jobs[jid]["error_kind"] == "disk"
    assert mgr.jobs[jid]["error_action"] == "output"
    assert not target_dir.exists()

    # F-12: compound errors match fine-grained hint consistent with kind
    c_live = app.classify_error("ERROR: Video unavailable. This live event will begin in 3 hours.")
    assert c_live["kind"] == "live" and "直播尚未开始" in c_live["friendly"]
    c_proxy = app.classify_error("ERROR: Unable to download webpage: ProxyError('Cannot connect to proxy')")
    assert c_proxy["kind"] == "proxy" and "代理连接失败" in c_proxy["friendly"]
