"""语音字幕（测试功能）在这台电脑上做的那一半：只录 Discord 放出来的声音，切成一句一句。

识别不在本机做。切好的每一句交给 app.py，由它发到翻译服务：服务器识别成文字、和聊天一样翻译后发回来。
这里不存声音；没人说话时什么也不发。只依赖标准库。

按进程录音的 process_identity / _activate / stream_process 这几段取自 VoxGo
（https://github.com/zxbb1190/VoxGo_game_voice_trans，voxgo/audio/process_loopback.py，GPL-3.0），
改动：去掉了对 VoxGo 配置和采集基类的依赖；stream_process 的采样格式改成可传入；新增按程序名找进程。
用的是 Windows 公开接口 ActivateAudioInterfaceAsync（Windows 11 / 版本号 20348 起才有按进程录音）。
不读其他程序的内存，不碰 Discord 的任何接口；录不到游戏的声音，也录不到你自己的麦克风。
"""
import re
import array
import ctypes as C
from ctypes import wintypes as W
import math
import sys
import threading
import time
import uuid

DEFAULTS = {"enabled": False, "app": "Discord.exe", "subs": True}     # subs：游戏画面下方的电影字幕（前面带 Discord 叠加层上截的头像和名字）


def settings(cfg):
    """配置里语音字幕那一块，缺的补默认值。"""
    saved = cfg.get("voice") if isinstance(cfg, dict) else None
    out = dict(DEFAULTS)
    if isinstance(saved, dict):
        out.update({k: saved[k] for k in DEFAULTS if k in saved})
    out["enabled"] = bool(out["enabled"])
    out["app"] = str(out["app"] or DEFAULTS["app"])
    out["subs"] = bool(out["subs"])
    return out


def supported():
    return not support_error()


# ---------------------------------------------------------------------------
# 切句：按音量。Discord 没人说话时放出来的是纯静音，所以按音量切就够了；
# 提示音、音乐这些不是人声的，由服务器识别时的人声检测去掉。
# ---------------------------------------------------------------------------
RATE = 16000
FRAME = 320                    # 20 毫秒
START_DB = -42.0               # 高过这个音量算有人说话
END_SILENCE = 0.6              # 安静这么久算一句说完。边说边出以后切早了只是分成两行，所以比整句识别时的 0.8 秒短
PAUSE = 0.35                   # 安静这么久就先告诉服务器「可能说完了」，让它把整句的字先给出来；真说完还是等 END_SILENCE
MIN_SPEECH = 0.30              # 比这还短的不送去识别（咳嗽、按键声）
MAX_SPEECH = 9.0               # 一口气说太长就先切一段，字幕不能等太久
PRE_ROLL = 0.20                # 开头往前多留一点，免得第一个字被切掉


_FILLER_CHARS = set("嗯哦噢喔啊呃唔哎诶欸额哼呀嘿咦嗷呜")      # 不含「哈」「呵」：笑也是话
_FILLER_WORDS = {"um", "umm", "uh", "uhh", "oh", "ah", "ahh", "hmm", "hm", "mm", "mhm", "er", "erm", "huh", "eh", "uh-huh", "mmm", "ooh", "aw"}


def is_noise(text):
    """识别出来的这句不是话：只有语气词（嗯、哦、um、oh……），或者同一个字一直重复（「咚咚咚咚咚」，多半是游戏声、敲键盘）。
    这种不显示字幕。2026-12-08 在 Sen 的真实 Discord 声音里，23 句有 9 句是这种。"""
    t = "".join(ch for ch in str(text or "") if ch.isalnum() or ch in "'-").lower()
    if not t:
        return True
    if all(ch in _FILLER_CHARS for ch in t):
        return True
    words = [w for w in re.split(r"[^a-z'-]+", str(text).lower()) if w]
    if words and "".join(words) == t and all(w in _FILLER_WORDS for w in words):
        return True
    # 同一个汉字连着重复（「咚咚咚咚咚」）；数字不算（「666」「111」在游戏里有意思），「哈哈哈」是笑也不算
    return len(t) >= 3 and len(set(t)) == 1 and "一" <= t[0] <= "鿿" and t[0] not in "哈呵"


def frame_db(frame):
    """一小段 16 位声音（array('h')）的音量（dBFS）。纯静音返回 -120。"""
    if not len(frame):
        return -120.0
    rms = math.sqrt(sum(v * v for v in frame) / len(frame)) / 32768.0
    return 20.0 * math.log10(rms) if rms > 1e-6 else -120.0


class Segmenter:
    """把连续的声音切成一句一句。两种用法：
    events(字节) → 这次喂进去以后发生的事，按顺序：("start", 开头的声音)、("data", 接着的声音)、("pause", b"")（安静了 0.35 秒，可能说完了，也可能只是句中停顿）、("end", 结尾的声音)、
    ("drop",)（开了头但太短，不算一句话：咳嗽、按键声）。边说边送用这个。
    feed(字节) → 这次喂进去以后说完的句子列表（每句是完整的字节）。
    声音都是 16 kHz 单声道 16 位小端。句中安静的那几帧先扣着：又有声音了就一起给出去，确认说完了只给 0.2 秒。"""

    def __init__(self):
        self.tail = b""                              # 还不够一帧的零头
        self.pre = []                                # 没人说话时最近的几帧（给下一句当开头）
        self.active = False                          # 正在说一句话
        self.frames = 0                              # 这一句到现在多少帧（含扣着的）
        self.voiced = 0                              # 这一句里有声音的帧数
        self.held = []                               # 这一句末尾连续安静的帧（扣着没给出去）
        self.whole = []                              # feed 用：正在攒的这一句

    def events(self, pcm):
        data = self.tail + pcm
        size = FRAME * 2
        usable = len(data) - len(data) % size
        self.tail = data[usable:]
        out, run = [], []                            # run：这次喂进来、还没给出去的连续有声帧

        def flush(kind="data"):
            if run or kind != "data":
                out.append((kind, b"".join(run)))
                del run[:]

        for i in range(0, usable, size):
            frame = data[i:i + size]
            loud = frame_db(array.array("h", frame)) > START_DB
            if not self.active:
                if loud:
                    self.active, self.frames, self.voiced, self.held = True, len(self.pre) + 1, 1, []
                    run.extend(self.pre + [frame])
                    self.pre = []
                    flush("start")
                else:
                    self.pre.append(frame)
                    del self.pre[:-int(PRE_ROLL * RATE / FRAME)]
                continue
            self.frames += 1
            if loud:
                self.voiced += 1
                run.extend(self.held + [frame])
                self.held = []
            else:
                self.held.append(frame)
                if len(self.held) == int(PAUSE * RATE / FRAME):
                    flush()
                    out.append(("pause", b""))
            if len(self.held) * FRAME / RATE >= END_SILENCE or self.frames * FRAME / RATE >= MAX_SPEECH:
                if self.voiced * FRAME / RATE >= MIN_SPEECH:
                    run.extend(self.held[:int(0.2 * RATE / FRAME)])
                    flush("end")
                else:
                    del run[:]
                    out.append(("drop",))
                self.active, self.held = False, []
        flush()
        return out

    def feed(self, pcm):
        done = []
        for event in self.events(pcm):
            if event[0] == "drop":
                self.whole = []
                continue
            self.whole.append(event[1])
            if event[0] == "end":
                done.append(b"".join(self.whole))
                self.whole = []
        return done


class Listener:
    """后台线程：等 Discord 打开 → 只录它的声音 → 切句。on_event 在这个线程里被调用：
    {"ev": "state", "s": "waiting_app" | "listening" | "unsupported"}、一句话边说边给：{"ev": "start" | "data" | "pause" | "end", "pcm": 字节}，太短不算数的给 {"ev": "drop"}。
    stop() 之后不再有任何回调。Discord 关了再开、录音中途出错，都是过 3 秒自己重来。"""

    def __init__(self, app_exe, on_event):
        self.app_exe, self.on_event = app_exe, on_event
        self.cancel = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.cancel.set()

    def _emit(self, item):
        if not self.cancel.is_set():
            try:
                self.on_event(item)
            except Exception:
                pass

    def _run(self):
        if support_error():
            self._emit({"ev": "state", "s": "unsupported"})
            return
        while not self.cancel.is_set():
            target = find_app(self.app_exe)
            if not target:
                self._emit({"ev": "state", "s": "waiting_app"})
                self.cancel.wait(3)
                continue
            seg = Segmenter()
            gone = threading.Event()                 # Discord 退出了：停这一轮录音，回去等它再打开

            def watch():
                while not self.cancel.wait(3) and not gone.is_set():
                    if process_identity(target["pid"]) != target:
                        gone.set()

            def on_pcm(pcm):
                for event in seg.events(pcm):
                    self._emit({"ev": event[0], "pcm": event[1] if len(event) > 1 else b""})

            stop = _Either(self.cancel, gone)
            threading.Thread(target=watch, daemon=True).start()
            try:
                stream_process(target["pid"], stop, lambda: self._emit({"ev": "state", "s": "listening"}),
                               on_pcm, rate=RATE, channels=1)
                self.fails = 0
            except Exception as e:
                # 录不到 Discord 的声音（系统的录音接口没开起来）：以前这里什么都不说，卡片一直停在「正在启动…」。
                # 3 秒后照样重试；连着失败两次以上才告诉用户，偶尔一次（Discord 正在退出）不打扰。
                self.fails = getattr(self, "fails", 0) + 1
                code = getattr(e, "winerror", None) or getattr(e, "hresult", None) or 0
                self._emit({"ev": "capture_error", "n": self.fails, "kind": type(e).__name__[:40],
                            "code": int(code) & 0xFFFFFFFF if isinstance(code, int) else 0})
                if self.fails >= 2:
                    self._emit({"ev": "state", "s": "capture_error"})
            gone.set()
            self.cancel.wait(3)


class _Either:
    """两个 Event 里任意一个被设置就算设置（stream_process 只认一个取消信号）。"""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def is_set(self):
        return self.a.is_set() or self.b.is_set()

    def wait(self, timeout=None):
        if self.a.wait(timeout):
            return True
        return self.b.is_set()


# ---------------------------------------------------------------------------
# 按进程录音
# ---------------------------------------------------------------------------
MIN_BUILD = 20348


def support_error():
    if sys.platform != "win32" or sys.getwindowsversion().build < MIN_BUILD:
        return "need_win11"
    return ""


class _ProcessEntry(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", C.c_size_t), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", C.c_long), ("dwFlags", W.DWORD),
                ("szExeFile", C.c_wchar * 260)]


def processes():
    """系统里现在所有进程：[(pid, 父进程 pid, 程序文件名)]。"""
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
    kernel.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [W.HANDLE, C.POINTER(_ProcessEntry)]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    if not snap or snap == W.HANDLE(-1).value:
        return []
    out = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = C.sizeof(entry)
        ok = kernel.Process32FirstW(snap, C.byref(entry))
        while ok:
            out.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile))
            ok = kernel.Process32NextW(snap, C.byref(entry))
    finally:
        kernel.CloseHandle(snap)
    return out


def pick_root(procs, exe_name):
    """procs 里叫 exe_name 的进程中，最上面的那个（它的父进程不叫这个名字）。Discord 开着时有六七个 Discord.exe，
    声音是其中一个子进程放的；录最上面那个并带上整棵进程树，就不用管是哪个子进程。找不到返回 None。"""
    want = exe_name.casefold()
    same = {pid: parent for pid, parent, name in procs if name.casefold() == want}
    roots = sorted(pid for pid, parent in same.items() if parent not in same)
    return roots[0] if roots else None


# Discord 的测试版是另外的程序名。设置里没改过程序名（还是 Discord.exe）时，这几个也认。
DISCORD_BUILDS = ("Discord.exe", "DiscordPTB.exe", "DiscordCanary.exe")


def find_app(exe_name):
    """正在运行的 exe_name 的身份（pid / 路径 / 启动时间），没在运行返回 None。"""
    procs = processes()
    names = DISCORD_BUILDS if exe_name.casefold() == DISCORD_BUILDS[0].casefold() else (exe_name,)
    for name in names:
        pid = pick_root(procs, name)
        ident = process_identity(pid) if pid else None
        if ident:                       # 刚退出或读不到身份：接着试下一个版本（PTB / Canary），别直接放弃
            return ident
    return None


def process_identity(pid):
    """Path and creation time protect against PID reuse, without debug privilege."""
    if sys.platform != "win32" or not pid:
        return None
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    kernel.GetProcessTimes.argtypes = [W.HANDLE] + [C.POINTER(W.FILETIME)] * 4
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        size = W.DWORD(32768)
        path = C.create_unicode_buffer(size.value)
        times = [W.FILETIME() for _ in range(4)]
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, C.byref(size)):
            return None
        if not kernel.GetProcessTimes(handle, *(C.byref(t) for t in times)):
            return None
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return {"pid": int(pid), "path": path.value, "started": created}
    finally:
        kernel.CloseHandle(handle)


class _Guid(C.Structure):
    _fields_ = [("bytes", C.c_ubyte * 16)]


def _guid(value):
    return _Guid((C.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))


def _method(ptr, index, *args):
    table = C.cast(ptr, C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(C.c_long, C.c_void_p, *args)(table[index])


def _check(hr):
    if hr < 0:
        raise OSError(f"Windows audio error 0x{hr & 0xffffffff:08X}")


def _release(ptr):
    if ptr:
        _method(ptr, 2)(ptr)


class _WaveFormat(C.Structure):
    _pack_ = 2
    _fields_ = [("tag", W.WORD), ("channels", W.WORD), ("rate", W.DWORD),
                ("bytes_per_second", W.DWORD), ("align", W.WORD),
                ("bits", W.WORD), ("extra", W.WORD)]


# Async activation may complete after a timeout. Retain the COM callback until
# Windows releases its final reference, even when the capture has been stopped.
_pending_callbacks = {}
_retired_callbacks = []


def _activate(pid, cancel):
    # Do not free a ctypes callback thunk while its native Release call returns.
    now = time.monotonic()
    _retired_callbacks[:] = [(when, refs) for when, refs in _retired_callbacks if now - when < 60]
    class Blob(C.Structure):
        _fields_ = [("size", W.ULONG), ("data", C.c_void_p)]

    class Value(C.Union):
        _fields_ = [("blob", Blob), ("padding", C.c_ubyte * (16 if C.sizeof(C.c_void_p) == 8 else 8))]

    class Variant(C.Structure):
        _fields_ = [("vt", W.WORD), ("reserved", W.WORD * 3), ("value", Value)]

    params = (W.DWORD * 3)(1, pid, 0)  # process loopback, include target process tree
    variant = Variant(65, (W.WORD * 3)(), Value(blob=Blob(C.sizeof(params), C.addressof(params))))
    iid = _guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
    done = threading.Event()
    state = {"refs": 1}
    qi_type = C.WINFUNCTYPE(C.c_long, C.c_void_p, C.POINTER(_Guid), C.POINTER(C.c_void_p))
    ref_type = C.WINFUNCTYPE(W.ULONG, C.c_void_p)
    complete_type = C.WINFUNCTYPE(C.c_long, C.c_void_p, C.c_void_p)
    supported = {uuid.UUID(v).bytes_le for v in (
        "00000000-0000-0000-C000-000000000046",  # IUnknown
        "94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90",  # IAgileObject
        "41D949AB-9862-444A-80F6-C261334DA5EB",  # completion handler
    )}

    @qi_type
    def query(this, requested, output):
        if bytes(requested.contents.bytes) in supported:
            output[0] = this
            addref(this)
            return 0
        output[0] = None
        return -2147467262

    @ref_type
    def addref(_):
        state["refs"] += 1
        return state["refs"]

    @ref_type
    def release(this):
        state["refs"] -= 1
        if not state["refs"]:
            refs = _pending_callbacks.pop(this, None)
            if refs:
                _retired_callbacks.append((time.monotonic(), refs))
        return state["refs"]

    @complete_type
    def completed(_, operation):
        state["operation"] = operation
        _method(operation, 1)(operation)  # keep alive for the worker to read result
        done.set()
        return 0

    table = (C.c_void_p * 4)(*(C.cast(f, C.c_void_p).value for f in (query, addref, release, completed)))
    instance = C.pointer(C.cast(table, C.c_void_p))
    address = C.cast(instance, C.c_void_p).value
    _pending_callbacks[address] = (instance, table, query, addref, release, completed, params, variant)
    operation = C.c_void_p()
    api = C.WinDLL("Mmdevapi").ActivateAudioInterfaceAsync
    api.argtypes = [W.LPCWSTR, C.POINTER(_Guid), C.POINTER(Variant), C.c_void_p, C.POINTER(C.c_void_p)]
    api.restype = C.c_long
    try:
        _check(api("VAD\\Process_Loopback", C.byref(iid), C.byref(variant), instance, C.byref(operation)))
        # The native async operation has no cancellation API. Worker waits for its
        # completion; callers can stop immediately without releasing live callbacks.
        done.wait()
        result, unknown, client = C.c_long(), C.c_void_p(), C.c_void_p()
        try:
            _check(_method(operation, 3, C.POINTER(C.c_long), C.POINTER(C.c_void_p))(
                operation, C.byref(result), C.byref(unknown)))
            _check(result.value)
            if cancel.is_set():
                raise RuntimeError("Capture cancelled")
            _check(_method(unknown, 0, C.POINTER(_Guid), C.POINTER(C.c_void_p))(
                unknown, C.byref(iid), C.byref(client)))
            return client
        finally:
            _release(unknown)
            _release(state.get("operation"))
    finally:
        _release(operation)
        release(address)


def stream_process(pid, cancel, on_ready, on_pcm, rate=44100, channels=2):
    """Read PCM16 from one process tree. 44.1 kHz stereo is the documented sample format;
    other rates rely on the system converter (AUTOCONVERTPCM | SRC_DEFAULT_QUALITY)."""
    ole = C.OleDLL("ole32")
    _check(ole.CoInitializeEx(None, 0))
    client = capture = None
    try:
        client = _activate(pid, cancel)
        align = 2 * channels
        fmt = _WaveFormat(1, channels, rate, rate * align, align, 16, 0)
        _check(_method(client, 3, C.c_int, W.DWORD, C.c_longlong, C.c_longlong,
                       C.POINTER(_WaveFormat), C.c_void_p)(client, 0, 0x88020000, 200000, 0, C.byref(fmt), None))
        capture = C.c_void_p()
        iid = _guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317")
        _check(_method(client, 14, C.POINTER(_Guid), C.POINTER(C.c_void_p))(
            client, C.byref(iid), C.byref(capture)))
        _check(_method(client, 10)(client))
        on_ready()
        while not cancel.wait(0.01):
            frames = W.UINT()
            _check(_method(capture, 5, C.POINTER(W.UINT))(capture, C.byref(frames)))
            while frames.value and not cancel.is_set():
                data, count, flags = C.c_void_p(), W.UINT(), W.DWORD()
                _check(_method(capture, 3, C.POINTER(C.c_void_p), C.POINTER(W.UINT),
                               C.POINTER(W.DWORD), C.c_void_p, C.c_void_p)(
                    capture, C.byref(data), C.byref(count), C.byref(flags), None, None))
                try:
                    pcm = bytes(count.value * align) if flags.value & 2 else C.string_at(data, count.value * align)
                    on_pcm(pcm)
                finally:
                    _check(_method(capture, 4, W.UINT)(capture, count.value))
                _check(_method(capture, 5, C.POINTER(W.UINT))(capture, C.byref(frames)))
        _check(_method(client, 11)(client))
    finally:
        _release(capture)
        _release(client)
        ole.CoUninitialize()
