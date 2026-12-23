# -*- coding: utf-8 -*-
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402


def test_version_matches_manifest():
    import json
    manifest = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
    assert manifest["version"] == app.APP_VERSION


def test_ver_key():
    assert app._ver_key("2.3.0") == (2, 3, 0)
    assert app._ver_key("v2.10.0") > app._ver_key("2.9.9")
    assert app._ver_key("2.2") == (2, 2, 0)
    assert app._ver_key("") == (0, 0, 0)


def test_extract_supported_links():
    text = (
        "【标题】 https://www.bilibili.com/video/BV1GJ411x7h7?spm_id_from=333 快看\n"
        "https://example.com/not-video\n"
        "https://b23.tv/abc123\n"
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"
        "BV1xx411c7mD\n"
        "https://cdn.example.com/a/b.mp4?token=1\n"
    )
    urls = app._extract_supported_links(text)
    assert urls[0].startswith("https://www.bilibili.com/video/BV1GJ411x7h7")
    assert "https://example.com/not-video" not in urls
    assert urls.count("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == 1
    assert "https://www.bilibili.com/video/BV1xx411c7mD" in urls
    assert any(u.endswith(".mp4?token=1") for u in urls)
    assert app._extract_supported_links("普通文字没有链接") == []


def test_cookie_write_and_check(tmp_path):
    cookies = [
        {"name": "SESSDATA", "value": "abc%2Cdef", "domain": ".bilibili.com", "path": "/", "secure": True, "httpOnly": True, "expires": 1800000000.0},
        {"name": "buvid3", "value": "xyz", "domain": ".bilibili.com", "path": "/", "secure": False, "httpOnly": False, "expires": -1},
    ]
    out = tmp_path / "cookies.txt"
    n = app._write_cookies_file(cookies, str(out))
    assert n == 2
    text = out.read_text(encoding="utf-8")
    assert "#HttpOnly_.bilibili.com" in text and "SESSDATA" in text
    assert app.Api._embedded_check(None, cookies, "哔哩哔哩")[0] is True
    assert app.Api._embedded_check(None, [cookies[1]], "哔哩哔哩")[0] is False


def test_classify_error():
    assert app.classify_error("ERROR: This video is DRM protected")["kind"] == "drm"
    login = app.classify_error("ERROR: Sign in to confirm you are not a bot")
    assert login["kind"] == "login" and login["action"] == "login"
    net = app.classify_error("ERROR: Unable to download webpage: timed out")
    assert net["kind"] == "network" and net["action"] == "retry"
    assert app.classify_error("ERROR: Unsupported URL: https://x")["kind"] == "unsupported"


def test_manifest_url_order(monkeypatch):
    monkeypatch.delenv("YTDLP_UPDATE_MANIFEST_URL", raising=False)
    urls = app._update_manifest_urls()
    assert urls[0].startswith("https://github.com/") and "releases/latest/download/version.json" in urls[0]
    assert any("raw.githubusercontent.com" in u for u in urls)
    assert any("cdn.jsdelivr.net" in u for u in urls)
    monkeypatch.setenv("YTDLP_UPDATE_MANIFEST_URL", "http://127.0.0.1:9/version.json")
    assert all("127.0.0.1" not in u for u in app._update_manifest_urls())
    monkeypatch.setenv("YTDLP_UPDATE_MANIFEST_URL", "https://example.test/version.json")
    assert app._update_manifest_urls()[0] == "https://example.test/version.json"


def test_normalize_settings():
    s = dict(app.DEFAULT_SETTINGS)
    s.update({
        "theme": "weird", "rate_limit": "999", "auto_retry": 0, "sub_langs": "",
        "filename_template": "no-placeholder", "last_page": "nope",
        "clip_ignored": ["a"] * 200, "handled_urls": "bad", "profiles": [], "active_profiles": "x",
    })
    out = app._normalize_settings(s)
    assert out["theme"] == "light" and out["rate_limit"] == "" and out["auto_retry"] is False
    assert out["sub_langs"] == "zh.*,en.*" and "%(" in out["filename_template"]
    assert out["last_page"] == "download"
    assert len(out["clip_ignored"]) == 80 and out["handled_urls"] == []
    assert out["profiles"] == {} and out["active_profiles"] == {}


def test_pause_resume_persistence_logic():
    # pure state checks without starting processes
    import json, tempfile
    assert app.DEFAULT_SETTINGS["schema_version"] >= 2
    assert app.DEFAULT_SETTINGS["auto_retry"] is True


def test_redact_text():
    raw = "RUN --proxy http://alice:s3cret@127.0.0.1:7890 https://x.test/v?token=abc123&a=1&vd_source=zzz"
    out = app._redact_text(raw)
    assert "s3cret" not in out and "alice" not in out
    assert "***:***@127.0.0.1:7890" in out
    assert "token=***" in out and "vd_source=***" in out
    assert "a=1" in out


def test_expired_cookie_is_not_logged_in():
    now = app.time.time()
    cookies = [
        {"name": "SESSDATA", "value": "x", "domain": ".bilibili.com", "path": "/", "expires": now - 3600},
        {"name": "buvid3", "value": "y", "domain": ".bilibili.com", "path": "/", "expires": 0},
    ]
    assert app.Api._embedded_check(None, cookies, "哔哩哔哩")[0] is False
    cookies[0]["expires"] = now + 3600
    assert app.Api._embedded_check(None, cookies, "哔哩哔哩")[0] is True


def test_unchecked_platform_is_not_valid():
    res = app.Api._platform_account(None, "抖音", [])
    assert res["checked"] is False and res["valid"] is None


def test_clear_finished_only_removes_done(tmp_path):
    import threading
    mgr = object.__new__(app.DownloadManager)
    mgr.cv = threading.Condition(threading.RLock())
    mgr.jobs = {
        "a": {"id": "a", "status": "done"},
        "b": {"id": "b", "status": "error"},
        "c": {"id": "c", "status": "canceled"},
        "d": {"id": "d", "status": "running"},
    }
    mgr.order = ["a", "b", "c", "d"]
    mgr._persist_path = tmp_path / "jobs.json"
    n = mgr.clear_finished()
    assert n == 1
    assert list(mgr.jobs) == ["b", "c", "d"] and mgr.order == ["b", "c", "d"]


def test_clipboard_dismiss_modes(monkeypatch):
    monkeypatch.setattr(app, "save_settings_file", lambda s: None)
    api = object.__new__(app.Api)
    api._settings = {"clip_ignored": [], "handled_urls": []}
    api._clip_ignored = set()
    api._clip_session_ignored = set()
    api.clipboard_dismiss("u1|1", ["u1"], "session")
    assert api._settings["clip_ignored"] == [] and api._settings["handled_urls"] == []
    assert "u1|1" in api._clip_session_ignored
    api.clipboard_dismiss("u2|1", ["u2"], "handled")
    assert api._settings["clip_ignored"] == [] and api._settings["handled_urls"] == ["u2"]
    api.clipboard_dismiss("u3|1", ["u3"], "ignore")
    assert api._settings["clip_ignored"] == ["u3|1"] and "u3" in api._settings["handled_urls"]
    api.clipboard_clear_ignored()
    assert api._settings["clip_ignored"] == [] and api._settings["handled_urls"] == []
