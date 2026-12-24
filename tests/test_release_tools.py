# -*- coding: utf-8 -*-
"""Unit and static regression tests for release tooling, build assets, CI, and NSIS installer."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_tool(name: str):
    path = ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"tool_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _make_fake_app_dir(base: Path) -> Path:
    app_dir = base / "pack" / "yt-dlp-desktop"
    (app_dir / "_internal" / "bin").mkdir(parents=True, exist_ok=True)
    (app_dir / "_internal" / "web").mkdir(parents=True, exist_ok=True)
    (app_dir / "yt-dlp.exe").write_bytes(b"MZ-launcher-bytes")
    (app_dir / "_internal" / "bin" / "yt-dlp.exe").write_bytes(b"core-yt-dlp")
    (app_dir / "_internal" / "web" / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    (app_dir / "使用说明.txt").write_text("readme", encoding="utf-8")
    return app_dir


def _make_fake_root(base: Path, version: str = "9.8.7", manifest_extra: dict | None = None) -> Path:
    root = base / "src"
    (root / "installer").mkdir(parents=True, exist_ok=True)
    (root / "assets").mkdir(parents=True, exist_ok=True)
    (root / "installer" / "yt-dlp-desktop.nsi").write_text("; dummy nsi\n", encoding="utf-8")
    (root / "assets" / "app.ico").write_bytes(b"ICO")
    (root / "app.py").write_text(f'APP_VERSION = "{version}"\n', encoding="utf-8")
    manifest = {
        "version": version,
        "notes": ["测试更新"],
        "installer_url": f"https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v{version}/yt-dlp-desktop-setup-win64.exe",
        "installer_size": 12345678,
        "installer_sha256": "a" * 64,
    }
    if manifest_extra:
        manifest.update(manifest_extra)
    (root / "version.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return root


# ---------------------------------------------------------------------------
# tools/release.py tests (P-06, P-07, P-09, P-10)
# ---------------------------------------------------------------------------


def test_release_does_not_modify_root_version_json_by_default(tmp_path, monkeypatch):
    rel = _load_tool("release")
    app_dir = _make_fake_app_dir(tmp_path)
    fake_root = _make_fake_root(tmp_path, version="9.8.7")
    root_manifest = fake_root / "version.json"
    before_bytes = root_manifest.read_bytes()

    out_dir = tmp_path / "out_local"
    monkeypatch.setattr(rel, "ROOT", fake_root)
    monkeypatch.setattr(sys, "argv", [
        "release.py", "--app-dir", str(app_dir), "--version", "9.8.7", "--out-dir", str(out_dir),
    ])
    rc = rel.main()
    assert rc == 0
    # Default local run must not touch ROOT/version.json
    assert root_manifest.read_bytes() == before_bytes

    out_manifest = json.loads((out_dir / "version.json").read_text(encoding="utf-8"))
    assert out_manifest["version"] == "9.8.7"
    assert out_manifest["sha256"] == rel.sha256_of(out_dir / "yt-dlp-desktop-update.zip")
    # Without --build-installer, pre-existing installer metadata is preserved rather than wiped
    assert out_manifest["installer_sha256"] == "a" * 64
    assert out_manifest["installer_size"] == 12345678
    assert out_manifest["installer_url"].endswith("/v9.8.7/yt-dlp-desktop-setup-win64.exe")


def test_release_write_root_manifest_requires_explicit_flag(tmp_path, monkeypatch):
    rel = _load_tool("release")
    app_dir = _make_fake_app_dir(tmp_path)
    fake_root = _make_fake_root(tmp_path, version="9.8.7")
    out_dir = tmp_path / "out_explicit"

    monkeypatch.setattr(rel, "ROOT", fake_root)
    monkeypatch.setattr(sys, "argv", [
        "release.py", "--app-dir", str(app_dir), "--version", "9.8.7",
        "--out-dir", str(out_dir), "--write-root-manifest",
    ])
    assert rel.main() == 0
    assert (fake_root / "version.json").read_bytes() == (out_dir / "version.json").read_bytes()


def test_release_push_manifest_guards(tmp_path, monkeypatch):
    rel = _load_tool("release")
    app_dir = _make_fake_app_dir(tmp_path)
    fake_root = _make_fake_root(tmp_path, version="9.8.7")
    before = (fake_root / "version.json").read_bytes()
    monkeypatch.setattr(rel, "ROOT", fake_root)

    # --push-manifest without --publish must fail fast
    monkeypatch.setattr(sys, "argv", [
        "release.py", "--app-dir", str(app_dir), "--version", "9.8.7",
        "--out-dir", str(tmp_path / "o1"), "--build-installer", "--push-manifest",
    ])
    assert rel.main() == 2
    assert (fake_root / "version.json").read_bytes() == before

    # --push-manifest + --publish without --build-installer must also fail fast
    monkeypatch.setattr(rel.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not invoke gh/git")))
    monkeypatch.setattr(sys, "argv", [
        "release.py", "--app-dir", str(app_dir), "--version", "9.8.7",
        "--out-dir", str(tmp_path / "o2"), "--publish", "--push-manifest",
    ])
    assert rel.main() == 2
    assert (fake_root / "version.json").read_bytes() == before


@pytest.mark.parametrize("bad_ver", ["vv9.8.7", "V9.8.7", "main", "9.8", "../9.8.7"])
def test_release_rejects_malformed_version_arg(tmp_path, monkeypatch, bad_ver):
    rel = _load_tool("release")
    app_dir = _make_fake_app_dir(tmp_path)
    fake_root = _make_fake_root(tmp_path, version="9.8.7")
    monkeypatch.setattr(rel, "ROOT", fake_root)
    monkeypatch.setattr(sys, "argv", [
        "release.py", "--app-dir", str(app_dir), "--version", bad_ver, "--out-dir", str(tmp_path / "o"),
    ])
    assert rel.main() == 2


def test_reproducible_update_and_full_zip_sha256(tmp_path):
    rel = _load_tool("release")
    app_dir = _make_fake_app_dir(tmp_path)
    upd1 = tmp_path / "upd1.zip"
    upd2 = tmp_path / "upd2.zip"
    full1 = tmp_path / "full1.zip"
    full2 = tmp_path / "full2.zip"

    rel.make_update_zip(app_dir, upd1, "1.3.9")
    rel.make_full_zip(app_dir, full1)

    # Shift mtimes across all source files to simulate a later build / different checkout timestamp
    for p in app_dir.rglob("*"):
        if p.is_file():
            os.utime(p, (1700000000, 1700000000))

    rel.make_update_zip(app_dir, upd2, "1.3.9")
    rel.make_full_zip(app_dir, full2)

    assert rel.sha256_of(upd1) == rel.sha256_of(upd2)
    assert rel.sha256_of(full1) == rel.sha256_of(full2)

    for zp in (upd1, full1):
        with zipfile.ZipFile(zp) as zf:
            infos = zf.infolist()
            assert infos
            assert all(info.date_time == rel.FIXED_ZIP_TIME for info in infos)


def test_make_installer_min_size_parameter(tmp_path, monkeypatch):
    rel = _load_tool("release")
    app_dir = _make_fake_app_dir(tmp_path)
    fake_root = _make_fake_root(tmp_path, version="9.8.7")
    nsis_dir = tmp_path / "nsis"
    (nsis_dir / "Stubs").mkdir(parents=True)
    makensis = nsis_dir / "makensis.exe"
    makensis.write_bytes(b"MZ")

    monkeypatch.setattr(rel, "ROOT", fake_root)

    def fake_run(cmd, **kw):
        out_arg = next(a for a in cmd if str(a).startswith("/DOUTFILE="))
        out_path = Path(str(out_arg).split("=", 1)[1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"X" * 4096)
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(rel.subprocess, "run", fake_run)

    # Default 10MB threshold still guards against broken/tiny production builds
    with pytest.raises(RuntimeError, match="NSIS installer build failed"):
        rel.make_installer(app_dir, tmp_path / "too_small.exe", "9.8.7", makensis_path=makensis)

    # Custom min_size allows testing small synthetic packages
    built = rel.make_installer(app_dir, tmp_path / "small_ok.exe", "9.8.7", makensis_path=makensis, min_size=1024)
    assert built.is_file() and built.stat().st_size == 4096


def test_find_nsis_makensis_warns_or_forbids_system_fallback(tmp_path, monkeypatch, capsys):
    rel = _load_tool("release")
    empty_locked = tmp_path / "empty_build_assets_nsis"
    empty_locked.mkdir()

    sys_nsis = tmp_path / "sys_nsis"
    (sys_nsis / "Stubs").mkdir(parents=True)
    sys_exe = sys_nsis / "makensis.exe"
    sys_exe.write_bytes(b"MZ")

    monkeypatch.setattr(rel.shutil, "which", lambda name: str(sys_exe) if "makensis" in name else None)
    monkeypatch.delenv("RELEASE_STRICT_NSIS", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    # Non-strict fallback works but emits a prominent warning
    found = rel.find_nsis_makensis(empty_locked, strict=False)
    assert found == sys_exe.resolve()
    out = capsys.readouterr().out
    assert "[WARN]" in out

    # Explicit strict=True forbids unverified system fallback
    with pytest.raises(RuntimeError, match="strict mode"):
        rel.find_nsis_makensis(empty_locked, strict=True)

    # RELEASE_STRICT_NSIS=1 also forbids fallback without passing strict=True
    monkeypatch.setenv("RELEASE_STRICT_NSIS", "1")
    with pytest.raises(RuntimeError, match="strict mode"):
        rel.find_nsis_makensis(empty_locked)


def test_push_manifest_from_detached_tag_when_main_is_ahead(tmp_path, monkeypatch):
    """Real isolated local git test: tag detached HEAD behind origin/main pushes cleanly without force."""
    rel = _load_tool("release")

    def git(args, cwd):
        return subprocess.run(
            ["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True, encoding="utf-8",
        )

    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    git(["init", "--bare", str(origin)], tmp_path)
    git(["clone", str(origin), str(work)], tmp_path)
    git(["config", "user.name", "tester"], work)
    git(["config", "user.email", "tester@example.test"], work)
    git(["checkout", "-b", "main"], work)

    (work / "version.json").write_text(json.dumps({"version": "1.0.0", "sha256": ""}) + "\n", encoding="utf-8")
    git(["add", "version.json"], work)
    git(["commit", "-m", "init v1.0.0"], work)
    git(["tag", "v1.0.0"], work)
    git(["push", "origin", "main", "--tags"], work)

    # Advance origin/main ahead of tag v1.0.0 with another commit
    (work / "OTHER.txt").write_text("main moved forward\n", encoding="utf-8")
    git(["add", "OTHER.txt"], work)
    git(["commit", "-m", "docs: advance main"], work)
    git(["push", "origin", "main"], work)

    # Checkout detached tag (matches GitHub Actions tag trigger when main moved forward)
    git(["checkout", "--detach", "v1.0.0"], work)
    assert not (work / "OTHER.txt").exists()

    monkeypatch.setattr(rel, "ROOT", work)
    new_manifest = json.dumps({"version": "1.0.0", "sha256": "b" * 64}, indent=2) + "\n"
    out_manifest = tmp_path / "out_version.json"
    out_manifest.write_text(new_manifest, encoding="utf-8")

    rc = rel.push_manifest_to_main(new_manifest, "v1.0.0", out_manifest)
    assert rc == 0

    # Verify origin/main has both the updated version.json AND the ahead commit's OTHER.txt
    verify = tmp_path / "verify"
    git(["clone", "-b", "main", str(origin), str(verify)], tmp_path)
    assert json.loads((verify / "version.json").read_text(encoding="utf-8"))["sha256"] == "b" * 64
    assert (verify / "OTHER.txt").read_text(encoding="utf-8") == "main moved forward\n"


def test_push_manifest_failure_logs_diagnostic_and_never_force_pushes(tmp_path, monkeypatch, capsys):
    rel = _load_tool("release")
    fake_root = _make_fake_root(tmp_path, version="1.3.9")
    monkeypatch.setattr(rel, "ROOT", fake_root)

    seen = []

    def fake_run_git(args, cwd):
        seen.append(list(args))
        if args[:2] == ["fetch", "origin"]:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[:2] == ["rev-parse", "--verify"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="not a git repo")
        if args[0] == "push":
            return SimpleNamespace(returncode=1, stdout="", stderr="non-fast-forward rejected")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(rel, "_run_git", fake_run_git)
    rc = rel.push_manifest_to_main('{"version":"1.3.9"}\n', "v1.3.9", tmp_path / "version.json")
    assert rc != 0
    out = capsys.readouterr().out
    assert "请勿重复执行 --publish" in out
    assert not any("--force" in cmd or "-f" in cmd for cmd in seen)


def test_release_body_is_end_user_only():
    rel = _load_tool("release")
    body = rel.build_release_body({"version": "1.3.9", "notes": ["在线更新更稳"]}, "https://example.test/v1.3.9", True)
    assert "yt-dlp-desktop-setup-win64.exe" in body
    assert "yt-dlp-desktop-win64.zip" in body
    assert "更多信息" in body
    assert "在线更新更稳" in body
    # End-user release body must NOT expose developer/scripting/CI jargon
    for forbidden in ("SHA256SUMS.txt", "Agent", "/D=", "%LOCALAPPDATA%", "version.json", "UAC"):
        assert forbidden not in body, f"release body should be end-user friendly, unexpected token: {forbidden}"


# ---------------------------------------------------------------------------
# tools/check_release.py tests (P-09)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw_tag,expect_ok", [
    ("", True),
    ("1.3.8", True),
    ("v1.3.8", True),
    ("vv1.3.8", False),
    ("V1.3.8", False),
    ("main", False),
    ("fix/v1.3.8", False),
    ("1.3", False),
    ("9.9.9", False),
])
def test_check_release_strict_regex(tmp_path, raw_tag, expect_ok):
    chk = _load_tool("check_release")
    (tmp_path / "app.py").write_text('APP_VERSION = "1.3.8"\n', encoding="utf-8")
    (tmp_path / "version.json").write_text(json.dumps({"version": "1.3.8"}), encoding="utf-8")
    ok, msg = chk.check_release(root=tmp_path, release_version=raw_tag)
    assert ok is expect_ok, f"tag={raw_tag!r}, msg={msg}"


def test_check_release_detects_app_manifest_mismatch_when_tag_empty(tmp_path):
    chk = _load_tool("check_release")
    (tmp_path / "app.py").write_text('APP_VERSION = "1.3.9"\n', encoding="utf-8")
    (tmp_path / "version.json").write_text(json.dumps({"version": "1.3.8"}), encoding="utf-8")
    ok, msg = chk.check_release(root=tmp_path, release_version="")
    assert ok is False
    assert "APP_VERSION" in msg and "version.json" in msg


# ---------------------------------------------------------------------------
# tools/prepare_build_assets.py tests (P-10)
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_zip(path: Path, files: dict[str, bytes]) -> str:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_download_verified_reuses_matching_local_cache(tmp_path, monkeypatch):
    pba = _load_tool("prepare_build_assets")
    dest = tmp_path / "cached.bin"
    payload = b"cached-verified-payload"
    dest.write_bytes(payload)
    want = _sha256_bytes(payload)

    monkeypatch.setattr(pba.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call curl")))
    monkeypatch.setattr(pba.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call urlopen")))

    got = pba.download_verified("https://example.test/cached.bin", dest, want)
    assert got == dest


def test_download_verified_redownloads_on_hash_mismatch(tmp_path, monkeypatch):
    pba = _load_tool("prepare_build_assets")
    dest = tmp_path / "item.bin"
    dest.write_bytes(b"corrupted-old-cache")
    good = b"fresh-valid-bytes"
    want = _sha256_bytes(good)

    monkeypatch.setattr(pba, "_curl_exe", lambda: "fake-curl")

    def fake_run(cmd, **kw):
        out_path = Path(cmd[cmd.index("-o") + 1])
        out_path.write_bytes(good)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(pba.subprocess, "run", fake_run)
    got = pba.download_verified("https://example.test/item.bin", dest, want)
    assert got == dest and dest.read_bytes() == good


def test_prepare_reuses_cache_and_cleans_stale_extract_subdirs(tmp_path, monkeypatch):
    pba = _load_tool("prepare_build_assets")
    out_dir = tmp_path / "build_assets"
    out_dir.mkdir()

    ytdlp_bytes = b"MZ-yt-dlp"
    (out_dir / "yt-dlp.exe").write_bytes(ytdlp_bytes)
    lock = {
        "yt-dlp.exe": {"url": "https://example.test/yt-dlp.exe", "sha256": _sha256_bytes(ytdlp_bytes)},
        "deno.zip": {
            "url": "https://example.test/deno.zip",
            "sha256": _build_zip(out_dir / "deno.zip", {"deno.exe": b"DENO"}),
        },
        "ffmpeg.zip": {
            "url": "https://example.test/ffmpeg.zip",
            "sha256": _build_zip(out_dir / "ffmpeg.zip", {
                "ffmpeg-new/bin/ffmpeg.exe": b"FFMPEG",
                "ffmpeg-new/bin/ffprobe.exe": b"FFPROBE",
            }),
        },
        "nsis.zip": {
            "url": "https://example.test/nsis.zip",
            "sha256": _build_zip(out_dir / "nsis.zip", {
                "nsis-3.13/makensis.exe": b"NSIS",
                "nsis-3.13/Stubs/lzma": b"STUB",
                "nsis-3.13/Contrib/Language files/SimpChinese.nlf": b"NLF",
            }),
        },
    }
    lock_path = tmp_path / "build_assets.lock.json"
    lock_path.write_text(json.dumps(lock), encoding="utf-8")

    # Plant stale files in old extraction subdirectories
    for sub in ("deno", "ffmpeg", "nsis"):
        stale_dir = out_dir / sub / "old-version"
        stale_dir.mkdir(parents=True)
        (stale_dir / "stale_old.txt").write_text("stale", encoding="utf-8")

    # Network must not be touched because all 4 archives match lock hashes
    monkeypatch.setattr(pba.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected download")))
    monkeypatch.setattr(pba.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected download")))

    pba.prepare(out_dir=out_dir, lock_path=lock_path)

    for sub in ("deno", "ffmpeg", "nsis"):
        assert not (out_dir / sub / "old-version" / "stale_old.txt").exists(), f"stale file left in {sub}/"
    assert (out_dir / "deno.exe").read_bytes() == b"DENO"
    assert (out_dir / "ffmpeg.exe").read_bytes() == b"FFMPEG"
    assert (out_dir / "ffprobe.exe").read_bytes() == b"FFPROBE"
    assert pba.find_makensis(out_dir / "nsis") == out_dir / "nsis" / "nsis-3.13" / "makensis.exe"


# ---------------------------------------------------------------------------
# NSIS script, workflow, .gitignore & docs static checks (P-01..P-10)
# ---------------------------------------------------------------------------


def test_nsis_script_safety_invariants():
    nsi = (ROOT / "installer" / "yt-dlp-desktop.nsi").read_text(encoding="utf-8")

    # P-01: Never silently skip locked files; enforce overwrite + error checks + rollback
    assert "AllowSkipFiles off" in nsi
    assert "SetOverwrite on" in nsi
    assert "IfErrors _inst_rollback" in nsi
    assert "_inst_rollback:" in nsi

    # P-01/P-02: Strict path-scoped process detection, NEVER kill by process name
    code_only = "\n".join(
        ln for ln in nsi.splitlines() if not ln.lstrip().startswith(";")
    ).lower()
    assert "EnsureTargetNotRunning" in nsi
    assert "Call EnsureTargetNotRunning" in nsi
    assert "Call un.EnsureTargetNotRunning" in nsi
    assert "YTDLP_TARGET_DIR" in nsi
    assert "CloseMainWindow" in nsi
    assert "StartsWith" in nsi
    assert "taskkill" not in code_only
    assert "/im " not in code_only
    assert "stop-process" not in code_only

    # P-02: Uninstall checks leftover core files before deleting uninstall entry / Uninstall.exe
    assert "_uninst_leftover:" in nsi
    uninst_sec = nsi[nsi.index('Section "Uninstall"'):]
    assert uninst_sec.index('Delete "$INSTDIR\\yt-dlp.exe"') < uninst_sec.index('DeleteRegKey HKCU "${APPREG}"')
    assert uninst_sec.index('_uninst_leftover') < uninst_sec.index('Delete "$INSTDIR\\Uninstall.exe"')
    assert uninst_sec.index('_uninst_leftover') < uninst_sec.index('DeleteRegKey HKCU "${APPREG}"')

    # P-03: Conditional Run key cleanup matching only current $INSTDIR\yt-dlp.exe
    assert "un.CleanOwnAutostart" in nsi
    assert 'ReadRegStr $0 HKCU "${RUNREG}" "${RUNVAL}"' in nsi
    assert 'DeleteRegValue HKCU "${RUNREG}" "${RUNVAL}"' in nsi
    assert "StrCmp $0 $1" in nsi

    # P-07: Directory validation & /D= boundary enforcement via Win32 GetCommandLineW (unstripped by NSIS exehead)
    assert "Function .onInit" in nsi
    assert "Function .onVerifyInstDir" in nsi
    assert "!define MAX_INSTDIR_LEN 240" in nsi
    assert "CheckCmdlineDArg" in nsi
    assert "kernel32::GetCommandLineW" in nsi
    assert "ValidateInstDirPath" in nsi
    assert "GetFileAttributesW" in nsi
    assert '安装路径不能包含相对路径段（..）' in nsi

    # R2-P1-01 & R2-P2-04: Atomic _internal rename probe before deleting yt-dlp.exe & fail-closed process check
    assert 'Rename "$INSTDIR\\_internal" "$INSTDIR\\_internal.uninst_probe"' in uninst_sec
    assert uninst_sec.index('_internal.uninst_probe') < uninst_sec.index('Delete "$INSTDIR\\yt-dlp.exe"')
    assert '严格 fail-closed' in nsi

    # P-08: Clean old _internal via backup/replace with rollback, protecting downloads
    assert 'Rename "$INSTDIR\\_internal" "$INSTDIR\\_internal.old_bak"' in nsi
    assert 'File /r /x "downloads"' in nsi


def test_workflow_gitignore_and_docs_invariants():
    wf = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    # Non-tag workflow_dispatch must not blindly pass github.ref_name (e.g. "main") as RELEASE_VERSION
    assert "github.event.inputs.version || github.ref_name" not in wf
    assert "github.ref_type == 'tag'" in wf
    assert "RELEASE_STRICT_NSIS" in wf
    assert "purge.jsdelivr.net/gh/HELIX-AISTUDIO/yt-dlp-desktop@main/version.json" in wf
    assert "continue-on-error: true" in wf
    assert "$releaseArgs" in wf and "$args =" not in wf

    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "installer/*.exe" in [ln.strip() for ln in gitignore]

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    manual = (ROOT / "使用说明.txt").read_text(encoding="utf-8")
    for doc in (readme, manual):
        assert "/S /D=D:\\Tools\\yt-dlp-desktop" in doc
        assert "不要加引号" in doc
        assert "SHA256SUMS.txt" in doc
        assert "_?=" in doc


def test_r2_zip_compresslevel_and_case_insensitive_bin_exclusion(tmp_path):
    rel_mod = _load_tool("release")
    app_dir = tmp_path / "app"
    (app_dir / "_internal" / "BIN").mkdir(parents=True)
    (app_dir / "_internal" / "lib").mkdir(parents=True)
    (app_dir / "yt-dlp.exe").write_bytes(b"MZ" + b"A" * 4096)
    (app_dir / "_internal" / "BIN" / "ffmpeg.exe").write_bytes(b"FFMPEG")
    # Realistic semi-compressible text payload where level 9 beats level 6
    src_text = (ROOT / "app.py").read_bytes()
    (app_dir / "_internal" / "lib" / "payload.py").write_bytes(src_text)

    upd = tmp_path / "upd.zip"
    rel_mod.make_update_zip(app_dir, upd, "1.3.9")
    with zipfile.ZipFile(upd, "r") as z:
        names = set(z.namelist())
        assert not any(n.lower().startswith("_internal/bin/") for n in names), "uppercase _internal/BIN must be skipped"
        info = z.getinfo("_internal/lib/payload.py")
        csize_lv9 = info.compress_size

    # Compare against explicit level 6 zip of the same payload
    cmp6 = tmp_path / "cmp6.zip"
    with zipfile.ZipFile(cmp6, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z6:
        z6.write(app_dir / "_internal" / "lib" / "payload.py", "_internal/lib/payload.py")
    with zipfile.ZipFile(cmp6, "r") as z6:
        csize_lv6 = z6.getinfo("_internal/lib/payload.py").compress_size
    assert csize_lv9 < csize_lv6, f"level 9 ({csize_lv9}) must compress smaller than level 6 ({csize_lv6})"


def test_r2_push_manifest_single_branch_tag_and_no_dirty_root_on_push_reject(tmp_path, monkeypatch):
    rel_mod = _load_tool("release")
    def run_git(cwd, *args):
        p = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)
        return p.stdout.strip()

    bare = tmp_path / "remote.git"
    bare.mkdir()
    run_git(bare, "init", "--bare", "-b", "main")

    seed = tmp_path / "seed"
    run_git(tmp_path, "clone", str(bare), str(seed))
    run_git(seed, "config", "user.name", "Tester")
    run_git(seed, "config", "user.email", "tester@example.com")
    (seed / "version.json").write_text('{"version": "1.3.8", "sha256": ""}\n', encoding="utf-8")
    run_git(seed, "add", "version.json")
    run_git(seed, "commit", "-m", "initial v1.3.8")
    run_git(seed, "tag", "v1.3.8")
    run_git(seed, "push", "origin", "main", "v1.3.8")

    # Advance remote main ahead of tag v1.3.8
    (seed / "README.md").write_text("ahead commit\n", encoding="utf-8")
    run_git(seed, "add", "README.md")
    run_git(seed, "commit", "-m", "advance main")
    run_git(seed, "push", "origin", "main")

    # Simulate GitHub Actions tag checkout: --single-branch --branch v1.3.8 --depth=1
    ci_clone = tmp_path / "ci-tag"
    run_git(tmp_path, "clone", "--single-branch", "--branch", "v1.3.8", "--depth=1", str(bare), str(ci_clone))
    run_git(ci_clone, "config", "user.name", "CI Bot")
    run_git(ci_clone, "config", "user.email", "ci@example.com")
    monkeypatch.setattr(rel_mod, "ROOT", ci_clone)

    out_m = tmp_path / "out" / "version.json"
    out_m.parent.mkdir(parents=True)
    new_manifest = '{"version": "1.3.8", "sha256": "' + ("a" * 64) + '"}\n'
    out_m.write_text(new_manifest, encoding="utf-8")

    rc = rel_mod.push_manifest_to_main(new_manifest, "v1.3.8", out_m)
    assert rc == 0, "explicit refspec fetch must allow single-branch tag checkout to push manifest cleanly"
    assert json.loads((ci_clone / "version.json").read_text(encoding="utf-8"))["sha256"] == "a" * 64

    # Now simulate rejected push (read-only/broken push URL) and confirm ROOT/version.json is NOT dirtied
    before_text = (ci_clone / "version.json").read_text(encoding="utf-8")
    orig_run_git = rel_mod._run_git

    def fail_on_push(args, cwd):
        if args and args[0] == "push":
            return subprocess.CompletedProcess(["git", *args], 1, "", "remote rejected")
        return orig_run_git(args, cwd)

    monkeypatch.setattr(rel_mod, "_run_git", fail_on_push)
    bad_manifest = '{"version": "1.3.8", "sha256": "' + ("b" * 64) + '"}\n'
    rc_fail = rel_mod.push_manifest_to_main(bad_manifest, "v1.3.8", out_m)
    assert rc_fail != 0
    assert (ci_clone / "version.json").read_text(encoding="utf-8") == before_text, "failed push must not dirty ROOT/version.json"


def test_r2_prepare_build_assets_accepts_bin_makensis_layout(tmp_path, monkeypatch):
    pba_mod = _load_tool("prepare_build_assets")
    def make_zip(path: Path, files: dict[str, bytes]):
        with zipfile.ZipFile(path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    yt_p = src_dir / "yt-dlp.exe"
    yt_p.write_bytes(b"YT")
    deno_z = src_dir / "deno.zip"
    ff_z = src_dir / "ffmpeg.zip"
    nsis_z = src_dir / "nsis.zip"
    lock = {
        "yt-dlp.exe": {"url": "https://example.invalid/yt-dlp.exe", "sha256": hashlib.sha256(b"YT").hexdigest()},
        "deno.zip": {"url": "https://example.invalid/deno.zip", "sha256": make_zip(deno_z, {"deno.exe": b"DENO"})},
        "ffmpeg.zip": {"url": "https://example.invalid/ffmpeg.zip", "sha256": make_zip(ff_z, {"bin/ffmpeg.exe": b"FF", "bin/ffprobe.exe": b"FP"})},
        "nsis.zip": {
            "url": "https://example.invalid/nsis.zip",
            "sha256": make_zip(nsis_z, {
                "nsis-3.13/Bin/makensis.exe": b"MK",
                "nsis-3.13/Stubs/lzma": b"ST",
                "nsis-3.13/Contrib/Language files/SimpChinese.nlf": b"ZH",
            }),
        },
    }
    lock_p = tmp_path / "lock.json"
    lock_p.write_text(json.dumps(lock), encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    for name, src in (("yt-dlp.exe", yt_p), ("deno.zip", deno_z), ("ffmpeg.zip", ff_z), ("nsis.zip", nsis_z)):
        shutil.copy2(src, out_dir / name)

    res = pba_mod.prepare(out_dir=out_dir, lock_path=lock_p)
    assert res == out_dir
    assert (out_dir / "deno.exe").is_file() and (out_dir / "ffmpeg.exe").is_file()


def test_prepare_build_assets_optional_aria2_and_project_lock_pinned(tmp_path):
    pba_mod = _load_tool("prepare_build_assets")
    lock = json.loads((ROOT / "tools" / "build_assets.lock.json").read_text(encoding="utf-8"))
    assert "aria2.zip" in lock
    assert "aria2" in lock["aria2.zip"]["url"] and "1.37.0" in lock["aria2.zip"]["url"]
    assert len(lock["aria2.zip"]["sha256"]) == 64
    # Full project lock must pass validation (including optional aria2.zip).
    pba_mod.load_lock(ROOT / "tools" / "build_assets.lock.json")

    def make_zip(path: Path, files: dict[str, bytes]):
        with zipfile.ZipFile(path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    src = tmp_path / "src"
    src.mkdir()
    yt_p = src / "yt-dlp.exe"
    yt_p.write_bytes(b"YT")
    deno_z = src / "deno.zip"
    ff_z = src / "ffmpeg.zip"
    nsis_z = src / "nsis.zip"
    aria_z = src / "aria2.zip"
    lock_data = {
        "yt-dlp.exe": {"url": "https://example.invalid/yt-dlp.exe", "sha256": hashlib.sha256(b"YT").hexdigest()},
        "deno.zip": {"url": "https://example.invalid/deno.zip", "sha256": make_zip(deno_z, {"deno.exe": b"DENO"})},
        "ffmpeg.zip": {"url": "https://example.invalid/ffmpeg.zip", "sha256": make_zip(ff_z, {"bin/ffmpeg.exe": b"FF", "bin/ffprobe.exe": b"FP"})},
        "nsis.zip": {
            "url": "https://example.invalid/nsis.zip",
            "sha256": make_zip(nsis_z, {
                "nsis-3.13/makensis.exe": b"MK",
                "nsis-3.13/Stubs/lzma": b"ST",
                "nsis-3.13/Contrib/Language files/SimpChinese.nlf": b"ZH",
            }),
        },
        "aria2.zip": {"url": "https://example.invalid/aria2.zip", "sha256": make_zip(aria_z, {"aria2-1.37.0-win-64bit-build1/aria2c.exe": b"ARIA"})},
    }
    lock_p = tmp_path / "lock.json"
    lock_p.write_text(json.dumps(lock_data), encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    for name, src_f in (("yt-dlp.exe", yt_p), ("deno.zip", deno_z), ("ffmpeg.zip", ff_z), ("nsis.zip", nsis_z), ("aria2.zip", aria_z)):
        shutil.copy2(src_f, out_dir / name)

    res = pba_mod.prepare(out_dir=out_dir, lock_path=lock_p)
    assert res == out_dir
    assert (out_dir / "aria2c.exe").read_bytes() == b"ARIA"
