# -*- coding: utf-8 -*-
"""Error classification, sensitive text redaction, validation and partial-file cleanup."""
from __future__ import annotations

import glob
import os
import re
from pathlib import Path

from core import douyin

_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:[^=&\s\"']*?(?:token|sign|sig|key|auth|expire|credential|session|jwt|"
    r"secret|password|passwd|pwd|vd_source|ssig|stoken|ticket|nonce|cookie)[^=&\s\"']*)=)[^&\s\"']+"
)
_HEADER_SECRET_RE = re.compile(
    r"(?im)(\b(?:cookie|set-cookie|authorization|proxy-authorization|x-cookie|x-api-key)\s*[:=]\s*)[^\r\n]+"
)
_RESERVED_WIN_RE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _redact_text(text):
    """Mask credentials, signed query parameters, auth headers and local usernames."""
    t = str(text or "")
    t = re.sub(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)([^:@/\s]+):([^@/\s]+)@", r"\1***:***@", t)
    t = re.sub(r"(?<![A-Za-z0-9+.\-])([^\s:@/\"'<>]+):([^\s@/\"'<>]+)@(?=[A-Za-z0-9.\-]+(?::\d+)?(?=[/\s\"']|$))",
               r"***:***@", t)
    t = _QUERY_SECRET_RE.sub(r"\1***", t)
    t = _HEADER_SECRET_RE.sub(r"\1***", t)
    t = re.sub(r"(?i)\b(SESSDATA|bili_jct|DedeUserID|SID|HSID|SSID|APISID|SAPISID|sessionid|web_session|SUB)=[^;\s\"']+", r"\1=***", t)
    t = re.sub(r"(?i)([A-Z]:\\Users\\)([^\\/\s\"']+)", r"\1***", t)
    return t


def _redact_deep(obj):
    if isinstance(obj, dict):
        return {str(k): _redact_deep(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_redact_deep(v) for v in obj]
    if isinstance(obj, str):
        return _redact_text(obj)
    return obj


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def trim_detail(text, limit=700):
    t = strip_ansi(text or "").strip()
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    keep = [ln for ln in lines if ln.startswith(("ERROR", "WARNING"))]
    out = "\n".join(keep[-4:]) if keep else "\n".join(lines[-5:])
    return out[:limit]


def _valid_proxy_url(raw):
    text = str(raw or "")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return False
    p = text.strip()
    if not p:
        return True
    return bool(re.match(r"^(https?|socks5h?)://[^\s]+$", p, re.I))


def _validate_filename_template(template):
    ft = str(template or "").strip()
    if not ft or len(ft) > 120 or "%(" not in ft:
        return False
    if any(ch in ft for ch in ("/", "\\", ":", "\x00", "\r", "\n")):
        return False
    if ".." in ft or ft.strip(" .") in ("", ".", ".."):
        return False
    root = re.split(r"%\(", ft, 1)[0].strip(" .")
    if root and _RESERVED_WIN_RE.match(root):
        return False
    for seg in re.split(r"%\([^)]*\)[^%]*", ft):
        lead = seg.strip(" .")
        if lead and _RESERVED_WIN_RE.match(lead):
            return False
    return True


def _parse_sections_strict(raw):
    """Validate a clip range like 00:30-02:10 or 1:02:03-1:03:04; return normalized text or None."""
    s = str(raw or "").strip()
    if not s:
        return ""
    part = r"([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))?(\.[0-9]{1,3})?"
    m = re.fullmatch(part + r"\s*-\s*" + part, s)
    if not m:
        return None
    g = m.groups()

    def _valid(a, b, c):
        if int(b) >= 60:
            return False
        return c is None or int(c) < 60

    def _sec(a, b, c):
        return int(a) * 3600 + int(b) * 60 + int(c) if c is not None else int(a) * 60 + int(b)

    if not _valid(*g[:3]) or not _valid(*g[4:7]):
        return None
    if _sec(*g[:3]) + float(g[3] or 0) >= _sec(*g[4:7]) + float(g[7] or 0):
        return None
    return re.sub(r"\s+", "", s)


def _cleanup_partial_files(target, since=0, exclude_names=None):
    """Remove only yt-dlp partial files for this run; NEVER delete the target file or sibling jobs."""
    if not target:
        return 0
    try:
        p = Path(str(target))
    except Exception:  # noqa: BLE001
        return 0
    excluded = {str(x).lower() for x in (exclude_names or ()) if x}
    candidates = []
    try:
        parent = p.parent
        if parent.is_dir():
            esc_name = glob.escape(p.name)
            pats = [esc_name + ".part*", esc_name + ".ytdl*", esc_name + ".temp*"]
            if p.suffix:
                esc_stem = glob.escape(p.stem)
                esc_suf = glob.escape(p.suffix)
                pats += [
                    f"{esc_stem}.f[0-9]*.part*",
                    f"{esc_stem}.f[0-9]*.ytdl*",
                    f"{esc_stem}.f[0-9]*.temp*",
                    f"{esc_stem}.temp{esc_suf}*",
                ]
            for pat in pats:
                candidates.extend(parent.glob(pat))
    except Exception:  # noqa: BLE001
        pass
    removed = 0
    seen = set()
    min_mtime = float(since or 0) - 2.0
    target_low = str(p).lower()
    for c in candidates:
        try:
            key = str(c).lower()
            if key == target_low or key in seen or c.name.lower() in excluded:
                continue
            if min_mtime > 2 and c.stat().st_mtime < min_mtime:
                continue
            seen.add(key)
            if c.is_file():
                c.unlink(missing_ok=True)
                removed += 1
        except Exception:  # noqa: BLE001
            pass
    return removed


ERROR_HINTS = [
    ("could not copy chrome cookie database",
     "浏览器正在运行，Cookie 文件被占用：请关闭浏览器后重试，或改用 cookies.txt 方式。"),
    ("failed to decrypt", "浏览器对 Cookie 做了加密保护，无法直接读取：请改用 cookies.txt 方式。"),
    ("could not find chrome cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("could not find chromium cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("could not find edge cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("could not find brave cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("could not find opera cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("could not find vivaldi cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("could not find firefox cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("could not find firefox", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("cookies database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("cookie database", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("no cookies found", "没有在浏览器里找到 Cookie：请确认已经登录目标平台。"),
    ("failed to get cookies", "读取浏览器 Cookie 失败：请关闭浏览器后重试，或改用 cookies.txt。"),
    ("unsupported url", "该链接不受支持：yt-dlp 没有对应站点的解析器，页面中也没有可抓取的视频流。"),
    ("drm", "该视频受 DRM 版权保护（如流媒体 VIP 正片），无法下载。"),
    ("sign in to confirm", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("please sign in", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("login required", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("sign in if you", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("you need to log in", "这个内容需要登录后才能访问：点「一键登录」，按提示完成即可。"),
    ("not a bot", "平台要求验证账号：点「一键登录」后再试，或更换网络。"),
    ("private video", "这是私密内容，需要先登录有权限的账号：点「一键登录」后再试。"),
    ("this video is private", "这是私密内容，需要先登录有权限的账号：点「一键登录」后再试。"),
    ("not available in your country", "该内容存在地区限制，请在设置中配置代理后重试。"),
    ("blocked it in your country", "该内容存在地区限制，请在设置中配置代理后重试。"),
    ("this live event will begin", "直播尚未开始，暂时无法下载。"),
    ("premieres in", "首映尚未开始，暂时无法下载。"),
    ("http error 407", "代理认证失败（407）：请检查代理账号、密码与类型。"),
    ("proxy authentication", "代理认证失败：请检查代理账号、密码与类型。"),
    ("tunnel connection failed", "代理连接失败：请检查设置中的代理地址是否正确。"),
    ("proxyerror", "代理连接失败：请检查设置中的代理地址是否正确。"),
    ("unable to connect to proxy", "代理连接失败：请检查设置中的代理地址是否正确。"),
    ("sockshttpsconnection", "代理连接失败：请检查系统代理是否已启动，或软件会自动改用直连重试。"),
    ("sockshttpconnection", "代理连接失败：请检查系统代理是否已启动，或软件会自动改用直连重试。"),
    ("socks5connection", "代理连接失败：请检查系统代理是否已启动，或软件会自动改用直连重试。"),
    ("http error 429", "请求过于频繁（429），请稍后再试。"),
    ("http error 412", "平台风控拦截（HTTP 412）：请稍后重试、降低请求频率，或登录对应平台后再试。"),
    ("precondition failed", "平台风控拦截（HTTP 412）：请稍后重试、降低请求频率，或登录对应平台后再试。"),
    ("no space left", "磁盘空间不足：请清理磁盘或到设置中更改保存位置。"),
    ("disk full", "磁盘空间不足：请清理磁盘或到设置中更改保存位置。"),
    ("not enough space", "磁盘空间不足：请清理磁盘或到设置中更改保存位置。"),
    ("errno 28", "磁盘空间不足：请清理磁盘或到设置中更改保存位置。"),
    ("video unavailable", "视频不存在、已删除或当前地区不可用。"),
    ("requested format is not available", "所选清晰度不可用，请换一个清晰度或选择「最佳画质（自动）」。"),
    ("http error 403", "服务器拒绝访问（403）：可能需要登录 Cookie，或该链接已失效。"),
    ("http error 404", "资源不存在（404）：链接可能已失效。"),
    ("unable to download webpage", "网络请求失败：请检查网络连接，或在设置中填写代理地址。"),
    ("failed to resolve", "无法解析域名：请检查网络连接或代理设置。"),
    ("getaddrinfo failed", "无法解析域名：请检查网络连接或代理设置。"),
    ("timed out", "网络超时：请检查网络连接或在设置中填写代理地址。"),
    ("timeout", "网络超时：请检查网络连接或在设置中填写代理地址。"),
    ("connection refused", "连接被拒绝：请检查网络连接或代理设置。"),
    ("connection reset", "连接被重置：请检查网络连接或代理设置。"),
    ("connection aborted", "连接中断：请检查网络连接或代理设置。"),
    ("is not a valid url", "链接格式无效，请输入完整的视频页面链接。"),
]

LOGIN_ERROR_KEYS = (
    "fresh cookies",
    "sign in to confirm", "please sign in", "login required", "sign in if you", "you need to log in",
    "not a bot", "private video", "this video is private", "members-only", "members only",
    "could not copy chrome cookie database", "failed to decrypt",
    "could not find chrome cookies database", "could not find chromium cookies database",
    "could not find edge cookies database", "could not find brave cookies database",
    "could not find opera cookies database", "could not find vivaldi cookies database",
    "could not find firefox cookies database", "could not find firefox",
    "no cookies found", "failed to get cookies", "cookie database", "cookies database",
)


def classify_error(text):
    raw = strip_ansi(text or "")
    low = raw.lower()
    friendly = ""
    for key, msg in ERROR_HINTS:
        if key in low:
            friendly = msg
            break
    if not friendly:
        friendly = "解析/下载失败，请查看下方详情。"
    kind, action = "other", ""
    if any(k in low for k in ("drm", "protected by drm")):
        kind, action = "drm", ""
    elif any(k in low for k in ("not available in your country", "blocked it in your country",
                                 "not available from your location")):
        kind, action = "geo", "proxy"
    elif any(k in low for k in ("proxyerror", "unable to connect to proxy", "http error 407",
                                 "tunnel connection failed", "proxy authentication",
                                 "sockshttpsconnection", "sockshttpconnection", "socks5connection")):
        kind, action = "proxy", "proxy"
    elif any(k in low for k in ("http error 429", "too many requests", "rate limit", "rate-limit")):
        kind, action = "rate", "retry"
    elif any(k in low for k in ("http error 412", "precondition failed")):
        kind, action = "network", "retry"
    elif "unsupported url" in low:
        kind, action = "unsupported", ""
    elif any(k in low for k in ("no space left", "disk full", "not enough space", "errno 28")):
        kind, action = "disk", "output"
    elif any(k in low for k in ("this live event will begin", "premieres in", "is not yet available")):
        kind, action = "live", "retry"
    elif douyin.FRESH.search(raw):
        friendly, kind, action = douyin.GUIDE, "login", "douyin"
    elif any(k in low for k in LOGIN_ERROR_KEYS):
        kind, action = "login", "login"
    elif any(k in low for k in ("http error 403", "http error 401")):
        kind, action = "forbidden", "retry"
    elif any(k in low for k in ("http error 404", "video unavailable", "removed by the uploader",
                                 "has been removed", "does not exist")):
        kind, action = "notfound", "retry"
    elif any(k in low for k in ("requested format is not available", "no video formats found")):
        kind, action = "format", "retry"
    elif any(k in low for k in ("timed out", "timeout", "unable to download webpage", "failed to resolve",
                                 "getaddrinfo", "connection refused", "connection reset", "connection aborted",
                                 "http error 5", "network is unreachable")):
        kind, action = "network", "retry"
    return {"friendly": friendly, "detail": trim_detail(_redact_text(raw)), "kind": kind, "action": action}


def friendly_error(text):
    info = classify_error(text)
    return info["friendly"], info["detail"]


def is_login_error(text):
    low = strip_ansi(text or "").lower()
    return any(k in low for k in LOGIN_ERROR_KEYS)
