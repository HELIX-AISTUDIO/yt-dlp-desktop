# -*- coding: utf-8 -*-
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

import app


def _worker_api(dummy_api):
    dummy_api._set_update = app.Api._set_update.__get__(dummy_api, app.Api)
    dummy_api.update_poll = app.Api.update_poll.__get__(dummy_api, app.Api)
    return dummy_api


def _emit_apply_ps1(dummy_api, api_env, monkeypatch, *, with_stage_ver=True, old_ver_txt=None,
                    extra_stage_files=None, with_bin_keep=False):
    stage = api_env / "updates" / "stage-9.9.9"
    (stage / "_internal").mkdir(parents=True, exist_ok=True)
    (stage / "_internal" / "python.dll").write_bytes(b"NEW_PY")
    (stage / "yt-dlp.exe").write_bytes(b"NEW_EXE")
    if with_stage_ver:
        (stage / "version.txt").write_text("9.9.9", encoding="utf-8")
    for rel, content in (extra_stage_files or {}).items():
        p = stage / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)

    app_dir = api_env / "app"
    (app_dir / "_internal").mkdir(parents=True, exist_ok=True)
    (app_dir / "yt-dlp.exe").write_bytes(b"OLD_EXE")
    (app_dir / "_internal" / "python.dll").write_bytes(b"OLD_PY")
    if old_ver_txt is not None:
        (app_dir / "version.txt").write_text(old_ver_txt, encoding="utf-8")

    bin_target = (app_dir / "_bin_keep") if with_bin_keep else (app_dir / "_internal" / "bin")
    bin_target.mkdir(parents=True, exist_ok=True)
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        (bin_target / name).write_bytes(f"OLD_{name}".encode())

    api = _worker_api(dummy_api)
    api._manager = type("M", (), {
        "pause_all_for_exit": lambda self: None,
        "kill_all": lambda self: None,
        "has_active": lambda self: False,
        "cv": threading.Condition(),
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
    txt = txt.replace(f"Get-Process -Id {os.getpid()}", "Get-Process -Id 99999999")
    script_path.write_text(txt, encoding="utf-8-sig")
    return script_path, app_dir, stage


def _open_exclusive_win32_handle(path: Path):
    """Open a file on Windows with dwShareMode=0 (exclusive lock, blocks read/write/delete/move)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    handle = k32.CreateFileW(str(path), GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0x80, None)
    if not handle or handle == INVALID_HANDLE_VALUE:
        raise OSError(f"CreateFileW exclusive lock failed: err={ctypes.get_last_error()}")
    return k32, handle


# ============================================================
# B-03: Same-volume staging, cross-volume safety, anti-nesting rollback
# ============================================================

@pytest.mark.skipif(os.name != "nt", reason="PowerShell update script is Windows-only")
def test_apply_ps1_same_volume_staging_syncs_version_txt_and_cleans_temp(dummy_api, api_env, monkeypatch):
    script_path, app_dir, _stage = _emit_apply_ps1(
        dummy_api, api_env, monkeypatch, with_stage_ver=True, old_ver_txt="1.3.8",
    )
    txt = script_path.read_text(encoding="utf-8-sig")
    # Must stage into same-volume temp dir first instead of direct cross-volume Move-Item $newInt -> $oldInt.
    assert ".upd-stage-tmp" in txt
    assert "Move-Item -LiteralPath $newInt -Destination $oldInt" not in txt
    assert "Copy-Item -LiteralPath $newInt -Destination $localInt -Recurse -Force" in txt
    assert "Move-Item -LiteralPath $localInt -Destination $oldInt -Force" in txt

    txt = txt.replace(
        "$newProc = Start-AppProcess $exe $appDir",
        "$newProc = $null",
    ).replace("$alive = $false", "$alive = $true")
    script_path.write_text(txt, encoding="utf-8-sig")

    p = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
        capture_output=True, text=True, timeout=30,
    )
    assert p.returncode == 0, p.stderr
    assert (app_dir / "yt-dlp.exe").read_bytes() == b"NEW_EXE"
    assert (app_dir / "_internal" / "python.dll").read_bytes() == b"NEW_PY"
    assert (app_dir / "version.txt").read_text(encoding="utf-8").strip() == "9.9.9"
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        assert (app_dir / "_internal" / "bin" / name).read_bytes() == f"OLD_{name}".encode()
    assert not (app_dir / ".upd-stage-tmp").exists()
    assert not (app_dir / "_internal.bak").exists()
    assert not (app_dir / "yt-dlp.exe.bak").exists()
    assert not (app_dir / "version.txt.bak").exists()
    assert not (api_env / "updates" / "last_update_error.txt").exists()


@pytest.mark.skipif(os.name != "nt", reason="PowerShell update script is Windows-only")
def test_apply_ps1_staging_copy_failure_leaves_old_install_untouched(dummy_api, api_env, monkeypatch):
    script_path, app_dir, stage = _emit_apply_ps1(
        dummy_api, api_env, monkeypatch,
        with_stage_ver=True, old_ver_txt="1.3.8",
        extra_stage_files={"_internal/locked_src.dll": b"LOCKED_SRC"},
    )
    k32, handle = _open_exclusive_win32_handle(stage / "_internal" / "locked_src.dll")
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
            capture_output=True, text=True, timeout=30,
        )
    finally:
        k32.CloseHandle(handle)

    assert p.returncode == 0, p.stderr
    assert (app_dir / "yt-dlp.exe").read_bytes() == b"OLD_EXE"
    assert (app_dir / "_internal" / "python.dll").read_bytes() == b"OLD_PY"
    assert (app_dir / "version.txt").read_text(encoding="utf-8").strip() == "1.3.8"
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        assert (app_dir / "_internal" / "bin" / name).read_bytes() == f"OLD_{name}".encode()
    assert not (app_dir / ".upd-stage-tmp").exists()
    assert not (app_dir / "_internal.bak").exists()
    assert not (app_dir / "_internal" / "_internal.bak").exists()
    err_file = api_env / "updates" / "last_update_error.txt"
    assert err_file.is_file() and err_file.read_text(encoding="utf-8-sig").strip()


@pytest.mark.skipif(os.name != "nt", reason="PowerShell update script is Windows-only")
def test_apply_ps1_locked_old_internal_refuses_nested_rollback_and_exits_nonzero(dummy_api, api_env, monkeypatch):
    """When swapped _internal has a locked file during rollback, script must NOT nest _internal.bak
    inside _internal/_internal.bak, must NOT report fake 'rolled back', and must exit non-zero."""
    script_path, app_dir, _stage = _emit_apply_ps1(dummy_api, api_env, monkeypatch)
    ready_flag = api_env / "updates" / "swapped.flag"
    locked_flag = api_env / "updates" / "locked.flag"
    txt = script_path.read_text(encoding="utf-8-sig")
    hook = (
        f"Set-Content -LiteralPath '{ready_flag}' -Value '1' -Encoding UTF8; "
        f"$dl = (Get-Date).AddSeconds(10); "
        f"while ((-not (Test-Path -LiteralPath '{locked_flag}')) -and ((Get-Date) -lt $dl)) {{ Start-Sleep -Milliseconds 50 }}; "
        'throw "injected post-swap failure with locked _internal"'
    )
    txt = txt.replace('Log "replaced ok; launching"', hook, 1)
    script_path.write_text(txt, encoding="utf-8-sig")

    proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    k32 = None
    handle = None
    try:
        deadline = time.time() + 15
        while not ready_flag.is_file() and time.time() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        assert ready_flag.is_file(), "updater did not reach post-swap hook"
        k32, handle = _open_exclusive_win32_handle(app_dir / "_internal" / "python.dll")
        locked_flag.write_text("locked", encoding="utf-8")
        _out, _err = proc.communicate(timeout=30)
    finally:
        if handle and k32:
            k32.CloseHandle(handle)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    assert proc.returncode != 0, "failed rollback must exit with non-zero code"
    assert not (app_dir / "_internal" / "_internal.bak").exists(), "must NEVER nest _internal.bak inside _internal"
    assert (app_dir / "_internal.bak").is_dir(), "intact backup must stay preserved at _internal.bak"
    assert (app_dir / "_internal.bak" / "python.dll").read_bytes() == b"OLD_PY"
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        assert (app_dir / "_internal.bak" / "bin" / name).read_bytes() == f"OLD_{name}".encode()
    log_txt = (api_env / "updates" / "apply_update.log").read_text(encoding="utf-8-sig", errors="replace")
    assert "rolled back _internal (with bin)" not in log_txt, "must never falsely claim rollback succeeded"
    assert "ROLLBACK ERR:" in log_txt
    err_txt = (api_env / "updates" / "last_update_error.txt").read_text(encoding="utf-8-sig", errors="replace")
    assert err_txt.startswith("ROLLBACK_FAILED:")


@pytest.mark.skipif(os.name != "nt", reason="PowerShell update script is Windows-only")
def test_apply_ps1_rollback_restores_version_txt_and_supports_legacy_bin_keep(dummy_api, api_env, monkeypatch):
    script_path, app_dir, _stage = _emit_apply_ps1(
        dummy_api, api_env, monkeypatch,
        with_stage_ver=True, old_ver_txt="1.3.8", with_bin_keep=True,
    )
    txt = script_path.read_text(encoding="utf-8-sig")
    txt = txt.replace('Log "replaced ok; launching"', 'throw "boom after swap"', 1)
    script_path.write_text(txt, encoding="utf-8-sig")

    p = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
        capture_output=True, text=True, timeout=30,
    )
    assert p.returncode == 0, p.stderr
    assert (app_dir / "version.txt").read_text(encoding="utf-8").strip() == "1.3.8"
    assert not (app_dir / "version.txt.bak").exists()
    assert not (app_dir / "_bin_keep").exists()
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        assert (app_dir / "_internal" / "bin" / name).read_bytes() == f"OLD_{name}".encode()
    assert (api_env / "updates" / "last_update_error.txt").is_file()


# ============================================================
# B-05: WaitForExit timeout must exit non-zero and NOT spawn a duplicate instance
# ============================================================

@pytest.mark.skipif(os.name != "nt", reason="PowerShell update script is Windows-only")
def test_apply_ps1_wait_timeout_exits_nonzero_without_spawning_duplicate(dummy_api, api_env, monkeypatch):
    script_path, app_dir, _stage = _emit_apply_ps1(dummy_api, api_env, monkeypatch)
    spawn_marker = api_env / "updates" / "duplicate_spawned.flag"
    # Spawn a real sandboxed child Python process to act as an old instance that does not exit in time.
    old_proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        txt = script_path.read_text(encoding="utf-8-sig")
        txt = txt.replace("Get-Process -Id 99999999", f"Get-Process -Id {old_proc.pid}", 1)
        txt = txt.replace("WaitForExit(20000)", "WaitForExit(800)", 1)
        # Shadow Start-Process at the top of the script so ANY accidental launch is detected without altering script syntax.
        mk_q = str(spawn_marker).replace("'", "''")
        txt = (
            f"function Start-Process {{ Set-Content -LiteralPath '{mk_q}' -Value 'SPAWNED' -Encoding UTF8; return $null }}\n"
            + txt
        )
        script_path.write_text(txt, encoding="utf-8-sig")

        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
            capture_output=True, text=True, timeout=20,
        )
    finally:
        old_proc.terminate()
        try:
            old_proc.wait(timeout=5)
        except Exception:
            old_proc.kill()

    assert p.returncode == 2
    assert not spawn_marker.exists(), "timeout path must NEVER launch a second instance"
    assert (app_dir / "yt-dlp.exe").read_bytes() == b"OLD_EXE"
    assert (app_dir / "_internal" / "python.dll").read_bytes() == b"OLD_PY"
    log_txt = (api_env / "updates" / "apply_update.log").read_text(encoding="utf-8-sig", errors="replace")
    assert "TIMEOUT:" in log_txt
    err_txt = (api_env / "updates" / "last_update_error.txt").read_text(encoding="utf-8-sig", errors="replace")
    assert "still running" in err_txt


# ============================================================
# B-04: Extended liveness watch (12s) catches 5.5s delayed crash and rolls back cleanly
# ============================================================

@pytest.mark.skipif(os.name != "nt", reason="PowerShell update script is Windows-only")
def test_apply_ps1_extended_watch_rolls_back_5_5s_delayed_crash(dummy_api, api_env, monkeypatch):
    script_path, app_dir, _stage = _emit_apply_ps1(
        dummy_api, api_env, monkeypatch, with_stage_ver=True, old_ver_txt="1.3.8",
    )
    txt = script_path.read_text(encoding="utf-8-sig")
    assert "$watchMs = 12000" in txt, "default liveness window must be extended to >=12s"

    crasher = api_env / "updates" / "crash_5_5s.py"
    crasher.write_text("import sys, time\ntime.sleep(5.5)\nsys.exit(23)\n", encoding="utf-8")
    py_q = sys.executable.replace("'", "''")
    cr_q = str(crasher).replace("'", "''")
    txt = txt.replace(
        "$newProc = Start-AppProcess $exe $appDir",
        f"$newProc = Start-Process -FilePath '{py_q}' -ArgumentList '\"{cr_q}\"' -WorkingDirectory $appDir -WindowStyle Hidden -PassThru",
        1,
    )
    script_path.write_text(txt, encoding="utf-8-sig")

    t0 = time.monotonic()
    p = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
        capture_output=True, text=True, timeout=30,
    )
    elapsed = time.monotonic() - t0
    assert p.returncode == 0, p.stderr
    assert 5.0 <= elapsed < 11.5, f"expected crash detection around 5.5-6.5s, got {elapsed:.2f}s"
    assert (app_dir / "yt-dlp.exe").read_bytes() == b"OLD_EXE"
    assert (app_dir / "_internal" / "python.dll").read_bytes() == b"OLD_PY"
    assert (app_dir / "version.txt").read_text(encoding="utf-8").strip() == "1.3.8"
    for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        assert (app_dir / "_internal" / "bin" / name).read_bytes() == f"OLD_{name}".encode()
    assert not (api_env / "updates" / "pending_version.txt").exists()
    log_txt = (api_env / "updates" / "apply_update.log").read_text(encoding="utf-8-sig", errors="replace")
    assert "new process exited early" in log_txt
    assert "rolled back _internal (with bin)" in log_txt
    err_txt = (api_env / "updates" / "last_update_error.txt").read_text(encoding="utf-8-sig", errors="replace")
    assert "new process exited early" in err_txt


# ============================================================
# P-11: last_update_error.txt one-shot consumption, redaction, truncation + guard coordination
# ============================================================

def test_pending_update_guard_consumes_last_update_error_once_redacted(dummy_api, api_env, monkeypatch):
    api = _worker_api(dummy_api)
    monkeypatch.setattr(app, "_app_exe", lambda: "")
    upd = api_env / "updates"
    upd.mkdir(parents=True, exist_ok=True)
    ef = upd / "last_update_error.txt"
    raw = (
        "Failed copying C:\\Users\\alice\\AppData\\Local\\yt-dlp-desktop\\stage "
        "via http://bob:SuperSecret99@127.0.0.1:7890\n"
        + ("X" * 300)
    )
    ef.write_bytes(b"\xef\xbb\xbf" + raw.encode("utf-8"))

    app._pending_update_guard(api)
    st = api.update_poll()
    assert st["phase"] == "error"
    assert "上次自动更新失败并已自动回滚到原版本" in st["message"]
    assert "alice" not in st["message"]
    assert "SuperSecret99" not in st["message"]
    assert "***" in st["message"]
    assert "\n" not in st["message"]
    assert len(st["message"]) < 220
    assert not ef.exists(), "last_update_error.txt must be consumed and deleted"

    # Second startup must NOT replay the consumed error.
    api._set_update(phase="idle")
    app._pending_update_guard(api)
    assert api.update_poll()["phase"] == "idle"


def test_pending_update_guard_surfaces_rollback_failed_and_pending_lifecycle(dummy_api, api_env, monkeypatch):
    api = _worker_api(dummy_api)
    monkeypatch.setattr(app, "_app_exe", lambda: "")
    upd = api_env / "updates"
    upd.mkdir(parents=True, exist_ok=True)

    ef = upd / "last_update_error.txt"
    ef.write_text("ROLLBACK_FAILED: target _internal still exists", encoding="utf-8-sig")
    app._pending_update_guard(api)
    st = api.update_poll()
    assert st["phase"] == "error"
    assert "回滚未完成" in st["message"] and "重新安装" in st["message"]
    assert not ef.exists()

    # Fresh pending_version <= APP_VERSION (just upgraded, PS liveness window still running): keep briefly.
    api._set_update(phase="idle")
    pf = upd / "pending_version.txt"
    pf.write_bytes(b"\xef\xbb\xbf" + app.APP_VERSION.encode("utf-8"))
    app._pending_update_guard(api)
    assert pf.is_file(), "fresh same-version pending marker should not be prematurely unlinked"
    assert api.update_poll()["phase"] == "idle"

    # Stale same-version pending_version (>=60s old): cleaned up.
    old_ts = time.time() - 120
    os.utime(pf, (old_ts, old_ts))
    app._pending_update_guard(api)
    assert not pf.exists()

    # Higher pending_version (update failed to advance APP_VERSION): consumed + skipped + error shown.
    pf.write_bytes(b"\xef\xbb\xbf" + b"9.9.9")
    app._pending_update_guard(api)
    assert not pf.exists()
    assert api._settings.get("update_skipped_version") == "9.9.9"
    assert api.update_poll()["phase"] == "error"


# ============================================================
# P-04: HKCU Uninstall DisplayVersion sync (3 scenarios + guard hook)
# ============================================================

class _FakeRegKey:
    def __init__(self, store, subkey):
        self.store = store
        self.subkey = subkey

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _make_fake_winreg(initial_keys):
    store = {k.lower(): dict(v) for k, v in initial_keys.items()}
    calls = {"open": 0, "create": 0, "set": []}

    class _FakeWinreg:
        HKEY_CURRENT_USER = 0x80000001
        KEY_READ = 0x20019
        KEY_SET_VALUE = 0x0002
        REG_SZ = 1

        @staticmethod
        def OpenKey(hive, subkey, reserved=0, access=0):
            calls["open"] += 1
            k = subkey.lower()
            if k not in store:
                raise FileNotFoundError(subkey)
            return _FakeRegKey(store, k)

        @staticmethod
        def CreateKey(*a, **kw):
            calls["create"] += 1
            raise AssertionError("must NEVER call CreateKey for uninstall DisplayVersion sync")

        @staticmethod
        def CreateKeyEx(*a, **kw):
            calls["create"] += 1
            raise AssertionError("must NEVER call CreateKeyEx for uninstall DisplayVersion sync")

        @staticmethod
        def QueryValueEx(key_obj, name):
            d = store[key_obj.subkey]
            if name not in d:
                raise FileNotFoundError(name)
            return d[name], 1

        @staticmethod
        def SetValueEx(key_obj, name, reserved, typ, value):
            store[key_obj.subkey][name] = value
            calls["set"].append((key_obj.subkey, name, value))

    return _FakeWinreg, store, calls


@pytest.mark.skipif(os.name != "nt", reason="HKCU uninstall registry is Windows-only")
def test_sync_uninstall_display_version_three_scenarios(monkeypatch, dummy_api, api_env):
    reg_key = app._UNINSTALL_REG_KEY.lower()

    # Scenario 1: Uninstall key exists AND InstallLocation matches (case/trailing-slash normalized) -> updates.
    fw1, store1, calls1 = _make_fake_winreg({
        app._UNINSTALL_REG_KEY: {
            "DisplayName": "yt-dlp",
            "InstallLocation": r"D:\Apps\yt-dlp-desktop\\",
            "DisplayVersion": "1.3.8",
        }
    })
    monkeypatch.setitem(sys.modules, "winreg", fw1)
    assert app._sync_uninstall_display_version("1.3.9", r"d:\apps\yt-dlp-desktop\yt-dlp.exe") is True
    assert store1[reg_key]["DisplayVersion"] == "1.3.9"
    assert store1[reg_key]["DisplayName"] == "yt-dlp"
    assert calls1["create"] == 0
    assert len(calls1["set"]) == 1

    # Scenario 2: Uninstall key exists for install A, portable app runs from install B -> must NOT modify A.
    fw2, store2, calls2 = _make_fake_winreg({
        app._UNINSTALL_REG_KEY: {
            "InstallLocation": r"C:\Installed\yt-dlp-desktop",
            "DisplayVersion": "1.3.8",
        }
    })
    monkeypatch.setitem(sys.modules, "winreg", fw2)
    assert app._sync_uninstall_display_version("1.3.9", r"E:\Portable\yt-dlp-desktop\yt-dlp.exe") is False
    assert store2[reg_key]["DisplayVersion"] == "1.3.8"
    assert calls2["set"] == []
    assert calls2["create"] == 0

    # Scenario 3: Uninstall key does NOT exist (green/portable build) -> must NOT create key.
    fw3, store3, calls3 = _make_fake_winreg({})
    monkeypatch.setitem(sys.modules, "winreg", fw3)
    assert app._sync_uninstall_display_version("1.3.9", r"E:\Portable\yt-dlp-desktop\yt-dlp.exe") is False
    assert reg_key not in store3
    assert calls3["create"] == 0
    assert calls3["set"] == []

    # Guard integration: _pending_update_guard calls sync on packaged startup.
    fw4, store4, _calls4 = _make_fake_winreg({
        app._UNINSTALL_REG_KEY: {
            "InstallLocation": r"D:\Apps\yt-dlp-desktop",
            "DisplayVersion": "1.3.0",
        }
    })
    monkeypatch.setitem(sys.modules, "winreg", fw4)
    monkeypatch.setattr(app, "_app_exe", lambda: r"D:\Apps\yt-dlp-desktop\yt-dlp.exe")
    app._pending_update_guard(_worker_api(dummy_api))
    assert store4[reg_key]["DisplayVersion"] == app.APP_VERSION


# ============================================================
# P-05: Remove @latest ghost source + HEAD 404 protection on fallback/conflict
# ============================================================

def _man_bytes(ver, sha="a" * 64, size=1234):
    return json.dumps({
        "version": ver,
        "update_url": f"https://github.com/{app.UPDATE_REPO}/releases/download/v{ver}/yt-dlp-desktop-update.zip",
        "sha256": sha,
        "update_size": size,
    }).encode("utf-8")


def test_manifest_urls_remove_jsdelivr_latest(monkeypatch):
    monkeypatch.delenv("YTDLP_UPDATE_MANIFEST_URL", raising=False)
    urls = app._update_manifest_urls()
    assert not any("@latest" in u for u in urls), f"@latest must be removed: {urls}"
    assert any("/releases/latest/download/version.json" in u for u in urls)
    assert any("raw.githubusercontent.com" in u and "/main/version.json" in u for u in urls)
    assert any("cdn.jsdelivr.net/gh/" in u and "@main/version.json" in u for u in urls)


def test_fetch_manifest_rejects_404_ghost_from_fallback_and_handles_conflict(monkeypatch):
    monkeypatch.delenv("YTDLP_UPDATE_MANIFEST_URL", raising=False)
    urls = app._update_manifest_urls()
    primary, raw_url, cdn_url = urls[0], urls[1], urls[2]

    # Case 1: Primary & raw fail; jsDelivr @main serves stale 2.2.0 whose update_url is 404 -> rejected.
    def fake_fetch_ghost(url, timeout=7):
        if url == cdn_url:
            return _man_bytes("2.2.0")
        return b""

    probed = []
    monkeypatch.setattr(app, "_curl_bytes", fake_fetch_ghost)
    monkeypatch.setattr(app, "_urllib_bytes", lambda *a, **k: b"")
    monkeypatch.setattr(app, "_probe_update_url_reachable", lambda u, timeout=5: probed.append(u) or False)

    data, src = app._fetch_update_manifest()
    assert data is None
    assert "404" in src
    assert probed and probed[0].endswith("/v2.2.0/yt-dlp-desktop-update.zip")

    # Case 2: Conflict window — raw already bumped to 9.9.9 (404 asset), cdn still serves current version -> accept current.
    def fake_fetch_conflict(url, timeout=7):
        if url == raw_url:
            return _man_bytes("9.9.9")
        if url == cdn_url:
            return _man_bytes(app.APP_VERSION)
        return b""

    monkeypatch.setattr(app, "_curl_bytes", fake_fetch_conflict)
    monkeypatch.setattr(app, "_probe_update_url_reachable", lambda u, timeout=5: False)
    data2, src2 = app._fetch_update_manifest()
    assert data2 is not None and data2["version"] == app.APP_VERSION
    assert src2 == cdn_url

    # Case 3: Fallback serves real 9.9.9 whose update_url probes reachable (True) -> accepted.
    monkeypatch.setattr(app, "_curl_bytes", lambda url, timeout=7: _man_bytes("9.9.9") if url == cdn_url else b"")
    monkeypatch.setattr(app, "_probe_update_url_reachable", lambda u, timeout=5: True)
    data3, src3 = app._fetch_update_manifest()
    assert data3 is not None and data3["version"] == "9.9.9" and src3 == cdn_url

    # Case 4: Fallback serves 9.9.9 when probe is inconclusive (None, e.g. github.com timed out) -> tolerated fallback.
    monkeypatch.setattr(app, "_probe_update_url_reachable", lambda u, timeout=5: None)
    data4, src4 = app._fetch_update_manifest()
    assert data4 is not None and data4["version"] == "9.9.9" and src4 == cdn_url


def test_probe_update_url_reachable_checks_head_without_redirect(monkeypatch):
    valid_url = f"https://github.com/{app.UPDATE_REPO}/releases/download/v9.9.9/yt-dlp-desktop-update.zip"
    assert app._probe_update_url_reachable("https://evil.example/a.zip") is False

    seen_cmds = []

    def make_curl_runner(code_bytes):
        def _run(cmd, **kw):
            seen_cmds.append(cmd)
            return SimpleNamespace(returncode=0, stdout=code_bytes, stderr=b"")
        return _run

    monkeypatch.setattr(app, "_curl_exe", lambda: "C:\\Windows\\System32\\curl.exe")
    monkeypatch.setattr(app.subprocess, "run", make_curl_runner(b"302"))
    assert app._probe_update_url_reachable(valid_url) is True
    assert "-I" in seen_cmds[-1] and "-L" not in seen_cmds[-1]

    monkeypatch.setattr(app.subprocess, "run", make_curl_runner(b"404"))
    assert app._probe_update_url_reachable(valid_url) is False

    # When curl unavailable, urllib HEAD fallback handles 302 and 404 cleanly.
    monkeypatch.setattr(app, "_curl_exe", lambda: "")

    class _FakeOpener:
        def __init__(self, exc):
            self.exc = exc

        def open(self, req, timeout=5):
            assert req.get_method() == "HEAD"
            raise self.exc

    monkeypatch.setattr(
        app.urllib.request, "build_opener",
        lambda *a: _FakeOpener(urllib.error.HTTPError(valid_url, 302, "Found", {}, None)),
    )
    assert app._probe_update_url_reachable(valid_url) is True

    monkeypatch.setattr(
        app.urllib.request, "build_opener",
        lambda *a: _FakeOpener(urllib.error.HTTPError(valid_url, 404, "Not Found", {}, None)),
    )
    assert app._probe_update_url_reachable(valid_url) is False

    monkeypatch.setattr(
        app.urllib.request, "build_opener",
        lambda *a: _FakeOpener(urllib.error.URLError("timed out")),
    )
    assert app._probe_update_url_reachable(valid_url) is None


# ============================================================
# B-10: update_ytdlp same-dir temp, mandatory backup, atomic os.replace & rollback
# ============================================================

def _setup_ytdlp_update_env(dummy_api, api_env, monkeypatch, old_bytes=b"OLD_CORE_BINARY_" * 50, new_bytes=b"NEW_CORE_BINARY_" * 60):
    target = api_env / "install_root" / "_internal" / "bin" / "yt-dlp.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(old_bytes)
    monkeypatch.setattr(app, "YTDLP", target)
    dummy_api._ytdlp_version = "2025.01.01"
    monkeypatch.setattr(app, "_latest_ytdlp_version", lambda: ("2026.02.02", None))
    new_sha = hashlib.sha256(new_bytes).hexdigest()
    sums = f"{new_sha}  yt-dlp.exe\n".encode("utf-8")
    monkeypatch.setattr(app, "_curl_bytes", lambda *a, **k: sums)
    monkeypatch.setattr(app, "_urllib_bytes", lambda *a, **k: b"")

    dest_seen = []

    def fake_download(url, dest, attempts=3, expected_sha256=""):
        assert expected_sha256 == new_sha
        dest_seen.append(Path(dest))
        Path(dest).write_bytes(new_bytes)
        return True, None

    monkeypatch.setattr(app, "_download_file", fake_download)
    monkeypatch.setattr(app, "run_capture", lambda cmd, timeout=30: (0, "2026.02.02\n"))
    return target, old_bytes, new_bytes, dest_seen


def test_update_ytdlp_uses_same_dir_temp_and_updates_atomically(dummy_api, api_env, monkeypatch):
    target, old_bytes, new_bytes, dest_seen = _setup_ytdlp_update_env(dummy_api, api_env, monkeypatch)
    res = dummy_api.update_ytdlp()
    assert res["ok"] is True and res["updated"] is True
    assert dest_seen and dest_seen[0].parent == target.parent, "temp file must reside in target's own directory"
    assert target.read_bytes() == new_bytes
    assert target.with_name("yt-dlp.exe.backup").read_bytes() == old_bytes
    assert dummy_api._ytdlp_version == "2026.02.02"
    assert not dest_seen[0].exists()


def test_update_ytdlp_aborts_without_touching_target_when_backup_fails(dummy_api, api_env, monkeypatch):
    target, old_bytes, _new_bytes, dest_seen = _setup_ytdlp_update_env(dummy_api, api_env, monkeypatch)
    monkeypatch.setattr(app.shutil, "copy2", lambda src, dst: (_ for _ in ()).throw(OSError("simulated disk full")))
    res = dummy_api.update_ytdlp()
    assert res["ok"] is False
    assert "备份" in res["message"]
    assert target.read_bytes() == old_bytes
    assert dummy_api._ytdlp_version == "2025.01.01"
    assert dest_seen and not dest_seen[0].exists()



def test_update_ytdlp_locked_target_on_replace_preserves_original_binary(dummy_api, api_env, monkeypatch):
    target, old_bytes, _new_bytes, dest_seen = _setup_ytdlp_update_env(dummy_api, api_env, monkeypatch)
    real_replace = os.replace

    def flaky_replace(src, dst):
        if Path(dst).resolve() == target.resolve() and Path(src).name.startswith("yt-dlp.update."):
            raise PermissionError("file in use by another process")
        return real_replace(src, dst)

    monkeypatch.setattr(app.os, "replace", flaky_replace)
    res = dummy_api.update_ytdlp()
    assert res["ok"] is False
    assert "替换核心失败" in res["message"]
    assert target.read_bytes() == old_bytes, "atomic os.replace failure must leave original exe intact"
    assert dummy_api._ytdlp_version == "2025.01.01"
    assert dest_seen and not dest_seen[0].exists()



def test_update_ytdlp_damaged_target_rolls_back_atomically_from_backup(dummy_api, api_env, monkeypatch):
    target, old_bytes, _new_bytes, dest_seen = _setup_ytdlp_update_env(dummy_api, api_env, monkeypatch)
    real_replace = os.replace
    rollback_calls = []

    def corrupting_replace(src, dst):
        if Path(dst).resolve() == target.resolve() and Path(src).name.startswith("yt-dlp.update."):
            # Simulate catastrophic partial write/truncation before error.
            target.write_bytes(b"TRUNCATED")
            raise OSError("I/O error during replace")
        if Path(src).name == "yt-dlp.exe.backup" and Path(dst).resolve() == target.resolve():
            rollback_calls.append((src, dst))
        return real_replace(src, dst)

    monkeypatch.setattr(app.os, "replace", corrupting_replace)
    res = dummy_api.update_ytdlp()
    assert res["ok"] is False
    assert len(rollback_calls) == 1
    assert target.read_bytes() == old_bytes, "rollback must atomically restore original binary"
    assert dummy_api._ytdlp_version == "2025.01.01"
    assert dest_seen and not dest_seen[0].exists()



def test_update_ytdlp_rollback_failure_returns_explicit_error_and_backup_path(dummy_api, api_env, monkeypatch):
    target, _old_bytes, _new_bytes, dest_seen = _setup_ytdlp_update_env(dummy_api, api_env, monkeypatch)
    real_replace = os.replace

    def failing_both(src, dst):
        if Path(dst).resolve() == target.resolve() and Path(src).name.startswith("yt-dlp.update."):
            target.write_bytes(b"BROKEN")
            raise OSError("write error")
        if Path(src).name == "yt-dlp.exe.backup" and Path(dst).resolve() == target.resolve():
            raise PermissionError("rollback blocked")
        return real_replace(src, dst)

    monkeypatch.setattr(app.os, "replace", failing_both)
    res = dummy_api.update_ytdlp()
    assert res["ok"] is False
    assert "自动回滚失败" in res["message"]
    assert "yt-dlp.exe.backup" in res["message"]
    assert res.get("backup", "").endswith("yt-dlp.exe.backup")
    assert dummy_api._ytdlp_version == "2025.01.01"
    assert dest_seen and not dest_seen[0].exists()


# ============================================================
# Round 2 Updater Fixes (F-01, F-02, F-09, F-11)
# ============================================================
def test_r2_f01_and_f02_ps1_bracket_path_and_clean_exit_code_zero(dummy_api, api_env, tmp_path, monkeypatch):
    """F-01: [bracket] app dir updates cleanly via ProcessStartInfo; F-02: rc=0 exit inside 12s watch does NOT roll back."""
    app_dir = tmp_path / "VideoGrab [v1.3.9] 便携版"
    (app_dir / "_internal" / "bin").mkdir(parents=True)
    (app_dir / "_internal" / "old.txt").write_text("old", encoding="utf-8")
    (app_dir / "_internal" / "bin" / "yt-dlp.exe").write_bytes(b"BIN")
    (app_dir / "version.txt").write_text("1.3.8", encoding="utf-8")
    # Real Windows executable that exits cleanly with ExitCode=0 immediately (cmd /c or where/timeout/python)
    py_exe = Path(sys.executable)
    # Build a tiny batch? ProcessStartInfo UseShellExecute=False can run a .cmd via cmd.exe, or copy a real tiny exe.
    # Use system's whoami.exe or hostname.exe (exits rc=0 cleanly within <1s, zero side effects).
    clean_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "hostname.exe"
    if not clean_exe.is_file():
        pytest.skip("hostname.exe not found")
    old_exe = app_dir / "yt-dlp.exe"
    shutil.copy2(clean_exe, old_exe)

    stage = api_env / "updates" / "stage-9.9.9"
    (stage / "_internal").mkdir(parents=True)
    (stage / "_internal" / "new_marker.txt").write_text("new-139", encoding="utf-8")
    shutil.copy2(clean_exe, stage / "yt-dlp.exe")
    (stage / "version.txt").write_text("9.9.9", encoding="utf-8")

    monkeypatch.setattr(app, "_app_exe", lambda: str(old_exe))
    dummy_api._update_state = {"phase": "ready", "version": "9.9.9", "stage": str(stage)}
    ps_captured = []
    real_popen = subprocess.Popen
    real_thread = threading.Thread
    monkeypatch.setattr(app.subprocess, "Popen", lambda cmd, **kw: ps_captured.append(cmd))
    monkeypatch.setattr(app.threading, "Thread", lambda *a, **kw: SimpleNamespace(start=lambda: None))

    res = dummy_api.apply_update()
    assert res["ok"] is True
    monkeypatch.setattr(app.subprocess, "Popen", real_popen)
    monkeypatch.setattr(app.threading, "Thread", real_thread)
    script = api_env / "updates" / "apply_update.ps1"
    ps_txt = script.read_text(encoding="utf-8-sig")
    assert "Start-AppProcess" in ps_txt and "ProcessStartInfo" in ps_txt
    # Replace wait PID with non-existent PID so Phase 1 completes immediately
    ps_txt = ps_txt.replace(f"Get-Process -Id {os.getpid()}", "Get-Process -Id 99999999")
    script.write_text(ps_txt, encoding="utf-8-sig")

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True, text=True, timeout=30,
    )
    log_txt = (api_env / "updates" / "apply_update.log").read_text(encoding="utf-8", errors="replace")
    assert proc.returncode == 0, f"PS failed: rc={proc.returncode} log={log_txt}"
    assert "new process exited cleanly (rc=0)" in log_txt
    assert "launched ok" in log_txt
    assert (app_dir / "_internal" / "new_marker.txt").is_file(), "clean rc=0 exit must NOT trigger rollback"
    assert (app_dir / "version.txt").read_text(encoding="utf-8").strip() == "9.9.9"
    assert not (app_dir / "_internal.bak").exists()
    assert not (api_env / "updates" / "last_update_error.txt").exists()


def test_r2_f09_delayed_cleanup_removes_stale_failed_remnants(dummy_api, api_env, tmp_path, monkeypatch):
    app_dir = tmp_path / "pkg"
    app_dir.mkdir()
    exe = app_dir / "yt-dlp.exe"
    exe.write_bytes(b"EXE")
    failed_dir = app_dir / "_internal.failed-20261223000000111"
    failed_dir.mkdir()
    (failed_dir / "stale.dll").write_bytes(b"x")
    failed_exe = app_dir / "yt-dlp.exe.failed-20261223000000111"
    failed_exe.write_bytes(b"y")
    old_t = time.time() - 120
    os.utime(failed_dir, (old_t, old_t))
    os.utime(failed_exe, (old_t, old_t))

    monkeypatch.setattr(app, "_app_exe", lambda: str(exe))
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    dummy_api._update_state = {"phase": "idle"}
    dummy_api._delayed_cleanup()
    assert not failed_dir.exists()
    assert not failed_exe.exists()


def test_r2_f11_update_ytdlp_forbids_downgrade_singleflight_and_cleans_backup(dummy_api, tmp_path, monkeypatch):
    bin_dir = tmp_path / "_internal" / "bin"
    bin_dir.mkdir(parents=True)
    target = bin_dir / "yt-dlp.exe"
    target.write_bytes(b"OLD-BIN" * 200)
    monkeypatch.setattr(app, "YTDLP", target)
    dummy_api._ytdlp_version = "2026.12.01"
    dummy_api._ytdlp_update_lock = threading.Lock()

    # 1) Downgrade refused (2026.12.01 -> 2026.01.01)
    monkeypatch.setattr(app, "_latest_ytdlp_version", lambda: ("2026.01.01", None))
    r_down = dummy_api.update_ytdlp()
    assert r_down["ok"] is True and r_down["updated"] is False
    assert dummy_api._ytdlp_version == "2026.12.01"

    # 2) Single-flight lock rejects concurrent invocation
    assert dummy_api._ytdlp_update_lock.acquire(blocking=False)
    try:
        r_busy = dummy_api.update_ytdlp()
        assert r_busy["ok"] is False and "正在更新" in r_busy["message"]
    finally:
        dummy_api._ytdlp_update_lock.release()

    # 3) Successful upgrade atomically replaces target and preserves single last-good backup
    new_bytes = b"NEW-BIN" * 300
    digest = hashlib.sha256(new_bytes).hexdigest()
    monkeypatch.setattr(app, "_latest_ytdlp_version", lambda: ("2026.12.25", None))
    monkeypatch.setattr(app, "_curl_bytes", lambda *a, **kw: f"{digest}  yt-dlp.exe\n".encode("utf-8"))

    def fake_dl(url, dest, **kw):
        Path(dest).write_bytes(new_bytes)
        return True, ""

    monkeypatch.setattr(app, "_download_file", fake_dl)
    monkeypatch.setattr(app, "run_capture", lambda *a, **kw: (0, "2026.12.25\n"))
    r_ok = dummy_api.update_ytdlp()
    assert r_ok["ok"] is True and r_ok["updated"] is True
    assert target.read_bytes() == new_bytes
    assert (bin_dir / "yt-dlp.exe.backup").read_bytes() == b"OLD-BIN" * 200
