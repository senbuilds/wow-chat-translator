"""魔兽聊天翻译 · 启动器。

每次玩之前先开它：选游戏目录、装/更新插件、启动和停止翻译、看余额、兑换 CDK。
翻译本身由同一个程序以 --overlay 方式另起一个进程来跑（就是以前 start.bat 干的事）。
"""
import ctypes
import hashlib
import json
import ntpath
import os
import platform
import queue
import re
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import traceback
import urllib.error
import urllib.parse
import urllib.request
from tkinter import filedialog

import app
import diaglog
import plat
import i18n
import version
import voice

APP_NAME = "魔兽聊天翻译"
APP_VERSION = os.environ.get("WOWTR_VERSION_OVERRIDE") or version.VERSION     # 环境变量只给测试用
UPDATE_BASE = app.PUBLIC_ENDPOINT + "/download/"
UPDATE_MANIFEST = UPDATE_BASE + "latest%s.json" % plat.UPDATE_SUFFIX      # macOS 版另有一份：latest-mac.json
FIRST_UPDATE_LIMIT = 240             # 首次自动更新最多等这么多秒（网太慢就先用当前版本）
BETA_MANIFEST = UPDATE_BASE + "beta%s.json" % plat.UPDATE_SUFFIX      # 测试版：游戏设置里勾了「接收测试版更新」才看这一份
UPDATE_MAX_BYTES = 200 * 1024 * 1024          # 安装包大小上限：现在几十 MB，超过这个数一定不对，不往磁盘上写
# 配置文件里由翻译窗口那个进程负责写的键（用户在游戏里换设备编号、拖动窗口、翻译页挪位置）。
# 启动器只负责写 lang、own_model（2.2.11 起「找回余额」是在服务器上转移余额，不再换本机的设备编号）。
# device_id 两边都会写，所以启动器保存前要先看一眼盘上的，见 Launcher.sync_cfg。
OVERLAY_CFG_KEYS = ("device_id", "dock_rect", "geometry", "voice_hint")
VERSION_TEXT = "v%s" % APP_VERSION + (" " + app.buildcfg.LABEL if getattr(app.buildcfg, "LABEL", "") else "")
BRAND = "RuneLingo"
WINDOW_TITLE = BRAND + " " + APP_NAME      # 主窗口标题；第二次打开程序时靠它找到已经开着的那个窗口
INSTANCE_MUTEX = "Local\\WoWChatTranslatorLauncher"
ADDON = "ChatBridge"
FONT = plat.FONT
DIAG_UPLOAD_BYTES = 40_000          # 反馈时最多带这么多排障记录（最近的）

DEVICE_RE = re.compile(r"^d_[0-9a-f]{32}$")
PROMO_RE = re.compile(r"^(?!WOW-)[A-Z]{2,8}-[A-Z2-9]{5}$")    # 推广码，例如 ZAC-7KQ2M（兑换码都是 WOW- 开头）
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
SELFTEST = os.environ.get("WOWTR_SELFTEST", "")         # 打包版自检：值是结果文件的路径（见 selftest）
FEEDBACK_KINDS = [("no_translate", "装好了但不翻译 / 看不到译文"), ("connect", "连不上游戏或翻译服务"),
                  ("billing", "充值、兑换码、余额"), ("wrong_translation", "翻译不对 / 黑话翻错"),
                  ("suggestion", "功能建议"), ("other", "其他")]

# 配色和官网一致（参考国服官网）：深棕底、金色只给小标题、羊皮纸色正文、细线分隔、平的按钮
BG, PANEL, EDGE = "#170e09", "#170e09", "#4a3b30"        # PANEL 和底色一样：分区靠细线，不靠框
FIELD = "#120b07"                                        # 输入框底色
GOLD, GOLD_DIM, TEXT, DIM, WHITE = "#edaf00", "#edaf00", "#ebdec2", "#b1997f", "#ffffff"
BTN, BTN_HOVER, BTN_DOWN = "#aa2409", "#c22c0c", "#8a1d07"   # 主按钮：红底白字
SEC, SEC_HOVER, SEC_DOWN = "#2a1e15", "#3a2a1d", "#22170f"   # 次按钮：深棕底
BTN_OFF, OFF_TEXT, OFF_EDGE = "#211710", "#6f604f", "#2e241c"
GOOD, BAD, WARN = "#8fc46a", "#e8664f", "#edaf00"
CARD, CARD_LINE, LINE_SOFT = "#24170f", "#3d2c20", "#2e2119"     # 卡片底色、卡片描边、分隔线
VOICE, VOICE_DIM = "#8fd3ff", "#1d2a33"       # Discord 语音：和翻译页里「语音」频道同一种浅蓝；标签底色
UI_SCALES = (100, 125, 150, 175, 200, 225, 250, 300)            # assets/ui 里预先生成的缩放比例
# 自带模型的服务商预设：(名字, 接口地址, 默认模型, 密钥在哪拿)。都是 OpenAI 兼容接口；模型名各家会换代，填好后可以手改。
OWN_PROVIDERS = [
    # 2026-11-28 逐家对照官方文档核实过：接口地址、现行模型名、哪里拿密钥。模型换代很快，发版前跑 tests/own_providers_check.py。
    ("DeepSeek", "https://api.deepseek.com", "deepseek-flash", "密钥在 platform.deepseek.com →「API keys」里创建。"),
    ("OpenAI", "https://api.openai.com/v1", "gpt-6-luna",
     "密钥在 platform.openai.com →「API keys」里创建。OpenAI 不向中国大陆提供服务。"),
    ("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite",
     "密钥在 aistudio.google.com →「Get API key」里创建。Gemini 不向中国大陆提供服务。"),
    ("Claude（Anthropic）", "https://api.anthropic.com/v1", "claude-haiku-5-5",
     "密钥在 platform.claude.com →「API Keys」里创建。Claude 不向中国大陆提供服务。"),
    ("通义千问（阿里云百炼）", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "密钥在阿里云百炼控制台 →「API-KEY」里创建。"),
    ("智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-4.7-flash", "密钥在 open.bigmodel.cn →「API 密钥」里创建。这个模型免费。"),
    ("硅基流动 SiliconFlow", "https://api.siliconflow.cn/v1", "Qwen/Qwen2.5-7B-Instruct", "密钥在 cloud.siliconflow.cn →「API 密钥」里创建。这个模型免费。"),
    ("OpenRouter", "https://openrouter.ai/api/v1", "openai/gpt-6-luna", "密钥在 openrouter.ai →「Keys」里创建；模型名照它网站上的写。"),
    ("本机 Ollama", "http://127.0.0.1:11434/v1", "qwen2.5:7b", "不用密钥。模型名填你用 ollama pull 下载的那个。"),
    ("本机 LM Studio", "http://127.0.0.1:1234/v1", "local-model", "不用密钥。先在 LM Studio 的 Developer 页面启动服务器，模型名照它显示的填。"),
    ("自己填（其他 OpenAI 兼容接口）", "", "", "接口地址以 http:// 或 https:// 开头，一般以 /v1 结尾。"),
]

FLAVOR_NAMES = {"_forever_": "魔兽世界「无限」", "_retail_": "魔兽世界 正式服", "_classic_": "魔兽世界 怀旧服",
                "_classic_era_": "魔兽世界 经典怀旧服", "_anniversary_": "魔兽世界 周年服", "_classic_beta_": "怀旧服测试服",
                "_classic_ptr_": "怀旧服测试服", "_classic_era_ptr_": "经典怀旧服测试服", "_ptr_": "正式服测试服",
                "_xptr_": "正式服测试服", "_beta_": "测试服"}


def dark_titlebar(win):
    """标题栏改成深色，和窗口里面一致。不支持的系统什么也不做。"""
    plat.dark_titlebar(win)


def resource(*parts):
    """打包后资源在 _MEIPASS 里，开发时在项目根目录。"""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


LAUNCHER_CFG = os.path.join(os.path.dirname(app.CONFIG_PATH), "launcher.json")


def load_settings():
    try:
        with open(LAUNCHER_CFG, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


settings_write_failed = False


def save_settings(settings):
    """存启动器自己的设置，返回存上了没有。存不上不往外抛（每秒的刷新里也会存，抛了界面就不动了），由界面提示。"""
    global settings_write_failed
    try:
        os.makedirs(os.path.dirname(LAUNCHER_CFG) or ".", exist_ok=True)
        tmp = LAUNCHER_CFG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
        os.replace(tmp, LAUNCHER_CFG)
        settings_write_failed = False
        return True
    except OSError as e:
        if not settings_write_failed:
            diaglog.note("cfg_write", ok=False, kind=type(e).__name__[:40], errno=int(getattr(e, "errno", 0) or 0), which="launcher")
        settings_write_failed = True
        return False


def log_error(what):
    """把刚接住的异常写到 stderr。打包版没有控制台（stderr 可能是 None），写不了就算了，不能因为记日志再出错。"""
    diaglog.error(what)
    try:
        sys.stderr.write("%s\n%s\n" % (what, traceback.format_exc()))
    except Exception:
        pass


def url_allowed(url, endpoint):
    """服务器返回的链接能不能交给浏览器打开。
    Windows 上 webbrowser.open 最后走的是 os.startfile，给它本地路径或 \\\\主机\\共享 这种路径就会直接运行，
    所以只放行 https 的官网地址；用户把 endpoint 改成自己的服务器时，放行 https 且主机名和它相同的地址。"""
    if not isinstance(url, str) or not url:
        return False
    # 反斜杠：浏览器把它当 /，而下面的主机名解析不会，「https://别的主机\@你的主机/」会两边看法不一致，直接不收
    if any(ord(c) <= 32 or c == "\\" for c in url):
        return False
    if url.startswith(app.PUBLIC_ENDPOINT.rstrip("/") + "/") or url.startswith("https://runelingo.com/"):
        return True
    try:
        mine, theirs = urllib.parse.urlsplit(str(endpoint or "")), urllib.parse.urlsplit(url)
        return url.startswith("https://") and bool(theirs.hostname) and theirs.hostname == mine.hostname
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# 游戏目录和插件
# ---------------------------------------------------------------------------

def game_flavors(game_dir):
    """游戏目录下的各个版本文件夹（_retail_、_forever_ 这种），有 Interface 目录或游戏程序的才算。"""
    found = []
    try:
        for name in sorted(os.listdir(game_dir)):
            path = os.path.join(game_dir, name)
            if name.startswith("_") and name.endswith("_") and os.path.isdir(path):
                has_exe = plat.has_game_program(os.listdir(path))
                if has_exe or os.path.isdir(os.path.join(path, "Interface")):
                    found.append(name)
    except OSError:
        pass
    return found


def locate_game_dir(path, up=4, down=2, budget=400):
    """从用户选的 / 找到的某个文件夹出发，找真正的 World of Warcraft 目录（下面有 _forever_、_retail_ 这种子文件夹）。
    选深了（选到 _retail_ 或更里面）往上找 up 层；选浅了（选到 D:\\Games、整个 D 盘）往下找 down 层，最多看 budget 个文件夹。
    找不到返回 ""。"""
    if not path:
        return ""
    path = os.path.normpath(path)
    probe = path
    for _ in range(up + 1):
        if game_flavors(probe):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    level, seen = [path], 0
    for _ in range(down):
        nxt = []
        for folder in level:
            try:
                names = sorted(os.listdir(folder), key=lambda n: ("warcraft" not in n.lower(), n.lower()))
            except OSError:
                continue
            for name in names:
                sub = os.path.join(folder, name)
                if name.startswith(("$", ".")) or not os.path.isdir(sub):
                    continue
                seen += 1
                if seen > budget:
                    return ""
                if game_flavors(sub):
                    return sub
                nxt.append(sub)
        level = nxt
    return ""


def battlenet_install_paths():
    """战网记的魔兽安装位置。只返回文件夹路径，不保证是魔兽的（调用方再核对）。"""
    return plat.battlenet_install_paths()


def find_game_dir(extra=None):
    """自动找魔兽的安装目录。按顺序试：extra（默认是上次翻译进程看到的正在运行的游戏所在目录），
    再是这个系统上常见的位置（plat.game_dir_candidates：Windows 上是注册表、战网记的安装位置、各个盘的常见位置）。"""
    if extra is None:
        extra = [running_flavor(last_game_exe())[0]]
    candidates = list(extra)
    candidates += plat.game_dir_candidates()
    for path in candidates:
        if not path:
            continue
        path = os.path.normpath(path)
        if path.lower().endswith("_"):                  # 注册表里有时记的是 ...\_retail_\
            path = os.path.dirname(path)
        found = path if game_flavors(path) else locate_game_dir(path, up=1, down=1, budget=60)
        if found:
            return found
    return ""


def last_game_exe():
    """上次翻译进程看到的游戏程序路径（状态文件里的，翻译没在跑也读）。没有就返回 ""。"""
    try:
        with open(app.STATUS_PATH, encoding="utf-8") as f:
            return json.load(f).get("game_exe") or ""
    except (OSError, ValueError, AttributeError):
        return ""


def folder_hint(path):
    """选错目录时给排障记录看的（只记个数，不记文件夹名）：flav 有几个 _xxx_ 文件夹，wow 有几个名字像魔兽 / 战网的，
    exe 有没有 Wow*.exe，other 其他文件夹几个。"""
    try:
        names = os.listdir(path)
    except OSError:
        return {"err": 1}
    dirs = [n for n in names if os.path.isdir(os.path.join(path, n))]
    flav = sum(1 for n in dirs if n.startswith("_") and n.endswith("_"))
    wow = sum(1 for n in dirs if any(k in n.lower() for k in ("wow", "warcraft", "battle")) or "魔兽" in n or "魔獸" in n)
    exe = int(plat.has_game_program(names))
    return {"flav": flav, "wow": wow, "exe": exe, "other": len(dirs) - flav - wow}


def toc_version(toc_path):
    try:
        with open(toc_path, encoding="utf-8") as f:
            for line in f:
                if line.lower().startswith("## version:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


# 各个版本文件夹在游戏目录 .build.info 里的产品代号（「无限」是 wowf，不在这里：它的插件文件原样装，见 fit_toc_interface）
FLAVOR_PRODUCTS = {"_retail_": "wow", "_ptr_": "wowt", "_xptr_": "wowxptr", "_beta_": "wow_beta",
                   "_classic_": "wow_classic", "_classic_ptr_": "wow_classic_ptr", "_classic_beta_": "wow_classic_beta",
                   "_classic_era_": "wow_classic_era", "_classic_era_ptr_": "wow_classic_era_ptr",
                   "_anniversary_": "wow_anniversary"}


def flavor_version(game_dir, flavor):
    """这个版本的游戏现在是几点几（"12.0.1"、"1.15.7"）：看游戏目录的 .build.info（战网每次更新游戏都会改写它）。
    认不出返回 None。不看游戏程序的文件版本：暴雪把它编成另一种格式（1.60.1 的程序写的是 160.1.7134），对不上。"""
    product = FLAVOR_PRODUCTS.get(flavor)
    try:
        with open(os.path.join(game_dir, ".build.info"), encoding="utf-8", errors="replace") as f:
            rows = [line.rstrip("\r\n").split("|") for line in f if line.strip()]
        head = [c.split("!")[0] for c in rows[0]]
        for row in rows[1:]:
            d = dict(zip(head, row))
            if product and d.get("Product") == product and re.match(r"^\d+\.\d+\.\d+", d.get("Version", "")):
                return ".".join(d["Version"].split(".")[:3])
    except (OSError, IndexError):
        pass
    return None


def interface_number(version):
    """游戏版本换成插件 TOC 里的 Interface 数字：12.0.1 → 120001，1.15.7 → 11507，1.60.1 → 16001（「无限」）。"""
    try:
        a, b, c = (int(x) for x in version.split(".")[:3])
    except (AttributeError, ValueError):
        return None
    return a * 10000 + b * 100 + c if a > 0 and 0 <= b < 100 and 0 <= c < 100 else None


def fit_toc_interface(game_dir, flavor):
    """把装在正式服、怀旧服等文件夹里的插件 TOC 的 Interface 改成那个游戏的版本号，游戏就不会把插件当成「不兼容」。
    「无限」（_forever_）一个字节都不动，和以前装的完全一样。认不出游戏版本也不动（和以前一样，游戏里要勾「加载过期插件」）。
    返回新的 Interface 数字（改了的话），否则 None。"""
    if not game_dir or not flavor or flavor == "_forever_":
        return None
    number = interface_number(flavor_version(game_dir, flavor))
    toc = os.path.join(addon_dir(game_dir, flavor), ADDON + ".toc")
    if not number:
        return None
    try:
        with open(toc, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        return None
    new = re.sub(r"(?im)^(## Interface:)[^\r\n]*", lambda m: m.group(1) + " %d" % number, text, count=1)
    if new == text:
        return None
    try:
        with open(toc, "w", encoding="utf-8", newline="") as f:
            f.write(new)
    except OSError:
        return None
    return number


def addon_dir(game_dir, flavor):
    return os.path.join(game_dir, flavor, "Interface", "AddOns", ADDON)


def disabled_characters(game_dir, flavor):
    """最近玩过的那个角色是不是把插件关了（游戏退出时写的 WTF/Account/<账号>/<服>/<角色>/AddOns.txt 里
    ChatBridge: disabled）。关了就返回 [角色名]，否则返回空。

    只看「AddOns.txt 最新」的那一个角色：电脑上别的账号、别的角色关没关插件，和现在玩的这个无关。
    以前把所有账号的所有角色都算上，结果有人国服账号的角色没启用，登的是美服账号，程序却一直提示他去启用。"""
    latest = None                       # (修改时间, 角色名, 是不是关了)
    base = os.path.join(game_dir or "", flavor or "", "WTF", "Account")
    try:
        for account in os.listdir(base):
            adir = os.path.join(base, account)
            if not os.path.isdir(adir):
                continue
            for realm in os.listdir(adir):
                rdir = os.path.join(adir, realm)
                if not os.path.isdir(rdir) or realm == "SavedVariables":
                    continue
                for char in os.listdir(rdir):
                    path = os.path.join(rdir, char, "AddOns.txt")
                    try:
                        when = os.path.getmtime(path)
                        if latest is not None and when <= latest[0]:
                            continue
                        with open(path, encoding="utf-8", errors="replace") as f:
                            off = any(line.strip().lower() == ADDON.lower() + ": disabled" for line in f)
                        latest = (when, char, off)
                    except OSError:
                        pass
    except OSError:
        pass
    return [latest[1]] if latest and latest[2] else []


def version_key(v):
    return [int(p) if p.isdigit() else 0 for p in (v or "0").split(".")]


# ---------------------------------------------------------------------------
# 检查更新：服务器上的 latest.json 写着最新版本号、安装包地址和它的 SHA-256。
# 下载完先核对 SHA-256，对不上就丢掉；地址只认我们自己域名下的 /download/。
# ---------------------------------------------------------------------------

def write_update_hint(hint):
    """告诉游戏里的翻译页有没有新版本（它自己不联网查）：写在配置文件旁边的 update.json。"""
    try:
        with open(app.UPDATE_HINT_PATH, "w", encoding="utf-8") as f:
            json.dump(hint, f)
    except OSError:
        pass


def fetch_latest(manifest=UPDATE_MANIFEST):
    """返回 (更新信息, 错误说明)。manifest 换成 BETA_MANIFEST 就是查测试版。"""
    try:
        req = urllib.request.Request(manifest, headers={"Cache-Control": "no-cache",
                                                               "User-Agent": "WoWTranslator/" + APP_VERSION})
        with urllib.request.urlopen(req, timeout=10) as r:
            info = json.loads(r.read(65536).decode("utf-8"))
    except Exception as e:
        return None, app.unreachable(e, "更新服务器", "update")
    old_base = app.OLD_PUBLIC_ENDPOINT + "/download/"
    if isinstance(info, dict) and str(info.get("url", "")).startswith(old_base):    # 1.x 也读这份，地址写的是旧域名
        info["url"] = UPDATE_BASE + str(info["url"])[len(old_base):]
    ok = (isinstance(info, dict) and re.fullmatch(r"\d+(\.\d+){1,3}", str(info.get("version", "")))
          and str(info.get("url", "")).startswith(UPDATE_BASE) and ".." not in str(info.get("url", ""))
          and re.fullmatch(r"[0-9a-f]{64}", str(info.get("sha256", ""))))
    return (info, None) if ok else (None, "更新信息格式不对")


def pick_update(stable, beta, beta_on, current, from_beta):
    """该更新到哪一版。返回 (更新信息, 种类)，种类是 "stable" / "beta" / "rollback"，不用更新返回 (None, None)。
    stable / beta 是服务器上 latest.json / beta.json 的内容（拿不到就是 None）；
    from_beta = 现在装的这一版是从测试版通道装上的。
    - 勾了测试版：测试版比正式版新、也比现在的新，就更新到测试版；
    - 正式版比现在的新：更新到正式版（测试版转正后，测试版用户也走这条，什么都不用做）；
    - 没勾测试版、现在装的是测试版、而且比正式版新：退回正式版。"""
    cur = version_key(current)
    if beta_on and beta and version_key(beta["version"]) > cur and (
            not stable or version_key(beta["version"]) > version_key(stable["version"])):
        return beta, "beta"
    if stable and version_key(stable["version"]) > cur:
        return stable, "stable"
    if stable and not beta_on and from_beta and version_key(stable["version"]) < cur:
        return stable, "rollback"
    return None, None


def check_channels(beta_on, from_beta):
    """后台线程里查正式版（勾了测试版再查测试版），返回 (更新信息, 种类, 错误说明)。查测试版失败不算错，照正式版走。"""
    stable, err = fetch_latest()
    beta = fetch_latest(BETA_MANIFEST)[0] if beta_on else None
    if err and not beta:
        return None, None, err
    info, kind = pick_update(stable, beta, beta_on, APP_VERSION, from_beta)
    return info, kind, None


def download_update(info, progress):
    """下载安装包到临时目录并核对 SHA-256。返回 (文件路径, 错误说明)。
    在后台线程里跑，绝不能抛异常：抛了就没人发 update_ready 事件，界面会永远停在「下载中」。"""
    part = None
    try:
        path = os.path.join(tempfile.gettempdir(), plat.UPDATE_FILE % info["version"])
        # 临时文件名带随机后缀：万一同时有两次下载（或上次的残留被别的程序占着），也不会写到同一个文件上
        part = "%s.%s.part" % (path, os.urandom(4).hex())
        digest, done = hashlib.sha256(), 0
        try:
            f = open(part, "wb")
        except OSError as e:
            # 存不下来和下不下来是两回事：以前都说「请检查网络」，磁盘满了、临时文件夹被拦的人查半天网络
            diaglog.note("upd_disk", kind=type(e).__name__[:40], errno=int(getattr(e, "errno", 0) or 0))
            return None, "安装包存不下来：临时文件夹写不进去，或者磁盘满了。也可能是安全软件拦住了"
        try:
            with urllib.request.urlopen(info["url"], timeout=30) as r, f:
                total = int(r.headers.get("Content-Length") or info.get("size") or 0)
                if total > UPDATE_MAX_BYTES:
                    return None, "安装包大得不正常，没有下载。请稍后再试"
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > UPDATE_MAX_BYTES:          # 服务器没报大小或者报小了：按实际收到的算
                        return None, "安装包大得不正常，已经停止下载。请稍后再试"
                    try:
                        f.write(chunk)
                    except OSError as e:
                        diaglog.note("upd_disk", kind=type(e).__name__[:40], errno=int(getattr(e, "errno", 0) or 0))
                        return None, "安装包存不下来：磁盘满了，或者安全软件拦住了写入"
                    digest.update(chunk)
                    progress(done, total)
        except Exception as e:
            code = app.net_fail(e, "download")
            return None, "下载失败（%s），请稍后再试" % app.NET_WHY[code]
        finally:
            try:
                f.close()
            except OSError:
                pass
        if digest.hexdigest() != info["sha256"]:
            diaglog.note("upd_hash", size=int(done))
            return None, "下载的文件校验不对，已经丢掉了。请稍后再试"
        os.replace(part, path)
        part = None                                      # 已经改名成正式文件，下面不用再删
        return path, None
    except Exception:
        log_error("保存安装包出错")
        return None, "安装包没能存下来，请稍后再试"
    finally:
        if part:
            try:
                os.remove(part)
            except OSError:
                pass                                     # 没建出来或被占用：留在临时目录里，系统会清


def desktop_dir():
    return plat.desktop_dir()


# ---------------------------------------------------------------------------
# 小部件
# ---------------------------------------------------------------------------

def _scale_of(widget):
    return plat.ui_scale(widget)


def round_rect(cv, x0, y0, x1, y1, r, **kw):
    """Canvas 上画圆角矩形（平滑多边形）。"""
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1,
           x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, splinesteps=16, **kw)


class WowButton(tk.Canvas):
    """圆角平按钮。primary=True：红底白字（每块里最主要的那个操作）；否则深棕底、细线边。
    width 按字符数算（和以前的 Label 按钮一样），pack(fill="x") 时会跟着撑满。"""

    def __init__(self, parent, text, command, width=9, primary=False, height=34):
        k = _scale_of(parent)
        self.font = tkfont.Font(family=FONT, size=10, weight="bold")
        self.colors = (BTN, BTN_HOVER, BTN_DOWN, WHITE, BTN) if primary else (SEC, SEC_HOVER, SEC_DOWN, TEXT, EDGE)
        # 按显示出来的文字量宽度：别的语言的按钮字比中文长（「启动」→ Запустить）
        w = max(self.font.measure("0") * width + int(16 * k), self.font.measure(i18n.tr(text)) + int(28 * k))
        super().__init__(parent, width=w, height=int(height * k), bg=parent.cget("bg"), highlightthickness=0, bd=0,
                         cursor="hand2")
        self.k, self.text, self.command, self.enabled, self.state = k, text, command, True, 0
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._paint(1))
        self.bind("<Leave>", lambda e: self._paint(0))
        self.bind("<ButtonPress-1>", lambda e: self._paint(2))
        self.bind("<ButtonRelease-1>", self._click)
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), int(self.cget("width"))), int(self.cget("height"))
        if self.winfo_width() > 1:
            w = self.winfo_width()
        fill = self.colors[self.state] if self.enabled else BTN_OFF
        edge = self.colors[4] if self.enabled else OFF_EDGE
        round_rect(self, 1, 1, w - 2, h - 2, int(6 * self.k), fill=fill, outline=edge)
        self.create_text(w // 2, h // 2, text=self.text, font=self.font,
                         fill=self.colors[3] if self.enabled else OFF_TEXT)

    def _paint(self, state):
        if self.enabled:
            self.state = state
            self._draw()

    def _click(self, event):
        if self.enabled:
            self._paint(1)
            if 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
                self.command()

    def set(self, text=None, enabled=None):
        if text is not None:
            self.text = text
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
            self.state = 0
        self._draw()


class Card(tk.Canvas):
    """圆角卡片。往 card.inner 里放东西；高度跟着内容走，宽度跟着外面。"""

    def __init__(self, parent, fill=CARD, outline=CARD_LINE, radius=10, pad=16):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0, height=10, width=1)
        k = _scale_of(parent)
        self.r, self.p, self.fill, self.outline, self.min_h = int(radius * k), int(pad * k), fill, outline, 0
        self.inner = tk.Frame(self, bg=fill)
        self.win = self.create_window(self.p, self.p, window=self.inner, anchor="nw")
        self.bind("<Configure>", self._layout)
        self.inner.bind("<Configure>", lambda e: self.fit())

    def need(self):
        return self.inner.winfo_reqheight() + 2 * self.p

    def fit(self):
        h = max(self.need(), self.min_h)
        if int(float(self.cget("height"))) != h:
            self.configure(height=h)
        # 里面的内容区也撑到卡片的高度：两张卡片等高时，矮的那张底部的按钮才会和另一张对齐
        self.itemconfigure(self.win, height=h - 2 * self.p)

    def _layout(self, e):
        self.itemconfigure(self.win, width=max(1, e.width - 2 * self.p))
        self.redraw(e.width, e.height)

    def redraw(self, w=None, h=None):
        """重画底板（改了 outline 以后调一次）。"""
        w = w or self.winfo_width()
        h = h or self.winfo_height()
        if w <= 2 or h <= 2:
            return
        self.delete("bg")
        round_rect(self, 1, 1, w - 2, h - 2, self.r, fill=self.fill, outline=self.outline,
                   width=max(1, int(self.r / 6)) if self.outline == GOLD else 1, tags="bg")
        self.tag_lower("bg")


class Link(tk.Label):
    """文字按钮（底部那排）。和 WowButton 一样有 set(text, enabled)。"""

    def __init__(self, parent, text, command, **kw):
        super().__init__(parent, text=text, bg=parent.cget("bg"), fg=TEXT, font=(FONT, 10), cursor="hand2", **kw)
        self.command, self.enabled, self.alert = command, True, False
        self.bind("<Enter>", lambda e: self.enabled and self.configure(fg=GOLD))
        self.bind("<Leave>", lambda e: self.configure(fg=self._rest_color()))
        self.bind("<ButtonRelease-1>", lambda e: self.enabled and self.command())

    def _rest_color(self):
        return (BAD if self.alert else TEXT) if self.enabled else OFF_TEXT

    def set_alert(self, on, text):
        """红色角标（客服回复了反馈）。"""
        self.alert = on
        self.configure(text=text, fg=self._rest_color())

    def set(self, text=None, enabled=None):
        if text is not None:
            self.configure(text=text)
        if enabled is not None:
            self.enabled = enabled
            self.configure(fg=TEXT if enabled else OFF_TEXT, cursor="hand2" if enabled else "arrow")


class Echo:
    """一句提示同时写到两个地方（主窗口的提示行、兑换小窗口），主窗口那行没字就收起来。"""

    def __init__(self, *labels, on_change=None):
        self.labels, self.on_change = labels, on_change

    def configure(self, text=None, fg=None, **_):
        for lb in self.labels:
            kw = {}
            if text is not None:
                kw["text"] = text
            if fg is not None:
                kw["fg"] = fg
            lb.configure(**kw)
        if self.on_change:
            self.on_change()

    config = configure

    def cget(self, key):
        return self.labels[0].cget(key)


def panel(parent, title):
    """一块内容：上面一条细线，金色小标题。返回里面可以放东西的 Frame。"""
    tk.Frame(parent, bg=EDGE, height=1).pack(fill="x")
    inner = tk.Frame(parent, bg=PANEL, pady=10)
    inner.pack(fill="x", pady=(0, 8))
    tk.Label(inner, text=title, bg=PANEL, fg=GOLD_DIM, font=(FONT, 10, "bold"), anchor="w").pack(fill="x", pady=(0, 6))
    return inner


# ---------------------------------------------------------------------------
# 启动器窗口
# ---------------------------------------------------------------------------

def icon_name():
    """窗口 / 任务栏图标：繁体模式用「譯」字的那个。"""
    name = "icon_hant.ico" if i18n.mode() == "hant" else "icon.ico"
    return name if os.path.exists(resource("assets", name)) else "icon.ico"


SITE = "https://runelingo.com"


def site_url(path="/"):
    """官网上界面语言对应的那一页：简体 /、繁体 /hant/、其他语言 /<语言>/。"""
    ui = i18n.ui()
    prefix = ("/hant" if i18n.mode() == "hant" else "") if ui == "zh" else "/" + ui
    return SITE + prefix + path


def hant_url(url):
    """服务器给的领取 / 验证链接：繁体模式下换成官网繁体版的同一页。"""
    for base in ("https://runelingo.com/", "https://wow.husen.ca/"):
        if i18n.mode() == "hant" and url.startswith(base) and not url.startswith(base + "hant/"):
            return base + "hant/" + url[len(base):]
    return url


def running_flavor(game_exe):
    """正在运行的游戏程序在哪个安装目录、是哪个版本：(…\\World of Warcraft, "_forever_")。认不出就是 (None, None)。"""
    path = ntpath if "\\" in (game_exe or "") else os.path      # 路径是 Windows 的写法就按 Windows 的规则拆
    folder = path.dirname(game_exe or "")
    name = path.basename(folder)
    if name.startswith("_") and name.endswith("_") and len(name) > 2:
        return path.dirname(folder), name
    return None, None


PASTE_HELP = "已连上，等队友说话。要让程序在翻译完成后自动粘贴译文，需要「辅助功能」权限：点下面的按钮打开系统设置，在「辅助功能」里打开 RuneLingo。不授权也可以使用，译文会复制到剪贴板，按 Ctrl+V 粘贴。"


def _dir_key(path):
    """比较两个文件夹是不是同一个时用的写法：不分大小写（Windows 和 macOS 默认都不分），斜杠统一。"""
    return ntpath.normcase(ntpath.normpath(path or ""))


CORNER_NAMES = {"TOPLEFT": "左上角", "TOPRIGHT": "右上角", "BOTTOMLEFT": "左下角", "BOTTOMRIGHT": "右下角"}


def link_diagnosis(st, game_dir, flavor, installed_at, off_chars, corner="BOTTOMRIGHT"):
    """找到了游戏窗口、但没收到插件信号时，最可能的原因。按把握从大到小判断，返回 (代号, 给用户看的一句话)。
    st：翻译进程写的状态（app.Overlay._write_status）；installed_at：插件装进游戏的时间；off_chars：把插件关掉的角色。
    代号：min 游戏最小化 / flavor 开的不是装了插件的那个游戏 / restart 游戏比插件先开 /
    covered 色块被挡或颜色被改 / black 抓到黑屏 / disabled 最近玩的角色没启用 / enter 其余情况（多半还没进入游戏世界）。"""
    if st.get("minimized"):
        return "min", "游戏窗口最小化了，这时读不到插件的信号。切回游戏就会接上。"
    run_dir, run_flavor = running_flavor(st.get("game_exe"))
    if run_flavor and game_dir and (_dir_key(run_dir) != _dir_key(game_dir)
                                    or run_flavor.lower() != (flavor or "").lower()):
        return "flavor", ("正在运行的游戏是「%s」，插件装在了另一个版本或另一个目录。点下面的按钮，把插件装到正在运行的游戏里。"
                          % i18n.t(FLAVOR_NAMES.get(run_flavor, run_flavor)).replace(" ", "\u00a0"))
    started = st.get("game_started")
    if installed_at and started and installed_at > started + 5:
        return "restart", "游戏是在安装插件之前打开的，插件还没有加载。请完全退出游戏，再重新打开。"
    hint, lasted = st.get("hint"), st.get("hint_for") or 0
    if (st.get("partial") or 0) >= 2:                  # 色块的识别标记出现过两次以上，但内容一直读不出来
        text = ("插件的信号被挡住了：请移开盖在游戏画面%s的东西（其他窗口、帧数显示、录屏工具、其他插件的色块），"
                "并关闭画面滤镜和 HDR。也可以在「游戏设置」里把色块换到另一个角。")
        return "covered", text % i18n.t(CORNER_NAMES.get(corner, CORNER_NAMES["TOPLEFT"]))
    if hint == "offscreen" and lasted >= 5:
        return "offscreen", ("游戏窗口的%s在屏幕外面，读不到插件的信号。请把游戏窗口整个拖回屏幕里，或者把窗口最大化。"
                             % i18n.t(CORNER_NAMES.get(corner, CORNER_NAMES["TOPLEFT"])))
    if hint == "grabfail" and lasted >= 5:
        if plat.MAC:
            return "grabfail", "RuneLingo 还没有获得「屏幕录制」权限，读不到插件在游戏画面上显示的信号。点下面的按钮打开系统设置，在「屏幕与系统音频录制」里打开 RuneLingo，然后退出并重新打开本程序。"
        return "grabfail", "系统没有让程序读取屏幕画面。请关掉正在运行的远程桌面、录屏或安全软件后再试；一直不行的话，请点「反馈问题」。"
    if hint == "black" and lasted >= 5:
        return "black", "读到的游戏画面是黑的。如果已经进入游戏世界，请在游戏的图形设置里把显示模式改成「窗口化（全屏）」。"
    if off_chars:
        return "disabled", ("角色「%s」上次退出游戏时没有启用插件。如果现在玩的是这个角色：在角色选择界面点左下角的「插件」，勾选 RuneLingo，再进入游戏。"
                            % ("、" if i18n.ui() == "zh" else ", ").join(off_chars[:3]))
    return "enter", "选好角色、进入游戏世界后，几秒内就会接上。已经在游戏世界里的话，请在角色选择界面的「插件」里确认 RuneLingo 已勾选。"


class Launcher:
    def __init__(self):
        diaglog.init(app.DIAG_PATH, "L")          # 先于读配置：配置损坏重建、写不进去这些事要记得下来
        self.cfg = app.load_config()
        if not os.path.exists(app.CONFIG_PATH):
            app.save_config(self.cfg)
        i18n.set_mode(self.cfg.get("lang", "auto"))      # 简体 / 繁体：界面文字在 Tk 这一层统一转换
        i18n.set_ui(app.chat_langs(self.cfg)[0])         # 界面语言 = 用户选的「我的语言」
        i18n.install_tk_hook()
        self.settings = load_settings()
        self.relay = app.Relay(self.cfg)
        diaglog.init(app.DIAG_PATH, "L")
        self.proc = None
        self.events = queue.Queue()
        self.service_ok = None
        self.closed = False          # 窗口已经销毁（正在退出）：各个定时循环看到它就不再排下一次
        self.updating = False        # 正在下载 / 安装更新：两个「立即更新」按钮都不能再点

        root = self.root = tk.Tk()
        if SELFTEST:
            root.attributes("-alpha", 0.0)       # 打包版自检：窗口全程透明，不打扰正在用电脑的人
        root.title(WINDOW_TITLE if i18n.ui() == "zh" else BRAND)
        dark_titlebar(root)
        root.configure(bg=BG)
        root.resizable(False, False)
        try:
            plat.set_icon(root, resource("assets", icon_name()))
        except tk.TclError:
            pass
        k = self.k = plat.ui_scale(root)
        pct = min(UI_SCALES, key=lambda v: abs(v - k * 100))
        self.hero_img = tk.PhotoImage(file=resource("assets", "ui", "hero_%d.png" % pct))
        self.logo_img = tk.PhotoImage(file=resource("assets", "ui", ("logo_hant_%d.png" if i18n.mode() == "hant" else "logo_%d.png") % pct))
        W, HH = self.hero_img.width(), self.hero_img.height()
        P = int(24 * k)                                       # 左右留白
        wrap = W - 2 * P

        # --- 顶部横幅：Logo、英文名（主）、中文名（副）；官网地址在右上角 ---
        hero = self.hero = tk.Canvas(root, width=W, height=HH + int(40 * k), bg=BG, highlightthickness=0, bd=0)
        hero.pack(fill="x")
        hero.create_image(0, 0, image=self.hero_img, anchor="nw")
        hero.create_image(P, int(20 * k), image=self.logo_img, anchor="nw")
        tx = P + self.logo_img.width() + int(12 * k)
        hero.create_text(tx, int(16 * k), text=BRAND, fill=WHITE, anchor="nw", font=(plat.FONT_LATIN, 21, "bold"))
        hero.create_text(tx, int(50 * k), text="魔兽聊天翻译 · Translator", fill=DIM, anchor="nw", font=(FONT, 10))
        # 官网地址：点了用浏览器打开（按界面语言去对应的那一版）
        site = hero.create_text(W - P, int(26 * k), text="runelingo.com  ›", fill=GOLD, anchor="ne", font=(FONT, 9))
        hero.tag_bind(site, "<Enter>", lambda e: (hero.itemconfigure(site, fill=WHITE, font=(FONT, 9, "underline")),
                                                    hero.configure(cursor="hand2")))
        hero.tag_bind(site, "<Leave>", lambda e: (hero.itemconfigure(site, fill=GOLD, font=(FONT, 9)), hero.configure(cursor="")))
        hero.tag_bind(site, "<ButtonRelease-1>", lambda e: self.open_site())

        # --- 运行状态条（压在横幅下沿）---
        play = Card(hero, fill="#1f150e", outline="#4f3a2a", radius=8, pad=10)
        play_top = int(84 * k)
        hero.create_window(P, play_top, window=play, anchor="nw", width=W - 2 * P)
        row = play.inner
        self.run_dot = tk.Label(row, text="●", bg=play.fill, fg=DIM, font=(FONT, 11))
        self.run_dot.pack(side="left", padx=(int(6 * k), 0))
        self.run_label = tk.Label(row, text="未启动", bg=play.fill, fg=WHITE, font=(FONT, 12, "bold"))
        self.run_label.pack(side="left", padx=(int(6 * k), 0))
        self.run_hint = tk.Label(row, text="", bg=play.fill, fg=DIM, font=(FONT, 9), justify="left", anchor="w",
                                 wraplength=int((W - 2 * P) * (0.5 if i18n.ui() == "zh" else 0.4)))
        self.run_hint.pack(side="left", padx=(int(10 * k), 0))
        self.stop_button = WowButton(row, "停止", self.stop, width=6)
        self.start_button = WowButton(row, "启动", self.start, width=6, primary=True)
        self.start_button.pack(side="right", before=self.run_dot)

        self.play, self.hero_h = play, play_top

        body = tk.Frame(root, bg=BG, padx=P)
        body.pack(fill="both", expand=True)

        # 有新版本时的横幅（平时不显示）：以前只在页脚有一行小字，很多人没看见
        self.update_banner = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=GOLD,
                                      padx=int(12 * k), pady=int(8 * k))
        self.update_banner_button = WowButton(self.update_banner, "立即更新", self.update_action, width=8, primary=True)
        self.update_banner_button.pack(side="right", padx=(int(10 * k), 0))
        col = tk.Frame(self.update_banner, bg=CARD)
        col.pack(side="left", fill="x", expand=True)
        self.update_banner_text = tk.Label(col, text="", bg=CARD, fg=GOLD, font=(FONT, 10, "bold"), anchor="w",
                                           justify="left", wraplength=int(300 * k))
        self.update_banner_text.pack(fill="x")
        self.update_banner_notes = tk.Label(col, text="", bg=CARD, fg=TEXT, font=(FONT, 9), anchor="w",
                                            justify="left", wraplength=int(300 * k))
        # 「开始使用」：一张矮卡片，放在下面几张卡片上面。右上角是四步的进度记号，下面只写当前这一步（原因和做法）。
        # 四步都完成就收起；以后只有接不上游戏时才再出现（见 update_setup）。余额、游戏、语音几张卡片一直都在。
        setup = self.setup_card = Card(body, pad=14)
        head = tk.Frame(setup.inner, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="开始使用", bg=CARD, fg=DIM, font=(FONT, 9), anchor="w").pack(side="left")
        self.setup_marks = {}
        for key in ("chat", "addon", "game", "credit"):          # 靠右排，所以倒着放
            mark = tk.Label(head, text="○", bg=CARD, fg=DIM, font=(FONT, 10, "bold"), width=2)
            mark.pack(side="right")
            self.setup_marks[key] = mark
        self.setup_count = tk.Label(head, text="", bg=CARD, fg=DIM, font=(FONT, 9))
        self.setup_count.pack(side="right", padx=(0, int(6 * k)))
        self.setup_title = tk.Label(setup.inner, text="", bg=CARD, fg=WHITE, font=(FONT, 11, "bold"), anchor="w")
        self.setup_title.pack(fill="x", pady=(int(4 * k), 0))
        self.setup_detail = tk.Label(setup.inner, text="", bg=CARD, fg=TEXT, font=(FONT, 9), anchor="w", justify="left",
                                     wraplength=int(wrap - 32 * k))
        self.setup_detail.pack(fill="x")
        self.setup_button = WowButton(setup.inner, "安装插件", lambda: None, width=12, primary=True, height=30)
        self.setup_titles = {"credit": "翻译额度", "game": "打开游戏", "addon": "游戏内插件", "chat": "开始翻译"}
        self.setup_sig = None
        self._setup_shown = False

        # --- 翻译什么：游戏聊天 / Discord 语音，两张等高的卡片并排 ---
        tiles = tk.Frame(body, bg=BG)
        tiles.pack(fill="x", pady=(int(10 * k), 0))
        self.tiles_frame = tiles
        tiles.grid_columnconfigure(0, weight=1, uniform="tile")
        tiles.grid_columnconfigure(1, weight=1, uniform="tile")
        game = Card(tiles, pad=14)
        game.grid(row=0, column=0, sticky="new", padx=(0, int(6 * k)))
        vc = self.voice_card = Card(tiles, pad=14)
        vc.grid(row=0, column=1, sticky="new", padx=(int(6 * k), 0))
        tile_wrap = int((wrap - 12 * k) / 2 - 30 * k)

        def tile_head(card, icon, title, badge=None):
            """卡片标题行：图标、标题，右边可以有一个小标签。标签先占位，标题最后放：地方不够时缩的是标题，不会压到标签上。"""
            row = tk.Frame(card.inner, bg=CARD)
            row.pack(fill="x")
            tk.Label(row, image=icon, bg=CARD).pack(side="left")
            tag = None
            if badge:
                tag = tk.Label(row, text=badge, bg=VOICE_DIM, fg=VOICE, font=(FONT, 8, "bold"), padx=int(5 * k))
                tag.pack(side="right", padx=(int(6 * k), 0))
            # 标题能用的宽度：半张卡片减去内边距、图标、标签。放不下就把字号缩小，最小 9 号（外语的标题比中文长）
            room = (W - 2 * P - int(12 * k)) / 2 - 2 * card.p - icon.width() - int(8 * k)
            if tag is not None:
                room -= tag.winfo_reqwidth() + int(6 * k)
            size = 11
            while size > 9 and tkfont.Font(family=FONT, size=size, weight="bold").measure(i18n.t(title)) > room:
                size -= 1
            tk.Label(row, text=title, bg=CARD, fg=WHITE, font=(FONT, size, "bold"), anchor="w").pack(
                side="left", padx=(int(8 * k), 0), fill="x", expand=True)
            return tag

        self.ic_chat = tk.PhotoImage(file=resource("assets", "ui", "ic_chat_%d.png" % pct))
        self.ic_voice = tk.PhotoImage(file=resource("assets", "ui", "ic_voice_%d.png" % pct))
        g = game.inner
        tile_head(game, self.ic_chat, "游戏聊天")
        self.game_name = tk.Label(g, text="", bg=CARD, fg=TEXT, font=(FONT, 10), anchor="w", justify="left",
                                  wraplength=tile_wrap)
        self.game_name.pack(fill="x", pady=(int(8 * k), 0))
        self.game_status = tk.Label(g, text="", bg=CARD, fg=GOOD, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=tile_wrap)
        self.game_status.pack(fill="x", pady=(int(2 * k), 0))
        self.game_buttons = tk.Frame(g, bg=CARD)
        self.game_buttons.pack(fill="x", side="bottom", pady=(int(10 * k), 0))
        self.addon_action = WowButton(self.game_buttons, "安装插件", self.install_addon, width=10, primary=True)
        self.game_open = WowButton(self.game_buttons, "游戏设置", self.open_game, width=10)
        self.game_open.pack(fill="x")

        v = vc.inner
        self.voice_badge = tile_head(vc, self.ic_voice, "Discord 语音", badge="测试功能")
        self.voice_line = tk.Label(v, text="", bg=CARD, fg=TEXT, font=(FONT, 9), anchor="w", justify="left",
                                   wraplength=tile_wrap)
        self.voice_line.pack(fill="x", pady=(int(8 * k), 0))
        self.voice_state = tk.Label(v, text="", bg=CARD, fg=DIM, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=tile_wrap)
        self.voice_state.pack(fill="x", pady=(int(2 * k), 0))
        vb = tk.Frame(v, bg=CARD)
        vb.pack(fill="x", side="bottom", pady=(int(10 * k), 0))
        self.voice_on_button = WowButton(vb, "开启语音字幕", lambda: self.set_voice(True), width=10, primary=True)
        self.voice_off_button = WowButton(vb, "关闭语音字幕", lambda: self.set_voice(False), width=10)
        self.voice_sig = None
        self.tiles = (game, vc)

        # --- 余额：一张横排的卡片，左边是余额，右边是购买 / 兑换（一直都在，不能被别的东西挤掉）---
        bal = self.balance_card = Card(body, pad=14)
        bal.pack(fill="x", pady=(int(10 * k), 0))
        b = bal.inner
        b.grid_columnconfigure(0, weight=1)
        left = tk.Frame(b, bg=CARD)
        left.grid(row=0, column=0, sticky="nw")
        tk.Label(left, text="余额", bg=CARD, fg=DIM, font=(FONT, 9), anchor="w").pack(fill="x")
        self.balance_label = tk.Label(left, text="查询中…", bg=CARD, fg=WHITE, font=(plat.FONT_LATIN, 20, "bold"), anchor="w")
        self.balance_label.pack(fill="x")
        self.balance_sub = tk.Label(left, text="", bg=CARD, fg=GOLD, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=int(wrap * 0.5))
        self.balance_sub.pack(fill="x")
        # 用量明细：每天扣了多少钱、文字几条、语音几句，以及怎么扣的（自带模型时收起来）
        self.usage_link = tk.Label(left, text="用量明细 ›", bg=CARD, fg=GOLD, font=(FONT, 9), cursor="hand2", anchor="w")
        self.usage_link.bind("<ButtonRelease-1>", lambda e: self.open_usage())
        self.usage_link.pack(fill="x", pady=(int(6 * k), 0))
        self.bal_buttons = tk.Frame(b, bg=CARD)
        self.bal_buttons.grid(row=0, column=1, sticky="se", padx=(int(12 * k), 0))   # 贴底：右下的兑换链接和左下的「用量明细」同一行
        self.trial_button = WowButton(self.bal_buttons, "领取免费 200 条", self.claim_trial, width=12, primary=True)
        self.redeem_open = WowButton(self.bal_buttons, "兑换 / 推广码", self.open_redeem, width=12, primary=True)
        self.buy_button = WowButton(self.bal_buttons, "购买兑换码", lambda: self.open_site("/#price"), width=12, primary=True)
        self.redeem_link = tk.Label(self.bal_buttons, text="已有兑换码 / 推广码 ›", bg=CARD, fg=GOLD, font=(FONT, 9),
                                    cursor="hand2", anchor="e")
        self.redeem_link.bind("<ButtonRelease-1>", lambda e: self.open_redeem())
        self.redeem_open.pack(fill="x")
        self.trial_polls = 0


        # 提示行：兑换、领取试用、装插件的结果（没字时收起来）
        self.notice = tk.Label(body, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        self.notice_anchor = tk.Frame(body, bg=BG, height=1)
        self.notice_anchor.pack(fill="x")

        # --- 底部一排文字按钮 ---
        tk.Frame(body, bg=LINE_SOFT, height=1).pack(fill="x", pady=(int(12 * k), 0))
        bar = tk.Frame(body, bg=BG)
        bar.pack(fill="x", pady=(int(8 * k), int(6 * k)))
        self.update_button = None
        items = (("找回余额", self.open_recover), ("自带模型", self.open_own_model), ("反馈问题", self.open_feedback),
                 ("检查更新", self.update_action),
                 ("语言", self.change_langs))
        for n, (label, cmd) in enumerate(items):
            bar.grid_columnconfigure(n * 2, weight=1, uniform="bar")
            link = Link(bar, label, cmd, pady=int(4 * k), wraplength=int(wrap / len(items)) - int(10 * k))
            if i18n.ui() != "zh":
                link.configure(font=(FONT, 9))
            link.grid(row=0, column=n * 2, sticky="ew")
            if n < len(items) - 1:
                tk.Frame(bar, bg=LINE_SOFT, width=1, height=int(16 * k)).grid(row=0, column=n * 2 + 1)
            if label == "检查更新":
                self.update_button = link
            if label == "反馈问题":
                self.feedback_link = link

        # --- 页脚：服务状态、版本 / 设备编号 ---
        # 页脚上面的一行说明：只在有事要说时出现（连不上的原因和做法、设置保存不了、更新没装上）。
        # 页脚那一排放不下长句子，硬塞会把窗口撑宽。
        self.alert = tk.Label(body, text="", bg=BG, fg=WARN, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        self.alert_shown, self.update_alert = "", ""
        self.install_alert = ""     # 「上次更新没有完成」：和检查更新的结果分开，检查成功不清掉它，开始下载新版才清
        foot = tk.Frame(body, bg=BG)
        foot.pack(fill="x", pady=(0, int(12 * k)))
        self.foot = foot
        self.footer = tk.Label(foot, text="", bg=BG, fg=DIM, font=(FONT, 8), anchor="w")
        self.footer.pack(side="left")
        self.update_label = tk.Label(foot, text=VERSION_TEXT, bg=BG, fg=DIM, font=(FONT, 8), anchor="w",
                                     justify="left", wraplength=int(200 * k))
        self.update_label.pack(side="left", padx=(int(6 * k), 0))
        self.pending_update = None
        self.pending_kind = None             # "stable" / "beta" / "rollback"，见 pick_update
        self.device_label = None
        if not app.has_token(self.cfg):
            self.device_label = tk.Label(foot, text=self.device_text(), bg=BG, fg=DIM, font=(FONT, 8), cursor="hand2")
            self.device_label.pack(side="right")
            self.device_label.bind("<Button-1>", self.copy_device)

        # --- 两个小窗口：兑换 / 推广码、游戏设置（先建好藏起来，点了再出来）---
        self.redeem_win, rb = self.panel_window("兑换 / 推广码")
        tk.Label(rb, text="粘贴兑换码（WOW- 开头）或推广码，点「兑换」。", bg=BG, fg=DIM, font=(FONT, 9),
                 anchor="w").pack(fill="x")
        row = tk.Frame(rb, bg=BG)
        row.pack(fill="x", pady=(int(10 * k), 0))
        box = tk.Frame(row, bg=EDGE, padx=1, pady=1)
        box.pack(side="left", fill="x", expand=True)
        self.cdk = tk.Entry(box, bg=FIELD, fg=TEXT, insertbackground=GOLD, relief="flat", font=(plat.FONT_MONO, 11), width=26)
        self.cdk.pack(fill="x", ipady=int(5 * k), padx=1)
        self.cdk.bind("<Return>", lambda e: self.redeem())
        self.redeem_button = WowButton(row, "兑换", self.redeem, width=6, primary=True)
        self.redeem_button.pack(side="right", padx=(int(8 * k), 0))
        redeem_msg = tk.Label(rb, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left",
                              wraplength=int(360 * k))
        redeem_msg.pack(fill="x", pady=(int(8 * k), 0))
        self.cdk_msg = Echo(self.notice, redeem_msg, on_change=self.sync_notice)

        self.game_win, gb = self.panel_window("游戏设置")

        def section(title, first=False):
            """设置窗口里的一段：上面一条细线（第一段没有），金色小标题。"""
            if not first:
                tk.Frame(gb, bg=LINE_SOFT, height=1).pack(fill="x", pady=(int(14 * k), 0))
            tk.Label(gb, text=title, bg=BG, fg=GOLD, font=(FONT, 10, "bold"), anchor="w").pack(
                fill="x", pady=(int(4 if first else 12) * k, int(6 * k)))

        def note(text, fg=DIM):
            label = tk.Label(gb, text=text, bg=BG, fg=fg, font=(FONT, 9), anchor="w", justify="left", wraplength=int(360 * k))
            label.pack(fill="x", pady=(int(4 * k), 0))
            return label

        def menu_style(m, width):
            m.configure(bg=SEC, fg=TEXT, activebackground=SEC_HOVER, activeforeground=WHITE, relief="flat",
                        highlightthickness=1, highlightbackground=EDGE, font=(FONT, 9), width=width)
            m["menu"].configure(bg=SEC, fg=TEXT, activebackground=BTN, activeforeground=WHITE, font=(FONT, 9))

        # 游戏：目录和版本、插件、色块位置
        section("游戏", first=True)
        self.dir_label = tk.Label(gb, text="", bg=BG, fg=TEXT, font=(FONT, 9), anchor="w", justify="left",
                                  wraplength=int(360 * k))
        self.dir_label.pack(fill="x")
        row = tk.Frame(gb, bg=BG)
        row.pack(fill="x", pady=(int(8 * k), 0))
        self.flavor = tk.StringVar()                          # 游戏里的文件夹名（_forever_ 等），程序用这个
        self.flavor_label = tk.StringVar()                    # 下拉框里给人看的名字
        self.flavor_menu = tk.OptionMenu(row, self.flavor_label, "")
        # 宽度按最长的版本名（英文的 World of Warcraft Forever 比中文长，16 个字宽会被截掉两头）
        menu_style(self.flavor_menu, min(26, max(16, max(len(i18n.t(n)) for n in FLAVOR_NAMES.values()) + 1)))
        self.flavor_menu.pack(side="left")
        WowButton(row, "浏览…", self.browse, width=6).pack(side="right")
        row = tk.Frame(gb, bg=BG)
        row.pack(fill="x", pady=(int(12 * k), 0))
        self.addon_label = tk.Label(row, text="", bg=BG, fg=TEXT, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=int(250 * k))
        self.addon_label.pack(side="left", fill="x", expand=True)
        self.addon_button = WowButton(row, "安装插件", self.install_addon, width=8)
        self.addon_button.pack(side="right")
        # 色块位置：和其他也画色块的插件撞在同一个角时换一个角（工单 fed244a3）。插件和翻译进程都跟着改
        row = tk.Frame(gb, bg=BG)
        row.pack(fill="x", pady=(int(12 * k), 0))
        tk.Label(row, text="色块位置", bg=BG, fg=TEXT, font=(FONT, 9), anchor="w").pack(side="left")
        self.corner_label = tk.StringVar(value=i18n.t(CORNER_NAMES[app.strip_corner(self.cfg)]))
        self.corner_menu = tk.OptionMenu(row, self.corner_label, "")
        menu_style(self.corner_menu, max(10, max(len(i18n.t(n)) for n in CORNER_NAMES.values()) + 1))     # 俄语的「左上角」有 17 个字母
        self.corner_menu["menu"].delete(0, "end")
        for corner in app.STRIP_CORNERS:
            self.corner_menu["menu"].add_command(label=i18n.t(CORNER_NAMES[corner]),
                                                 command=lambda c=corner: self.set_corner(c))
        self.corner_menu.pack(side="right")
        self.corner_note = note("插件在游戏画面的这个角显示一小条色块，程序从这里读取聊天。"
                                "如果和其他插件的色块重叠，请换一个角，然后在游戏聊天框输入 /reload。")

        # 翻译语言：第一次打开时选的两种。要改就重新走一遍那两步
        section("翻译语言")
        row = tk.Frame(gb, bg=BG)
        row.pack(fill="x")
        mine, server = app.chat_langs(self.cfg)
        names = dict(app.LANGUAGES)
        tk.Label(row, text="%s  ⇄  %s" % (names[server], names[mine]), bg=BG, fg=TEXT, font=(FONT, 10, "bold"),
                 anchor="w").pack(side="left")
        WowButton(row, "更改", self.change_langs, width=6).pack(side="right")

        # Discord 语音字幕（测试功能）：本机只录 Discord 的声音，识别和翻译都在服务器上，不用下载东西
        section("Discord 语音字幕")
        self.voice_var = tk.BooleanVar(value=bool(voice.settings(self.cfg)["enabled"]) and voice.supported())
        tk.Checkbutton(gb, text="显示 Discord 语音字幕（测试功能）", variable=self.voice_var, command=self.toggle_voice,
                       state="normal" if voice.supported() else "disabled", disabledforeground=DIM,
                       bg=BG, fg=TEXT, selectcolor=FIELD, activebackground=BG, activeforeground=WHITE, font=(FONT, 9),
                       anchor="w").pack(fill="x")
        note("把队友在 Discord 语音频道里说的话识别成文字，翻译后显示在游戏的翻译页里。"      # 不换行空格：别从 Discord 两边断行
             "程序只录取 Discord 的声音，声音在说话的同时发送到服务器识别，服务器不保存录音。"
             "需要翻译的语音每句按一条聊天计入用量，不论长短；不需要翻译的话、语气词和杂音都不计。游戏不在前台时暂停识别，不计入用量。" + ("" if plat.MAC else "需要 Windows 11。"))
        note("语音字幕目前支持\u00a09\u00a0种语言：中文、英语、韩语、德语、法语、西班牙语、葡萄牙语、意大利语和俄语，这些语言之间可以互相翻译。队友说其他语言（例如日语）时无法识别。").pack_configure(pady=(int(6 * k), 0))   # 不换行空格：别把「9」和「种」拆到两行
        if not voice.supported():
            note("macOS 版暂不支持语音字幕。" if plat.MAC else "这台电脑的系统版本不支持（需要 Windows 11）。", WARN).pack_configure(pady=(int(8 * k), 0))
        # 游戏画面上的电影字幕，前面带说话人的头像和名字（从 Discord 叠加层上认人，见 app/dcwatch.py）
        self.subs_var = tk.BooleanVar(value=bool(voice.settings(self.cfg)["subs"]))
        tk.Checkbutton(gb, text="在游戏画面上显示语音字幕", variable=self.subs_var, command=self.toggle_subs,
                       state="normal" if voice.supported() else "disabled", disabledforeground=DIM,
                       bg=BG, fg=TEXT, selectcolor=FIELD, activebackground=BG, activeforeground=WHITE, font=(FONT, 9),
                       anchor="w").pack(fill="x", pady=(int(8 * k), 0))
        note("勾选后，语音字幕显示在游戏画面上方，不再写进翻译页。每句停留几秒，最多同时显示三句。"
             "按住 Alt 键可以用鼠标拖动字幕，位置会自动保存。"
             "在 Discord 的设置里开启「游戏内覆盖」后，每句前面会显示说话人的头像和名字。")
        brow = tk.Frame(gb, bg=BG)
        brow.pack(fill="x", pady=(int(8 * k), 0))
        WowButton(brow, "恢复字幕默认位置", self.reset_subs_pos, width=6).pack(side="left")

        # 更新：勾上后「检查更新」会收到测试版；取消勾选再检查，可以退回正式版
        section("更新")
        self.beta_var = tk.BooleanVar(value=bool(self.settings.get("beta_updates")))
        tk.Checkbutton(gb, text="接收测试版更新", variable=self.beta_var, command=self.toggle_beta, bg=BG, fg=TEXT,
                       selectcolor=FIELD, activebackground=BG, activeforeground=WHITE, font=(FONT, 9),
                       anchor="w").pack(fill="x")
        self.beta_note = note("测试版会比正式版早一些收到新功能，可能不够稳定。取消勾选后点「检查更新」，可以退回正式版。")
        # 固定窗口宽度：提示文字换行位置不同时，窗口不跟着变宽变窄
        tk.Frame(gb, bg=BG, width=int(360 * k), height=1).pack()

        game = self.settings.get("game_dir") or find_game_dir()
        self.set_game_dir(game, self.settings.get("flavor"))
        self.auto_update_addon()
        self.write_addon_lang()                       # 插件里的文字跟程序的简体 / 繁体一致
        # 打开就开始翻译，不用再点「启动」（自检时不启动，免得多开一个翻译进程）
        if self.settings.get("auto_start", True) and not SELFTEST:
            root.after(800, self.start)
        if self.settings.get("auto_check_update", True):   # 2.0.8 起安装界面不再提供这个选项；以前关掉的用户仍按旧设置，只在点「检查更新」时联网
            root.after(1500, self.auto_check_update)
        root.after(2500, self.tell_config_reset)
        root.after(3000, self.tell_update_failed)
        self.flavor.trace_add("write", lambda *a: self.flavor_changed())
        self.started = True
        diaglog.note("launcher", ver=APP_VERSION, ui=i18n.ui(), scale=round(self.k, 2), game=bool(self.game_dir),
                     flavor=self.flavor.get()[:20], onboarded=bool(self.settings.get("onboarded")),
                     addon=toc_version(os.path.join(addon_dir(self.game_dir, self.flavor.get()), ADDON + ".toc")) or ""
                     if self.game_dir and self.flavor.get() else "")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Map>", lambda e: e.widget is root and self.again(60, self.keep_size_safe))
        root.after(200, self.tick)
        root.after(100, self.pump)
        self.refit()
        self.refresh_account()
        self.refresh_service()

    # --- 小窗口（兑换 / 游戏设置）：一直存在，关掉只是藏起来 ---
    def panel_window(self, title):
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title(title)
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        try:
            plat.set_icon(win, resource("assets", icon_name()))
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        body = tk.Frame(win, bg=BG, padx=int(20 * self.k), pady=int(16 * self.k))
        body.pack(fill="both", expand=True)
        tk.Label(body, text=title, bg=BG, fg=WHITE, font=(FONT, 13, "bold"), anchor="w").pack(fill="x", pady=(0, int(6 * self.k)))
        return win, body

    def show_window(self, win):
        dark_titlebar(win)
        win.deiconify()
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + int(120 * self.k)
        win.geometry("+%d+%d" % (max(0, x), max(0, y)))
        win.lift()
        win.focus_set()

    def open_redeem(self):
        self.show_window(self.redeem_win)
        self.cdk.focus_set()

    def open_game(self):
        self.show_window(self.game_win)

    def refit(self):
        """卡片高度跟着内容走：状态条、游戏和语音两块卡片（等高）、余额卡片、横幅高度。内容变了就调一次。"""
        if getattr(self, "_refit_pending", False):
            return
        self._refit_pending = True

        def run():
            self._refit_pending = False
            self.root.update_idletasks()
            self.play.fit()
            self.hero.configure(height=self.hero_h + self.play.need() + int(4 * self.k))
            if getattr(self, "_setup_shown", False):
                self.setup_card.fit()
            self.balance_card.fit()
            game, vc = self.tiles
            h = max(game.need(), vc.need())
            for c in (game, vc):
                c.min_h = h
                c.fit()
        self.root.after_idle(run)

    def say(self, text, fg=DIM):
        self.cdk_msg.configure(text=text, fg=fg)

    # --- 「开始使用」清单 ---
    def use_running_game(self):
        """清单里的按钮：正在运行的游戏不是装了插件的那个，就把游戏目录 / 版本换成正在运行的，并把插件装进去。"""
        st = self.read_status() or {}
        run_dir, run_flavor = running_flavor(st.get("game_exe"))
        if not run_flavor or run_flavor not in game_flavors(run_dir):
            return
        self.set_game_dir(run_dir, run_flavor)
        self.install_if_missing()
        self.update_setup()

    def setup_state(self, on, phase, waited):
        """四步各自的状态：{步骤: (记号, 记号颜色, 说明, 说明颜色, 按钮)}。按钮是 (文字, 回调) 或 None。
        记号：✓ 完成 / ● 卡在这一步，需要用户做点什么 / ○ 还没轮到或正在等。"""
        DONE, TODO, WAIT = ("✓", GOOD), ("●", WARN), ("○", DIM)
        st = (self.read_status() or {}) if on else {}
        r = self.relay
        # 1. 额度
        if r.own:
            credit = DONE + ("使用自带模型，不占额度。", DIM, None)
        elif r.unlimited:
            credit = DONE + ("不限额。", DIM, None)
        elif r.balance is None:
            credit = WAIT + (self.balance_why() or "正在查询…", DIM, None)
        elif r.trial_left > 0:
            credit = DONE + ("免费额度还剩 %d 条。" % r.trial_left, DIM, None)
        elif r.balance > 0:
            credit = DONE + ("余额 %s。" % ("%s%.2f" % (r.currency, int(r.balance * 100) / 100)), DIM, None)
        elif r.trial_claimed is False:
            credit = TODO + ("新电脑可以免费翻译 200 条，无需注册。点下面「余额」里的「领取免费 200 条」。", TEXT, None)
        else:
            credit = TODO + ("额度用完了。点下面「余额」里的「购买兑换码」充值后才能继续翻译。", TEXT, None)
        # 2. 游戏
        if not on:
            game = WAIT + ("翻译还没有启动，点上面的「启动」。", DIM, None)
        elif phase is None:
            game = WAIT + ("正在启动…", DIM, None)
        elif phase == "win":
            game = TODO + ("请打开魔兽世界。先开游戏还是先开本程序都可以。", TEXT, None)
        else:
            game = DONE + ("已找到游戏窗口。", DIM, None)
        # 3. 插件
        installed = bool(self.game_dir and self.flavor.get() and toc_version(
            os.path.join(addon_dir(self.game_dir, self.flavor.get()), ADDON + ".toc")))
        code = None
        if phase == "ok":
            addon = DONE + ("已收到插件的信号。", DIM, None)
        elif not self.game_dir or not self.flavor.get():
            addon = TODO + ("没有找到魔兽世界的安装目录。点下面「游戏聊天」里的「游戏设置」，选择 World of Warcraft 文件夹。", TEXT, None)
        elif not installed:
            addon = TODO + ("插件还没有装进游戏。点下面的按钮安装。", TEXT, ("安装插件", self.install_addon))
        elif phase == "addon" and waited < 8:
            addon = WAIT + ("正在等插件的信号…", DIM, None)
        elif phase == "addon":
            if time.time() - getattr(self, "_off_checked", 0) > 15:        # 别每秒扫硬盘
                self._off_checked, self._off_chars = time.time(), disabled_characters(self.game_dir, self.flavor.get())
            code, text = link_diagnosis(st, self.game_dir, self.flavor.get(), self.addon_installed_at(),
                                        getattr(self, "_off_chars", []), app.strip_corner(self.cfg))
            button = ("装到这个游戏", self.use_running_game) if code == "flavor" else None
            if code == "grabfail" and plat.MAC:
                button = ("打开系统设置", lambda: self.open_privacy("screen"))
            addon = TODO + (text, TEXT, button)
        else:
            addon = WAIT + ("插件已装好，打开游戏后自动连接。", DIM, None)
        self.setup_why = code if phase == "addon" else ("win" if phase == "win" else "")
        if self.setup_why:
            diaglog.change("why", v=self.setup_why, credit=credit[0] == "✓")
        # 4. 翻译
        ask_paste = phase == "ok" and st.get("nopaste") and not self.settings.get("paste_asked")
        if ask_paste:                                 # macOS：还没给辅助功能授权。只提醒到用户点过一次按钮为止，不授权也能用
            chat = TODO + (PASTE_HELP, TEXT, ("打开系统设置", lambda: self.open_privacy("paste")))
        elif st.get("tr", 0) > 0:
            chat = DONE + ("已经翻译了 %d 句。" % st["tr"], DIM, None)
        elif phase == "ok" and st.get("nobal", 0) > 0:
            chat = TODO + ("收到了队友的发言，但没有额度，所以没有翻译。请先完成第一步。", TEXT, None)
        elif phase == "ok":
            chat = WAIT + ("已连上，等队友说话。想先试试：在游戏聊天框里打一句话，按 Ctrl+T。", TEXT, None)
        else:
            chat = WAIT + ("连上以后，队友的发言会显示在游戏里聊天框上方的「翻译」页。", DIM, None)
        return {"credit": credit, "game": game, "addon": addon, "chat": chat}

    def addon_installed_at(self):
        """插件是什么时候装进游戏的：优先用装的时候记下的时间；老版本装的没记，用插件文件夹的创建时间。"""
        at = self.settings.get("addon_installed_at")
        if at and self.settings.get("addon_installed_to") == [self.game_dir, self.flavor.get()]:
            return at
        try:
            return os.path.getctime(addon_dir(self.game_dir, self.flavor.get()))
        except OSError:
            return None

    def update_setup(self):
        """每秒看一次清单要不要显示、每一步写什么。只在内容变了的时候动控件。"""
        if not getattr(self, "started", False):
            return
        on = self.running()
        phase = self.link_phase() if on else None
        waited = time.time() - getattr(self, "_phase_since", time.time())
        st = (self.read_status() or {}) if on else {}
        if not self.game_dir and st.get("game_exe"):         # 没找到游戏目录，但游戏开着：就用正在运行的那个
            run_dir, run_flavor = running_flavor(st.get("game_exe"))
            if run_flavor and run_flavor in game_flavors(run_dir):
                diaglog.note("game_dir_from_running", flavor=run_flavor[:20])
                self.use_running_game()
        r = self.relay
        used_before = (r.trial_claimed and 0 <= (r.trial_left or 0) < 200) or (r.balance or 0) > 0 or r.own or r.unlimited
        if (st.get("tr", 0) > 0 or used_before) and not self.settings.get("onboarded"):
            self.settings["onboarded"] = True                 # 翻译成功过（或者是用过的老用户）：以后不再一打开就显示
            save_settings(self.settings)
        stuck = on and ((phase == "addon" and waited > 20) or (phase == "win" and waited > self.STUCK_AFTER)
                        or bool(phase == "ok" and st.get("nopaste") and not self.settings.get("paste_asked")))
        steps = self.setup_state(on, phase, waited)
        order = ("credit", "game", "addon", "chat")
        # 先说需要用户动手的那一步（●）；都只是在等（○）的话，说第一个没完成的
        current = next((key for key in order if steps[key][0] == "●"), None) or next((key for key in order if steps[key][0] != "✓"), None)
        show = current is not None and (not self.settings.get("onboarded") or stuck)
        if show:
            mark, color, text, text_color, button = steps[current]
            sig = (current, mark, text, button and button[0], tuple(steps[key][0] for key in order))
            if sig != self.setup_sig:
                self.setup_sig = sig
                for key in order:
                    done = steps[key][0] == "✓"
                    self.setup_marks[key].configure(text="✓" if done else ("●" if key == current else "○"),
                                                    fg=GOOD if done else (WARN if key == current else DIM))
                self.setup_count.configure(text="%d / 4" % (order.index(current) + 1))
                self.setup_title.configure(text=self.setup_titles[current])
                if i18n.ui() == "zh":
                    text = re.sub(r"(?<=\d) (?=[\u4e00-\u9fff])", "\u00a0", text)      # 「200 条」不从中间断行
                self.setup_detail.configure(text=text)
                self.setup_button.pack_forget()
                if button:
                    self.setup_button.command = button[1]
                    self.setup_button.set(text=button[0], enabled=True)
                    # 按钮的宽度是创建时按当时的字算的：换了字（外语可能长得多）要重新算，不然两头的字被切掉
                    self.setup_button.configure(width=self.setup_button.font.measure(i18n.tr(button[0])) + int(32 * self.k))
                    self.setup_button.pack(anchor="w", pady=(int(8 * self.k), 0))
                self.refit()
        else:
            self.setup_why = ""
        if show != self._setup_shown:
            self._setup_shown = show
            if show:
                self.setup_card.pack(fill="x", pady=(int(8 * self.k), 0), before=self.tiles_frame)
            else:
                self.setup_card.pack_forget()
            self.refit()

    def sync_notice(self):
        self.refit()
        if self.notice.cget("text") and not self.notice.winfo_ismapped():
            self.notice.pack(fill="x", pady=(int(10 * self.k), 0), after=self.notice_anchor)
        elif not self.notice.cget("text") and self.notice.winfo_ismapped():
            self.notice.pack_forget()

    def device_text(self):
        d = self.cfg.get("device_id", "")
        return "设备编号 %s…%s · 复制" % (d[:6], d[-5:]) if len(d) > 12 else "设备编号 %s · 复制" % d

    def sync_game_tile(self, state):
        """游戏卡片：游戏名、插件状态；插件没装 / 要更新时按钮变成红色的「安装 / 更新插件」。"""
        flavor = self.flavor.get()
        if not self.game_dir:
            self.game_name.configure(text="没找到魔兽世界", fg=WARN)
            self.game_status.configure(text="点「游戏设置」选目录", fg=DIM)
        else:
            self.game_name.configure(text=FLAVOR_NAMES.get(flavor, flavor), fg=TEXT)
            self.game_status.configure(text=state[0], fg=state[1])
        need = state[2]
        self.refit()
        self.addon_action.pack_forget()
        self.game_open.pack_forget()
        if need:
            self.addon_action.set(need)
            self.addon_action.pack(fill="x")
        else:
            self.game_open.pack(fill="x")

    # --- 游戏目录 ---
    def set_game_dir(self, game_dir, flavor=None):
        self.game_dir = game_dir if game_dir and game_flavors(game_dir) else ""
        flavors = game_flavors(self.game_dir) if self.game_dir else []
        menu = self.flavor_menu["menu"]
        menu.delete(0, "end")
        for name in flavors:
            menu.add_command(label=FLAVOR_NAMES.get(name, name), command=lambda n=name: self.flavor.set(n))
        if flavor not in flavors:
            flavor = "_forever_" if "_forever_" in flavors else (flavors[0] if flavors else "")
        self.flavor.set(flavor)
        self.flavor_label.set(i18n.t(FLAVOR_NAMES.get(flavor, flavor) if flavor else "（没有找到）"))
        if self.game_dir:
            self.dir_label.configure(text=self.game_dir, fg=TEXT)
        else:
            self.dir_label.configure(text="没找到魔兽世界的安装目录。点「浏览…」选到 World of Warcraft 这个文件夹。", fg=WARN)
        self.settings.update(game_dir=self.game_dir, flavor=flavor)
        save_settings(self.settings)
        self.refresh_addon()

    def browse(self):
        chosen = filedialog.askdirectory(parent=self.root, title="选择 World of Warcraft 文件夹",
                                         initialdir=self.game_dir or "C:\\")
        if not chosen:
            return
        chosen = os.path.normpath(chosen)
        # 选深了（选到了 _forever_ 或更里面）往上找，选浅了（选到 D:\Games 或整个盘）往下找两层
        found = locate_game_dir(chosen)
        if found:
            diaglog.note("browse", ok=1, depth=len(found.split(os.sep)) - len(chosen.split(os.sep)))
            return self.set_game_dir(found)
        diaglog.note("browse", ok=0, **folder_hint(chosen))
        self.dir_label.configure(text="%s\n这个文件夹里没有找到魔兽世界，请选 World of Warcraft 文件夹本身。" % chosen, fg=BAD)

    def flavor_changed(self):
        self.flavor_label.set(i18n.t(FLAVOR_NAMES.get(self.flavor.get(), self.flavor.get())))
        self.settings["flavor"] = self.flavor.get()
        save_settings(self.settings)
        self.refresh_addon()
        if getattr(self, "started", False):   # 用户自己选了目录或换了版本：这个版本还没装插件就直接装上
            self.install_if_missing()

    def install_if_missing(self):
        if not self.game_dir or not self.flavor.get():
            return
        if toc_version(os.path.join(addon_dir(self.game_dir, self.flavor.get()), ADDON + ".toc")) is None \
                and toc_version(resource("addon", ADDON, ADDON + ".toc")):
            self.install_addon()

    # --- 插件 ---
    def refresh_addon(self):
        bundled = toc_version(resource("addon", ADDON, ADDON + ".toc")) or "?"
        if not self.game_dir or not self.flavor.get():
            self.addon_label.configure(text="插件：先选游戏目录", fg=DIM)
            self.addon_button.set("安装插件", enabled=False)
            self.sync_game_tile(("", DIM, None))
            return
        installed = toc_version(os.path.join(addon_dir(self.game_dir, self.flavor.get()), ADDON + ".toc"))
        if installed is None:
            self.addon_label.configure(text="插件：还没安装", fg=WARN)
            self.addon_button.set("安装插件", enabled=True)
            self.sync_game_tile(("插件还没安装", WARN, "安装插件"))
        elif version_key(installed) < version_key(bundled):
            self.addon_label.configure(text="插件：已装 v%s，可以更新到 v%s" % (installed, bundled), fg=WARN)
            self.addon_button.set("更新插件", enabled=True)
            self.sync_game_tile(("插件可以更新到 v%s" % bundled, WARN, "更新插件"))
        else:
            self.addon_label.configure(text="插件：已是最新 v%s" % installed, fg=GOOD)
            self.addon_button.set("重新安装", enabled=True)
            self.sync_game_tile(("✓ 插件 v%s 已就绪" % installed, GOOD, None))

    def auto_update_addon(self):
        """打开启动器时自动处理插件：
        - 找到游戏、插件还没装、以前也没自动装过：自动装好（只做一次，用户后来自己删了插件就不再硬塞）；
        - 已经装了但比程序自带的旧：顺手更新。"""
        if not self.game_dir or not self.flavor.get():
            return
        installed = toc_version(os.path.join(addon_dir(self.game_dir, self.flavor.get()), ADDON + ".toc"))
        bundled = toc_version(resource("addon", ADDON, ADDON + ".toc"))
        if installed is None and bundled and not self.settings.get("addon_auto_installed"):
            self.install_addon()
            if toc_version(os.path.join(addon_dir(self.game_dir, self.flavor.get()), ADDON + ".toc")):
                self.settings["addon_auto_installed"] = True
                save_settings(self.settings)
        elif installed and bundled and version_key(installed) < version_key(bundled):
            self.install_addon()

    def install_addon(self):
        target = addon_dir(self.game_dir, self.flavor.get())
        first_time = not os.path.isdir(target)
        try:
            os.makedirs(target, exist_ok=True)
            source = resource("addon", ADDON)
            for name in os.listdir(source):
                shutil.copy2(os.path.join(source, name), os.path.join(target, name))
        except PermissionError:
            msg = "没有权限写入游戏目录。请关掉本程序，右键图标选「以管理员身份运行」再试。"
            self.addon_label.configure(text=msg, fg=BAD)
            self.say(msg, BAD)
            return
        except OSError as e:
            self.addon_label.configure(text="安装失败：%s" % e, fg=BAD)
            self.say("插件安装失败：%s" % e, BAD)
            return
        self.write_addon_lang()
        self.refresh_addon()
        self.settings.update(addon_installed_at=time.time(), addon_installed_to=[self.game_dir, self.flavor.get()])
        save_settings(self.settings)
        diaglog.note("addon_install", first=bool(first_time), flavor=self.flavor.get()[:20],
                     ver=toc_version(os.path.join(target, ADDON + ".toc")) or "")
        if first_time:
            self.settings["addon_auto_installed"] = True     # 装过一次（手动或自动），以后就不再自动装
            save_settings(self.settings)
        tip = "完全退出游戏再重新进入" if first_time else "在游戏聊天框输入 /reload"
        self.addon_label.configure(text=self.addon_label.cget("text") + "\n已装好。游戏开着的话，" + tip + " 才生效。")
        name = FLAVOR_NAMES.get(self.flavor.get(), self.flavor.get())
        self.say("插件已装进%s。游戏开着的话，%s 才生效。" % (name, tip), GOOD)

    def write_addon_lang(self):
        """把简体 / 繁体的选择写进已装插件的 ChatBridge_Lang.lua，游戏里插件的文字跟程序一致（游戏开着要 /reload）。
        返回 True 表示文件有改动。"""
        if not self.game_dir or not self.flavor.get():
            return False
        target = os.path.join(addon_dir(self.game_dir, self.flavor.get()), "ChatBridge_Lang.lua")
        if not os.path.isdir(os.path.dirname(target)):
            return False
        fitted = fit_toc_interface(self.game_dir, self.flavor.get())    # 正式服、怀旧服：TOC 版本号跟上游戏（「无限」不动）
        if fitted:
            diaglog.note("toc_fit", flavor=self.flavor.get()[:20], v=fitted)
            settings = getattr(self, "settings", None)
            if isinstance(settings, dict):          # TOC 只在游戏启动时读：游戏开着的话要完全退出再进（「restart」那条提示靠这个时间）
                settings["addon_installed_at"] = time.time()
                save_settings(settings)
        text = ('-- Written by the launcher: UI language of the addon ("hans", "hant", "en", "ru" ...). nil = follow the game client.\n'
                'ChatBridgeLang = "%s"\n' % (i18n.mode() if i18n.ui() == "zh" else i18n.ui())
                + "-- Which corner of the game screen the colour strip sits in (chosen in the launcher's game settings).\n"
                'ChatBridgeCorner = "%s"\n' % app.strip_corner(self.cfg)
                + "-- The strip is laid out vertically (launcher 2.2.8+). Without this line the addon stays horizontal for older launchers.\n"
                'ChatBridgeLayout = "V"\n')
        try:
            with open(target, encoding="utf-8") as f:
                if f.read() == text:
                    return False
        except OSError:
            pass
        try:
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            return True
        except OSError:
            return False

    def toggle_beta(self):
        """勾上 / 取消「接收测试版更新」：存起来，马上查一次更新，结果显示在页脚。"""
        self.settings["beta_updates"] = bool(self.beta_var.get())
        save_settings(self.settings)
        diaglog.note("beta_updates", on=self.settings["beta_updates"])
        if not self.updating:
            self.check_update(manual=True)

    # --- 语音字幕（测试功能） ---
    def set_voice(self, on):
        """主窗口「Discord 语音」卡片上的开启 / 关闭按钮：和游戏设置里的勾选框是同一个设置。"""
        self.voice_var.set(bool(on))
        self.toggle_voice()

    VOICE_STATES = {
        "listening": ("● 正在收听 Discord", GOOD),
        "waiting_app": ("● 等 Discord 打开", WARN),
        "err:no_balance": ("● 额度用完了，已暂停", BAD),
        "err:offline": ("● 暂时连不上服务器，恢复后会自动继续", WARN),
        "err:own": ("● 使用自带模型时不能开启", WARN),
        "err:busy": ("● 语音识别比较忙，有几句话没有显示", WARN),
        "err:auth": ("● 设备编号无效，没有开始", BAD),
        "capture_error": ("● 录不到 Discord 的声音，正在重试", BAD),
    }

    def sync_voice_tile(self):
        """「Discord 语音」卡片：说明、现在的状态、开启 / 关闭按钮。每秒看一次，只在内容变了的时候动控件。
        还没开过语音字幕的，卡片描边用金色，让人一眼看到这里有新功能。"""
        enabled = bool(voice.settings(self.cfg)["enabled"])
        desc = "队友在语音频道里说的话，识别后翻译显示在游戏的翻译页里。"
        state, color, button = "", DIM, None
        if not voice.supported():
            desc, button = ("macOS 版暂不支持语音字幕。" if plat.MAC else "这台电脑需要 Windows 11 才能使用语音字幕。"), ("on", False)
        elif self.relay.own:
            desc, button = "使用自带模型时不能开启语音字幕。", ("on", False)
        elif not enabled:
            button = ("on", True)
        else:
            button = ("off", True)
            st = self.read_status() if self.running() else None
            if not self.running():
                state, color = "已开启，启动翻译后开始收听。", DIM
            elif not st or not st.get("voice"):
                state, color = "正在启动…", DIM
            else:
                state, color = self.VOICE_STATES.get(st["voice"], self.VOICE_STATES["listening"])
                if st["voice"] == "listening" and st.get("voice_n"):
                    state += "\n" + "已识别 %d 句" % int(st["voice_n"])
        fresh = button == ("on", True) and not self.settings.get("voice_tried")
        sig = (desc, state, color, button, fresh)
        if sig == self.voice_sig:
            return
        self.voice_sig = sig
        self.voice_line.configure(text=desc)
        self.voice_state.configure(text=state, fg=color)
        if state:
            self.voice_state.pack(fill="x", pady=(int(4 * self.k), 0), after=self.voice_line)
        else:
            self.voice_state.pack_forget()
        self.voice_on_button.pack_forget()
        self.voice_off_button.pack_forget()
        which = self.voice_off_button if button[0] == "off" else self.voice_on_button
        which.set(enabled=button[1])
        which.pack(fill="x")
        self.voice_card.outline = GOLD if fresh else CARD_LINE
        self.voice_card.redraw()
        self.refit()

    def toggle_voice(self):
        """勾上 / 取消语音字幕：存进配置；翻译在跑就重启一下，让它按新设置开始或停止收听。"""
        self.sync_cfg()
        self.cfg["voice"] = dict(voice.settings(self.cfg), enabled=bool(self.voice_var.get()))
        app.save_config(self.cfg, only=("voice",))
        if self.cfg["voice"]["enabled"] and not self.settings.get("voice_tried"):
            self.settings["voice_tried"] = True            # 开过一次就不再用金色描边提醒
            save_settings(self.settings)
        diaglog.note("voice_set", on=self.cfg["voice"]["enabled"])
        self.restart_overlay()
        self.sync_voice_tile()

    def toggle_subs(self):
        """「在游戏画面上显示语音字幕」：存进配置；翻译在跑就重启一下。"""
        self.sync_cfg()
        self.cfg["voice"] = dict(voice.settings(self.cfg), subs=bool(self.subs_var.get()))
        app.save_config(self.cfg, only=("voice",))
        diaglog.note("voice_subs", on=self.cfg["voice"]["subs"])
        self.restart_overlay()

    def reset_subs_pos(self):
        """「恢复字幕默认位置」：去掉玩家拖出来的位置；翻译在跑就重启一下，字幕回到画面上方正中。"""
        self.cfg.pop("subs_pos", None)
        app.save_config(self.cfg, only=("subs_pos",))
        diaglog.note("subs_pos_reset")
        self.restart_overlay()

    def set_corner(self, corner):
        """换色块位置：存进配置（翻译进程按它读）、写进插件（游戏里 /reload 后生效）、翻译在跑就重启一下。"""
        if corner == app.strip_corner(self.cfg):
            return
        self.cfg["strip_corner"] = corner
        app.save_config(self.cfg, only=("strip_corner",))
        self.corner_label.set(i18n.t(CORNER_NAMES[corner]))
        written = self.write_addon_lang()
        diaglog.note("corner", v=corner, written=bool(written))
        self.restart_overlay()
        if written:
            self.corner_note.configure(text="已改为%s。请在游戏里输入 /reload 后生效。"
                                       % i18n.t(CORNER_NAMES[corner]), fg=GOOD)
        else:
            self.corner_note.configure(text="已改为%s，但没能写进游戏里的插件。请先在上面装好插件，再选一次。"
                                       % i18n.t(CORNER_NAMES[corner]), fg=WARN)

    def change_langs(self):
        """换语言：记一笔「要重新选」，然后重新打开启动器——它一起来就先弹那两步（翻译在跑就接着跑）。"""
        self.cfg["langs_ask"] = True
        app.save_config(self.cfg, only=("langs_ask",))
        args = [sys.executable] if app.FROZEN else [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")]
        if self.running():
            args.append("--autostart")
        # 新的启动器起来时这个旧的还没退出：先把「只开一个」的锁放掉，不然新的会以为已经开着一个，自己退出
        release_single_instance()
        try:
            subprocess.Popen(args, close_fds=True)
        except OSError:
            claim_single_instance()
            self.say("没能自动重新打开。关掉再打开一次就行。", WARN)
            return
        self.shutdown()

    # --- 启动和停止 ---
    def overlay_command(self):
        if app.FROZEN:
            return [sys.executable, "--overlay"]
        return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py"), "--overlay"]

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        if self.running():
            return
        self.crash_alert = ""
        if plat.MAC and not plat.capture_access():
            plat.capture_access(ask=True)        # 第一次启动：让系统弹出屏幕录制的授权提示（系统只弹一次）
        self.proc = subprocess.Popen(self.overlay_command(), cwd=os.path.dirname(app.CONFIG_PATH) or None,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.tick_once()

    def stop(self):
        if self.running():
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self.tick_once()

    # 翻译开着但还没接上游戏的两种情况，等多久以后给一句怎么办的提示（秒）
    STUCK_AFTER = 180
    # 状态条上的字、一直接不上时状态条右边的小字。具体原因和做法写在「开始使用」清单里（update_setup）
    STUCK_TEXT = {
        "win": ("等游戏打开", "看下面的提示"),
        "addon": ("等插件信号", "看下面的提示"),
    }

    def link_phase(self):
        """翻译进程接上游戏没有：None = 没在跑或刚启动还没状态；"win" = 没找到游戏窗口；"addon" = 找到窗口但没收到插件信号；"ok"。"""
        st = self.read_status()
        if not st:
            return None
        if not st.get("win"):
            return "win"
        return "ok" if st.get("addon") else "addon"

    def tick_once(self):
        on = self.running()
        phase = self.link_phase() if on else None
        if phase != getattr(self, "_phase", None):          # 换了阶段重新计时
            self._phase, self._phase_since = phase, time.time()
            diaglog.note("phase", v=phase or "", on=bool(on))
        waiting = phase in self.STUCK_TEXT
        stuck = waiting and time.time() - self._phase_since > (20 if phase == "addon" else self.STUCK_AFTER)
        self.run_dot.configure(fg=(WARN if waiting else GOOD) if on else DIM)
        self.run_label.configure(text=(self.STUCK_TEXT[phase][0] if waiting else "翻译运行中") if on else "未启动")
        if on != getattr(self, "_shown_on", None):          # 启动 / 停止只显示一个
            self._shown_on = on
            self.refit()
            (self.start_button if on else self.stop_button).pack_forget()
            (self.stop_button if on else self.start_button).pack(side="right", before=self.run_dot)
        self.update_setup()
        self.sync_voice_tile()
        if on:
            self.run_hint.configure(text=self.STUCK_TEXT[phase][1] if stuck else "窗口可以最小化，别关")
        elif self.proc is not None:
            code = self.proc.returncode
            dup = code == app.ALREADY_RUNNING_EXIT
            self.proc = None
            if code and not dup:
                # 翻译进程不是正常结束的（出错，或被安全软件结束）：以前这里和用户自己点「停止」显示得一模一样
                hexcode = "%X" % (code & 0xFFFFFFFF)
                diaglog.note("overlay_exit", code=hexcode)
                again = time.time() - getattr(self, "_crash_at", 0) < 300
                self._crash_at = time.time()
                if again or self.closed:
                    # 状态条里只放得下一句短的，做法写在页脚上面那一行
                    self.run_hint.configure(text="翻译程序意外退出（代码 %s）" % hexcode)
                    self.crash_alert = i18n.t("翻译程序连续意外退出（代码 %s）。请点「反馈问题」，勾选「附带排障信息」发给我们；也请看看安全软件有没有拦截 RuneLingo。") % hexcode
                else:
                    self.run_hint.configure(text="翻译程序意外退出（代码 %s），正在重新启动…" % hexcode)
                    self.root.after(1500, self.start)
            elif dup:
                # 后台已经有一个翻译进程（上一次的没退干净）：新起的这个自己退了。说清楚，不然用户只看到「未启动」
                diaglog.note("dup_start")
                self.run_hint.configure(text="后台已有一个翻译程序在运行，这次没有启动。请稍后再试，或重新启动电脑。")
            else:
                self.run_hint.configure(text="已停止。点「启动」继续翻译，下次打开程序会自动启动")
        elif (not self.run_hint.cget("text") or self.run_hint.cget("text") == i18n.t("窗口可以最小化，别关")
              or self.run_hint.cget("text") in [i18n.t(v[1]) for v in self.STUCK_TEXT.values()]):
            self.run_hint.configure(text="启动中…" if self.settings.get("auto_start", True) else "每次玩之前点「启动」")

    def again(self, ms, fn):
        """定时循环排下一次。所有自己给自己排期的循环（pump、tick、定时查余额…）都用它，并且放在 finally 里调：
        循环里某一步出了错也照样有下一次，不然启动器会从此「按钮点了没反应」。窗口销毁以后就不排了。"""
        if self.closed:
            return
        try:
            self.root.after(ms, fn)
        except tk.TclError:
            pass

    def shutdown(self):
        """停掉翻译进程并关窗口。先立起 closed，免得还在跑的定时循环去碰已经销毁的控件。"""
        self.closed = True
        try:
            self.stop()
        finally:
            self.root.destroy()

    def keep_size(self):
        """主窗口缩成一条标题栏时，恢复成内容该有的大小。
        起因：窗口最小化期间内容高度变了（阶段切换、提示条出现或消失），还原时 Tk 偶尔会把窗口定成几乎零大小
        （纯 Tk 小脚本能复现，约五次里一次），并把它当成用户自己拖出来的大小，之后不再跟着内容走。
        geometry("") 让它重新按内容定大小。每秒的 tick 和窗口还原（<Map>）时都查一次。"""
        root = self.root
        if root.state() != "normal":
            return
        if root.winfo_width() < root.winfo_reqwidth() - 2 or root.winfo_height() < root.winfo_reqheight() - 2:
            diaglog.note("resize", w=root.winfo_width(), h=root.winfo_height())
            root.geometry("")

    def keep_size_safe(self):
        try:
            self.keep_size()
        except Exception:
            log_error("恢复窗口大小出错")

    def tick(self):
        self.keep_size_safe()
        try:
            self.tick_once()
        except Exception:
            log_error("刷新运行状态出错")
        finally:
            self.again(1000, self.tick)

    # --- 额度 ---
    def background(self, kind, fn):
        threading.Thread(target=lambda: self.events.put((kind,) + tuple(fn())), daemon=True).start()

    def read_status(self):
        """翻译进程写的状态（几秒一次）。翻译没在跑或者状态太旧就返回 None。"""
        if not self.running():
            return None
        try:
            with open(app.STATUS_PATH, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            return None
        return st if time.time() - st.get("at", 0) < 60 else None

    def state_header(self):
        """顺带报给服务器的匿名连接状态：只有版本和几个数字，用来统计「装了但没连上」的有多少。"""
        st = self.read_status()
        parts = ["v=" + APP_VERSION, "run=%d" % (1 if st else 0)]
        if st:
            parts += ["win=%d" % bool(st.get("win")), "addon=%d" % bool(st.get("addon")),
                      "chat=%d" % int(st.get("chat", 0)), "tr=%d" % int(st.get("tr", 0)),
                      "err=%d" % int(st.get("err", 0)), "nobal=%d" % int(st.get("nobal", 0)),
                      "lost=%d" % int(st.get("lost", 0)),
                      # 2.0.5 起：漏读分成游戏在前台时漏的 / 切出去时漏的；bad = 看到色块但内容读不对的次数
                      "lostf=%d" % int(st.get("lostf", 0)), "lostb=%d" % int(st.get("lostb", 0)),
                      "bad=%d" % int(st.get("partial", 0))]
            why = getattr(self, "setup_why", "")
            if why:
                parts.append("why=" + why)
        return ";".join(parts)

    def refresh_account(self):
        try:
            self.background("account", lambda: self.relay.account(self.state_header()))
        except Exception:
            log_error("定时查余额出错")
        finally:
            self.again(60000, self.refresh_account)

    def refresh_service(self):
        try:
            self.background("service", lambda: (self.relay.healthy(),))
        except Exception:
            log_error("定时查服务状态出错")
        finally:
            self.again(30000, self.refresh_service)

    # --- 检查更新 ---
    def update_action(self):
        if self.pending_update:
            self.start_update()
        else:
            self.check_update(manual=True)

    def auto_check_update(self):
        """自动检查更新：打开时查一次，之后每 6 小时再查（很多人开着程序几天不关）。"""
        try:
            if not self.updating:
                self.check_update(manual=False)
        except Exception:
            log_error("自动检查更新出错")
        finally:
            self.again(6 * 3600 * 1000, self.auto_check_update)

    def tell_update_failed(self):
        """上次点了「立即更新」，现在打开的却还是旧版本：安装没有完成（多半被安全软件拦了）。说一声，别让人以为更新过了。"""
        failed = self.settings.pop("update_failed", None)
        if failed:
            save_settings(self.settings)
            diaglog.note("upd_notdone", ver=str(failed)[:12])
            self.install_alert = i18n.t("上次更新到 %s 没有完成，可能被安全软件拦了。可以再点一次「检查更新」") % failed

    def check_update(self, manual):
        self.update_button.set(enabled=False)
        if manual:
            self.update_label.configure(text="正在检查更新…", fg=DIM)
        beta_on = bool(self.settings.get("beta_updates"))
        from_beta = self.settings.get("beta_installed") == APP_VERSION
        self.background("update_info", lambda: check_channels(beta_on, from_beta) + (manual,))

    def on_update_info(self, info, kind, err, manual):
        if self.updating:                # 已经在下载了：这次检查的结果不用管，更不能把按钮恢复成可点
            return
        self.update_button.set(enabled=True)
        if err and not manual:
            # 自动检查（每 6 小时）偶尔失败：只记一笔，之前查到的新版本、横幅和按钮都保持原样
            diaglog.change("upd_check", ok=False, manual=False)
            return
        self.pending_update = None
        self.pending_kind = None
        if err:
            diaglog.change("upd_check", ok=False, manual=bool(manual))
            # 页脚只写一句短的；原因和做法写在页脚上面那一行（自己点的才写，自动检查失败不打扰）
            self.update_label.configure(text="版本 %s" % APP_VERSION, fg=BAD if manual else DIM)
            if manual:
                self.update_alert = i18n.t("版本 %s · 检查更新失败：%s") % (APP_VERSION, i18n.t(err))
        else:
            self.update_alert = ""
        if err:
            pass
        elif kind == "rollback":
            # 取消了测试版：退回正式版要用户自己点，不在横幅里催
            self.pending_update, self.pending_kind = info, kind
            self.update_label.configure(text="现在是测试版 %s，可以退回正式版 %s" % (APP_VERSION, info["version"]), fg=GOLD)
            self.update_button.set("退回正式版")
            if self.update_banner.winfo_ismapped():
                self.update_banner.pack_forget()
                self.refit()
            write_update_hint({})
        elif kind:
            self.pending_update, self.pending_kind = info, kind
            notes = str(info.get("notes", ""))[:80]
            self.update_label.configure(text=("发现测试版 %s" if kind == "beta" else "发现新版本 %s") % info["version"],
                                        fg=GOLD)     # 说明写在上面的横幅里
            self.update_button.set("立即更新")
            # 最低可用版本（服务器平时不写这一项）：比它旧就换成红色的「太旧」提示
            low = str(info.get("min_version") or "")
            too_old = bool(re.fullmatch(r"\d+(\.\d+){1,3}", low)) and version_key(APP_VERSION) < version_key(low)
            self.update_banner_text.configure(
                text=("这个版本太旧了，请更新到 %s" % info["version"]) if too_old
                else ("有测试版 %s" if kind == "beta" else "有新版本 %s") % info["version"], fg=BAD if too_old else GOLD)
            if too_old:
                notes = "不更新的话，有些功能可能不正常。"
            self.update_banner_notes.configure(text=notes)
            if notes and not self.update_banner_notes.winfo_ismapped():
                self.update_banner_notes.pack(fill="x", pady=(int(2 * self.k), 0))
            elif not notes and self.update_banner_notes.winfo_ismapped():
                self.update_banner_notes.pack_forget()
            self.update_banner.configure(highlightbackground=BAD if too_old else GOLD)
            if not self.update_banner.winfo_ismapped():
                self.update_banner.pack(fill="x", pady=(int(12 * self.k), 0),
                                        before=self.setup_card if self._setup_shown else self.tiles_frame)   # 横幅在最上面
                self.refit()
            write_update_hint({"latest": info["version"], "min": low if too_old else ""})
        else:
            self.update_label.configure(text=("版本 %s · 已是最新" % APP_VERSION) if manual else "版本 %s" % APP_VERSION,
                                        fg=GOOD if manual else DIM)
            self.update_button.set("检查更新")
            if self.update_banner.winfo_ismapped():      # 刚取消测试版等情况：之前的「有测试版」横幅收起来
                self.update_banner.pack_forget()
                self.refit()
            write_update_hint({})

    def set_update_busy(self, busy, text="立即更新"):
        """页脚的「立即更新」和横幅上的那个按钮是同一件事的两个入口，必须一起禁用、一起恢复。"""
        self.updating = busy
        self.update_button.set(text, enabled=not busy)
        self.update_banner_button.set(text, enabled=not busy)

    def start_update(self):
        info = self.pending_update
        if self.updating or not info:        # 已经在下载：重复点击不再起第二个下载线程
            return
        self.set_update_busy(True, "下载中")
        self.update_label.configure(text="正在下载 %s…" % info["version"], fg=GOLD)
        self.update_kind = self.pending_kind

        def progress(done, total):
            self.events.put(("update_progress", done, total))

        self.background("update_ready", lambda: download_update(info, progress))

    def on_update_ready(self, path, err):
        if err:
            self.update_label.configure(text=err, fg=BAD)
            self.set_update_busy(False)
            return
        if not app.FROZEN:
            self.update_label.configure(text="开发版不自动安装。安装包已下载到 %s" % path, fg=WARN)
            self.set_update_busy(False)
            return
        if plat.MAC:
            return self.install_mac_update(path)
        try:
            install_dir = os.path.dirname(os.path.abspath(sys.executable))
            args = [path, "--silent", "--dir", install_dir, "--launch"]
            if self.running():
                args.append("--autostart")
            if not os.path.exists(os.path.join(desktop_dir(), "RuneLingo.lnk")):
                args.append("--no-shortcut")              # 用户删掉了桌面图标，就别再给他建回来
            self.update_label.configure(text="正在安装新版本，马上会自动重新打开…", fg=GOLD)
            self.root.update()
            # 记下这一版是不是从测试版通道装的：取消测试版后，只有这种情况才提供「退回正式版」。
            # 先记成「待确认」，新版本真的打开了才算数（resolve_update_pending），没装上就保持原样
            self.settings["update_pending"] = {"version": str(self.pending_update["version"]),
                                               "beta": getattr(self, "update_kind", None) == "beta"}
            save_settings(self.settings)
            args += ["--lang", installer_lang()]           # 更新出错时的提示框用用户选的界面语言
            subprocess.Popen(args, cwd=tempfile.gettempdir(), close_fds=True,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0x8) | 0x200)   # 0x200 新进程组
        except Exception:
            # 安装包起不来（多半是杀毒软件把刚下载的 exe 拦了或删了）：留在这个版本，按钮恢复，可以再试
            log_error("启动安装包出错")
            self.update_label.configure(text="安装包没能启动，可能被杀毒软件拦了", fg=BAD)
            self.set_update_busy(False)
            return
        # 安装包已经在跑了，它会先关掉本程序再换文件；这里自己先收拾干净退出
        self.shutdown()

    def open_privacy(self, which):
        """macOS：打开系统设置里对应的授权页。先向系统申请一次，这样 RuneLingo 会出现在那一页的列表里。"""
        try:
            (plat.capture_access if which == "screen" else plat.paste_access)(ask=True)
            plat.open_privacy_settings(which)
            if which == "paste":
                self.settings["paste_asked"] = True
                save_settings(self.settings)
        except Exception:
            log_error("打开系统设置出错")

    def install_mac_update(self, path):
        """macOS：下载到的是新的 RuneLingo.app（zip）。核对签名后交给一个小脚本，等本程序退出再替换并重新打开。"""
        self.update_label.configure(text="正在安装新版本，马上会自动重新打开…", fg=GOLD)
        self.root.update()
        self.settings["update_pending"] = {"version": str(self.pending_update["version"]),
                                           "beta": getattr(self, "update_kind", None) == "beta"}
        save_settings(self.settings)
        try:
            why = plat.install_update(path, autostart=self.running())
        except Exception:
            log_error("安装更新出错")
            why = "error"
        if why:
            diaglog.note("mac_update_failed", why=str(why)[:80])
            self.settings.pop("update_pending", None)
            save_settings(self.settings)
            self.update_label.configure(text="更新没有装上。请到官网下载最新版本。", fg=BAD)
            self.set_update_busy(False)
            return
        self.shutdown()

    def balance_why(self):
        """余额还没查到的原因，一句话；还在查就是 ""。以前只有「查询中…」，服务器拒绝、限速、证书不对时会一直转。"""
        if self.relay.account_err:
            return "查不到余额：%s。" % self.relay.account_err
        if self.service_ok is False:
            why, todo = app.net_last()[1:]
            return "连不上翻译服务（%s）" % why if why else "连不上翻译服务，稍后会自动重试。"     # 做法写在页脚上面那一行
        return ""

    def show_alert(self):
        """页脚上面那一行：按要紧程度只说一件事。没事就收起来。"""
        why, todo = app.net_last()[1:]
        if app.config_write_failed or settings_write_failed:
            # 配置存不进去：设置改了不生效、设备编号也留不住，必须让用户知道
            text, color = i18n.t("设置保存不了：配置文件夹写不进去，请检查安全软件"), BAD
        elif getattr(self, "crash_alert", ""):
            text, color = self.crash_alert, BAD
        elif self.service_ok is False and why:
            text, color = i18n.t("连不上翻译服务（%s）。%s") % (i18n.t(why), i18n.t(todo)), BAD
        else:
            text, color = self.update_alert or self.install_alert, WARN
        if text == self.alert_shown:
            return
        self.alert_shown = text
        self.alert.configure(text=text, fg=color)
        if text and not self.alert.winfo_manager():
            self.alert.pack(fill="x", pady=(0, int(6 * self.k)), before=self.foot)
        elif not text and self.alert.winfo_manager():
            self.alert.pack_forget()

    def tell_config_reset(self):
        """配置文件坏了、已经按默认值重建：告诉用户一次。设备编号找回来了的只是设置要重选；没找回来的，余额要找我们。"""
        how = self.cfg.pop("config_reset", None)
        if how not in ("kept", "lost"):
            return
        self.sync_cfg()
        app.save_config(self.cfg)
        win, body = self.dialog("设置已恢复为默认")
        text = ("电脑上保存的设置文件损坏了，程序已经按默认设置重新建立。设备编号和余额都还在，不受影响；"
                "语言、色块位置等设置需要重新选择一次。") if how == "kept" else (
                "电脑上保存的设置文件损坏了，程序已经按默认设置重新建立，原来的设备编号没能找回，所以余额显示为 0。"
                "如果之前充值过，余额仍然保存在服务器上：请点「反馈问题」告诉我们，我们会帮你转回来。")
        text = i18n.t(text).replace("为 0。", "为\u00a00。")          # 中文里数字前的空格不让它断行
        tk.Label(body, text=text, bg=BG, fg=TEXT, font=(FONT, 10), anchor="w", justify="left",
                 wraplength=int(380 * self.k)).pack(fill="x", pady=(4, 12))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")
        WowButton(row, "知道了", win.destroy, width=8, primary=True).pack(side="right")
        if how == "lost":
            WowButton(row, "反馈问题", lambda: (win.destroy(), self.open_feedback()), width=9).pack(side="right", padx=(0, 8))
        self.center(win)

    def show_balance(self):
        if self.relay.own:
            self.balance_label.configure(text="自带模型", fg=GOOD)
            self.balance_sub.configure(text="翻译走你自己的模型，不占额度", fg=DIM)
        elif self.relay.unlimited:
            self.balance_label.configure(text="不限额", fg=GOOD)
            self.balance_sub.configure(text="", fg=DIM)
        elif self.relay.balance is None:
            why = self.balance_why()
            self.balance_label.configure(text="查不到" if why else "查询中…", fg=DIM)
            self.balance_sub.configure(text=why, fg=WARN if why else DIM)
        else:
            left = int(max(self.relay.balance, 0) * 100) / 100
            self.balance_label.configure(text="%s%.2f" % (self.relay.currency, left),
                                         fg=WHITE if self.relay.balance > 0 or self.relay.trial_left > 0 else BAD)
            if self.relay.trial_left > 0:
                self.balance_sub.configure(text="+ 免费试用 %d 条" % self.relay.trial_left, fg=GOLD)
            elif self.relay.balance <= 0 and self.relay.trial_claimed is False:
                self.balance_label.configure(fg=WHITE)          # 新电脑：还没领试用，别一上来就标红
                self.balance_sub.configure(text="新电脑先免费领 200 条", fg=GOLD)
            elif self.relay.balance <= 0:
                self.balance_sub.configure(text="额度用完了，充值后才能接着翻", fg=BAD)
            else:
                self.balance_sub.configure(text="中文消息不翻译，不占额度", fg=DIM)
        # 余额下面的按钮：线上服务没领过试用 ->「领取免费 200 条」；领过了 ->「购买兑换码」（打开官网的价格那一段）；
        # 这两种情况下兑换都变成下面一行小字。自带模型、不限额的只留「兑换 / 推广码」
        if self.relay.own:
            self.usage_link.pack_forget()
        elif not self.usage_link.winfo_ismapped():
            self.usage_link.pack(fill="x", pady=(int(6 * self.k), 0))
        if self.relay.own or self.relay.unlimited:
            show = "redeem"
        else:
            show = "trial" if self.relay.trial_claimed is False else "buy"
        self.refit()
        if show != getattr(self, "_trial_shown", None):
            self._trial_shown = show
            for w in (self.trial_button, self.buy_button, self.redeem_open, self.redeem_link):
                w.pack_forget()
            if show == "redeem":
                self.redeem_open.pack(fill="x")
            else:
                (self.trial_button if show == "trial" else self.buy_button).pack(fill="x")
                self.redeem_link.pack(fill="x", pady=(int(8 * self.k), 0))

    def claim_trial(self):
        self.trial_button.set(enabled=False)
        self.cdk_msg.configure(text="正在申请免费试用…", fg=DIM)
        self.background("trial_started", self.relay.start_trial)

    def open_site(self, path="/"):
        import webbrowser
        webbrowser.open(site_url(path))

    def open_url(self, url):
        """用浏览器打开服务器返回的链接（领试用、推广码的验证页）。链接不在允许范围内就不打开，返回 False。
        规则见 url_allowed。打开写死在程序里的官网地址不用走这里。"""
        if not url_allowed(url, self.cfg.get("endpoint")):
            return False
        import webbrowser
        webbrowser.open(hant_url(url))
        return True

    def on_trial_started(self, url, err):
        self.trial_button.set(enabled=True)
        if not url:
            self.cdk_msg.configure(text="领不了：%s" % err, fg=BAD)
            return
        if not self.open_url(url):
            self.cdk_msg.configure(text="链接不对，没有打开。", fg=BAD)
            return
        self.cdk_msg.configure(text="已在浏览器打开领取页面：点一下「确认你是真人」就到账（15 分钟内有效）。", fg=GOLD)
        self.trial_polls = 36                       # 接下来 3 分钟每 5 秒查一次余额，到账了马上显示
        self.again(5000, self.poll_trial)

    def poll_trial(self):
        if self.trial_polls <= 0:
            return
        self.trial_polls -= 1
        if self.relay.trial_left > 0:
            self.trial_polls = 0
            self.cdk_msg.configure(text="免费试用已到账：%d 条，30 天内有效。" % self.relay.trial_left, fg=GOOD)
            diaglog.note("trial", ok=True)
            self.restart_overlay()                  # 翻译在跑的话重启一下：它可能记着「额度用完了」
            return
        try:
            self.background("account", self.relay.account)
        except Exception:
            log_error("查试用到账出错")
        finally:
            self.again(5000, self.poll_trial)

    def redeem(self):
        code = self.cdk.get().strip()
        if not code:
            self.cdk_msg.configure(text="先把兑换码或推广码粘贴进来。", fg=BAD)     # 空着点也要有反应
            return
        if app.has_token(self.cfg):
            self.cdk_msg.configure(text="你用的是不限额口令，不需要兑换。", fg=DIM)
            return
        if PROMO_RE.match(code.upper()):
            self.redeem_button.set(enabled=False)
            self.cdk_msg.configure(text="正在核对推广码…", fg=DIM)
            self.background("promo_started", lambda: self.relay.start_promo(code.upper()))
            return
        self.cdk_msg.configure(text="兑换中…", fg=DIM)
        self.redeem_button.set(enabled=False)
        self.background("redeemed", lambda: self.relay.redeem(code))

    def on_promo_started(self, url, err):
        self.redeem_button.set(enabled=True)
        if not url:
            self.cdk_msg.configure(text="推广码用不了：%s" % err, fg=BAD)
            return
        if not self.open_url(url):
            self.cdk_msg.configure(text="链接不对，没有打开。", fg=BAD)
            return
        self.cdk.delete(0, "end")
        self.cdk_msg.configure(text="已在浏览器打开验证页面，验证一下就到账（15 分钟内有效）。", fg=GOLD)
        self.promo_polls = 36                       # 接下来 3 分钟每 5 秒查一次，到账了马上显示
        self.again(5000, self.poll_promo)

    def poll_promo(self):
        if getattr(self, "promo_polls", 0) <= 0:
            return
        self.promo_polls -= 1
        if self.relay.promo_bound:
            self.promo_polls = 0
            self.cdk_msg.configure(text="推广码已生效，送你的额度已到账。", fg=GOOD)
            self.restart_overlay()
            return
        try:
            self.background("account", self.relay.account)
        except Exception:
            log_error("查推广码到账出错")
        finally:
            self.again(5000, self.poll_promo)

    # --- 用量明细 ---
    USAGE_DAYS = 14

    def open_usage(self):
        """用量明细：今天、累计花了多少，怎么扣的，最近 14 天每天文字几条、语音几句。数据现查网关的 /usage。"""
        k = self.k
        win, body = self.dialog("用量明细")
        self.usage_body = body
        self.usage_msg = tk.Label(body, text="查询中…", bg=BG, fg=DIM, font=(FONT, 9), anchor="w")
        self.usage_msg.pack(fill="x", pady=(int(4 * k), 0))
        self.usage_win = win
        self.center(win)
        self.background("usage_loaded", self.relay.usage)

    def on_usage_loaded(self, report, err):
        win = getattr(self, "usage_win", None)
        if win is None or not win.winfo_exists():
            return
        k, body = self.k, self.usage_body
        if not report:
            self.usage_msg.configure(text="查不到：%s" % (err or "连不上翻译服务"), fg=BAD)
            return
        self.usage_msg.destroy()
        spend, acc = report.get("spend") or {}, report.get("account") or {}
        cur = spend.get("currency") or acc.get("currency") or "US$"
        money = lambda v: "%s%.2f" % (cur, max(v or 0, 0))
        width = int(520 * k)
        wrapped = []                          # (标签, 比整行窄多少)：排好以后按窗口实际宽度重设换行宽度

        # 三个数：今天、累计、余额
        stats = tk.Frame(body, bg=BG)
        stats.pack(fill="x", pady=(int(4 * k), 0))
        for n, (label, value, sub) in enumerate((
                ("今天", money(spend.get("today")), "%s 条" % format((spend.get("lines") or {}).get("today", 0), ",")),
                ("累计", money(spend.get("total")), "%s 条" % format((spend.get("lines") or {}).get("total", 0), ",")),
                ("余额", money(acc.get("balance")),
                 ("+ 免费试用 %d 条" % acc["trial_left"]) if acc.get("trial_left") else
                 "约 %s 条" % format(acc.get("lines_left", 0), ",")))):
            stats.grid_columnconfigure(n * 2, weight=1, uniform="stat")       # 格子放偶数列，奇数列是固定宽的空隙，三格才一样宽
            if n:
                tk.Frame(stats, bg=BG, width=int(8 * k)).grid(row=0, column=n * 2 - 1)
            cell = tk.Frame(stats, bg=CARD, highlightbackground=CARD_LINE, highlightthickness=1,
                            padx=int(12 * k), pady=int(8 * k))
            cell.grid(row=0, column=n * 2, sticky="nsew")
            tk.Label(cell, text=label, bg=CARD, fg=DIM, font=(FONT, 9), anchor="w").pack(fill="x")
            tk.Label(cell, text=value, bg=CARD, fg=WHITE, font=(plat.FONT_LATIN, 15, "bold"), anchor="w").pack(fill="x")
            tk.Label(cell, text=sub, bg=CARD, fg=GOLD if n == 2 and acc.get("trial_left") else DIM, font=(FONT, 9),
                     anchor="w").pack(fill="x")

        # 怎么扣的
        rules = report.get("spend", {}).get("rules") or {}
        price = rules.get("line_price") or 0
        per5 = int(round(5 / price, -2)) if price else 0
        tk.Label(body, text="怎么扣费", bg=BG, fg=WHITE, font=(FONT, 10, "bold"), anchor="w").pack(fill="x", pady=(int(14 * k), int(4 * k)))
        lines = ["文字聊天：一条消息 5 个词以内算 1 条，更长的按长度多算。",
                 "计算词数时，中文、日文、韩文每个字算一个词，其他语言按空格分词。",
                 "语音字幕：需要翻译的每句话算 %s 条，不论长短；不需要翻译的不算。" % ("%g" % rules.get("voice_lines", 1)),
                 "和你语言相同的文字消息不翻译，不扣额度；语气词和杂音也不扣。",
                 "先用免费试用的条数，用完再从余额扣。"]
        if per5:
            lines.append("每条约 %s%.4f，%s5 约可用 %s 条。" % (cur, price, cur, format(per5, ",")))
        for t in lines:
            row = tk.Frame(body, bg=BG)
            row.pack(fill="x")
            tk.Label(row, text="•", bg=BG, fg=GOLD, font=(FONT, 9), anchor="n").pack(side="left", anchor="n", padx=(0, int(6 * k)))
            text_ = tk.Label(row, text=t, bg=BG, fg=TEXT, font=(FONT, 9), anchor="w", justify="left",
                             wraplength=width - int(20 * k))
            text_.pack(side="left", fill="x", expand=True)
            wrapped.append((text_, int(20 * k)))

        # 最近每天
        history = (spend.get("history") or [])[:self.USAGE_DAYS]
        tk.Label(body, text="最近 %d 天" % self.USAGE_DAYS, bg=BG, fg=WHITE, font=(FONT, 10, "bold"),
                 anchor="w").pack(fill="x", pady=(int(14 * k), int(4 * k)))
        table = tk.Frame(body, bg=CARD, highlightbackground=CARD_LINE, highlightthickness=1)
        table.pack(fill="x")
        heads = ("日期", "文字聊天", "语音字幕", "花费")
        for c, h in enumerate(heads):
            table.grid_columnconfigure(c, weight=1 if c else 0, uniform=None if c == 0 else "col")
            tk.Label(table, text=h, bg=CARD, fg=DIM, font=(FONT, 9), anchor="w" if c == 0 else "e",
                     padx=int(12 * k), pady=int(6 * k)).grid(row=0, column=c, sticky="ew")
        tk.Frame(table, bg=CARD_LINE, height=1).grid(row=1, column=0, columnspan=4, sticky="ew")
        mixed = False
        if not history:
            tk.Label(table, text="还没有用量记录", bg=CARD, fg=DIM, font=(FONT, 9), padx=int(12 * k),
                     pady=int(10 * k), anchor="w").grid(row=2, column=0, columnspan=4, sticky="ew")
        for r, d in enumerate(history):
            date = d.get("date", "")
            chat = "%s 条" % format(d.get("chat_lines", 0), ",g")
            if d.get("voice"):
                voice = ("%s 句 · %s 条" % (format(d["voice"], ","), format(d.get("voice_lines", 0), ",g")))                     if d.get("voice_split") else "%s 句 *" % format(d["voice"], ",")
                mixed = mixed or not d.get("voice_split")
            else:
                voice = "—"
            spent = d.get("spent") or 0
            cells = (date[5:].replace("-", "/") if len(date) == 10 else date, chat, voice,
                     ("< %s0.01" % cur) if 0 < spent < 0.005 else money(spent))
            bg = CARD if r % 2 else "#2a1b12"
            for c, v in enumerate(cells):
                tk.Label(table, text=v, bg=bg, fg=TEXT if c else DIM, font=(FONT, 9), anchor="w" if c == 0 else "e",
                         padx=int(12 * k), pady=int(4 * k)).grid(row=r + 2, column=c, sticky="ew")
        notes = ["日期按世界标准时间（UTC）划分，花费四舍五入到美分。"]
        if mixed:
            notes.insert(0, "* 标星号的日子，语音和文字还是合在一起计数的：这里只列出语音句数，扣的条数都算在「文字聊天」里。")
        for t in notes:
            note_ = tk.Label(body, text=t, bg=BG, fg=DIM, font=(FONT, 8), anchor="w", justify="left", wraplength=width)
            note_.pack(fill="x", pady=(int(6 * k), 0))
            wrapped.append((note_, 0))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(int(12 * k), 0))
        WowButton(row, "关闭", win.destroy, width=8).pack(side="right")
        body.update_idletasks()
        full = max(width, stats.winfo_reqwidth(), table.winfo_reqwidth())   # 数字格、表格（长语言）可能比预设宽
        for label, inset in wrapped:
            label.configure(wraplength=full - inset)
        self.center(win)

    # --- 对话框：找回余额、自带模型 ---
    # --- 反馈 ---
    def diagnostics(self):
        """反馈时附带的诊断信息：版本、游戏和插件状态、各频道收到几条。没有聊天内容、没有角色名。"""
        flavor = self.flavor.get()
        installed = (toc_version(os.path.join(addon_dir(self.game_dir, flavor), ADDON + ".toc"))
                     if self.game_dir and flavor else None)
        d = {"app": APP_VERSION, "os": ("%s %s" % (platform.system(), platform.version()))[:40],
             "game_dir_found": bool(self.game_dir), "flavor": flavor[:20], "addon_installed": installed or "",
             "addon_bundled": toc_version(resource("addon", ADDON, ADDON + ".toc")) or "",
             "overlay_running": self.running(), "service_ok": bool(self.service_ok), "own_model": bool(self.relay.own),
             "has_balance": bool((self.relay.balance or 0) > 0), "trial_left": int(self.relay.trial_left or 0),
             "trial_claimed": bool(self.relay.trial_claimed), "scale": round(self.k, 2),
             "my_lang": app.chat_langs(self.cfg)[0], "out_lang": app.chat_langs(self.cfg)[1],
             "onboarded": bool(self.settings.get("onboarded")), "stuck": getattr(self, "setup_why", "") or ""}
        st = self.read_status()
        if st:
            d.update(game_window=bool(st.get("win")), addon_signal=bool(st.get("addon")),
                     addon_version=str(st.get("addon_ver", ""))[:12], chats_seen=int(st.get("chat", 0)),
                     translated=int(st.get("tr", 0)), errors=int(st.get("err", 0)), secret=int(st.get("secret", 0)),
                     docked=bool(st.get("docked")), dock_shown=bool(st.get("dock_shown")),
                     minutes_running=int((time.time() - st.get("started", time.time())) / 60),
                     minutes_since_chat=int((time.time() - st["last_chat"]) / 60) if st.get("last_chat") else -1,
                     by_channel=st.get("chan") or {}, by_error=st.get("errs") or {})
        return d

    def diag_preview_text(self):
        """勾了「附带排障信息」会发送的全部内容，原样给用户看。"""
        now = json.dumps(self.diagnostics(), ensure_ascii=False, indent=1)
        log = diaglog.as_text(diaglog.tail(DIAG_UPLOAD_BYTES))
        return "%s\n%s\n\n%s\n%s" % (i18n.t("一、此刻的状态"), now, i18n.t("二、最近的连接过程（时间、事件、数字）"),
                                     log or i18n.t("（还没有记录）"))

    def show_diag_preview(self, parent):
        win = tk.Toplevel(parent)
        win.withdraw()
        win.title("会发送的排障信息")
        win.configure(bg=BG, padx=int(16 * self.k), pady=int(14 * self.k))
        win.resizable(False, False)
        win.transient(parent)
        try:
            plat.set_icon(win, resource("assets", icon_name()))
        except tk.TclError:
            pass
        tk.Label(win, text="下面是勾选后会随反馈一起发送的全部内容。里面没有聊天内容、角色名、兑换码和密钥。", bg=BG, fg=TEXT,
                 font=(FONT, 9), anchor="w", justify="left", wraplength=int(520 * self.k)).pack(fill="x")
        box = tk.Frame(win, bg=EDGE, padx=1, pady=1)
        box.pack(fill="both", expand=True, pady=(int(8 * self.k), 0))
        # 深色界面里系统自带的滚动条是白的，很突兀：不放滚动条，用鼠标滚轮翻；下面一行写明有多少行
        view = tk.Text(box, bg=FIELD, fg=TEXT, relief="flat", font=(plat.FONT_MONO, 9), width=96, height=24, wrap="char",
                       padx=int(8 * self.k), pady=int(6 * self.k))
        view.pack(fill="both", expand=True, padx=1, pady=1)
        content = self.diag_preview_text()
        view.insert("1.0", content, (i18n.RAW_TAG,))            # 原样显示，不过界面文字转换
        view.configure(state="disabled")
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", pady=(int(10 * self.k), 0))
        note_ = tk.Label(row, text="共 %d 行，用鼠标滚轮往下翻" % len(content.splitlines()), bg=BG, fg=DIM, font=(FONT, 9), anchor="w")
        note_.pack(side="left")

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            note_.configure(text="已复制", fg=GOOD)
        WowButton(row, "关闭", win.destroy, width=7).pack(side="right")
        WowButton(row, "复制", copy, width=7).pack(side="right", padx=(0, int(8 * self.k)))
        self.center(win)
        self.show_window(win)
        return win

    def open_feedback(self):
        """反馈窗口：两页。「我的反馈」：每条反馈（工单）一行，点开看这一条的对话、单独回复；「提新问题」：新开一条。"""
        win, body = self.dialog("反馈问题")
        k, wrap = self.k, int(380 * self.k)
        st = {"tickets": [], "sel": None, "page": None}

        # --- 两个标签 ---
        tabs = tk.Frame(body, bg=BG)
        tabs.pack(fill="x")
        tk.Frame(body, bg=LINE_SOFT, height=1).pack(fill="x")
        tab_widgets = {}
        for key, label in (("list", "我的反馈"), ("new", "提新问题")):
            cell = tk.Frame(tabs, bg=BG)
            cell.pack(side="left", padx=(0, int(18 * k)))
            lab = tk.Label(cell, text=label, bg=BG, fg=DIM, font=(FONT, 11, "bold"), cursor="hand2")
            lab.pack(pady=(int(4 * k), int(4 * k)))
            bar = tk.Frame(cell, bg=BG, height=max(2, int(2 * k)))
            bar.pack(fill="x")
            lab.bind("<ButtonRelease-1>", lambda e, key=key: show(key))
            tab_widgets[key] = (lab, bar)
        pages = {"list": tk.Frame(body, bg=BG), "new": tk.Frame(body, bg=BG)}

        def fit_text(*labels):                        # 说明文字按实际宽度换行，行尾不留孤零零的一两个字
            def refit(e):
                want = max(50, e.width - 4)
                if abs(int(e.widget.cget("wraplength") or 0) - want) > 8:      # 只在宽度真变了时改，免得来回触发
                    e.widget.configure(wraplength=want)
            for lab in labels:
                lab.bind("<Configure>", refit)

        def show(key):
            if st["page"] == key:
                return
            if not st.get("width"):                   # 两页一样宽：切换时窗口不跳
                win.update_idletasks()
                st["width"] = max(p.winfo_reqwidth() for p in pages.values())
                for p in pages.values():
                    tk.Frame(p, bg=BG, width=st["width"], height=0).pack(side="bottom")
            st["page"] = key
            for name, page in pages.items():
                page.pack_forget()
                lab, bar = tab_widgets[name]
                lab.configure(fg=WHITE if name == key else DIM)
                bar.configure(bg=GOLD if name == key else BG)
            pages[key].pack(fill="both", expand=True, pady=(int(10 * k), 0))
            win.update_idletasks()
            win.geometry("")
            if key == "new":
                text.focus_set()

        # --- 「我的反馈」：列表 + 选中那条的对话 + 回复 ---
        lp = pages["list"]
        list_note = tk.Label(lp, text="正在读取…", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left",
                             wraplength=wrap)
        list_note.pack(fill="x")
        frame = tk.Frame(lp, bg=EDGE, padx=1, pady=1)
        frame.pack(fill="x", pady=(int(4 * k), 0))
        rows = tk.Listbox(frame, bg=FIELD, fg=TEXT, selectbackground=CARD_LINE, selectforeground=WHITE,
                          highlightthickness=0, relief="flat", activestyle="none", font=(FONT, 10), height=5,
                          exportselection=False)
        rows.pack(side="left", fill="both", expand=True, padx=1, pady=1)
        bar = tk.Scrollbar(frame, orient="vertical", command=rows.yview)
        rows.configure(yscrollcommand=bar.set)
        convo_head = tk.Label(lp, text="对话", bg=BG, fg=DIM, font=(FONT, 9), anchor="w")
        convo_head.pack(fill="x", pady=(int(8 * k), 2))
        # 列表区几块的原始排法（第一次提反馈前整块收起，发出第一条后按这个顺序和间距放回去）
        list_parts = (lambda: (frame, dict(pady=(int(4 * k), 0))), lambda: (convo_head, dict(pady=(int(8 * k), 2))),
                      lambda: (lf, {}), lambda: (reply_row, dict(pady=(int(6 * k), 0))))
        lf = tk.Frame(lp, bg=EDGE, padx=1, pady=1)
        lf.pack(fill="x")
        log = tk.Text(lf, bg=FIELD, fg=TEXT, relief="flat", font=(FONT, 9), width=46, height=9, wrap="word",
                      padx=6, pady=4, cursor="arrow")
        log.pack(fill="x", padx=1, pady=1)
        log.tag_configure("head", foreground=DIM, font=(FONT, 8))
        log.tag_configure("user", foreground=TEXT)
        log.tag_configure("staff", foreground=GOLD)
        log.tag_configure("dim", foreground=DIM)
        log.configure(state="disabled")
        reply_row = tk.Frame(lp, bg=BG)
        reply_row.pack(fill="x", pady=(int(6 * k), 0))
        reply_box = tk.Frame(reply_row, bg=EDGE, padx=1, pady=1)
        reply_box.pack(side="left", fill="x", expand=True, padx=(0, 8))
        entry = tk.Entry(reply_box, bg=FIELD, fg=TEXT, insertbackground=GOLD, relief="flat", font=(FONT, 10))
        entry.pack(fill="x", ipady=4, padx=1)
        list_msg = tk.Label(lp, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        list_msg.pack(fill="x", pady=(int(4 * k), 0))
        kinds = dict(FEEDBACK_KINDS)

        def status_of(t):
            if t.get("unread"):
                return "● 新回复", BAD
            if t["status"] == "closed":
                return "已解决", DIM
            if t["msgs"][-1]["who"] == "staff":
                return "已回复", GOOD
            return "等回复", TEXT

        def row_text(t):
            label, _ = status_of(t)
            when = time.strftime("%m-%d", time.localtime(t["created"]))
            first = " ".join(t["msgs"][0]["text"].split())
            first = first[:14] + "…" if len(first) > 15 else first
            # 状态和类型是程序的字（繁体模式换台湾说法）；用户自己写的话只转字形，不换词
            return "%s · %s" % (i18n.t("%s · %s · %s" % (label, when, kinds.get(t["kind"], "其他").split(" / ")[0])),
                                i18n.glyph(first))

        def fill_rows():
            rows.delete(0, "end")
            for i, t in enumerate(st["tickets"]):
                rows.insert("end", " " + row_text(t))
                rows.itemconfigure(i, fg=status_of(t)[1])
            if len(st["tickets"]) > 5:
                bar.pack(side="right", fill="y")
            else:
                bar.pack_forget()

        def render(t):
            log.configure(state="normal")
            log.delete("1.0", "end")
            log.insert("end", "#%s · %s\n" % (t["id"], i18n.t(kinds.get(t["kind"], "其他"))), "head")
            for m in t["msgs"]:
                staff = m["who"] == "staff"
                when = time.strftime("%m-%d %H:%M", time.localtime(m["at"]))
                log.insert("end", "%s  %s\n" % ("客服" if staff else "我", when), "head")
                if staff:                            # 客服的回复：繁体模式和程序的字一样转
                    log.insert("end", m["text"].strip() + "\n\n", "staff")
                else:                                # 用户自己写的：只转字形，原话不换词
                    log.insert("end", i18n.glyph(m["text"].strip()) + "\n\n", ("user", i18n.RAW_TAG))
            if t["status"] == "closed":
                log.insert("end", "这条已解决。还有问题可以接着回复，会重新打开。\n", "dim")
            elif t["msgs"][-1]["who"] == "user":
                log.insert("end", "我们会在 48 小时内回复这一条。\n", "dim")
            log.configure(state="disabled")
            log.see("end")

        def select(index):
            if not (0 <= index < len(st["tickets"])):
                return
            t = st["tickets"][index]
            st["sel"] = t["id"]
            rows.selection_clear(0, "end")
            rows.selection_set(index)
            rows.see(index)
            render(t)
            entry.delete(0, "end")
            list_msg.configure(text="")
            if t.get("unread"):                      # 看了这一条才算这一条已读
                t["unread"] = 0
                tid = t["id"]
                threading.Thread(target=lambda: self.relay.ticket_seen(tid), daemon=True).start()
                self.relay.tickets_unread = sum(int(x.get("unread") or 0) for x in st["tickets"])
                self.show_ticket_badge()
                rows.delete(index)
                rows.insert(index, " " + row_text(t))
                rows.itemconfigure(index, fg=status_of(t)[1])
                rows.selection_set(index)

        rows.bind("<<ListboxSelect>>", lambda e: rows.curselection() and select(rows.curselection()[0]))

        def reply():
            text_ = entry.get().strip()
            if not text_ or not st["sel"]:
                return
            tid = st["sel"]
            reply_button.set(enabled=False)
            list_msg.configure(text="正在发送…", fg=DIM)
            self.background("ticket_replied", lambda: self.relay.ticket_reply(tid, text_) + (win, apply_ticket))

        reply_button = WowButton(reply_row, "回复这一条", reply, width=8)
        reply_button.pack(side="right")
        entry.bind("<Return>", lambda e: reply())

        def apply_ticket(ticket, err):
            reply_button.set(enabled=True)
            if not ticket:
                list_msg.configure(text="没发出去：%s" % err, fg=BAD)
                return
            for i, t in enumerate(st["tickets"]):
                if t["id"] == ticket["id"]:
                    st["tickets"][i] = dict(ticket, unread=0)
            fill_rows()
            select(next(i for i, t in enumerate(st["tickets"]) if t["id"] == ticket["id"]))
            list_msg.configure(text="已发送，我们会在 48 小时内回复这一条。", fg=GOOD)

        def loaded(data, err, select_id=None):
            if not win.winfo_exists():
                return
            if data is None:
                list_note.configure(text="读取不到之前的反馈：%s" % err, fg=BAD)
                return
            st["tickets"] = data.get("tickets") or []
            n, unread = len(st["tickets"]), sum(int(t.get("unread") or 0) for t in st["tickets"])
            tab_widgets["list"][0].configure(text="我的反馈（%d）" % n if n else "我的反馈")
            if not n:
                list_note.configure(text="还没有提过反馈。有问题点上面的「提新问题」。", fg=DIM)
                for part in list_parts:
                    part()[0].pack_forget()
                if st["page"] is None:
                    show("new")
                return
            list_note.configure(text="点一条看对话，在下面单独回复这一条。有新回复的排在前面。", fg=DIM)
            st["tickets"].sort(key=lambda t: (0 if t.get("unread") else 1, -t["updated"]))
            fill_rows()
            ids = [t["id"] for t in st["tickets"]]
            select(ids.index(select_id) if select_id in ids else 0)
            if st["page"] is None or select_id:
                show("list")

        # --- 「提新问题」：原来的表单（不要邮箱）---
        np_ = pages["new"]
        intro = tk.Label(np_, text="说说遇到的问题或想要的功能。一个问题提一条，方便分别回复。", bg=BG, fg=DIM,
                         font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        intro.pack(fill="x")
        tk.Label(np_, text="问题类型", bg=BG, fg=TEXT, font=(FONT, 9), anchor="w").pack(fill="x", pady=(8, 2))
        kind = tk.StringVar(value=i18n.t(FEEDBACK_KINDS[0][1]))
        menu = tk.OptionMenu(np_, kind, *[i18n.t(label) for _, label in FEEDBACK_KINDS])
        menu.configure(bg=SEC, fg=TEXT, activebackground=SEC_HOVER, activeforeground=WHITE, relief="flat",
                       highlightthickness=1, highlightbackground=EDGE, font=(FONT, 9), anchor="w")
        menu["menu"].configure(bg=SEC, fg=TEXT, activebackground=BTN, activeforeground=WHITE, font=(FONT, 9))
        menu.pack(fill="x")
        tk.Label(np_, text="具体情况（什么时候、在做什么、看到了什么）", bg=BG, fg=TEXT, font=(FONT, 9),
                 anchor="w").pack(fill="x", pady=(8, 2))
        box = tk.Frame(np_, bg=EDGE, padx=1, pady=1)
        box.pack(fill="x")
        text = tk.Text(box, bg=FIELD, fg=TEXT, insertbackground=GOLD, relief="flat", font=(FONT, 10),
                       width=46, height=7, wrap="word")
        text.pack(fill="x", padx=1, pady=1)
        with_diag = tk.BooleanVar(value=True)
        tk.Checkbutton(np_, text="附带排障信息（可选）：版本、系统、游戏和插件的连接过程、出错的位置。不会上传聊天内容、角色名和兑换码。",
                       variable=with_diag, bg=BG, fg=TEXT, selectcolor=FIELD, activebackground=BG,
                       activeforeground=GOLD, font=(FONT, 9), anchor="w", wraplength=wrap,
                       justify="left").pack(fill="x", pady=(8, 0))
        peek = tk.Label(np_, text="查看会发送的内容 ›", bg=BG, fg=GOLD, font=(FONT, 9), cursor="hand2", anchor="w")
        peek.pack(fill="x", padx=(int(22 * self.k), 0))
        peek.bind("<ButtonRelease-1>", lambda e: self.show_diag_preview(win))
        promise = tk.Label(np_, text="我们会在 48 小时内在「我的反馈」里回复你。有回复时，启动器的「反馈问题」会变红，游戏里的翻译页也会提示。",
                           bg=BG, fg=GOLD, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        promise.pack(fill="x", pady=(8, 0))
        msg = tk.Label(np_, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        msg.pack(fill="x", pady=(6, 0))
        fit_text(intro, promise, list_note, list_msg, msg)
        row = tk.Frame(np_, bg=BG)
        row.pack(fill="x", pady=(10, 0))

        def send():
            content = text.get("1.0", "end").strip()
            if len(content) < 2:
                msg.configure(text="请写一下遇到了什么问题。", fg=BAD)
                return
            code = next((c for c, label in FEEDBACK_KINDS if i18n.t(label) == kind.get()), "other")
            payload = {"kind": code, "text": content[:2000], "version": APP_VERSION}
            if with_diag.get():
                payload["diag"] = self.diagnostics()
                payload["log"] = diaglog.tail(DIAG_UPLOAD_BYTES)
            send_button.set(enabled=False)
            msg.configure(text="正在发送…", fg=DIM)
            self.background("feedback_sent", lambda: self.relay.feedback(payload) + (win, sent))

        def sent(fid, err):
            send_button.set(enabled=True)
            if not fid:
                msg.configure(text="没发出去：%s。可以把排障信息复制下来，用下面的网页反馈发给我们。" % err, fg=BAD)
                if not fail_row.winfo_manager():
                    fail_row.pack(fill="x", pady=(6, 0), before=row)
                return
            text.delete("1.0", "end")
            msg.configure(text="")
            fail_row.pack_forget()                            # 之前没发出去时露出来的那一行：这次发出去了就收起
            if not frame.winfo_manager():                     # 第一条反馈：列表区原来是收起的，按原来的顺序和间距放回去
                for part in list_parts:
                    w, opts = part()
                    w.pack(fill="x", before=list_msg, **opts)
            list_msg.configure(text="已收到，编号 %s。我们会在 48 小时内回复这一条。" % fid, fg=GOOD)
            self.background("tickets_loaded", lambda: self.relay.tickets() + (win, lambda d, e: loaded(d, e, fid)))

        fail_row = tk.Frame(np_, bg=BG)                    # 发不出去时才显示：程序连不上服务器，浏览器多半还能打开官网

        def copy_diag():
            self.root.clipboard_clear()
            self.root.clipboard_append(self.diag_preview_text())
            msg.configure(text="排障信息已复制，可以粘贴到网页反馈里。", fg=GOOD)
        WowButton(fail_row, "打开网页反馈", lambda: self.open_site("/feedback"), width=14).pack(side="right")
        WowButton(fail_row, "复制排障信息", copy_diag, width=14).pack(side="right", padx=(0, 8))
        send_button = WowButton(row, "发送", send, width=7, primary=True)
        send_button.pack(side="right")
        WowButton(row, "关闭", win.destroy, width=7).pack(side="right", padx=(0, 8))
        tk.Label(row, text="网页版：runelingo.com/feedback", bg=BG, fg=DIM, font=(FONT, 8),
                 anchor="w").pack(side="left")

        # 有新回复：先停在「我的反馈」；不然先停在「提新问题」，读到以前的反馈后标签上写条数
        show("list" if getattr(self.relay, "tickets_unread", 0) else "new")
        self.center(win)
        self.feedback_win = win
        self.background("tickets_loaded", lambda: self.relay.tickets() + (win, loaded))
        return win, text, None, msg

    def show_ticket_badge(self):
        link = getattr(self, "feedback_link", None)
        if link is None:
            return
        n = int(getattr(self.relay, "tickets_unread", 0) or 0)
        link.set_alert(n > 0, "反馈问题 ●%d" % n if n else "反馈问题")

    def on_tickets_loaded(self, data, err, win, callback):
        if win.winfo_exists():
            callback(data, err)

    def on_ticket_replied(self, ticket, err, win, callback):
        if win.winfo_exists():
            callback(ticket, err)

    def on_feedback_sent(self, fid, err, win, callback):
        if win.winfo_exists():
            callback(fid, err)

    def dialog(self, title):
        k = self.k
        win = tk.Toplevel(self.root)
        win.title(title)
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        dark_titlebar(win)
        try:
            plat.set_icon(win, resource("assets", icon_name()))
        except tk.TclError:
            pass
        body = tk.Frame(win, bg=BG, padx=int(18 * k), pady=int(14 * k))
        body.pack(fill="both", expand=True)
        tk.Label(body, text=title, bg=BG, fg=WHITE, font=(FONT, 14, "bold"), anchor="w").pack(fill="x", pady=(0, 6))
        return win, body

    def field(self, parent, label, value="", show=None):
        tk.Label(parent, text=label, bg=BG, fg=TEXT, font=(FONT, 9), anchor="w").pack(fill="x", pady=(8, 2))
        box = tk.Frame(parent, bg=EDGE, padx=1, pady=1)
        box.pack(fill="x")
        e = tk.Entry(box, bg=FIELD, fg=TEXT, insertbackground=GOLD, relief="flat", font=(plat.FONT_MONO, 10),
                     width=46, show=show or "")
        e.pack(fill="x", ipady=4, padx=1)
        e.insert(0, value)
        return e

    def center(self, win):
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - win.winfo_reqheight()) // 3)
        win.geometry("+%d+%d" % (max(0, x), max(0, y)))
        win.grab_set()

    def sync_cfg(self):
        """保存配置之前先调：把盘上由翻译窗口负责的键（OVERLAY_CFG_KEYS）同步进 self.cfg。
        启动器和翻译窗口各拿着一份启动时读的配置、各自整份写回。不同步的话，用户在游戏里换过设备编号、
        挪过窗口之后，启动器这边一保存（比如改自带模型）就会用旧值把它们盖回去。
        只能原地改 self.cfg（self.relay 拿的是同一个 dict）。读不了就跳过，按手上这份存。"""
        try:
            with open(app.CONFIG_PATH, encoding="utf-8") as f:
                disk = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(disk, dict):
            return
        old_device = self.cfg.get("device_id")
        for name in OVERLAY_CFG_KEYS:
            if name in disk and not (name == "device_id" and not disk[name]):    # 盘上的编号是空的就不拿它盖掉手上的
                self.cfg[name] = disk[name]
        if self.cfg.get("device_id") != old_device:      # 编号在游戏里换过：余额是另一个账户的了，重新查
            self.relay.balance, self.relay.no_balance = None, False
            if self.device_label is not None:
                self.device_label.configure(text=self.device_text())

    def restart_overlay(self):
        """改了设备编号或翻译来源：翻译进程正在跑就重启一下，让它读到新配置。"""
        if self.running():
            self.stop()
            self.root.after(500, self.start)

    def open_recover(self):
        """换电脑转移余额（2.2.11 起）：原来的设备编号 + 它最近一次兑换的兑换码，服务器核对后把余额转到这台，
        原来的编号清零。以前是直接换成旧编号，旧电脑还能接着花同一份余额，没法停用（Sen 2026-12-12 定改成转移）。"""
        self.sync_cfg()
        win, body = self.dialog("找回余额")
        wrap = int(460 * self.k)
        tk.Label(body, text="换了电脑或重装系统后，可以把原来那台电脑的余额转到这台。需要填写原来的设备编号，"
                            "以及这个编号最近一次兑换的兑换码（付款后发到邮箱的那一个）。"
                            "转移后余额归这台电脑，原来的编号余额清零，不能再使用。",
                 bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap).pack(fill="x")
        tk.Label(body, text="这台电脑的编号：%s" % self.cfg.get("device_id", ""), bg=BG, fg=DIM, font=(plat.FONT_MONO, 9),
                 anchor="w").pack(fill="x", pady=(6, 0))
        old_e = self.field(body, "原来的设备编号（d_ 开头）")
        code_e = self.field(body, "最近一次兑换的兑换码（WOW- 开头）")
        msg = tk.Label(body, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        msg.pack(fill="x", pady=(8, 0))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(10, 0))

        def go():
            old = old_e.get().strip().lower()
            code = code_e.get().strip()
            if not DEVICE_RE.match(old):
                msg.configure(text="设备编号格式不对：应该是 d_ 开头，后面 32 位数字和 a-f 字母。", fg=BAD)
                return
            if old == self.cfg.get("device_id"):
                msg.configure(text="这就是这台电脑现在的编号，不用转移。", fg=DIM)
                return
            if not code:
                msg.configure(text="请填写兑换码。", fg=BAD)
                return
            msg.configure(text="正在转移…", fg=DIM)
            button.set(enabled=False)
            threading.Thread(target=lambda: self.events.put(("transferred",) + self.relay.transfer(old, code)
                                                            + (msg, button)), daemon=True).start()

        button = WowButton(row, "转移余额", go, width=10, primary=True)
        button.pack(side="right")
        code_e.bind("<Return>", lambda e: go())
        self.center(win)
        old_e.focus_set()

    def on_transferred(self, result, err, msg, button):
        if not msg.winfo_exists():
            return
        button.set(enabled=True)
        if result is None:
            msg.configure(text="没有转移：%s" % i18n.tr(err or "连不上翻译服务"), fg=BAD)
            return
        cur = result.get("currency", "US$")
        if result.get("already"):
            text = "原来那个编号的余额已经转到这台电脑了。现在的余额是 %s%.2f。" % (cur, max(result.get("balance", 0), 0))
        else:
            text = "已转入 %s%.2f，这台电脑现在的余额是 %s%.2f。原来的编号已经停用。" % (
                cur, result.get("moved", 0), cur, max(result.get("balance", 0), 0))
        msg.configure(text=text, fg=GOOD)
        self.cdk_msg.configure(text=text, fg=GOOD)
        self.refresh_account_now()
        if result.get("moved"):
            self.restart_overlay()        # 翻译窗口开着、以为没余额的话，重启一下立刻接着翻（和兑换充值一样）

    def refresh_account_now(self):
        self.background("account", self.relay.account)

    def open_own_model(self):
        win, body = self.dialog("自带模型")
        wrap = int(380 * self.k)
        m = self.cfg.get("own_model") or {}
        tk.Label(body, text="用你自己的模型翻译：选一家服务商，把密钥粘进来就能用。\n"
                            "打开后翻译不经过线上服务、不占额度；密钥只存在这台电脑上，只发给你选的这家。",
                 bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=int(520 * self.k)).pack(fill="x")
        # 醒目提醒（Sen 2026-11-28）：黑话翻译是线上服务的能力，自带模型翻得准不准和我们无关
        warn = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=WARN)
        warn.pack(fill="x", pady=(8, 0))
        tk.Label(warn, text="请注意：魔兽专业词汇（黑话）的翻译，是我们自研的云端模型经过专门训练后才有的能力，仅限线上翻译服务。"
                            "自带模型没有这项能力，翻得准不准由你选的模型决定，与我们无关。",
                 bg=CARD, fg=WARN, font=(FONT, 9), anchor="w", justify="left",
                 wraplength=int(500 * self.k)).pack(fill="x", padx=int(10 * self.k), pady=int(8 * self.k))
        # 服务商预设：选了就把接口地址和模型名填好，只差密钥。都能再手改；「自己填」就是以前的三个空格。
        tk.Label(body, text="服务商", bg=BG, fg=TEXT, font=(FONT, 9), anchor="w").pack(fill="x", pady=(8, 2))
        names = [i18n.t(pv[0]) for pv in OWN_PROVIDERS]

        def same_base(preset, saved_base):
            """保存的地址是不是这家预设的（DeepSeek 以前的预设带 /v1，现在官方写法不带，两种都算）。"""
            a, b = preset.rstrip("/"), (saved_base or "").rstrip("/")
            return bool(a) and (a == b or a + "/v1" == b)

        saved = next((i18n.t(pv[0]) for pv in OWN_PROVIDERS if same_base(pv[1], m.get("base_url", ""))),
                     names[-1] if m.get("base_url") else names[0])
        provider = tk.StringVar(value=saved)
        menu = tk.OptionMenu(body, provider, *names)
        menu.configure(bg=SEC, fg=TEXT, activebackground=SEC_HOVER, activeforeground=WHITE, relief="flat",
                       highlightthickness=1, highlightbackground=EDGE, font=(FONT, 9), anchor="w")
        menu["menu"].configure(bg=SEC, fg=TEXT, activebackground=BTN, activeforeground=WHITE, font=(FONT, 9))
        menu.pack(fill="x")
        hint = tk.Label(body, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=int(520 * self.k))
        hint.pack(fill="x", pady=(4, 0))
        url = self.field(body, "接口地址", m.get("base_url", ""))
        key = self.field(body, "密钥（本机模型可以不填）", m.get("api_key", ""), show="•")
        model = self.field(body, "模型名", m.get("model", ""))

        saved_url = (m.get("base_url") or "").rstrip("/")
        saved_is_preset = any(same_base(pv[1], saved_url) for pv in OWN_PROVIDERS)
        last = {"name": saved}               # 下拉框上一次选的是哪家：重选同一家不算「换了服务商」

        def put(entry, value):
            entry.delete(0, "end")
            entry.insert(0, value)

        def pick(*_, fill=True, switched=True):
            """选了一家服务商。fill：把接口地址和模型名填成这家的；switched：是用户在下拉框里换的（不是刚打开对话框）。
            换服务商时必须清掉密钥框：不清的话，上一家的密钥会在点「测试」或「保存」后发给新选的这家。
            例外：切回的正好是已保存配置的那一家，就把已保存的地址、密钥、模型名原样填回去。"""
            pv = OWN_PROVIDERS[names.index(provider.get())]
            note = pv[3]
            if fill and pv[1]:
                put(url, pv[1])
                put(model, pv[2])
            changed, last["name"] = provider.get() != last["name"], provider.get()
            if switched and changed:
                back_to_saved = bool(saved_url) and (same_base(pv[1], saved_url) or (not pv[1] and not saved_is_preset))
                if back_to_saved:
                    put(url, m.get("base_url", ""))
                    put(key, m.get("api_key", ""))
                    put(model, m.get("model", ""))
                else:
                    if key.get().strip() and not pv[1].startswith("http://127.0.0.1"):   # 本机模型不用密钥，不提这句
                        note += "\n换了服务商，密钥要重新粘贴。"
                    key.delete(0, "end")
            hint.configure(text=i18n.t(note), fg=DIM)

        current_name = app.own_model_name(m.get("base_url"), m.get("model", ""))
        if m.get("model") and current_name != m.get("model"):
            put(model, current_name)             # 以前保存的模型名已经被服务商停用：填上现在的名字（点「保存」才写进配置）
        provider.trace_add("write", pick)
        # 打开对话框时：以前填过的一律不动（不能被默认值盖掉）；第一次打开按默认那家填好地址和模型名
        pick(fill=not m.get("base_url"), switched=False)
        if m.get("model") and current_name != m.get("model"):
            hint.configure(text=i18n.t("「%s」已经被服务商停用，已换成现在的「%s」，点「保存」生效。") % (m["model"], current_name), fg=WARN)
        on = tk.BooleanVar(value=bool(m.get("enabled")))
        tk.Checkbutton(body, text="使用自带模型（取消勾选就回到线上翻译服务）", variable=on, bg=BG, fg=TEXT,
                       selectcolor=FIELD, activebackground=BG, activeforeground=GOLD, font=(FONT, 9),
                       anchor="w").pack(fill="x", pady=(10, 0))
        msg = tk.Label(body, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=wrap)
        msg.pack(fill="x", pady=(8, 0))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(10, 0))

        def current():
            return {"enabled": bool(on.get()), "base_url": url.get().strip(), "api_key": key.get().strip(),
                    "model": model.get().strip()}

        def valid(c, need_enabled=False):
            if not c["base_url"].startswith(("http://", "https://")):
                msg.configure(text="接口地址要以 http:// 或 https:// 开头。", fg=BAD)
                return False
            if not c["model"]:
                msg.configure(text="模型名不能空。", fg=BAD)
                return False
            return True

        def test():
            c = dict(current(), enabled=True)
            if not valid(c):
                return
            msg.configure(text="测试中：翻译一句「need a tank for the dungeon, pst」…", fg=DIM)
            threading.Thread(target=lambda: self.events.put(
                ("own_tested",) + app.OwnModel({"own_model": c}).translate("need a tank for the dungeon, pst", "en2zh")
                + (msg,)), daemon=True).start()

        def save():
            c = current()
            if c["enabled"] and not valid(c):
                return
            self.sync_cfg()
            self.cfg["own_model"] = c
            app.save_config(self.cfg)
            self.relay.balance, self.relay.no_balance = None, False
            self.show_balance()
            self.refresh_account_now()
            self.restart_overlay()
            win.destroy()

        WowButton(row, "保存", save, width=7, primary=True).pack(side="right")
        WowButton(row, "测试", test, width=7).pack(side="right", padx=(0, 8))
        self.center(win)

    def copy_device(self, _):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.cfg.get("device_id", ""))
        self.device_label.configure(fg=GOOD)
        self.root.after(1200, lambda: self.device_label.configure(fg=DIM))

    def pump(self):
        """每 0.2 秒把后台线程放进队列的结果取出来处理（后台线程不能直接碰界面）。
        每一项单独接异常：一项出错只影响它自己，后面的照常处理；重新排期放在 finally 里，
        不然一次异常就会让这个循环断掉，之后所有要等后台结果的按钮都没反应。"""
        try:
            while not self.closed:
                try:
                    item = self.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.handle_event(item)
                except Exception:
                    log_error("处理事件 %r 出错" % (item[0] if item else item,))
            if not self.closed:
                service = {None: "● 连接中…", True: "● 翻译服务正常", False: "● 翻译服务连不上"}[self.service_ok]
                color = {None: DIM, True: GOOD, False: BAD}[self.service_ok]
                self.footer.configure(text=service, fg=color)
                self.show_alert()
        except Exception:
            log_error("刷新界面出错")
        finally:
            self.again(200, self.pump)

    def handle_event(self, item):
        if item[0] == "account":
            self.show_balance()
            self.show_ticket_badge()
        elif item[0] == "update_info":
            self.on_update_info(*item[1:])
        elif item[0] == "tickets_loaded":
            self.on_tickets_loaded(*item[1:])
        elif item[0] == "ticket_replied":
            self.on_ticket_replied(*item[1:])
        elif item[0] == "update_progress":
            done, total = item[1], item[2]
            pct = (" %d%%" % (done * 100 // total)) if total else ""
            self.update_label.configure(text="正在下载%s（%.1f MB）" % (pct, done / 1e6), fg=GOLD)
        elif item[0] == "update_ready":
            self.on_update_ready(item[1], item[2])
        elif item[0] == "usage_loaded":
            self.on_usage_loaded(item[1], item[2])
        elif item[0] == "transferred":
            self.on_transferred(*item[1:])
        elif item[0] == "own_tested":
            text, err, msg = item[1], item[2], item[3]
            if msg.winfo_exists():
                msg.configure(text=("能用：%s" % text) if text else ("不能用：%s" % err), fg=GOOD if text else BAD)
        elif item[0] == "promo_started":
            self.on_promo_started(item[1], item[2])
        elif item[0] == "feedback_sent":
            self.on_feedback_sent(*item[1:])
        elif item[0] == "trial_started":
            self.on_trial_started(item[1], item[2])
        elif item[0] == "service":
            self.service_ok = item[1]
            self.show_balance()
        elif item[0] == "redeemed":
            result, err = item[1], item[2]
            self.redeem_button.set(enabled=True)
            if result:
                self.cdk.delete(0, "end")
                self.restart_overlay()      # 翻译在跑的话重启一下：它记着「额度用完了」，要重新查
                self.cdk_msg.configure(text="这个兑换码之前已经兑换成功，额度在这个账户里。" if result.get("already")
                                       else "兑换成功：+%s%.2f" % (result.get("currency", "US$"), result["added"]), fg=GOOD)
                self.root.after(3000 if result.get("already") else 1500, self.redeem_win.withdraw)
            else:
                self.cdk_msg.configure(text="兑换失败：%s" % err, fg=BAD)
            self.show_balance()

    def close(self):
        self.shutdown()

    def run(self):
        self.root.mainloop()


# ---------------------------------------------------------------------------
# 只开一个启动器：开两个的话各拿一份配置互相覆盖，还会各起一个翻译进程。
# 用系统的命名互斥量当锁：进程结束（包括被 taskkill）系统会自动收回，不会留下「锁死」的残留。
# 只有启动器要这个锁；同一个 exe 带 --overlay 跑的翻译进程不经过这里。
# ---------------------------------------------------------------------------

_instance_mutex = None           # 锁的句柄。要一直留着：句柄一关，锁就没了


def show_running_launcher():
    """把已经开着的启动器窗口提到前面。找到了返回 True。"""
    titles = [WINDOW_TITLE, BRAND]                  # 非中文界面的标题只有品牌名
    try:
        titles.append(i18n.to_hant(WINDOW_TITLE))        # 那个启动器可能是繁体界面，标题也是繁体的
    except Exception:
        pass
    return plat.show_window_titled(titles)


def claim_single_instance():
    """拿「只开一个启动器」的锁。返回 True = 可以继续启动；False = 已经开着一个，并且已经把它提到前面了。

    锁被占着时不马上下结论，隔 0.25 秒再试，最多约 3 秒。原因是两种正常情况下旧进程会晚一点才消失：
    - 自动更新：安装包先 taskkill 旧启动器、等它退出，再打开新的（见 installer/setup.py 的 stop_old_version）。
      正常情况下新的起来时旧的已经没了，重试只是保险。
    - 旧启动器正在退出：窗口已经销毁但进程还没走完。
    判断「真的已经开着一个」的依据是找得到它的窗口；锁被占着却一直找不到窗口（极少见，比如那个进程卡死了），
    就照常启动：宁可偶尔多开一个，也不能让用户怎么点都打不开程序。"""
    for _ in range(12):
        got = plat.try_lock(INSTANCE_MUTEX)
        if got != "taken":                               # 占到了；或者这个系统上占不了锁：照常启动
            return True
        if show_running_launcher():
            return False
        time.sleep(0.25)
    return True


def release_single_instance():
    """主动放掉锁。只在「自己马上要退出、并且已经要开一个新的启动器接班」时用（切换简体 / 繁体）。"""
    plat.unlock(INSTANCE_MUTEX)


def selftest(out_path):
    """打包版自检（发版前对着 dist 里的 exe 跑，见 tests/frozen_selftest.py）：窗口全程透明，用真实的鼠标事件点
    底部每个文字按钮，三个对话框都得开得出来，所有按钮都得有点击绑定。结果写成 JSON 后退出。
    只在设了 WOWTR_SELFTEST 时走到这里；配置用 WOWTR_CONFIG 指到临时目录，不碰真实配置，不装插件、不联网检查更新。"""
    result = {"version": APP_VERSION, "ok": False, "checks": [], "errors": []}

    def note(ok, what):
        result["checks"].append([bool(ok), what])

    def walk(w):
        out = []
        for c in w.winfo_children():
            out.append(c)
            out += walk(c)
        return out

    def click(w):
        w.update_idletasks()
        x, y = max(1, w.winfo_width() // 2), max(1, w.winfo_height() // 2)
        for ev in ("<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>"):
            w.event_generate(ev, x=x, y=y)
        app_.root.update()

    for name in ("auto_update_addon", "write_addon_lang", "install_if_missing", "restart_overlay"):
        setattr(Launcher, name, lambda self, *a, **k: None)
    app_ = Launcher()
    app_.root.report_callback_exception = lambda *a: result["errors"].append("".join(traceback.format_exception(*a))[-600:])

    def run():
        try:
            widgets = walk(app_.root)
            links = [w for w in widgets if isinstance(w, Link)]
            buttons = [w for w in widgets if isinstance(w, WowButton)]
            note(len(links) == 5, "底部 5 个文字按钮都在")
            for w in links + buttons:
                note(bool(w.bind("<ButtonRelease-1>")), "「%s」有点击绑定" % (w.text if isinstance(w, WowButton) else w.cget("text")))
            for w in links:
                label = w.cget("text")
                if w.command == app_.change_langs:
                    continue                     # 「语言」会重新打开程序
                before = [t for t in app_.root.winfo_children() if isinstance(t, tk.Toplevel)]
                click(w)
                new = [t for t in app_.root.winfo_children() if isinstance(t, tk.Toplevel) and t not in before]
                for t in new:
                    t.attributes("-alpha", 0.0)
                acted = bool(new) or not w.enabled or w is app_.update_button     # 「检查更新」不开窗口，只改页脚
                note(acted, "真点「%s」有反应" % label)
                for t in new:
                    inner = [x for x in walk(t) if isinstance(x, WowButton)]
                    # 每个窗口至少有一个能点的按钮（2.2.11 起「找回余额」只有「转移余额」一个）
                    note(len(inner) >= 1, "「%s」窗口里有 %d 个按钮" % (label, len(inner)))
                    t.destroy()
                app_.root.update()
        except Exception:
            result["errors"].append(traceback.format_exc()[-800:])
        result["ok"] = bool(result["checks"]) and all(c[0] for c in result["checks"]) and not result["errors"]
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1)
        finally:
            app_.closed = True
            os._exit(0 if result["ok"] else 1)

    app_.root.after(2500, run)
    app_.run()


def ask_languages():
    """第一次打开（或者用户点了「更改」）：问两件事——你的语言、服务器的语言。返回 False = 第一次就把窗口关了，不往下走。"""
    cfg = app.load_config()
    chosen = app.langs_chosen(cfg)
    if chosen and not cfg.get("langs_ask"):
        return True
    import firstrun
    i18n.set_mode(cfg.get("lang", "auto"))
    mine, server = app.chat_langs(cfg)
    if not chosen:                                  # 安装时用的语言（从哪种语言的网页下载的）优先于 Windows 语言
        try:
            with open(os.path.join(os.path.dirname(sys.executable), "install_lang.txt"), encoding="utf-8") as f:
                named = f.read().strip()
            if app.FROZEN and named == "hant":
                mine = "zh"
                i18n.set_mode("hant")
            elif app.FROZEN and named in app.LANG_CODES:
                mine = named
        except OSError:
            pass
    result = firstrun.FirstRun(mine, i18n.mode() if mine == "zh" else None, server if chosen else None,
                               icon=resource("assets", "icon.ico")).run()
    cfg = app.load_config()
    cfg.pop("langs_ask", None)
    if result:
        cfg["my_lang"], variant, cfg["out_lang"] = result
        if variant:
            cfg["lang"] = variant
        elif cfg["my_lang"] != "zh":
            cfg["lang"] = "hans"
    app.save_config(cfg)
    return bool(result) or chosen


def install_lang():
    """安装时用的语言（安装包文件名里的，比如从俄语页下载的就是 ru）。没有就返回 None。"""
    try:
        with open(os.path.join(os.path.dirname(sys.executable), "install_lang.txt"), encoding="utf-8") as f:
            named = f.read().strip()
        return named if named == "hant" or named in app.LANG_CODES else None
    except OSError:
        return None


def resolve_update_pending():
    """上次「立即更新」记下的待确认信息：现在跑的正是那一版，才把「是不是测试版」写进 beta_installed。"""
    settings = load_settings()
    pending = settings.pop("update_pending", None)
    if pending is None:
        return
    if isinstance(pending, dict) and str(pending.get("version")) == APP_VERSION:
        if pending.get("beta"):
            settings["beta_installed"] = APP_VERSION
        else:
            settings.pop("beta_installed", None)
    elif isinstance(pending, dict) and pending.get("version") and version_key(APP_VERSION) < version_key(str(pending["version"])):
        settings["update_failed"] = str(pending["version"])     # 点过更新、打开的还是旧版：主窗口会说一声（tell_update_failed）
    save_settings(settings)


def installer_lang():
    """传给安装包 --lang 的语言代码：和启动器现在的界面语言一致。"""
    if i18n.ui() != "zh":
        return i18n.ui()
    return "hant" if i18n.mode() == "hant" else "zh"


def first_update():
    """出任何错都照常打开当前版本，不能让首次更新把程序卡死。"""
    try:
        return _first_update()
    except Exception:
        log_error("首次更新出错")
        return False


def _first_update():
    """官网和蓝奏云上放的是长期不换的「稳定版」安装包（没签名的程序，换一次文件 SmartScreen 信誉就清零）。
    所以刚装好、第一次打开时先自动更新到最新版，不用用户点按钮：下载完交给新安装包静默安装，
    它装好后弹「已安装最新版」，用户点确定再把程序打开。
    返回 True = 已经交给新安装包，本进程要退出；False = 不用更新或没更新成，照常往下走。"""
    settings = load_settings()
    if not settings.get("fresh_install"):
        return False
    settings.pop("fresh_install", None)
    save_settings(settings)                  # 先清掉标记：没网或下载失败时，下次打开不会再卡在这一步
    if not app.FROZEN or plat.MAC:           # macOS 没有安装包这一步：下载到的就是签过名的最新版
        return False
    cfg = app.load_config()
    named = install_lang()
    chosen = app.langs_chosen(cfg)
    if chosen:
        i18n.set_mode(cfg.get("lang", "auto"))
        i18n.set_ui(app.chat_langs(cfg)[0])
    elif named == "hant":
        i18n.set_mode("hant")
    elif named and named != "zh":
        i18n.set_mode("hans")
        i18n.set_ui(named)
    i18n.install_tk_hook()
    root = tk.Tk()
    root.title(BRAND)
    root.configure(bg=BG)
    root.resizable(False, False)
    try:
        plat.set_icon(root, resource("assets", "icon.ico"))
    except tk.TclError:
        pass
    k = _scale_of(root)
    body = tk.Frame(root, bg=BG, padx=int(24 * k), pady=int(20 * k))
    body.pack()
    width = int(340 * k)
    tk.Label(body, text=BRAND, bg=BG, fg=WHITE, font=(plat.FONT_LATIN, 15, "bold"), anchor="w").pack(fill="x")
    tk.Label(body, text="第一次打开时先更新到最新版，通常不到一分钟，完成后会自动重新打开。", bg=BG, fg=DIM,
             font=(FONT, 9), anchor="w", justify="left", wraplength=width).pack(fill="x", pady=(int(4 * k), 0))
    status = tk.Label(body, text="正在检查最新版本…", bg=BG, fg=TEXT, font=(FONT, 10), anchor="w", justify="left",
                      wraplength=width)
    status.pack(fill="x", pady=(int(14 * k), int(6 * k)))
    note = tk.Label(body, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=width)
    bar_h = max(4, int(6 * k))
    bar = tk.Canvas(body, width=width, height=bar_h, bg=CARD_LINE, highlightthickness=0, bd=0)
    bar.pack(pady=(0, int(4 * k)))
    fill = bar.create_rectangle(0, 0, 0, bar_h, fill=GOLD, width=0)
    bar_state = {"pct": None, "pos": 0}          # pct 为 None 时还不知道进度：一小段来回移动

    def animate():
        if state["closed"]:
            return
        if bar_state["pct"] is None:
            seg = width // 4
            bar_state["pos"] = (bar_state["pos"] + max(2, width // 60)) % (width + seg)
            x = bar_state["pos"] - seg
            bar.coords(fill, max(0, x), 0, min(width, x + seg), bar_h)
        else:
            bar.coords(fill, 0, 0, width * bar_state["pct"] // 100, bar_h)
        root.after(30, animate)
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    root.geometry("+%d+%d" % ((root.winfo_screenwidth() - w) // 2, (root.winfo_screenheight() - h) // 3))
    events = queue.Queue()
    state = {"handed_off": False, "closed": False}

    def work():
        path, ver = None, None
        try:                                  # 出任何错都要发 done，否则窗口关不掉
            info, err = fetch_latest()
            if not err and version_key(info["version"]) > version_key(APP_VERSION):
                ver = info["version"]
                events.put(("found", ver))
                path, err = download_update(info, lambda done, total: events.put(("progress", ver, done, total)))
        except Exception:
            log_error("首次更新：检查或下载出错")
        events.put(("done", path, ver))

    started = time.time()

    def give_up():
        """用户关窗口，或者网太慢超过时限：这次先用当前版本，主界面的「检查更新」会接着提示新版本。
        下载线程是 daemon，留在后台也不碍事。"""
        if not state["closed"]:
            state["closed"] = True
            root.destroy()

    def poll():
        if state["closed"]:
            return
        if time.time() - started > FIRST_UPDATE_LIMIT:
            diaglog.note("first_update_timeout", limit=FIRST_UPDATE_LIMIT)     # 网太慢：先用当前版本
            return give_up()
        if time.time() - started > 20 and not note.winfo_ismapped():
            note.configure(text="网络较慢时会多等一会儿。也可以关掉这个窗口先用当前版本，之后在主界面点「检查更新」。")
            note.pack(fill="x", pady=(int(4 * k), 0))
        try:
            while True:
                item = events.get_nowait()
                if item[0] == "found":
                    status.configure(text=i18n.t("正在下载最新版 %s…") % item[1])
                elif item[0] == "progress":
                    _, ver, done, total = item
                    bar_state["pct"] = min(100, done * 100 // total) if total else None
                    pct = " %d%%" % bar_state["pct"] if total else ""
                    status.configure(text=i18n.t("正在下载最新版 %s…") % ver + pct)
                else:
                    path, ver = item[1], item[2]
                    if path:
                        bar_state["pct"] = 100
                        status.configure(text=i18n.t("正在安装最新版 %s…") % ver)
                        root.update()
                        args = [path, "--silent", "--dir", os.path.dirname(os.path.abspath(sys.executable)),
                                "--launch", "--notify"]
                        if chosen or named:
                            args += ["--lang", installer_lang()]
                        if not os.path.exists(os.path.join(desktop_dir(), "RuneLingo.lnk")):
                            args.append("--no-shortcut")
                        try:
                            subprocess.Popen(args, cwd=tempfile.gettempdir(), close_fds=True,
                                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0x8) | 0x200)
                            state["handed_off"] = True
                        except Exception:
                            log_error("首次更新：启动安装包出错")      # 多半被杀毒软件拦了：照常用当前版本
                    give_up()
                    return
        except queue.Empty:
            pass
        except Exception:
            log_error("首次更新：界面出错")
            return give_up()
        root.after(100, poll)

    threading.Thread(target=work, daemon=True).start()
    root.after(100, poll)
    animate()
    root.protocol("WM_DELETE_WINDOW", give_up)
    root.mainloop()
    diaglog.note("first_update", ver=APP_VERSION, handed_off=state["handed_off"])
    return state["handed_off"]


def main():
    plat.set_dpi_aware()
    if SELFTEST:
        return selftest(SELFTEST)
    if not claim_single_instance():
        return
    try:
        resolve_update_pending()
    except Exception:
        log_error("确认上次更新出错")
    if first_update():
        return
    if not ask_languages():
        return
    Launcher().run()


if __name__ == "__main__":
    main()
