# -*- coding: utf-8 -*-
"""Regression tests for v1.4.2: download speed acceleration and proxy/TUN/direct modes."""
from __future__ import annotations

import io
import json
import threading
import types
from collections import deque
from pathlib import Path

import app
from core import win32 as core_win32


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


def _fake_aria(tmp_path):
    p = tmp_path / "aria2c.exe"
    p.write_bytes(b"MZ-fake-aria2c")
    return p


# ============================================================
# Download speed: defaults, aria2c multi-connection engine, native fallback
# ============================================================
def test_speed_defaults_and_native_engine_command(dummy_api, tmp_path, monkeypatch):
    assert app.DEFAULT_SETTINGS["fragments"] >= 16
    assert app.DEFAULT_SETTINGS["download_engine"] == "auto"
    dummy_api._settings["output_dir"] = str(tmp_path)
    dummy_api._settings["download_engine"] = "native"
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    monkeypatch.setattr(app, "FFMPEG_DIR", tmp_path)
    monkeypatch.setattr(app, "_find_aria2c", lambda: str(_fake_aria(tmp_path)))
    cmd = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video"})
    assert cmd[cmd.index("--concurrent-fragments") + 1] == "16"
    assert "--downloader" not in cmd
    assert "--downloader-args" not in cmd


def test_auto_engine_uses_aria2c_for_http_and_respects_fragments(dummy_api, tmp_path, monkeypatch):
    dummy_api._settings["output_dir"] = str(tmp_path)
    dummy_api._settings["download_engine"] = "auto"
    dummy_api._settings["fragments"] = 8
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    monkeypatch.setattr(app, "FFMPEG_DIR", tmp_path)
    monkeypatch.setattr(app, "ARIA2C", _fake_aria(tmp_path))
    cmd = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video"})
    dl = cmd[cmd.index("--downloader") + 1]
    assert dl.startswith("http,ftp:") and dl.lower().endswith("aria2c.exe")
    dargs = cmd[cmd.index("--downloader-args") + 1]
    assert dargs == "aria2c:-x8 -s8 -j8"
    assert cmd[cmd.index("--concurrent-fragments") + 1] == "8"

    # Default 16 connections matches aria2c defaults; 32 is clamped to 16 for per-server cap.
    dummy_api._settings["fragments"] = 16
    cmd16 = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video"})
    assert "--downloader" in cmd16 and "--downloader-args" not in cmd16
    dummy_api._settings["fragments"] = 32
    cmd32 = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video"})
    assert "--downloader-args" not in cmd32
    assert cmd32[cmd32.index("--concurrent-fragments") + 1] == "32"

    # Sections/live must not use aria2c (yt-dlp swiches to ffmpeg/hls handling).
    cmd_sec = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video", "sections": "00:10-00:20"})
    assert "--downloader" not in cmd_sec
    cmd_live = app.Api.build_download_cmd(dummy_api, {"url": "https://live.test/r", "mode": "video", "is_live": True})
    assert "--downloader" not in cmd_live
    cmd_native = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video", "_no_aria2": True})
    assert "--downloader" not in cmd_native

    # SOCKS proxies cannot be passed to aria2c via --all-proxy; keep native yt-dlp for them.
    dummy_api._settings["proxy"] = "socks5://127.0.0.1:10808"
    cmd_socks = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video"})
    assert "--downloader" not in cmd_socks and "--proxy" in cmd_socks
    dummy_api._settings["proxy"] = "http://127.0.0.1:7890"
    cmd_http_proxy = app.Api.build_download_cmd(dummy_api, {"url": "https://example.test/v", "mode": "video"})
    assert "--downloader" in cmd_http_proxy
    dummy_api._settings["proxy"] = ""


def test_download_engine_setting_validated(dummy_api):
    r = dummy_api.save_settings({"download_engine": "native", "fragments": 32})
    assert r["ok"] is True
    assert r["settings"]["download_engine"] == "native"
    assert r["settings"]["fragments"] == 32
    r2 = dummy_api.save_settings({"download_engine": "weird"})
    assert r2["ok"] is True
    assert r2["settings"]["download_engine"] == "auto"
    assert "download_engine" in r2.get("warnings", [])
    norm = app._normalize_settings({"download_engine": "bad", "fragments": 999})
    assert norm["download_engine"] == "auto" and norm["fragments"] == 32
    norm2 = app._normalize_settings({"fragments": "bad"})
    assert norm2["fragments"] == 16


# ============================================================
# Proxy modes: rule/global system proxy, TUN, direct, bypass list, fallback
# ============================================================
def test_proxy_bypass_parsing_and_matching():
    pats = core_win32._parse_proxy_bypass("<local>;*.cn;.example.org;10.0.0.1; <-loopback>")
    assert "<local>" in pats and "*.cn" in pats and "<-loopback>" in pats
    assert core_win32._host_bypasses_proxy("localhost", pats) is True
    assert core_win32._host_bypasses_proxy("intranet", pats) is True
    assert core_win32._host_bypasses_proxy("www.bilibili.cn", pats) is True
    assert core_win32._host_bypasses_proxy("api.bilibili.com", pats) is False
    assert core_win32._host_bypasses_proxy("sub.example.org", pats) is True
    assert core_win32._host_bypasses_proxy("10.0.0.1", pats) is True
    assert core_win32._host_bypasses_proxy("", pats) is False


def test_net_args_skips_proxy_for_bypass_and_respects_tun_and_manual(dummy_api, monkeypatch):
    dummy_api._settings.update({"proxy": "", "use_system_proxy": True})
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7897")
    monkeypatch.setattr(app, "_get_system_proxy_bypass", lambda: "<local>;*.cn")
    args_cn = dummy_api.net_args(url="https://www.bilibili.cn/video/1")
    assert "--proxy" not in args_cn
    args_global = dummy_api.net_args(url="https://www.youtube.com/watch?v=1")
    assert args_global[args_global.index("--proxy") + 1] == "http://127.0.0.1:7897"

    # Manual proxy always wins even for a bypass-listed host.
    dummy_api._settings["proxy"] = "http://127.0.0.1:7890"
    args_manual = dummy_api.net_args(url="https://www.bilibili.cn/video/1")
    assert args_manual[args_manual.index("--proxy") + 1] == "http://127.0.0.1:7890"

    # TUN mode with no system proxy: direct (TUN intercepts transparently), no --proxy.
    dummy_api._settings.update({"proxy": "", "use_system_proxy": True})
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: ["Mihomo"])
    assert "--proxy" not in dummy_api.net_args(url="https://www.youtube.com/watch?v=1")


def test_tun_adapter_detection_tokens():
    adapters = [
        {"name": "Clash", "desc": "Wintun Userspace Tunnel"},
        {"name": "Ethernet", "desc": "Realtek PCIe GbE Family Controller"},
        {"name": "Meta", "desc": ""},
        {"name": "tun0", "desc": ""},
        {"name": "sing-box", "desc": "TUN"},
    ]
    found = core_win32._detect_tun_adapters(adapters)
    assert "Clash" in found and "Meta" in found and "tun0" in found and "sing-box" in found
    assert "Ethernet" not in found
    assert core_win32._is_tun_adapter_name("TAP-Windows Adapter V9") is True
    assert core_win32._is_tun_adapter_name("Intel(R) Wi-Fi 6E AX211") is False


def test_detect_network_mode_system_tun_direct(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "_get_system_proxy_bypass", lambda: "")
    # TUN active, system proxy absent
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: ["Mihomo"])
    det = dummy_api.detect_system_proxy()
    assert det["ok"] is True and det["mode"] == "tun" and det["proxy"] == ""
    assert "TUN" in det["message"]

    # System proxy configured (rule/global) and alive
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7897")
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: [])
    monkeypatch.setattr(app, "_proxy_endpoint_listening", lambda p, timeout=0.25: True)
    det2 = dummy_api.detect_system_proxy()
    assert det2["ok"] is True and det2["mode"] == "system" and det2["proxy"] == "http://127.0.0.1:7897"
    assert det2["proxy_alive"] is True

    # Dead local proxy -> still reports proxy, but notes fallback
    monkeypatch.setattr(app, "_proxy_endpoint_listening", lambda p, timeout=0.25: False)
    det3 = dummy_api.detect_system_proxy()
    assert det3["ok"] is True and det3["proxy_alive"] is False and "未监听" in det3["message"]

    # Direct
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: [])
    det4 = dummy_api.detect_system_proxy()
    assert det4["ok"] is False and det4["mode"] == "direct"


def test_can_fallback_direct_scope(dummy_api, monkeypatch):
    dummy_api._settings.update({"proxy": "", "use_system_proxy": True})
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7897")
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: [])
    monkeypatch.setattr(app, "_proxy_endpoint_listening", lambda p, timeout=0.25: False)
    assert dummy_api._can_fallback_direct() is True
    assert dummy_api._auto_proxy_dead() is True

    monkeypatch.setattr(app, "_proxy_endpoint_listening", lambda p, timeout=0.25: True)
    assert dummy_api._auto_proxy_dead() is False

    # Remote proxy / manual proxy must never be bypassed silently.
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://10.1.2.3:3128")
    assert dummy_api._can_fallback_direct() is False
    dummy_api._settings["proxy"] = "http://127.0.0.1:7890"
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7897")
    assert dummy_api._can_fallback_direct() is False


def test_parse_url_dead_proxy_goes_direct_and_alive_proxy_failure_retries_direct(dummy_api, tmp_path, monkeypatch):
    dummy_api._settings.update({"proxy": "", "use_system_proxy": True})
    monkeypatch.setattr(app, "YTDLP", tmp_path / "yt-dlp.exe")
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7897")
    monkeypatch.setattr(app, "_get_system_proxy_bypass", lambda: "")
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: [])
    good_info = json.dumps({
        "id": "v1", "title": "t", "webpage_url": "https://example.test/v",
        "formats": [{"format_id": "18", "ext": "mp4", "height": 720, "vcodec": "avc1", "acodec": "mp4a", "url": "https://cdn.test/v.mp4"}],
    })
    calls = []

    def fake_run(cmd, timeout=40, on_start=None, **kw):
        calls.append(list(cmd))
        return 0, good_info

    monkeypatch.setattr(app, "run_capture", fake_run)
    monkeypatch.setattr(app, "_proxy_endpoint_listening", lambda p, timeout=0.25: False)
    r = dummy_api.parse_url("https://example.test/v")
    assert r["ok"] is True
    assert len(calls) == 1 and "--proxy" not in calls[0]

    # Proxy port alive but request fails with proxy error -> retry once via direct.
    calls.clear()
    state = {"n": 0}

    def flaky_run(cmd, timeout=40, on_start=None, **kw):
        calls.append(list(cmd))
        state["n"] += 1
        if state["n"] == 1:
            return 1, "ERROR: Unable to download webpage: ProxyError('Unable to connect to proxy')"
        return 0, good_info

    monkeypatch.setattr(app, "run_capture", flaky_run)
    monkeypatch.setattr(app, "_proxy_endpoint_listening", lambda p, timeout=0.25: True)
    r2 = dummy_api.parse_url("https://example.test/v")
    assert r2["ok"] is True
    assert len(calls) == 2
    assert "--proxy" in calls[0] and "--proxy" not in calls[1]


def test_run_job_proxy_failure_switches_to_direct_retry(tmp_path, monkeypatch):
    mgr = _bare_manager(tmp_path)
    mgr.jobs["j1"] = {"id": "j1", "url": "https://example.test/v", "status": "queued", "mode": "video",
                      "selector": "bv*+ba/b", "title": "t", "percent": 0, "attempts": 0, "subtitles": False}

    class ProxyFailProc:
        pid = 99001
        stdout = io.StringIO("ERROR: Unable to download webpage: ProxyError('Unable to connect to proxy')\n")

        def poll(self):
            return 1

        def wait(self):
            return 1

        def kill(self):
            pass

    class FailApi:
        _settings = {"auto_retry": True, "output_dir": str(tmp_path)}

        def build_download_cmd(self, job):
            if job.get("_direct"):
                return ["fake-ytdlp", "--", job["url"]]
            return ["fake-ytdlp", "--proxy", "http://127.0.0.1:7897", "--", job["url"]]

        def _auto_proxy_dead(self):
            return False

        def _can_fallback_direct(self):
            return True

        def _tray_notify(self, *a, **k):
            pass

    mgr.api = FailApi()
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **k: ProxyFailProc())
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_terminate_process", lambda p, **k: None)
    monkeypatch.setattr(app, "_set_download_sleep_guard", lambda on: True)
    timers = []

    class DummyTimer:
        def __init__(self, delay, fn, args=()):
            self.delay = delay
            self.fn = fn
            self.args = args
            self.daemon = True
            self.canceled = False
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            self.canceled = True

    monkeypatch.setattr(app.threading, "Timer", DummyTimer)
    app.DownloadManager._run_job(mgr, "j1")
    j = mgr.jobs["j1"]
    assert j["_direct"] is True, "auto system proxy failure must fall back to direct next attempt"
    assert j["retrying"] is True
    assert "直连" in j["stage"]
    assert timers and timers[0].delay == 1


def test_test_proxy_supports_direct_and_tun_routes(dummy_api, monkeypatch):
    dummy_api._settings.update({"proxy": "", "use_system_proxy": False})
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    monkeypatch.setattr(app, "_curl_exe", lambda: "curl.exe")
    seen = []

    def fake_run(argv, **kw):
        seen.append((list(argv), kw))
        if "bilibili" in argv[-1]:
            return types.SimpleNamespace(returncode=0, stdout=b"200", stderr=b"")
        return types.SimpleNamespace(returncode=0, stdout=b"204", stderr=b"")

    monkeypatch.setattr(app.subprocess, "run", fake_run)
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: [])
    r = dummy_api.test_proxy(None)
    assert r["ok"] is True and r["route"] == "direct"
    assert "直连" in r["message"] and "国内可用" in r["message"] and "海外可用" in r["message"]
    assert all("--config" not in argv for argv, _kw in seen)
    assert all("input" not in kw for _argv, kw in seen)

    seen.clear()
    monkeypatch.setattr(app, "_detect_tun_adapters", lambda: ["Mihomo"])
    r2 = dummy_api.test_proxy(None)
    assert r2["ok"] is True and r2["route"] == "tun" and "TUN" in r2["message"]

    r3 = dummy_api.test_proxy("")
    assert r3["ok"] is False


def test_socks_dead_proxy_error_classified_and_download_falls_back_direct(tmp_path, monkeypatch):
    import core.errors as core_errors
    raw = ("ERROR: [generic] v: Unable to download webpage: SocksHTTPSConnection(host='example.test', port=443): "
           "Failed to establish a new connection: [WinError 10061] 由于目标计算机积极拒绝，无法连接。 "
           "(caused by TransportError(\"SocksHTTPSConnection(host='example.test', port=443)\"))")
    cls = core_errors.classify_error(raw)
    assert cls["kind"] == "proxy"
    assert app._looks_like_proxy_transport_error(raw) is True
    assert app._looks_like_proxy_transport_error("ERROR: timed out") is False

    mgr = _bare_manager(tmp_path)
    mgr.jobs["j1"] = {"id": "j1", "url": "https://example.test/v", "status": "queued", "mode": "video",
                      "selector": "bv*+ba/b", "title": "t", "percent": 0, "attempts": 0, "subtitles": False}
    built = []

    class SocksFailProc:
        pid = 99002
        stdout = io.StringIO(raw + "\n")

        def poll(self):
            return 1

        def wait(self):
            return 1

        def kill(self):
            pass

    class FailApi:
        _settings = {"auto_retry": True, "output_dir": str(tmp_path)}

        def build_download_cmd(self, job):
            built.append(bool(job.get("_direct")))
            return ["fake-ytdlp", "--proxy", "socks5://127.0.0.1:7897", "--", job["url"]]

        def _auto_proxy_dead(self):
            return False

        def _can_fallback_direct(self):
            return True

        def _tray_notify(self, *a, **k):
            pass

    mgr.api = FailApi()
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **k: SocksFailProc())
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_terminate_process", lambda p, **k: None)
    monkeypatch.setattr(app, "_set_download_sleep_guard", lambda on: True)
    timers = []

    class DummyTimer:
        def __init__(self, delay, fn, args=()):
            self.delay = delay
            self.fn = fn
            self.args = args
            self.daemon = True
            self.canceled = False
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            self.canceled = True

    monkeypatch.setattr(app.threading, "Timer", DummyTimer)
    app.DownloadManager._run_job(mgr, "j1")
    j = mgr.jobs["j1"]
    assert j["_direct"] is True
    assert j["retrying"] is True and "直连" in j["stage"]
    assert timers and timers[0].delay == 1


def test_run_job_preflight_dead_system_proxy_uses_direct_immediately(tmp_path, monkeypatch):
    mgr = _bare_manager(tmp_path)
    mgr.jobs["j1"] = {"id": "j1", "url": "https://example.test/v", "status": "queued", "mode": "video",
                      "selector": "bv*+ba/b", "title": "t", "percent": 0, "attempts": 0, "subtitles": False}
    built = []

    class OkProc:
        pid = 99003
        stdout = io.StringIO("")

        def poll(self):
            return 0

        def wait(self):
            return 0

        def kill(self):
            pass

    class PreflightApi:
        _settings = {"auto_retry": True, "output_dir": str(tmp_path), "mode": "video"}

        def build_download_cmd(self, job):
            built.append(bool(job.get("_direct")))
            if job.get("_direct"):
                return ["fake-ytdlp", "--", job["url"]]
            return ["fake-ytdlp", "--proxy", "socks5://127.0.0.1:7897", "--", job["url"]]

        def _auto_proxy_dead(self):
            return True

        def _tray_notify(self, *a, **k):
            pass

    mgr.api = PreflightApi()
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **k: OkProc())
    monkeypatch.setattr(app, "_attach_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_close_proc_job", lambda p: None)
    monkeypatch.setattr(app, "_terminate_process", lambda p, **k: None)
    monkeypatch.setattr(app, "_set_download_sleep_guard", lambda on: True)
    monkeypatch.setattr(app, "_media_audio_stream_present", lambda p: True)
    app.DownloadManager._run_job(mgr, "j1")
    assert built == [True], "dead auto system proxy must switch to direct before building command"
    assert mgr.jobs["j1"]["status"] == "done"
