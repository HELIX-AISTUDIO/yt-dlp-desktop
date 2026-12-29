import json
import threading
import time
from types import SimpleNamespace

import pytest

import app
from core.floating import Session, anchor, placement, snapped, video_spec


def test_snap_monitors_relative_height_and_missing_screen():
    screens = [dict(left=0, top=0, right=1920, bottom=1040),
               dict(left=-1280, top=-120, right=0, bottom=900)]
    pos = snapped(screens, -1200, 50, 62)
    assert pos["monitor"] == 1 and pos["edge"] == "left"
    assert anchor(screens, pos, 62, 62) == (-1280, 19)
    assert anchor(screens, pos, 240, 62) == (-1280, 19)
    assert anchor(screens[:1], pos, 240, 62)[0] == 0
    right = snapped(screens, 1910, 2400, 62)
    assert anchor(screens, right, 240, 62) == (1680, 978)
    assert anchor(screens, placement(None), 62, 62) == (1858, 489)
    assert placement({"height": "bad", "monitor": []}) == placement({})


def test_persistent_edge_preferences_and_disable_by_tray(dummy_api, api_env, monkeypatch):
    monkeypatch.setattr(app, "_restrict_acl", lambda *_: None)
    syncs = []
    dummy_api._edge = SimpleNamespace(sync=lambda: syncs.append(True))
    assert dummy_api.poll()["floating_enabled"]
    pos = placement({"edge": "left", "height": 280})
    assert dummy_api.save_settings({"floating_position": pos})["ok"]
    dummy_api._set_floating(False)
    assert not dummy_api.poll()["floating_enabled"] and syncs
    saved = json.loads((api_env / "settings.json").read_text("utf8"))
    assert saved["floating_position"] == pos and not saved["floating_enabled"]
    dummy_api._set_floating(True)
    assert dummy_api._settings["floating_position"] == pos


def test_hover_no_network_handle_multiple_and_changed_input(dummy_api, monkeypatch):
    data = ["抖音分享 https://v.douyin.com/sample/"]
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: data[0])
    called = []
    dummy_api.parse_url = lambda *a, **kw: called.append(a)
    orb = Session(dummy_api)
    orb.scan(1)
    assert orb.url and not called
    data[0] = "新复制 https://xhslink.com/o/demo"
    orb.action(2)
    assert "xhslink" in orb.url and not called
    data[0] += " https://v.douyin.com/another/"
    orb.scan(3)
    orb.action(3)
    assert not called and not orb.url and "一条" in orb.label
    dummy_api._settings["clipboard_watch"] = False
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: pytest.fail("read while disabled"))
    orb.scan(4)
    assert orb.state == "off"


def test_single_video_preferred_quality_and_references():
    info = dict(kind="video", url="https://example.test/video", note_ref="abc", media_id="v",
                qualities=[dict(selector="hq",height=2160), dict(selector="low",height=720)])
    spec = video_spec(info, "1080")
    assert spec["note_ref"] == "abc" and spec["selector"] == "low"
    assert spec["mode"] == "video" and spec["skip_existing"]
    assert video_spec(dict(info, is_live=True), "best") is None
    assert video_spec(dict(info, kind="playlist"), "best") is None


def test_channel_needs_second_click_and_no_duplicate_submission(dummy_api, monkeypatch):
    link = "https://weixin.qq.com/sph/Example"
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: link + "?extra=ignored")
    calls, queue = [], []
    def parse(url, token, confirmed_share=None):
        calls.append(confirmed_share)
        return dict(ok=True, kind="video", url=link, channel_ref="test-ref",
                    qualities=[dict(channel_codec="h264", selector="b")])
    dummy_api.parse_url = parse
    dummy_api.start_downloads = lambda items: queue.extend(items) or {"ok": True, "ids": ["one"]}
    dummy_api._manager = SimpleNamespace(lock=threading.Lock(), jobs={"one": {"status":"running","percent":42}})
    orb = Session(dummy_api)
    orb.scan(1)
    orb.action(1)
    assert orb.state == "confirm" and not calls
    orb.leave()
    orb.scan(1)
    orb.action(1)
    assert not calls
    orb.action(1)
    orb.action(1)
    orb.leave()  # The ball collapses while the confirmed request finishes.
    for _ in range(100):
        orb.tick()
        if queue:
            break
        time.sleep(.01)
    assert calls == [link] and len(queue) == 1
    assert queue[0]["channel_ref"] == "test-ref" and queue[0]["channel_codec"] == "h264"
    assert orb.percent == 42 and orb.state == "running"
    assert not dummy_api.clipboard_peek()["ok"]
    assert dummy_api._settings["handled_urls"] == []
    orb.hide()
    assert orb.jid == "one"
    dummy_api._manager.jobs["one"].update(status="done",filepath="sample.mp4")
    orb.tick()
    assert orb.state == "done" and not orb.jid


def test_closing_during_lookup_drops_late_result(dummy_api, monkeypatch):
    event = threading.Event()
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: "https://v.douyin.com/testing/")
    dummy_api.start_downloads = lambda items: pytest.fail("queued after close")
    dummy_api.parse_url = lambda *a, **kw: event.wait(1) and dict(
        ok=True,kind="video",url=a[0],qualities=[dict(selector="b")])
    orb = Session(dummy_api)
    orb.scan(4)
    orb.action(4)
    orb.hide()
    event.set()
    for _ in range(100):
        if not orb.results.empty():
            break
        time.sleep(.01)
    assert not orb.results.empty()
    orb.tick()
    assert not orb.jid and orb.state == "idle"


@pytest.mark.skipif(app.os.name != "nt", reason="Windows layered window")
def test_hidden_hwnd_hit_test_hover_and_menu(dummy_api, monkeypatch):
    import ctypes as ct
    from core import floating_win as fw

    events = []
    current = [(-10000, -10000)]
    monkeypatch.setattr(fw, "_cursor", lambda: current[0])
    monkeypatch.setattr(fw, "_sequence", lambda: 7)
    monkeypatch.setattr(app, "_read_clipboard_text", lambda: events.append("read") or "https://v.douyin.com/demo/")
    monkeypatch.setattr(app, "_restrict_acl", lambda _: None)
    old_dpi = None
    if hasattr(fw.U, "SetThreadDpiAwarenessContext"):
        dpi = fw._fn(fw.U, "SetThreadDpiAwarenessContext", fw.ptr, fw.ptr)
        old_dpi = dpi(fw.ptr(-4))
    errors = []
    win = fw.EdgeWindow(dummy_api, lambda *args: errors.append(args), hidden=True)
    dummy_api._edge = win
    send = fw._fn(fw.U, "SendMessageW", fw.integer, fw.ptr, fw.w.UINT, fw.w.WPARAM, fw.w.LPARAM)

    def wait(condition):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and not condition():
            time.sleep(.02)
        assert condition(), (win.frame, errors)

    def hit(x, y):
        return send(win.hwnd, 0x84, 0, (x & 0xffff) | ((y & 0xffff) << 16))

    try:
        win.thread.start()
        wait(lambda: win.frame is not None)
        assert not fw.U.IsWindowVisible(ct.c_void_p(win.hwnd)) and not events
        h = win.frame[3]
        current[0] = win.x+h//2, win.y+h//2
        assert hit(*current[0]) == 1 and hit(win.x, win.y) == -1
        fw._post(win.hwnd, fw.MOVE, 0, 0)
        wait(lambda: win.frame[5] == "ready" and win.amount == 1)
        assert events == ["read"]
        assert hit(win.x+h//2, win.y+h//2) == 1
        current[0] = (-10000, -10000)
        wait(lambda: not win.tracking)
        assert win.amount == 0 and not win.session.url
        monkeypatch.setattr(fw, "_popup", lambda *args: 0)
        send(win.hwnd, fw.RIGHT_UP, 0, 0)
        assert win.visible and dummy_api._settings["floating_enabled"]
        monkeypatch.setattr(fw, "_popup", lambda *args: 3)
        send(win.hwnd, fw.RIGHT_UP, 0, 0)
        assert win.pos["edge"] == "left"
        monkeypatch.setattr(fw, "_popup", lambda *args: 5)
        send(win.hwnd, fw.RIGHT_UP, 0, 0)
        wait(lambda: not win.visible)
        dummy_api._set_floating(True)
        wait(lambda: win.visible)
        assert not errors
    finally:
        win.stop()
        win.thread.join(2)
        if old_dpi:
            dpi(old_dpi)
    assert not win.thread.is_alive()


def test_capsule_ink_alpha_and_reversible_growth():
    from core.floating_art import artwork, dimensions, ease

    samples = [ease(i / 10) for i in range(11)]
    assert samples[0] == 0 and samples[-1] == 1
    assert samples == sorted(samples)
    assert samples[1] < .05 and samples[-2] > .95
    for scale in (1, 1.5, 2):
        for edge in ("left", "right"):
            for amount in (0, .35, .75, 1):
                im = artwork(scale, edge, amount, "ready", "抖音链接")
                assert im.size == dimensions(scale, amount)
                r, g, b, alpha = im.getpixel((im.width // 2, round(12*scale)))
                if amount == 1:
                    assert max(r, g, b) < 20 and 170 <= alpha <= 176
                if amount == 0:
                    assert max(r, g, b) < 35
                    assert im.getpixel((im.width // 2, im.height // 2))[:3] == (255, 255, 255)


def test_expanded_caption_uses_space_between_logo_and_action(monkeypatch):
    from core.floating_art import ImageDraw, artwork

    captions = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        captions.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    for scale in (1, 1.5, 2):
        for label in ("抖音链接", "62%  4.2 MB/s", "确认发送至 MTO", "下载完成"):
            artwork(scale, "right", 1, "ready", label)
            assert captions[-1] == label


def test_action_is_stationary_before_open_finishes_and_can_reverse():
    from core.floating_art import ACTION_START, action_x, advance, dimensions

    pos, velocity = advance(0, 0, True, .135)
    assert ACTION_START < pos < 1
    for scale in (1, 1.25, 1.5, 2):
        for edge in ("left", "right"):
            def center(amount):
                width, _ = dimensions(scale, amount)
                return (0 if edge == "left" else 1920 - width) + action_x(scale, edge, width)
            assert center(pos) == center(1)
    closing, velocity = advance(pos, velocity, False, .075)
    reverse, velocity = advance(closing, velocity, True, .001)
    assert 0 < closing < pos and abs(reverse - closing) < .02
    assert advance(reverse, velocity, True, .4)[0] == 1


@pytest.mark.skipif(app.os.name != "nt", reason="Windows button input")
@pytest.mark.parametrize("edge", ["left", "right"])
def test_press_during_growth_does_not_drag_or_submit_twice(monkeypatch, edge):
    from core import floating_win as fw

    calls = []
    win = fw.EdgeWindow(SimpleNamespace(_settings={}), None)
    win.pos["edge"] = edge
    win.scale = 1.5
    win.session = SimpleNamespace(state="ready", sequence=5, action=calls.append)
    monkeypatch.setattr(win, "_tick", lambda: None)
    monkeypatch.setattr(fw, "_capture", lambda _: None)
    monkeypatch.setattr(fw, "U", SimpleNamespace(ReleaseCapture=lambda: None))
    monkeypatch.setattr(fw, "_sequence", lambda: 5)
    win.amount = .96
    width, height = fw.dimensions(win.scale, win.amount)
    win.x = 0 if edge == "left" else 1920 - width
    x = win.x + fw.action_x(win.scale, edge, width)
    y = height // 2
    win._pointer(fw.DOWN, x, y)
    win.amount = 1
    win.x = 0 if edge == "left" else 1920 - fw.dimensions(win.scale, 1)[0]
    win._pointer(fw.MOVE, x + 10, y)
    assert not win.dragging
    win._pointer(fw.UP, x + 10, y)
    assert calls == [5]
    win._pointer(fw.DOWN, x, y)
    win._pointer(fw.UP, x, y + height)
    assert calls == [5]


def test_floating_brand_white_on_black_with_charcoal_glass():
    from PIL import Image
    from core.floating_art import artwork

    for side in ("left", "right"):
        for amount in (0, .3, .8, 1):
            im = artwork(2, side, amount, "ready", "抖音链接")
            x = 62 if side == "left" else im.width - 62
            badge = im.crop((x-32, 30, x+32, 94))
            colors = badge.getcolors(4096)
            assert sum(n for n, (r, g, b, _) in colors if min(r, g, b) > 220) > 400
            assert sum(n for n, (r, g, b, _) in colors if max(r, g, b) < 32) > 800
            bg = Image.new("RGBA", im.size, "#f5f6f8")
            bg.alpha_composite(im)
            sample = bg.getpixel((x, 20))[:3]
            assert all(abs(a-b) <= 2 for a, b in zip(sample, (86, 87, 89)))


@pytest.mark.parametrize("state", ["idle", "ready", "running", "paused", "done", "retry", "error", "confirm"])
def test_monochrome_action_in_every_state(state):
    from core.floating_art import artwork
    for hot, pressed in ((0, False), (1, False), (1, True)):
        im = artwork(1.5, "right", 1, state, "62%  4.2 MB/s", 62, hot, pressed)
        r, g, b, _ = im.split()
        assert r.tobytes() == g.tobytes() == b.tobytes()
