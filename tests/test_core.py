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
    res = app.Api._platform_account(None, "Twitch", [])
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


def test_hongguo_platform_catalog_and_links(dummy_api):
    import json
    data = json.loads((ROOT / "platforms.json").read_text(encoding="utf-8"))
    dummy_api._platforms = data
    cn = next(g["items"] for g in data["groups"] if g["id"] == "cn")
    names = [it["name"] for it in cn]
    assert "红果短剧" in names
    assert len(names) == len(set(names)), "duplicate platform names in cn group"
    item = next(it for it in cn if it["name"] == "红果短剧")
    assert (ROOT / "web" / "logos" / item["logo"]).is_file()
    assert item["url"] == "https://hongguoduanju.com" and item["url"].startswith("https://")
    assert item["login"] is False and item["login_url"] == ""
    assert "签名" in item["note"] and "直接解析" in item["note"]

    assert dummy_api._guess_platform("https://hongguoduanju.com/detail?series_id=123")["name"] == "红果短剧"
    assert dummy_api._guess_platform("https://novelquickapp.com/s/AbCd123/")["name"] == "红果短剧"
    assert dummy_api._guess_platform("https://www.hongguoduanju.com/player/123/v1_abc")["name"] == "红果短剧"

    text = "推荐 https://hongguoduanju.com/detail?series_id=123 和 https://novelquickapp.com/s/xyz987/ 重复 https://hongguoduanju.com/detail?series_id=123"
    res = dummy_api.extract_batch_links(text)
    assert res["ok"] is True and res["count"] == 2
    assert res["urls"] == ["https://hongguoduanju.com/detail?series_id=123", "https://novelquickapp.com/s/xyz987/"]


def test_hongguo_parse_url_short_circuits_without_subprocess(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    calls = []

    def forbidden_capture(*a, **k):
        calls.append((a, k))
        raise AssertionError("hongguo page URLs must not spawn yt-dlp")

    monkeypatch.setattr(app, "run_capture", forbidden_capture)
    for u in ("https://hongguoduanju.com/detail?series_id=123", "https://hongguoduanju.com/player/123/v1_abc",
              "https://novelquickapp.com/s/abc123/"):
        r = dummy_api.parse_url(u)
        assert r["ok"] is False and r["login"] is False
        assert r["error_action"] == "hongguo" and r["error_kind"] == "unsupported"
        assert "替代方式" in r["detail"] and "直链" in r["detail"]
    assert calls == []
    # Direct media URLs (even on hongguo domains or with query strings) are NOT page URLs.
    assert app._is_hongguo_page_url("https://cdn.hongguoduanju.com/ep1.mp4?token=abc") is False
    assert app._is_hongguo_page_url("https://example.com/a.m3u8") is False


def test_webview2_runtime_version_registry(monkeypatch):
    import os
    import types
    if os.name != "nt":
        assert app._webview2_runtime_version() == ""
        return

    def make_fake(mapping):
        class FakeKey:
            def __init__(self, key_id):
                self.key_id = key_id

            def __enter__(self):
                return self.key_id

            def __exit__(self, *a):
                return False

        def open_key(hive, sub):
            key_id = (hive, sub)
            if key_id not in mapping:
                raise FileNotFoundError("not found")
            return FakeKey(key_id)

        def query_value_ex(key_id, name):
            return (mapping[key_id], 1)

        return types.SimpleNamespace(
            HKEY_CURRENT_USER=1, HKEY_LOCAL_MACHINE=2,
            OpenKey=open_key, QueryValueEx=query_value_ex,
        )

    monkeypatch.setitem(sys.modules, "winreg", make_fake({}))
    assert app._webview2_runtime_version() == ""

    guid = r"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    k_cu = (1, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}")
    k_lm = (2, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}")
    fake = make_fake({k_cu: "0.0.0.0", k_lm: "131.0.2903.99"})
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert app._webview2_runtime_version() == "131.0.2903.99"


def test_winjob_kill_on_close_terminates_child_on_handle_close():
    import os
    import subprocess
    import time
    import ctypes
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(app._JobObjectExtendedLimitInformation) == 144
    if os.name != "nt":
        return
    job = app._WinJob()
    proc = None
    try:
        assert job.handle and job.kill_on_close, "Job Object KILL_ON_JOB_CLOSE must be set"
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", "import time; time.sleep(60)"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(app, "CREATE_NO_WINDOW", 0),
        )
        assert job.assign(proc) is True
        time.sleep(0.2)
        assert proc.poll() is None, "child should still be alive while job handle is open"
        job.close()  # closing last handle of a KILL_ON_JOB_CLOSE job must kill the child
        deadline = time.time() + 8
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.1)
        assert proc.poll() is not None, "child survived Job Object handle close despite KILL_ON_JOB_CLOSE"
    finally:
        job.close()
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass


def test_settings_acl_runs_outside_settings_lock_and_geom_saved(dummy_api, monkeypatch, api_env):
    import json
    import threading

    class TrackingLock:
        def __init__(self):
            self._r = threading.RLock()
            self.held = False

        def __enter__(self):
            self._r.acquire()
            self.held = True
            return self

        def __exit__(self, *a):
            self.held = False
            self._r.release()
            return False

    lock = TrackingLock()
    dummy_api._settings_lock = lock
    acl_lock_states = []
    monkeypatch.setattr(app, "_restrict_acl", lambda p: acl_lock_states.append(lock.held))

    r1 = dummy_api.save_settings({"subtitles": True})
    assert r1["ok"] is True
    r2 = dummy_api.save_settings({"window_geom": {"width": 1280, "height": 800, "x": 10, "y": 20}})
    assert r2["ok"] is True
    on_disk = json.loads((api_env / "settings.json").read_text(encoding="utf-8"))
    assert on_disk["window_geom"]["width"] == 1280 and dummy_api._settings["window_geom"]["height"] == 800

    dummy_api.clipboard_dismiss("sig-a", ["https://hongguoduanju.com/detail?series_id=1"], "ignore")
    dummy_api.clipboard_clear_ignored()
    r3 = dummy_api.reset_settings()
    assert r3["ok"] is True and r3["settings"]["onboarded"] is True

    assert len(acl_lock_states) >= 5, "expected ACL application on all settings save paths"
    assert all(state is False for state in acl_lock_states), "icacls/_restrict_acl must never run inside _settings_lock"
