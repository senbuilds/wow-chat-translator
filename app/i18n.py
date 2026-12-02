"""简体 / 繁体。界面文字在代码里一律写简体；繁体模式下在 Tk 这一层统一转成繁体（台湾常用字形 + 常用词）。
玩家打的繁体中文发出去之前先转回简体，服务器的黑话表只认简体。

台湾用词表只用在程序自己写的界面文字上。翻译页里的聊天内容不能过词表：词表不是幂等的，服务器已经按台服
叫法翻好的「地精」（台服指 gnome）会被再换成「哥布林」，队友原话「我没法力了」会变成「我沒辦法力了」。所以：
  - 译文、发言人名字、方括号里的物品名：原样。app.py 往翻译页插这些片段时带上 RAW_TAG 标签，钩子看到就不动它。
  - 队友的中文原话：只转字形，用 glyph()，不换词；转完同样带 RAW_TAG 插入。
  - 没带 RAW_TAG 的片段都当成程序自己的提示，照旧走 t()。

模式：config.json 的 "lang"："auto"（默认，跟系统语言）| "hans" | "hant"。环境变量 WOWTR_LANG 可以强制（测试用）。
转换：先按 twdict.py 的台湾用词表整词替换（一般用语 + 台服游戏译名），其余的字用 OpenCC 的 s2tw 转字形。
不用 s2twp：它会把「插件」换成「外掛」，在台湾「外掛」是作弊程序的意思。
"""
import ctypes
import os
import re
import sys

_mode = "hans"
# 翻译页（tk.Text）里带这个标签的片段是聊天内容，Text.insert 的钩子不转换它。只是个记号，不用配样式。
RAW_TAG = "raw"
_s2t = _t2s = None
_CJK = re.compile(r"[一-鿿]")

import twdict

HANT_LANGIDS = {0x0404, 0x0C04, 0x1404, 0x7C04}      # zh-TW、zh-HK、zh-MO、zh-Hant
ZH_PRIMARY = 0x04


def system_variant():
    """Windows 显示语言是繁体中文 → hant；是简体中文 → hans；不是中文就看区域设置（香港、台湾、澳门 → hant）。"""
    try:
        k = ctypes.windll.kernel32
        ui = k.GetUserDefaultUILanguage()
        if ui & 0x3FF == ZH_PRIMARY:
            return "hant" if ui in HANT_LANGIDS else "hans"
        buf = ctypes.create_unicode_buffer(85)
        if k.GetUserDefaultLocaleName(buf, 85):
            name = buf.value.lower()
            if name.startswith(("zh-tw", "zh-hk", "zh-mo")) or "hant" in name:
                return "hant"
    except Exception:
        pass
    return "hans"


def resolve(setting):
    forced = os.environ.get("WOWTR_LANG")
    if forced in ("hans", "hant"):
        return forced
    return setting if setting in ("hans", "hant") else system_variant()


def _load():
    global _s2t, _t2s
    if _s2t is None:
        try:
            import opencc
            _s2t, _t2s = opencc.OpenCC("s2tw"), opencc.OpenCC("tw2s")
        except Exception:
            _s2t = _t2s = False
    return _s2t


def set_mode(setting):
    """setting 是 config 里的 "lang"。返回实际用的 hans / hant。"""
    global _mode
    _mode = resolve(setting)
    if _mode == "hant" and not _load():
        _mode = "hans"                    # 转换库没带上：退回简体，不至于显示一半
    return _mode


def mode():
    """简繁：只对中文界面有意义；界面是其他语言时一律当简体（不改链接、不带台湾用语）。"""
    return _mode if _ui == "zh" else "hans"


_phrase_re = None
_phrase_map = {}


def _phrases():
    global _phrase_re
    if _phrase_re is None:
        for a, b in twdict.GENERAL + twdict.GAME:
            _phrase_map[a] = b
        # 台服译名里本来就带「里」的（提里斯法林地）：原文里直接写了这个词时也整词保留，
        # 免得被下面 _plain 里「里→裡」的规则改成「提裡斯法林地」
        for b in [v for v in _phrase_map.values() if "里" in v]:
            _phrase_map.setdefault(b, b)
        keys = sorted(_phrase_map, key=len, reverse=True)           # 长词优先
        _phrase_re = re.compile("|".join(re.escape(k) for k in keys))
    return _phrase_re


# 不是量词的「只」（别只会、只显示）：前面不是数词 / 指示词。OpenCC 会把其中一些错转成「隻」（别只会 → 別隻會）。
_ADVERB_ZHI = re.compile(r"(?<![一二两兩三四五六七八九十几幾这這那每半\d])只")
# 方位词「里」（副本里、启动器里）OpenCC 不一定转；公里、里程、邻里这些不是方位词，不动
_LOCATIVE_LI = re.compile(r"(?<![公英千海鄰故萬百])里(?![程長])")


def _plain(seg):
    """没被词表整词替换的部分：量词等规则 + 字形转换。只处理程序自己写的简体界面文字。"""
    for pat, rep in twdict.REGEX:
        seg = re.sub(pat, rep, seg)
    # 「只」「里」这两条都只看这一段简体原文，不再对整句结果做回改：以前是在最后的结果上把「隻」改回「只」、
    # 把「里」改成「裡」，会连原文里本来就对的繁体（有隻怪）和词表换出来的译名（提里斯法林地）一起改坏。
    # 副词「只」原样留下，两边分别转字形；量词「只」（一只、这只）照常交给 OpenCC 转成「隻」。
    res = "只".join(_s2t.convert(part) if part else "" for part in _ADVERB_ZHI.split(seg))
    return _LOCATIVE_LI.sub("裡", res)


def to_hant(text):
    """简体（大陆说法）→ 台湾繁体说法：词表整词替换（一次扫描）+ 其余转字形。
    只给程序自己写的文字用（界面、官网、插件对照表）。聊天内容别过这个函数：词表不是幂等的，见文件开头。"""
    if not text or not _CJK.search(text) or not _load():
        return text
    out, pos = [], 0
    for m in _phrases().finditer(text):
        out.append(_plain(text[pos:m.start()]))
        out.append(_phrase_map[m.group(0)])
        pos = m.end()
    out.append(_plain(text[pos:]))
    res = "".join(out)
    res = re.sub(r"(?<=[一-鿿])(?=API|Enter|AI |Battle\.net)|(?:(?<=API)|(?<=Enter)|(?<=Battle\.net))(?=[一-鿿])",
                 " ", res)
    res = res.replace("臺", "台")                                          # 台灣日常写「台」
    return res


# ---------------------------------------------------------------------------
# 2.0：界面语言。代码里的界面文字一律写简体中文；界面语言不是中文时，在 Tk 这一层按对照表换成那种语言
# （对照表在 uitext/<语言>.json：简体原文 -> 译文；带 %s / %d / {} 的句子按模板匹配）。
# 中文界面还是上面那套简体 / 繁体。
# ---------------------------------------------------------------------------
_ui = "zh"
_table = {}            # 原文 -> 译文
_patterns = []         # [(正则, 译文模板)]：带占位符的句子
_missing = set()
_PLACEHOLDER = re.compile(r"%(?:\.\d+)?[sdf]|%\([a-z_]+\)[sd]|\{[^{}]*\}")
UI_DIR = os.path.join(getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__)), "uitext")


def set_ui(lang):
    """界面语言（zh / en / ko / de / fr / es / pt / it / ru）。没有对照表的语言退回英语，再不行就中文。"""
    global _ui, _table, _patterns
    _table, _patterns = {}, []
    if lang == "zh" or not lang:
        _ui = "zh"
        return _ui
    import json
    table = {}
    for name in ("en", lang):                       # 先垫英语：这种语言里漏翻的句子显示英语，不显示中文
        try:
            with open(os.path.join(UI_DIR, name + ".json"), encoding="utf-8") as f:
                table.update({k: v for k, v in json.load(f).items() if isinstance(v, str) and v})
        except (OSError, ValueError):
            pass
    if not table:
        _ui = "zh"
        return _ui
    for k, v in list(table.items()):                # 句子前后带空格 / 换行的：去掉空白的那份也认
        table.setdefault(k.strip(), v.strip())
    _ui, _table = lang, table
    for src, dst in table.items():
        if src != src.strip():
            continue
        marks = _PLACEHOLDER.findall(src)
        if marks and len(marks) == len(_PLACEHOLDER.findall(dst)):
            pat = "^" + "(.*?)".join(re.escape(part) for part in _PLACEHOLDER.split(src)) + "$"
            _patterns.append((re.compile(pat, re.S), dst))
    _patterns.sort(key=lambda p: -len(p[0].pattern))    # 长的（更具体的）先试
    return _ui


def ui():
    return _ui


def _lookup(text):
    hit = _table.get(text)
    if hit is not None:
        return hit
    core = text.strip()
    if core != text and core in _table:                 # 前后带空格、换行的：只换中间
        return text.replace(core, _table[core])
    for pat, dst in _patterns:
        m = pat.match(core)
        if m:
            parts = [_table.get(g) or _lookup(g) or g if g.strip() else g for g in m.groups()]   # 填进去的部分（语言名、原因、整句）也翻
            out, n = [], 0
            for piece in re.split("(%s)" % _PLACEHOLDER.pattern, dst):
                if _PLACEHOLDER.fullmatch(piece or "") and n < len(parts):
                    out.append(parts[n])
                    n += 1
                else:
                    out.append(piece)
            return text.replace(core, "".join(out))
    return None


def t(text):
    """界面文字：中文界面下繁体模式转繁体；其他界面语言查对照表（查不到的原样，并记下来方便补）。"""
    if not isinstance(text, str) or not text:
        return text
    if _ui != "zh":
        if not _CJK.search(text):
            return text
        hit = _lookup(text)
        if hit is None:
            if "\n" in text.strip():                   # 多行：一行一行查
                lines = [(_lookup(line) or line) if _CJK.search(line) else line for line in text.split("\n")]
                hit = "\n".join(lines)
            else:
                hit = text
        if _CJK.search(hit) and text not in _missing:
            _missing.add(text)
            log = os.environ.get("WOWTR_I18N_LOG")
            if log:
                try:
                    with open(log, "a", encoding="utf-8") as f:
                        f.write(text.replace("\n", "\\n") + "\n")
                except OSError:
                    pass
        return hit
    if _mode != "hant":
        return text
    return to_hant(text)


def tr(text):
    """拼进别的句子里的小词（频道名）：界面不是中文时先换好；中文界面原样，交给 Tk 那一层统一处理。"""
    return t(text) if _ui != "zh" else text


def _active():
    return _mode == "hant" or _ui != "zh"


def glyph(text):
    """聊天内容用（队友的中文原话）：繁体模式下只把简体字转成繁体字形，不换词——别人说的话不能替他改词。
    简体模式原样返回。转完的文字插进翻译页时要带 RAW_TAG，否则钩子还会再过一遍词表。"""
    if _mode != "hant" or not isinstance(text, str) or not text or not _CJK.search(text) or not _load():
        return text
    res = _s2t.convert(text)
    if "别只" in text:
        res = res.replace("別隻", "別只")       # OpenCC 已知的一处错转：「别只会打」→「別隻會打」
    if "臺" not in text:
        res = res.replace("臺", "台")           # 台服、平台：台湾日常写「台」；对方自己打的「臺」不动
    return res


def to_hans(text):
    """玩家打的中文发出去之前：繁体转简体（简体原样）。"""
    if not text or not _CJK.search(text) or not _load():
        return text
    return _t2s.convert(text)


def site(path=""):
    """官网链接（runelingo.com）：繁体模式下指向 /hant/ 下的同一页。path 以 / 开头，比如 /guide/install.html。"""
    base = "https://runelingo.com"
    if mode() == "hant":
        return base + "/hant" + (path or "/")
    return base + (path or "/")


def install_tk_hook():
    """让所有 Tk 控件的 text / label / 窗口标题、Text 控件插入的文字都过一遍 t()。只装一次。
    例外：Text 控件里带 RAW_TAG 标签的片段（聊天内容）原样插入。"""
    import tkinter
    if getattr(tkinter, "_cb_i18n", False):
        return
    tkinter._cb_i18n = True
    orig_options = tkinter.Misc._options

    def _options(self, cnf, kw=None):
        if _active():
            def fix(d):
                if isinstance(d, dict):
                    for key in ("text", "label"):
                        if isinstance(d.get(key), str):
                            d = dict(d)
                            d[key] = t(d[key])
                return d
            cnf, kw = fix(cnf), fix(kw)
        return orig_options(self, cnf, kw)
    tkinter.Misc._options = _options

    orig_title = tkinter.Wm.wm_title

    def wm_title(self, string=None):
        return orig_title(self, t(string) if string is not None else None)
    tkinter.Wm.wm_title = tkinter.Wm.title = wm_title

    orig_insert = tkinter.Text.insert

    def is_raw(tags):
        if isinstance(tags, str):
            tags = tags.split()
        return RAW_TAG in (tags or ())

    def insert(self, index, chars, *args):
        if _active():
            # Tk 的参数是「文字, 标签, 文字, 标签…」交替；最后一段文字可以不带标签
            parts = [chars] + list(args)
            for i in range(0, len(parts), 2):
                tags = parts[i + 1] if i + 1 < len(parts) else ()
                if isinstance(parts[i], str) and not is_raw(tags):
                    parts[i] = t(parts[i])
            chars, args = parts[0], tuple(parts[1:])
        return orig_insert(self, index, chars, *args)
    tkinter.Text.insert = insert
