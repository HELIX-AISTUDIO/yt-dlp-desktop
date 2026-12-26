# -*- coding: utf-8 -*-
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

import app


def _manifest(**over):
    data = {
        "version": "9.9.0",
        "update_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v9.9.0/yt-dlp-desktop-update.zip",
        "sha256": "a" * 64,
        "update_size": 1234,
    }
    data.update(over)
    return data


def _zip_bytes(version_txt="9.9.0", with_internal=True, with_exe=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if with_exe:
            z.writestr("yt-dlp.exe", b"MZ")
        if with_internal:
            z.writestr("_internal/web/index.html", b"<html></html>")
        if version_txt is not None:
            z.writestr("version.txt", version_txt)
    return buf.getvalue()


def test_project_manifest_passes_validation():
    info = json.loads((Path(app.__file__).resolve().parent / "version.json").read_text(encoding="utf-8"))
    # Source tree may carry an explicit unpublished placeholder (sha256 == ""); release.py fills it in CI.
    if info.get("sha256"):
        assert app._validate_manifest_fields(info) == ""
    else:
        assert app._valid_version(info.get("version"))
        assert info.get("update_size") == 0


@pytest.mark.parametrize("over,needle", [
    ({"sha256": ""}, "sha256"),
    ({"sha256": "xyz"}, "sha256"),
    ({"version": "../../../outside9.9"}, "版本"),
    ({"update_url": "http://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v9.9.0/x.zip"}, "地址"),
    ({"update_url": "https://evil.example/update.zip"}, "地址"),
    ({"update_size": 0}, "大小"),
])
def test_manifest_validation_rejects(over, needle):
    assert needle in app._validate_manifest_fields(_manifest(**over))


def test_version_traversal_is_rejected_before_path_use():
    assert app._ver_key("../../../outside9.9") == (9, 9, 0)  # why regex validation is required
    assert app._valid_version("../../../outside9.9") is False
    assert app._valid_version("9.9.0") is True
    assert app._valid_version("2026.12.23") is True


def test_safe_extract_zip_rejects_traversal_and_limits(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", b"x")
    with pytest.raises(RuntimeError):
        app._safe_extract_zip(bad, tmp_path / "out1")

    bad2 = tmp_path / "bad2.zip"
    with zipfile.ZipFile(bad2, "w") as z:
        z.writestr("dir\\..\\evil.txt", b"x")
    with pytest.raises(RuntimeError):
        app._safe_extract_zip(bad2, tmp_path / "out2")

    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w") as z:
        z.writestr("a.bin", b"x" * 100)
    with pytest.raises(RuntimeError):
        app._safe_extract_zip(big, tmp_path / "out3", max_total=10)

    ok = tmp_path / "ok.zip"
    with zipfile.ZipFile(ok, "w") as z:
        z.writestr("yt-dlp.exe", b"exe")
        z.writestr("_internal/web/index.html", b"web")
    app._safe_extract_zip(ok, tmp_path / "out4")
    assert (tmp_path / "out4" / "yt-dlp.exe").is_file()
    assert (tmp_path / "out4" / "_internal" / "web" / "index.html").is_file()


def _worker_api(dummy_api):
    dummy_api._set_update = app.Api._set_update.__get__(dummy_api, app.Api)
    return dummy_api


def test_worker_rejects_missing_sha_without_download(dummy_api, monkeypatch):
    api = _worker_api(dummy_api)
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (_manifest(sha256=""), "test"))
    monkeypatch.setattr(app, "_http_download", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not download")))
    app.Api._update_worker(api)
    assert api._update_state["phase"] == "error"


def test_worker_rejects_traversal_version_without_download(dummy_api, monkeypatch):
    api = _worker_api(dummy_api)
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (_manifest(version="../../../outside9.9"), "test"))
    monkeypatch.setattr(app, "_http_download", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not download")))
    app.Api._update_worker(api)
    assert api._update_state["phase"] == "error"


def test_worker_downloads_verifies_sha_and_requires_version_file(dummy_api, monkeypatch):
    api = _worker_api(dummy_api)
    data = _zip_bytes("9.9.0")
    import hashlib
    sha = hashlib.sha256(data).hexdigest()
    man = _manifest(update_size=len(data), sha256=sha)
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (man, "test"))
    monkeypatch.setattr(app, "_http_download", lambda url, progress=None, timeout=480, expected_size=0: data)
    app.Api._update_worker(api)
    assert api._update_state["phase"] == "ready", api._update_state
    stage = Path(api._update_state["stage"])
    assert stage.parent == (app.DATA_DIR / "updates").resolve()
    assert (stage / "version.txt").read_text(encoding="utf-8") == "9.9.0"
    assert not list(stage.parent.glob("update-*.zip"))

    # missing version.txt must fail
    api._update_state = {"phase": "idle"}
    data2 = _zip_bytes(None)
    man2 = _manifest(update_size=len(data2), sha256=hashlib.sha256(data2).hexdigest(), version="9.9.1")
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (man2, "test"))
    monkeypatch.setattr(app, "_http_download", lambda url, progress=None, timeout=480, expected_size=0: data2)
    app.Api._update_worker(api)
    assert api._update_state["phase"] == "error"
    assert not (stage.parent / "stage-9.9.1").exists()

    # sha mismatch must fail before extraction
    api._update_state = {"phase": "idle"}
    man3 = _manifest(update_size=len(data), sha256="b" * 64, version="9.9.2")
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (man3, "test"))
    monkeypatch.setattr(app, "_http_download", lambda url, progress=None, timeout=480, expected_size=0: data)
    app.Api._update_worker(api)
    assert api._update_state["phase"] == "error"
    assert "sha256" in api._update_state["message"]


def test_many_update_downloads_keep_at_most_one_stage(dummy_api, api_env, monkeypatch):
    import hashlib
    updates = api_env / "updates"
    updates.mkdir()
    (updates / "update-1.3.9.zip").write_bytes(b"old")
    (updates / "keep.zip").write_bytes(b"manual")
    monkeypatch.setattr(dummy_api, "_update_proxy_candidates", lambda: [""])
    monkeypatch.setattr(app, "_http_download", lambda *a, **kw: data)
    for n in range(50):
        version = f"9.0.{n}"
        data = _zip_bytes(version)
        info = _manifest(version=version, sha256=hashlib.sha256(data).hexdigest(), update_size=len(data))
        # Previous process exited after extraction, before the installer took over.
        dummy_api._update_state = {"phase": "checking"}
        dummy_api._update_worker(info)
        assert dummy_api.update_poll()["phase"] == "ready"
        assert list(updates.glob("stage-*")) == [updates / f"stage-{version}"]
        assert not list(updates.glob("update-*.zip"))
    dummy_api._update_state = {"phase": "idle"}
    monkeypatch.setattr(app, "_app_exe", lambda: "")
    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    dummy_api._delayed_cleanup()
    assert list(updates.iterdir()) == [updates / "keep.zip"]


def test_cleanup_only_counts_finished_items_and_guards_active_update(dummy_api, api_env, monkeypatch):
    updates = api_env / "updates"
    stage = updates / "stage-1.2.3"
    stage.mkdir(parents=True)
    (stage / "yt-dlp.exe").write_bytes(b"test")
    (updates / "update-1.2.3.zip").write_bytes(b"test")
    protected = ("apply_update.ps1", "apply_update.log", "last_update_error.txt", "notes.txt",
                 "update-personal.zip", "video.mp4")
    for name in protected:
        (updates / name).write_bytes(b"keep")
    output = updates / "stage-1.0.0" / "downloads"
    output.mkdir(parents=True)
    (output / "keep.mp4").write_bytes(b"video")
    dummy_api._settings["output_dir"] = str(output)
    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    monkeypatch.setattr(app, "_app_exe", lambda: "")
    for phase in app.BUSY_UPDATE_PHASES:
        dummy_api._update_state = {"phase": phase}
        dummy_api._delayed_cleanup()
        assert not dummy_api.cleanup_cache()["ok"]
        assert (stage / "yt-dlp.exe").exists()
    dummy_api._update_state = {"phase": "idle"}
    marker = updates / "pending_version.txt"
    marker.write_text("9.9.9", encoding="utf8")
    assert not dummy_api.cleanup_cache()["ok"]
    marker.unlink()
    with monkeypatch.context() as m:
        m.setattr(app.shutil, "rmtree", lambda p: (_ for _ in ()).throw(PermissionError("locked")))
        partial = dummy_api.cleanup_cache()
        assert partial["freed_bytes"] == 4 and partial["removed"] == 1 and stage.exists()
    assert dummy_api.cleanup_cache()["freed_bytes"] == 4
    assert dummy_api.cleanup_cache()["freed_bytes"] == 0
    assert all((updates / name).read_bytes() == b"keep" for name in protected)
    assert (output / "keep.mp4").read_bytes() == b"video"


def test_worker_uses_cached_manifest_without_refetch(dummy_api, monkeypatch):
    api = _worker_api(dummy_api)
    data = _zip_bytes("9.9.0")
    import hashlib
    man = _manifest(update_size=len(data), sha256=hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (_ for _ in ()).throw(AssertionError("must use cached manifest")))
    monkeypatch.setattr(app, "_http_download", lambda url, progress=None, timeout=480, expected_size=0: data)
    app.Api._update_worker(api, dict(man))
    assert api._update_state["phase"] == "ready", api._update_state


def test_apply_update_is_single_flight_and_validates_stage(dummy_api, monkeypatch, tmp_path):
    api = _worker_api(dummy_api)
    monkeypatch.setattr(app, "_app_exe", lambda: str(tmp_path / "app" / "yt-dlp.exe"))
    api._update_state = {"phase": "applying", "stage": str(tmp_path)}
    assert app.Api.apply_update(api)["ok"] is False

    api._update_state = {"phase": "ready", "stage": str(tmp_path / "outside")}
    res = app.Api.apply_update(api)
    assert res["ok"] is False
    assert "越界" in res["message"] or "不完整" in res["message"]

    stage = tmp_path / "updates" / "stage-9.9.0"
    (stage / "_internal").mkdir(parents=True)
    (stage / "yt-dlp.exe").write_bytes(b"x")
    called = []
    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **k: called.append(a) or object())

    class _NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(app.threading, "Thread", _NoThread)
    api._update_state = {"phase": "ready", "stage": str(stage), "version": "9.9.0"}
    # If _app_exe doesn't exist the update still stages; script write requires app dir? it only uses path.
    res = app.Api.apply_update(api)
    assert res["ok"] is True
    assert api._update_state["phase"] == "applying"
    assert len(called) == 1


def _generate_apply_ps1(dummy_api, api_env, monkeypatch):
    """Run real apply_update() to emit its PowerShell script, without launching it yet."""
    import threading as _threading
    stage = api_env / "updates" / "stage-9.9.9"
    (stage / "_internal").mkdir(parents=True, exist_ok=True)
    (stage / "yt-dlp.exe").write_bytes(b"NEW_EXE")
    app_dir = api_env / "app"
    (app_dir / "_internal" / "bin").mkdir(parents=True, exist_ok=True)
    (app_dir / "yt-dlp.exe").write_bytes(b"OLD_EXE")
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        (app_dir / "_internal" / "bin" / name).write_bytes(f"OLD_{name}".encode())
    (app_dir / "_internal" / "python.dll").write_bytes(b"OLD_PY")

    api = _worker_api(dummy_api)
    api._manager = type("M", (), {
        "pause_all_for_exit": lambda self: None, "kill_all": lambda self: None,
        "has_active": lambda self: False, "cv": _threading.Condition(),
    })()
    api._update_state = {"phase": "ready", "stage": str(stage), "version": "9.9.9"}

    class _NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    with monkeypatch.context() as m:
        m.setattr(app, "_app_exe", lambda: str(app_dir / "yt-dlp.exe"))
        m.setattr(app.subprocess, "Popen", lambda *a, **k: object())
        m.setattr(app.threading, "Thread", _NoThread)
        res = app.Api.apply_update(api)
    assert res["ok"] is True
    script_path = api_env / "updates" / "apply_update.ps1"
    txt = script_path.read_text(encoding="utf-8-sig")
    # Avoid waiting on the Python test process when executing the generated script directly.
    txt = txt.replace(f"Get-Process -Id {app.os.getpid()}", "Get-Process -Id 99999999")
    script_path.write_text(txt, encoding="utf-8-sig")
    return script_path, app_dir, stage


@pytest.mark.skipif(app.os.name != "nt", reason="PowerShell update script is Windows-only")
def test_apply_ps1_real_rollback_preserves_all_core_binaries(dummy_api, api_env, monkeypatch):
    import subprocess as real_sp
    script_path, app_dir, _stage = _generate_apply_ps1(dummy_api, api_env, monkeypatch)
    txt = script_path.read_text(encoding="utf-8-sig")
    # Inject a failure AFTER replacement and bin copy, so catch rollback must restore bin too.
    txt = txt.replace('Log "replaced ok; launching"', 'throw "injected post-swap failure"', 1)
    script_path.write_text(txt, encoding="utf-8-sig")
    p = real_sp.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
                    capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    bin_dir = app_dir / "_internal" / "bin"
    assert bin_dir.is_dir(), "rollback must restore _internal/bin"
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        f = bin_dir / name
        assert f.is_file(), f"{name} missing after rollback"
        assert f.read_bytes() == f"OLD_{name}".encode()
    assert (app_dir / "yt-dlp.exe").read_bytes() == b"OLD_EXE"
    assert not (api_env / "updates" / "pending_version.txt").exists(), "rollback must clear pending marker"
    log = (api_env / "updates" / "apply_update.log").read_text(encoding="utf-8-sig", errors="replace")
    assert "rolled back _internal (with bin)" in log
    assert not _stage.exists()


@pytest.mark.skipif(app.os.name != "nt", reason="PowerShell update script is Windows-only")
@pytest.mark.parametrize("force_copy", [False, True])
def test_apply_ps1_success_keeps_bin_and_removes_backup(dummy_api, api_env, monkeypatch, force_copy):
    import subprocess as real_sp
    script_path, app_dir, _stage = _generate_apply_ps1(dummy_api, api_env, monkeypatch)
    txt = script_path.read_text(encoding="utf-8-sig")
    core = app_dir / "_internal" / "bin" / "ffmpeg.exe"
    old_id = core.stat().st_ino
    if force_copy:
        txt = txt.replace("New-Item -ItemType HardLink", 'throw "unsupported"; New-Item -ItemType HardLink')
    # Replace Start-AppProcess launch with a no-op + fake running process for deterministic health check.
    txt = txt.replace(
        "$newProc = Start-AppProcess $exe $appDir",
        "$newProc = $null",
    )
    # Force health-check branch to pass deterministically (launcher itself not executed in test).
    txt = txt.replace("$alive = $false", "$alive = $true")
    script_path.write_text(txt, encoding="utf-8-sig")
    p = real_sp.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
                    capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    assert (app_dir / "yt-dlp.exe").read_bytes() == b"NEW_EXE"
    bin_dir = app_dir / "_internal" / "bin"
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        f = bin_dir / name
        assert f.is_file() and f.read_bytes() == f"OLD_{name}".encode()
    assert not (app_dir / "_internal.bak").exists()
    assert not (api_env / "updates" / "pending_version.txt").exists()
    assert not _stage.exists()
    assert core.stat().st_nlink == 1
    if force_copy:
        assert core.stat().st_ino != old_id
    elif "Core copy fallback" not in (api_env / "updates" / "apply_update.log").read_text(encoding="utf-8-sig"):
        assert core.stat().st_ino == old_id


def test_apply_launch_failure_leaves_no_pending_skip_marker(dummy_api, api_env, monkeypatch):
    api = _worker_api(dummy_api)
    stage = api_env / "updates" / "stage-9.9.9"
    (stage / "_internal").mkdir(parents=True, exist_ok=True)
    (stage / "yt-dlp.exe").write_bytes(b"NEW")
    monkeypatch.setattr(app, "_app_exe", lambda: str(api_env / "app" / "yt-dlp.exe"))
    api._update_state = {"phase": "ready", "stage": str(stage), "version": "9.9.9"}
    with monkeypatch.context() as m:
        m.setattr(app.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("powershell missing")))
        res = app.Api.apply_update(api)
    assert res["ok"] is False
    assert not (api_env / "updates" / "pending_version.txt").exists()

    # Even a stale marker from an older run must be cleaned by a failed launch.
    pf = api_env / "updates" / "pending_version.txt"
    pf.write_text("9.9.9", encoding="utf-8")
    api._update_state = {"phase": "ready", "stage": str(stage), "version": "9.9.9"}
    with monkeypatch.context() as m:
        m.setattr(app.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("powershell missing")))
        app.Api.apply_update(api)
    assert not pf.exists()


def test_release_skips_runtime_artifacts(tmp_path):
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / "tools"))
    import release
    app_dir = tmp_path / "app"
    (app_dir / "_internal" / "web").mkdir(parents=True)
    (app_dir / "_internal" / "bin").mkdir(parents=True)
    (app_dir / "_internal" / "web" / "index.html").write_text("ok", encoding="utf-8")
    (app_dir / "_internal" / "bin" / "ffmpeg.exe").write_bytes(b"bin")
    (app_dir / "yt-dlp.exe").write_bytes(b"exe")
    (app_dir / "downloads").mkdir()
    (app_dir / "downloads" / "private.mp4").write_bytes(b"secret")
    (app_dir / "app.log").write_text("log", encoding="utf-8")
    out = tmp_path / "upd.zip"
    release.make_update_zip(app_dir, out, "9.9.0")
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
    assert "yt-dlp.exe" in names and "version.txt" in names
    assert "_internal/web/index.html" in names
    assert "_internal/bin/ffmpeg.exe" not in names
    assert not any("downloads" in n or n.endswith("app.log") for n in names)
    assert release._skip_rel("downloads/private.mp4") is True
    assert release._skip_rel("_internal/web/index.html") is False
    for artifact in ("_internal.bak/bin/ffmpeg.exe", ".upd-stage-tmp/_internal/bin/deno.exe",
                     "_internal/bin/yt-dlp.exe.backup", "_internal/bin/yt-dlp.update.abc.exe",
                     "_internal.failed-20261226/bin/ffmpeg.exe", "_bin_keep/deno.exe"):
        f = app_dir / artifact
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"stale")
    release.make_full_zip(app_dir, tmp_path / "full.zip")
    with zipfile.ZipFile(tmp_path / "full.zip") as z:
        assert set(z.namelist()) == {"yt-dlp-desktop/yt-dlp.exe", "yt-dlp-desktop/_internal/bin/ffmpeg.exe",
                                    "yt-dlp-desktop/_internal/web/index.html"}


def test_build_assets_lock_validation(tmp_path):
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / "tools"))
    import prepare_build_assets as pba
    bad = tmp_path / "bad-lock.json"
    bad.write_text(json.dumps({
        "yt-dlp.exe": {"url": "https://github.com/x/releases/latest/download/yt-dlp.exe", "sha256": "<set>"},
        "deno.zip": {"url": "http://example.test/deno.zip", "sha256": "a" * 63},
        "ffmpeg.zip": {"url": "https://example.test/ffmpeg.zip", "sha256": "b" * 64},
    }), encoding="utf-8")
    with pytest.raises(ValueError):
        pba.load_lock(bad)
    # The committed lock must now be complete and pinned.
    repo_lock = pba.load_lock(root / "tools" / "build_assets.lock.json")
    assert all("latest" not in repo_lock[n]["url"].lower() for n in pba.REQUIRED)
    good = {}
    for name in pba.REQUIRED:
        good[name] = {"url": f"https://example.test/{name}", "sha256": "c" * 64}
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps(good), encoding="utf-8")
    assert pba.load_lock(lock)["yt-dlp.exe"]["url"].endswith("yt-dlp.exe")
    good["deno.zip"]["url"] = "https://github.com/denoland/deno/releases/latest/download/deno.zip"
    lock.write_text(json.dumps(good), encoding="utf-8")
    with pytest.raises(ValueError):
        pba.load_lock(lock)


def test_curl_exe_prefers_system32(tmp_path, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows only")
    sys32 = tmp_path / "System32"
    sys32.mkdir()
    curl = sys32 / "curl.exe"
    curl.write_bytes(b"x")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    assert app._curl_exe().lower() == str(curl).lower()


def test_build_download_cmd_hardening(dummy_api, tmp_path, monkeypatch):
    api = dummy_api
    api._settings["output_dir"] = str(tmp_path / "out")
    api._settings["filename_template"] = "../evil-%(title)s.%(ext)s"
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    monkeypatch.setattr(app, "FFMPEG_DIR", tmp_path)
    cmd = app.Api.build_download_cmd(api, {
        "url": "https://example.test/v", "mode": "video", "selector": "x;evil", "sections": "00:99-00:01",
        "title": "t",
    })
    assert "--" in cmd and cmd[-1] == "https://example.test/v"
    assert "--no-overwrites" in cmd
    assert cmd[cmd.index("-o") + 1] == app.DEFAULT_SETTINGS["filename_template"]
    assert cmd[cmd.index("-f") + 1] == "bv*+ba/b"
    assert "--download-sections" not in cmd

    cmd2 = app.Api.build_download_cmd(api, {"url": "https://example.test/v", "sections": "00:30-02:10"})
    assert "--download-sections" in cmd2 and cmd2[cmd2.index("--download-sections") + 1] == "*00:30-02:10"


@pytest.mark.parametrize("global_subs,job_subs,expected", [
    (True, False, False),
    (True, True, True),
    (False, False, False),
    (False, True, True),
])
def test_per_job_subtitles_override_global_default(dummy_api, tmp_path, monkeypatch, global_subs, job_subs, expected):
    dummy_api._settings["subtitles"] = global_subs
    dummy_api._settings["output_dir"] = str(tmp_path)
    monkeypatch.setattr(app, "YTDLP", Path("yt-dlp.exe"))
    monkeypatch.setattr(app, "FFMPEG_DIR", tmp_path)
    job = {"url": "https://example.test/v", "mode": "video", "subtitles": job_subs, "selector": "bv*+ba/b", "sections": ""}
    cmd = app.Api.build_download_cmd(dummy_api, job)
    assert ("--write-subs" in cmd) is expected
    legacy = {k: v for k, v in job.items() if k != "subtitles"}
    cmd_legacy = app.Api.build_download_cmd(dummy_api, legacy)
    assert ("--write-subs" in cmd_legacy) is global_subs


def test_parse_sections_strict():
    assert app._parse_sections_strict("") == ""
    assert app._parse_sections_strict("00:30-02:10") == "00:30-02:10"
    assert app._parse_sections_strict("01:00:00-01:02:03") == "01:00:00-01:02:03"
    assert app._parse_sections_strict("00:99-00:10") is None
    assert app._parse_sections_strict("02:00-01:00") is None
    assert app._parse_sections_strict("bad") is None


def test_update_ytdlp_refuses_without_official_sums(dummy_api, api_env, monkeypatch):
    target = api_env / "_internal" / "bin" / "yt-dlp.exe"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old")
    monkeypatch.setattr(app, "YTDLP", target)
    dummy_api._ytdlp_version = "2025.01.01"
    monkeypatch.setattr(app, "_latest_ytdlp_version", lambda: ("2026.01.01", None))
    monkeypatch.setattr(app, "_curl_bytes", lambda *a, **k: b"")
    monkeypatch.setattr(app, "_urllib_bytes", lambda *a, **k: b"")
    monkeypatch.setattr(app, "_download_file", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not download")))
    res = dummy_api.update_ytdlp()
    assert res["ok"] is False
    assert "SHA2-256SUMS" in res["message"]
    assert target.read_bytes() == b"old"


def test_update_ytdlp_verifies_hash_and_never_runs_unverified(dummy_api, api_env, monkeypatch):
    target = api_env / "_internal" / "bin" / "yt-dlp.exe"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old")
    monkeypatch.setattr(app, "YTDLP", target)
    dummy_api._ytdlp_version = "2025.01.01"
    monkeypatch.setattr(app, "_latest_ytdlp_version", lambda: ("2026.01.01", None))
    good_sum = "a" * 64
    sums = f"{good_sum}  yt-dlp.exe\n".encode("utf-8")
    monkeypatch.setattr(app, "_curl_bytes", lambda *a, **k: sums)
    calls = []
    monkeypatch.setattr(app, "_download_file", lambda url, dest, attempts=2, expected_sha256="": calls.append(expected_sha256) or (False, RuntimeError("hash mismatch")))
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unverified exe must not be executed")))
    res = dummy_api.update_ytdlp()
    assert res["ok"] is False
    assert calls == [good_sum]
    assert target.read_bytes() == b"old"

    # success path: hash verified by _download_file, exact version then copied
    def fake_download(url, dest, attempts=2, expected_sha256=""):
        assert expected_sha256 == good_sum
        Path(dest).write_bytes(b"new-binary")
        return True, None

    monkeypatch.setattr(app, "_download_file", fake_download)
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (0, "2026.01.01\n"))
    res = dummy_api.update_ytdlp()
    assert res["ok"] is True and res["updated"] is True
    assert target.read_bytes() == b"new-binary"
    assert target.with_name(target.name + ".backup").read_bytes() == b"old"


def _import_tool(name):
    import importlib.util
    root = Path(__file__).resolve().parent.parent
    path = root / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_find_makensis_prefers_root_with_stubs(tmp_path):
    pba = _import_tool("prepare_build_assets")
    rel = _import_tool("release")
    nsis_root = tmp_path / "nsis-3.13"
    (nsis_root / "Bin").mkdir(parents=True)
    (nsis_root / "Stubs").mkdir()
    (nsis_root / "Contrib" / "Language files").mkdir(parents=True)
    root_exe = nsis_root / "makensis.exe"
    bin_exe = nsis_root / "Bin" / "makensis.exe"
    root_exe.write_bytes(b"MZ")
    bin_exe.write_bytes(b"MZ")

    assert pba.find_makensis(tmp_path) == root_exe
    assert rel.find_nsis_makensis(tmp_path) == root_exe
    assert rel._nsis_dir_for(bin_exe) == nsis_root.resolve()


def test_release_build_installer_and_publish_payload_isolated(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import zipfile

    rel = _import_tool("release")
    nsis_root = tmp_path / "build_assets" / "nsis" / "nsis-3.13"
    (nsis_root / "Stubs").mkdir(parents=True)
    makensis = nsis_root / "makensis.exe"
    makensis.write_bytes(b"MZ")

    app_dir = tmp_path / "pack" / "yt-dlp-desktop"
    (app_dir / "_internal" / "bin").mkdir(parents=True)
    (app_dir / "_internal" / "web").mkdir(parents=True)
    (app_dir / "yt-dlp.exe").write_bytes(b"launcher-exe")
    (app_dir / "_internal" / "bin" / "yt-dlp.exe").write_bytes(b"core-binary")
    (app_dir / "_internal" / "web" / "index.html").write_bytes(b"<html></html>")
    (app_dir / "使用说明.txt").write_text("manual", encoding="utf-8")

    (tmp_root := tmp_path / "src").mkdir()
    (tmp_root / "installer").mkdir()
    (tmp_root / "installer" / "yt-dlp-desktop.nsi").write_text("; test", encoding="utf-8")
    (tmp_root / "app.py").write_text('APP_VERSION = "9.8.7"\n', encoding="utf-8")
    (tmp_root / "version.json").write_text(json.dumps({"version": "9.8.7", "notes": ["测试更新点"]}), encoding="utf-8")
    monkeypatch.setattr(rel, "ROOT", tmp_root)
    monkeypatch.setattr(rel, "find_nsis_makensis", lambda: makensis)

    calls = []
    notes_seen = []
    env_seen = []

    def fake_run(cmd, **kw):
        cmd = [str(x) for x in cmd]
        calls.append(cmd)
        if Path(cmd[0]).name.lower() == "makensis.exe":
            if "env" in kw:
                env_seen.append(kw["env"].get("NSISDIR"))
            out_arg = next(a for a in cmd if a.startswith("/DOUTFILE="))
            out_path = Path(out_arg.split("=", 1)[1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"S" * (11 * 1024 * 1024))
            return SimpleNamespace(returncode=0, stdout="Compiled", stderr="")
        if cmd[:3] == ["gh", "release", "create"]:
            nf = cmd[cmd.index("--notes-file") + 1]
            notes_seen.append(Path(nf).read_text(encoding="utf-8"))
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(rel.subprocess, "run", fake_run)
    out_dir = tmp_path / "dist_out"
    monkeypatch.setattr(sys, "argv", [
        "release.py", "--app-dir", str(app_dir), "--version", "9.8.7",
        "--out-dir", str(out_dir), "--build-installer", "--publish", "--push-manifest",
    ])
    rc = rel.main()
    assert rc == 0

    upd = out_dir / "yt-dlp-desktop-update.zip"
    full = out_dir / "yt-dlp-desktop-win64.zip"
    setup = out_dir / "yt-dlp-desktop-setup-win64.exe"
    for p in (upd, full, setup, out_dir / "version.json", out_dir / "SHA256SUMS.txt"):
        assert p.is_file(), f"missing release output {p}"

    man = json.loads((tmp_root / "version.json").read_text(encoding="utf-8"))
    assert app._validate_manifest_fields(man) == "", "updater validation must stay valid with installer fields"
    assert man["sha256"] == rel.sha256_of(upd) and man["update_size"] == upd.stat().st_size
    assert man["installer_sha256"] == rel.sha256_of(setup) and man["installer_size"] == setup.stat().st_size
    assert man["installer_sha256"] != man["sha256"], "installer sha must not overwrite update zip sha"
    assert man["installer_url"].endswith("/v9.8.7/yt-dlp-desktop-setup-win64.exe")

    with zipfile.ZipFile(upd) as z:
        assert z.read("version.txt").decode().strip() == "9.8.7"
        assert not any(n.startswith("_internal/bin/") for n in z.namelist()), "update zip still excludes bin"

    sums = (out_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
    assert sums == [
        f"{rel.sha256_of(setup)}  yt-dlp-desktop-setup-win64.exe",
        f"{rel.sha256_of(upd)}  yt-dlp-desktop-update.zip",
        f"{rel.sha256_of(full)}  yt-dlp-desktop-win64.zip",
    ]
    gh_cmd = next(c for c in calls if c[:3] == ["gh", "release", "create"])
    for p in (upd, full, setup, out_dir / "version.json", out_dir / "SHA256SUMS.txt"):
        assert str(p) in gh_cmd
    assert len(notes_seen) == 1
    assert "yt-dlp-desktop-setup-win64.exe" in notes_seen[0] and "不需要管理员权限" in notes_seen[0]
    assert "更多信息" in notes_seen[0] and "SHA256SUMS.txt" not in notes_seen[0]
    assert env_seen and env_seen[0] == str(nsis_root.resolve())
    assert any(c[:2] == ["git", "push"] for c in calls), "push-manifest still runs after publish"


def test_default_output_dir_prefers_user_downloads_with_fallback(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(app.Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(app, "_windows_downloads_dir", lambda: fake_home / "Downloads")
    d1 = app._default_output_dir()
    assert d1 == fake_home / "Downloads" / "yt-dlp"
    assert not d1.exists(), "_default_output_dir must be pure and not create directories at import/resolve time"

    # If Downloads path is blocked by a regular file, falls back cleanly without creating dirs.
    bad_home = tmp_path / "blocked_home"
    bad_home.mkdir()
    (bad_home / "Downloads").write_text("file blocks directory", encoding="utf-8")
    monkeypatch.setattr(app.Path, "home", classmethod(lambda cls: bad_home))
    monkeypatch.setattr(app, "_windows_downloads_dir", lambda: bad_home / "Downloads")
    d2 = app._default_output_dir()
    assert d2 != bad_home / "Downloads" / "yt-dlp" and d2.name == "downloads"


# ============================================================
# v1.4.0: Update check / download reuse configured or system proxy with direct fallback
# ============================================================


def test_update_proxy_candidates_order_dedup_and_validation(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "http://127.0.0.1:7897")
    dummy_api._settings.update({"proxy": "http://127.0.0.1:7890", "use_system_proxy": False})
    assert dummy_api._update_proxy_candidates() == [
        "http://127.0.0.1:7890", "http://127.0.0.1:7897", "",
    ]

    dummy_api._settings["proxy"] = "http://127.0.0.1:7897"
    assert dummy_api._update_proxy_candidates() == ["http://127.0.0.1:7897", ""]

    # No explicit proxy & use_system_proxy False: still reuses active Windows system proxy before direct.
    dummy_api._settings["proxy"] = ""
    assert dummy_api._update_proxy_candidates() == ["http://127.0.0.1:7897", ""]

    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    dummy_api._settings["proxy"] = "not a valid proxy"
    assert dummy_api._update_proxy_candidates() == [""]


def test_check_update_reuses_proxy_then_falls_back_direct_and_restores_ctx(dummy_api, monkeypatch):
    dummy_api._settings["proxy"] = "http://user:secretpw@127.0.0.1:7890"
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    seen = []

    def fake_manifest():
        p = app._active_update_proxy()
        seen.append(p)
        if p:
            return None, "proxy unreachable"
        return _manifest(), "direct-src"

    monkeypatch.setattr(app, "_fetch_update_manifest", fake_manifest)
    res = dummy_api.check_update(True)
    assert res["ok"] is True and res["has_update"] is True and res["source"] == "direct-src"
    assert seen == ["http://user:secretpw@127.0.0.1:7890", ""]
    assert app._active_update_proxy() == "", "proxy context must be reset after check_update"


def test_check_update_success_via_proxy_does_not_retry_direct(dummy_api, monkeypatch):
    dummy_api._settings["proxy"] = "http://127.0.0.1:7890"
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    seen = []

    def fake_manifest():
        seen.append(app._active_update_proxy())
        return _manifest(), "proxy-src"

    monkeypatch.setattr(app, "_fetch_update_manifest", fake_manifest)
    res = dummy_api.check_update(False)
    assert res["ok"] is True and res["source"] == "proxy-src"
    assert seen == ["http://127.0.0.1:7890"]
    assert app._active_update_proxy() == ""


def test_update_worker_download_falls_back_from_proxy_to_direct(dummy_api, api_env, monkeypatch):
    import hashlib
    dummy_api._settings["proxy"] = "http://127.0.0.1:7890"
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    data = _zip_bytes("9.9.0")
    sha = hashlib.sha256(data).hexdigest()
    man = _manifest(update_size=len(data), sha256=sha)
    attempts = []

    def fake_dl(url, progress=None, timeout=480, expected_size=0):
        p = app._active_update_proxy()
        attempts.append(p)
        if p:
            raise RuntimeError("proxy tunnel failed")
        if progress:
            progress(len(data), len(data))
        return data

    monkeypatch.setattr(app, "_http_download", fake_dl)
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (man, "test"))
    app.Api._update_worker(dummy_api)
    assert dummy_api._update_state["phase"] == "ready", dummy_api._update_state
    assert attempts == ["http://127.0.0.1:7890", ""]
    assert app._active_update_proxy() == ""


def test_update_worker_download_all_fail_keeps_error_message_and_redacts(dummy_api, api_env, monkeypatch):
    dummy_api._settings["proxy"] = "http://bob:SuperSecret@127.0.0.1:7890"
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")

    def fail_dl(url, progress=None, timeout=480, expected_size=0):
        raise RuntimeError("tunnel failed via http://bob:SuperSecret@127.0.0.1:7890")

    monkeypatch.setattr(app, "_http_download", fail_dl)
    monkeypatch.setattr(app, "_fetch_update_manifest", lambda: (_manifest(), "test"))
    app.Api._update_worker(dummy_api)
    st = dummy_api._update_state
    assert st["phase"] == "error"
    assert st["message"].startswith("下载更新包失败：")
    assert "SuperSecret" not in st["message"]


def test_update_worker_manifest_fetch_falls_back_to_direct_when_uncached(dummy_api, api_env, monkeypatch):
    import hashlib
    dummy_api._settings["proxy"] = "http://127.0.0.1:7890"
    monkeypatch.setattr(app, "_get_system_proxy", lambda: "")
    data = _zip_bytes("9.9.0")
    man = _manifest(update_size=len(data), sha256=hashlib.sha256(data).hexdigest())
    seen = []

    def fake_manifest():
        p = app._active_update_proxy()
        seen.append(p)
        if p:
            return None, "proxy failed"
        return man, "direct"

    monkeypatch.setattr(app, "_fetch_update_manifest", fake_manifest)
    monkeypatch.setattr(app, "_http_download", lambda url, progress=None, timeout=480, expected_size=0: data)
    app.Api._update_worker(dummy_api)
    assert dummy_api._update_state["phase"] == "ready", dummy_api._update_state
    assert seen == ["http://127.0.0.1:7890", ""]
    assert app._active_update_proxy() == ""


def test_curl_and_probe_pass_proxy_via_stdin_config_not_argv(monkeypatch):
    from types import SimpleNamespace
    valid_url = f"https://github.com/{app.UPDATE_REPO}/releases/download/v9.9.0/yt-dlp-desktop-update.zip"
    proxy = "http://bob:TopSecret99@127.0.0.1:7890"
    calls = []

    def fake_run(cmd, **kw):
        calls.append((list(cmd), dict(kw)))
        out = b"302" if "-I" in cmd else b'{"ok":1}'
        return SimpleNamespace(returncode=0, stdout=out, stderr=b"")

    monkeypatch.setattr(app, "_curl_exe", lambda: "curl.exe")
    monkeypatch.setattr(app.subprocess, "run", fake_run)

    # Direct call without scope: no --config, no stdin payload.
    assert app._curl_bytes("https://example.test/a", timeout=7) == b'{"ok":1}'
    cmd0, kw0 = calls[-1]
    assert "--config" not in cmd0 and "input" not in kw0

    with app._update_proxy_scope(proxy):
        assert app._active_update_proxy() == proxy
        assert app._curl_bytes("https://example.test/a", timeout=7) == b'{"ok":1}'
        cmd1, kw1 = calls[-1]
        assert "--config" in cmd1 and "-" in cmd1
        assert b"proxy = " in kw1.get("input", b"") and b"TopSecret99" in kw1["input"]
        assert all("TopSecret99" not in a and "bob" not in a for a in cmd1), "proxy creds must never appear on argv"

        assert app._probe_update_url_reachable(valid_url) is True
        cmd2, kw2 = calls[-1]
        assert "-I" in cmd2 and "-L" not in cmd2 and "--config" in cmd2
        assert b"TopSecret99" in kw2.get("input", b"")
        assert all("TopSecret99" not in a and "bob" not in a for a in cmd2)

    # Context restored -> subsequent direct fetch does not inherit proxy.
    assert app._active_update_proxy() == ""
    app._curl_bytes("https://example.test/a", timeout=7)
    cmd3, kw3 = calls[-1]
    assert "--config" not in cmd3 and "input" not in kw3


def test_urllib_bytes_uses_proxy_handler_for_http_and_skips_urllib_for_socks(monkeypatch):
    opener_calls = []
    urlopen_calls = []

    class _FakeResp:
        status = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n=-1): return b"payload"

    class _FakeOpener:
        def open(self, req, timeout=4): return _FakeResp()

    def fake_build(*handlers):
        opener_calls.append(handlers)
        return _FakeOpener()

    monkeypatch.setattr(app.urllib.request, "build_opener", fake_build)
    monkeypatch.setattr(app.urllib.request, "urlopen", lambda req, timeout=4: (urlopen_calls.append(req) or _FakeResp()))

    with app._update_proxy_scope("http://127.0.0.1:7890"):
        assert app._urllib_bytes("https://example.test/m") == b"payload"
        assert len(opener_calls) == 1
        ph = opener_calls[0][0]
        assert getattr(ph, "proxies", {}).get("https") == "http://127.0.0.1:7890"
        assert urlopen_calls == []

    # socks5 proxy cannot be handled by urllib ProxyHandler -> falls back to urlopen (curl already handles socks5).
    with app._update_proxy_scope("socks5://127.0.0.1:1080"):
        assert app._urllib_bytes("https://example.test/m") == b"payload"
        assert len(urlopen_calls) == 1


def test_http_download_urllib_fallback_honors_proxy_and_direct(api_env, monkeypatch):
    monkeypatch.setattr(app, "_curl_exe", lambda: "")
    valid_url = f"https://github.com/{app.UPDATE_REPO}/releases/download/v9.9.0/yt-dlp-desktop-update.zip"
    payload = b"PK\x03\x04fake-update-zip-bytes"
    seen = []

    class _Resp:
        headers = {"Content-Length": str(len(payload))}
        def __init__(self): self.off = 0
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n):
            chunk = payload[self.off:self.off + n]
            self.off += len(chunk)
            return chunk

    class _Opener:
        def open(self, req, timeout=25):
            seen.append(("proxy-opener", req.full_url, timeout))
            return _Resp()

    monkeypatch.setattr(app.urllib.request, "build_opener", lambda *h: (seen.append(("build_opener", len(h))) or _Opener()))
    monkeypatch.setattr(app.urllib.request, "urlopen", lambda req, timeout=25: (seen.append(("urlopen", req.full_url, timeout)) or _Resp()))

    with app._update_proxy_scope("http://127.0.0.1:7890"):
        got = app._http_download(valid_url, timeout=10, expected_size=len(payload))
        assert got == payload
    assert any(item[0] == "proxy-opener" for item in seen)

    seen.clear()
    got2 = app._http_download(valid_url, timeout=10, expected_size=len(payload))
    assert got2 == payload
    assert seen == [("urlopen", valid_url, 25)], f"direct download must use urlopen, got {seen}"
