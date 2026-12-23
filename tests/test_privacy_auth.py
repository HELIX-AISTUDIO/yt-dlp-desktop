# -*- coding: utf-8 -*-
import json
import threading
import time
import types
import zipfile
from pathlib import Path

import pytest

import app


def _cookie(name, value, domain=".bilibili.com", expires=None, **kw):
    data = {"name": name, "value": value, "domain": domain, "path": "/",
            "secure": True, "httpOnly": True, "expires": expires if expires is not None else time.time() + 86400}
    data.update(kw)
    return data


def test_redact_text_extended():
    raw = (
        "RUN --cookies C:\\Users\\alice\\AppData\\file.txt --proxy user2:pass2@127.0.0.1:1080 "
        "https://x.test/v?auth_key=AKFAKE&X-Amz-Signature=SIGFAKE&token=T1&a=1 "
        "Cookie: SESSDATA=FAKE_SECRET; token=abc Authorization: Bearer FAKE_TOKEN"
    )
    out = app._redact_text(raw)
    assert "alice" not in out and "C:\\Users\\***" in out
    assert "user2" not in out and "pass2" not in out
    assert "FAKE_SECRET" not in out and "FAKE_TOKEN" not in out
    assert "AKFAKE" not in out and "SIGFAKE" not in out and "T1" not in out
    assert "a=1" in out


def test_save_settings_failure_is_reported_and_rolled_back(api_env, dummy_api, monkeypatch):
    monkeypatch.setattr(app, "SETTINGS_PATH", api_env / "missing_dir" / "settings.json")
    res = dummy_api.save_settings({"theme": "dark"})
    assert res["ok"] is False
    assert dummy_api._settings["theme"] == "light"


def test_save_settings_validates_and_persists(api_env, dummy_api):
    res = dummy_api.save_settings({"theme": "dark"})
    assert res["ok"] is True
    saved = json.loads((api_env / "settings.json").read_text(encoding="utf-8"))
    assert saved["theme"] == "dark"
    assert dummy_api.save_settings({"filename_template": "../x-%(title)s.%(ext)s"})["ok"] is False
    assert dummy_api.save_settings({"filename_template": "CON.%(ext)s"})["ok"] is False
    assert dummy_api.save_settings({"proxy": "not a proxy"})["ok"] is False
    assert dummy_api.save_settings({"cookie_mode": "file", "cookies_file": str(api_env / "missing.txt")})["ok"] is False
    assert dummy_api.save_settings({"filename_template": "fixed-%(id)s.%(ext)s"})["ok"] is True


def test_export_settings_and_diagnostics_strip_secrets(api_env, dummy_api, monkeypatch):
    fake_password = "FAKE_PROXY_PASSWORD"
    fake_token = "FAKE_URL_TOKEN"
    dummy_api._settings.update({
        "proxy": f"http://alice:{fake_password}@127.0.0.1:7890",
        "cookies_file": str(api_env / "cookies.txt"),
        "cookie_snapshot": str(api_env / "cookies.txt"),
        "profiles": {"哔哩哔哩": [{"id": "p11111111", "label": "FAKE_ACCOUNT"}]},
        "active_profiles": {"哔哩哔哩": "p11111111"},
        "theme": "dark",
    })
    dummy_api._manager.jobs = [{
        "id": "j1", "url": f"https://example.test/v?token={fake_token}", "title": "FAKE_PRIVATE_TITLE",
        "filepath": "C:\\Users\\alice\\Downloads\\video.mp4", "status": "error",
        "detail": f"ERROR: Cookie: SESSDATA=FAKE_SECRET proxy http://a:b@127.0.0.1:1",
        "error_kind": "login", "mode": "video", "percent": 0, "attempts": 0,
    }]
    app.LOG_PATH.write_text("PARSE https://x.test/v?auth_key=AKFAKE&token=FAKE_LOG_TOKEN\n", encoding="utf-8")

    out_settings = api_env / "settings-out.json"
    calls = []

    def fake_dialog(kind, **kwargs):
        calls.append((kind, kwargs))
        return str(out_settings if len(calls) == 1 else api_env / "diag.zip")

    dummy_api._window = types.SimpleNamespace(create_file_dialog=fake_dialog)
    fake_webview = types.SimpleNamespace(SAVE_DIALOG=1, OPEN_DIALOG=2)
    monkeypatch.setitem(__import__("sys").modules, "webview", fake_webview)

    res = dummy_api.export_settings()
    assert res["ok"] is True, res
    text = out_settings.read_text(encoding="utf-8")
    assert fake_password not in text and "proxy" not in json.loads(text)
    assert "cookie_snapshot" not in json.loads(text) and "profiles" not in json.loads(text)

    res = dummy_api.export_diagnostics()
    assert res["ok"] is True, res
    with zipfile.ZipFile(api_env / "diag.zip") as z:
        names = set(z.namelist())
        assert "info.json" in names and "app.log" in names
        info_text = z.read("info.json").decode("utf-8")
        log_text = z.read("app.log").decode("utf-8")
    for secret in (fake_password, fake_token, "FAKE_PRIVATE_TITLE", "FAKE_ACCOUNT", "alice", "FAKE_SECRET",
                   "FAKE_LOG_TOKEN", "AKFAKE"):
        assert secret not in info_text, secret
        assert secret not in log_text, secret
    info = json.loads(info_text)
    assert info["jobs"] == [{"id": "j1", "mode": "video", "status": "error", "percent": 0,
                             "error_kind": "login", "attempts": 0}]
    assert all("path" not in r for r in info["runtimes"])


def test_cookie_file_sanitizes_fields(tmp_path):
    out = tmp_path / "cookies.txt"
    cookies = [
        _cookie("SESS\tDATA\nX", "v\t1\n2", domain=".bilibili.com"),
        _cookie("bad", "v", domain="evil\n.com\tx"),
        _cookie("ok", "v", domain=".bilibili.com"),
    ]
    n = app._write_cookies_file(cookies, str(out))
    assert n == 2
    lines = [ln for ln in out.read_text(encoding="utf-8").splitlines()
             if ln and (ln.startswith("#HttpOnly_") or not ln.startswith("#"))]
    assert len(lines) == 2
    for ln in lines:
        assert len(ln.split("\t")) == 7
        assert "evil" not in ln
    assert "SESS DATA X" in lines[0]


def test_profile_dpapi_traversal_and_delete(dummy_api, api_env):
    cookies = [_cookie("SESSDATA", "FAKE"), _cookie("bili_jct", "x")]
    pid = dummy_api._save_platform_profile("哔哩哔哩", cookies, "测试账号")
    assert pid and pid.startswith("p")
    target = app._profile_file("哔哩哔哩", pid)
    assert target and target.is_file()
    assert dummy_api._load_profile_cookies("哔哩哔哩", pid) == cookies
    if app.os.name == "nt":
        raw = target.read_text(encoding="utf-8")
        # DPAPI should be used when available; if unavailable the loader must still work.
        assert raw.startswith("dpapi:") or raw.startswith("{")
        assert "FAKE" not in raw or raw.startswith("{")
    (api_env / "settings.json").write_text('{"sentinel": true}', encoding="utf-8")
    for bad in ("/../../settings", "../settings", "p/../../settings", ""):
        assert dummy_api.delete_profile("哔哩哔哩", bad)["ok"] is False
        assert dummy_api.switch_profile("哔哩哔哩", bad)["ok"] is False
    assert (api_env / "settings.json").is_file()
    assert app._profile_file("哔哩哔哩", "../x") is None
    res = dummy_api.delete_profile("哔哩哔哩", pid)
    assert res["ok"] is True
    assert not target.exists()


def test_check_login_health_distinguishes_expired_and_network(dummy_api):
    expired = [_cookie("SESSDATA", "x", expires=time.time() - 3600)]
    dummy_api._settings["cookie_mode"] = "file"
    dummy_api._settings["cookies_file"] = "x"
    dummy_api._snapshot_cookies = lambda: expired
    r = dummy_api.check_login_health()
    assert r["platforms"]["哔哩哔哩"] == {"checked": True, "valid": False, "account": "", "reason": "expired"}

    valid_looking = [_cookie("SESSDATA", "x")]
    dummy_api._snapshot_cookies = lambda: valid_looking
    dummy_api._http_get_json = lambda *a, **k: None
    r = dummy_api.check_login_health()
    assert r["platforms"]["哔哩哔哩"]["checked"] is False
    assert r["platforms"]["哔哩哔哩"]["reason"] == "network"


def test_auto_login_filters_to_target_domain_and_cleans_probe(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    probe_file = api_env / "cookies.probe.tmp.txt"
    cookies = [
        _cookie("SESSDATA", "FAKE_BILI", domain=".bilibili.com"),
        _cookie("session", "FAKE_BANK", domain=".bank.example"),
        _cookie("other", "FAKE_OTHER", domain=".google.com"),
    ]
    n = app._write_cookies_file(cookies, str(probe_file))
    assert n == 3
    monkeypatch.setattr(app, "browsers_info", lambda: [
        {"id": "edge", "name": "Edge", "installed": True, "running": False, "readable_while_running": False},
    ])
    monkeypatch.setattr(dummy_api, "_probe_browser_cookies", lambda bid: {
        "ok": True, "code": "ok", "cookies": 3, "export": str(probe_file),
    })
    monkeypatch.setattr(app, "_write_cookies_file", app._write_cookies_file)
    res = dummy_api.auto_login("哔哩哔哩")
    assert res["ok"] is True, res
    snap = app.DATA_DIR / "cookies.txt"
    text = snap.read_text(encoding="utf-8")
    assert "FAKE_BILI" in text and "FAKE_BANK" not in text and "FAKE_OTHER" not in text
    assert not probe_file.exists()
    assert dummy_api._settings["cookie_mode"] == "browser"
    assert dummy_api._settings["cookie_snapshot"] == str(snap)


def test_probe_temp_file_cleaned(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (0, "extracted 0 cookies\n"))
    res = dummy_api._probe_browser_cookies("edge")
    assert res["ok"] is False and res["code"] == "not_found"
    assert list(api_env.glob("cookies.probe.*")) == []


def test_logout_cleans_files_and_clears_cookie_fields(dummy_api, api_env):
    snap = api_env / "cookies.txt"
    snap.write_text("x", encoding="utf-8")
    (api_env / "cookies.probe.abc.txt").write_text("x", encoding="utf-8")
    prof = api_env / "profiles"
    prof.mkdir()
    (prof / "bilibili_p12345678.json").write_text("dpapi:x", encoding="utf-8")
    wl = api_env / "webview_login"
    wl.mkdir()
    (wl / "Cookies").write_text("x", encoding="utf-8")
    dummy_api._settings.update({
        "cookie_mode": "file", "cookies_file": str(snap), "cookie_snapshot": str(snap),
        "login_origin": "embedded", "profiles": {"哔哩哔哩": [{"id": "p12345678"}]},
        "active_profiles": {"哔哩哔哩": "p12345678"},
    })
    res = dummy_api.logout()
    assert res["ok"] is True
    assert res["settings"]["cookie_mode"] == "none"
    assert res["settings"]["cookies_file"] == ""
    assert res["settings"]["profiles"] == {}
    assert not snap.exists() and not prof.exists()
    assert list(api_env.glob("cookies.probe.*")) == []
    assert (api_env / "webview_clear.pending").is_file()


def test_validate_cookies_file(dummy_api, tmp_path):
    good = tmp_path / "good.txt"
    app._write_cookies_file([_cookie("SESSDATA", "FAKE")], str(good))
    r = dummy_api.validate_cookies_file(str(good))
    assert r["ok"] is True and "哔哩哔哩" in r["platforms"]
    bad = tmp_path / "bad.txt"
    bad.write_text("hello world", encoding="utf-8")
    assert dummy_api.validate_cookies_file(str(bad))["ok"] is False
    assert dummy_api.validate_cookies_file(str(tmp_path / "nope.txt"))["ok"] is False
    js = tmp_path / "cookies.json"
    js.write_text("{}", encoding="utf-8")
    assert dummy_api.validate_cookies_file(str(js))["ok"] is False


def test_clipboard_multi_handled_no_repeat_and_global_switch(dummy_api, monkeypatch):
    urls = ("https://www.bilibili.com/video/BV1GJ411x7h7 "
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: urls)
    dummy_api._settings["clipboard_watch"] = True
    peek = dummy_api.clipboard_peek()
    assert peek["ok"] is True and len(peek["urls"]) == 2
    dummy_api.clipboard_dismiss(peek["sig"], peek["urls"], "handled")
    assert dummy_api.clipboard_peek()["ok"] is False
    # reordered copy still hashes to the same handled set
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: " ".join(reversed(urls.split())))
    assert dummy_api.clipboard_peek()["ok"] is False
    dummy_api._settings["clipboard_watch"] = False
    assert dummy_api.clipboard_peek().get("ok") is False
    assert dummy_api.clipboard_peek().get("disabled") is True


def test_parse_cancel_before_and_during(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    dummy_api.cancel_parse("tok0")
    called = []
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: called.append(a) or (0, "{}"))
    r = dummy_api.parse_url("https://example.test/v", token="tok0")
    assert r.get("cancelled") is True
    assert called == []

    class FakeProc:
        pid = 1234

    killed = []
    monkeypatch.setattr(app, "_terminate_process", lambda proc: killed.append(proc))
    dummy_api._parse_procs["tok1"] = FakeProc()
    dummy_api.cancel_parse("tok1")
    assert killed and "tok1" in dummy_api._parse_cancelled


def test_reveal_file_uses_argv_list(dummy_api, tmp_path, monkeypatch):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    seen = []
    monkeypatch.setattr(app.subprocess, "Popen", lambda args, **k: seen.append(args))
    assert dummy_api.reveal_file(str(f)) is True
    assert seen and isinstance(seen[0], list)
    assert any(a.startswith("/select") for a in seen[0])
    assert all(chr(13) not in a and chr(10) not in a for a in seen[0])


def test_clipboard_read_requires_user_initiated(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: "https://example.test/x")
    assert dummy_api.clipboard_read()["ok"] is False
    assert dummy_api.clipboard_read(False)["text"] == ""
    r = dummy_api.clipboard_read(True)
    assert r["ok"] is True and r["text"].startswith("https://")


def test_js_api_facade_whitelist_only(dummy_api):
    facade = app.JsApiFacade(dummy_api)
    public = {n for n in dir(facade) if not n.startswith("_") and callable(getattr(facade, n))}
    assert "parse_url" in public and "bootstrap" in public and "validate_cookies_file" in public
    assert "tray_setup" not in public and "_cdp_simple" not in public
    assert set(public).issubset(set(app.JS_API_WHITELIST))
    assert public == set(app.JS_API_WHITELIST)


def test_no_main_cdp_port_and_frontend_csp_static():
    root = Path(__file__).resolve().parent.parent
    src = (root / "app.py").read_text(encoding="utf-8")
    main_src = src[src.index("def main():"):]
    assert "REMOTE_DEBUGGING_PORT" not in main_src
    assert "CDP debugging port" not in src
    assert "JsApiFacade(api)" in main_src
    html = (root / "web" / "index.html").read_text(encoding="utf-8")
    js = (root / "web" / "app.js").read_text(encoding="utf-8")
    assert "Content-Security-Policy" in html
    assert "onerror=" not in js and "onerror=" not in html
    assert "clipboard_read', true" in js
    assert "anyModalOpen()" in js
    assert "window.addEventListener('drop'" in js
    assert "before_dl:@TMP|%(filename)s|%(ext)s" in src
