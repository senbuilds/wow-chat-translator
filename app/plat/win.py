"""Windows 上和系统打交道的那一层（user32 / gdi32 / kernel32）。名字和 mac.py 一一对应，说明见 plat/__init__.py。
这里的代码原先散在 app.py 和 launcher.py 里，搬过来时没有改做法。"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import string
import time

NAME = "win"
FONT = "Microsoft YaHei UI"         # 界面字体
FONT_LATIN = "Segoe UI"             # 大号的数字和品牌名
FONT_MONO = "Consolas"              # 兑换码、设备编号、排障记录
FONT_SCALE = 1.0                    # 字号要不要整体放大（macOS 上 Tk 的字号单位不一样）
CONFIG_DIR_NAME = "WoWChatTranslator"
UPDATE_FILE = "WoWTranslatorSetup-%s.exe"      # 下载到临时目录时用的文件名
UPDATE_SUFFIX = ""                             # 服务器上的更新信息：latest.json / beta.json
CURSOR_RESIZE = "size_nw_se"        # 拖窗口右下角改大小时的鼠标指针
PASTE_KEYS = "Ctrl+V"               # 写在说明文字里的粘贴键
TRANSPARENT_BG = None               # 翻译页透明底用的颜色名（None = 用 transparent_bg 把某个颜色设成透明）
GAME_PROGRAM = "Wow.exe"            # 给用户看的游戏程序名

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.IsWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetAncestor.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, wt.LONG]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

SRCCOPY = 0x00CC0020
GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = -20, 0x20, 0x08000000
WS_EX_TOOLWINDOW = 0x80
SW_SHOWNOACTIVATE, SW_HIDE = 4, 0
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
VK_CONTROL, VK_SHIFT, VK_MENU, VK_V, VK_T = 0x11, 0x10, 0x12, 0x56, 0x54


def set_dpi_aware():
    """按每个显示器自己的缩放来：窗口坐标就是屏幕上真实的像素。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def config_root():
    """放配置的上一级目录（%APPDATA%）。没有就返回 None。"""
    return os.environ.get("APPDATA")


def ui_scale(widget):
    """界面要放大几倍：按系统缩放（100% = 1.0）。"""
    return max(1.0, widget.winfo_fpixels("1i") / 96.0)


# ---------------------------------------------------------------------------
# 系统语言
# ---------------------------------------------------------------------------
_LANGIDS = {0x04: "zh", 0x09: "en", 0x12: "ko", 0x07: "de", 0x0C: "fr", 0x0A: "es", 0x16: "pt", 0x10: "it", 0x19: "ru"}
_HANT_LANGIDS = {0x0404, 0x0C04, 0x1404, 0x7C04}      # zh-TW、zh-HK、zh-MO、zh-Hant


def system_lang():
    """系统显示语言（zh / en / ko / de / fr / es / pt / it / ru 之一），认不出返回 None。"""
    try:
        return _LANGIDS.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF)
    except Exception:
        return None


def system_variant():
    """显示语言是繁体中文 → hant；是简体中文 → hans；不是中文就看区域设置（香港、台湾、澳门 → hant）。"""
    try:
        k = ctypes.windll.kernel32
        ui = k.GetUserDefaultUILanguage()
        if ui & 0x3FF == 0x04:
            return "hant" if ui in _HANT_LANGIDS else "hans"
        buf = ctypes.create_unicode_buffer(85)
        if k.GetUserDefaultLocaleName(buf, 85):
            name = buf.value.lower()
            if name.startswith(("zh-tw", "zh-hk", "zh-mo")) or "hant" in name:
                return "hant"
    except Exception:
        pass
    return "hans"


# ---------------------------------------------------------------------------
# 屏幕和窗口
# ---------------------------------------------------------------------------
def virtual_screen():
    """所有显示器合起来的范围 (左, 上, 宽, 高)。副屏在主屏左边 / 上面时左、上是负数。"""
    g = user32.GetSystemMetrics
    return g(76), g(77), g(78), g(79)


def screen_metrics():
    """(主屏宽, 主屏高, 显示器个数)，排障记录用。"""
    g = user32.GetSystemMetrics
    return g(0), g(1), g(80)


def window_process(hwnd):
    """窗口所属程序的完整路径和启动时间（时间戳）。读不到就是 (None, None)。只查这两样，不读它的内存。"""
    try:
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None, None
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wt.HANDLE
        h = k32.OpenProcess(0x1000, False, pid.value)             # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None, None
        try:
            buf = ctypes.create_unicode_buffer(520)
            size = wt.DWORD(520)
            k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
            path = buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else None
            made, gone, kern, user = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
            k32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
            started = None
            if k32.GetProcessTimes(h, ctypes.byref(made), ctypes.byref(gone), ctypes.byref(kern), ctypes.byref(user)):
                ticks = (made.dwHighDateTime << 32) | made.dwLowDateTime
                started = ticks / 1e7 - 11644473600                # 1601 年起的 100 纳秒 -> Unix 时间戳
            return path, started
        finally:
            k32.CloseHandle.argtypes = [wt.HANDLE]
            k32.CloseHandle(h)
    except Exception:
        return None, None


def window_dpi(hwnd):
    """窗口的 DPI，以及它怎么对待系统缩放（0 = 不管缩放，系统会把整个画面放大；1 = 跟主屏；2 = 跟所在的屏）。
    查不到就是 (0, -1)。只问系统这个窗口的显示属性。"""
    try:
        dpi = int(user32.GetDpiForWindow(wt.HWND(hwnd)))
        user32.GetWindowDpiAwarenessContext.restype = ctypes.c_void_p
        ctx = user32.GetWindowDpiAwarenessContext(wt.HWND(hwnd))
        aware = int(user32.GetAwarenessFromDpiAwarenessContext(ctypes.c_void_p(ctx)))
        return dpi, aware
    except Exception:
        return 0, -1


def find_game_windows(is_game_window, skip_classes=()):
    """所有看起来是游戏的窗口，正在前台的排最前。is_game_window(标题, 窗口类名, 程序路径=None) 由调用方给。"""
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, buf, 128)
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value in skip_classes:
                return True
            rect = wt.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            if rect.right < 640 or rect.bottom < 480:
                return True
            # 标题对得上就不用查进程；对不上的大窗口再看它是不是游戏程序
            if is_game_window(buf.value, cls.value) or is_game_window("", cls.value, window_process(hwnd)[0]):
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    front = user32.GetForegroundWindow()
    found.sort(key=lambda h: h != front)
    return found


def window_alive(hwnd):
    return bool(hwnd and user32.IsWindow(hwnd))


def window_minimized(hwnd):
    return bool(hwnd and user32.IsIconic(hwnd))


def front_window():
    """现在在前台的窗口。"""
    return user32.GetForegroundWindow()


def is_front(hwnd):
    """这个窗口是不是现在的前台窗口。"""
    return bool(hwnd) and user32.GetForegroundWindow() == hwnd


def front_is_me():
    """在前台的是不是本程序自己的窗口（翻译页、字幕）。"""
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
    return pid.value == os.getpid()


def front_title():
    """前台窗口的标题（调试模式认「假游戏」窗口用）。"""
    buf = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 64)
    return buf.value


def activate_window(hwnd):
    """把前台交给这个窗口。"""
    user32.SetForegroundWindow(hwnd)


def client_size(hwnd):
    """游戏画面的宽高，单位是抓图用的像素。"""
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    return rect.right, rect.bottom


def capture_origin(hwnd):
    """游戏画面左上角在哪，按 Grabber.grab 用的坐标。Windows 上抓的是屏幕，所以就是屏幕坐标。"""
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def ui_origin(hwnd):
    """游戏画面左上角在哪，按摆窗口用的坐标（Tk 的屏幕坐标）。Windows 上和 capture_origin 一样。"""
    return capture_origin(hwnd)


def backing_scale(hwnd):
    """抓到的一个像素是摆窗口坐标的几分之一：Windows 上两种坐标是同一种，1.0。"""
    return 1.0


def client_rect_ui(hwnd):
    """游戏画面在屏幕上的 (x, y, 宽, 高)，按摆窗口用的坐标。"""
    x, y = ui_origin(hwnd)
    w, h = client_size(hwnd)
    return x, y, w, h


def window_details(hwnd, w, h):
    """排障记录里关于游戏窗口的几个数：是不是铺满屏幕、DPI、对系统缩放的态度。"""
    dpi, aware = window_dpi(hwnd)
    g = user32.GetSystemMetrics
    return {"full": bool(w >= g(0) and h >= g(1)), "dpi": dpi, "aware": aware}


def capture_bounds():
    """能抓到画面的范围 (左, 上, 宽, 高)，按 Grabber.grab 用的坐标：所有显示器合起来。"""
    return virtual_screen()


def capture_access(ask=False):
    """系统让不让读屏幕。Windows 不需要授权。"""
    return True


def paste_access(ask=False):
    """系统让不让替用户按键。Windows 不需要授权。"""
    return True


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class Grabber:
    """从屏幕上抓一小块区域的像素。"""

    def __init__(self, width, height):
        self.w, self.h = width, height
        self.window = None                      # 抓的是哪个游戏窗口（macOS 上按窗口抓；这里抓屏幕，用不到）
        self.screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(self.screen)
        self.bmp = gdi32.CreateCompatibleBitmap(self.screen, width, height)
        self.stock = gdi32.SelectObject(self.mem, self.bmp)
        self.info = BITMAPINFOHEADER()
        self.info.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        self.info.biWidth, self.info.biHeight = width, -height   # 负数 = 自上而下
        self.info.biPlanes, self.info.biBitCount = 1, 32
        self.buf = (ctypes.c_ubyte * (width * height * 4))()

    def grab(self, x, y):
        """抓一块屏幕。返回抓到了没有：系统调用失败时缓冲区里是上一次的内容或全黑，不能当成游戏画面去判断。"""
        gdi32.SelectObject(self.mem, self.bmp)
        ok = bool(gdi32.BitBlt(self.mem, 0, 0, self.w, self.h, self.screen, x, y, SRCCOPY))
        # GetDIBits 要求位图当前没被选进任何 DC
        gdi32.SelectObject(self.mem, self.stock)
        ok = bool(gdi32.GetDIBits(self.screen, self.bmp, 0, self.h, self.buf, ctypes.byref(self.info), 0)) and ok
        return ok

    def pixel(self, x, y):
        i = (y * self.w + x) * 4
        return self.buf[i + 2], self.buf[i + 1], self.buf[i]   # BGRA -> RGB

    def close(self):
        """不用了：释放截屏用的系统资源（看 Discord 叠加层时会按区域大小换着用几个）。"""
        try:
            gdi32.SelectObject(self.mem, self.stock)
            gdi32.DeleteObject(self.bmp)
            gdi32.DeleteDC(self.mem)
            user32.ReleaseDC(None, self.screen)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 按键
# ---------------------------------------------------------------------------
ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", INPUTUNION)]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]


def keys_held():
    """用户是不是还按着修饰键或 T（按着的时候替他按粘贴会变成别的组合键）。"""
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (VK_CONTROL, VK_SHIFT, VK_MENU, VK_T))


def alt_down():
    return bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)


def press_paste():
    """替用户按一次 Ctrl+V。"""
    seq = [(VK_CONTROL, 0), (VK_V, 0), (VK_V, 2), (VK_CONTROL, 2)]   # 2 = 松开
    inputs = (INPUT * len(seq))()
    for i, (vk, flags) in enumerate(seq):
        inputs[i].type = 1
        inputs[i].u.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0)
    user32.SendInput(len(seq), inputs, ctypes.sizeof(INPUT))


# ---------------------------------------------------------------------------
# 翻译页窗口：浮在游戏上面、鼠标点得穿、不抢键盘
# ---------------------------------------------------------------------------
def background_process():
    """翻译进程起来时调：Windows 上什么也不用做（macOS 上要声明自己不进程序坞、不抢前台）。"""


def toplevel_handle(tk_window):
    """Tk 窗口在系统里的句柄。"""
    tk_window.update_idletasks()
    return user32.GetAncestor(tk_window.winfo_id(), 2)


def click_through(tk_window, on):
    """on：鼠标点击穿过去落到游戏上，窗口也不会被激活。"""
    hwnd = toplevel_handle(tk_window)
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    flags = WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | flags) if on else (style & ~flags))


def transparent_bg(tk_window, color):
    """窗口里这个颜色的地方变成透明（color 为空 = 取消）。"""
    tk_window.attributes("-transparentcolor", color or "")


def keep_on_top(tk_window):
    tk_window.attributes("-topmost", True)


# ---------------------------------------------------------------------------
# 只开一个
# ---------------------------------------------------------------------------
_locks = {}


def lock_taken(name, wait=2.0):
    """占一个全系统唯一的名字（命名互斥量）。返回 True = 已经被另一个进程占着（等了 wait 秒还在）。
    占不了（极少见）当成没人占，宁可多开也别打不开。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wt.HANDLE
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        deadline = time.monotonic() + wait
        while True:
            ctypes.set_last_error(0)
            handle = k32.CreateMutexW(None, False, name)
            if not handle:
                return False
            if ctypes.get_last_error() != 183:          # 183 = ERROR_ALREADY_EXISTS
                _locks[name] = handle
                return False
            k32.CloseHandle(handle)                      # 必须关掉：自己攥着这个句柄，旧进程退了互斥量也不会消失
            if time.monotonic() >= deadline:
                return True
            time.sleep(0.2)
    except Exception:
        return False


def try_lock(name):
    """试着占一次名字。返回 "ok"（占到了）、"taken"（别人占着）、"error"（占不了，照常启动）。"""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    except Exception:
        return "error"
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if handle and err != 183:                        # 183 = ERROR_ALREADY_EXISTS；不是它就说明锁是我们新建的
        _locks[name] = handle
        return "ok"
    if handle:
        kernel32.CloseHandle(handle)
        return "taken"
    return "taken" if err == 5 else "error"          # 5 = 拒绝访问：锁在一个「以管理员身份运行」的程序手里，也算已存在


def unlock(name):
    handle = _locks.pop(name, None)
    if handle:
        try:
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))
        except Exception:
            pass


def show_window_titled(titles):
    """把标题是 titles 之一的窗口提到前面（最小化了就还原）。找到了返回 True。"""
    try:
        u = ctypes.WinDLL("user32")
        u.FindWindowW.restype = ctypes.c_void_p     # 窗口句柄是指针大小，默认的 int 在 64 位上会截断
        u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        for fn in (u.IsIconic, u.SetForegroundWindow):
            fn.argtypes = [ctypes.c_void_p]
        u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        for title in titles:
            hwnd = u.FindWindowW(None, title)
            if hwnd:
                if u.IsIconic(hwnd):
                    u.ShowWindow(hwnd, 9)           # SW_RESTORE：最小化了就还原
                u.SetForegroundWindow(hwnd)
                return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# 启动器用的
# ---------------------------------------------------------------------------
def dark_titlebar(win):
    """Windows 10/11 的标题栏改成深色，和窗口里面一致。不支持的系统什么也不做。"""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        on = ctypes.c_int(1)
        for attr in (20, 19):                    # DWMWA_USE_IMMERSIVE_DARK_MODE（新 / 旧编号）
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
    except Exception:
        pass


def set_icon(win, ico_path):
    """窗口图标。"""
    win.iconbitmap(ico_path)


def desktop_dir():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)      # CSIDL_DESKTOPDIRECTORY
    return buf.value


def has_game_program(folder_names):
    """一个文件夹里的这些名字中有没有游戏程序。"""
    return any(n.lower().startswith("wow") and n.lower().endswith(".exe") for n in folder_names)


def battlenet_install_paths():
    """战网记的魔兽安装位置：%ProgramData%\\Battle.net\\Agent\\product.db 里存着各个游戏的安装路径（二进制里的普通字符串），
    %APPDATA%\\Battle.net\\Battle.net.config 里有默认安装位置。只返回文件夹路径，不保证是魔兽的（调用方再核对）。"""
    out = []
    db = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Battle.net", "Agent", "product.db")
    try:
        with open(db, "rb") as f:
            raw = f.read(4 * 1024 * 1024)
        for m in re.finditer(rb"[A-Za-z]:[/\\][^\x00-\x1f\"<>|*?]{1,240}", raw):
            text = m.group(0).decode("utf-8", "ignore").rstrip("/\\ ")
            if "warcraft" in text.lower() or "wow" in text.lower():
                out.append(text)
    except OSError:
        pass
    cfg = os.path.join(os.environ.get("APPDATA", ""), "Battle.net", "Battle.net.config")
    try:
        with open(cfg, encoding="utf-8", errors="replace") as f:
            default = json.load(f).get("Client", {}).get("Install", {}).get("DefaultInstallPath")
        if default:
            out += [default, os.path.join(default, "World of Warcraft")]
    except (OSError, ValueError, AttributeError):
        pass
    return out


def game_dir_candidates():
    """可能装着魔兽的文件夹，按可信程度排：注册表、战网记的安装位置、各个盘的常见位置、各个盘根目录下名字带 Warcraft 的文件夹。"""
    candidates = []
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for key in (r"SOFTWARE\WOW6432Node\Blizzard Entertainment\World of Warcraft",
                        r"SOFTWARE\Blizzard Entertainment\World of Warcraft"):
                try:
                    with winreg.OpenKey(root, key) as k:
                        candidates.append(winreg.QueryValueEx(k, "InstallPath")[0])
                except OSError:
                    pass
    except ImportError:
        pass
    candidates += battlenet_install_paths()
    roots = [d + ":\\" for d in string.ascii_uppercase if os.path.isdir(d + ":\\")]
    for root in roots:
        for sub in ("World of Warcraft", r"Program Files (x86)\World of Warcraft", r"Program Files\World of Warcraft",
                    r"Games\World of Warcraft", r"Battle.net\World of Warcraft"):
            candidates.append(os.path.join(root, sub))
    for root in roots:                                  # 例如 D:\魔兽\World of Warcraft、E:\WoW
        try:
            for name in os.listdir(root):
                low = name.lower()
                if "warcraft" in low or "wow" in low or "魔兽" in name or "魔獸" in name:
                    candidates.append(os.path.join(root, name))
        except OSError:
            pass
    return candidates
