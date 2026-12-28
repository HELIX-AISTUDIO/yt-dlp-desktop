import io
import base64
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import app
from core import channels, choices, douyin, xhs


@pytest.fixture
def downloads(dummy_api, monkeypatch):
    monkeypatch.setattr(app, "YTDLP", Path("test-yt-dlp.exe"))
    monkeypatch.setattr(app, "_restrict_acl", lambda _: None)
    monkeypatch.setattr(app, "_find_aria2c", lambda: "")
    monkeypatch.setattr(app.DownloadManager, "_schedule_loop", lambda self: None)
    dummy_api._settings["use_system_proxy"] = False
    dummy_api._channel_sources = {}
    dummy_api._manager = app.DownloadManager(dummy_api)
    return dummy_api


DY_ID = "7" * 19
DY_SHARE = "https://v.douyin.com/fake-Link_1/"
DY_PAGE = "https://www.douyin.com/video/" + DY_ID
DY_ERROR = f"ERROR: [Douyin] {DY_ID}: Fresh cookies (not necessarily logged in) are needed"


def _douyin_page(work_id=DY_ID, **extra):
    item = {"aweme_id": work_id, "desc": "demo", "video": {
        "duration": 2500, "width": 2160, "height": 3840,
        "play_addr": {"url_list": ["https://aweme.snssdk.com/aweme/v1/playwm/?video_id=test"]},
        "cover": {"url_list": ["https://p1.douyinpic.com/test?sign=cover-private"]},
    }, **extra}
    data = {"loaderData": {"video_layout": None, "video_(id)/page": {"videoInfoRes": {
        "item_list": [{"aweme_id": "other", "desc": "wrong video"}, item]}}}}
    return ("<script>window._ROUTER_DATA = " + json.dumps(data) + ";</script>").encode()


@pytest.mark.parametrize("url", [DY_SHARE, DY_PAGE + "?from=feed"])
def test_douyin_fresh_cookie_public_video_to_download(downloads, monkeypatch, api_env, url):
    from email.message import Message

    sent = []
    cdn = "https://v1.douyinvod.com/media-private/play.mp4"
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, DY_ERROR))
    downloads._settings.update(proxy="http://127.0.0.1:11111")

    def send(req, timeout):
        assert not req.has_header("Cookie") and not req.has_header("Authorization")
        sent.append(req.full_url)
        if len(sent) == 1:
            assert req.full_url == douyin.SHARE_ROOT + "share/video/" + DY_ID + "/"
            r = io.BytesIO(_douyin_page())
            r.geturl = lambda: req.full_url
        else:
            assert req.get_header("Range") == "bytes=0-0" and req.full_url.startswith("https://aweme.snssdk.com/")
            r = io.BytesIO()
            r.geturl = lambda: cdn
            r.status = 206
            r.headers = Message()
            r.headers["Content-Type"] = "video/mp4"
            r.headers["Content-Range"] = "bytes 0-0/123456"
        return r

    def opener(proxy, redirect):
        assert proxy.proxies["https"] == downloads._settings["proxy"]
        return SimpleNamespace(open=send)

    monkeypatch.setattr(douyin.urllib.request, "build_opener", opener)
    result = downloads.parse_url(url)
    assert result["ok"] and result["title"] == "demo" and result["duration"] == 2.5
    assert result["url"] == DY_PAGE and result["media_id"] == DY_ID
    assert result["thumbnail"].startswith("https://p1.douyinpic.com/")
    assert result["qualities"][0]["size"] == 123456 and "3840p" not in str(result)
    assert len(sent) == 2 and cdn not in str(result) and not result["login_hint"]
    spec = dict(result, mode="video", selector=result["qualities"][0]["selector"])
    job = downloads._manager.jobs[downloads.start_downloads([spec])["ids"][0]]
    cmd = downloads.build_download_cmd(job)
    assert cmd[-2:] == ["--load-info-json", "-"] and "--cookies" not in cmd
    assert job["_resolved_info"]["formats"][0]["url"] == cdn
    assert "private" not in (api_env / "jobs.json").read_text("utf8")
    assert cdn not in str(downloads.poll())
    assert not downloads.start_downloads([dict(spec, media_id="other")])["ok"]
    saved = downloads._resolved_sources[result["note_ref"]]
    downloads._resolved_sources[result["note_ref"]] = (0, *saved[1:])
    assert not downloads.start_downloads([spec])["ok"]


def test_douyin_restricted_mismatched_and_nonvideo_pages(downloads, monkeypatch):
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, DY_ERROR))
    for page in (_douyin_page(work_id="wrong"), _douyin_page(images=[{}]), _douyin_page(is_private=True),
                 _douyin_page(video_control={"allow_download": False}), _douyin_page(video={"has_drm": True}),
                 _douyin_page(video={"play_addr": {"url_list": ["https://v.douyinvod.com.example.test/media"]}}),
                 b"<html>login</html>", b"window._ROUTER_DATA = {"):
        def send(req, timeout):
            assert req.full_url.startswith(douyin.SHARE_ROOT)
            r = io.BytesIO(page)
            r.geturl = lambda: req.full_url
            return r

        monkeypatch.setattr(douyin.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=send))
        result = downloads.parse_url(DY_SHARE)
        assert not result["ok"] and result["error_action"] == "douyin" and result["login"]
        assert "复制链接" in result["error"] and "Fresh cookies" in result["detail"]


def test_douyin_only_exact_cookie_failure_for_supported_video(downloads, monkeypatch):
    monkeypatch.setattr(douyin, "public_info", lambda *a: pytest.fail("unexpected public request"))
    for url in ("https://v.douyin.com.example.org/foo/", "https://www.douyin.com/live/123",
                "https://www.douyin.com/video/" + "2" * 19, "https://other.example/share"):
        assert not douyin.fallback_id(url, DY_ERROR)
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, "HTTP Error 429: Too Many Requests"))
    assert downloads.parse_url(DY_SHARE)["error_kind"] == "rate"
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (0, json.dumps({
        "title": "native", "extractor_key": "Douyin", "id": DY_ID, "webpage_url": DY_PAGE,
    })))
    result = downloads.parse_url(DY_SHARE)
    assert result["title"] == "native" and not result["note_ref"]


def test_douyin_cancel_during_public_lookup(downloads, monkeypatch):
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, DY_ERROR))

    def lookup(key, proxy, cancelled):
        downloads.cancel_parse("stop")
        assert cancelled()
        return None

    monkeypatch.setattr(douyin, "public_info", lookup)
    assert downloads.parse_url(DY_SHARE, "stop")["cancelled"]


NOTE = "a" * 24
SHARE = "https://www.xiaohongshu.com/discovery/item/" + NOTE + "?source=webshare&xsec_token=example_private"
MEDIA = "https://sns-video-hw.xhscdn.com/test.mp4?sign=media_private"
MISSING = 'WARNING: Extractor failed to obtain "title". Creating a generic title instead\nERROR: [XiaoHongShu] ' + NOTE + ': No video formats found!'


def test_xhs_download_reuses_parsed_720p_without_second_extraction(downloads, monkeypatch, api_env):
    def capture(cmd, **kwargs):
        assert cmd[-1] == SHARE
        return 0, json.dumps({"id": NOTE, "title": "720p", "extractor_key": "XiaoHongShu",
                              "webpage_url": SHARE.split("?")[0],
                              "formats": [{"url": MEDIA, "height": 720, "format_id": "0", "ext": "mp4",
                                           "vcodec": "EF4", "acodec": "aac", "http_headers": {"Cookie": "ignore"}}]})
    monkeypatch.setattr(app, "run_capture", capture)
    parsed = downloads.parse_url(SHARE)
    assert parsed["url"] == SHARE and parsed["note_ref"] and MEDIA not in json.dumps(parsed)
    item = dict(parsed, mode="video", selector=parsed["qualities"][0]["selector"])
    job = downloads._manager.jobs[downloads.start_downloads([item])["ids"][0]]
    cmd = downloads.build_download_cmd(job)
    assert cmd[-2:] == ["--load-info-json", "-"] and "--cookies" not in cmd
    assert job["_resolved_info"]["formats"][0]["url"] == MEDIA and "Cookie" not in str(job["_resolved_info"])
    assert "private" not in (api_env / "jobs.json").read_text("utf8")
    assert "private" not in json.dumps(downloads._manager.snapshot())
    job.pop("_resolved_info")
    assert downloads.build_download_cmd(job)[-1] == SHARE
    for changes in ({"media_id": "b"*24}, {"url": SHARE + "&source=2"}, {"note_ref": "unknown"}):
        other = dict(item, skip_existing=False, _resolved_info={"untrusted": True}, **changes)
        task = downloads._manager.jobs[downloads.start_downloads([other])["ids"][0]]
        assert "_resolved_info" not in task


def test_xhs_short_link_reads_only_the_requested_public_note(downloads, monkeypatch):
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, MISSING))
    short = "https://xhslink.com/o/example"
    note = {"noteId": NOTE, "title": "ok", "video": {"media": {"stream": {"h264": [
        {"masterUrl": "https://example.test/invalid.mp4", "height": 720, "backupUrls": [MEDIA]}]}}}}
    state = {"note": {"noteDetailMap": {"other-key": {"note": note}}}}
    page = "<script>window.__INITIAL_STATE__=" + json.dumps(state) + ";</script>"

    def send(req, timeout):
        assert req.full_url == short and not req.has_header("Cookie")
        response = io.BytesIO(page.encode())
        response.geturl = lambda: SHARE
        return response

    monkeypatch.setattr(xhs.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=send))
    parsed = downloads.parse_url(short)
    assert parsed["title"] == "ok" and parsed["qualities"][0]["height"] == 720
    assert downloads._resolved_sources[parsed["note_ref"]][2]["formats"][0]["url"] == MEDIA
    assert not xhs.read_note(page + '<meta property="og:video" content="' + MEDIA + '">', 'b'*24)[0]


def test_xhs_meta_only_photo_and_unavailable_are_distinct(downloads, monkeypatch):
    meta = '<meta property="og:video" content="' + MEDIA + '">'
    assert xhs.read_note(meta, NOTE)[0]["formats"][0]["url"] == MEDIA
    assert not xhs.read_note(meta.replace(".xhscdn.com", ".xhscdn.com.example.test"), NOTE)[0]
    state = {"note": {"noteDetailMap": {NOTE: {"note": {"type": "normal", "imageList": [{}]}}}}}
    assert xhs.read_note("<script>window.__INITIAL_STATE__=" + json.dumps(state) + "</script>", NOTE)[1] == "image"
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, MISSING))
    monkeypatch.setattr(xhs, "public_fallback", lambda *a: (None, "unavailable"))
    result = downloads.parse_url(SHARE)
    assert not result["ok"] and result["error_action"] == "xhs" and "复制链接" in result["error"]
    assert "No video formats" in result["detail"]
    monkeypatch.setattr(xhs, "public_fallback", lambda *a: (None, "image"))
    assert downloads.parse_url(SHARE)["error_kind"] == "image"
    monkeypatch.setattr(xhs, "public_fallback", lambda *a: pytest.fail("unexpected site request"))
    assert downloads.parse_url("https://example.test/video")["error_action"] != "xhs"
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, "HTTP Error 429: Too Many Requests"))
    assert downloads.parse_url(SHARE)["error_kind"] == "rate"


def test_xhs_login_redirect_and_cancelled_fallback(downloads, monkeypatch):
    monkeypatch.setattr(app, "run_capture", lambda *a, **k: (1, MISSING))

    def send(req, timeout):
        response = io.BytesIO(b"")
        response.geturl = lambda: "https://www.xiaohongshu.com/login?redirect=note"
        return response

    monkeypatch.setattr(xhs.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=send))
    error = downloads.parse_url(SHARE)
    assert error["error_action"] == "xhs" and error["login"] and "登录页" in error["error"]
    monkeypatch.setattr(xhs, "public_fallback", lambda *a: (downloads.cancel_parse("stop"), "unavailable"))
    assert downloads.parse_url(SHARE, token="stop")["cancelled"]


def test_xhs_restore_keeps_original_share_private_and_upgrades_old_error(downloads, monkeypatch, api_env):
    monkeypatch.setattr(app, "_protect_profile_text", lambda text: "dpapi:example")
    monkeypatch.setattr(app, "_unprotect_profile_text", lambda text: SHARE)
    jid = downloads._manager.add_job({"url": SHARE, "mode": "video"})
    file = api_env / "jobs.json"
    assert "example_private" not in file.read_text("utf8")
    restored = app.DownloadManager(downloads)
    assert downloads.build_download_cmd(restored.jobs[jid])[-1] == SHARE
    assert "dpapi:" not in json.dumps(restored.snapshot())
    old = [{"id": "old", "url": SHARE, "detail": MISSING, "status": "error"}]
    file.write_text(json.dumps(old), encoding="utf8")
    restored = app.DownloadManager(downloads)
    assert restored.jobs["old"]["error_action"] == "xhs"
    assert "example_private" not in json.dumps(restored.snapshot())


def test_private_session_needs_each_confirmation_and_only_posts_clean_link(downloads, monkeypatch, api_env):
    url = "https://weixin.qq.com/sph/Test12"
    pasted = url + "?other=private"
    sent = []

    def send(req, timeout):
        sent.append((req.full_url, json.loads(req.data), dict(req.headers)))
        return io.BytesIO(json.dumps({"ok": True, "data": {
            "author": "speaker", "description": "test title",
            "h264_url": "https://finder.video.qq.com/a?secret=test-private",
            "h265_url": "https://example.test/unexpected.mp4",
        }}).encode())

    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=send))
    monkeypatch.setattr(app, "run_capture", lambda *a, **kw: pytest.fail("no automatic fallback"))
    credentials = api_env / "fake.txt"
    credentials.write_text("private cookie", encoding="utf-8")
    downloads._settings.update(cookie_mode="file", cookies_file=str(credentials))
    assert downloads.parse_url(pasted)["confirm_channel"]
    assert downloads.parse_url(pasted, confirmed_share=url + "2")["confirm_channel"]
    assert not sent
    response = downloads.parse_url(pasted, confirmed_share=url)
    assert response["ok"] and "test-private" not in json.dumps(response)
    assert response["url"] == url and len(response["qualities"]) == 1
    assert downloads.parse_url(url)["confirm_channel"] and len(sent) == 1
    assert sent[0][0] == "https://v.mtotech.com/api/resolve"
    assert sent[0][1] == {"url": url} and "Cookie" not in sent[0][2]
    request = dict(url=url, channel_ref=response["channel_ref"], channel_codec="h264", mode="video")
    assert not downloads.start_downloads([{**request, "url": url + "2"}])["ok"]
    started = downloads.start_downloads([request])
    job = downloads._manager.jobs[started["ids"][0]]
    cmd = downloads.build_download_cmd(job)
    assert cmd[-2:] == ["--load-info-json", "-"] and "--cookies" not in cmd and "--downloader" not in cmd
    assert "test-private" in job["_channel_info"]["url"]
    assert "test-private" not in str(cmd) + str(downloads.poll()) + (api_env / "jobs.json").read_text(encoding="utf-8")
    restored = app.DownloadManager(downloads)
    assert restored.snapshot()["jobs"][0]["error_action"] == "channel"
    assert restored.bulk_action("retry_failed") == 0
    downloads._channel_sources.clear()
    assert not downloads.start_downloads([request])["ok"]
    assert len(sent) == 1


def test_channel_limits_destination_and_rejects_unsafe_sources(monkeypatch):
    assert channels.share_url("https://channels.weixin.qq.com/finder-preview/pages/sph?id=Test12") == "https://weixin.qq.com/sph/Test12"
    for link in ("https://weixin.qq.com.evil.test/sph/x", "https://user:pw@weixin.qq.com/sph/x",
                 "https://weixin.qq.com/sph/a/b", "https://weixin.qq.com/sph/.."):
        assert not channels.share_url(link)
    assert channels._NoRedirect().redirect_request(None, None, None, None, None, None) is None
    for link in ("javascript:alert(1)", "http://finder.video.qq.com/v", "https://finder.video.qq.com@other.test/v",
                 "https://finder.video.qq.com.invalid/v", "https://127.0.0.1/v", "file:///v"):
        assert not channels._media_url(link)
    monkeypatch.setattr(channels.urllib.request, "build_opener",
                        lambda *_: SimpleNamespace(open=lambda *a, **kw: io.BytesIO(b'{"ok":false}')))
    with pytest.raises(channels.ChannelError):
        channels.resolve_public_share("https://weixin.qq.com/sph/Test12")


def test_channel_preview_uses_official_cover_once_for_the_selected_record(downloads, monkeypatch):
    from PIL import Image
    image = io.BytesIO()
    Image.new("RGB", (810, 1080), "#569144").save(image, format="JPEG")
    calls = []
    share = "https://weixin.qq.com/sph/Sample"
    cover = "https://finder.video.qq.com/cover?temporary=FAKE"

    def fetch(req, timeout):
        calls.append(req.full_url)
        if req.full_url == cover:
            assert req.data is None and "Cookie" not in req.headers
            return io.BytesIO(image.getvalue())
        return io.BytesIO(json.dumps({"ok": True, "data": {
            "h264_url": "https://finder.video.qq.com/video", "cover_url": cover,
        }}).encode())

    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    api = app.JsApiFacade(downloads)
    assert not api.channel_preview("https://example.test/not-a-reference")
    assert not calls
    info = api.parse_url(share, "explicit-request", None, share)
    assert "temporary" not in json.dumps(info)
    ref = info["channel_ref"]
    preview = api.channel_preview(ref)
    assert preview.startswith("data:image/jpeg;base64,")
    with Image.open(io.BytesIO(base64.b64decode(preview.split(",")[1], validate=True))) as decoded:
        assert decoded.size == (540, 720)
        decoded.verify()
    assert api.channel_preview(ref) == preview
    assert calls == ["https://v.mtotech.com/api/resolve", cover]
    downloads._channel_sources[ref] = (time.monotonic() - 1, share, {})
    assert api.channel_preview(ref) == ""
    assert len(calls) == 2


def test_preview_can_retry_after_temporary_failure_without_submitting_share(downloads, monkeypatch):
    record = {"id": "demo"}
    downloads._channel_sources["ref"] = (time.monotonic() + 10, "demo", record)
    attempts = iter(["", "data:image/jpeg;base64,/9j/AA=="])
    monkeypatch.setattr(channels, "preview_image", lambda *a: next(attempts))
    monkeypatch.setattr(channels, "resolve_public_share", lambda *a: pytest.fail("unexpected external request"))
    assert downloads.channel_preview("ref") == ""
    assert downloads.channel_preview("ref").startswith("data:image/jpeg;")
    assert downloads.channel_preview("ref") == record["preview"]


@pytest.mark.parametrize("newer", [False, True])
def test_late_login_start_cannot_reopen_after_cancel_or_supersede_newer_login(dummy_api, monkeypatch, newer):
    dummy_api._window = object()
    dummy_api._platforms = {"groups": [{"items": [
        {"name": name, "login_url": "https://example.test/login"} for name in ("A", "B")
    ]}]}
    entered, resume = threading.Event(), threading.Event()
    launches, responses = [], []

    def baseline(platform):
        if platform == "A":
            entered.set()
            resume.wait(4)
        return {}

    def fake_launch(cmd, **kw):
        launches.append(cmd[0])
        return object()

    monkeypatch.setattr(dummy_api, "_ensure_login_baseline", baseline)
    monkeypatch.setattr(dummy_api, "_login_monitor", lambda *_: None)
    monkeypatch.setattr(app, "_pick_port", lambda: 12345)
    monkeypatch.setattr(app, "_login_helper_cmd", lambda url, port, name, folder: [name])
    monkeypatch.setattr(app.subprocess, "Popen", fake_launch)
    thread = threading.Thread(target=lambda: responses.append(dummy_api.embedded_login_start("A")))
    thread.start()
    try:
        assert entered.wait(2)
        if newer:
            assert dummy_api.embedded_login_start("B")["ok"]
        else:
            dummy_api.embedded_login_cancel()
    finally:
        resume.set()
        thread.join(3)
    assert not thread.is_alive() and responses[0]["code"] == "canceled"
    assert launches == (["B"] if newer else [])
    assert (dummy_api._login_state or {}).get("platform") == ("B" if newer else None)


def test_invalid_poster_falls_back_to_a_bounded_video_read_without_resolving_again(monkeypatch):
    from PIL import Image
    image = io.BytesIO()
    Image.new("RGB", (32, 48), "blue").save(image, format="JPEG")
    for bad in ("file:///bad", "https://qpic.cn.test/1", "https://qpic.cn@elsewhere.test/x",
                "https://127.0.0.1/cover", "https://finder.video.qq.com.bad/a"):
        assert not channels._cover_url(bad)
    assert channels._cover_url("http://wx.qpic.cn/test") == "https://wx.qpic.cn/test"
    seen = []
    def fetch(req, timeout):
        seen.append(req.full_url)
        if "qpic.cn" in req.full_url:
            return io.BytesIO(b"not an image")
        assert req.headers["Range"] == "bytes=0-2097151"
        return io.BytesIO(b"....ftyp" + b"x" * 2100000)

    def frame(cmd, **kw):
        assert "pipe:0" in cmd and not any("https" in a for a in cmd)
        assert len(kw["input"]) == 2 * 1024 * 1024
        return SimpleNamespace(stdout=image.getvalue())

    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    monkeypatch.setattr(channels.subprocess, "run", frame)
    data = {"cover": "https://wx.qpic.cn/bad", "sources": {"h264": "https://finder.video.qq.com/test"}}
    assert channels.preview_image(data, "ffmpeg.exe").startswith("data:image/jpeg;base64,")
    assert seen == [data["cover"], data["sources"]["h264"]]
    monkeypatch.setattr(channels, "_read_preview", lambda *a, **kw: b"bad")
    assert not channels.preview_image(data, "ffmpeg.exe")


def test_archive_ignores_renamed_title_but_not_different_outputs(downloads, api_env):
    spec = dict(url="https://example.test/video/7?tracking=a", extractor="Example", media_id="7",
                title="first", selector="best", mode="video")
    mgr = downloads._manager
    jid = downloads.start_downloads([spec])["ids"][0]
    other = dict(spec, title="renamed", url="https://example.test/video/7?tracking=b")
    assert downloads.start_downloads([other])["skipped_existing"] == 1
    file = api_env / "out" / "first.mp4"
    file.parent.mkdir()
    file.write_bytes(b"unchanged")
    mgr._completed_files().remember(mgr.jobs[jid]["download_key"], file, file.parent)
    mgr.jobs[jid].update(status="done", filepath=str(file))
    mgr.clear_finished()
    downloads._manager = app.DownloadManager(downloads)
    assert downloads.start_downloads([other])["skipped_existing"] == 1
    for opt in ({"mode": "audio"}, {"sections": "00:10-00:12"}, {"editing": True}, {"selector": "small"}):
        assert downloads.start_downloads([{**other, **opt}])["ids"]
    assert "tracking" not in (api_env / "completed-files.json").read_text(encoding="utf-8")
    file.rename(file.with_suffix(".moved"))
    assert downloads.start_downloads([other])["ids"]
    extra = downloads.start_downloads([{**other, "skip_existing": False}])["ids"][0]
    assert downloads._manager.jobs[extra]["copy_suffix"]


def test_chapters_preserve_milliseconds_and_are_safe_in_output(downloads):
    info = {"id": "abc", "duration": 6, "chapters": [
        {"start_time": 0, "title": "A"}, {"start_time": 2.375, "title": "B"}, None,
        {"start_time": 3, "end_time": 1}, {"start_time": 4, "title": "C"},
    ]}
    parsed = downloads._parse_video(info, "https://example.test/abc")
    assert parsed["chapters"][0]["sections"] == "00:00:00-00:00:02.375"
    assert parsed["chapters"][-1]["sections"] == "00:00:04-00:00:06"
    for ch in parsed["chapters"]:
        assert app._parse_sections_strict(ch["sections"]) == ch["sections"]
    cmd = downloads.build_download_cmd(dict(url=parsed["url"], mode="video", chapter="01 ../bad:%(title)s",
                                             sections=parsed["chapters"][0]["sections"], editing=True, height=720))
    assert cmd[cmd.index("--download-sections") + 1].endswith("02.375")
    template = cmd[cmd.index("-o") + 1]
    assert "剪辑" in template and ".." not in template and "/" not in template and template.count("%(title)") == 1
    assert "--remux-video" in cmd and "vcodec:h264" in cmd[cmd.index("-S") + 1]
    assert "720" in cmd[cmd.index("-f") + 1]


def test_jump_to_higher_episode_numbers_without_loading_preceding_pages(downloads, monkeypatch):
    seen = []
    def capture(args, **kwargs):
        seen.append(args)
        return 0, json.dumps({"_type": "playlist", "playlist_count": 600, "entries": [
            {"url": "https://example.test/101"}, None, {"url": "https://example.test/400"}]})
    monkeypatch.setattr(app, "run_capture", capture)
    res = downloads.parse_url("https://example.test/list", episode_range="101-102，400")
    assert [e["index"] for e in res["entries"]] == [101, 400]
    assert "--playlist-end" not in seen[0] and seen[0][seen[0].index("--playlist-items") + 1] == "101,102,400"
    for bad in ("0-4", "101-x", "1-1000000", "-1", "101:300"):
        assert not downloads.parse_url("https://example.test/list", episode_range=bad)["ok"]
    assert len(seen) == 1


def test_reservation_does_not_hold_queue_and_survives_restart(downloads):
    when = int(time.time()) + 600
    item = dict(url="https://example.test/live", mode="video", is_live=True, wait_live=True, scheduled_at=when)
    mgr = downloads._manager
    future = downloads.start_downloads([item])["ids"][0]
    assert downloads.start_downloads([item])["skipped_existing"] == 1
    now = downloads.start_downloads([dict(url="https://example.test/ordinary")])["ids"][0]
    assert mgr._next_due_locked(time.time()) == now
    assert mgr._next_due_locked(when - 1) is None
    mgr.pause_all_for_exit()
    restored = app.DownloadManager(downloads)
    assert restored._next_due_locked(when - 1) is None
    assert restored._next_due_locked(when) == future
    cmd = downloads.build_download_cmd(restored.jobs[future])
    assert "--wait-for-video" in cmd and "--downloader" not in cmd
    assert "--wait-for-video" not in downloads.build_download_cmd(dict(url=item["url"], is_live=True))
    restored.cancel_job(future)
    assert restored.jobs[future]["status"] == "canceled"
    assert not downloads.start_downloads([{**item, "scheduled_at": "invalid"}])["ok"]


def test_equivalent_clip_times_and_retry_do_not_create_concurrent_writers(downloads):
    url = "https://example.test/a"
    specs = [dict(url=url, sections=s) for s in
             ("00:01-00:03", "0:01-0:03", "00:00:01-00:00:03", "00:01.0-00:03.000")]
    result = downloads.start_downloads(specs)
    assert len(result["ids"]) == 1 and result["skipped_existing"] == 3
    mgr = downloads._manager
    original = result["ids"][0]
    mgr.jobs[original].update(status="error", retrying=False)
    mgr.pending.clear()
    replacement = downloads.start_downloads(specs[:1])["ids"][0]
    assert not mgr.resume_job(original)
    assert mgr.bulk_action("retry_failed") == 0
    assert list(mgr.pending) == [replacement]
    copy_id = downloads.start_downloads([{**specs[0], "skip_existing": False}])["ids"][0]
    assert mgr.pause_job(copy_id) and mgr.resume_job(copy_id)
    assert mgr.jobs[copy_id]["copy_suffix"]


def test_output_choices_survive_pref_changes_and_restart_without_credentials(downloads, api_env):
    dest = downloads._settings["output_dir"]
    downloads._settings.update(audio_format="mp3", sub_langs="en", proxy="http://internal:FAKE_PASSWORD@localhost")
    jid = downloads.start_downloads([dict(url="https://example.test/song", mode="audio")])["ids"][0]
    downloads._settings.update(audio_format="m4a", output_dir=str(api_env / "elsewhere"), proxy="")
    restored = app.DownloadManager(downloads)
    job = restored.jobs[jid]
    cmd = downloads.build_download_cmd(job)
    assert cmd[cmd.index("--audio-format") + 1] == "mp3" and cmd[cmd.index("-P") + 1] == dest
    assert choices.download_key(job, downloads._settings) == job["download_key"]
    assert "FAKE_PASSWORD" not in (api_env / "jobs.json").read_text(encoding="utf8")
    assert "output_options" not in restored.snapshot()["jobs"][0]


def test_history_sharing_violation_retries_then_reports_unsaved_batch(downloads, monkeypatch):
    real = app.os.replace
    attempts = []

    def intermittent(src, dest):
        attempts.append(dest)
        if len(attempts) < 3:
            raise PermissionError("busy")
        return real(src, dest)

    monkeypatch.setattr(app.os, "replace", intermittent)
    item = {"url": "https://example.test/test1"}
    assert not downloads.start_downloads([item]).get("warning")
    assert len(attempts) == 3
    monkeypatch.setattr(app.os, "replace", lambda *_: (_ for _ in ()).throw(PermissionError("busy")))
    result = downloads.start_downloads([{"url": "https://example.test/test2"}])
    assert result["ok"] and result["warning"] and len(downloads.poll()["jobs"]) == 2
