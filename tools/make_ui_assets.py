"""生成启动器界面用的图：顶部横幅背景（渐变）和 Logo，按几种屏幕缩放比例各出一份（Tk 不能平滑缩放图片）。
用法：python tools/make_ui_assets.py   → assets/ui/hero_<百分比>.png、logo_<百分比>.png
"""
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "ui")
SCALES = (100, 125, 150, 175, 200, 225, 250, 300)
W, H = 480, 150          # 横幅的逻辑尺寸（100% 缩放时的像素）。2.2.1 起矮一些：官网地址挪到了标题右边
ICON = 24                # 卡片标题前的小图标（游戏聊天 / Discord 语音）
LOGO = 46


def radial(size, cx, cy, rx, ry, color, alpha):
    """一个椭圆形的柔光：中心 alpha，往外渐隐。"""
    w, h = size
    layer = Image.new("RGBA", size, color + (0,))
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    steps = 60
    for i in range(steps, 0, -1):
        t = i / steps
        a = int(alpha * 255 * (1 - t) ** 1.6)
        d.ellipse([cx - rx * t, cy - ry * t, cx + rx * t, cy + ry * t], fill=a)
    layer.putalpha(mask)
    return layer


def hero(scale):
    w, h = int(W * scale), int(H * scale)
    top, bottom = (0x2a, 0x16, 0x0c), (0x14, 0x0c, 0x08)
    im = Image.new("RGBA", (w, h))
    px = ImageDraw.Draw(im)
    for y in range(h):
        t = y / max(1, h - 1)
        px.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))
    im = Image.alpha_composite(im, radial((w, h), w * 0.85, h * 0.10, w * 0.75, h * 1.0, (0xaa, 0x24, 0x09), 0.55))
    im = Image.alpha_composite(im, radial((w, h), 0, h, w * 0.6, h * 0.85, (0xed, 0xaf, 0x00), 0.14))
    # 底下三分之一渐隐到窗口底色：横幅下面接着状态条和卡片，不能在左边留一条硬边
    im = im.convert("RGB")
    bg = Image.new("RGB", (w, h), (0x17, 0x0e, 0x09))
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    start = int(h * 0.62)
    for y in range(start, h):
        t = (y - start) / max(1, h - 1 - start)
        md.line([(0, y), (w, y)], fill=int(255 * t * t * (3 - 2 * t)))       # 平滑过渡
    return Image.composite(bg, im, mask)


def _icon_canvas(scale, ss=4):
    n = int(ICON * scale) * ss
    return Image.new("RGBA", (n, n), (0, 0, 0, 0)), n, ss


def _finish(im, scale):
    n = int(ICON * scale)
    return im.resize((n, n), Image.LANCZOS)


def icon_chat(scale):
    """游戏聊天：两个叠在一起的对话气泡（后面的暗、前面的金色）。"""
    im, n, ss = _icon_canvas(scale)
    d = ImageDraw.Draw(im)
    u = n / 24.0
    w = max(1, int(1.8 * u))
    back, front = (0x8a, 0x6a, 0x3a, 255), (0xed, 0xaf, 0x00, 255)
    d.rounded_rectangle([1 * u, 2 * u, 15 * u, 12 * u], radius=3 * u, outline=back, width=w)
    d.polygon([(4 * u, 11.2 * u), (4 * u, 15 * u), (8 * u, 11.2 * u)], fill=back)
    d.rounded_rectangle([7 * u, 8 * u, 23 * u, 19 * u], radius=3.2 * u, fill=(0x24, 0x17, 0x0f, 255), outline=front, width=w)
    d.polygon([(18 * u, 18.4 * u), (20 * u, 22.5 * u), (14.5 * u, 18.4 * u)], fill=front)
    for i, x in enumerate((11.5, 15, 18.5)):
        r = 1.15 * u
        d.ellipse([x * u - r, 13.5 * u - r, x * u + r, 13.5 * u + r], fill=front)
    return _finish(im, scale)


def icon_voice(scale):
    """Discord 语音：一支话筒，右边三道声波。颜色和翻译页里「语音」频道一样（浅蓝）。"""
    im, n, ss = _icon_canvas(scale)
    d = ImageDraw.Draw(im)
    u = n / 24.0
    w = max(1, int(1.8 * u))
    c, soft = (0x8f, 0xd3, 0xff, 255), (0x8f, 0xd3, 0xff, 150)
    d.rounded_rectangle([5 * u, 2 * u, 11 * u, 13.5 * u], radius=3 * u, fill=c)
    d.arc([2.5 * u, 6 * u, 13.5 * u, 17 * u], start=0, end=180, fill=c, width=w)
    d.line([(8 * u, 17 * u), (8 * u, 21 * u)], fill=c, width=w)
    d.line([(4.8 * u, 21.2 * u), (11.2 * u, 21.2 * u)], fill=c, width=w)
    for i, r in enumerate((3.2, 6.0, 8.8)):
        col = c if i < 2 else soft
        d.arc([15 * u - r * u, 9 * u - r * u, 15 * u + r * u, 9 * u + r * u], start=-50, end=50, fill=col, width=w)
    return _finish(im, scale)


def main():
    os.makedirs(OUT, exist_ok=True)
    icon = Image.open(os.path.join(ROOT, "assets", "icon.png")).convert("RGBA")
    icon_hant = Image.open(os.path.join(ROOT, "assets", "icon_hant.png")).convert("RGBA")      # 繁体界面用「譯」
    for pct in SCALES:
        s = pct / 100
        hero(s).save(os.path.join(OUT, "hero_%d.png" % pct), optimize=True)
        n = int(LOGO * s)
        icon.resize((n, n), Image.LANCZOS).save(os.path.join(OUT, "logo_%d.png" % pct), optimize=True)
        icon_hant.resize((n, n), Image.LANCZOS).save(os.path.join(OUT, "logo_hant_%d.png" % pct), optimize=True)
        icon_chat(s).save(os.path.join(OUT, "ic_chat_%d.png" % pct), optimize=True)
        icon_voice(s).save(os.path.join(OUT, "ic_voice_%d.png" % pct), optimize=True)
    total = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT))
    print("ui assets:", len(os.listdir(OUT)), "files", total // 1024, "KB")


if __name__ == "__main__":
    main()
