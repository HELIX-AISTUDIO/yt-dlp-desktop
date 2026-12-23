# -*- coding: utf-8 -*-
"""Release gate: APP_VERSION == version.json.version == release tag (if provided)."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_RE = re.compile(r"^v?(\d+\.\d+\.\d+(?:\.\d+)?)$")
PURE_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")


def check_release(root: Path = ROOT, release_version: str | None = None) -> tuple[bool, str]:
    app_src = (root / "app.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', app_src)
    app_ver = m.group(1).strip() if m else ""
    manifest = json.loads((root / "version.json").read_text(encoding="utf-8"))
    man_ver = str(manifest.get("version") or "").strip()

    raw_tag = (os.environ.get("RELEASE_VERSION") if release_version is None else release_version) or ""
    raw_tag = raw_tag.strip()

    errs: list[str] = []
    if not app_ver:
        errs.append("APP_VERSION not found in app.py")
    elif not PURE_VERSION_RE.fullmatch(app_ver):
        errs.append(f"invalid APP_VERSION format ({app_ver})")

    if not man_ver or not PURE_VERSION_RE.fullmatch(man_ver):
        errs.append(f"invalid version.json version ({man_ver})")
    elif app_ver and app_ver != man_ver:
        errs.append(f"APP_VERSION ({app_ver}) != version.json ({man_ver})")

    if raw_tag:
        tm = VERSION_RE.fullmatch(raw_tag)
        if not tm:
            errs.append(f"invalid RELEASE_VERSION format ({raw_tag})")
        else:
            tag_ver = tm.group(1)
            if app_ver and tag_ver != app_ver:
                errs.append(f"release version ({tag_ver}) != APP_VERSION ({app_ver})")

    if errs:
        return False, "VERSION CHECK FAILED: " + "; ".join(errs)
    return True, f"version check ok: v{app_ver}"


def main() -> int:
    ok, msg = check_release()
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
