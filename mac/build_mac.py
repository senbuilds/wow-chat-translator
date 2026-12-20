"""macOS 打包：做出 RuneLingo.app，再装进 RuneLingo.dmg。要在 Mac 上跑（装了 PyInstaller、pyobjc、Pillow、opencc 的 Python）。

    python mac/build_mac.py                 打包 + 用 Developer ID 签名（不公证：只能在本机和信任这张证书的机器上直接打开）
    python mac/build_mac.py --notarize      再送苹果公证并把公证结果钉在 dmg 和 app 上（发给别人的必须是这一种）
    python mac/build_mac.py --no-sign       不用证书（临时签名，只给本机试用；自动更新认签名，这种包不能更新）

签名用钥匙串里的 Developer ID Application 证书（环境变量 SIGN_IDENTITY 可以指定）；
公证的凭据从环境变量来：ASC_KEY_ID / ASC_ISSUER_ID / ASC_KEY_PATH（App Store Connect 的 API 密钥文件），
或者 NOTARY_PROFILE（notarytool 存在钥匙串里的配置）。脚本不输任何密码，也不把凭据打印出来。
产物：
    dist/RuneLingo.app              程序本体（启动器和翻译进程是同一个程序）
    dist/RuneLingo.dmg              发给用户的就是这一个文件
    dist/RuneLingo-<版本>-mac.zip    自动更新下载的包（里面是同一个 RuneLingo.app）
    dist/BUILD_KIND.txt             release（签名并公证）/ signed（只签名）/ unsigned
只打包，不发布：往服务器上放文件、改 latest-mac.json 都不在这里。
"""
import hashlib
import os
import plistlib
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST, WORK = os.path.join(ROOT, "dist"), os.path.join(ROOT, "build")
APP = os.path.join(DIST, "RuneLingo.app")
DMG = os.path.join(DIST, "RuneLingo.dmg")
BUNDLE_ID = "com.runelingo.app"
ENTITLEMENTS = os.path.join(ROOT, "mac", "entitlements.plist")
sys.path.insert(0, os.path.join(ROOT, "app"))
from version import VERSION  # noqa: E402


def run(*args, **kw):
    print(">", " ".join(str(a) for a in args[:7]), "..." if len(args) > 7 else "")
    return subprocess.run(args, check=True, cwd=ROOT, **kw)


def identity():
    if "--no-sign" in sys.argv:
        return "-"
    if os.environ.get("SIGN_IDENTITY"):
        return os.environ["SIGN_IDENTITY"]
    out = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if '"Developer ID Application:' in line:
            return line.split('"')[1]
    sys.exit("钥匙串里没有 Developer ID Application 证书。确实不要签名就加 --no-sign。")


def make_icns():
    """assets/icon.png → build/RuneLingo.icns（系统自带的 sips 和 iconutil）。"""
    src = os.path.join(ROOT, "assets", "icon.png")
    iconset = os.path.join(WORK, "RuneLingo.iconset")
    os.makedirs(iconset, exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = "icon_%dx%d%s.png" % (size, size, "@2x" if scale == 2 else "")
            subprocess.run(["sips", "-z", str(size * scale), str(size * scale), src, "--out", os.path.join(iconset, name)],
                           check=True, capture_output=True)
    icns = os.path.join(WORK, "RuneLingo.icns")
    subprocess.run(["iconutil", "-c", "icns", iconset, "-o", icns], check=True)
    return icns


def bundle_id():
    """不用证书的试用包换一个程序标识。系统的授权记录（屏幕录制、辅助功能）按程序标识记：试用包用同一个标识的话，
    它会把正式版的授权记录改成只认试用包那一份（2026-12-19 踩过：之后正式版明明开了授权还一直弹授权提示）。"""
    return BUNDLE_ID + ".unsigned" if "--no-sign" in sys.argv else BUNDLE_ID


def build_app():
    for d in (DIST, WORK):
        shutil.rmtree(d, ignore_errors=True)
    os.makedirs(WORK)
    icon = make_icns()
    sep = os.pathsep
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
        "--name", "RuneLingo", "--windowed", "--icon", icon, "--osx-bundle-identifier", bundle_id(),
        "--target-arch", "arm64",
        "--paths", os.path.join(ROOT, "app"),
        "--hidden-import", "app", "--hidden-import", "launcher", "--hidden-import", "codec",
        "--hidden-import", "version", "--hidden-import", "fingerprint", "--hidden-import", "diaglog",
        "--hidden-import", "i18n", "--collect-all", "opencc",
        "--hidden-import", "firstrun", "--hidden-import", "buildcfg", "--hidden-import", "voice",
        "--hidden-import", "plat", "--hidden-import", "plat.mac",
        "--hidden-import", "ScreenCaptureKit", "--hidden-import", "CoreMedia", "--hidden-import", "ApplicationServices",
        "--add-data", os.path.join(ROOT, "app", "uitext") + sep + "uitext",
        "--add-data", os.path.join(ROOT, "addon", "ChatBridge") + sep + os.path.join("addon", "ChatBridge"),
        "--add-data", os.path.join(ROOT, "assets", "icon.ico") + sep + "assets",
        "--add-data", os.path.join(ROOT, "assets", "icon_hant.ico") + sep + "assets",
        "--add-data", os.path.join(ROOT, "assets", "icon.png") + sep + "assets",
        "--add-data", os.path.join(ROOT, "assets", "ui") + sep + os.path.join("assets", "ui"),
        "--distpath", DIST, "--workpath", WORK, "--specpath", WORK,
        os.path.join(ROOT, "app", "main.py"))
    shutil.rmtree(os.path.join(DIST, "RuneLingo"), ignore_errors=True)      # PyInstaller 顺带留下的文件夹版，用不到
    plist_path = os.path.join(APP, "Contents", "Info.plist")
    with open(plist_path, "rb") as f:
        info = plistlib.load(f)
    info.update({
        "CFBundleDisplayName": "RuneLingo", "CFBundleName": "RuneLingo",
        "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSHumanReadableCopyright": "GPL-3.0",
    })
    with open(plist_path, "wb") as f:
        plistlib.dump(info, f)


def sign(path, ident, entitlements=False):
    args = ["codesign", "--force", "--timestamp" if ident != "-" else "--timestamp=none", "--sign", ident]
    if ident != "-":
        args += ["--options", "runtime"]
    if entitlements:
        args += ["--entitlements", ENTITLEMENTS]
    r = subprocess.run(args + [path], capture_output=True, text=True)
    if r.returncode:
        sys.exit("签名失败：%s｜%s" % (path, (r.stdout + r.stderr).strip()[-600:]))


def is_macho(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf")
    except OSError:
        return False


def sign_app(ident):
    """从里往外签：先每一个动态库和可执行文件，再嵌着的框架，最后整个 .app。"""
    files, frameworks = [], []
    for base, dirs, names in os.walk(APP):
        for d in dirs:
            if d.endswith(".framework"):
                frameworks.append(os.path.join(base, d))
        for n in names:
            p = os.path.join(base, n)
            if not os.path.islink(p) and is_macho(p):
                files.append(p)
    main = os.path.join(APP, "Contents", "MacOS", "RuneLingo")
    for p in sorted(files, key=len, reverse=True):
        if p != main:
            sign(p, ident)
    for p in sorted(frameworks, key=len, reverse=True):
        sign(p, ident)
    sign(APP, ident, entitlements=True)
    run("codesign", "--verify", "--deep", "--strict", APP)
    print("已签名：%d 个文件，证书：%s" % (len(files), "临时签名" if ident == "-" else ident))


def make_dmg(ident):
    stage = os.path.join(WORK, "dmg")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    run("ditto", APP, os.path.join(stage, "RuneLingo.app"))
    os.symlink("/Applications", os.path.join(stage, "Applications"))
    if os.path.exists(DMG):
        os.remove(DMG)
    run("hdiutil", "create", "-volname", "RuneLingo", "-srcfolder", stage, "-fs", "HFS+", "-format", "UDZO", "-ov", DMG,
        capture_output=True)
    if ident != "-":
        sign(DMG, ident)


def notary_submit(path):
    """送苹果公证并等结果。凭据二选一，都不经过这个脚本的输出：
    环境变量 ASC_KEY_ID / ASC_ISSUER_ID / ASC_KEY_PATH（App Store Connect 的 API 密钥文件），
    或者 notarytool 存在钥匙串里的配置（NOTARY_PROFILE）。"""
    env = os.environ
    if env.get("ASC_KEY_ID") and env.get("ASC_ISSUER_ID") and env.get("ASC_KEY_PATH"):
        auth = ["--key", os.path.expanduser(env["ASC_KEY_PATH"]), "--key-id", env["ASC_KEY_ID"], "--issuer", env["ASC_ISSUER_ID"]]
    elif env.get("NOTARY_PROFILE"):
        auth = ["--keychain-profile", env["NOTARY_PROFILE"]]
    else:
        sys.exit("没有公证用的凭据：设 ASC_KEY_ID / ASC_ISSUER_ID / ASC_KEY_PATH，或者 NOTARY_PROFILE。")
    print("> xcrun notarytool submit %s --wait" % os.path.relpath(path, ROOT))
    r = subprocess.run(["xcrun", "notarytool", "submit", path, "--wait"] + auth, capture_output=True, text=True)
    tail = (r.stdout + r.stderr).strip().splitlines()[-6:]
    print("\n".join(tail))
    if r.returncode or not any("status: Accepted" in line for line in tail):
        sys.exit("公证没通过：%s" % os.path.relpath(path, ROOT))


def notarize(path):
    notary_submit(path)
    run("xcrun", "stapler", "staple", path)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if sys.platform != "darwin":
        sys.exit("这个脚本只在 macOS 上跑。Windows 版用 build.py。")
    ident = identity()
    if "--notarize" in sys.argv and ident == "-":
        sys.exit("没签名的包不能公证。")
    build_app()
    sign_app(ident)
    kind = "unsigned" if ident == "-" else "signed"
    if "--notarize" in sys.argv:
        zip_tmp = os.path.join(WORK, "notarize.zip")
        run("ditto", "-c", "-k", "--keepParent", APP, zip_tmp)
        notary_submit(zip_tmp)
        run("xcrun", "stapler", "staple", APP)                  # 先钉在 app 上：更新包和 dmg 里装的都是钉过的
        kind = "release"
    make_dmg(ident)
    if "--notarize" in sys.argv:
        notarize(DMG)
    update_zip = os.path.join(DIST, "RuneLingo-%s-mac.zip" % VERSION)
    run("ditto", "-c", "-k", "--keepParent", APP, update_zip)
    with open(os.path.join(DIST, "BUILD_KIND.txt"), "w", encoding="utf-8") as f:
        f.write(kind)
    for p in (DMG, update_zip):
        print("%s  %.1f MB  sha256 %s" % (os.path.relpath(p, ROOT), os.path.getsize(p) / 1e6, sha256(p)))
    print("完成：%s（%s）" % (VERSION, kind))


if __name__ == "__main__":
    main()
