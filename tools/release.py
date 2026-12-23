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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-dir", default=str(ROOT / "pack" / "yt-dlp-desktop"), help="assembled app directory (yt-dlp.exe + _internal + bin)")
    ap.add_argument("--version", default="", help="version like 2.3.0 (default: version.json / app.py)")
    ap.add_argument("--notes", default="", help="release notes text; use '\\n' separated lines or a file path")
    ap.add_argument("--out-dir", default=str(ROOT / "release-assets"))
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
    log("[1/4] building update package ...")
    make_update_zip(app_dir, upd, version)
    log("[2/4] building full package ...")
    if full.exists():
        full.unlink()
    with zipfile.ZipFile(full, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(app_dir.rglob("*")):
            rel = str(p.relative_to(app_dir)).replace("\\", "/")
            if _skip_rel(rel):
                continue
            if p.is_file():
                z.write(p, "yt-dlp-desktop/" + rel)

    import datetime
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
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "version.json").write_text(manifest_path.read_text(encoding="utf-8"), encoding="utf-8")
    log(f"      version: {version} | update zip: {manifest['update_size']} bytes | sha256: {manifest['sha256'][:16]}...")
    log(f"      full zip: {manifest['full_size']} bytes")

    if args.push_manifest and not args.publish:
        log("[error] --push-manifest requires --publish (never push a manifest before its release exists)")
        return 2
    if args.publish:
        log("[3/4] creating GitHub release ...")
        notes_txt = "\n".join(f"- {n}" for n in manifest.get("notes", [])) or f"Release {tag}"
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
            tf.write(notes_txt + "\n")
            notes_file = tf.name
        cmd = [
            "gh", "release", "create", tag, str(upd), str(full), str(out_dir / "version.json"),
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
        log("[3/4] skipped publish (--publish not set)")
    if args.push_manifest:
        log("[4/4] committing version.json to main ...")
        subprocess.run(["git", "add", "version.json"], cwd=str(ROOT), check=True)
        subprocess.run(["git", "commit", "-m", f"release: update manifest for {tag}"], cwd=str(ROOT), check=False)
        subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=str(ROOT), check=True)
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
