# -*- coding: utf-8 -*-
"""Release gate: APP_VERSION == version.json.version == release tag (if provided)."""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    app_src = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', app_src)
    app_ver = m.group(1) if m else ""
    manifest = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
    man_ver = str(manifest.get("version") or "")
    tag = (os.environ.get("RELEASE_VERSION") or "").strip().lstrip("vV")
    errs = []
    if not app_ver:
        errs.append("APP_VERSION not found in app.py")
    if app_ver != man_ver:
        errs.append(f"APP_VERSION ({app_ver}) != version.json ({man_ver})")
    if tag and tag != app_ver:
        errs.append(f"release version ({tag}) != APP_VERSION ({app_ver})")
    if errs:
        print("VERSION CHECK FAILED: " + "; ".join(errs))
        return 1
    print(f"version check ok: v{app_ver}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
