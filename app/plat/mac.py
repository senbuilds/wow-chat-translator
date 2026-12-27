"""macOS 上和系统打交道的那一层。名字和 win.py 一一对应，说明见 plat/__init__.py。

读色块用 ScreenCaptureKit「只录游戏这一个窗口」：别的窗口盖在游戏上面也不影响。
需要两项系统授权：屏幕录制（读色块）、辅助功能（替用户按一次粘贴）。只读窗口画面和窗口信息，不读游戏的内存。

两种坐标：
  摆窗口用的坐标（Tk、窗口位置）——「点」，原点在主屏左上角；
  抓图用的坐标——游戏窗口自己的像素，原点在窗口左上角。高分屏上 1 点 = 2 像素（backing_scale）。
"""
import fcntl
import json
import os
import re
import threading
import time

import AppKit
import Quartz

NAME = "mac"
FONT = "PingFang SC"
FONT_LATIN = "Helvetica Neue"
FONT_MONO = "Menlo"
FONT_SCALE = 1.0
CONFIG_DIR_NAME = "RuneLingo"
CURSOR_RESIZE = "bottom_right_corner"
PASTE_KEYS = "Command+V"
# 翻译页贴在游戏上时的透明底：Tk 9 的文字控件在 macOS 上先把每行画进一块不带透明通道的临时画布再贴到窗口，
# 透明底等于什么都不涂，结果是一块黑底、上一轮的字还留着（2026-12-19 实测叠成一团）。所以 macOS 上和 Windows
# 一样「把 BG 这个颜色当透明」：Tk 窗口照常排版但不显示，另开一个透明的系统窗口把看得见的内容照样画出来（TextMirror）。
TRANSPARENT_BG = None
GAME_PROGRAM = "World of Warcraft.app"

GAME_BUNDLES = ("com.blizzard.worldofwarcraft",)
GAME_NAMES = ("world of warcraft", "魔兽世界", "魔獸世界")
TITLE_BAR = 28                      # 窗口模式下标题栏的高度（点）。全屏 / 无边框时没有标题栏
BGRA = 1111970369                   # kCVPixelFormatType_32BGRA
TK_SCALING = 96.0 / 72.0            # 让 Tk 的字号和 Windows 100% 缩放时一样大（见 ui_scale）


def set_dpi_aware():
    """macOS 上窗口坐标本来就和缩放无关，不用做什么。"""


def config_root():
    return os.path.expanduser("~/Library/Application Support")


def ui_scale(widget):
    """界面要放大几倍。界面里的尺寸是按 Windows 100% 缩放（每英寸 96 像素）写的，字号用的是「磅」；
    macOS 上 Tk 默认每英寸 72 点，同样的字号会小四分之一。所以把 Tk 的换算改成 96，字和尺寸的比例就和 Windows 上一样，
    这里返回 1。每个 Tk 根窗口建好后都会先来问一次倍数，换算就在这时改。"""
    try:
        if abs(float(widget.tk.call("tk", "scaling")) - TK_SCALING) > 0.01:
            widget.tk.call("tk", "scaling", TK_SCALING)
    except Exception:
        pass
    # 打包后的程序从程序包启动时，Tk 9.1 的窗口经常在屏幕上一片白、什么都不画（2026-12-19 在 macOS 27 上踩到；
    # 源码跑不会，打包自检也发现不了，tests/mac_app_draw_check.py 专门查这个）。窗口显示出来以后让系统整个重画一遍就好。
    # 根窗口：建好后的几秒里补几次（试过只靠 <Map> 不够，程序刚启动的那一下重画不生效）；之后开的小窗口：每次显示出来时补。
    if not getattr(widget, "_rl_redraw", False):
        widget._rl_redraw = True
        for ms in (150, 600, 1500, 3000):
            widget.after(ms, _redraw)
        widget.bind_class("Toplevel", "<Map>", _on_map, add="+")
    return 1.0


def _on_map(event):
    """后开的小窗口（Toplevel）显示出来以后，过一会儿让系统把所有窗口重画一遍。"""
    try:
        for ms in (50, 300, 1000):
            event.widget.after(ms, _redraw)
    except Exception:
        pass


def _redraw():
    try:
        for nw in AppKit.NSApp.windows():
            if nw.isVisible():
                nw.contentView().setNeedsDisplay_(True)
                nw.display()
    except Exception:
        pass



# ---------------------------------------------------------------------------
# 系统语言
# ---------------------------------------------------------------------------
_LANGS = ("zh", "en", "ko", "de", "fr", "es", "pt", "it", "ru")


def _preferred():
    try:
        return [str(x).lower() for x in AppKit.NSLocale.preferredLanguages()]
    except Exception:
        return []


def system_lang():
    """系统显示语言（9 种之一），认不出返回 None。"""
    for tag in _preferred()[:1]:
        code = tag.split("-")[0]
        if code in _LANGS:
            return code
    return None


def system_variant():
    """显示语言是繁体中文 → hant；简体 → hans；不是中文就看地区（香港、台湾、澳门 → hant）。"""
    tags = _preferred()
    first = tags[0] if tags else ""
    if first.startswith("zh"):
        return "hant" if ("hant" in first or first.endswith(("-tw", "-hk", "-mo"))) else "hans"
    try:
        region = str(AppKit.NSLocale.currentLocale().countryCode() or "").upper()
    except Exception:
        region = ""
    return "hant" if region in ("TW", "HK", "MO") else "hans"


# ---------------------------------------------------------------------------
# 屏幕和窗口。窗口用系统给的窗口编号（整数）指代。
# ---------------------------------------------------------------------------
_cache_lock = threading.Lock()
_onscreen = {"at": 0.0, "list": []}
_apps = {}                          # pid -> (是不是游戏, 程序包路径, 启动时间)


def _windows():
    """现在屏幕上的普通窗口，前面的在前：[{"id", "pid", "x", "y", "w", "h"}]。0.1 秒内重复问用同一份。"""
    now = time.monotonic()
    with _cache_lock:
        if now - _onscreen["at"] < 0.1:
            return _onscreen["list"]
    out = []
    try:
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if int(w.get("kCGWindowLayer", 1)) != 0:
                continue
            b = w.get("kCGWindowBounds") or {}
            out.append({"id": int(w.get("kCGWindowNumber", 0)), "pid": int(w.get("kCGWindowOwnerPID", 0)),
                        "x": float(b.get("X", 0)), "y": float(b.get("Y", 0)),
                        "w": float(b.get("Width", 0)), "h": float(b.get("Height", 0)),
                        "title": str(w.get("kCGWindowName") or "")})
    except Exception:
        pass
    with _cache_lock:
        _onscreen["at"], _onscreen["list"] = now, out
    return out


def _info(hwnd):
    for w in _windows():
        if w["id"] == hwnd:
            return w
    return None


def _app(pid):
    """(是不是游戏, 程序包路径, 启动时间戳)。"""
    hit = _apps.get(pid)
    if hit is not None:
        return hit
    game, path, started = False, None, None
    try:
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            bundle = str(app.bundleIdentifier() or "")
            name = str(app.localizedName() or "").lower()
            url = app.bundleURL()
            path = str(url.path()) if url is not None else None
            game = bundle in GAME_BUNDLES or name in GAME_NAMES
            date = app.launchDate()
            started = float(date.timeIntervalSince1970()) if date is not None else None
    except Exception:
        pass
    if len(_apps) > 200:
        _apps.clear()
    _apps[pid] = (game, path, started)
    return _apps[pid]


def find_game_windows(is_game_window=None, skip_classes=()):
    """所有看起来是游戏的窗口，正在前台的排最前（系统给的清单本来就是前面的在前）。"""
    return [w["id"] for w in _windows() if w["w"] >= 640 and w["h"] >= 480 and _app(w["pid"])[0]]


def window_process(hwnd):
    """窗口所属程序的路径和启动时间。路径是程序包（…/_forever_/World of Warcraft.app），
    这样它的上一级文件夹名就是游戏版本，和 Windows 上 …\\_forever_\\Wow.exe 一样。"""
    w = _info(hwnd) or _lookup(hwnd)
    if not w:
        return None, None
    _, path, started = _app(w["pid"])
    return path, started


def _lookup(hwnd):
    """不在屏幕上的窗口（最小化了、在别的桌面）也查得到。"""
    try:
        got = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, int(hwnd)) or []
        for w in got:
            b = w.get("kCGWindowBounds") or {}
            return {"id": int(hwnd), "pid": int(w.get("kCGWindowOwnerPID", 0)), "x": float(b.get("X", 0)),
                    "y": float(b.get("Y", 0)), "w": float(b.get("Width", 0)), "h": float(b.get("Height", 0)),
                    "title": ""}
    except Exception:
        pass
    return None


def window_alive(hwnd):
    return bool(hwnd) and (_info(hwnd) is not None or _lookup(hwnd) is not None)


def window_minimized(hwnd):
    """不在屏幕上（最小化、隐藏、在别的桌面）都算。"""
    return bool(hwnd) and _info(hwnd) is None


def front_window():
    """最前面的普通窗口。"""
    ws = _windows()
    return ws[0]["id"] if ws else 0


def is_front(hwnd):
    """这个窗口所属的程序是不是在最前面。本程序的翻译页浮在更高的层上，不算在内。"""
    ws = _windows()
    me = _info(hwnd)
    return bool(me and ws and ws[0]["pid"] == me["pid"])


def front_is_me():
    ws = _windows()
    return bool(ws) and ws[0]["pid"] == os.getpid()


def front_title():
    ws = _windows()
    return ws[0]["title"] if ws else ""


def activate_window(hwnd):
    w = _info(hwnd) or _lookup(hwnd)
    if w:
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(w["pid"])
        if app is not None:
            app.activateWithOptions_(0)


def _screens():
    """[(x, y, 宽, 高, 倍数)]，按摆窗口用的坐标（原点在主屏左上角）。"""
    out = []
    try:
        screens = AppKit.NSScreen.screens()
        top = screens[0].frame().size.height if screens else 0
        for s in screens:
            f = s.frame()
            out.append((f.origin.x, top - (f.origin.y + f.size.height), f.size.width, f.size.height,
                        float(s.backingScaleFactor())))
    except Exception:
        pass
    return out


def _has_title_bar(w):
    """是不是带标题栏的普通窗口：和所在屏幕一样大（全屏 / 无边框最大化）就没有。"""
    for sx, sy, sw, sh, _ in _screens():
        if abs(w["w"] - sw) < 2 and abs(w["h"] - sh) < 2:
            return False
    return True


def _title_bar(w):
    return TITLE_BAR if _has_title_bar(w) else 0


def backing_scale(hwnd):
    """抓到的像素是摆窗口坐标的几倍：窗口所在那块屏幕的倍数（高分屏 2）。"""
    w = _info(hwnd)
    if w:
        cx, cy = w["x"] + w["w"] / 2, w["y"] + w["h"] / 2
        for sx, sy, sw, sh, scale in _screens():
            if sx <= cx < sx + sw and sy <= cy < sy + sh:
                return scale
    screens = _screens()
    return screens[0][4] if screens else 2.0


def client_rect_ui(hwnd):
    """游戏画面在屏幕上的 (x, y, 宽, 高)，按摆窗口用的坐标。带标题栏的窗口不算标题栏。"""
    w = _info(hwnd)
    if not w:
        return 0, 0, 0, 0
    bar = _title_bar(w)
    return int(round(w["x"])), int(round(w["y"] + bar)), int(round(w["w"])), int(round(w["h"] - bar))


def ui_origin(hwnd):
    return client_rect_ui(hwnd)[:2]


def client_size(hwnd):
    """游戏画面的宽高，单位是抓图用的像素。"""
    _, _, w, h = client_rect_ui(hwnd)
    s = backing_scale(hwnd)
    return int(round(w * s)), int(round(h * s))


def capture_origin(hwnd):
    """游戏画面左上角在哪，按 Grabber.grab 用的坐标（窗口自己的像素）：有标题栏就在标题栏下面。"""
    w = _info(hwnd)
    return 0, int(round(_title_bar(w) * backing_scale(hwnd))) if w else 0


def window_details(hwnd, w, h):
    info = _info(hwnd)
    return {"full": bool(info and not _has_title_bar(info)), "dpi": int(72 * backing_scale(hwnd)), "aware": -1}


def virtual_screen():
    """所有显示器合起来的范围 (左, 上, 宽, 高)，按摆窗口用的坐标。"""
    screens = _screens()
    if not screens:
        return 0, 0, 0, 0
    left = min(s[0] for s in screens)
    top = min(s[1] for s in screens)
    return (int(left), int(top), int(max(s[0] + s[2] for s in screens) - left),
            int(max(s[1] + s[3] for s in screens) - top))


def screen_metrics():
    screens = _screens()
    if not screens:
        return 0, 0, 0
    return int(screens[0][2]), int(screens[0][3]), len(screens)


def capture_bounds():
    """能抓到画面的范围。按窗口抓，窗口有一部分在屏幕外也抓得到，所以不设限。"""
    return -10 ** 7, -10 ** 7, 2 * 10 ** 7, 2 * 10 ** 7


def _no_prompt():
    """排查窗口绘制的时候（RUNELINGO_DRAWCHECK）不向系统申请任何授权：申请会在系统设置里留下授权记录。"""
    return bool(os.environ.get("RUNELINGO_DRAWCHECK"))


def capture_access(ask=False):
    """有没有屏幕录制授权。ask=True 时没有就让系统弹出授权提示（系统只弹一次）。"""
    ask = ask and not _no_prompt()
    try:
        if Quartz.CGPreflightScreenCaptureAccess():
            return True
        return bool(Quartz.CGRequestScreenCaptureAccess()) if ask else False
    except Exception:
        return False


def paste_access(ask=False):
    """有没有辅助功能授权（替用户按粘贴键要用）。"""
    ask = ask and not _no_prompt()
    try:
        import ApplicationServices as AS
        if ask:
            return bool(AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}))
        return bool(AS.AXIsProcessTrusted())
    except Exception:
        return False


def open_privacy_settings(which):
    """打开「系统设置 → 隐私与安全性」里对应的那一页。which："screen" 或 "paste"。"""
    pane = {"screen": "Privacy_ScreenCapture", "paste": "Privacy_Accessibility"}.get(which, "Privacy")
    url = AppKit.NSURL.URLWithString_("x-apple.systempreferences:com.apple.preference.security?" + pane)
    AppKit.NSWorkspace.sharedWorkspace().openURL_(url)


# ---------------------------------------------------------------------------
# 读窗口里的一小块像素
# ---------------------------------------------------------------------------
_sck = {}
_share = {"at": 0.0, "content": None}


def _frameworks():
    """ScreenCaptureKit 用到才加载（跑不涉及读屏的测试时不需要它）。"""
    if not _sck:
        import CoreMedia
        import objc
        import ScreenCaptureKit as SCK
        from Foundation import NSObject

        class RuneLingoStreamOutput(NSObject, protocols=[objc.protocolNamed("SCStreamOutput")]):
            def stream_didOutputSampleBuffer_ofType_(self, stream, sbuf, kind):
                try:
                    pb = CoreMedia.CMSampleBufferGetImageBuffer(sbuf)
                    if pb is None:
                        return                                   # 画面没变化时系统发的是空帧
                    Quartz.CVPixelBufferLockBaseAddress(pb, 1)
                    try:
                        w, h = Quartz.CVPixelBufferGetWidth(pb), Quartz.CVPixelBufferGetHeight(pb)
                        row = Quartz.CVPixelBufferGetBytesPerRow(pb)
                        data = bytes(Quartz.CVPixelBufferGetBaseAddress(pb).as_buffer(row * h))
                    finally:
                        Quartz.CVPixelBufferUnlockBaseAddress(pb, 1)
                    self.sink.frame(data, w, h, row)
                except Exception as e:                           # 回调里出错不能往外抛
                    self.sink.error = repr(e)

        _sck.update(SCK=SCK, CoreMedia=CoreMedia, Output=RuneLingoStreamOutput)
    return _sck


# A denial applies to the whole overlay, not just one capture rectangle.
# The launcher restarts the overlay after a permissions change.
_capture_declined = threading.Event()


def _shareable(timeout=5.0, max_age=3.0):
    """系统里现在能录的窗口清单（SCShareableContent）。没授权或超时返回 None。"""
    now = time.monotonic()
    if _share["content"] is not None and now - _share["at"] < max_age:
        return _share["content"]
    SCK = _frameworks()["SCK"]
    done, box = threading.Event(), {}

    def handler(content, error):
        if error is not None and error.code() == SCK.SCStreamErrorUserDeclined:
            _capture_declined.set()
        box["c"] = content
        done.set()

    SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
        True, False, handler)
    done.wait(timeout)
    _share["at"], _share["content"] = now, box.get("c")
    return _share["content"]


def _sc_window(hwnd):
    for attempt in (3.0, 0.0):                                   # 清单里没有就重新要一份再找
        content = _shareable(max_age=attempt)
        if content is None:
            return None
        for w in content.windows():
            if int(w.windowID()) == int(hwnd):
                return w
    return None


class _Stream:
    """录窗口里的一块（窗口像素坐标的 x, y, w, h）。"""

    def __init__(self, hwnd, rect, scale):
        self.hwnd, self.rect, self.scale = hwnd, rect, scale
        self.latest, self.error, self.frames = None, None, 0
        self.used = time.monotonic()
        self.lock = threading.Lock()
        self.stream = self.output = None

    def frame(self, data, w, h, row):
        with self.lock:
            self.latest = (data, w, h, row)
            self.frames += 1

    def start(self):
        if _capture_declined.is_set() or not capture_access():
            self.error = "permission"
            return False
        fw = _frameworks()
        SCK, CoreMedia = fw["SCK"], fw["CoreMedia"]
        window = _sc_window(self.hwnd)
        if window is None:
            self.error = "no_window"                             # 没有屏幕录制授权，或者窗口没了
            return False
        x, y, w, h = self.rect
        s = self.scale
        flt = SCK.SCContentFilter.alloc().initWithDesktopIndependentWindow_(window)
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setSourceRect_(Quartz.CGRectMake(x / s, y / s, w / s, h / s))
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setScalesToFit_(False)
        cfg.setPixelFormat_(BGRA)
        cfg.setColorSpaceName_(Quartz.kCGColorSpaceSRGB)
        cfg.setShowsCursor_(False)
        cfg.setQueueDepth_(3)
        cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 30))
        self.output = fw["Output"].alloc().init()
        self.output.sink = self
        stream = SCK.SCStream.alloc().initWithFilter_configuration_delegate_(flt, cfg, None)
        ok, err = stream.addStreamOutput_type_sampleHandlerQueue_error_(
            self.output, SCK.SCStreamOutputTypeScreen, None, None)
        if not ok:
            self.error = "add_output"
            return False
        done, box = threading.Event(), {}

        def started(error):
            if error is not None and error.code() == SCK.SCStreamErrorUserDeclined:
                _capture_declined.set()
            box["e"] = error
            done.set()

        stream.startCaptureWithCompletionHandler_(started)
        done.wait(5.0)
        if box.get("e") is not None or not done.is_set():
            self.error = "start"
            return False
        self.stream, self.error = stream, None
        return True

    def stop(self):
        if self.stream is not None:
            try:
                self.stream.stopCaptureWithCompletionHandler_(lambda error: None)
            except Exception:
                pass
        self.stream = None


class Grabber:
    """读游戏窗口里的一小块。用法和 Windows 版一样：grab(x, y) 之后用 pixel(x, y) 取色。
    x、y 是窗口自己的像素坐标（见 capture_origin）。同一个窗口的不同位置各开一路录制、留着备用
    （程序找色块时会在几个位置之间轮着试），一阵子没用到的自动停掉。"""

    KEEP = 30.0                     # 一路录制多久没用到就停
    RETRY = 3.0                     # 开录失败后隔多久再试

    def __init__(self, width, height):
        self.w, self.h = width, height
        self.window = None          # 抓哪个窗口：调用方在 grab 之前设好
        self.error = None
        self._streams = {}          # (窗口, x, y) -> _Stream
        self._failed = {}           # (窗口, x, y) -> 上次失败的时间
        self._buf = None            # (bytes, 宽, 高, 每行字节数, 这块在请求范围里的偏移 x, y)

    def grab(self, x, y):
        """拿这个位置最新的一帧。返回拿到了没有（没授权、窗口没了、还没录到第一帧都是 False）。"""
        hwnd = self.window
        self._buf = None
        if not hwnd:
            return False
        now = time.monotonic()
        for key, st in list(self._streams.items()):
            if key[0] != hwnd or now - st.used > self.KEEP:
                st.stop()
                del self._streams[key]
        key = (hwnd, int(x), int(y))
        st = self._streams.get(key)
        if st is None:
            if now - self._failed.get(key, -1e9) < self.RETRY:
                return False
            # 请求的范围可能有一部分在窗口外面（窗口比抓图范围还小）：只录在窗口里面的那一部分
            cw, ch = client_size(hwnd)
            ox, oy = capture_origin(hwnd)
            left, top = max(int(x), 0), max(int(y), 0)
            right, bottom = min(int(x) + self.w, ox + cw), min(int(y) + self.h, oy + ch)
            if right - left < 8 or bottom - top < 8:
                return False
            st = _Stream(hwnd, (left, top, right - left, bottom - top), backing_scale(hwnd))
            st.offset = (left - int(x), top - int(y))
            try:
                ok = st.start()
            except Exception as e:
                ok, st.error = False, repr(e)[:80]
            if not ok:
                self.error = st.error
                self._failed[key] = now
                return False
            self._streams[key] = st
        st.used = now
        with st.lock:
            latest = st.latest
        if latest is None:
            return False
        self._buf = latest + st.offset
        self.error = None
        return True

    def pixel(self, x, y):
        if self._buf is None:
            return 0, 0, 0                                       # 还没抓到过：当成黑的
        data, w, h, row, dx, dy = self._buf
        x, y = x - dx, y - dy
        if x < 0 or y < 0 or x >= w or y >= h:
            return 0, 0, 0                                       # 窗口外面：当成黑的
        i = y * row + x * 4
        return data[i + 2], data[i + 1], data[i]                 # BGRA -> RGB

    def close(self):
        for st in self._streams.values():
            st.stop()
        self._streams.clear()


# ---------------------------------------------------------------------------
# 按键
# ---------------------------------------------------------------------------
KEY_V, KEY_T = 9, 17
MODIFIER_KEYS = (55, 54, 56, 60, 58, 61, 59, 62)        # command / shift / option / control，左右两个


def keys_held():
    """用户是不是还按着修饰键或 T（按着的时候替他按粘贴会变成别的组合键）。"""
    state = Quartz.kCGEventSourceStateCombinedSessionState
    return any(Quartz.CGEventSourceKeyState(state, k) for k in MODIFIER_KEYS + (KEY_T,))


def alt_down():
    state = Quartz.kCGEventSourceStateCombinedSessionState
    return bool(Quartz.CGEventSourceKeyState(state, 58) or Quartz.CGEventSourceKeyState(state, 61))


def press_paste():
    """替用户按一次 Command+V。要有辅助功能授权。"""
    src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(src, KEY_V, down)
        Quartz.CGEventSetFlags(ev, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.03)


# ---------------------------------------------------------------------------
# 翻译页窗口：浮在游戏上面、鼠标点得穿、不抢键盘
# ---------------------------------------------------------------------------
_ns_windows = {}


def background_process():
    """翻译进程起来时调：不进程序坞、不出现在 Command+Tab 里，也就不会把前台从游戏手里拿走。"""
    try:
        AppKit.NSApp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    except Exception:
        pass


def toplevel_handle(tk_window):
    """Tk 窗口对应的 NSWindow（找不到返回 None）。按标题找：临时换成一个独一无二的标题，找到后换回来。"""
    try:
        key = (str(tk_window), tk_window.winfo_id())      # 带上窗口编号：同一个进程里先后开的两个主窗口名字都是 "."
    except Exception:
        return None
    hit = _ns_windows.get(key)
    if hit is not None:
        return hit
    try:
        title = tk_window.title()
        token = "rl-%d-%d" % (os.getpid(), len(_ns_windows) + 1)
        tk_window.title(token)
        tk_window.update_idletasks()
        found = None
        for w in AppKit.NSApp.windows():
            if str(w.title()) == token:
                found = w
                break
        tk_window.title(title)
        if found is not None:
            _ns_windows[key] = found
        return found
    except Exception:
        return None


def keep_on_top(tk_window):
    """浮在游戏上面（游戏全屏时也在），跟着所有桌面。"""
    ns = toplevel_handle(tk_window)
    if ns is None:
        tk_window.attributes("-topmost", True)
        return
    ns.setLevel_(AppKit.NSStatusWindowLevel)
    ns.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                              | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                              | AppKit.NSWindowCollectionBehaviorStationary)
    ns.setHidesOnDeactivate_(False)


def _pass_pointer(window):
    # Tk and NSTextView can install cursor rectangles independently of clicks.
    # disableCursorRects is counted, so never nest it on repeated renders.
    if window.areCursorRectsEnabled():
        window.disableCursorRects()
    if not window.ignoresMouseEvents():
        window.setIgnoresMouseEvents_(True)


def click_through(tk_window, on):
    """on：鼠标点击穿过去落到游戏上。"""
    keep_on_top(tk_window)
    ns = toplevel_handle(tk_window)
    if ns is not None:
        if on:
            _pass_pointer(ns)
        else:
            ns.setIgnoresMouseEvents_(False)
            if not ns.areCursorRectsEnabled():
                ns.enableCursorRects()
                ns.invalidateCursorRectsForView_(ns.contentView())


def transparent_bg(tk_window, color):
    """窗口里底色是 color 的地方变成透明（color 为空 = 取消），和 Windows 的 -transparentcolor 一样。
    macOS 上做法见 TRANSPARENT_BG 的说明：Tk 窗口本身不显示，由 TextMirror 用系统的文字控件画出来。
    取消时由调用方把 Tk 窗口的不透明度设回用户自己的设置。"""
    key = str(tk_window)
    old = _mirrors.pop(key, None)
    if old is not None:
        old.stop()
    if not color:
        return
    try:
        _mirrors[key] = TextMirror(tk_window, color)
        tk_window.attributes("-alpha", 0.0)
        tk_window.geometry("+%d+0" % (int(max(left + w for left, _, w, _, _ in _screens())) + 64))
    except Exception:
        _mirrors.pop(key, None)
        tk_window.attributes("-alpha", 1.0)          # 建不成：至少把 Tk 自己画的显示出来


def hide_mirror(tk_window):
    # Remapping even a transparent Tk window can activate the overlay.
    mirror = _mirrors.get(str(tk_window))
    if mirror is None:
        tk_window.withdraw()
        return
    mirror.target = None
    mirror.last = None
    if mirror.win.isVisible():
        mirror.win.orderOut_(None)


def overlay_visible(tk_window):
    mirror = _mirrors.get(str(tk_window))
    return mirror.target is not None if mirror else tk_window.state() != "withdrawn"


def place_mirror(tk_window, width, height, x, y):
    # Keep Tk mapped for text metrics, but outside every display. Even an
    # alpha-zero Tk window can update its cursor when the pointer enters.
    mirror = _mirrors.get(str(tk_window))
    if mirror is not None:
        mirror.target = (x, y)
        x = int(max(left + w for left, _, w, _, _ in _screens())) + 64
        y = 0
    tk_window.geometry("%dx%d+%d+%d" % (width, height, x, y))


def mirror_window(tk_window):
    """测试用：TextMirror 画内容的那个系统窗口（没有时返回 None）。"""
    m = _mirrors.get(str(tk_window))
    return m.win if m is not None else None


_mirrors = {}
_flipped_cls = None


def _flipped():
    """左上角为原点的 NSView（和 Tk 的坐标一样往下数）。类只能注册一次。"""
    global _flipped_cls
    if _flipped_cls is None:
        import objc
        try:
            _flipped_cls = objc.lookUpClass("RLFlippedView")
        except objc.nosuchclass_error:
            class RLFlippedView(AppKit.NSView):
                def hitTest_(self, point):
                    return None

                def drawRect_(self, rect):
                    if hasattr(self, "caption"):
                        self.caption.drawInRect_(self.bounds())
                    if hasattr(self, "storage"):
                        layout = self.storage.layoutManagers()[0]
                        layout.drawGlyphsForGlyphRange_atPoint_(layout.glyphRangeForTextContainer_(
                            layout.textContainers()[0]), self.text_origin)

                def isFlipped(self):
                    return True
            _flipped_cls = RLFlippedView
    return _flipped_cls


class TextMirror:
    """把 Tk 窗口里看得见的东西用系统控件重画在一个透明窗口里：文字控件只画当前露出来的那几行（颜色、字号、缩进照
    Tk 的标签），标签控件画成带底色的居中文字，框架画成色块。底色等于 key 的地方不画 = 透明。
    每 50 毫秒看一次，内容和位置都没变就什么也不做。"""

    TICK = 50

    def __init__(self, tk_window, key):
        self.tk = tk_window
        self._colors, self._fonts, self._nsfonts = {}, {}, {}
        self.key = self._rgb(key)
        self.last = None
        self.alive = True
        self.target = None
        rect = AppKit.NSMakeRect(0, 0, 10, 10)
        win = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
            AppKit.NSBackingStoreBuffered, False)
        win.setBecomesKeyOnlyIfNeeded_(True)
        win.setReleasedWhenClosed_(False)
        win.setOpaque_(False)
        win.setBackgroundColor_(AppKit.NSColor.clearColor())
        win.setHasShadow_(False)
        _pass_pointer(win)
        win.setHidesOnDeactivate_(False)
        win.setLevel_(AppKit.NSStatusWindowLevel)
        win.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                   | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                                   | AppKit.NSWindowCollectionBehaviorStationary)
        win.setContentView_(_flipped().alloc().initWithFrame_(rect))
        self.win = win
        self.tk.after(self.TICK, self._tick)

    def stop(self):
        self.alive = False
        try:
            self.win.orderOut_(None)
        except Exception:
            pass

    def _tick(self):
        if not self.alive:
            return
        try:
            self.render()
        except Exception:
            pass
        try:
            self.tk.after(self.TICK, self._tick)
        except Exception:
            self.alive = False

    # ---- 颜色、字体换算 ----
    def _rgb(self, color):
        hit = self._colors.get(color)
        if hit is None:
            r, g, b = self.tk.winfo_rgb(color)
            hit = self._colors[color] = (r // 257, g // 257, b // 257)
        return hit

    @staticmethod
    def _nscolor(rgb):
        return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0, 1.0)

    def _font(self, spec):
        """Tk 的字体 -> (字族, 点数, 粗体)。Tk 在 macOS 上 1 像素 = 1 点；正数字号是磅，要乘 Tk 的缩放（96/72）。"""
        key = str(spec)
        hit = self._fonts.get(key)
        if hit is None:
            import tkinter.font as tkfont
            actual = tkfont.Font(root=self.tk, font=spec).actual()
            size = float(actual.get("size") or 12)
            points = -size if size < 0 else size * float(self.tk.tk.call("tk", "scaling"))
            hit = self._fonts[key] = (actual.get("family") or "PingFang SC", round(points, 2),
                                      actual.get("weight") == "bold")
        return hit

    def _nsfont(self, f):
        hit = self._nsfonts.get(f)
        if hit is None:
            family, size, bold = f
            desc = AppKit.NSFontDescriptor.fontDescriptorWithFontAttributes_({AppKit.NSFontFamilyAttribute: family})
            if bold:
                desc = desc.fontDescriptorWithSymbolicTraits_(AppKit.NSFontDescriptorTraitBold)
            hit = AppKit.NSFont.fontWithDescriptor_size_(desc, size) or AppKit.NSFont.systemFontOfSize_(size)
            self._nsfonts[f] = hit
        return hit

    # ---- 读 Tk 窗口里看得见的东西 ----
    def _bg(self, w):
        try:
            rgb = self._rgb(w.cget("bg"))
        except Exception:
            return None
        return None if rgb == self.key else rgb

    def _text_runs(self, w):
        """文字控件里露出来的那几行：[(文字, 颜色, 字体, 首行缩进, 其余行缩进, 段前距)]，和是否贴底、顶上的偏移。"""
        h = w.winfo_height()
        top = w.index("@0,0")
        at_bottom = w.yview()[1] >= 0.999
        end = "end-1c" if at_bottom else w.index("@0,%d display lineend" % max(0, h - 1))
        names = [t for t in w.tag_names() if t != "sel"]
        rank = {t: i for i, t in enumerate(names)}
        conf = {}
        for t in names:
            conf[t] = {k: w.tag_cget(t, k) for k in ("foreground", "font", "lmargin1", "lmargin2", "spacing1", "elide")}
        base = (w.cget("fg"), w.cget("font"), 0, 0, int(w.cget("spacing1") or 0))
        partial = w.compare(top, "!=", "%s linestart" % top)
        active = set(t for t in w.tag_names(top) if t in conf)
        runs = []
        for key, value, _ in w.dump(top, end, text=True, tag=True):
            if key == "tagon":
                active.add(value)
            elif key == "tagoff":
                active.discard(value)
            elif key == "text" and value:
                fg, font, lm1, lm2, sp1 = base
                hidden = False
                for t in sorted((t for t in active if t in conf), key=rank.get):
                    c = conf[t]
                    fg = c["foreground"] or fg
                    font = c["font"] or font
                    lm1 = int(float(c["lmargin1"])) if c["lmargin1"] else lm1
                    lm2 = int(float(c["lmargin2"])) if c["lmargin2"] else lm2
                    sp1 = int(float(c["spacing1"])) if c["spacing1"] else sp1
                    hidden = hidden or str(c["elide"]) in ("1", "true")
                if not hidden:
                    runs.append((value, self._rgb(fg), self._font(font), lm1, lm2, sp1))
        if runs and runs[-1][0].endswith("\n"):
            last = runs[-1]
            runs[-1] = (last[0][:-1],) + last[1:]
        info = w.dlineinfo(top)
        return tuple(runs), at_bottom, (info[1] if info else 0), partial

    def _describe(self):
        items = []
        for w in self.tk.winfo_children():
            try:
                if not w.winfo_ismapped() or w.winfo_manager() != "place":
                    continue
                cls = w.winfo_class()
                geo = (w.winfo_x(), w.winfo_y(), w.winfo_width(), w.winfo_height())
                if cls == "Text":
                    pad = (int(w.cget("padx")), int(w.cget("pady")),
                           int(w.cget("bd")) + int(w.cget("highlightthickness")))
                    items.append(("text", geo, self._bg(w), pad) + self._text_runs(w))
                elif cls == "Label":
                    items.append(("label", geo, self._bg(w), w.cget("text"), self._rgb(w.cget("fg")),
                                  self._font(w.cget("font")), str(w.cget("justify"))))
                elif cls == "Frame":
                    items.append(("frame", geo, self._bg(w)))
            except Exception:
                continue
        return tuple(items)

    # ---- 画 ----
    def render(self):
        if self.target is None:
            return
        # 翻译页藏着的时候不碰它：第一次找它的系统窗口要临时改标题，还没摆好就改会让 Tk 把位置算偏（实测下移 32 点）
        ns = None if self.tk.state() == "withdrawn" else toplevel_handle(self.tk)
        if ns is None or not ns.isVisible():
            if self.win.isVisible():
                self.win.orderOut_(None)
            self.last = None
            return
        # Both the transparent Tk host and the Cocoa text panel must pass
        # mouse events to WoW, including after Tk remaps the host window.
        _pass_pointer(ns)
        _pass_pointer(self.win)
        frame = ns.frame()
        if self.target is not None:
            x, y = self.target
            top = AppKit.NSScreen.screens()[0].frame().size.height
            frame = AppKit.NSMakeRect(x, top - y - frame.size.height, frame.size.width, frame.size.height)
        where = (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)
        items = self._describe()
        if self.last is None or where != self.last[0]:
            self.win.setFrame_display_(frame, False)
            self.win.contentView().setFrame_(AppKit.NSMakeRect(0, 0, where[2], where[3]))
        if self.last is None or items != self.last[1]:
            self._draw(items)
        self.last = (where, items)
        if not self.win.isVisible() or self.win.level() != ns.level():
            self.win.setLevel_(ns.level())
            self.win.orderFrontRegardless()

    def _box(self, geo, bg):
        view = _flipped().alloc().initWithFrame_(AppKit.NSMakeRect(*geo))
        view.setWantsLayer_(True)
        view.layer().setMasksToBounds_(True)
        if bg is not None:
            view.layer().setBackgroundColor_(self._nscolor(bg).CGColor())
        return view

    def _draw(self, items):
        content = self.win.contentView()
        # Incoming lines only change glyphs. Keep the native view and its
        # bounds stable so AppKit need not recompute the pointer target.
        previous = self.last[1] if self.last is not None else ()
        boxes = list(content.subviews())
        if (len(boxes) == len(items) == len(previous)
                and all(old[:3] == new[:3] and (old == new or new[0] == "text")
                        for old, new in zip(previous, items))):
            for box, old, new in zip(boxes, previous, items):
                if old != new:
                    self._draw_text(box, new[1], *new[3:])
            return
        for v in boxes:
            v.removeFromSuperview()
        for item in items:
            kind, geo, bg = item[0], item[1], item[2]
            box = self._box(geo, bg)
            if kind == "text":
                self._draw_text(box, geo, *item[3:])
            elif kind == "label" and item[3]:
                self._draw_label(box, geo, *item[3:])
            content.addSubview_(box)
        content.setNeedsDisplay_(True)

    def _draw_text(self, box, geo, pad, runs, at_bottom, y_top, partial):
        padx, pady, edge = pad
        width = max(10, geo[2] - 2 * (padx + edge))
        text = AppKit.NSMutableAttributedString.alloc().init()
        first = True
        for value, fg, font, lm1, lm2, sp1 in runs:
            para = AppKit.NSMutableParagraphStyle.alloc().init()
            para.setFirstLineHeadIndent_(lm2 if (first and partial) else lm1)
            para.setHeadIndent_(lm2)
            para.setParagraphSpacingBefore_(0 if (first and partial) else sp1)
            attrs = {AppKit.NSFontAttributeName: self._nsfont(font),
                     AppKit.NSForegroundColorAttributeName: self._nscolor(fg),
                     AppKit.NSParagraphStyleAttributeName: para}
            text.appendAttributedString_(AppKit.NSAttributedString.alloc().initWithString_attributes_(value, attrs))
            first = False
        # Draw glyphs without attaching a text editor or its tracking areas.
        storage = AppKit.NSTextStorage.alloc().initWithAttributedString_(text)
        layout = AppKit.NSLayoutManager.alloc().init()
        container = AppKit.NSTextContainer.alloc().initWithContainerSize_((width, 1.0e7))
        container.setLineFragmentPadding_(0)
        layout.addTextContainer_(container)
        storage.addLayoutManager_(layout)
        layout.ensureLayoutForTextContainer_(container)
        used = layout.usedRectForTextContainer_(container).size.height
        x = padx + edge
        y = (geo[3] - pady - edge - used) if at_bottom else y_top
        box.text_origin = (x, y)
        box.storage = storage
        box.setNeedsDisplay_(True)

    def _draw_label(self, box, geo, text, fg, font, justify):
        field = AppKit.NSTextField.labelWithString_(text)
        field.setFont_(self._nsfont(font))
        field.setTextColor_(self._nscolor(fg))
        field.setAlignment_({"center": AppKit.NSTextAlignmentCenter, "right": AppKit.NSTextAlignmentRight}.get(
            justify, AppKit.NSTextAlignmentLeft))
        field.setMaximumNumberOfLines_(0)
        field.setPreferredMaxLayoutWidth_(geo[2])
        size = field.fittingSize()
        field.setFrame_(AppKit.NSMakeRect(max(0, (geo[2] - size.width) / 2), max(0, (geo[3] - size.height) / 2),
                                          min(geo[2], size.width), min(geo[3], size.height)))
        view = _flipped().alloc().initWithFrame_(field.frame())
        view.caption = field.attributedStringValue()
        box.addSubview_(view)


# ---------------------------------------------------------------------------
# 只开一个：锁文件（进程一结束系统自动放开）
# ---------------------------------------------------------------------------
_locks = {}


def _lock_path(name):
    # 锁文件放在配置文件旁边：用另一份配置（WOWTR_CONFIG，测试和排查时用）跑的程序不会和正在用的那个互相挡住
    folder = (os.path.dirname(os.path.abspath(os.environ["WOWTR_CONFIG"])) if os.environ.get("WOWTR_CONFIG")
              else os.path.join(config_root(), CONFIG_DIR_NAME))
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-") + ".lock")


def try_lock(name):
    """试着占一次名字。返回 "ok"、"taken"、"error"（占不了，照常启动）。"""
    if name in _locks:
        return "ok"
    try:
        f = open(_lock_path(name), "a+")
    except OSError:
        return "error"
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return "taken"
    _locks[name] = f
    return "ok"


def lock_taken(name, wait=2.0):
    """返回 True = 已经被另一个进程占着（等了 wait 秒还在）。"""
    deadline = time.monotonic() + wait
    while True:
        got = try_lock(name)
        if got != "taken":
            return False
        if time.monotonic() >= deadline:
            return True
        time.sleep(0.2)


def unlock(name):
    f = _locks.pop(name, None)
    if f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            f.close()
        except OSError:
            pass


def show_window_titled(titles):
    """把已经开着的那个本程序提到前面。找到了返回 True。（macOS 上按程序找，不按窗口标题。）"""
    try:
        me = AppKit.NSRunningApplication.currentApplication()
        bundle = me.bundleIdentifier()
        if not bundle or not str(bundle).startswith("com.runelingo"):
            return False                                         # 没打包（开发时是 Python 自己）：不找
        found = False
        for app in AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
            if app.processIdentifier() != os.getpid() and \
                    app.activationPolicy() == AppKit.NSApplicationActivationPolicyRegular:
                app.activateWithOptions_(AppKit.NSApplicationActivateAllWindows)
                found = True
        return found
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 启动器用的
# ---------------------------------------------------------------------------
def dark_titlebar(win):
    """标题栏用深色，和窗口里面一致。"""
    try:
        win.update_idletasks()
        ns = toplevel_handle(win)
        if ns is not None:
            ns.setAppearance_(AppKit.NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
    except Exception:
        pass


def set_icon(win, ico_path):
    """窗口图标：macOS 上窗口没有图标，程序图标在程序包里。"""


def desktop_dir():
    return os.path.expanduser("~/Desktop")


def has_game_program(folder_names):
    """一个文件夹里的这些名字中有没有游戏程序（World of Warcraft.app、World of Warcraft Classic.app……）。"""
    return any(n.lower().endswith(".app") and n.lower().startswith(("world of warcraft", "wow")) for n in folder_names)


def battlenet_install_paths():
    """战网记的魔兽安装位置：/Users/Shared/Battle.net/Agent/product.db 里存着各个游戏的安装路径，
    ~/Library/Application Support/Battle.net/Battle.net.config 里有默认安装位置。只返回文件夹路径。"""
    out = []
    try:
        with open("/Users/Shared/Battle.net/Agent/product.db", "rb") as f:
            raw = f.read(4 * 1024 * 1024)
        for m in re.finditer(rb"/(?:Applications|Users|Volumes)/[^\x00-\x1f\"<>|*?]{1,240}", raw):
            text = m.group(0).decode("utf-8", "ignore").rstrip("/ ")
            if "warcraft" in text.lower() or "wow" in text.lower():
                out.append(text)
    except OSError:
        pass
    cfg = os.path.expanduser("~/Library/Application Support/Battle.net/Battle.net.config")
    try:
        with open(cfg, encoding="utf-8", errors="replace") as f:
            default = json.load(f).get("Client", {}).get("Install", {}).get("DefaultInstallPath")
        if default:
            out += [default, os.path.join(default, "World of Warcraft")]
    except (OSError, ValueError, AttributeError):
        pass
    return out


def game_dir_candidates():
    """可能装着魔兽的文件夹：战网记的安装位置、「应用程序」、外置盘上的常见位置。"""
    candidates = battlenet_install_paths()
    roots = ["/Applications", os.path.expanduser("~/Applications"), os.path.expanduser("~/Games"), "/Users/Shared"]
    try:
        roots += [os.path.join("/Volumes", v) for v in sorted(os.listdir("/Volumes"))]
    except OSError:
        pass
    for root in roots:
        for sub in ("World of Warcraft", "Games/World of Warcraft", "Battle.net/World of Warcraft",
                    "Applications/World of Warcraft"):
            candidates.append(os.path.join(root, sub))
    return candidates


# ---------------------------------------------------------------------------
# 机器码用的硬件编号（fingerprint.py 打码后才发出去）
# ---------------------------------------------------------------------------
def hardware_ids():
    """(硬件 UUID, 序列号, 型号)，读不到的是 None / ""。问的是系统自带的 ioreg。"""
    import subprocess
    try:
        text = subprocess.run(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                              capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None, None, ""

    def field(name):
        m = re.search(r'"%s"\s*=\s*<?"([^"]+)"' % re.escape(name), text)
        return m.group(1).strip() if m else None

    return (field("IOPlatformUUID") or "").lower() or None, field("IOPlatformSerialNumber"), field("model") or ""


def snapshot(tk_window, path):
    """把本程序自己的一个窗口画成 PNG（自查界面用；只画自己的窗口，不需要屏幕录制授权）。"""
    tk_window.update()
    ns = toplevel_handle(tk_window)
    if ns is None:
        return False
    view = ns.contentView()
    rep = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
    view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)
    data = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, None)
    return bool(data.writeToFile_atomically_(path, True))


# ---------------------------------------------------------------------------
# 自动更新：下载到的是一个 zip，里面是新的 RuneLingo.app
# ---------------------------------------------------------------------------
UPDATE_FILE = "RuneLingo-%s-mac.zip"       # 下载到临时目录时用的文件名
UPDATE_SUFFIX = "-mac"                     # 服务器上的更新信息：latest-mac.json / beta-mac.json


def app_bundle():
    """打包好的程序所在的 .app 的路径；不是从 .app 里跑的（源码）返回 None。"""
    import sys
    path = os.path.abspath(sys.executable)
    for _ in range(3):
        path = os.path.dirname(path)
    return path if path.endswith(".app") and os.path.isdir(path) else None


def _team_id(bundle):
    """这个 .app 是哪个开发者签的（Team ID）；没签名或签名不对返回 None。"""
    import subprocess
    if subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", bundle],
                      capture_output=True, timeout=120).returncode:
        return None
    out = subprocess.run(["/usr/bin/codesign", "-dv", bundle], capture_output=True, text=True, timeout=30).stderr
    m = re.search(r"^TeamIdentifier=(\w+)$", out, re.M)
    return m.group(1) if m else None


def install_update(zip_path, autostart=False):
    """把下载好的新版本换上去：解开 → 核对签名和本程序是同一个开发者 → 等本程序退出后替换 .app 并重新打开。
    返回 None = 已经交给后台的替换脚本，调用方接着退出就行；否则返回出错原因（给日志看的，不是给用户看的）。"""
    import subprocess
    import tempfile
    bundle = app_bundle()
    if not bundle:
        return "not running from an app bundle"
    if "/AppTranslocation/" in bundle or not os.access(os.path.dirname(bundle), os.W_OK):
        return "app folder is not writable: %s" % bundle
    mine = _team_id(bundle)
    if not mine:
        return "this copy is not signed"
    work = tempfile.mkdtemp(prefix="runelingo-update-")
    if subprocess.run(["/usr/bin/ditto", "-x", "-k", zip_path, work], capture_output=True, timeout=300).returncode:
        return "cannot unpack"
    new = os.path.join(work, "RuneLingo.app")
    if not os.path.isdir(new):
        return "no app in the package"
    theirs = _team_id(new)
    if theirs != mine:
        return "signature mismatch: %s" % theirs
    script = os.path.join(work, "swap.sh")
    with open(script, "w", encoding="utf-8") as f:
        f.write("""#!/bin/sh
# 等旧程序退出（最多 30 秒），把旧的挪开、新的放进去；放不进去就把旧的挪回来。最后重新打开。
n=0
while kill -0 "$1" 2>/dev/null && [ $n -lt 300 ]; do sleep 0.1; n=$((n+1)); done
old="$3.old-$$"
if mv "$3" "$old"; then
  if mv "$2" "$3"; then rm -rf "$old"; else mv "$old" "$3"; fi
fi
[ -n "$RUNELINGO_UPDATE_NO_OPEN" ] || /usr/bin/open "$3"
rm -rf "$(dirname "$0")"
""")
    os.chmod(script, 0o700)
    # 重新打开后启动器照常自动开始翻译，autostart 用不上，留着只为和 Windows 的调用对齐
    subprocess.Popen(["/bin/sh", script, str(os.getpid()), new, bundle],
                     cwd="/", start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return None


def drawcheck(path):
    """排查用：环境变量 RUNELINGO_DRAWCHECK 指定一个路径时，每个 Tk 窗口进入主循环 3 秒后，
    把本程序所有可见窗口在屏幕上的真实画面存成 <路径>_<序号>.png，并在 <路径>.txt 里记下每个窗口最常见的颜色。
    抓的是本程序自己的窗口，不需要屏幕录制授权。只在这个环境变量存在时才装上。"""
    import tkinter
    from collections import Counter
    orig = tkinter.Misc.mainloop
    seen = []

    def grab(widget):
        try:
            _grab(widget)
        except Exception as e:
            with open(path + ".txt", "a", encoding="utf-8") as f:
                f.write("grab error %r\n---\n" % e)

    def _grab(widget):
        lines = []
        for i, nw in enumerate(AppKit.NSApp.windows()):
            if not nw.isVisible():
                continue
            img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow,
                                                 int(nw.windowNumber()), Quartz.kCGWindowImageBoundsIgnoreFraming)
            if img is None:
                lines.append("%d %s no image" % (i, nw.title()))
                continue
            png = "%s_%d_%d.png" % (path, len(seen), i)
            rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(img)
            rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, None).writeToFile_atomically_(png, True)
            w, h = int(rep.pixelsWide()), int(rep.pixelsHigh())
            colors = Counter()
            try:
                srgb = AppKit.NSColorSpace.sRGBColorSpace()
                for y in range(0, h, 8):
                    for x in range(0, w, 8):
                        c = rep.colorAtX_y_(x, y).colorUsingColorSpace_(srgb)
                        colors[(round(c.redComponent() * 255), round(c.greenComponent() * 255), round(c.blueComponent() * 255))] += 1
            except Exception as e:
                lines.append("%d color error %r" % (i, e))
            lines.append("%d %s %dx%d %s" % (i, nw.title(), w, h, colors.most_common(3)))
        try:
            top = widget.winfo_toplevel()
            kids = top.winfo_children()
            lines.append("tk %s %s scaling=%s top=%s bg=%s mapped=%s kids=%d first=%s" % (
                top.tk.call("info", "patchlevel"), top.tk.call("tk", "windowingsystem"), top.tk.call("tk", "scaling"),
                top, top.cget("bg"), top.winfo_ismapped(), len(kids),
                [(str(k), k.winfo_class(), k.winfo_ismapped(), k.winfo_width(), k.winfo_height()) for k in kids[:4]]))
            lines.append("app active=%s policy=%s pid=%d" % (AppKit.NSApp.isActive(), AppKit.NSApp.activationPolicy(), os.getpid()))
        except Exception as e:
            lines.append("tkinfo error %r" % e)
        seen.append(1)
        with open(path + ".txt", "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n---\n")

    def popup(widget):
        """再开一个小窗口（和程序里的各种对话框一样是 Toplevel），检查后开的窗口也画得出来。"""
        top = tkinter.Toplevel(widget)
        top.title("drawcheck-popup")
        top.configure(bg="#170e09")
        top.geometry("300x160+80+80")
        tkinter.Label(top, text="RuneLingo", bg="#170e09", fg="#e8c26f").pack(pady=50)

    def mainloop(self, n=0):
        if not seen and not getattr(self, "_rl_drawcheck", False):
            self._rl_drawcheck = True
            self.after(3000, lambda: grab(self))
            self.after(3500, lambda: popup(self))
            self.after(7000, lambda: grab(self))
        return orig(self, n)
    tkinter.Misc.mainloop = mainloop
