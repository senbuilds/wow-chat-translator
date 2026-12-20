"""Discord 语音字幕的「谁在说」：从屏幕上 Discord 游戏内叠加层看出正在说话的那一行。

Discord 叠加层左边一列是语音频道里的人：头像 + 名字。正在说话的人头像外面有一圈淡绿色的环、名字变亮；
没说话的头像和名字都是暗的（2026-12-08 在 Sen 的电脑上实测：环约 RGB(107,175,123)，粗 2 像素，
4K 屏上直径约 76 像素，环和头像之间有一圈暗缝）。
程序录到的 Discord 声音是所有人混在一起的，本身不知道是谁说的；按「这句话说的时候哪一行亮着」认人，
字幕前面显示从叠加层截下来的那个人的头像和名字。只看像素，不读 Discord 的内存、不连 Discord 的接口。

这里只有纯计算（找环、找名字的右端、截头像、按时间认人）和一个截屏线程；画字幕在 app.py 的 MovieSubs。
打包版没有 numpy：先用正则在像素字节里粗筛（C 的速度），再逐点确认。"""
import collections
import math
import re
import threading
import time

# 粗筛：BGRA 里 B 85~156、G 140~215、R 75~145 的像素（绿环的颜色加上一些余量）
_CANDIDATE = re.compile(rb"[\x55-\x9c][\x8c-\xd7][\x4b-\x91]")
CELL = 2                    # 聚团时的格子大小（像素）。两个人同时说话时上下两个环只隔 4 像素，格子大了会连成一团
MIN_D, MAX_D = 22, 220      # 环的直径范围（像素）：1080p 小叠加层到 4K 大叠加层


def is_ring_color(r, g, b):
    """绿环的颜色。Discord 默认的绿色头像（实心）更绿、红色分量更低，不算。"""
    return 75 <= r <= 145 and 140 <= g <= 215 and 85 <= b <= 156 and g - r >= 40 and g - b >= 25 and r <= b + 15


def ring_points(data, w, h):
    """所有像绿环颜色的点 (x, y)。data 是 BGRA、自上而下、每行 w*4 字节。"""
    out = []
    for m in _CANDIDATE.finditer(data):
        i = m.start()
        if i % 4:
            continue
        b, g, r = data[i], data[i + 1], data[i + 2]
        if is_ring_color(r, g, b):
            p = i // 4
            out.append((p % w, p // w))
    return out


def _clusters(points):
    """按 CELL 大小的格子把点连成团（八邻接）。"""
    cells = collections.defaultdict(list)
    for x, y in points:
        cells[(x // CELL, y // CELL)].append((x, y))
    seen, groups = set(), []
    for start in cells:
        if start in seen:
            continue
        seen.add(start)
        stack, members = [start], []
        while stack:
            cx, cy = stack.pop()
            members += cells[(cx, cy)]
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nb = (cx + dx, cy + dy)
                    if nb in cells and nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
        groups.append(members)
    return groups


def find_rings(data, w, h):
    """画面里所有「正在说话」的绿环：[(cx, cy, d)]，按从上到下排。
    条件：近似正圆（宽高比 0.8~1.25）；大部分点（七成以上）落在同一个半径上，而且绕满一圈的大半个角度。
    实心的绿色头像、绿色的字、地上的绿色选中圈（扁的）都不满足。团里混进一些别的绿点（比如旁边的默认头像）不要紧。"""
    rings = []
    for pts in _clusters(ring_points(data, w, h)):
        if len(pts) < MIN_D:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        bw, bh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        d = (bw + bh) / 2.0
        if not (MIN_D <= d <= MAX_D) or not (0.8 <= bw / bh <= 1.25):
            continue
        cx, cy = (max(xs) + min(xs)) / 2.0, (max(ys) + min(ys)) / 2.0
        radius = d / 2.0
        on = [(x, y) for x, y in pts if abs(math.hypot(x - cx, y - cy) - radius) <= max(2.0, 0.08 * radius)]
        sectors = {int((math.atan2(y - cy, x - cx) + math.pi) / (2 * math.pi) * 16) % 16 for x, y in on}
        if len(on) >= 0.7 * len(pts) and len(on) >= 1.5 * d and len(sectors) >= 12:
            rings.append((cx, cy, d))
    rings.sort(key=lambda r: r[1])
    return rings


def _bright(data, i):
    """说话的人名字的字：偏灰的白，不带颜色（实测英文名 RGB 170~215，中文名笔画细、抗锯齿后约 140~160）。"""
    b, g, r = data[i], data[i + 1], data[i + 2]
    return r + g + b >= 420 and max(r, g, b) - min(r, g, b) <= 30


def name_end(data, w, h, ring):
    """说话的人名字（亮白字）右端在画面里的 x。从环的右边往右找，隔开超过 0.9 个头像宽就算名字结束。
    找不到字就按一个短名字估：环右边 2.2 个头像宽。"""
    cx, cy, d = ring
    right = int(cx + d / 2)
    y0, y1 = max(0, int(cy - 0.18 * d)), min(h, int(cy + 0.18 * d) + 1)
    last, started = None, False
    for x in range(right + max(2, int(0.1 * d)), min(w, right + int(7 * d))):
        if started and x - last > 0.9 * d:
            break
        for y in range(y0, y1):
            if _bright(data, (y * w + x) * 4):
                last, started = x, True
                break
    if last is None:
        return right + 2.2 * d
    return last + 0.25 * d          # 名字底下那块圆角底板右边还有一点留白（实测约 0.25 个头像宽）


def crop_look(data, w, h, ring, end, bg=(30, 31, 34), fg=(242, 243, 245)):
    """从这一帧里截下说话人的头像和名字，电影字幕前面显示用。
    头像：环里面的圆，圆外填成 bg。名字：只截字所在的那一小块，按亮度算出每个像素「有多少是字」，
    用 fg 重新画在 bg 上——这样名字是干净的白字，不带叠加层底板四周露出来的游戏画面。
    返回 {"face": (宽, 高, RGB 字节) 或 None, "name": (宽, 高, RGB 字节) 或 None}。"""
    cx, cy, d = ring

    def px(x, y):
        i = (y * w + x) * 4
        return data[i + 2], data[i + 1], data[i]

    r = d / 2.0 - max(4.0, 0.1 * d)             # 环和头像之间有一圈暗缝，边上还会透出一点游戏画面：只要里面的头像
    face = None
    x0, y0, x1, y1 = int(cx - r), int(cy - r), int(cx + r) + 1, int(cy + r) + 1
    if x0 >= 0 and y0 >= 0 and x1 <= w and y1 <= h and r > 4:
        out = bytearray()
        for y in range(y0, y1):
            for x in range(x0, x1):
                out += bytes(px(x, y)) if (x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2 <= r * r else bytes(bg)
        face = (x1 - x0, y1 - y0, bytes(out))

    # 名字：在环右边到名字右端之间，找有亮字的那些列
    ty0, ty1 = max(0, int(cy - 0.24 * d)), min(h, int(cy + 0.24 * d) + 1)
    cols = [x for x in range(int(cx + d / 2 + 0.1 * d), min(w, int(end)))
            if any(_bright(data, (y * w + x) * 4) for y in range(ty0, ty1))]
    name = None
    if cols:
        nx0, nx1 = max(0, cols[0] - 2), min(w, cols[-1] + 3)
        lum = [[sum(px(x, y)) / 3.0 for x in range(nx0, nx1)] for y in range(ty0, ty1)]
        flat = sorted(v for row in lum for v in row)
        lo, hi = flat[len(flat) * 6 // 10], flat[min(len(flat) - 1, len(flat) * 97 // 100)]     # 字只占一小部分：六成以下都算底
        if hi - lo > 30:
            out = bytearray()
            for row in lum:
                for v in row:
                    a = min(1.0, max(0.0, (v - lo) / (hi - lo))) ** 0.9
                    out += bytes(int(bg[k] + a * (fg[k] - bg[k])) for k in range(3))
            name = (nx1 - nx0, ty1 - ty0, bytes(out))
    return {"face": face, "name": name}


def _face_sig(face):
    """头像缩成 4x4 的平均颜色，用来认出「这是同一个人」。"""
    w, h, rgb = face
    sig = []
    for gy in range(4):
        for gx in range(4):
            tot, n = [0, 0, 0], 0
            for y in range(gy * h // 4, (gy + 1) * h // 4, 2):
                for x in range(gx * w // 4, (gx + 1) * w // 4, 2):
                    i = (y * w + x) * 3
                    tot[0] += rgb[i]; tot[1] += rgb[i + 1]; tot[2] += rgb[i + 2]; n += 1
            sig.extend(v / max(1, n) for v in tot)
    return sig


class LookBook:
    """按头像记住每个人截到过的最好的名字。叠加层后面有亮的游戏文字（比如开着拍卖行）时，那些字会被当成名字的一部分，
    截出来的名字只会变宽、不会变窄；背景干净时截到的最窄，所以同一个人一直用截到过的最窄的那份。"""

    def __init__(self):
        self.people = []        # [(头像特征, 最好的截图)]

    def best(self, look):
        face = look.get("face")
        if not face:
            return look
        sig = _face_sig(face)
        for n, (s, kept) in enumerate(self.people):
            if sum(abs(a - b) for a, b in zip(s, sig)) / len(sig) < 16:
                name, old = look.get("name"), kept.get("name")
                if name and (not old or name[0] < old[0]):
                    self.people[n] = (s, look)
                    return look
                return kept if old else look
        self.people.append((sig, look))
        del self.people[:-40]
        return look


class Speaking:
    """最近几秒里每一次看到的亮环（屏幕坐标），用来回答「这段时间里是谁在说」。线程安全。"""

    KEEP = 30.0

    def __init__(self):
        self.lock = threading.Lock()
        self.samples = collections.deque()      # (时间, [(cx, cy, d, 名字右端, 截图)])

    def add(self, t, rows):
        with self.lock:
            self.samples.append((t, rows))
            while self.samples and t - self.samples[0][0] > self.KEEP:
                self.samples.popleft()

    def who(self, t0, t1):
        """t0~t1 这段时间里亮得最多的那一行（同一行按纵坐标归在一起）：(cx, cy, d, 名字右端, 头像和名字的截图)；
        一次都没看到就 None。
        两个人同时说话时声音本来就混在一起，只能算到说得多的那个人头上。"""
        with self.lock:
            hits = [rows for t, rows in self.samples if t0 <= t <= t1]
        groups = []          # [次数, 最近一次的那一行]
        for rows in hits:
            for row in rows:
                for g in groups:
                    if abs(g[1][1] - row[1]) < row[2] / 2:
                        g[0] += 1
                        g[1] = row
                        break
                else:
                    groups.append([1, row])
        if not groups:
            return None
        return max(groups, key=lambda g: (g[0], -g[1][1]))[1]


class Watcher(threading.Thread):
    """有 Discord 声音的时候（active），每 0.12 秒看一次叠加层；没声音时不看，不占 CPU。
    认准了叠加层在哪一竖条以后只抓那一条；那一条里找不到，每 1.5 秒抓一次整个游戏画面重新找。
    area()：游戏画面在屏幕上的 (x, y, 宽, 高)，游戏没在前台时返回 None。grabber_for(w, h)：给一个能抓这么大区域的抓图器。"""

    def __init__(self, area, grabber_for, speaking=None, clock=time.monotonic):
        super().__init__(daemon=True)
        self.area, self.grabber_for, self.clock = area, grabber_for, clock
        self.speaking = speaking or Speaking()
        self.looks = LookBook()       # 每个人截到过的最好的头像和名字
        self.active_until = 0.0
        self.column = None          # 叠加层那一竖条：(屏幕 x 左, 屏幕 x 右)
        self.last_full = 0.0
        self._grabbers = {}

    def poke(self, seconds=1.0):
        """有声音：接下来这么久里要看。"""
        self.active_until = max(self.active_until, self.clock() + seconds)

    def _grab(self, x, y, w, h):
        g = self._grabbers.get((w, h))
        if g is None:
            if len(self._grabbers) > 4:          # 游戏窗口换了大小之类：旧的放掉（释放截屏用的系统资源）
                for old in self._grabbers.values():
                    getattr(old, "close", lambda: None)()
                self._grabbers.clear()
            g = self._grabbers[(w, h)] = self.grabber_for(w, h)
        g.grab(x, y)
        return bytes(g.buf)

    def scan_once(self):
        area = self.area()
        if not area:
            return None
        ax, ay, aw, ah = area
        now = self.clock()
        full = self.column is None or now - self.last_full > 1.5
        if not full:
            x0, x1 = max(ax, self.column[0]), min(ax + aw, self.column[1])
            if x1 - x0 < MIN_D:
                full = True
        if full:
            x0, x1 = ax, ax + aw
        data = self._grab(x0, ay, x1 - x0, ah)
        w = x1 - x0
        rows = []
        for cx, cy, d in find_rings(data, w, ah):
            end = name_end(data, w, ah, (cx, cy, d))
            look = self.looks.best(crop_look(data, w, ah, (cx, cy, d), end))
            rows.append((x0 + cx, ay + cy, d, x0 + end, look))
        if rows:
            # 那一竖条只扩不缩、宽度取整到 64：换人说话时名字长短不同，不用每次换一个大小的截屏缓冲区
            left = int(min(r[0] - r[2] for r in rows))
            right = int(max(r[3] for r in rows) + rows[0][2])
            if self.column and not full:
                left, right = min(left, self.column[0]), max(right, self.column[1])
            right = left + -(-(right - left) // 64) * 64
            self.column = (left, right)
        if full:
            self.last_full = now
        elif not rows:
            self.last_full = 0.0            # 那一条里没找到：下一次整屏找（叠加层可能被拖走了）
        self.speaking.add(now, rows)
        return rows

    def run(self):
        while True:
            try:
                if self.clock() < self.active_until:
                    self.scan_once()
                    time.sleep(0.12)
                else:
                    time.sleep(0.1)
            except Exception:
                time.sleep(1.0)
