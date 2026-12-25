# -*- coding: utf-8 -*-
"""Regression tests for v1.4.3: local-browser login detection, automatic proxy policy, sidebar shell."""
from __future__ import annotations

import time
from pathlib import Path

import app
from core import auth as core_auth


def _cookie(name, value, domain, expires=None):
    return {
        "name": name, "value": value, "domain": domain, "path": "/",
        "secure": True, "httpOnly": True,
        "expires": expires if expires is not None else time.time() + 86400,
    }


def test_backend_auto_proxy_is_default_policy(dummy_api):
    assert app.DEFAULT_SETTINGS["use_system_proxy"] is True
    assert app._normalize_settings({"use_system_proxy": False})["use_system_proxy"] is True
    r = dummy_api.save_settings({"use_system_proxy": False})
    assert r["ok"] is True and r["settings"]["use_system_proxy"] is True


def test_browser_login_scan_reports_logged_in_platforms_and_cleans_exports(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")
    ex_edge = api_env / "probe_edge.txt"
    ex_chrome = api_env / "probe_chrome.txt"
    app._write_cookies_file([
        _cookie("SESSDATA", "FAKE_BILI", ".bilibili.com"),
        _cookie("bili_jct", "FAKE_JCT", ".bilibili.com"),
    ], str(ex_edge))
    app._write_cookies_file([
        _cookie("auth_token", "FAKE_X", ".x.com"),
        _cookie("LOGIN_INFO", "FAKE_YT", ".youtube.com"),
        _cookie("SAPISID", "FAKE_SAP", ".google.com"),
    ], str(ex_chrome))
    exports = {"edge": ex_edge, "chrome": ex_chrome}
    monkeypatch.setattr(app, "browsers_info", lambda: [
        {"id": "edge", "name": "Edge", "installed": True, "running": True, "readable_while_running": False},
        {"id": "chrome", "name": "Chrome", "installed": True, "running": False, "readable_while_running": False},
    ])
    monkeypatch.setattr(dummy_api, "_probe_browser_cookies", lambda bid: {
        "ok": True, "code": "ok", "cookies": 3, "export": str(exports[bid]),
    })
    res = dummy_api.browser_login_scan()
    assert res["ok"] is True
    by_browser = {b["id"]: b for b in res["browsers"]}
    assert set(by_browser["edge"]["platforms"]) == {"哔哩哔哩"}
    assert set(by_browser["chrome"]["platforms"]) == {"X（Twitter）", "YouTube"}
    got = {(d["platform"], d["browser"]) for d in res["detected"]}
    assert ("X（Twitter）", "chrome") in got and ("哔哩哔哩", "edge") in got
    assert "检测到" in res["message"]
    # Probe exports must never linger.
    assert not ex_edge.exists() and not ex_chrome.exists()


def test_auto_login_without_target_collects_all_logged_in_platforms(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")
    exp = api_env / "probe_all.txt"
    app._write_cookies_file([
        _cookie("SESSDATA", "FAKE_BILI", ".bilibili.com"),
        _cookie("auth_token", "FAKE_X", ".x.com"),
        _cookie("SESSION_SECRET", "FAKE_BANK", ".bank.example"),
    ], str(exp))
    monkeypatch.setattr(app, "browsers_info", lambda: [
        {"id": "edge", "name": "Edge", "installed": True, "running": False, "readable_while_running": False},
    ])
    monkeypatch.setattr(dummy_api, "_probe_browser_cookies", lambda bid: {
        "ok": True, "code": "ok", "cookies": 3, "export": str(exp),
    })
    res = dummy_api.auto_login()
    assert res["ok"] is True, res
    assert set(res["platforms"]) == {"哔哩哔哩", "X（Twitter）"}
    assert ("哔哩哔哩", "edge") in {(d["platform"], d["browser"]) for d in res["detected"]}
    snap = app.DATA_DIR / "cookies.txt"
    txt = snap.read_text(encoding="utf-8")
    assert "FAKE_BILI" in txt and "FAKE_X" in txt and "FAKE_BANK" not in txt
    assert not exp.exists()
    assert dummy_api._settings["cookie_mode"] == "browser"


def test_embedded_login_finish_falls_back_to_local_browser_login(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(dummy_api, "_platform_account", lambda platform, cookies: {
        "checked": False, "valid": None, "account": "", "reason": "unsupported",
    })
    # Embedded window only has guest cookies (no auth_token) -> not logged in by CDP.
    monkeypatch.setattr(dummy_api, "_embedded_cookies", lambda port=None: [_cookie("guest_id", "g", ".x.com")])
    x_cookies = [_cookie("auth_token", "FAKE_AUTH", ".x.com")]
    monkeypatch.setattr(dummy_api, "_local_platform_login", lambda platform, browser_id=None: {
        "ok": True, "browser": {"id": "edge", "name": "Edge"}, "cookies": x_cookies, "count": 1, "errors": [],
    })
    dummy_api._login_epoch = 0
    s = {
        "platform": "X（Twitter）", "result": None, "closed": False, "stop": False,
        "started": time.time(), "window": None, "proc": None, "port": 19998,
        "domain_cookies": 1, "epoch": 0, "local_scan": True,
        "local_scanning": False, "last_local_scan": 0.0, "local_hint": "",
    }
    dummy_api._login_state = s
    res = dummy_api.embedded_login_finish()
    assert res["ok"] is True, res
    assert res["source_browser"] == "Edge"
    assert "本机 Edge" in res["message"]
    assert res["browser_name"].endswith("Edge")
    assert dummy_api._settings["cookie_mode"] in ("file", "browser")


def test_embedded_monitor_auto_finishes_when_local_browser_login_appears(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(dummy_api, "_platform_account", lambda platform, cookies: {
        "checked": False, "valid": None, "account": "", "reason": "unsupported",
    })
    x_cookies = [_cookie("auth_token", "FAKE_LOCAL_AUTH", ".x.com")]

    class FakeProc:
        def poll(self):
            return None

    proc = FakeProc()
    monkeypatch.setattr(app, "_terminate_process", lambda p: None)
    dummy_api._login_epoch = 5
    s = {
        "platform": "X（Twitter）", "result": None, "closed": False, "stop": False,
        "started": time.time(), "window": None, "proc": proc, "port": 19997,
        "domain_cookies": 0, "epoch": 5, "local_scan": True,
        "local_scanning": True, "last_local_scan": 0.0, "local_hint": "",
    }
    old_fp = app._platform_auth_fingerprint([], "X（Twitter）")
    new_fp = app._platform_auth_fingerprint(x_cookies, "X（Twitter）")
    assert old_fp != new_fp
    s["baseline"] = {"chrome": old_fp}
    dummy_api._login_state = s
    monkeypatch.setattr(dummy_api, "_local_platform_login", lambda platform, browser_id=None: {
        "ok": True, "browser": {"id": "chrome", "name": "Chrome"}, "cookies": x_cookies, "count": 1,
        "errors": [], "auth_fp": new_fp,
    })
    dummy_api._monitor_local_browser_login(s, "X（Twitter）", 5)
    assert s["result"] is not None and s["result"]["ok"] is True
    assert s["result"]["source_browser"] == "Chrome"
    assert dummy_api._settings["cookie_mode"] in ("file", "browser")
    assert dummy_api._settings.get("profiles", {}).get("X（Twitter）")


def test_embedded_poll_exposes_local_hint(dummy_api):
    dummy_api._login_state = {
        "result": None, "closed": False, "stop": False,
        "domain_cookies": 0, "local_hint": "检测到 Edge 正在运行：完成验证后关闭浏览器窗口即可自动读取",
    }
    st = dummy_api.embedded_login_poll()
    assert st["waiting"] is True and "关闭" in st["local_hint"]


def test_embedded_monitor_does_not_auto_finish_unchanged_old_cookie(dummy_api):
    x_cookies = [_cookie("auth_token", "FAKE_OLD_AUTH", ".x.com")]
    fp = app._platform_auth_fingerprint(x_cookies, "X（Twitter）")
    browser = {"id": "chrome", "name": "Chrome"}
    s = {
        "platform": "X（Twitter）", "result": None, "closed": False, "stop": False,
        "started": time.time(), "window": None, "proc": None, "port": 19996,
        "domain_cookies": 0, "epoch": 0, "local_scan": True,
        "local_scanning": True, "last_local_scan": 0.0, "local_hint": "",
        "baseline": {"chrome": fp},
    }
    dummy_api._login_epoch = 0
    dummy_api._login_state = s
    dummy_api._local_platform_login = lambda platform, browser_id=None: {
        "ok": True, "browser": browser, "cookies": x_cookies, "count": 1,
        "errors": [], "auth_fp": fp,
    }
    dummy_api._monitor_local_browser_login(s, "X（Twitter）", 0)
    assert s["result"] is None, "unchanged pre-existing cookies must not auto-complete login"
    assert "旧账号" in s["local_hint"] or "原有" in s["local_hint"]

    # With no readable pre-login baseline we also refuse silent auto-complete and ask for manual confirmation.
    s2 = dict(s)
    s2["baseline"] = {}
    s2["local_hint"] = ""
    dummy_api._login_state = s2
    dummy_api._monitor_local_browser_login(s2, "X（Twitter）", 0)
    assert s2["result"] is None and "我已完成登录" in s2["local_hint"]


def test_system_poll_only_new_requires_changed_auth_cookie(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")
    old_cookies = [_cookie("auth_token", "FAKE_OLD", ".x.com")]
    exp1 = api_env / "probe_old.txt"
    monkeypatch.setattr(app, "browsers_info", lambda: [
        {"id": "edge", "name": "Edge", "installed": True, "running": False, "readable_while_running": False},
    ])
    def old_probe(bid):
        app._write_cookies_file(old_cookies, str(exp1))
        return {"ok": True, "code": "ok", "cookies": 1, "export": str(exp1)}
    monkeypatch.setattr(dummy_api, "_probe_browser_cookies", old_probe)
    assert dummy_api.browser_login_baseline("X（Twitter）")["ok"] is True
    assert not exp1.exists()
    # Same old cookie as baseline: automatic poll must NOT import it.
    res_old = dummy_api.auto_login("X（Twitter）", None, True)
    assert res_old["ok"] is False and res_old["code"] == "login_unchanged"
    assert dummy_api._settings["cookie_mode"] == "none"
    assert not (app.DATA_DIR / "cookies.txt").exists()

    # New cookie value after login -> automatic poll succeeds.
    new_cookies = [_cookie("auth_token", "FAKE_NEW", ".x.com")]
    exp2 = api_env / "probe_new.txt"
    def new_probe(bid):
        app._write_cookies_file(new_cookies, str(exp2))
        return {"ok": True, "code": "ok", "cookies": 1, "export": str(exp2)}
    monkeypatch.setattr(dummy_api, "_probe_browser_cookies", new_probe)
    res_new = dummy_api.auto_login("X（Twitter）", None, True)
    assert res_new["ok"] is True and dummy_api._settings["cookie_mode"] == "browser"
    assert "FAKE_NEW" in (app.DATA_DIR / "cookies.txt").read_text(encoding="utf-8")


def test_auto_login_merges_profiles_instead_of_clobbering_existing_accounts(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")
    bili = [_cookie("SESSDATA", "FAKE_BILI_KEEP", ".bilibili.com")]
    bili_pid = dummy_api._save_platform_profile("哔哩哔哩", bili, "旧B站账号")
    assert bili_pid
    exp = api_env / "probe_x.txt"
    app._write_cookies_file([_cookie("auth_token", "FAKE_X_NEW", ".x.com")], str(exp))
    monkeypatch.setattr(app, "browsers_info", lambda: [
        {"id": "edge", "name": "Edge", "installed": True, "running": False, "readable_while_running": False},
    ])
    monkeypatch.setattr(dummy_api, "_probe_browser_cookies", lambda bid: {
        "ok": True, "code": "ok", "cookies": 1, "export": str(exp),
    })
    res = dummy_api.auto_login("X（Twitter）")
    assert res["ok"] is True, res
    profiles = dummy_api._settings.get("profiles") or {}
    assert "哔哩哔哩" in profiles and "X（Twitter）" in profiles
    assert dummy_api._settings["active_profiles"]["哔哩哔哩"] == bili_pid
    snap_txt = (app.DATA_DIR / "cookies.txt").read_text(encoding="utf-8")
    assert "FAKE_BILI_KEEP" in snap_txt and "FAKE_X_NEW" in snap_txt
    assert dummy_api._settings["cookie_mode"] == "browser"


def test_auto_login_error_classification_uses_real_probe_codes(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", api_env / "yt-dlp.exe")
    monkeypatch.setattr(app, "browsers_info", lambda: [
        {"id": "edge", "name": "Edge", "installed": True, "running": True, "readable_while_running": False},
        {"id": "firefox", "name": "Firefox", "installed": True, "running": False, "readable_while_running": True},
    ])
    def probe(browser, target=None):
        if browser["id"] == "edge":
            return {"ok": False, "code": "decrypt_failed"}
        return {"ok": False, "code": "target_missing", "auth_fps": {}}
    monkeypatch.setattr(dummy_api, "_probe_browser_login", probe)
    res = dummy_api.auto_login("X（Twitter）")
    assert res["ok"] is False and res["code"] == "decrypt_failed"
    assert "App-Bound" in res["message"] or "系统加密" in res["message"]

    def probe2(browser, target=None):
        if browser["id"] == "edge":
            return {"ok": False, "code": "browser_running"}
        return {"ok": False, "code": "target_missing", "auth_fps": {}}
    monkeypatch.setattr(dummy_api, "_probe_browser_login", probe2)
    res2 = dummy_api.auto_login("X（Twitter）")
    assert res2["ok"] is False and res2["code"] == "browser_running"
    assert [b["id"] for b in res2["running"]] == ["edge"]


def test_youtube_google_domain_sapisid_is_not_youtube_login(dummy_api):
    google_only = [_cookie("SAPISID", "FAKE_GOOGLE_SID", ".google.com")]
    assert dummy_api._embedded_check(google_only, "YouTube")[0] is False
    assert dummy_api._match_browser_cookies(google_only, "YouTube") == {}
    assert core_auth.check_platform_account("YouTube", google_only)["valid"] is False
    yt_cookies = [_cookie("LOGIN_INFO", "FAKE_YT_LOGIN", ".youtube.com")]
    assert dummy_api._embedded_check(yt_cookies, "YouTube")[0] is True
    assert "YouTube" in dummy_api._match_browser_cookies(yt_cookies, "YouTube")


def test_embedded_monitor_reports_decrypt_failure_and_stops_scanning(dummy_api):
    s = {
        "platform": "X（Twitter）", "result": None, "closed": False, "stop": False,
        "started": time.time(), "window": None, "proc": None, "port": 19995,
        "domain_cookies": 0, "epoch": 0, "local_scan": True,
        "local_scanning": True, "last_local_scan": 0.0, "local_hint": "", "baseline": {},
    }
    dummy_api._login_epoch = 0
    dummy_api._login_state = s
    dummy_api._local_platform_login = lambda platform, browser_id=None: {
        "ok": False,
        "errors": [
            {"browser": "edge", "name": "Edge", "code": "decrypt_failed", "running": True},
            {"browser": "firefox", "name": "Firefox", "code": "target_missing", "running": False},
        ],
    }
    dummy_api._monitor_local_browser_login(s, "X（Twitter）", 0)
    assert s["result"] is None
    assert "App-Bound" in s["local_hint"] or "系统加密" in s["local_hint"]
    assert s["local_scan"] is False, "ABE decrypt failures must stop useless background scanning"
    assert s["local_scanning"] is False

    s2 = dict(s)
    s2["local_scan"] = True
    s2["local_scanning"] = True
    s2["local_hint"] = ""
    dummy_api._login_state = s2
    dummy_api._local_platform_login = lambda platform, browser_id=None: {
        "ok": False,
        "errors": [{"browser": "edge", "name": "Edge", "code": "browser_running", "running": True}],
    }
    dummy_api._monitor_local_browser_login(s2, "X（Twitter）", 0)
    assert s2["result"] is None and "正在运行" in s2["local_hint"]
