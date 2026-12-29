"""One explicitly requested download from the desktop edge control."""
from __future__ import annotations

import queue
import threading
import uuid

from core import channels


def placement(raw):
    """The height is relative to the available work area, not to the whole screen."""
    raw = raw if isinstance(raw, dict) else {}
    try:
        y = max(0, min(1000, int(raw.get("height", 500))))
        monitor = max(0, min(63, int(raw.get("monitor", 0))))
    except (TypeError, ValueError, OverflowError):
        y, monitor = 500, 0
    return {"edge": "left" if raw.get("edge") == "left" else "right", "height": y, "monitor": monitor}


def nearest(areas, x, y):
    def distance(i):
        a = areas[i]
        return (max(a["left"] - x, x - a["right"] + 1, 0) ** 2 +
                max(a["top"] - y, y - a["bottom"] + 1, 0) ** 2)
    return min(range(len(areas)), key=distance)


def anchor(areas, pos, width, height):
    a = areas[pos["monitor"] if pos["monitor"] < len(areas) else 0]
    x = a["left"] if pos["edge"] == "left" else a["right"] - width
    return x, a["top"] + round(max(0, a["bottom"] - a["top"] - height) * pos["height"] / 1000)


def snapped(areas, cx, cy, height):
    i = nearest(areas, cx, cy)
    a = areas[i]
    pct = (cy - height / 2 - a["top"]) / max(1, a["bottom"] - a["top"] - height)
    return placement({"edge": "left" if cx < (a["left"] + a["right"]) / 2 else "right",
                      "height": round(pct * 1000), "monitor": i})


def video_spec(info, preference):
    """Mirror the main single-video flow including source references and quality limits."""
    formats = info.get("qualities") or []
    if not formats or info.get("kind") != "video" or info.get("is_live"):
        return None
    best = formats[0]
    if str(preference).isdigit():
        height = int(preference)
        sized = [f for f in formats if f.get("height")]
        lower = [f for f in sized if f["height"] <= height]
        if lower:
            best = max(lower, key=lambda f: f["height"])
        elif sized:
            best = min(sized, key=lambda f: f["height"])
    spec = {k: info.get(k) for k in ("url", "title", "uploader", "thumbnail", "extractor", "media_id",
                                     "note_ref", "channel_ref", "has_subtitles")}
    spec.update(mode="video", selector=best.get("selector"), height=best.get("height", 0),
                quality_label=best.get("label"), expected_bytes=best.get("size", 0),
                channel_codec=best.get("channel_codec"), skip_existing=True)
    if info.get("has_subtitles") is False:
        spec["subtitles"] = False
    return spec


class Session:
    """Owned by the floating window thread. Network work never blocks its message loop."""
    def __init__(self, api):
        self.api = api
        self.results = queue.SimpleQueue()
        self.url = self.token = self.jid = self.path = ""
        self.sequence = None
        self.state, self.label, self.percent = "idle", "等待复制链接", 0

    def leave(self):
        if not self.token:
            self.url = ""
        if self.state in ("ready", "confirm", "idle", "retry", "login"):
            self.sequence = None
            self.state, self.label = "idle", "等待复制链接"

    def hide(self):
        self.leave()
        if self.token:
            token, self.token = self.token, ""
            self.url = ""
            self.api.cancel_parse(token)
            self.state, self.label, self.sequence = "idle", "等待复制链接", None

    def scan(self, sequence):
        if self.token or self.jid:
            return
        if not self.api._settings.get("clipboard_watch", True):
            self.leave()
            self.state, self.label, self.sequence = "off", "剪贴板识别已关", None
            return
        if self.sequence == sequence:
            return
        self.sequence, self.percent, self.path = sequence, 0, ""
        self.url, self.label = self.api._floating_candidate()
        self.state = "ready" if self.url else "idle"

    def action(self, sequence):
        if self.token:
            return
        if self.jid:
            jid = self.jid
            if self.state == "paused":
                self.api.resume_job(jid)
            elif self.state in ("running", "queued"):
                self.api.pause_job(jid)
            self.tick()
            return
        if self.state == "done":
            if self.path:
                self.api.reveal_file(self.path)
            else:
                self.api.open_output_dir()
            return
        if self.state in ("off", "error", "duplicate", "unsupported", "login"):
            self.api._show_main()
            return
        if self.state not in ("ready", "confirm", "retry"):
            return
        if self.sequence != sequence or not self.api._settings.get("clipboard_watch", True):
            self.scan(sequence)
            return
        # Never submit a replacement link under the pointer, even on a rapid recopy.
        url, _ = self.api._floating_candidate()
        if url != self.url or not url:
            self.sequence = None
            self.scan(sequence)
            return
        share = channels.share_url(url)
        if share and self.state != "confirm":
            self.state, self.label = "confirm", "确认发送至 MTO"
            return
        self.token = uuid.uuid4().hex
        self.state, self.label = "parsing", "正在解析…"
        threading.Thread(target=self._parse, args=(url, self.token, share), daemon=True).start()

    def _parse(self, url, token, share):
        try:
            result = self.api.parse_url(url, token, confirmed_share=share or None)
        except Exception:
            result = {}
        self.results.put((token, result))

    def tick(self):
        while not self.results.empty():
            token, result = self.results.get_nowait()
            if token != self.token or self.api._quitting:
                continue
            self.token = ""
            if not result or not result.get("ok"):
                login = result and result.get("login")
                self.state = "login" if login else "retry"
                self.label = "请登录后重试" if login else "解析失败 · 重试"
                return
            accepted = self.url
            self.url = ""
            spec = video_spec(result, self.api._settings.get("preferred_quality"))
            if not spec:
                self.state, self.label = "unsupported", "请在主窗口处理"
                return
            try:
                response = self.api.start_downloads([spec])
            except Exception:
                response = {}
            if not response.get("ids"):
                if response.get("skipped_existing"):
                    self.state, self.label = "duplicate", "任务已存在"
                else:
                    self.state, self.label = "error", "添加失败"
                return
            self.jid = response["ids"][0]
            self.api._floating_accepted(accepted)
        if not self.jid:
            return
        manager = self.api._manager
        with manager.lock:
            job = dict(manager.jobs.get(self.jid) or {})
        state = job.get("status")
        if state in (None, "canceled"):
            self.jid = ""
            self.state, self.label, self.sequence, self.percent = "idle", "等待复制链接", None, 0
            return
        if state == "error" and job.get("retrying"):
            state = "queued"
        self.state = state
        self.percent = max(0, min(100, int(job.get("percent") or 0)))
        self.label = {"done": "下载完成", "error": "下载失败", "paused": "已暂停", "queued": "等待下载"}.get(
            state, f"{self.percent}%  {job.get('speed') or '下载中'}")
        if state in ("error", "done"):
            self.path = job.get("filepath", "")
            self.jid = ""
