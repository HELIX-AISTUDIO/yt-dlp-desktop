"""One public WeChat Channels share per explicit user request. No account/session storage."""
from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request


class ChannelError(Exception):
    pass


def share_url(value):
    """Drop share tracking parameters. Never forward arbitrary text or URLs to the service."""
    try:
        u = urllib.parse.urlsplit(str(value or "").strip())
        if u.scheme not in ("http", "https"):
            return ""
        if u.netloc.lower() == "weixin.qq.com":
            match = re.fullmatch(r"/sph/([a-zA-Z0-9_-]{1,96})/?", u.path)
            code = match[1] if match else ""
        elif u.netloc.lower() == "channels.weixin.qq.com" and u.path.rstrip("/") == "/finder-preview/pages/sph":
            code = urllib.parse.parse_qs(u.query, max_num_fields=50).get("id", [""])[0]
        else:
            return ""
        return "https://weixin.qq.com/sph/" + code if re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", code) else ""
    except ValueError:
        return ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _media_url(value):
    if not isinstance(value, str) or len(value) > 16384 or re.search(r"[\x00-\x20\\]", value):
        return ""
    try:
        u = urllib.parse.urlsplit(value)
        if u.scheme == "https" and u.netloc.lower() == "finder.video.qq.com" and u.path:
            return value
    except ValueError:
        pass
    return ""


def _cover_url(raw):
    if not isinstance(raw, str) or len(raw) > 16384 or re.search(r"[\x00-\x20\\]", raw):
        return ""
    try:
        u = urllib.parse.urlsplit(raw)
    except ValueError:
        return ""
    if u.scheme not in ("http", "https") or not u.path:
        return ""
    if not re.fullmatch(r"(?:[a-z0-9-]+\.)*qpic\.cn|finder\.video\.qq\.com", u.netloc, re.I):
        return ""
    return u._replace(scheme="https", fragment="").geturl()


def _read_preview(url, *, video=False):
    limit = 2 * 1024 * 1024
    headers = {"Accept": "video/mp4" if video else "image/*", "User-Agent": "yt-dlp-desktop/1.5 (Windows)"}
    if video:
        headers["Range"] = f"bytes=0-{limit-1}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.build_opener(_NoRedirect()).open(request, timeout=5) as response:
        return response.read(limit)


def _jpeg(raw):
    """Decode and resize locally; only a small re-encoded JPEG reaches the view."""
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
        if min(image.size) < 16 or image.width * image.height > 20_000_000:
            return ""
        image.thumbnail((720, 720))
        buf = io.BytesIO()
        ImageOps.exif_transpose(image).convert("RGB").save(buf, format="JPEG", quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def preview_image(record, ffmpeg):
    # Never revisit the share resolver when the poster fails or expires.
    cover = _cover_url(record.get("cover"))
    if cover:
        try:
            poster = _jpeg(_read_preview(cover))
            if poster:
                return poster
        except Exception:  # noqa: BLE001 - a broken cover must not block the download
            pass
    candidates = record.get("sources") or {}
    video = _media_url(candidates.get("h264") or candidates.get("h265"))
    if video and ffmpeg:
        try:
            prefix = _read_preview(video, video=True)
            if b"ftyp" not in prefix[:64]:
                return ""
            frame = subprocess.run(
                [str(ffmpeg), "-v", "error", "-protocol_whitelist", "pipe", "-threads", "1",
                 "-f", "mov", "-i", "pipe:0", "-frames:v", "1", "-an",
                 "-vf", "scale=640:640:force_original_aspect_ratio=decrease",
                 "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
                input=prefix, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if frame.stdout:
                return _jpeg(frame.stdout)
        except Exception:  # noqa: BLE001 - the video can still be downloaded
            pass
    return ""


def resolve_public_share(url):
    canonical = share_url(url)
    if not canonical:
        raise ChannelError("请粘贴微信视频号的公开作品分享链接。")
    request = urllib.request.Request(
        "https://v.mtotech.com/api/resolve",
        data=json.dumps({"url": canonical}, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": "yt-dlp-desktop/1.5 (Windows)"},
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=20) as response:
            raw = response.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ChannelError("视频号解析结果过大，请稍后重新解析。")
        result = json.loads(raw)
    except urllib.error.HTTPError as exc:
        raise ChannelError(f"视频号解析服务暂不可用（HTTP {exc.code}）。请稍后重试。") from None
    except (OSError, ValueError, RecursionError):
        raise ChannelError("无法取得视频号解析结果，请检查网络或稍后重试。") from None
    data = result.get("data") if isinstance(result, dict) and result.get("ok") is True else None
    if not isinstance(data, dict):
        raise ChannelError("未获取到公开可下载的视频。请确认是有效的公开视频号作品链接。")
    sources = {c: uri for c in ("h264", "h265") if (uri := _media_url(data.get(c + "_url")))}
    if not sources:
        raise ChannelError("没有可用的腾讯视频源，无法下载。")
    code = canonical.rsplit("/", 1)[-1]
    title = " ".join(str(data.get("description") or "").split())[:180] or "视频号 " + code
    author = " ".join(str(data.get("author") or "").split())[:80] or "微信视频号"
    cover = _cover_url(data.get("cover_url"))
    return {"id": code, "title": title, "uploader": author, "sources": sources, "cover": cover}


def media_info(record, codec):
    """Only the downloader receives the short-lived address, via stdin, never the command line."""
    link = _media_url(record["sources"].get(codec))
    if not link:
        raise ChannelError("视频地址已过期，请点击「解析」刷新后再下载。")
    return {"id": record["id"], "title": record["title"], "uploader": record["uploader"],
            "extractor": "WeChatChannels", "extractor_key": "WeChatChannels",
            "ext": "mp4", "format_id": codec, "url": link, "protocol": "https"}
