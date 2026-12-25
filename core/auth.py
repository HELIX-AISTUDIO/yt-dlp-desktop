# -*- coding: utf-8 -*-
"""Multi-platform read-only online login health verification."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

ONLINE_VERIFY_PLATFORMS = ("哔哩哔哩", "YouTube", "微博", "抖音", "小红书")


def _domain_matches(cookie_domain, domains):
    cd = (cookie_domain or "").lstrip(".").lower()
    if not cd:
        return False
    return any(cd == d or cd.endswith("." + d) for d in domains)


def _cookie_pairs(cookies, domains, allow_names=None):
    out = []
    for c in cookies or ():
        if not _domain_matches(c.get("domain", ""), domains):
            continue
        nm = str(c.get("name") or "")
        if allow_names is not None and nm not in allow_names:
            continue
        val = str(c.get("value") or "")
        if nm and val:
            out.append(f"{nm}={val}")
    return out


def http_get_probe(url: str, cookie_header: str = "", timeout: int = 8, accept: str = "application/json",
                   extra_headers: dict | None = None):
    """Read-only HTTPS GET without following redirects (never leaks cookies to redirected hosts).
    Returns (status_code: int, body_text: str, location: str) or (0, '', '') on network error."""
    if not str(url or "").startswith("https://"):
        return 0, "", ""
    try:
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        hdrs = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": accept,
        }
        if extra_headers:
            hdrs.update(extra_headers)
        if cookie_header:
            hdrs["Cookie"] = cookie_header
        req = urllib.request.Request(url, headers=hdrs)
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=timeout) as r:
                status = int(getattr(r, "status", 0) or r.getcode() or 200)
                body = r.read(256 * 1024).decode("utf-8", "replace")
                loc = str(r.headers.get("Location") or "")
                return status, body, loc
        except urllib.error.HTTPError as he:
            body = ""
            try:
                body = he.read(64 * 1024).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                pass
            loc = str(he.headers.get("Location") or "") if he.headers else ""
            return int(he.code or 0), body, loc
    except Exception:  # noqa: BLE001
        return 0, "", ""


def check_platform_account(platform_name: str, cookies: list, *, http_get_json=None, probe_fn=None) -> dict:
    """Verify login state online (read-only HTTPS) for Bilibili, YouTube, Weibo, Douyin, Xiaohongshu."""
    probe = probe_fn or http_get_probe

    if platform_name == "哔哩哔哩":
        pairs = _cookie_pairs(cookies, ["bilibili.com"], {"SESSDATA", "bili_jct", "DedeUserID"})
        if not any(p.startswith("SESSDATA=") for p in pairs):
            return {"checked": True, "valid": False, "account": "", "reason": "missing_key"}
        data = None
        if callable(http_get_json):
            data = http_get_json("https://api.bilibili.com/x/web-interface/nav", "; ".join(pairs))
        else:
            st, body, _ = probe("https://api.bilibili.com/x/web-interface/nav", "; ".join(pairs))
            if st == 200 and body:
                try:
                    data = json.loads(body)
                except Exception:  # noqa: BLE001
                    data = None
        if isinstance(data, dict):
            d = data.get("data") or {}
            if data.get("code") == 0 and d.get("isLogin"):
                return {"checked": True, "valid": True, "account": str(d.get("uname") or ""), "reason": ""}
            if data.get("code") in (-101, -111):
                return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        return {"checked": False, "valid": None, "account": "", "reason": "network"}

    if platform_name == "YouTube":
        # Only youtube.com scoped cookies are actually sent to YouTube; .google.com SAPISID
        # proves a Google/Gmail login, not a YouTube login.
        pairs = _cookie_pairs(
            cookies,
            ["youtube.com"],
            {"SID", "HSID", "SSID", "APISID", "SAPISID", "__Secure-1PSID", "__Secure-3PSID",
             "__Secure-1PAPISID", "__Secure-3PAPISID", "LOGIN_INFO", "PREF"},
        )
        if not any(p.split("=", 1)[0] in ("SAPISID", "__Secure-3PAPISID", "__Secure-1PAPISID", "SID", "LOGIN_INFO") for p in pairs):
            return {"checked": True, "valid": False, "account": "", "reason": "missing_key"}
        st, body, loc = probe(
            "https://www.youtube.com/account",
            "; ".join(pairs),
            accept="text/html,application/xhtml+xml",
        )
        if st in (301, 302, 303, 307, 308) and ("accounts.google.com" in loc.lower() or "ServiceLogin" in loc):
            return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        if st == 200 and body:
            if '"LOGGED_IN":true' in body or '"logged_in":"1"' in body:
                m = re.search(r'"accountName"\s*:\s*\{"simpleText"\s*:\s*"([^"\\]{1,40})"', body)
                acct = m.group(1) if m else ""
                return {"checked": True, "valid": True, "account": acct, "reason": ""}
            if '"LOGGED_IN":false' in body or "accounts.google.com/ServiceLogin" in body:
                return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        return {"checked": False, "valid": None, "account": "", "reason": "network"}

    if platform_name == "微博":
        pairs = _cookie_pairs(cookies, ["weibo.com", "weibo.cn"], {"SUB", "SUBP", "SSOLoginState", "ALF", "XSRF-TOKEN"})
        if not any(p.startswith("SUB=") for p in pairs):
            return {"checked": True, "valid": False, "account": "", "reason": "missing_key"}
        st, body, _ = probe(
            "https://m.weibo.cn/api/config",
            "; ".join(pairs),
            extra_headers={"Referer": "https://m.weibo.cn/"},
        )
        if st == 200 and body:
            try:
                data = json.loads(body)
            except Exception:  # noqa: BLE001
                data = None
            if isinstance(data, dict) and data.get("ok") == 1:
                d = data.get("data") or {}
                if d.get("login") is True:
                    uid = str(d.get("uid") or "")
                    return {"checked": True, "valid": True, "account": f"UID {uid}" if uid else "", "reason": ""}
                if d.get("login") is False:
                    return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        if st in (401, 403):
            return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        return {"checked": False, "valid": None, "account": "", "reason": "network"}

    if platform_name == "小红书":
        pairs = _cookie_pairs(cookies, ["xiaohongshu.com"], {"web_session", "a1", "webId", "gid"})
        if not any(p.startswith("web_session=") for p in pairs):
            return {"checked": True, "valid": False, "account": "", "reason": "missing_key"}
        st, body, _ = probe(
            "https://edith.xiaohongshu.com/api/sns/web/v2/user/me",
            "; ".join(pairs),
            extra_headers={"Referer": "https://www.xiaohongshu.com/", "Origin": "https://www.xiaohongshu.com"},
        )
        if st == 200 and body:
            try:
                data = json.loads(body)
            except Exception:  # noqa: BLE001
                data = None
            if isinstance(data, dict):
                d = data.get("data") or {}
                if data.get("success") is True and d.get("guest") is False:
                    return {"checked": True, "valid": True, "account": str(d.get("nickname") or ""), "reason": ""}
                if d.get("guest") is True or data.get("code") in (-100, -101, 401):
                    return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        if st == 401:
            return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        return {"checked": False, "valid": None, "account": "", "reason": "network"}

    if platform_name == "抖音":
        pairs = _cookie_pairs(
            cookies,
            ["douyin.com"],
            {"sessionid", "sessionid_ss", "sid_guard", "uid_tt", "sid_tt", "passport_csrf_token", "ttwid"},
        )
        if not any(p.split("=", 1)[0] in ("sessionid", "sessionid_ss", "sid_guard") for p in pairs):
            return {"checked": True, "valid": False, "account": "", "reason": "missing_key"}
        st, body, _ = probe(
            "https://www.douyin.com/aweme/v1/web/user/profile/self/",
            "; ".join(pairs),
            extra_headers={"Referer": "https://www.douyin.com/"},
        )
        if st == 200 and body:
            try:
                data = json.loads(body)
            except Exception:  # noqa: BLE001
                data = None
            if isinstance(data, dict):
                user = data.get("user") or {}
                if data.get("status_code") == 0 and (user.get("nickname") or user.get("uid")):
                    return {"checked": True, "valid": True, "account": str(user.get("nickname") or ""), "reason": ""}
                if data.get("status_code") in (8, 2151, 20003) or (data.get("status_code") == 0 and not user):
                    return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        if st == 401:
            return {"checked": True, "valid": False, "account": "", "reason": "expired"}
        return {"checked": False, "valid": None, "account": "", "reason": "network"}

    return {"checked": False, "valid": None, "account": "", "reason": "unsupported"}
