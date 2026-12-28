"""Read the public Douyin share page when the desktop extractor needs a fresh session."""
from __future__ import annotations

import http.client
import json
import re
import urllib.parse
import urllib.request

SHARE_ROOT = "https://www.iesdouyin.com/"
MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/17.6 Mobile/15E148 Safari/604.1")
FRESH = re.compile(r"(?im)^ERROR:\s*\[Douyin\]\s+([0-9]{15,21}):\s*Fresh cookies\b")
GUIDE = "抖音需要新的访问会话。请在原视频点「分享 → 复制链接」后重试。仍无法解析时，在「平台账号」里选择抖音，完成登录后再试。"


def _parts(url):
    if not isinstance(url, str) or len(url) > 16384 or re.search(r"[\x00-\x20\\]", url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.hostname and parts.netloc.lower() == parts.hostname and parts.scheme in ("https", "http"):
            return parts
    except ValueError:
        pass
    return None


def video_id(url):
    p = _parts(url)
    if not p or p.hostname not in ("www.douyin.com", "douyin.com", "www.iesdouyin.com", "iesdouyin.com"):
        return ""
    match = re.fullmatch(r"/(?:share/)?video/([0-9]{15,21})/?", p.path)
    return match[1] if match else ""


def fallback_id(url, error):
    """Only consider an ID extracted from this supported video URL or official short link."""
    m = FRESH.search(error or "")
    if not m:
        return ""
    p = _parts(url)
    if p and p.hostname == "v.douyin.com" and re.fullmatch(r"/[A-Za-z0-9_-]{3,80}/?", p.path):
        return m[1]
    return m[1] if video_id(url) == m[1] else ""


def _media(url):
    p = _parts(url)
    return bool(p and p.scheme == "https" and (
        p.hostname.endswith(".douyinvod.com") or
        (p.hostname == "aweme.snssdk.com" and p.path in ("/aweme/v1/playwm/", "/aweme/v1/play/"))))


class _Redirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _media(req.full_url):
            if not _media(newurl):
                return None
        elif not (newurl.startswith("https://") and video_id(req.full_url)
                  and video_id(newurl) == video_id(req.full_url)):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _urls(field):
    urls = field.get("url_list") if isinstance(field, dict) else None
    return urls if isinstance(urls, list) else []


def _item(page, key):
    marker = re.search(r"window\._ROUTER_DATA\s*=\s*", page)
    if not marker:
        return None
    router, _ = json.JSONDecoder().raw_decode(page, marker.end())
    for route in router["loaderData"].values():
        if not isinstance(route, dict):
            continue
        for item in (route.get("videoInfoRes") or {}).get("item_list") or []:
            if isinstance(item, dict) and str(item.get("aweme_id")) == key:
                return item
    return None


def _verified_source(opener, url, headers):
    # Confirm a video response, not a login document. Do not transfer the video on parse.
    req = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
    with opener.open(req, timeout=7) as response:
        final = response.geturl()
        if not _media(final) or response.headers.get_content_type() != "video/mp4":
            return None
        if response.status == 206:
            m = re.fullmatch(r"bytes 0-0/([1-9][0-9]*)", response.headers.get("Content-Range", ""))
            if not m:
                return None
            size = int(m[1])
        elif response.status == 200:
            size = int(response.headers.get("Content-Length") or 0)
        else:
            return None
        fmt = {"url": final, "ext": "mp4", "protocol": "https", "format_id": "share",
               "http_headers": headers}
        if size > 0:
            fmt["filesize"] = size
        return fmt


def public_info(key, proxy="", cancelled=lambda: False):
    """No account, browser profile, unrelated redirects or other items from the page."""
    if not re.fullmatch(r"[0-9]{15,21}", str(key)) or cancelled():
        return None
    proxy_handler = urllib.request.ProxyHandler({"https": proxy} if proxy else {})
    opener = urllib.request.build_opener(proxy_handler, _Redirect())
    req = urllib.request.Request(f"{SHARE_ROOT}share/video/{key}/", headers={"User-Agent": MOBILE})
    try:
        with opener.open(req, timeout=7) as response:
            if video_id(response.geturl()) != key:
                return None
            item = _item(response.read(4 * 1024 * 1024).decode("utf-8", "replace"), key)
        if not item or item.get("images") or item.get("is_private") or item.get("is_prohibited"):
            return None
        if item.get("prevent_download") or (item.get("video_control") or {}).get("allow_download") is False:
            return None
        if (item.get("risk_infos") or {}).get("reflow_unplayable") or (item.get("status") or {}).get("is_private"):
            return None
        video = item["video"]
        if video.get("has_drm") or video.get("is_drm") or video.get("drm") or video.get("is_encrypted"):
            return None
        headers = {"Referer": SHARE_ROOT, "User-Agent": MOBILE}
        fmt = None
        for url in _urls(video.get("play_addr"))[:2]:
            if cancelled():
                return None
            if _media(url):
                try:
                    fmt = _verified_source(opener, url, headers)
                except (OSError, http.client.HTTPException):
                    continue
                if fmt:
                    break
        if not fmt:
            return None
        info = {"id": key, "extractor": "Douyin", "extractor_key": "Douyin",
                "title": str(item.get("desc") or "抖音视频 " + key).strip()[:300],
                "uploader": str((item.get("author") or {}).get("nickname") or "")[:120],
                "formats": [fmt]}
        if isinstance(video.get("duration"), int) and video["duration"] > 0:
            info["duration"] = video["duration"] / 1000
        for link in _urls(video.get("cover")):
            p = _parts(link)
            if p and p.scheme == "https" and p.hostname.endswith((".douyinpic.com", ".byteimg.com")):
                info["thumbnail"] = link
                break
        return info
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
