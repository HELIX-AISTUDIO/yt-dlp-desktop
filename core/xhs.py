"""Xiaohongshu public notes. Keep resolved media URLs confined to the download process."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

NO_SOURCE = "小红书未返回视频。请在小红书打开原视频，点「分享 → 复制链接」，粘贴完整链接重试。若网页要求登录，请先登录小红书。"


def _host(url):
    try:
        p = urllib.parse.urlsplit(url)
        if p.scheme in ("http", "https") and p.netloc.lower() == p.hostname:
            return p.hostname
    except (TypeError, ValueError):
        pass
    return ""


def is_share(url):
    host = _host(url)
    return host in ("xiaohongshu.com", "www.xiaohongshu.com", "xhslink.com", "www.xhslink.com")


def note_id(url):
    if _host(url) not in ("xiaohongshu.com", "www.xiaohongshu.com"):
        return ""
    match = re.fullmatch(r"/(?:explore|discovery/item|user/profile/[a-f0-9]{24})/([a-f0-9]{24})/?",
                         urllib.parse.urlsplit(url).path, re.I)
    return match[1].lower() if match else ""


def _cdn(value):
    if not isinstance(value, str) or len(value) > 16384 or re.search(r'[\x00-\x20\\]', value):
        return ""
    if not _host(value).endswith(".xhscdn.com"):
        return ""
    return re.sub("^http:", "https:", value, flags=re.I)


def reusable_info(info, original):
    """Rebuild only the direct MP4 formats, never replay arbitrary extractor commands/headers."""
    if not is_share(original) or str(info.get("extractor_key") or info.get("extractor") or "").lower() != "xiaohongshu":
        return None
    key = str(info.get("id") or "")
    if not re.fullmatch("[0-9a-f]{24}", key, re.I) or (note_id(original) and note_id(original) != key.lower()):
        return None
    formats = []
    for f in info.get("formats") or []:
        if not isinstance(f, dict) or f.get("has_drm") or f.get("protocol") not in (None, "http", "https"):
            continue
        uri = _cdn(f.get("url"))
        if not uri or f.get("ext") not in (None, "mp4") or f.get("vcodec") == "none":
            continue
        item = {k: f[k] for k in ("width", "height", "fps", "filesize", "vcodec", "acodec", "tbr", "vbr", "abr",
                                    "quality", "format_id") if f.get(k) is not None}
        item.update(url=uri, protocol="https", ext="mp4",
                    http_headers={"Referer": "https://www.xiaohongshu.com/"})
        formats.append(item)
        if len(formats) >= 32:
            break
    if not formats:
        return None
    data = {"id": key, "title": str(info.get("title") or "小红书 " + key)[:300],
            "extractor": "XiaoHongShu", "extractor_key": "XiaoHongShu", "formats": formats}
    for field in ("uploader", "uploader_id", "description", "duration", "upload_date", "timestamp"):
        if info.get(field) is not None:
            data[field] = info[field][:4096] if isinstance(info[field], str) else info[field]
    if thumb := _cdn(info.get("thumbnail")):
        data["thumbnail"] = thumb
    return data


class _NoteRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if is_share(newurl) and newurl.startswith("https://"):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


class _Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            attrs = dict(attrs)
            self.values[attrs.get("property") or attrs.get("name")] = attrs.get("content", "")


def read_note(page, key):
    """Use only the requested note and the public video data present in its own page."""
    meta = _Meta()
    meta.feed(page)
    values = meta.values
    canonical = note_id(values.get("og:url"))
    if canonical and canonical != key:
        return None, "unavailable"
    note = {}
    initial = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", page, re.S)
    if initial:
        try:
            raw = re.sub(r"(?<=[\[:,])\s*undefined(?=\s*[,}\]])", "null", initial[1])
            state = json.loads(raw)
            entries = state.get("note", {}).get("noteDetailMap", {})
            for map_id, entry in entries.items():
                candidate = entry.get("note") if isinstance(entry, dict) else None
                if isinstance(candidate, dict) and (candidate.get("noteId") or map_id) == key:
                    note = candidate
                    break
            if entries and not note:
                return None, "unavailable"
        except (ValueError, AttributeError, RecursionError):
            pass
    if note.get("type") == "normal" and not note.get("video") and note.get("imageList"):
        return None, "image"
    video = note.get("video") or {}
    if not isinstance(video, dict) or video.get("drm") or video.get("hasDrm"):
        return None, "unavailable"
    formats = []
    seen = set()

    def add(url, f):
        uri = _cdn(url)
        if not uri or uri in seen or len(formats) >= 32:
            return
        seen.add(uri)
        fmt = {"url": uri, "ext": "mp4", "format_id": "xhs-" + str(len(formats))}
        for name in ("width", "height", "fps"):
            if isinstance(f.get(name), (int, float)) and f[name] > 0:
                fmt[name] = int(f[name])
        if isinstance(f.get("size"), int) and f["size"] > 0:
            fmt["filesize"] = f["size"]
        if fmt.get("height"):
            fmt["vcodec"] = str(f.get("videoCodec") or "unknown")
        formats.append(fmt)

    media = video.get("media") or {}
    streams = media.get("stream") if isinstance(media, dict) else None
    for group in streams.values() if isinstance(streams, dict) else ():
        for f in group if isinstance(group, list) else [group]:
            if isinstance(f, dict):
                if f.get("drm") or f.get("hasDrm"):
                    return None, "unavailable"
                add(f.get("masterUrl") or f.get("url"), f)
                if isinstance(f.get("backupUrls"), list):
                    for alternate in f["backupUrls"]:
                        add(alternate, f)
    if not formats:
        for name in ("og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"):
            add(values.get(name), {})
    if not formats:
        return None, "unavailable"
    author = note.get("user") or {}
    return {"id": key, "extractor_key": "XiaoHongShu", "formats": formats,
            "title": note.get("title") or values.get("og:title") or str(note.get("desc") or "")[:64] or "小红书 " + key,
            "uploader": author.get("nickname", "") if isinstance(author, dict) else "",
            "thumbnail": _cdn(values.get("og:image"))}, ""


def public_fallback(url, proxy):
    if not is_share(url):
        return None, ""
    # No browser credentials are sent by this independent metadata check.
    handler = urllib.request.ProxyHandler({scheme: proxy for scheme in ("http", "https")} if proxy else {})
    try:
        request = urllib.request.Request(re.sub("^http:", "https:", url, flags=re.I),
                                         headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"})
        with urllib.request.build_opener(handler, _NoteRedirect()).open(request, timeout=7) as response:
            final = response.geturl()
            if is_share(final) and urllib.parse.urlsplit(final).path.rstrip("/") == "/login":
                return None, "login"
            key = note_id(final)
            if not key or (note_id(url) and key != note_id(url)):
                return None, "unavailable"
            return read_note(response.read(4 * 1024 * 1024).decode("utf-8", "replace"), key)
    except (OSError, ValueError, TypeError, RecursionError):
        return None, ""
