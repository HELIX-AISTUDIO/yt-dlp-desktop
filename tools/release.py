# -*- coding: utf-8 -*-
"""Build release packages for yt-dlp desktop and publish them to GitHub Releases.

Usage (local):
    python tools/release.py --app-dir pack/yt-dlp-desktop --version 2.3.0 --build-installer
    python tools/release.py --app-dir pack/yt-dlp-desktop --version 2.3.0 --build-installer --publish [--push-manifest]
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "HELIX-AISTUDIO/yt-dlp-desktop"
VERSION_RE = re.compile(r"^v?(\d+\.\d+\.\d+(?:\.\d+)?)$")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
DEFAULT_INSTALLER_MIN_SIZE = 10 * 1024 * 1024


def log(*a):
    print(*a, flush=True)


def normalize_version(raw: str) -> str:
    """Validate and normalize a release version string (strictly X.Y.Z[.W] with optional single leading 'v')."""
    m = VERSION_RE.fullmatch((raw or "").strip())
    return m.group(1) if m else ""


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


def _zip_info(arcname: str, compress_type: int = zipfile.ZIP_DEFLATED, compresslevel: int | None = None) -> zipfile.ZipInfo:
    zi = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
    zi.compress_type = compress_type
    zi.external_attr = 0o644 << 16
    if compresslevel is not None:
        zi._compresslevel = compresslevel
    return zi


def _zip_write_file(z: zipfile.ZipFile, src: Path, arcname: str) -> None:
    zi = _zip_info(arcname, zipfile.ZIP_DEFLATED, z.compresslevel)
    with z.open(zi, "w") as dst_f, open(src, "rb") as src_f:
        shutil.copyfileobj(src_f, dst_f, length=1024 * 1024)


def _zip_write_bytes(z: zipfile.ZipFile, arcname: str, data: bytes) -> None:
    zi = _zip_info(arcname, zipfile.ZIP_DEFLATED, z.compresslevel)
    z.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=z.compresslevel)


def make_update_zip(app_dir: Path, dst: Path, version: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        _zip_write_file(z, app_dir / "yt-dlp.exe", "yt-dlp.exe")
        entries = sorted(
            (p for p in (app_dir / "_internal").rglob("*") if p.is_file()),
            key=lambda p: str(p.relative_to(app_dir)).replace("\\", "/"),
        )
        for p in entries:
            rel = str(p.relative_to(app_dir)).replace("\\", "/")
            if rel.lower().startswith("_internal/bin/"):
                continue  # core binaries stay in place; updates only replace the app itself
            if _skip_rel(rel):
                continue
            _zip_write_file(z, p, rel)
        # the client verifies this file against the manifest version before applying
        _zip_write_bytes(z, "version.txt", version.encode("utf-8"))


def make_full_zip(app_dir: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        entries = sorted(
            (p for p in app_dir.rglob("*") if p.is_file()),
            key=lambda p: str(p.relative_to(app_dir)).replace("\\", "/"),
        )
        for p in entries:
            rel = str(p.relative_to(app_dir)).replace("\\", "/")
            if _skip_rel(rel):
                continue
            _zip_write_file(z, p, "yt-dlp-desktop/" + rel)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _strict_nsis_enabled(strict: bool | None) -> bool:
    if strict is not None:
        return bool(strict)
    if os.environ.get("RELEASE_STRICT_NSIS", "").strip().lower() in ("1", "true", "yes"):
        return True
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true":
        return True
    return False


def find_nsis_makensis(search_root: Path | None = None, *, strict: bool | None = None) -> Path:
    """Find makensis.exe from hash-verified build_assets first; warn or forbid unverified system fallback."""
    root = Path(search_root) if search_root else (ROOT / "build_assets" / "nsis")
    locked: list[Path] = []
    if root.is_dir():
        locked = [Path(p).resolve() for p in sorted(root.rglob("makensis.exe")) if p.is_file()]
    if locked:
        locked.sort(key=lambda p: (not (p.parent / "Stubs").is_dir(), str(p).lower()))
        return locked[0]

    if _strict_nsis_enabled(strict):
        raise RuntimeError(
            f"locked makensis.exe not found under {root} (strict mode forbids unverified system NSIS fallback); "
            "run python tools/prepare_build_assets.py first"
        )

    sys_candidates: list[Path] = []
    sys_makensis = shutil.which("makensis.exe") or shutil.which("makensis")
    if sys_makensis:
        sys_candidates.append(Path(sys_makensis))
    for pf in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if pf:
            sys_candidates.append(Path(pf) / "NSIS" / "makensis.exe")
            sys_candidates.append(Path(pf) / "NSIS" / "Bin" / "makensis.exe")
    existing = [Path(p).resolve() for p in sys_candidates if p and Path(p).is_file()]
    if existing:
        existing.sort(key=lambda p: (not (p.parent / "Stubs").is_dir(), str(p).lower()))
        chosen = existing[0]
        log(
            f"[WARN] build_assets/nsis 未找到经哈希校验的 makensis.exe，正在回退使用未锁定的系统 NSIS：{chosen} "
            "(建议先运行 python tools/prepare_build_assets.py，或在 CI 中启用 strict=True / RELEASE_STRICT_NSIS=1)"
        )
        return chosen
    raise RuntimeError("makensis.exe not found: run python tools/prepare_build_assets.py first")


def _nsis_dir_for(makensis: Path) -> Path:
    for d in (makensis.parent, makensis.parent.parent):
        if (d / "Stubs").is_dir():
            return d.resolve()
    return makensis.parent.resolve()


def make_installer(
    app_dir: Path,
    dst: Path,
    version: str,
    makensis_path: Path | None = None,
    min_size: int = DEFAULT_INSTALLER_MIN_SIZE,
) -> Path:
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
    required_min = max(1, int(min_size))
    if p.returncode != 0 or not dst.is_file() or dst.stat().st_size < required_min:
        actual = dst.stat().st_size if dst.is_file() else 0
        raise RuntimeError(
            f"NSIS installer build failed (rc={p.returncode}, size={actual}, min_size={required_min}): "
            + " | ".join(tail)
        )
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
        "- 脚本 / Agent 静默安装：`yt-dlp-desktop-setup-win64.exe /S`（默认装到当前用户目录 `%LOCALAPPDATA%\\Programs\\yt-dlp-desktop`，不弹 UAC）；自定义目录示例：`yt-dlp-desktop-setup-win64.exe /S /D=D:\\Tools\\yt-dlp-desktop`（`/D=` 必须放在命令最后，且路径两端不要加引号）。",
        "",
        "---",
        "",
        "## 更新内容",
        "",
    ]
    body_notes = "\n".join(f"- {n}" for n in manifest.get("notes", [])) or f"Release {manifest.get('version')}"
    return "\n".join(lines) + body_notes + "\n"


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _git_err_summary(proc: subprocess.CompletedProcess) -> str:
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return " | ".join(out.splitlines()[-6:]) if out else f"rc={proc.returncode}"


def push_manifest_to_main(manifest_text: str, tag: str, out_manifest_path: Path) -> int:
    """Safely commit & fast-forward push version.json onto latest origin/main (never force push)."""
    log("[5/5] syncing and pushing version.json to origin/main ...")
    # 显式 refspec 确保 CI 单分支/浅克隆（如 --single-branch --branch v*）也能可靠创建 refs/remotes/origin/main
    fetch = _run_git(["fetch", "origin", "+refs/heads/main:refs/remotes/origin/main"], ROOT)
    if fetch.returncode != 0:
        log(
            f"[error] Release {tag} 已发布成功，但 git fetch origin main 失败：{_git_err_summary(fetch)}。"
            f"请勿重复执行 --publish，请手动基于最新 origin/main 提交 {out_manifest_path}。"
        )
        return fetch.returncode or 1

    rev = _run_git(["rev-parse", "--verify", "origin/main"], ROOT)
    origin_sha = (rev.stdout or "").strip().lower() if rev.returncode == 0 else ""

    if SHA1_RE.fullmatch(origin_sha):
        # 真实 git 仓库：通过独立临时 worktree 基于最新 origin/main 提交并快进推送，
        # 仅在远端 push 成功后才同步写回 ROOT/version.json，推送失败绝不脏写主工作区。
        tmp_base = Path(tempfile.mkdtemp(prefix="ytdlp-manifest-wt-"))
        wt_dir = tmp_base / "main"
        wt_added = False
        try:
            add_wt = _run_git(["worktree", "add", "--detach", str(wt_dir), "origin/main"], ROOT)
            if add_wt.returncode != 0:
                log(
                    f"[error] Release {tag} 已发布成功，但创建 origin/main 临时 worktree 失败：{_git_err_summary(add_wt)}。"
                    f"请勿重复执行 --publish，请手动提交 {out_manifest_path}。"
                )
                return add_wt.returncode or 1
            wt_added = True

            (wt_dir / "version.json").write_text(manifest_text, encoding="utf-8")

            add_p = _run_git(["add", "version.json"], wt_dir)
            if add_p.returncode != 0:
                log(f"[error] git add version.json 失败：{_git_err_summary(add_p)}")
                return add_p.returncode or 1

            st = _run_git(["status", "--porcelain", "--", "version.json"], wt_dir)
            if st.returncode == 0 and not (st.stdout or "").strip():
                log("      origin/main version.json already up to date; skipped commit & push")
                (ROOT / "version.json").write_text(manifest_text, encoding="utf-8")
                return 0

            commit_p = _run_git(["commit", "-m", f"release: update manifest for {tag}"], wt_dir)
            if commit_p.returncode != 0:
                log(
                    f"[error] Release {tag} 已发布成功，但 git commit version.json 失败：{_git_err_summary(commit_p)}。"
                    f"请勿重复执行 --publish，请手动提交 {out_manifest_path}。"
                )
                return commit_p.returncode or 1

            push_p = _run_git(["push", "origin", "HEAD:main"], wt_dir)
            if push_p.returncode != 0:
                log(
                    f"[error] Release {tag} 已发布成功，但推送 version.json 到 origin/main 失败（严禁 force push）："
                    f"{_git_err_summary(push_p)}。请勿重复执行 --publish，请手动拉取 origin/main 后提交 {out_manifest_path}。"
                )
                return push_p.returncode or 1
            (ROOT / "version.json").write_text(manifest_text, encoding="utf-8")
            return 0
        finally:
            if wt_added:
                _run_git(["worktree", "remove", "--force", str(wt_dir)], ROOT)
            shutil.rmtree(tmp_base, ignore_errors=True)

    # 非真实 remote 跟踪环境（如离线/mock 单测）：走标准快进提交推送；若失败则回滚 ROOT/version.json 不留脏写
    root_manifest = ROOT / "version.json"
    prev_root_text = root_manifest.read_text(encoding="utf-8") if root_manifest.is_file() else None
    root_manifest.write_text(manifest_text, encoding="utf-8")
    add_p = _run_git(["add", "version.json"], ROOT)
    if add_p.returncode != 0:
        if prev_root_text is not None:
            root_manifest.write_text(prev_root_text, encoding="utf-8")
        log(f"[error] git add version.json 失败：{_git_err_summary(add_p)}")
        return add_p.returncode or 1
    commit_p = _run_git(["commit", "-m", f"release: update manifest for {tag}"], ROOT)
    if commit_p.returncode != 0:
        combined = ((commit_p.stdout or "") + "\n" + (commit_p.stderr or "")).lower()
        if "nothing to commit" not in combined:
            if prev_root_text is not None:
                root_manifest.write_text(prev_root_text, encoding="utf-8")
            log(f"[error] git commit version.json 失败：{_git_err_summary(commit_p)}")
            return commit_p.returncode or 1
    push_p = _run_git(["push", "origin", "HEAD:main"], ROOT)
    if push_p.returncode != 0:
        if prev_root_text is not None:
            root_manifest.write_text(prev_root_text, encoding="utf-8")
        log(
            f"[error] Release {tag} 已发布成功，但 git push origin HEAD:main 失败（严禁 force push）："
            f"{_git_err_summary(push_p)}。请勿重复执行 --publish。"
        )
        return push_p.returncode or 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-dir", default=str(ROOT / "pack" / "yt-dlp-desktop"), help="assembled app directory (yt-dlp.exe + _internal + bin)")
    ap.add_argument("--version", default="", help="version like 2.3.0 (default: version.json / app.py)")
    ap.add_argument("--notes", default="", help="release notes text; use '\\n' separated lines or a file path")
    ap.add_argument("--out-dir", default=str(ROOT / "release-assets"))
    ap.add_argument("--build-installer", action="store_true", help="also build per-user setup .exe via hash-verified NSIS")
    ap.add_argument("--write-root-manifest", action="store_true", help="explicitly write generated manifest back to ROOT/version.json")
    ap.add_argument("--publish", action="store_true", help="create GitHub release and upload assets via gh CLI")
    ap.add_argument("--push-manifest", action="store_true", help="after a successful publish, git commit & push version.json to main")
    args = ap.parse_args()

    if args.push_manifest and not args.publish:
        log("[error] --push-manifest requires --publish (never push a manifest before its release exists)")
        return 2
    if args.push_manifest and not args.build_installer:
        log("[error] --push-manifest requires --build-installer (refusing to publish manifest without matching installer_sha256)")
        return 2

    app_dir = Path(args.app_dir)
    if not (app_dir / "yt-dlp.exe").is_file() or not (app_dir / "_internal").is_dir():
        log(f"[error] invalid --app-dir: {app_dir} (need yt-dlp.exe and _internal/)")
        return 2
    manifest_path = ROOT / "version.json"
    orig_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest = dict(orig_manifest)
    ver_from_code = app_version()
    raw_version = args.version or str(manifest.get("version") or "") or ver_from_code
    version = normalize_version(raw_version)
    if not version:
        log(f"[error] invalid version format: {raw_version!r} (expected X.Y.Z or vX.Y.Z)")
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
    make_full_zip(app_dir, full)

    manifest.update({
        "version": version,
        "repo": REPO,
        "update_url": f"{base}/yt-dlp-desktop-update.zip",
        "update_size": upd.stat().st_size,
        "sha256": sha256_of(upd),
        "download_url": f"{base}/yt-dlp-desktop-win64.zip",
        "full_size": full.stat().st_size,
        "published_at": datetime.date.today().isoformat(),
    })

    if args.build_installer:
        log("[3/5] building NSIS one-click installer ...")
        make_installer(app_dir, setup, version)
        manifest.update({
            "installer_url": f"{base}/yt-dlp-desktop-setup-win64.exe",
            "installer_size": setup.stat().st_size,
            "installer_sha256": sha256_of(setup),
        })
    else:
        log("[3/5] skipped installer (--build-installer not set; preserving existing installer fields)")
        for key in ("installer_url", "installer_size", "installer_sha256"):
            if key in orig_manifest:
                manifest[key] = orig_manifest[key]

    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    manifest_out = out_dir / "version.json"
    manifest_out.write_text(manifest_text, encoding="utf-8")
    if args.write_root_manifest:
        manifest_path.write_text(manifest_text, encoding="utf-8")

    archive_files = [setup, upd, full] if args.build_installer else [upd, full]
    sums_file = write_sha256sums(out_dir, archive_files)
    upload_files = [upd, full] + ([setup] if args.build_installer else []) + [manifest_out, sums_file]

    log(f"      version: {version} | update zip: {manifest['update_size']} bytes | sha256: {manifest['sha256'][:16]}...")
    log(f"      full zip: {manifest['full_size']} bytes | SHA256SUMS: {sums_file.name}")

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
            log("[error] gh release create failed; manifest was NOT written to root or pushed")
            return rc
        log(f"      published: https://github.com/{REPO}/releases/tag/{tag}")
    else:
        log("[4/5] skipped publish (--publish not set)")

    if args.push_manifest:
        push_rc = push_manifest_to_main(manifest_text, tag, manifest_out)
        if push_rc != 0:
            return push_rc
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
