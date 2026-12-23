# -*- coding: utf-8 -*-
"""Build release packages for yt-dlp desktop and publish them to GitHub Releases.

Usage (local):
    python tools/release.py --app-dir pack/yt-dlp-desktop --version 2.3.0 --publish [--push-manifest]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "HELIX-AISTUDIO/yt-dlp-desktop"


def log(*a):
    print(*a, flush=True)


def app_version() -> str:
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', src)
    if not m:
        raise RuntimeError("APP_VERSION not found in app.py")
    return m.group(1)


def _skip_rel(rel: str) -> bool:
    parts = [p.lower() for p in rel.replace("\\", "/").split("/") if p]
    if any(p in ("downloads", "__pycache__", ".git", ".pytest_cache") for p in parts):
        return True
    if parts and parts[-1].endswith((".log", ".part", ".tmp", ".bak")):
        return True
    return False


def make_update_zip(app_dir: Path, dst: Path, version: str) -> None:
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(app_dir / "yt-dlp.exe", "yt-dlp.exe")
        for p in sorted((app_dir / "_internal").rglob("*")):
            rel = str(p.relative_to(app_dir)).replace("\\", "/")
            if rel.startswith("_internal/bin/"):
                continue  # core binaries stay in place; updates only replace the app itself
            if _skip_rel(rel):
                continue
            if p.is_file():
                z.write(p, rel)
        # the client verifies this file against the manifest version before applying
        z.writestr("version.txt", version)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_nsis_makensis(search_root: Path | None = None) -> Path:
    """Find makensis.exe from hash-verified build_assets first, then system installs."""
    import shutil
    search_root = Path(search_root) if search_root else (ROOT / "build_assets" / "nsis")
    candidates = []
    if search_root.is_dir():
        candidates.extend(sorted(search_root.rglob("makensis.exe")))
    sys_makensis = shutil.which("makensis.exe") or shutil.which("makensis")
    if sys_makensis:
        candidates.append(Path(sys_makensis))
    for pf in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if pf:
            candidates.append(Path(pf) / "NSIS" / "makensis.exe")
            candidates.append(Path(pf) / "NSIS" / "Bin" / "makensis.exe")
    existing = [Path(p).resolve() for p in candidates if p and Path(p).is_file()]
    if existing:
        existing.sort(key=lambda p: (not (p.parent / "Stubs").is_dir(), str(p).lower()))
        return existing[0]
    raise RuntimeError("makensis.exe not found: run python tools/prepare_build_assets.py first")


def _nsis_dir_for(makensis: Path) -> Path:
    for d in (makensis.parent, makensis.parent.parent):
        if (d / "Stubs").is_dir():
            return d.resolve()
    return makensis.parent.resolve()


def make_installer(app_dir: Path, dst: Path, version: str, makensis_path: Path | None = None) -> Path:
    """Compile per-user NSIS installer into dst using hash-verified makensis."""
    makensis = Path(makensis_path) if makensis_path else find_nsis_makensis()
    nsis_dir = _nsis_dir_for(makensis)
    script = ROOT / "installer" / "yt-dlp-desktop.nsi"
    if not script.is_file():
        raise RuntimeError(f"missing installer script: {script}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    env = dict(os.environ, NSISDIR=str(nsis_dir))
    cmd = [
        str(makensis), "/V2", "/INPUTCHARSET", "UTF8",
        f"/DVERSION={version}", f"/DAPPDIR={app_dir.resolve()}", f"/DOUTFILE={dst.resolve()}",
        f"/DICONPATH={(ROOT / 'assets' / 'app.ico').resolve()}",
        str(script.resolve()),
    ]
    p = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    tail = ((p.stdout or "") + "\n" + (p.stderr or "")).strip().splitlines()[-12:]
    if p.returncode != 0 or not dst.is_file() or dst.stat().st_size < 10 * 1024 * 1024:
        raise RuntimeError(f"NSIS installer build failed (rc={p.returncode}): " + " | ".join(tail))
    log(f"      installer: {dst.name} | {dst.stat().st_size} bytes | sha256: {sha256_of(dst)[:16]}...")
    return dst


def write_sha256sums(out_dir: Path, files: list[Path]) -> Path:
    lines = [f"{sha256_of(p)}  {p.name}" for p in files]
    dst = out_dir / "SHA256SUMS.txt"
    dst.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return dst


def build_release_body(manifest: dict, base: str, setup_built: bool) -> str:
    setup_url = manifest.get("installer_url") or f"{base}/yt-dlp-desktop-setup-win64.exe"
    lines = ["## 下载就用（普通用户看这里）", ""]
    if setup_built:
        lines += [
            f"**推荐 · 一键安装包（无需管理员权限）**：下载 [yt-dlp-desktop-setup-win64.exe]({setup_url})，双击后一路点「下一步」，装完自动打开并在桌面生成图标。",
            "",
        ]
    lines += [
        f"**免安装 · 绿色便携版**：下载 [yt-dlp-desktop-win64.zip]({base}/yt-dlp-desktop-win64.zip)，完整解压后双击文件夹里的 `yt-dlp.exe`。",
        "",
        "- 所有运行组件（yt-dlp / FFmpeg / Deno / Python 运行库）均已内置，不需要自己安装 Python。",
        "- 首次运行若出现蓝色「Windows 已保护你的电脑」，点「更多信息」→「仍要运行」即可（开源个人软件未购买商业代码签名证书，不捆绑任何插件）。",
        "- 想核对文件完整性：下载 `SHA256SUMS.txt`（列出安装包/更新包/全量 zip 各自独立的 SHA-256）；软件内在线更新使用 `version.json` 与 `yt-dlp-desktop-update.zip`。",
        "- 脚本 / Agent 静默安装：`yt-dlp-desktop-setup-win64.exe /S`（默认装到当前用户目录 `%LOCALAPPDATA%\\Programs\\yt-dlp-desktop`，不弹 UAC）。",
        "",
        "---",
        "",
        "## 更新内容",
        "",
    ]
    body_notes = "\n".join(f"- {n}" for n in manifest.get("notes", [])) or f"Release {manifest.get('version')}"
    return "\n".join(lines) + body_notes + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-dir", default=str(ROOT / "pack" / "yt-dlp-desktop"), help="assembled app directory (yt-dlp.exe + _internal + bin)")
    ap.add_argument("--version", default="", help="version like 2.3.0 (default: version.json / app.py)")
    ap.add_argument("--notes", default="", help="release notes text; use '\\n' separated lines or a file path")
    ap.add_argument("--out-dir", default=str(ROOT / "release-assets"))
    ap.add_argument("--build-installer", action="store_true", help="also build per-user setup .exe via hash-verified NSIS")
    ap.add_argument("--publish", action="store_true", help="create GitHub release and upload assets via gh CLI")
    ap.add_argument("--push-manifest", action="store_true", help="after a successful publish, git commit & push version.json to main")
    args = ap.parse_args()

    app_dir = Path(args.app_dir)
    if not (app_dir / "yt-dlp.exe").is_file() or not (app_dir / "_internal").is_dir():
        log(f"[error] invalid --app-dir: {app_dir} (need yt-dlp.exe and _internal/)")
        return 2
    manifest_path = ROOT / "version.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ver_from_code = app_version()
    version = (args.version or manifest.get("version") or ver_from_code or "").strip().lstrip("vV")
    if not version:
        log("[error] version missing")
        return 2
    if version != ver_from_code:
        log(f"[error] version mismatch: release v{version} != app.py APP_VERSION v{ver_from_code}")
        return 2
    if args.notes:
        p = Path(args.notes)
        if p.is_file():
            notes = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        else:
            notes = [ln.strip(" -*•\t") for ln in args.notes.replace("\\n", "\n").splitlines() if ln.strip()]
        manifest["notes"] = notes
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = f"v{version}"
    base = f"https://github.com/{REPO}/releases/download/{tag}"

    upd = out_dir / "yt-dlp-desktop-update.zip"
    full = out_dir / "yt-dlp-desktop-win64.zip"
    setup = out_dir / "yt-dlp-desktop-setup-win64.exe"
    log("[1/5] building update package ...")
    make_update_zip(app_dir, upd, version)
    log("[2/5] building full zip package ...")
    if full.exists():
        full.unlink()
    with zipfile.ZipFile(full, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(app_dir.rglob("*")):
            rel = str(p.relative_to(app_dir)).replace("\\", "/")
            if _skip_rel(rel):
                continue
            if p.is_file():
                z.write(p, "yt-dlp-desktop/" + rel)

    if args.build_installer:
        log("[3/5] building NSIS one-click installer ...")
        make_installer(app_dir, setup, version)
        installer_size = setup.stat().st_size
        installer_sha = sha256_of(setup)
    else:
        log("[3/5] skipped installer (--build-installer not set)")
        installer_size = 0
        installer_sha = ""

    import datetime
    manifest.update({
        "version": version,
        "repo": REPO,
        "update_url": f"{base}/yt-dlp-desktop-update.zip",
        "update_size": upd.stat().st_size,
        "sha256": sha256_of(upd),
        "download_url": f"{base}/yt-dlp-desktop-win64.zip",
        "full_size": full.stat().st_size,
        "installer_url": f"{base}/yt-dlp-desktop-setup-win64.exe",
        "installer_size": installer_size,
        "installer_sha256": installer_sha,
        "published_at": datetime.date.today().isoformat(),
    })
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_out = out_dir / "version.json"
    manifest_out.write_text(manifest_path.read_text(encoding="utf-8"), encoding="utf-8")

    archive_files = [setup, upd, full] if args.build_installer else [upd, full]
    sums_file = write_sha256sums(out_dir, archive_files)
    upload_files = [upd, full] + ([setup] if args.build_installer else []) + [manifest_out, sums_file]

    log(f"      version: {version} | update zip: {manifest['update_size']} bytes | sha256: {manifest['sha256'][:16]}...")
    log(f"      full zip: {manifest['full_size']} bytes | SHA256SUMS: {sums_file.name}")

    if args.push_manifest and not args.publish:
        log("[error] --push-manifest requires --publish (never push a manifest before its release exists)")
        return 2
    if args.publish:
        log("[4/5] creating GitHub release ...")
        notes_txt = build_release_body(manifest, base, args.build_installer)
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
            tf.write(notes_txt)
            notes_file = tf.name
        cmd = [
            "gh", "release", "create", tag, *[str(p) for p in upload_files],
            "--repo", REPO, "--title", f"yt-dlp 桌面版 {tag}", "--notes-file", notes_file,
        ]
        rc = subprocess.run(cmd, cwd=str(ROOT)).returncode
        try:
            os.unlink(notes_file)
        except OSError:
            pass
        if rc != 0:
            log("[error] gh release create failed; manifest was NOT pushed")
            return rc
        log(f"      published: https://github.com/{REPO}/releases/tag/{tag}")
    else:
        log("[4/5] skipped publish (--publish not set)")
    if args.push_manifest:
        log("[5/5] committing version.json to main ...")
        subprocess.run(["git", "add", "version.json"], cwd=str(ROOT), check=True)
        subprocess.run(["git", "commit", "-m", f"release: update manifest for {tag}"], cwd=str(ROOT), check=False)
        subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=str(ROOT), check=True)
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
