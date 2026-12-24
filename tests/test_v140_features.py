# -*- coding: utf-8 -*-
"""Comprehensive regression tests for all 12 v1.4.0 upgrades."""
from __future__ import annotations

import ast
import io
import json
import os
import threading
import time
import types
from pathlib import Path

import pytest

import app
from core import auth as core_auth
from core import errors as core_errors
from core import media as core_media
from core import win32 as core_win32


# ============================================================
# 1. Cold-start async environment probing (non-blocking Api.__init__)
# ============================================================
def test_v140_async_env_probe_does_not_block_init(api_env, monkeypatch):
    gate = threading.Event()
    called = []

    def slow_detect():
        called.append("runtimes")
        gate.wait(timeout=3)
        return [{"name": "deno", "path": "C:\\bin\\deno.exe"}]

    def slow_capture(cmd, timeout=20, **kw):
        called.append(cmd[0])
        gate.wait(timeout=3)
        if "--version" in cmd:
            return 0, "2026.12.24\n"
        return 0, "ffmpeg version 7.1-full_build\n"

    fake_ytdlp = api_env / "yt-dlp.exe"
    fake_ffmpeg = api_env / "ffmpeg.exe"
    fake_ytdlp.write_bytes(b"MZ")
    fake_ffmpeg.write_bytes(b"MZ")
    monkeypatch.setattr(app, "YTDLP", fake_ytdlp)
    monkeypatch.setattr(app, "FFMPEG", fake_ffmpeg)
    monkeypatch.setattr(app, "detect_runtimes", slow_detect)
    monkeypatch.setattr(app, "run_capture", slow_capture)
    monkeypatch.setattr(app, "log", lambda *a, **k: None)

    t0 = time.monotonic()
    api = app.Api()
    elapsed = time.monotonic() - t0
    assert elapsed < 0.8, f"Api.__init__ blocked for {elapsed:.2f}s"

    boot = api.bootstrap()
    assert boot["env_probing"] is True
    assert boot["ytdlp_ok"] is True
    assert boot["ffmpeg_ok"] is True

    gate.set()
    deadline = time.monotonic() + 3.0
    st = api.env_status()
    while not st["done"] and time.monotonic() < deadline:
        time.sleep(0.03)
        st = api.env_status()
    assert st["done"] is True
    assert st["ytdlp_version"] == "2026.12.24"
    assert st["ffmpeg_version"] == "7.1"
    assert st["runtimes"] == [{"name": "deno", "path": "C:\\bin\\deno.exe"}]


# ============================================================
# 3. Windows sleep guard while downloads run & release on exit
# ============================================================
def test_v140_sleep_guard_toggles_with_running_jobs_and_cleanup(dummy_api, api_env, monkeypatch):
    calls = []
    monkeypatch.setattr(app, "_set_download_sleep_guard", lambda on: calls.append(bool(on)) or True)
    monkeypatch.setattr(app, "_attach_proc_job", lambda proc: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda proc: None)
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")

    proceed = threading.Event()

    class FakeProc:
        def __init__(self):
            self.pid = 4242
            self.stdout = self
            self._emitted = False
            self._done = False

        def readline(self):
            if not self._emitted:
                self._emitted = True
                proceed.wait(timeout=3)
                return "@PROG|100.0%|5.0MiB/s|00:00|100|100|100\n"
            return ""

        def poll(self):
            return 0 if self._done else None

        def wait(self):
            self._done = True
            return 0

    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **kw: FakeProc())
    dummy_api._tray_notify = lambda *a, **k: None
    mgr = app.DownloadManager(dummy_api)
    dummy_api._manager = mgr

    jid = mgr.add_job({"url": "https://example.com/v1", "title": "sleep-test"})
    assert jid
    deadline = time.monotonic() + 3.0
    while True not in calls and time.monotonic() < deadline:
        time.sleep(0.02)
    assert calls[0] is True, "sleep guard must turn ON when download starts"

    proceed.set()
    deadline = time.monotonic() + 3.0
    while (len(calls) < 2 or calls[-1] is not False) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert calls[-1] is False, "sleep guard must turn OFF when running jobs drop to 0"

    # Exit cleanup always defensively releases sleep guard
    calls.clear()
    dummy_api._tray_stop = lambda: None
    app._cleanup_on_exit(dummy_api)
    assert False in calls


# ============================================================
# 4. Safe direct media open_file whitelist
# ============================================================
def test_v140_open_file_media_whitelist_and_reject_executables(dummy_api, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(p), raising=False)

    # Allowed media / subtitle / cover files
    for name in ("clip.mp4", "song.mp3", "sub.srt", "cover.jpg", "stream.ts"):
        f = tmp_path / name
        f.write_bytes(b"ok")
        r = dummy_api.open_file(str(f))
        assert r["ok"] is True, f"should allow {name}: {r}"
    assert len(opened) == 5

    # Dangerous / non-media files MUST be rejected without calling os.startfile
    opened.clear()
    for bad in ("evil.exe", "run.bat", "script.cmd", "hack.ps1", "drop.vbs", "link.lnk", "page.html", "noext"):
        f = tmp_path / bad
        f.write_bytes(b"bad")
        r = dummy_api.open_file(str(f))
        assert r["ok"] is False, f"must reject {bad}"
        assert "安全" in r["message"]
    assert opened == []

    # Missing file and control characters rejected
    assert dummy_api.open_file(str(tmp_path / "missing.mp4"))["ok"] is False
    assert dummy_api.open_file("C:\\a.mp4\nC:\\b.exe")["ok"] is False
    assert opened == []


# ============================================================
# 5. System proxy detection, auto-follow & dual-route test_proxy
# ============================================================
def test_v140_system_proxy_normalization_and_auto_follow(dummy_api, monkeypatch):
    assert core_win32._normalize_system_proxy_entry("127.0.0.1:7890") == "http://127.0.0.1:7890"
    assert core_win32._normalize_system_proxy_entry("http=127.0.0.1:7890;https=127.0.0.1:7891") == "http://127.0.0.1:7891"
    assert core_win32._normalize_system_proxy_entry("socks=127.0.0.1:1080") == "socks5://127.0.0.1:1080"
    assert core_win32._normalize_system_proxy_entry("127.0.0.1:7890\nmalicious") == ""

    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7897")
    det = dummy_api.detect_system_proxy()
    assert det["ok"] is True and det["proxy"] == "http://127.0.0.1:7897"

    # Off by default when manual proxy empty
    dummy_api._settings["proxy"] = ""
    dummy_api._settings["use_system_proxy"] = False
    assert "--proxy" not in dummy_api.net_args()

    # Enabled: uses detected system proxy
    dummy_api._settings["use_system_proxy"] = True
    args = dummy_api.net_args()
    assert "--proxy" in args and "http://127.0.0.1:7897" in args

    # Manual proxy takes precedence over system proxy
    dummy_api._settings["proxy"] = "socks5://127.0.0.1:10808"
    args2 = dummy_api.net_args()
    assert args2[args2.index("--proxy") + 1] == "socks5://127.0.0.1:10808"


def test_v140_dual_route_test_proxy_reports_cn_and_global(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "_curl_exe", lambda: "curl.exe")
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7890")
    dummy_api._settings["proxy"] = ""
    dummy_api._settings["use_system_proxy"] = True

    def fake_run(argv, **kw):
        url = argv[-1]
        if "bilibili" in url:
            return types.SimpleNamespace(returncode=0, stdout=b"200", stderr=b"")
        return types.SimpleNamespace(returncode=28, stdout=b"000", stderr=b"Operation timed out")

    monkeypatch.setattr(app.subprocess, "run", fake_run)
    r = dummy_api.test_proxy(None)
    assert r["ok"] is True
    assert r["results"]["cn"]["ok"] is True
    assert r["results"]["global"]["ok"] is False
    assert "国内可用" in r["message"] and "海外不通" in r["message"]


# ============================================================
# 6. Auto-retry sets retrying=True during countdown & False on final fail
# ============================================================
def test_v140_auto_retry_sets_retrying_flag_cleanly(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "_attach_proc_job", lambda proc: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda proc: None)
    monkeypatch.setattr(app, "_set_download_sleep_guard", lambda on: True)
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")

    class FailProc:
        def __init__(self):
            self.pid = 999
            self.stdout = io.StringIO("ERROR: unable to download webpage: timed out\n")

        def poll(self):
            return 1

        def wait(self):
            return 1

    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **kw: FailProc())
    dummy_api._tray_notify = lambda *a, **k: None
    dummy_api._settings["auto_retry"] = True

    # Prevent timer from firing during assertion window
    started_timers = []

    class DummyTimer:
        def __init__(self, delay, fn, args=()):
            self.delay = delay
            self.fn = fn
            self.args = args
            self.daemon = True
            self.canceled = False

        def start(self):
            started_timers.append(self)

        def cancel(self):
            self.canceled = True

    monkeypatch.setattr(app.threading, "Timer", DummyTimer)
    mgr = app.DownloadManager(dummy_api)

    # First attempt fails with network error -> retrying=True
    jid = mgr.add_job({"url": "https://example.com/net", "title": "net-fail", "attempts": 0})
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        snap = mgr.snapshot()["jobs"][0]
        if snap["status"] == "error":
            break
        time.sleep(0.02)
    snap = mgr.snapshot()["jobs"][0]
    assert snap["status"] == "error"
    assert snap["retrying"] is True
    assert "秒后自动重试" in snap["stage"]
    assert len(started_timers) == 1

    # Canceling during retry clears retrying flag and cancels timer
    mgr.cancel_job(jid)
    snap2 = mgr.snapshot()["jobs"][0]
    assert snap2["status"] == "canceled"
    assert snap2["retrying"] is False
    assert started_timers[0].canceled is True

    # Final attempt (attempts=2) fails -> retrying=False
    jid2 = mgr.add_job({"url": "https://example.com/net2", "title": "net-final", "attempts": 2})
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        j = next((x for x in mgr.snapshot()["jobs"] if x["id"] == jid2), None)
        if j and j["status"] == "error":
            break
        time.sleep(0.02)
    j2 = next(x for x in mgr.snapshot()["jobs"] if x["id"] == jid2)
    assert j2["status"] == "error"
    assert j2["retrying"] is False
    assert j2["stage"] == ""


# ============================================================
# 7. Preferred mode & quality persistence and normalization
# ============================================================
def test_v140_preferred_mode_and_quality_settings(dummy_api):
    r = dummy_api.save_settings({"preferred_mode": "audio", "preferred_quality": "1080", "use_system_proxy": True})
    assert r["ok"] is True
    assert r["settings"]["preferred_mode"] == "audio"
    assert r["settings"]["preferred_quality"] == "1080"
    assert r["settings"]["use_system_proxy"] is True

    # Invalid values normalize safely back to defaults
    r2 = dummy_api.save_settings({"preferred_mode": "bad_mode", "preferred_quality": "9999"})
    assert r2["ok"] is True
    assert r2["settings"]["preferred_mode"] == "video"
    assert r2["settings"]["preferred_quality"] == "best"


# ============================================================
# 8. Live stream recording flags & graceful stop_live_job preserves file
# ============================================================
def test_v140_live_cmd_and_graceful_stop_saves_recorded_file(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "_attach_proc_job", lambda proc: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda proc: None)
    monkeypatch.setattr(app, "_set_download_sleep_guard", lambda on: True)
    monkeypatch.setattr(app, "_restrict_acl", lambda p: None)
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")

    cmd = dummy_api.build_download_cmd({"url": "https://live.example/room", "mode": "video", "is_live": True})
    assert "--hls-use-mpegts" in cmd
    assert "--no-part" in cmd

    out_dir = Path(dummy_api._settings["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    recorded_file = out_dir / "live_clip.mp4"
    stop_evt = threading.Event()
    popen_flags = []

    class LiveFakeProc:
        def __init__(self):
            self.pid = 7777
            self.stdout = self
            self._step = 0
            self._rc = None

        def readline(self):
            if self._step == 0:
                self._step = 1
                recorded_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"A" * 2048)
                return f"@TMP|{recorded_file}|mp4\n"
            if self._step == 1:
                self._step = 2
                return "@PROG|0.0%|1.2MiB/s|NA|2048|NA|NA\n"
            stop_evt.wait(timeout=4)
            return ""

        def poll(self):
            return self._rc

        def wait(self):
            self._rc = 130  # typical CTRL_BREAK / SIGINT exit code
            return self._rc

    def fake_popen(argv, **kw):
        popen_flags.append(kw.get("creationflags", 0))
        return LiveFakeProc()

    graceful_called = []

    def fake_graceful(proc, wait_seconds=5.0, fallback_kill=None):
        graceful_called.append(proc.pid)
        stop_evt.set()
        return True

    monkeypatch.setattr(app.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(app, "stop_live_process_gracefully", fake_graceful)
    notified = []
    dummy_api._tray_notify = lambda title, msg: notified.append((title, msg))

    mgr = app.DownloadManager(dummy_api)
    dummy_api._manager = mgr
    jid = mgr.add_job({"url": "https://live.example/room", "title": "测试直播", "is_live": True})
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        j = mgr.snapshot()["jobs"][0]
        if j["status"] == "running" and j["downloaded"] >= 2048:
            break
        time.sleep(0.02)

    if os.name == "nt":
        assert popen_flags and (popen_flags[0] & app.CREATE_NEW_PROCESS_GROUP) != 0

    res = dummy_api.stop_live_job(jid)
    assert res["ok"] is True

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        j = mgr.snapshot()["jobs"][0]
        if j["status"] in ("done", "canceled", "error"):
            break
        time.sleep(0.02)
    j = mgr.snapshot()["jobs"][0]
    assert graceful_called == [7777]
    assert j["status"] == "done"
    assert j["filepath"] == str(recorded_file)
    assert "停止并保存" in j["stage"]
    assert recorded_file.is_file() and recorded_file.stat().st_size > 2000
    assert any("已保存" in t for t, _ in notified)


# ============================================================
# 10. Multi-platform online login verification (5 platforms)
# ============================================================
def test_v140_multi_platform_online_login_verification(dummy_api, monkeypatch):
    assert set(core_auth.ONLINE_VERIFY_PLATFORMS) == {"哔哩哔哩", "YouTube", "微博", "抖音", "小红书"}

    # YouTube: valid vs redirect-to-ServiceLogin expired vs missing key
    yt_cookies = [{"domain": ".youtube.com", "name": "SAPISID", "value": "abc"}]
    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (200, '{"LOGGED_IN":true,"accountName":{"simpleText":"Alice"}}', ""))
    r = dummy_api._platform_account("YouTube", yt_cookies)
    assert r == {"checked": True, "valid": True, "account": "Alice", "reason": ""}

    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (302, "", "https://accounts.google.com/ServiceLogin"))
    r = dummy_api._platform_account("YouTube", yt_cookies)
    assert r["checked"] is True and r["valid"] is False and r["reason"] == "expired"

    # Weibo: valid vs expired
    wb_cookies = [{"domain": ".weibo.com", "name": "SUB", "value": "subval"}]
    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (200, json.dumps({"ok": 1, "data": {"login": True, "uid": "12345"}}), ""))
    r = dummy_api._platform_account("微博", wb_cookies)
    assert r["checked"] is True and r["valid"] is True and "12345" in r["account"]

    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (200, json.dumps({"ok": 1, "data": {"login": False}}), ""))
    r = dummy_api._platform_account("微博", wb_cookies)
    assert r["checked"] is True and r["valid"] is False and r["reason"] == "expired"

    # Xiaohongshu: valid vs guest expired
    xhs_cookies = [{"domain": ".xiaohongshu.com", "name": "web_session", "value": "sess"}]
    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (200, json.dumps({"success": True, "data": {"guest": False, "nickname": "小红"}}), ""))
    r = dummy_api._platform_account("小红书", xhs_cookies)
    assert r == {"checked": True, "valid": True, "account": "小红", "reason": ""}

    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (200, json.dumps({"success": True, "data": {"guest": True}}), ""))
    r = dummy_api._platform_account("小红书", xhs_cookies)
    assert r["checked"] is True and r["valid"] is False and r["reason"] == "expired"

    # Douyin: valid vs 401 expired vs network error
    dy_cookies = [{"domain": ".douyin.com", "name": "sessionid", "value": "dysess"}]
    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (200, json.dumps({"status_code": 0, "user": {"nickname": "抖友"}}), ""))
    r = dummy_api._platform_account("抖音", dy_cookies)
    assert r == {"checked": True, "valid": True, "account": "抖友", "reason": ""}

    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (401, "", ""))
    r = dummy_api._platform_account("抖音", dy_cookies)
    assert r["checked"] is True and r["valid"] is False and r["reason"] == "expired"

    monkeypatch.setattr(dummy_api, "_http_get_probe", lambda *a, **k: (0, "", ""))
    r = dummy_api._platform_account("抖音", dy_cookies)
    assert r["checked"] is False and r["valid"] is None and r["reason"] == "network"


# ============================================================
# 11. Modularity: core/* exports, dead Api methods removed, AST clean
# ============================================================
def test_v140_core_modularity_and_dead_methods_removed():
    # Dead unexposed Api methods removed while DownloadManager methods remain intact
    assert not hasattr(app.Api, "retry_job")
    assert not hasattr(app.Api, "clear_finished")
    assert hasattr(app.DownloadManager, "retry_job")
    assert hasattr(app.DownloadManager, "clear_finished")

    # New JS_API_WHITELIST endpoints exist on Api & JsApiFacade
    for name in ("env_status", "detect_system_proxy", "open_file", "stop_live_job"):
        assert name in app.JS_API_WHITELIST
        assert callable(getattr(app.Api, name))
        assert callable(getattr(app.JsApiFacade, name))

    # Backward-compatible re-exports on app match core modules
    assert app.classify_error is core_errors.classify_error
    assert app._clamp_window_geom is core_win32._clamp_window_geom
    assert app.validate_safe_media_path is core_media.validate_safe_media_path
    assert app.check_platform_account is core_auth.check_platform_account

    # AST hygiene across core/*.py: no local ctypes shadowing
    core_dir = Path(app.__file__).resolve().parent / "core"
    for py_file in sorted(core_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Import):
                        for alias in sub.names:
                            assert alias.name != "ctypes", f"local ctypes import in {py_file.name}:{node.name}"
