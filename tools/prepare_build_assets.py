# -*- coding: utf-8 -*-
"""Download and verify pinned build assets declared in tools/build_assets.lock.json.

CI release builds must not pull moving "latest" binaries without integrity checks.
Fill the lock file with immutable HTTPS URLs and SHA-256 digests before releasing.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "tools" / "build_assets.lock.json"
OUT_DIR = ROOT / "build_assets"
REQUIRED = ("yt-dlp.exe", "deno.zip", "ffmpeg.zip", "nsis.zip")
OPTIONAL = ("aria2.zip",)
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def load_lock(path: Path = LOCK_PATH):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("lock file must be a JSON object")
    errors = []
    for name in REQUIRED + tuple(n for n in OPTIONAL if n in data):
        item = data.get(name)
        if not isinstance(item, dict):
            errors.append(f"missing {name}")
            continue
        url = str(item.get("url") or "").strip()
        sha = str(item.get("sha256") or "").strip().lower()
        if not url.startswith("https://") or "<" in url or "latest" in url.lower():
            errors.append(f"{name}: url must be a pinned https URL")
        if not SHA_RE.fullmatch(sha):
            errors.append(f"{name}: sha256 must be 64 lowercase hex chars")
    if errors:
        raise ValueError("; ".join(errors))
    return data


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _curl_exe():
    cands = [
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe",
        Path(shutil.which("curl") or ""),
    ]
    for c in cands:
        try:
            if str(c) and c.is_file():
                return str(c)
        except OSError:
            pass
    return ""


def download_verified(url: str, dest: Path, sha256: str, timeout=240):
    if not url.startswith("https://"):
        raise ValueError("only https URLs are allowed")
    want = sha256.lower()
    if not SHA_RE.fullmatch(want):
        raise ValueError("invalid expected sha256")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        try:
            if _sha256_file(dest) == want:
                return dest
        except OSError:
            pass
    last_err = None
    for attempt in range(3):
        try:
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            curl = _curl_exe()
            if curl:
                p = subprocess.run(
                    [curl, "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                     "--retry", "2", "--connect-timeout", "15", "--max-time", str(timeout),
                     "-A", "yt-dlp-desktop-build/1.0", "-o", str(dest), url],
                    capture_output=True, timeout=timeout + 30,
                )
                if p.returncode != 0:
                    raise RuntimeError(f"curl 退出码 {p.returncode}")
            else:
                req = urllib.request.Request(url, headers={"User-Agent": "yt-dlp-desktop-build/1.0"})
                with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
                    shutil.copyfileobj(r, f, length=1024 * 1024)
            got = _sha256_file(dest)
            if got != want:
                raise ValueError(f"sha256 mismatch for {dest.name}: got {got}, want {want}")
            return dest
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(1.0)
    try:
        dest.unlink(missing_ok=True)
    except OSError:
        pass
    raise ValueError(f"download failed for {dest.name}: {last_err}")


def _safe_extract(zip_path: Path, dest: Path):
    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                raise ValueError("absolute path in archive")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if any(p == ".." for p in parts):
                raise ValueError("path traversal in archive")
            if not parts:
                continue
            target = dest.joinpath(*parts).resolve()
            if target != dest and dest not in target.parents:
                raise ValueError("archive path escapes destination")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, length=1024 * 1024)


def find_makensis(search_root: Path):
    """Locate makensis.exe whose NSISDIR (with Stubs/Contrib) sits beside it, not inside Bin/."""
    root = Path(search_root)
    if not root.is_dir():
        return None
    candidates = sorted(root.rglob("makensis.exe"))
    for p in candidates:
        d = p.parent
        if (d / "Stubs").is_dir() and (d / "Contrib" / "Language files").is_dir():
            return p
    for p in candidates:
        d = p.parent.parent if p.parent.name.lower() == "bin" else p.parent
        if (d / "Stubs").is_dir():
            return p
    return candidates[0] if candidates else None


def prepare(out_dir: Path = OUT_DIR, lock_path: Path = LOCK_PATH):
    lock = load_lock(lock_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = list(REQUIRED) + [n for n in OPTIONAL if n in lock]
    for name in names:
        item = lock[name]
        dest = out_dir / name
        download_verified(item["url"], dest, item["sha256"])
    stale_subs = ["deno", "ffmpeg", "nsis"] + (["aria2"] if "aria2.zip" in lock else [])
    for sub in stale_subs:
        sub_dir = out_dir / sub
        if sub_dir.exists():
            shutil.rmtree(sub_dir)
    _safe_extract(out_dir / "deno.zip", out_dir / "deno")
    _safe_extract(out_dir / "ffmpeg.zip", out_dir / "ffmpeg")
    _safe_extract(out_dir / "nsis.zip", out_dir / "nsis")
    deno_exe = next((out_dir / "deno").rglob("deno.exe"), None)
    ff = next((out_dir / "ffmpeg").rglob("ffmpeg.exe"), None)
    fp = next((out_dir / "ffmpeg").rglob("ffprobe.exe"), None)
    if not deno_exe or not ff or not fp:
        raise RuntimeError("archive contents incomplete (need deno.exe / ffmpeg.exe / ffprobe.exe)")
    aria_exe = None
    if "aria2.zip" in lock:
        _safe_extract(out_dir / "aria2.zip", out_dir / "aria2")
        aria_exe = next((out_dir / "aria2").rglob("aria2c.exe"), None)
        if not aria_exe:
            raise RuntimeError("aria2 archive incomplete (need aria2c.exe)")
    makensis = find_makensis(out_dir / "nsis")
    nsis_root = (
        makensis.parent.parent
        if makensis and makensis.parent.name.lower() == "bin" and (makensis.parent.parent / "Contrib").is_dir()
        else (makensis.parent if makensis else None)
    )
    if not makensis or not nsis_root or not (nsis_root / "Contrib" / "Language files" / "SimpChinese.nlf").is_file():
        raise RuntimeError("NSIS archive incomplete (need makensis.exe and SimpChinese.nlf)")
    shutil.copy2(deno_exe, out_dir / "deno.exe")
    shutil.copy2(ff, out_dir / "ffmpeg.exe")
    shutil.copy2(fp, out_dir / "ffprobe.exe")
    if aria_exe:
        shutil.copy2(aria_exe, out_dir / "aria2c.exe")
    return out_dir


def main() -> int:
    try:
        prepare()
    except Exception as e:  # noqa: BLE001
        print(f"[error] build assets: {e}", file=sys.stderr)
        print("Fill tools/build_assets.lock.json with pinned https URLs and SHA-256 digests.", file=sys.stderr)
        return 1
    print("build assets verified and prepared")
    return 0


if __name__ == "__main__":
    sys.exit(main())
