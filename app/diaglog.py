"""排障记录：把「连接过程里发生了什么」记在本机，用户反馈问题时可以选择一起发给作者（默认不上传，只有反馈时勾了才发）。

记在 %APPDATA%\\WoWChatTranslator\\diag.jsonl，一行一件事：时间、哪个程序（L 启动器 / O 翻译窗口）、事件名、几个数字或短代号。
例：{"t": 1796150000, "p": "O", "e": "win", "w": 1920, "h": 1080, "full": true, "flavor": "_forever_"}

**绝不记**：聊天内容、角色名、兑换码、密钥、设备编号、带用户名的文件路径。
这一条靠 _clean 把关：字段名只能是小写字母，值只能是数字、开关，或者由字母数字和少量符号组成的短代号（最长 48 个字符，
不能有中文、空格以外的标点）。调用的地方也不要把别人说的话、名字往里传——传了也会被丢掉大半，但别指望它。

文件最大约 200 KB，超了就丢掉最早的一半。翻译窗口和启动器是两个进程，都往里追加（每次一小行，整行写入）。
"""
import json
import os
import re
import sys
import threading
import time
import traceback

MAX_BYTES, KEEP_BYTES = 200_000, 100_000
_KEY = re.compile(r"[a-z_]{1,16}\Z")
_CODE = re.compile(r"[A-Za-z0-9_.:+\-/ ]{0,48}\Z")
_lock = threading.Lock()
_path = None
_who = "?"
_last = {}


def init(path, who):
    """path：记录文件放哪；who：L（启动器）或 O（翻译窗口）。没 init 之前 note() 什么都不做。"""
    global _path, _who
    _path, _who = path, who


def _clean(fields):
    out = {}
    for k, v in fields.items():
        if not _KEY.match(str(k)):
            continue
        if isinstance(v, bool) or v is None:
            out[k] = v
        elif isinstance(v, int):
            out[k] = max(-10 ** 9, min(10 ** 9, v))
        elif isinstance(v, float):
            out[k] = round(v, 3)
        elif isinstance(v, str) and _CODE.match(v):
            out[k] = v
        # 其他的（含中文的字符串、列表、太长的）一律不记
    return out


def note(event, **fields):
    """记一件事。出什么错都不往外抛：记不下来就算了，不能因为记日志影响翻译。"""
    if not _path or not _KEY.match(event):
        return
    try:
        row = {"t": int(time.time()), "p": _who, "e": event}
        row.update(_clean(fields))
        line = json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n"
        with _lock:
            try:
                if os.path.getsize(_path) > MAX_BYTES:
                    _trim()
            except OSError:
                pass
            with open(_path, "a", encoding="ascii") as f:
                f.write(line)
    except Exception:
        pass


def change(event, **fields):
    """和上一次记的不一样才记（状态类的事件：每秒都在看，只有变了才值得记）。"""
    key = _clean(fields)
    if _last.get(event) == key:
        return
    _last[event] = key
    note(event, **fields)


def _trim():
    with open(_path, "rb") as f:
        f.seek(-KEEP_BYTES, os.SEEK_END)
        data = f.read()
    data = data[data.find(b"\n") + 1:]                 # 从完整的一行开始
    tmp = _path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, _path)


def error(where):
    """刚接住一个没料到的异常：只记哪一类错、出在代码的哪几行。不记报错的文字（里面可能带着聊天内容或路径）。"""
    try:
        etype, _, tb = sys.exc_info()
        frames = traceback.extract_tb(tb)[-4:] if tb else []
        at = "/".join("%s:%d" % (os.path.basename(f.filename).replace(".py", ""), f.lineno) for f in frames)
        note("error", kind=getattr(etype, "__name__", "?")[:40], at=at[:48], where=where if _CODE.match(str(where)) else "")
    except Exception:
        pass


def tail(max_bytes=40_000, path=None):
    """最近的记录（从新到旧取到 max_bytes 为止），按时间从旧到新返回一个列表。读不到就是空列表。"""
    rows, size = [], 0
    try:
        with open(path or _path, "rb") as f:
            lines = f.read()[-(max_bytes * 2):].split(b"\n")
    except (OSError, TypeError):
        return rows
    for raw in reversed(lines):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw.decode("ascii"))
        except ValueError:
            continue
        if not isinstance(row, dict) or not isinstance(row.get("t"), int) or not isinstance(row.get("e"), str):
            continue
        size += len(raw) + 1
        if size > max_bytes:
            break
        rows.append(row)
    rows.reverse()
    return rows


def as_text(rows):
    """给用户看的样子（「查看会发送的内容」）：一行一件事，本机时间。"""
    out = []
    for r in rows:
        rest = " ".join("%s=%s" % (k, json.dumps(v) if isinstance(v, bool) or v is None else v)
                        for k, v in r.items() if k not in ("t", "p", "e"))
        out.append("%s  %s  %-12s %s" % (time.strftime("%m-%d %H:%M:%S", time.localtime(r["t"])), r.get("p", "?"), r["e"], rest))
    return "\n".join(out)
