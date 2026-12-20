"""打包：先把程序做成一个文件夹（主程序 + 依赖），再把它塞进一个单文件的安装包。

运行（要用装了 PyInstaller 和 Pillow 的 Python）：
    python build.py               打包并签名（主程序和安装包各签一次）
    python build.py --no-sign     不签名（只给本机试用；发布脚本不发没签名的包）
    python build.py --repack      不重新编译主程序：给 dist/WoWTranslator 里现成的主程序签名，再重做安装包
                                  （用来给已经测过的那一版补签名，程序本身的代码不变）

签名用 Certum 的云端证书：先在 SimplySign Desktop 里登录（手机 App 的动态码），证书才会出现在 Windows 里。
产物：
    dist/WoWTranslator/                 程序本体（启动器和翻译进程是同一个 exe）
    dist/RuneLingo-Setup.exe             发给朋友的就是这一个文件
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST, WORK = os.path.join(ROOT, "dist"), os.path.join(ROOT, "build")
ICON = os.path.join(ROOT, "assets", "icon.ico")
SETUP_NAME = "RuneLingo-Setup.exe"


def run(*args):
    print(">", " ".join(args[:6]), "...")
    subprocess.run(args, check=True, cwd=ROOT)


PRUNE = os.path.join(ROOT, "tools", "pyi_prune.py")


def pyinstaller(*args):
    """先生成 .spec，插一行执行 tools/pyi_prune.py（去掉用不到的文件），再按 .spec 打包。
    args 和平常直接传给 PyInstaller 的一样。"""
    makespec, build = [], []
    it = iter(args)
    for a in it:
        if a in ("--noconfirm", "--clean"):
            build.append(a)
        elif a in ("--log-level", "--distpath", "--workpath"):
            build += [a, next(it)]
        else:
            makespec.append(a)
    run(sys.executable, "-c", "from PyInstaller.utils.cliutils.makespec import run; run()", *makespec)
    spec = os.path.join(WORK, makespec[makespec.index("--name") + 1] + ".spec")
    text = open(spec, encoding="utf-8").read()
    marker = "\npyz = PYZ("
    assert marker in text, spec
    text = text.replace(marker, "\nexec(open(%r, encoding='utf-8').read())%s" % (PRUNE, marker), 1)
    open(spec, "w", encoding="utf-8").write(text)
    run(sys.executable, "-m", "PyInstaller", *build, spec)


PRODUCT = "RuneLingo"
VERSION_TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=%(tuple)s, prodvers=%(tuple)s, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'senbuilds'),
      StringStruct('FileDescription', %(desc)r),
      StringStruct('FileVersion', %(ver)r),
      StringStruct('InternalName', %(name)r),
      StringStruct('LegalCopyright', 'GPL-3.0'),
      StringStruct('OriginalFilename', %(file)r),
      StringStruct('ProductName', %(product)r),
      StringStruct('ProductVersion', %(ver)r)])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def version_file(name, desc):
    """Windows 文件属性里的产品名和版本号（代码签名要求每个 exe 都带上）。"""
    sys.path.insert(0, os.path.join(ROOT, "app"))
    from version import VERSION
    nums = [int(x) for x in VERSION.split(".")][:4]
    nums += [0] * (4 - len(nums))
    path = os.path.join(WORK, name + "-version.txt")
    os.makedirs(WORK, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(VERSION_TEMPLATE % {"tuple": tuple(nums), "ver": VERSION, "desc": desc, "name": name,
                                    "file": name + ".exe", "product": PRODUCT})
    return path


BUILDCFG = os.path.join(ROOT, "app", "buildcfg.py")

# 代码签名：Certum 开源证书「Open Source Developer Sen Hu」（到 2027-12-08）。换证书后改这里的指纹。
SIGN_THUMBPRINT = "B338BF75DA330F6D024E582B349D798AF5CA4CF5"
SIGNTOOL = os.environ.get("SIGNTOOL") or "C:/Users/Sen/tools/signtool/pkg/bin/10.0.28000.0/x64/signtool.exe"
TIMESTAMP_URL = "http://time.certum.pl"


def sign(path):
    """给一个 exe 签名并当场验证。签不上就停下，不出一个「看着像签了」的包。"""
    if "--no-sign" in sys.argv:
        return
    if not os.path.isfile(SIGNTOOL):
        sys.exit("没找到 signtool：%s（可以用环境变量 SIGNTOOL 指定）" % SIGNTOOL)
    r = subprocess.run([SIGNTOOL, "sign", "/sha1", SIGN_THUMBPRINT, "/fd", "sha256", "/tr", TIMESTAMP_URL,
                        "/td", "sha256", "/d", PRODUCT, "/du", "https://runelingo.com", path],
                       capture_output=True, text=True, errors="replace")
    if r.returncode:
        sys.exit("签名失败：%s｜%s｜多半是 SimplySign Desktop 没登录（证书不在 Windows 里）。"
                 "登录后重跑；确实不要签名就加 --no-sign。" % (path, (r.stdout + r.stderr).strip()[-600:]))
    v = subprocess.run([SIGNTOOL, "verify", "/pa", path], capture_output=True, text=True, errors="replace")
    if v.returncode:
        sys.exit("签名验证没通过：%s｜%s" % (path, (v.stdout + v.stderr).strip()[-600:]))
    print("已签名：%s" % os.path.relpath(path, ROOT))


def main():
    """python build.py                正式版
    python build.py --test <服务地址> [配置目录名]   测试版：连指定的测试服务，配置放在另一个目录"""
    original = open(BUILDCFG, encoding="utf-8").read()
    if "--test" in sys.argv:
        i = sys.argv.index("--test")
        endpoint = sys.argv[i + 1]
        folder = sys.argv[i + 2] if len(sys.argv) > i + 2 else "WoWChatTranslatorTest"
        with open(BUILDCFG, "w", encoding="utf-8", newline="\n") as f:
            f.write(original.split('ENDPOINT = ""')[0]
                    + "ENDPOINT = %r\nCONFIG_DIR = %r\nLABEL = %r\n" % (endpoint, folder, "测试版"))
    try:
        build()
        with open(os.path.join(DIST, "BUILD_KIND.txt"), "w", encoding="utf-8") as f:      # 发布脚本只发签了名的正式版
            f.write("test" if "--test" in sys.argv else ("unsigned" if "--no-sign" in sys.argv else "release"))
    finally:
        with open(BUILDCFG, "w", encoding="utf-8", newline="\n") as f:
            f.write(original)


def build():
    app_dir = os.path.join(DIST, "WoWTranslator")
    app_exe = os.path.join(app_dir, "WoWTranslator.exe")
    uitext = os.path.join(ROOT, "app", "uitext")
    if "--repack" in sys.argv:
        if not os.path.isfile(app_exe):
            sys.exit("--repack 要用 dist/WoWTranslator 里现成的主程序，但没找到")
        uitext = os.path.join(app_dir, "_internal", "uitext")       # 安装界面的文字也用当时那一份
        os.makedirs(WORK, exist_ok=True)
    else:
        build_app()
    sign(app_exe)
    build_setup(app_dir, uitext)


def build_app():
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_icon.py")], check=True)
    for d in (DIST, WORK):
        shutil.rmtree(d, ignore_errors=True)

    # 1) 程序本体。--noconsole：不弹黑窗口；数据文件：游戏插件和图标
    pyinstaller("--noconfirm", "--clean", "--log-level", "WARN",
        "--name", "WoWTranslator", "--noconsole", "--icon", ICON,
        "--version-file", version_file("WoWTranslator", "RuneLingo"),
        "--paths", os.path.join(ROOT, "app"),
        "--hidden-import", "app", "--hidden-import", "launcher", "--hidden-import", "codec",
        "--hidden-import", "version", "--hidden-import", "fingerprint", "--hidden-import", "diaglog",
        "--hidden-import", "i18n", "--collect-all", "opencc",          # 简体 / 繁体转换（OpenCC 带字典）
        "--hidden-import", "firstrun", "--hidden-import", "buildcfg", "--hidden-import", "voice",
        "--hidden-import", "plat", "--hidden-import", "plat.win",      # 和系统打交道的代码（macOS 的那份在 mac/build_mac.py 里打）
        "--exclude-module", "plat.mac",
        "--add-data", os.path.join(ROOT, "app", "uitext") + os.pathsep + "uitext",     # 各语言的界面文字
        "--add-data", os.path.join(ROOT, "addon", "ChatBridge") + os.pathsep + os.path.join("addon", "ChatBridge"),
        "--add-data", ICON + os.pathsep + "assets",
        "--add-data", ICON.replace("icon.ico", "icon_hant.ico") + os.pathsep + "assets",       # 繁体界面的「譯」图标
        "--add-data", os.path.join(ROOT, "assets", "ui") + os.pathsep + os.path.join("assets", "ui"),
        "--distpath", DIST, "--workpath", WORK, "--specpath", WORK,
        os.path.join(ROOT, "app", "main.py"))



def build_setup(app_dir, uitext):
    # 2) 把程序文件夹压成 payload.zip
    payload = os.path.join(WORK, "payload.zip")
    # LZMA 比 DEFLATE 压得更小（程序文件大多是 DLL）；安装包解压用的 zipfile 自带 LZMA 支持
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_LZMA) as z:
        for folder, _, files in os.walk(app_dir):
            for name in files:
                full = os.path.join(folder, name)
                z.write(full, os.path.relpath(full, app_dir))

    # 3) 安装包：单文件，里面带着 payload.zip
    pyinstaller("--noconfirm", "--log-level", "WARN",
        "--name", "WoWTranslatorSetup", "--onefile", "--noconsole", "--icon", ICON,
        "--version-file", version_file("WoWTranslatorSetup", "RuneLingo Setup"),
        "--paths", os.path.join(ROOT, "app"), "--hidden-import", "version", "--hidden-import", "lzma", "--hidden-import", "buildcfg",
        "--hidden-import", "i18n", "--collect-all", "opencc",
        "--add-data", payload + os.pathsep + ".", "--add-data", ICON + os.pathsep + ".",
        "--add-data", uitext + os.pathsep + "uitext",     # 安装界面的各语言文字
        "--add-data", ICON.replace("icon.ico", "icon_hant.ico") + os.pathsep + ".",
        "--distpath", DIST, "--workpath", WORK, "--specpath", WORK,
        os.path.join(ROOT, "installer", "setup.py"))
    final = os.path.join(DIST, SETUP_NAME)
    os.replace(os.path.join(DIST, "WoWTranslatorSetup.exe"), final)
    sign(final)
    print("程序本体：%s" % app_dir)
    print("安装包：  %s  (%.1f MB)" % (final, os.path.getsize(final) / 1e6))


if __name__ == "__main__":
    main()
