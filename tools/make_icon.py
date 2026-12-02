"""生成 RuneLingo 的图标：两个对话气泡（后面深红、前面金色），金色气泡里是符文 ᚱ（就是字母 R）。
自己画的，不用任何游戏素材。简体和繁体用同一个图标（以前按「译 / 譯」分两个，文件名保留，免得别处找不到）。

产物：assets/icon.ico、icon.png、icon_hant.ico、icon_hant.png，另外 site/icon.png（官网用）。
运行：python tools/make_icon.py   （需要 Pillow）
"""
import os
import shutil

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 1024                                    # 先画大的再缩小，边缘才平滑
U = S / 64.0                                # 设计稿按 64 格画
RED, GOLD, INK, EDGE = (170, 36, 9, 255), (237, 175, 0, 255), (58, 18, 6, 255), (23, 14, 9, 255)


def bubble(d, x0, y0, x1, y1, r, tail, fill, grow=0.0):
    """圆角矩形气泡 + 一个三角小尾巴。grow：整体往外扩一圈（画描边用）。"""
    g = grow
    d.rounded_rectangle([(x0 - g) * U, (y0 - g) * U, (x1 + g) * U, (y1 + g) * U], radius=(r + g) * U, fill=fill)
    (ax, ay), (bx, by), (cx, cy) = tail
    if g:
        d.line([(ax * U, ay * U), (bx * U, by * U), (cx * U, cy * U), (ax * U, ay * U)], fill=fill, width=int(2 * g * U),
               joint="curve")
    d.polygon([(ax * U, ay * U), (bx * U, by * U), (cx * U, cy * U)], fill=fill)


def rune(d, ox, oy, size, color):
    """符文 ᚱ：一竖，右上一个三角，再一条腿斜下去。ox, oy 是左上角，size 是占的边长（64 格里的单位）。"""
    k = size / 64.0
    pts = lambda *p: [((ox + x * k) * U, (oy + y * k) * U) for x, y in p]
    w = int(6.4 * k * U)
    for seg in (pts((24, 14), (24, 50)), pts((24, 14), (41, 24), (24, 34), (42, 50))):
        d.line(seg, fill=color, width=w, joint="curve")
        for x, y in (seg[0], seg[-1]):                       # 线头补成圆的
            d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=color)


def draw():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bubble(d, 21, 4, 61, 36, 9, ((50, 35), (50, 45), (39, 35)), RED)                    # 后面的气泡：对方的话
    front = (2, 20, 46, 54, 10, ((12, 53), (12, 62), (24, 53)))
    bubble(d, *front, EDGE, grow=2.2)                                                  # 前面气泡的深色描边，把两个气泡分开
    bubble(d, *front, GOLD)                                                            # 前面的气泡：翻好的话
    rune(d, 3.5, 17.5, 40, INK)
    return img


def main():
    img = draw()
    assets = os.path.join(ROOT, "assets")
    os.makedirs(assets, exist_ok=True)
    for stem in ("icon", "icon_hant"):
        img.save(os.path.join(assets, stem + ".ico"),
                 sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
        img.resize((256, 256), Image.LANCZOS).save(os.path.join(assets, stem + ".png"))
    site = os.path.join(ROOT, "site", "icon.png")
    if os.path.exists(site):
        size = Image.open(site).size
        img.resize(size, Image.LANCZOS).save(site)
        hant = os.path.join(ROOT, "site", "hant", "icon.png")
        if os.path.exists(hant):
            shutil.copyfile(site, hant)
    print("saved", os.path.join(assets, "icon.ico"))


if __name__ == "__main__":
    main()
