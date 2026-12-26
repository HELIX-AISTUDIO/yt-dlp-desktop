"""Validation shared by parsing, queue admission and file naming."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path


def canonical_sections(sections):
    """Use the same timestamps for identity and disk names, including fractional seconds."""
    def stamp(part):
        clock, _, fraction = part.strip().partition(".")
        total = 0
        for value in clock.split(":"):
            total = total * 60 + int(value)
        return _clock(total * 1000 + int(fraction.ljust(3, "0")))
    if not sections:
        return ""
    return "-".join(stamp(part) for part in sections.split("-"))


OUTPUT_OPTIONS = ("output_dir", "filename_template", "audio_format", "embed_thumbnail", "sub_langs", "embed_subs")


def job_settings(job, current):
    # Only output choices are frozen. Network settings and login state must remain current.
    saved = job.get("output_options")
    if not isinstance(saved, dict):
        return current
    return {**current, **{key: saved[key] for key in OUTPUT_OPTIONS if key in saved}}


def playlist_items(text):
    """Match displayed episode numbers. Bound a single request, not the playlist itself."""
    if not text:
        return []
    raw = re.sub(r"\s*-\s*", "-", str(text).strip())
    if len(raw) > 2000:
        raise ValueError("序号列表太长，请分批选择。")
    indices = set()
    for part in re.split(r"[,，\s]+", raw):
        m = re.fullmatch(r"([0-9]{1,7})(?:-([0-9]{1,7}))?", part)
        if not m:
            raise ValueError("请填写集数，例如 101-120,125。")
        a, b = sorted((int(m[1]), int(m[2] or m[1])))
        if a < 1 or b - a >= 200:
            raise ValueError("从第 1 集开始，每次最多选择 200 集。")
        indices.update(range(a, b + 1))
        if len(indices) > 200:
            raise ValueError("每次最多选择 200 集，请分批选择。")
    return sorted(indices)


def _clock(ms):
    secs, rem = divmod(ms, 1000)
    minutes, sec = divmod(secs, 60)
    h, minute = divmod(minutes, 60)
    return f"{h:02}:{minute:02}:{sec:02}" + (f".{rem:03}" if rem else "")


def chapters(info):
    rows = info.get("chapters") or []
    if not isinstance(rows, list):
        return []
    result = []
    for n, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        try:
            end = row.get("end_time")
            if end is None:
                end = rows[n + 1].get("start_time") if n + 1 < len(rows) else info.get("duration")
            a, b = (round(float(x) * 1000) for x in (row.get("start_time"), end))
            if not 0 <= a < b < 360_000_000:
                continue
        except (ValueError, TypeError, AttributeError, OverflowError):
            continue
        result.append({"title": str(row.get("title") or f"第 {n + 1} 章")[:120],
                       "index": n + 1, "sections": _clock(a) + "-" + _clock(b)})
    return result


def schedule_time(value):
    timestamp = float(value or 0)
    if not math.isfinite(timestamp) or not 0 <= timestamp <= 4_102_444_800:
        raise ValueError("预约时间无效")
    return int(timestamp)


def download_key(job, settings):
    settings = job_settings(job, settings)
    extractor = str(job.get("extractor") or "").lower()
    # Generic IDs can be identical on unrelated hosts, e.g. "index" or "video".
    media_id = job.get("media_id") if extractor and extractor != "generic" else None
    mode = job.get("mode") or "video"
    sources = [extractor, media_id] if media_id else [job["url"]]
    variant = [mode, canonical_sections(job.get("sections")), os.path.normcase(settings.get("output_dir") or "")]
    if mode == "video":
        variant += [job.get("selector") or "bv*+ba/b", bool(job.get("editing")),
                    job.get("channel_codec") or "", bool(job.get("subtitles"))]
        if job.get("subtitles"):
            variant += [settings.get("sub_langs"), settings.get("embed_subs")]
    elif mode == "audio":
        variant += [settings.get("audio_format", "mp3"), settings.get("embed_thumbnail", True)]
    elif mode == "subs":
        variant.append(settings.get("sub_langs"))
    return hashlib.sha256(json.dumps([sources, variant], ensure_ascii=False).encode()).hexdigest()


class CompletedFiles:
    """Small local index independent of the limited visible job history. No URLs or credentials."""
    def __init__(self, path):
        self.path = path
        self.rows = {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.rows = dict(list(data.items())[-3000:])
        except (OSError, ValueError):
            pass

    def lookup(self, key, folder):
        try:
            name, size = self.rows[key]
            if Path(name).name != name or not size:
                return ""
            path = Path(folder) / name
            if path.is_file() and path.stat().st_size == size:
                return str(path)
        except (KeyError, TypeError, OSError, ValueError):
            pass
        return ""

    def remember(self, key, filename, folder):
        p = Path(filename)
        if not p.is_file() or p.resolve().parent != Path(folder).resolve() or not p.stat().st_size:
            return
        self.rows.pop(key, None)
        self.rows[key] = [p.name, p.stat().st_size]
        if len(self.rows) > 3000:
            self.rows.pop(next(iter(self.rows)))
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.rows, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
