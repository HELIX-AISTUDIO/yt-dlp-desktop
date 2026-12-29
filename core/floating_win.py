"""Non-activating, per-pixel alpha Windows edge widget. No browser or global input hooks."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as w
import threading
import time

from core.floating import Session, anchor, placement, snapped
from core.floating_art import ACTION_RADIUS, ACTION_START, HEIGHT, PAD, action_x, advance, artwork, dimensions, ease
from core.win32 import _get_monitor_work_areas

U = ct.WinDLL("user32", use_last_error=True)
G = ct.WinDLL("gdi32", use_last_error=True)
ptr = ct.c_void_p
integer = ct.c_ssize_t
callback = ct.WINFUNCTYPE(integer, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
SYNC, TIMER, DISPLAY, DPI = 0x8001, 0x113, 0x7E, 0x02E0
MOVE, DOWN, UP, RIGHT_UP = 0x200, 0x201, 0x202, 0x205
CLOSE, DESTROY, MOUSEACTIVATE, CAPTURECHANGED = 0x10, 2, 0x21, 0x215


def _fn(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


_create = _fn(U, "CreateWindowExW", ptr, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
              ct.c_int, ct.c_int, ct.c_int, ct.c_int, ptr, ptr, ptr, ptr)
_subclass = _fn(U, "SetWindowLongPtrW", ptr, ptr, ct.c_int, ptr)
_previous = _fn(U, "CallWindowProcW", integer, ptr, ptr, w.UINT, w.WPARAM, w.LPARAM)
_post = _fn(U, "PostMessageW", w.BOOL, ptr, w.UINT, w.WPARAM, w.LPARAM)
_show = _fn(U, "ShowWindow", w.BOOL, ptr, ct.c_int)
_destroy = _fn(U, "DestroyWindow", w.BOOL, ptr)
_capture = _fn(U, "SetCapture", ptr, ptr)
_timer = _fn(U, "SetTimer", ct.c_size_t, ptr, ct.c_size_t, w.UINT, ptr)
_kill = _fn(U, "KillTimer", w.BOOL, ptr, ct.c_size_t)
_sequence = _fn(U, "GetClipboardSequenceNumber", w.DWORD)
_move = _fn(U, "SetWindowPos", w.BOOL, ptr, ptr, ct.c_int, ct.c_int, ct.c_int, ct.c_int, w.UINT)
_menu = _fn(U, "CreatePopupMenu", ptr)
_append = _fn(U, "AppendMenuW", w.BOOL, ptr, w.UINT, ct.c_size_t, w.LPCWSTR)
_popup = _fn(U, "TrackPopupMenu", w.UINT, ptr, w.UINT, ct.c_int, ct.c_int, ct.c_int, ptr, ptr)
_del_menu = _fn(U, "DestroyMenu", w.BOOL, ptr)
_dc = _fn(G, "CreateCompatibleDC", ptr, ptr)
_delete_dc = _fn(G, "DeleteDC", w.BOOL, ptr)
_dib = _fn(G, "CreateDIBSection", ptr, ptr, ptr, w.UINT, ptr, ptr, w.DWORD)
_select = _fn(G, "SelectObject", ptr, ptr, ptr)
_delete = _fn(G, "DeleteObject", w.BOOL, ptr)
_update = _fn(U, "UpdateLayeredWindow", w.BOOL, ptr, ptr, ptr, ptr, ptr, ptr, w.DWORD, ptr, w.DWORD)


def _paint(hwnd, image, x, y):
    width, height = image.size
    pixels = image.convert("RGBa").tobytes("raw", "BGRa")
    # BITMAPINFOHEADER: top-down 32-bit BGRA, BI_RGB.
    header = (ct.c_int32 * 10)(40, width, -height, (32 << 16) | 1)
    address = ptr()
    dc = _dc(None)
    bitmap = _dib(dc, header, 0, ct.byref(address), None, 0)
    old = None
    try:
        if not (dc and bitmap and address.value):
            raise ct.WinError(ct.get_last_error())
        ct.memmove(address, pixels, len(pixels))
        old = _select(dc, bitmap)
        blend = (ct.c_ubyte * 4)(0, 0, 255, 1)
        ok = _update(hwnd, None, ct.byref(w.POINT(x,y)), ct.byref(w.SIZE(width,height)),
                     dc, ct.byref(w.POINT(0,0)), 0, blend, 2)
        if not ok:
            raise ct.WinError(ct.get_last_error())
    finally:
        if old:
            _select(dc, old)
        if bitmap:
            _delete(bitmap)
        _delete_dc(dc)


def _cursor():
    point = w.POINT()
    U.GetCursorPos(ct.byref(point))
    return point.x, point.y


class EdgeWindow:
    def __init__(self, api, log, *, hidden=False):
        self.api, self.log = api, log
        self.hidden = hidden
        self.session = Session(api)
        self.hwnd = None
        self.visible = self.tracking = self.dragging = self.in_menu = self.stopped = False
        self.velocity = self.amount = self.interval = 0
        self.outside_since = None
        self.glide = None
        self.hover = 0.
        self.over = False
        self.motion = True
        self.press = self.frame = None
        self.x = self.y = 0
        self.scale = 1
        self.pos = placement(api._settings.get("floating_position"))
        self.thread = threading.Thread(target=self._loop, name="yt-dlp edge", daemon=True)

    def sync(self):
        if self.hwnd:
            _post(self.hwnd, SYNC, 0, 0)

    def stop(self):
        self.stopped = True
        if self.hwnd:
            _post(self.hwnd, CLOSE, 0, 0)

    def _loop(self):
        try:
            if hasattr(U, "SetThreadDpiAwarenessContext"):
                U.SetThreadDpiAwarenessContext(ptr(-4))
            enabled = w.BOOL()
            if U.SystemParametersInfoW(0x1042, 0, ct.byref(enabled), 0):
                self.motion = bool(enabled.value)
            self.areas = _get_monitor_work_areas()
            if not self.areas:
                return
            # WS_EX_LAYERED | NOACTIVATE | TOOLWINDOW | TOPMOST; WS_POPUP.
            hwnd = _create(0x08080088, "STATIC", "HELIX · 单条下载", 0x80000000,
                           0, 0, 1, 1, None, None, None, None)
            if not hwnd:
                raise ct.WinError(ct.get_last_error())
            handler = callback(self._message)
            self.prev = _subclass(hwnd, -4, handler)
            if not self.prev:
                _destroy(hwnd)
                raise ct.WinError(ct.get_last_error())
            self.hwnd = hwnd
            if self.stopped:
                _destroy(hwnd)
                return
            self.sync()
            msg = w.MSG()
            while U.GetMessageW(ct.byref(msg), None, 0, 0) > 0:
                U.TranslateMessage(ct.byref(msg))
                U.DispatchMessageW(ct.byref(msg))
        except Exception as exc:
            self.log("floating window:", type(exc).__name__, getattr(exc, "winerror", ""))
        finally:
            self.hwnd = None

    def _interval(self, ms):
        if self.interval == ms:
            return
        self.interval = ms
        if ms:
            _timer(self.hwnd, 1, ms, None)
        else:
            _kill(self.hwnd, 1)

    def _message(self, hwnd, msg, wp, lp):
        try:
            if msg == DESTROY:
                U.PostQuitMessage(0)
                return 0
            if msg == CLOSE:
                self._interval(0)
                _destroy(hwnd)
                return 0
            if msg == 0x84:  # WM_NCHITTEST: STATIC otherwise passes even the center through.
                x, y = ct.c_short(lp & 0xffff).value, ct.c_short((lp >> 16) & 0xffff).value
                return 1 if self._inside(x, y) else -1  # HTCLIENT / HTTRANSPARENT
            if msg == MOUSEACTIVATE:
                return 3  # MA_NOACTIVATE
            if msg in (SYNC, DISPLAY, DPI):
                if msg == DISPLAY:
                    self.areas = _get_monitor_work_areas() or self.areas
                if msg == DPI:
                    self.scale = (wp & 65535) / 96
                    self.sync()
                    return 0
                if not self.api._settings.get("floating_enabled", True):
                    self.visible = False
                    self._interval(0)
                    _show(hwnd, 0)
                    self.session.hide()
                    return 0
                if msg == SYNC and not self.dragging:
                    self.pos = placement(self.api._settings.get("floating_position"))
                if not self.visible:
                    self.visible = True
                    self.tracking = self.dragging = False
                    self.press = None
                    self.velocity = self.amount = self.hover = 0
                    self.glide = None
                    self.frame = None
                    if hasattr(U, "GetDpiForWindow"):
                        self.scale = (U.GetDpiForWindow(ptr(hwnd)) or 96) / 96
                    self._tick()
                    if not self.hidden:
                        _show(hwnd, 4)  # SW_SHOWNOACTIVATE
                elif not self.dragging:
                    self._tick()
                return 0
            if not self.visible or self.in_menu:
                return _previous(self.prev, hwnd, msg, wp, lp)
            if msg == TIMER:
                self._tick()
                return 0
            if msg == RIGHT_UP:
                self._context(*_cursor())
                return 0
            if msg in (DOWN, MOVE, UP):
                self._pointer(msg, *_cursor())
                return 0
            if msg == CAPTURECHANGED and self.press:
                self.dragging = False
                self.press = None
                self._tick()
        except Exception as exc:
            self.log("floating event:", type(exc).__name__, getattr(exc, "winerror", ""))
            self._interval(0)
            return 0
        return _previous(self.prev, hwnd, msg, wp, lp)

    def _inside(self, x, y):
        width, height = dimensions(self.scale, self.amount)
        dx = max(height/2 - (x-self.x), x-self.x-width+height/2, 0)
        return dx**2 + (y-self.y-height/2)**2 <= (height/2 - PAD*self.scale)**2

    def _hit(self, x, y):
        width, height = dimensions(self.scale, self.amount)
        cx = action_x(self.scale, self.pos["edge"], width)
        return (self.amount >= ACTION_START and self.session.state not in ("idle", "parsing")
                and (x-self.x-cx)**2+(y-self.y-height//2)**2 <= (ACTION_RADIUS*self.scale)**2)

    def _pointer(self, msg, x, y):
        if self.glide and msg != DOWN:
            return
        if msg == DOWN:
            self.glide = None
            self.press = x, y, self.x, self.y, self._hit(x,y), self.session.sequence, self.session.state
            _capture(self.hwnd)
        elif msg == MOVE and self.press:
            sx, sy, bx, by = self.press[:4]
            if not self.press[4] and (self.dragging or max(abs(x-sx),abs(y-sy)) > 4*self.scale):
                self.dragging = True
                self._interval(0)
                self.x, self.y = bx+x-sx, by+y-sy
                _move(self.hwnd, None, self.x, self.y, 0, 0, 0x15)
                return
        elif msg == UP and self.press:
            _, _, _, _, on_button, sequence, state = self.press
            self.press = None
            U.ReleaseCapture()
            if self.dragging:
                self.dragging = False
                self._snap(snapped(self.areas, x, y, round(HEIGHT*self.scale)))
                return
            if (on_button and self._hit(x,y) and state == self.session.state
                    and sequence == self.session.sequence):
                self.session.action(_sequence())
        if not self.tracking:
            self.tracking = True
            self.outside_since = None
            self.last_frame = time.monotonic()
        self._tick()

    def _snap(self, pos):
        width, height = dimensions(self.scale, self.amount)
        # Start at the current logo center even if released while the pill is open.
        x = self.x + (width-height if self.pos["edge"] == "right" else 0)
        self.glide = (time.monotonic(), x, self.y) if self.motion else None
        self.pos = pos
        self.tracking = False
        self.velocity = self.amount = self.hover = 0
        self.session.leave()
        self.frame = None
        self._tick()
        self.api.save_settings({"floating_position": pos})

    def _context(self, x, y):
        m = _menu()
        if not m:
            return
        self.in_menu = True
        try:
            _append(m, 0, 1, "显示主窗口")
            _append(m, 0, 2, "打开下载文件夹")
            _append(m, 0x800, 0, None)
            _append(m, 8 if self.pos["edge"] == "left" else 0, 3, "吸附到左侧")
            _append(m, 8 if self.pos["edge"] == "right" else 0, 4, "吸附到右侧")
            _append(m, 0x800, 0, None)
            _append(m, 0, 5, "关闭悬浮窗")
            choice = _popup(m, 0x102, x, y, 0, self.hwnd, None)  # TPM_RETURNCMD
        finally:
            _del_menu(m)
            self.in_menu = False
        if choice == 1:
            self.api._show_main()
        elif choice == 2:
            self.api.open_output_dir()
        elif choice in (3,4):
            self._snap(dict(self.pos, edge="left" if choice == 3 else "right"))
        elif choice == 5:
            self.api._set_floating(False)
        self.sync()

    def _tick(self):
        if self.dragging or self.in_menu or not self.visible:
            return
        s = self.session
        if self.api._quitting:
            self.stop()
            return
        s.tick()
        now = time.monotonic()
        settling = False
        if self.tracking:
            x, y = _cursor()
            inside = self._inside(x, y)
            if inside or self.press:
                self.outside_since = None
            elif self.outside_since is None:
                self.outside_since = now
            # Only hold a revealed pill. A quick fly-by must not complete an unwanted open.
            expand = self.outside_since is None or (
                self.amount >= ACTION_START and now-self.outside_since < .135)
            dt = max(0, now-self.last_frame)
            self.last_frame = now
            if self.motion:
                self.amount, self.velocity = advance(self.amount, self.velocity, expand, dt)
            else:
                self.amount, self.velocity = float(expand), 0.
            if not expand and self.amount == 0:
                self.tracking = False
                s.leave()
            elif inside and self.amount >= .55 and not self.press:
                s.scan(_sequence())
            over = self._hit(x,y)
            if self.over != over:
                self.over = over
                dt = min(.012, dt)
            step = dt/.075 if self.motion else 1
            self.hover += max(-step, min(step, over-self.hover))
            settling = abs(self.hover-over) > .001 or (not inside and self.amount > 0)
        hot = round(ease(self.hover), 2)
        pressed = bool(self.press and self.press[4] and self._hit(*_cursor()))
        width, height = dimensions(self.scale, self.amount)
        self.x, self.y = anchor(self.areas, self.pos, width, height)
        if self.glide:
            started, x0, y0 = self.glide
            t = min(1, (now-started)/.22)
            self.x += round((x0-self.x)*(1-t)**3)
            self.y += round((y0-self.y)*(1-t)**3)
            if t == 1:
                self.glide = None
        frame = self.x, self.y, width, height, self.pos["edge"], s.state, s.label, s.percent, hot, pressed
        if self.frame != frame:
            if self.frame and self.frame[2:] == frame[2:] and not self.dragging:
                _move(self.hwnd, None, self.x, self.y, 0, 0, 0x15)
            else:
                img = artwork(self.scale, self.pos["edge"], self.amount, s.state, s.label, s.percent, hot, pressed)
                _paint(self.hwnd, img, self.x, self.y)
            self.frame = frame
        self._interval(16 if self.glide or settling or (self.tracking and self.amount < 1) else
                       45 if self.tracking or s.token else 450 if s.jid else 0)
