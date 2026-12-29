"""그림으로만 된 오선 악보 조옮김. image_read가 읽은 결과로 음표 그림을 옮기고, 조표·임시표는 새로 그린다.

곡 전체를 같은 음정으로 옮기므로 모든 음표는 똑같이 L칸 움직인다(notation.py와 같은 규칙).
음표 덩어리(머리+기둥+빔)·이음줄·점은 원본 점들을 그대로 들어 옮기고, 오선과 겹쳐 깎인 머리는 같은 쪽의 온전한 머리 모양으로 메운다.
짐작하기 어려운 곳은 바꾸지 않고 issues에 적는다.
"""
import math
from collections import Counter, defaultdict

import fitz

from .image_chords import CAPS, find_image_chords
from .image_read import G, grow, enlarge, has_stem, load, mask, read_page, render, runs, sig_at, skew
from .notation import ADV, CLEF, SIG, Unsupported, choose_interval, draw_acc, sig_alter
from .transpose import shift_note

ALTER = {"#": 1, "b": -1, "n": 0, "x": 2, "bb": -2}


def spread(bits):
    """{y: 점들} → 둘레 1점까지 넓힌 것 (가장자리의 옅은 회색까지 옮기려고)"""
    out = defaultdict(int)
    for y, v in bits.items():
        w = v | v << 1 | v >> 1
        for q in (y - 1, y, y + 1):
            out[q] |= w
    return out


def bits_of(part):
    out = defaultdict(int)
    for y, a, b in part["runs"]:
        out[y] |= mask(a, b)
    return out


# ---------------------------------------------------------------- 무엇이 음표와 함께 움직이는가
def is_curve(c):
    """붙임줄·이음줄: 옆으로 길고 얇으며 휘어 있다. (곧은 줄·벌어진 셈여림표는 아님)"""
    a, t, b, d = c["box"]
    w = b - a + 1
    if w < .9 * G or d - t > max(.6 * w, 1.2 * G) or w > 60 * G:
        return False
    col = defaultdict(list)
    for y, p, q in c["runs"]:
        for x in range(p, q + 1, 2 if w > 60 else 1):
            col[x].append(y)
    mid = {}
    for x, ys in col.items():
        if max(ys) - min(ys) + 1 > .42 * G or len(ys) < max(ys) - min(ys) + 1:
            return False
        mid[x] = (max(ys) + min(ys)) / 2
    xs = sorted(mid)
    y0, y1 = mid[xs[1]], mid[xs[-2]]
    bend = max(abs(mid[x] - y0 - (y1 - y0) * (x - xs[0]) / (xs[-1] - xs[0])) for x in xs)
    return bend > .08 * G + .01 * min(w, 6 * G)


def sort_parts(r):
    """음표와 함께 움직일 덩어리에 part["move"] = 보표 번호. 못 읽은 것은 issues로 돌려준다."""
    parts, staves, heads = r["parts"], r["staves"], r["heads"]
    issues = []
    by = defaultdict(list)
    for h in heads:
        by[h["staff"]].append(h)
        for j in h.get("bits", ()):
            if not parts[j]["heads"]:
                parts[j]["move"] = h["staff"]
                parts[j]["kind"] = "note"
    size = lambda c: ((c["box"][2] - c["box"][0] + 1) / G, (c["box"][3] - c["box"][1] + 1) / G)
    walls = [(a, b) for a, b, t, d in r["bars"]]
    loose = [c for c in parts if not c["heads"] and c["kind"] is None and c["runs"]]
    for c in parts:
        if c["heads"]:
            c["move"] = c["heads"][0]["staff"]
    note_boxes = [(c["box"], c["move"]) for c in parts if c["heads"]]
    for c in loose:
        a, t, b, d = c["box"]
        w, h = size(c)
        x, y = (a + b) / 2, (t + d) / 2
        s = staves[c["staff"]]
        on = s["ys"][0] - .5 * G < y < s["ys"][4] + .5 * G
        mine = by[c["staff"]]
        if is_curve(c):
            near = [q for q in heads if a - 1.6 * G < q["x"] < b + 1.6 * G and abs(q["y"] - y) < 6 * G]
            if near:
                c["kind"], c["move"] = "curve", min(near, key=lambda q: abs(q["y"] - y))["staff"]
            continue
        if .16 <= w <= .62 and .16 <= h <= .62 and .6 < w / h < 1.6:
            repeat = any(-1.6 * G < x - p < 1.6 * G and abs(abs(y - s["ys"][2]) - .5 * G) < .25 * G for p, _ in walls) and any(
                e is not c and abs((e["box"][0] + e["box"][2]) / 2 - x) < 3 and abs(abs((e["box"][1] + e["box"][3]) / 2 - y) - G) < .2 * G for e in loose)
            if repeat:
                continue
            aug = [q for q in mine if .75 * G * q["size"] < x - q["x"] < 3.4 * G and abs(y - q["y"]) < .85 * G]
            if aug:
                q = min(aug, key=lambda q: (abs(y - q["y"]) > .7 * G, x - q["x"]))
                c.update(kind="dot", move=c["staff"], of=q)
                continue
            stac = [q for q in mine if abs(x - q["x"]) < .55 * G and .6 * G < abs(y - q["y"]) < 2.2 * G]
            if stac and lonely(c, loose):
                c.update(kind="mark", move=c["staff"])
            continue
        if .25 < w < .95 and h > 2.4 and any(0 < q["x"] - b < 2.2 * G and t - G < q["y"] < d + G for q in mine) and wavy(c):
            c.update(kind="mark", move=c["staff"])  # 아르페지오
            continue
        if .7 < w < 1.8 and .1 < h < 1.05 and not on or .7 < w < 1.6 and .1 < h < .9 and on:
            held = [(p, m) for p, m in note_boxes if m == c["staff"] and p[0] - .4 * G < x < p[2] + .4 * G and (0 < p[1] - d < 1.1 * G or 0 < t - p[3] < 1.1 * G)]
            alone = lonely(c, loose)
            if held and alone and any(abs(q["x"] - x) < .6 * G for q in mine):
                c.update(kind="mark", move=c["staff"])  # 악센트·테누토
                continue
        if s["ys"][0] - 2.5 * G < y < s["ys"][4] + 2.5 * G and a > (s["clef_end"] or s["x0"]):
            if .4 <= w <= 1.4 and 1.4 <= h <= 4.3 and (upright_stroke(c) > 1.2 or "sign" in c) and any(0 < q["x"] - b < 1.5 * G and abs(q["y"] - y) < 1.1 * G for q in mine):
                issues.append(dict(x=x, y=y, staff=c["staff"], text="임시표로 보이지만 읽지 못한 기호"))
                c.update(kind="lost", move=c["staff"])  # 음표 바로 앞이면 임시표일 가능성이 높으니 함께 옮기고 알린다
            elif 1.4 < w <= 2.6 and 2 <= h <= 4 and signlike(c) and any(0 < q["x"] - b < 1.4 * G and abs(q["y"] - y) < 1.3 * G for q in mine):
                issues.append(dict(x=x, y=y, staff=c["staff"], text="다른 기호에 붙어 읽지 못한 임시표"))
            elif on and 2.6 < h < 6 and w < 8 and upright_stroke(c) > 1.6 and not any(abs(x - p) < .6 * G for p, _ in walls):
                issues.append(dict(x=x, y=y, staff=c["staff"], text="머리를 읽지 못한 음표"))
    for h in heads:
        if h["size"] == 1 and not h["hollow"] and not has_stem(r["rows"], h["x"], h["y"], r["thin"]):
            issues.append(dict(x=h["x"], y=h["y"], staff=h["staff"], text="기둥이 없어 확실하지 않은 음표"))
    return issues + stuck_signs(r) + odd_signatures(r)


def stuck_signs(r):
    """음표에 붙어서 떼어 내지 못한 임시표: 머리 왼쪽에, 머리 높이를 가운데로 위아래로 뻗은 짧은 세로획"""
    out = []
    marked = {id(g["head"]) for g in r["accs"]}
    for c in r["parts"]:
        if not c["heads"]:
            continue
        rows = None
        for h in c["heads"]:
            if h["size"] < 1 or id(h) in marked:
                continue
            if rows is None:
                rows = bits_of(c)
            y = round(h["y"])
            v = mask(round(h["x"] - 1.95 * G), round(h["x"] - .8 * G))
            for q in range(y - round(.8 * G), y + round(.8 * G) + 1, 2):
                v &= rows.get(q, 0)
            for a, b in runs(v):
                x = (a + b) // 2
                ends = []
                for way in (-1, 1):
                    q = y
                    while rows.get(q + way, 0) >> x & 1:
                        q += way
                    ends.append(abs(q - y))
                if b - a < .3 * G and max(ends) < 1.9 * G and not any(abs(o["x"] - x) < .8 * G and abs(o["y"] - y) < 2.5 * G for o in r["heads"]):
                    out.append(dict(x=h["x"], y=h["y"], staff=h["staff"], text="음표에 붙어 읽지 못한 임시표"))
                    break
    return out


def signlike(c):
    """♯·♭·♮처럼 2~3칸 높이의 세로획이 있는가 (박자표 숫자의 획은 더 짧거나 길다)"""
    rows = bits_of(c)
    a, t, b, d = c["box"]
    for x in range(a, b + 1):
        n = 0
        for y in range(t, d + 2):
            if rows.get(y, 0) >> x & 1:
                n += 1
            else:
                if 2.15 * G < n < 3.4 * G:
                    return True
                n = 0
    return False


def odd_signatures(r):
    """조표 자리에 남은 기호가 있거나, 같은 단의 다른 보표와 조표가 다른 줄"""
    out = []
    for group in systems_of(r):
        mine = [r["staves"][i] if isinstance(i, int) else i for i in group]
        votes = Counter(s["sig"] for s in mine if s["clef_end"] is not None)
        for s in mine:
            if s["clef_end"] is None:
                continue
            end = max([r["parts"][i]["box"][2] for i in s["sigparts"]] + [s["clef_end"]])
            left = any(not c["heads"] and c["runs"] and c["kind"] in (None, "lost") and end - .7 * G < c["box"][0] < end + 1.7 * G and c["box"][1] < s["ys"][4]
                       and c["box"][3] > s["ys"][0] and signlike(c)
                       and not (abs(c["box"][1] - s["ys"][0]) < .4 * G and abs(c["box"][3] - s["ys"][4]) < .4 * G) for c in r["parts"])  # 오선에 꼭 맞는 것은 박자표
            if left or s["sig"] != votes.most_common(1)[0][0] or len(votes) == 2 and len(set(votes.values())) == 1:
                out.append(dict(x=s["clef_end"] + G, y=s["ys"][2], staff=s["i"], text="조표를 확실히 읽지 못한 줄"))
    return out


def lonely(c, loose):
    """둘레에 음표가 아닌 다른 덩어리(글자 조각)가 없는가"""
    a, t, b, d = c["box"]
    return not any(e is not c and e["box"][0] < b + .8 * G and e["box"][2] > a - .8 * G and e["box"][1] < d + .7 * G and e["box"][3] > t - .7 * G
                   and e["kind"] is None for e in loose)


def wavy(c):
    a, t, b, d = c["box"]
    xs = [(p + q) / 2 for _, p, q in c["runs"]]
    turns = sum((xs[i] - xs[i - 4]) * (xs[i + 4] - xs[i]) < 0 for i in range(4, len(xs) - 4))
    return max(q - p for _, p, q in c["runs"]) < .6 * G and turns > (d - t) / G


def upright_stroke(c):
    """얇고 곧은 세로획의 길이 (쉼표의 비스듬한 획은 짧게 나온다)"""
    best, open_ = 0, {}
    last = None
    for y, p, q in c["runs"]:
        if last != y:
            last = y
            open_ = {k: v for k, v in open_.items() if v[1] >= y - 4}
        if q - p < .24 * G:
            x = (p + q) / 2
            hit = next((k for k in open_ if abs(k - x) <= 1.5), None)
            if hit is None:
                open_[x] = [y, y]
            else:
                open_[hit][1] = y
                best = max(best, y - open_[hit][0] + 1)
    return best / G


# ---------------------------------------------------------------- 온전한 머리 모양
def head_shapes(reads):
    """줄에 걸친(위아래가 깎이지 않은) 머리들의 평균 그림 → {종류: {dy: bytes(진하기)}}, 반지름, 실제 그림에서 얻은 종류들"""
    out, R, real = {}, round(1.25 * G), set()
    groups = defaultdict(list)
    for r in reads:
        for h in r["heads"]:
            h["type"] = ("whole" if not has_stem(r["rows"], h["x"], h["y"], r["thin"]) else "half") if h["hollow"] else "small" if h["size"] < 1 else "full"
            if h["k"] % 2 == 0 and all(o is h or abs(o["x"] - h["x"]) > 2 * G or abs(o["y"] - h["y"]) > .9 * G for o in r["heads"]):
                groups[h["type"]].append((r, h))
    for kind in ("full", "half", "whole", "small"):
        hs = groups[kind][:40]
        rx, ry = {"whole": (1.0, .58), "small": (.46, .4)}.get(kind, (.74, .6))
        grid = {}
        if len(hs) < {"full": 3, "small": 0}.get(kind, 12):  # 속이 빈 머리는 표본이 적으면 오선 자국이 남는다
            hs = []
        for dy in range(-round(.62 * G), round(.62 * G) + 1):
            total = [0] * (2 * R + 1)
            for r, h in hs:
                pg, x, y = r["pg"], round(h["x"]), head_y(r, h) + dy
                g = pg.gray[y * pg.stride + x - R:y * pg.stride + x + R + 1]
                own = r["rows"][y]
                near = own | own << 1 | own >> 1 | r["rows"][y - 1] | r["rows"][y + 1]
                for i in range(len(g)):
                    if near >> x - R + i & 1:
                        total[i] += 255 - g[i]
            line = bytearray(2 * R + 1)
            for i, v in enumerate(total):
                dx = i - R
                if not hs:
                    line[i] = drawn_head(kind, dx, dy)
                elif (dx / rx / G) ** 2 + (dy / ry / G) ** 2 <= 1:
                    v = v / len(hs)
                    line[i] = 0 if v < 40 else min(255, round((v - 40) * 1.25))
            grid[dy] = bytes(line)
        for dy in range(-2, 3):  # 가운데를 지나는 오선이 머리 양옆에 남긴 돌기를 뗀다
            a, b = grid[-4], grid[4]
            grid[dy] = bytes(v if any(q[max(0, i - 1):i + 2].strip(b"\0") for q in (a, b)) else 0 for i, v in enumerate(grid[dy]))
        if hs or kind != "small":
            out[kind] = grid
        if hs:
            real.add(kind)
    return out, R, real


def drawn_head(kind, dx, dy):
    """본보기가 모자랄 때 쓰는 기본 머리 모양"""
    def inside(a, b, deg, grow_=0):
        t = math.radians(deg)
        u, v = dx * math.cos(t) - dy * math.sin(t), dx * math.sin(t) + dy * math.cos(t)
        return (u / (a * G)) ** 2 + (v / (b * G)) ** 2 <= 1
    if kind == "whole":
        return 255 if inside(.86, .5, 0) and not inside(.42, .32, -55) else 0
    if kind == "half":
        return 255 if inside(.66, .46, 28) and not inside(.6, .22, 32) else 0
    return 255 if inside(.66, .46, 25) else 0


def head_y(r, h):
    s = r["staves"][h["staff"]]
    return round(s["ys"][4] - h["k"] * s["g"] / 2)


# ---------------------------------------------------------------- 쪽 다시 그리기
class Canvas:
    def __init__(self, r):
        self.r, self.pg = r, r["pg"]
        pg = self.pg
        self.w, self.h = pg.w, pg.h
        self.out = [bytearray(pg.gray[y * pg.stride:y * pg.stride + pg.w]) for y in range(pg.h)]
        n = Counter(pg.gray[:: 97])
        self.paper = max((v for v in n if v > 180), key=lambda v: n[v], default=255)
        self.white = bytes([self.paper]) * pg.w
        self.lines = {}
        for s in r["staves"]:
            for a, b in s["rows"]:
                for y in range(a - 2, b + 3):
                    row = sorted(pg.gray[y * pg.stride + s["x0"] + 5:y * pg.stride + s["x1"] - 5:7])
                    v = row[len(row) // 2]
                    if v < self.paper - 6:
                        self.lines[y] = (s["x0"], s["x1"], bytes(min(i, v) for i in range(256)))
        self.jobs = []
        self.fade = bytes(self.paper if v >= 243 and self.paper >= 250 else v for v in range(256))

    def lift(self, bits, dx=None, dy=0, keep=True, ledger=False):
        """점들을 지우고(나중에 dx·dy만큼 옮겨 다시 그릴 것으로) 적어 둔다. dx는 숫자나 x→이동량 함수."""
        wide = spread(bits)
        for y, v in spread(wide).items():
            if 0 <= y < self.h:
                for a, b in runs(v & ~wide.get(y, 0) & ~self.pg.ink[y] & mask(0, self.w - 1)):
                    if y not in self.lines:
                        self.out[y][a:b + 1] = self.out[y][a:b + 1].translate(self.fade)
        for y, v in wide.items():
            if 0 <= y < self.h:
                v &= ~(self.r["rows"][y] if ledger else self.pg.ink[y] & ~bits.get(y, 0))
                for a, b in runs(v & mask(0, self.w - 1)):
                    i = y * self.pg.stride
                    back_ = max(self.out[y][max(0, a - 2)], self.out[y][min(self.w - 1, b + 2)])  # 워터마크 위라면 그 색으로 메운다
                    self.out[y][a:b + 1] = bytes([back_]) * (b - a + 1) if 185 < back_ < self.paper else self.white[a:b + 1]
                    line = self.lines.get(y)
                    if line and a <= line[1] and b >= line[0]:
                        self.out[y][a:b + 1] = self.out[y][a:b + 1].translate(line[2])
                    if keep:
                        self.jobs.append((y, a, b, dx, dy))

    def wipe(self, y, a, b):
        self.lift({y: mask(a, b)}, keep=False, ledger=True)

    def rule(self, x0, x1, y0, y1):
        """그 네모 안의 오선을 잇는다."""
        for y in range(y0, y1 + 1):
            line = self.lines.get(y)
            if line:
                a, b = max(x0, line[0]), min(x1, line[1])
                self.out[y][a:b + 1] = self.out[y][a:b + 1].translate(line[2])

    def stamp(self, y, a, data):
        """어두운 쪽을 남기며 겹쳐 그린다."""
        if 0 <= y < self.h and a >= 0 and a + len(data) <= self.w:
            row = self.out[y]
            row[a:a + len(data)] = bytes(map(min, row[a:a + len(data)], data))

    def paint(self):
        g, st = self.pg.gray, self.pg.stride
        for y, a, b, dx, dy in self.jobs:
            data = g[y * st + a:y * st + b + 1]
            if callable(dx):
                p, q = round(a + dx(a)), round(b + dx(b))
                if q - p != b - a or abs(dx((a + b) / 2) - dx(a)) > .6:
                    data = bytes(data[max(0, min(b - a, i))] for i in back(dx, a, b, p, q))
                self.stamp(y + dy, p, data)
            else:
                self.stamp(y + dy, a + (dx or 0), data)

    def pixmap(self):
        return fitz.Pixmap(fitz.csGRAY, self.w, self.h, b"".join(self.out), False)


def back(fx, a, b, p, q):
    """옮긴 뒤의 칸 p~q마다 원본의 어느 칸(a 기준)에서 오는지"""
    x, out = a, []
    for t in range(p, q + 1):
        while x < b and x + fx(x) < t - .5:
            x += 1
        out.append(x - a)
    return out


def tidy_heads(r, bits, heads, shapes):
    """머리 자리에는 기둥만 남긴다. 머리는 나중에 온전한 모양으로 다시 얹는다(오선·덧줄과 겹쳐 깎이거나 토막이 붙은 것을 없앤다)."""
    tall = round(1.25 * G)
    if r["thin"] > .3:  # 굵은 덧줄은 음표에 붙어 따라온다. 위아래로 이어지는 기둥만 남기고 비운다
        old = dict(bits)
        for h in heads:
            st, x = r["staves"][h["staff"]], round(h["x"])
            zone = mask(x - round(1.5 * G), x + round(1.5 * G))
            for m in list(range(-14, 0, 2)) + list(range(10, 24, 2)):
                if h["k"] <= m < 0 or 8 < m <= h["k"]:
                    mid = round(st["ys"][4] - m * st["g"] / 2)
                    for y in range(mid - 6, mid + 7):
                        if y in bits:
                            bits[y] &= ~zone | old.get(mid - 9, 0) & old.get(mid + 9, 0) | (old.get(mid + 9, 0) | old.get(mid - 9, 0)) & old.get(mid - 7, 0) & old.get(mid + 7, 0)
    for h in heads:
        if h["type"] not in shapes[0]:
            continue
        x, y0, size = round(h["x"]), head_y(r, h), h["size"]
        reach, rise = round((1.12 if h["type"] == "whole" else .86) * G * size), round((.75 if r["thin"] > .3 else .56) * G * size)
        zone = mask(x - reach, x + reach)
        stem = {-1: 0, 1: 0}
        for up in (-1, 1):  # 머리 가운데에서 위나 아래로 길게 이어지는 가는 획
            v = zone
            for q in range(y0 + up * 3, y0 + up * (3 + tall), up):
                v &= bits.get(q, 0)
            for a, b in runs(v):
                if b - a < .3 * G:
                    stem[up] |= mask(a, b)
        for y in range(y0 - rise, y0 + rise + 1):
            if y in bits:
                bits[y] &= ~zone | (stem[-1] if y < y0 else stem[1] if y > y0 else stem[-1] | stem[1])
        if not -1 <= h["k"] <= 9:  # 머리 양옆에 붙어 남은 덧줄 끝
            for y in range(y0 - rise - 2, y0 + rise + 3):
                if y in bits:
                    for a, b in runs(bits[y] & mask(x - round(1.4 * G), x + round(1.4 * G)) & ~zone):
                        if not (bits.get(y - 5, 0) | bits.get(y + 5, 0)) & mask(a, b):
                            bits[y] &= ~mask(a, b)


def fill_slits(bits, ink, staves):
    """빔 가장자리가 오선과 겹쳐 생긴 가는 흰 틈을 메운다."""
    for s in staves:
        for a, b in s["rows"]:
            for y in range(a - 1, b + 2):
                up = bits.get(y - 1, 0) | bits.get(y - 2, 0) | bits.get(y - 3, 0)
                down = bits.get(y + 1, 0) | bits.get(y + 2, 0) | bits.get(y + 3, 0)
                v = up & down & ink[y]
                if v:
                    bits[y] = bits.get(y, 0) | v
    return bits


def bridge_curves(r, curves):
    """오선과 겹쳐 끊긴 이음줄 토막 사이를 잇는 점들 → [(bits, 보표)]"""
    out = []
    ends = []
    for c in curves:
        a, t, b, d = c["box"]
        for x, side in ((a, 0), (b, 1)):
            ys = [y for y, p, q in c["runs"] if p <= x + 1 and q >= x - 1]
            ends.append((x, min(ys), max(ys), side, c))
    for x1, t1, d1, s1, c1 in ends:
        if s1 != 1:
            continue
        near = [e for e in ends if e[3] == 0 and e[4] is not c1 and 0 < e[0] - x1 < 2.6 * G and abs((e[1] + e[2]) / 2 - (t1 + d1) / 2) < .4 * G]
        if not near:
            continue
        x2, t2, d2, _, c2 = min(near, key=lambda e: e[0] - x1)
        rows = r["staves"][c1["move"]]["rows"]
        if not any(a - 3 <= y <= b + 3 for a, b in rows for y in ((t1 + d1) / 2, (t2 + d2) / 2)):
            continue
        bits = defaultdict(int)
        for x in range(x1, x2 + 1):
            f = (x - x1) / max(1, x2 - x1)
            m, half = (t1 + d1) / 2 + f * ((t2 + d2) - (t1 + d1)) / 2, max(1, (min(d1 - t1, d2 - t2)) / 2)
            for y in range(round(m - half), round(m + half) + 1):
                bits[y] |= 1 << x
        out.append((bits, c1["move"]))
    return out


def systems_of(r):
    """마디선이 함께 꿰는 보표 묶음 → [[보표 번호]]"""
    up = list(range(len(r["staves"])))
    for a, b, t, d in r["bars"]:
        inside = [s["i"] for s in r["staves"] if s["ys"][0] > t - 5 and s["ys"][4] < d + 5]
        for i in inside[1:]:
            up[i] = min(up[i], up[inside[0]])
    out = defaultdict(list)
    for i, u in enumerate(up):
        while up[u] != u:
            u = up[u]
        out[u].append(i)
    return list(out.values())


def staves_hit(c, sts):
    return any(c["box"][3] > s["ys"][0] and c["box"][1] < s["ys"][4] for s in sts)


def make_zones(r, stat):
    """새 조표가 길어지면 그 마디의 빈틈을 줄여 자리를 만든다 → [(묶음, x0, x1, fx)]"""
    zones = []
    for group in systems_of(r):
        sts = [r["staves"][i] for i in group]
        spots = defaultdict(list)
        for s in sts:
            if s["clef_end"] is not None and not s["implied"]:
                spots["start"].append((s, s["sig_x"], s["new"], 0))
            for c in s["changes"]:
                spots[round(c["x"] / (2 * G))].append((s, c["x"], c["new"], c["cancel"]))
        for spot in spots.values():
            sx = min(q[1] for q in spot)
            want = sx + max(sig_width(f, c) for _, _, f, c in spot) + .7 * G
            first = min([h["x"] for h in r["heads"] if h["staff"] in group and h["x"] > sx] + [c["box"][0] for c in r["parts"] if c["kind"] is None and
                        c["staff"] in group and c["box"][0] > sx + G and staves_hit(c, sts) and c["box"][3] - c["box"][1] > G], default=0)
            near = [q for q in r["bars"] if sx + .5 * G < q[0] < first and q[0] < sx + 9 * G and any(q[2] < s["ys"][2] < q[3] for s in sts)]
            bar = min([a for a, b, t, d in r["bars"] if a > max([sx + 2.5 * G] + [q[0] + G for q in near]) and any(t < s["ys"][2] < d for s in sts)] + [min(s["x1"] for s in sts)])
            col = [(q[0], q[1]) for q in near]
            for s in sts:
                for c in r["parts"]:
                    if c["staff"] != s["i"] or c["kind"] in ("sig", "clef", "curve"):
                        continue
                    a, t, b, d = c["box"]
                    if c["heads"]:
                        col += [(h["x"] - .7 * G, h["x"] + .75 * G) for h in c["heads"]]
                    elif d > s["ys"][0] - .5 * G and t < s["ys"][4] + .5 * G and b - a < 4 * G:
                        col.append((a, b))
            blocks = []
            for a, b in sorted(q for q in col if sx - 2 < q[0] < bar - 1):
                if blocks and a < blocks[-1][1] + .25 * G:
                    blocks[-1][1] = max(b, blocks[-1][1])
                else:
                    blocks.append([a, b])
            if not blocks:
                if want > bar:
                    stat["tight"] += 1
                continue
            need = want - blocks[0][0]
            if need <= 0:
                continue
            gaps = [max(0, e - q[1]) for q, e in zip(blocks, [q[0] for q in blocks[1:]] + [bar])]
            k = max(.25, 1 - need / (sum(gaps) or 1))
            shift = (1 - k) * sum(gaps)
            if shift < need - .4 * G:
                stat["tight"] += 1
            knots = [(sx - 1, shift)]
            for (a, b), gap in zip(blocks, gaps):
                knots += [(a - 2, shift), (b + 2, shift)]
                shift -= gap * (1 - k)
            knots.append((bar - 3, 0))

            def fx(x, kn=knots):
                if x <= kn[0][0] or x >= kn[-1][0]:
                    return 0
                for (x0, d0), (x1, d1) in zip(kn, kn[1:]):
                    if x0 <= x <= x1:
                        return round(d0 + (d1 - d0) * (x - x0) / max(x1 - x0, 1e-6))
                return 0

            zones.append((set(group), sx, bar, fx))
    return zones


def chord_edits(r, chords, go, plan, cmds):
    """코드의 근음(과 ♯·♭, 베이스음)만 새로 쓰고 꼬리(m7 등)는 그림째 민다. go에 이동량을 적고, 지울 덩어리들의 id를 돌려준다."""
    gone = set()
    H = r["pg"].h
    common = Counter(c["font"] for c in chords).most_common(1)
    for c in sorted(chords, key=lambda c: c["x"]):
        below = [s for s in r["staves"] if s["ys"][0] > c["base"]]
        s = min(below, key=lambda s: s["ys"][0])
        L, change = plan(s["i"], c["x"])
        names = (L % 7, sig_at(s, c["x"]) + change < 0)
        m, font, cap = c["m"], {"jazz": "hebo", "music": "helv"}.get(common[0][0], common[0][0]), c["cap"]
        size = cap / CAPS[font]
        first = go.get(id(c["glyphs"][0]["parts"][0]), [0, 0])
        dx, dy = (first[0](c["x"]) if callable(first[0]) else first[0]), first[1]
        c["new"] = ""
        push = 0  # 글자 폭이 달라져 뒤가 밀리는 양

        def write(old, old_acc, name):
            nonlocal push
            glyphs = [old] + ([old_acc] if old_acc else [])
            a, end = old["box"][0], glyphs[-1]["box"][2]
            for g in glyphs:
                gone.update(id(q) for q in g["parts"])
            x = a + dx + push
            bear = fitz.get_text_length(name[0], fontname=font, fontsize=size) * .06
            cmds.append(("text", x - bear, H - c["base"] - dy - 1, font, size, name[0]))
            x += fitz.get_text_length(name[0], fontname=font, fontsize=size) - bear
            if len(name) > 1:
                g = cap * .36
                sign = 1 if name[1] == "#" else -1
                mark, w = draw_acc(sign, x + .04 * cap, H - c["base"] - dy + cap * (.62 if sign > 0 else .5), g)
                cmds.append(mark)
                x += w + .1 * cap
            push = x - dx - (end + .06 * cap)

        root = shift_note(m.group(1) + m.group(2), r["n"], names)
        write(c["root"], c["acc"], root)
        for g in c["glyphs"]:
            if g is c["root"] or g is c["acc"] or g is c["bass_acc"]:
                continue
            if g is c["bass"]:
                write(g, c["bass_acc"], shift_note(m.group(4) + m.group(5), r["n"], names))
                continue
            for q in g["parts"]:
                go[id(q)] = [round(dx + push), dy]
        c["new"] = root + m.group(3) + ("/" + shift_note(m.group(4) + m.group(5), r["n"], names) if m.group(4) else "")
    return gone


def text_rows(r, rest, occ, zones):
    """보표 위의 코드·8va, 아래의 가사 줄이 옮긴 음표와 겹치면 줄째 비킨다 → [(덩어리, dy)]"""
    out, busy = [], defaultdict(int)
    for c in rest:
        for y, a, b in c["runs"]:
            busy[y] |= mask(a, b)
    for s in r["staves"]:
        for up in (-1, 1):
            mine = [c for c in rest if c["staff"] == s["i"] and c["box"][3] - c["box"][1] < (5.2 if r["thin"] > .3 else 3) * G and
                    (c["box"][3] < s["ys"][0] - 2 if up < 0 else c["box"][1] > s["ys"][4] + 2)]
            rows = []
            for c in sorted(mine, key=lambda c: c["box"][1]):
                row = next((w for w in rows if c["box"][1] < w[1] - 1 and c["box"][3] > w[0] + 1), None)
                if row:
                    row[0], row[1] = min(row[0], c["box"][1]), max(row[1], c["box"][3])
                    row[2].append(c)
                else:
                    rows.append([c["box"][1], c["box"][3], [c]])
            for t, d, cs in rows:
                own = defaultdict(int)
                for c in cs:
                    dx = next((z[3](c["box"][0]) for z in zones if s["i"] in z[0] and z[1] < c["box"][0] < z[2]), 0)
                    for y, a, b in c["runs"]:
                        own[y] |= mask(a + dx, b + dx)
                room = defaultdict(int)  # 바뀐 이름이 넓어질 수 있어(G→D♭) 둘레에 여유를 둔다
                for y, v in own.items():
                    v = grow(v, G) | v >> 3
                    for q in range(y - 3, y + 4):
                        room[q] |= v
                hit = lambda k: any(v & occ.get(y + k, 0) for y, v in room.items())
                if not hit(0):
                    continue
                ids = {id(c) for c in cs}
                others = defaultdict(int)
                for c in rest:
                    if id(c) not in ids and c["box"][3] > t - 5 * G and c["box"][1] < d + 5 * G:
                        for y, a, b in c["runs"]:
                            others[y] |= mask(a, b)
                for k in range(2, 4 * G, 2):
                    k *= up
                    if t + k < 2 or d + k > r["pg"].h - 3 or any(v & others.get(y + k, 0) for y, v in own.items()):
                        break
                    if not hit(k):
                        out += [(c, k) for c in cs]
                        break
    return out


def sig_width(f, cancel):
    return (abs(f) * ADV[1 if f > 0 else -1] + (abs(cancel) * .72 + .3 if cancel else 0)) * G


def transpose_page(r, n, shapes=None):
    """읽은 쪽 r을 옮겨 그린다. → (그림, 벡터 명령, 통계 dict, issues, 옮긴 음표 자리, 코드들)"""
    pg, staves, parts, heads = r["pg"], r["staves"], r["parts"], r["heads"]
    r["n"] = n
    stat, cmds = Counter(), []
    issues = sort_parts(r)
    shapes = shapes or head_shapes([r])
    chords, lost = find_image_chords(r)
    issues += [dict(x=x, y=y, staff=0, text="읽지 못한 코드") for x, y in lost]
    cv = Canvas(r)
    H = pg.h
    for s in staves:
        clef = s["clefs"][0]["sym"] if s["clefs"] else None
        s["base"] = CLEF.get(clef, CLEF["&"])
        s["sig_x"] = min([parts[i]["box"][0] for i in s["sigparts"]] + ([s["clef_end"] + .55 * G] if s["clef_end"] is not None else []), default=s["x0"])
        s["new"] = before = s["sig"] + choose_interval(s["sig"], n)[1]
        for c in s["changes"]:
            c["new"] = c["sig"] + choose_interval(c["sig"], n)[1]
            c["cancel"] = before if c["new"] == 0 or before * c["new"] < 0 else 0
            before = c["new"]
        if any(abs(q["new"]) > 7 for q in [s] + s["changes"]):
            raise Unsupported("조표가 너무 많아짐")
    zones = make_zones(r, stat)

    def plan(i, x):
        """그 자리의 조표로 정한 (음이름 칸수, 조표 변화)"""
        return choose_interval(sig_at(staves[i], x), n)

    def step(i, x):
        return round(staves[i]["g"] * plan(i, x)[0] / 2)

    def fx_at(staff, x0, x1):
        """그 자리에 걸친 자리 만들기 함수 (없으면 None)"""
        fs = [z[3] for z in zones if staff in z[0] and x1 > z[1] and x0 < z[2]]
        if not fs:
            return None
        return fs[0] if len(fs) == 1 else lambda x: sum(f(x) for f in fs)

    # 1) 덧줄과 바뀔 기호를 지운다
    for h in heads:
        s = staves[h["staff"]]
        for m in list(range(-14, 0, 2)) + list(range(10, 24, 2)):
            if h["k"] <= m < 0 or 8 < m <= h["k"]:
                y = round(s["ys"][4] - m * s["g"] / 2)
                x, reach, near = round(h["x"]), round(1.35 * G), 8 if r["thin"] > .3 else 4  # 굵은 악보는 덧줄도 굵다
                found = [(q, a, b) for q in range(max(y - near, 0), min(y + near + 1, H)) for a, b in runs(pg.ink[q] & ~r["rows"][q] & mask(x - reach, x + reach))]
                if found:
                    a, b = min(f[1] for f in found) - 2, max(f[2] for f in found) + 2
                    for q in range(min(f[0] for f in found) - 2, max(f[0] for f in found) + 3):
                        cv.wipe(q, a, b)
    # 2) 움직이는 덩어리
    moving = [c for c in parts if c.get("move") is not None]
    taken = defaultdict(int)
    for c in moving:
        bits = bits_of(c)
        for y, v in bits.items():
            taken[y] |= v
        if c["kind"] == "note" and not c["heads"]:  # 깎여 떨어진 머리 조각은 지우고 온전한 머리로 메운다
            cv.lift(bits, keep=False)
            continue
        if c["heads"]:
            tidy = fill_slits(dict(bits), pg.ink, staves)
            tidy_heads(r, tidy, c["heads"], shapes)
            gone = {y: v & ~tidy.get(y, 0) for y, v in bits.items() if v & ~tidy.get(y, 0)}
            cv.lift(gone, keep=False)
            bits = tidy
        at = c["heads"][0]["x"] if c["heads"] else (c["box"][0] + c["box"][2]) / 2
        dy = -step(c["move"], at)
        if c["kind"] == "dot" and plan(c["move"], at)[0] % 2:  # 점은 늘 칸에 놓인다
            half = round(staves[c["move"]]["g"] / 2)
            q = c["of"]
            on_line = q["k"] % 2 == 0
            rel = round(((c["box"][1] + c["box"][3]) / 2 - q["y"]) / half)  # 줄에 걸친 음의 점은 위(-1)나 아래(+1) 칸
            dy += -rel * half if on_line else -half
        fx = fx_at(c["move"], c["box"][0], c["box"][2])
        if fx and c["box"][2] - c["box"][0] < 1.6 * G:
            fx = fx(c["heads"][0]["x"] if c["heads"] else c["of"]["x"] if c["kind"] == "dot" else (c["box"][0] + c["box"][2]) / 2)
        cv.lift(bits, fx, dy)
    for h in heads:
        if h["hollow"]:  # 흰 음표 속에 가려져 있던 오선
            cv.rule(round(h["x"] - G), round(h["x"] + G), round(h["y"] - .6 * G), round(h["y"] + .6 * G))
    extra = bridge_curves(r, [c for c in moving if c["kind"] == "curve"])
    # 3) 음표는 아니지만 비켜야 하는 것: 자리 만들기(옆으로), 올라온 음표와 부딪히는 코드·8va 줄(위아래로)
    occ = defaultdict(int)
    for y, a, b, dx, dy in cv.jobs:
        q = a + (dx(a) if callable(dx) else dx or 0)
        occ[y + dy] |= mask(q - 2, q + b - a + 2)
    for h in heads:
        y = head_y(r, h) - step(h["staff"], h["x"])
        for q in range(y - round(.6 * G), y + round(.6 * G) + 1):
            occ[q] |= mask(round(h["x"] - .8 * G), round(h["x"] + .8 * G))
    signs = {i for g in r["accs"] for i in [g["part"]] + g.get("more", [])}
    rest = [c for i, c in enumerate(parts) if c["runs"] and c.get("move") is None and c["kind"] not in ("sig", "clef") and i not in signs and c["box"][0] > staves[c["staff"]]["x0"] - 2 * G]
    go = {id(c): [0, 0] for c in rest}
    for c, up in text_rows(r, rest, occ, zones):
        go[id(c)][1] = up
    for group, x0, x1, fx in zones:
        words = []
        for c in sorted((c for c in rest if c["staff"] in group and x0 - 2.5 * G < (c["box"][0] + c["box"][2]) / 2 < x1), key=lambda c: c["box"][0]):
            a, t, b, d = c["box"]
            word = next((w for w in words if a - w[2] < .55 * G and t < w[3] + 2 and d > w[1] - 2), None)
            if word and b - a < 9 * G:
                word[:4] = min(a, word[0]), min(t, word[1]), max(b, word[2]), max(d, word[3])
                word[4].append(c)
            else:
                words.append([a, t, b, d, [c]])
        for a, t, b, d, cs in words:
            if b < x0 or a < x0 and b - a < G:
                continue
            move = fx(max(a + min(4, (b - a) / 2), x0)) if b - a < 9 * G else fx
            for c in cs:
                go[id(c)][0] = move
    named = chord_edits(r, chords, go, plan, cmds)
    stat["chords"] += len(chords)
    for c in rest:
        dx, dy = go[id(c)]
        if id(c) in named:
            cv.lift(bits_of(c), keep=False)
            continue
        if not (dx or dy):
            continue
        a, t, b, d = c["box"]
        s = staves[c["staff"]]
        bits = bits_of(c)
        if s["ys"][0] - G < (t + d) / 2 < s["ys"][4] + G and b - a < 4 * G:  # 오선에 깎인 부분까지 원본에서 되찾는다
            for y in range(max(t - 3, 0), min(d + 4, H)):
                bits[y] |= pg.ink[y] & mask(a - 1, b + 1) & ~taken.get(y, 0)
        cv.lift(bits, dx, dy)
    bars = []
    for a, b, t, d in r["bars"]:
        x = a
        for group, x0, x1, fx in zones:
            if x0 < a < x1 - 4 and any(t < staves[i]["ys"][2] < d for i in group):
                x = a + fx(a)
        if x != a:
            cv.lift({y: mask(a, b) & pg.ink[y] for y in range(max(t, 0), min(d + 1, H))}, keep=False)
        bars.append((a, b, t, d, x))
    # 4) 조표·임시표 (옛것을 지우고 새로 그린다)
    draw = lambda kind, x, y, size=1: cmds.append(draw_acc(kind, x, H - y, G * size)[0])  # 그림의 점 단위 (put이 쪽 크기로 맞춘다)
    for s in staves:
        for i in s["sigparts"] + [i for c in s["changes"] for i in c["parts"]]:
            cv.lift(bits_of(parts[i]), keep=False)
        spots = [(s["sig_x"], s["new"], 0)] if s["clef_end"] is not None and not s["implied"] else []
        spots += [(c["x"], c["new"], c["cancel"]) for c in s["changes"]]
        for x, f, cancel in spots:
            off, tight = s["base"][0], 1
            if x > s["x0"] + 12 * G:
                room = min([q["x"] - .7 * G for q in heads if q["staff"] == s["i"] and q["x"] > x] + [s["x1"] - .2 * G]) - x
                if cancel and f and sig_width(f, cancel) > room:
                    cancel = 0
                tight = max(.6, min(1, room / max(1, sig_width(f, cancel))))
            for kind, count, adv in ((0, cancel, .72), (1 if f > 0 else -1, f, ADV[1 if f > 0 else -1])):
                for k in SIG[1 if count > 0 else -1][:abs(count)]:
                    draw(kind, x, s["ys"][4] - (k + off) * s["g"] / 2)
                    x += adv * G * tight
                if kind == 0 and count:
                    x += .3 * G
    for g in r["accs"]:
        for i in [g["part"]] + g.get("more", []):
            cv.lift(bits_of(parts[i]), keep=False)
        s, h = staves[g["staff"]], g["head"]
        clef = CLEF.get(([c["sym"] for c in s["clefs"] if c["x"] < h["x"]] or ["&"])[-1], CLEF["&"])
        letter = clef[1] + h["k"]
        old = sig_at(s, h["x"])
        L, change = plan(g["staff"], h["x"])
        new = sig_alter(old + change, letter + L) + ALTER[g["sym"]] - sig_alter(old, letter)
        fx = fx_at(g["staff"], h["x"], h["x"])
        dx = fx(h["x"]) if fx else 0
        y = s["ys"][4] - (h["k"] + L) * s["g"] / 2
        if abs(new) > 2:
            issues.append(dict(x=h["x"], y=h["y"], staff=g["staff"], text="겹겹이 붙는 임시표"))
            continue
        width = draw_acc(new, 0, 0, G * g["size"])[1]
        draw(new, g["x1"] - width + dx, y, g["size"])
        g["new"], g["y2"] = new, y
        stat["accs"] += 1
    # 5) 옮긴 그림을 얹고, 깎인 머리를 메우고, 덧줄을 긋는다
    cv.paint()
    for a, b, t, d, x in bars:  # 붙임줄과 겹쳐 지워진 마디선을 되살린다
        for y in range(max(t, 0), min(d + 1, H)):
            cv.stamp(y, x, pg.gray[y * pg.stride + a:y * pg.stride + b + 1])
    for bits, st in extra:
        fx = fx_at(st, 0, pg.w)
        for y, v in bits.items():
            for a, b in runs(v):
                cv.stamp(y - step(st, a), a + (fx(a) if fx else 0), bytes(b - a + 1))
    marks, ledgers = [], set()
    R = shapes[1]
    for h in heads:
        s = staves[h["staff"]]
        fx = fx_at(h["staff"], h["x"], h["x"])
        x, y = round(h["x"]) + (fx(h["x"]) if fx else 0), head_y(r, h) - step(h["staff"], h["x"])
        shape = shapes[0].get(h["type"])
        if shape:
            for dy, line in shape.items():
                cv.stamp(y + dy, x - R, bytes(255 - v for v in line))
        k = h["k"] + plan(h["staff"], h["x"])[0]
        for m in list(range(-24, 0, 2)) + list(range(10, 34, 2)):
            if k <= m < 0 or 8 < m <= k:
                ledgers.add((h["staff"], m, x, h["type"]))
        marks.append((x, y))
        stat["notes"] += 1
    for i, m, x, kind in ledgers:
        s = staves[i]
        y = s["ys"][4] - m * s["g"] / 2
        half = (1.2 if kind == "whole" else .62 if kind == "small" else .98) * G
        t = max(1.0, sum(b - a + 1 for a, b in s["rows"]) / 5)
        cmds.append("%.2f %.2f %.2f %.2f re f" % (x - half, H - y - t / 2 - .5, 2 * half, t))
    stat["staves"] = len(staves)
    return cv.pixmap(), cmds, stat, issues, marks, chords


# ---------------------------------------------------------------- 문서
def is_image_page(page):
    """글자 없이 큰 그림만 있는 쪽"""
    area = abs(page.rect)
    big = [i for i in page.get_image_info() if abs(fitz.Rect(i["bbox"]) & page.rect) > .4 * area]
    return bool(big)


def upright(src, i):
    """돌려졌거나 잘렸거나 기울었거나 그림이 작은 쪽은 읽기 좋은 한 쪽짜리 문서로 바꾼다."""
    page = src[i]
    tilt = skew(page) if is_image_page(page) else 0
    if not tilt and page.rotation == 0 and tuple(page.mediabox)[:2] == (0, 0) and page.cropbox == page.mediabox:
        big = enlarge(page) if is_image_page(page) else None
        if big:
            big.set_metadata(dict(keywords="enlarged"))
        return big
    w, h, z = page.rect.width, page.rect.height, 300 / 72
    doc = fitz.open()
    new = doc.new_page(width=w, height=h)
    m = fitz.Matrix(z, z).prerotate(-tilt)
    pix = page.get_pixmap(matrix=m, colorspace=fitz.csGRAY, annots=False)
    mid = fitz.Point(w / 2, h / 2) * m  # 쪽 한가운데가 그대로 한가운데에 오게 놓는다
    new.insert_image(fitz.Rect(pix.irect) / z + (w / 2 - mid.x / z, h / 2 - mid.y / z) * 2, stream=pix.tobytes("jpg", jpg_quality=92))
    return doc


def too_small(fixed, r):
    """키워서 읽은 작은 그림인데 획이 가는 악보인가 (음표를 많이 놓친다)"""
    return bool(fixed and r and fixed.metadata.get("keywords") == "enlarged" and r["thin"] < .3)


def dots_per_gap(page, gap):
    """원본 그림에서 오선 한 칸이 몇 점인가 (gap: 쪽에서의 칸 높이 pt)"""
    big = max(page.get_image_info(), key=lambda i: abs(fitz.Rect(i["bbox"])), default=None)
    return gap * big["width"] / fitz.Rect(big["bbox"]).width if big else 99


def main_sig(reads):
    """곡의 시작 조표: 첫 보표들의 다수결"""
    votes = Counter(s["sig"] for r in reads if r for s in r["staves"][:4] if s["clef_end"] is not None)
    return votes.most_common(1)[0][0] if votes else None


def look_images(src):
    """올린 직후: 오선이 있는 첫 쪽만 읽어 본다. → dict(sig, staves, tabs) 또는 None(그림 악보가 아니거나 오선을 못 찾음)"""
    doc = fitz.open(src)
    seen = 0
    for i in range(doc.page_count):
        if not is_image_page(doc[i]):
            continue
        fixed = upright(doc, i)
        page = fixed[0] if fixed else doc[i]
        got = load(page)
        if got:
            six, four = got[0].tabs
            if six or four > len(got[1]) / 2:
                return dict(sig=None, staves=len(got[1]), tabs=True)
            r = read_page(page)
            small = bool(fixed) and fixed.metadata.get("keywords") == "enlarged"
            sig = main_sig([r])
            if sig is not None and r["heads"]:
                return dict(sig=sig, staves=len(r["staves"]), tabs=False, bold=small and not too_small(fixed, r), dots=round(dots_per_gap(doc[i], G / r["scale"]), 1), tilt=round(abs(skew(doc[i])), 2))
        elif got is None and load_tabs(page):
            return dict(sig=None, staves=0, tabs=True)
        seen += 1
        if seen == 3:
            break
    return None


def load_tabs(page):
    """오선 없이 타브만 있는 쪽인가"""
    return bool(sum(render(page, 300 / 72)[0].tabs))


def transpose_images(src, dst, n, marked=None, progress=None):
    """src의 그림 악보를 n반음 옮겨 dst에 저장한다. 메모리를 아끼려고 한 쪽씩 읽고 그린다.

    marked: 확인할 곳을 표시한 사본을 둘 자리(확인할 곳이 있을 때만 만든다). progress(끝난 쪽, 전체 쪽)
    → dict(notes, sig, chords, names, issues, …)
    """
    doc = fitz.open(src)
    count = doc.page_count
    total, issues, names, order, unread, expect = Counter(), [], {}, [], [], []
    sig = shapes = None
    for i in range(count):
        fixed = upright(doc, i)
        if fixed:
            doc.delete_page(i)
            doc.insert_pdf(fixed, start_at=i)
        r = read_page(doc[i])
        if too_small(fixed, r):
            r = None
        if progress:
            progress(i + .5, count)
        if not r:
            unread.append(i + 1)
            expect.append(None)
            continue
        if any(c["sym"] is None for s in r["staves"] for c in s["clefs"]):
            raise Unsupported("가온음자리표")
        if sig is None:
            sig = main_sig([r])
        for s in r["staves"]:
            if s["clef_end"] is None:
                issues.append(dict(page=i + 1, x=s["x0"], y=s["ys"][2], text="음자리표를 읽지 못한 줄", scale=r["scale"]))
        mine = head_shapes([r])
        if shapes:  # 이 쪽에 드문 머리는 앞쪽에서 얻은 모양을 쓴다
            mine = ({**shapes[0], **{k: v for k, v in mine[0].items() if k in mine[2] or k not in shapes[2]}}, mine[1], mine[2] | shapes[2])
        shapes = mine
        pix, cmds, stat, bad, marks, chords = transpose_page(r, n, shapes)
        total.update(stat)
        issues += [dict(q, page=i + 1, scale=r["scale"]) for q in bad]
        for c in sorted(chords, key=lambda c: (round(c["base"] / G), c["x"])):
            names[c["name"]] = c["new"]
            order.append(c["name"])
        expect.append((marks, [(g["new"], g["head"]["x"], g["y2"]) for g in r["accs"] if "new" in g]))
        put(doc, doc[i], pix, cmds)
        if progress:
            progress(i + 1, count)
    if sig is None:
        raise Unsupported("음자리표를 찾지 못함")
    doc.save(dst, garbage=3, deflate=True)
    if marked and issues:
        for i in {q["page"] for q in issues}:
            shape = doc[i - 1].new_shape()
            for q in issues:
                if q["page"] == i:
                    shape.draw_circle((q["x"] / q["scale"], q["y"] / q["scale"]), G / q["scale"] * 1.6)
            shape.finish(color=(.9, .1, .1), width=1)
            shape.commit()
        doc.save(marked, garbage=3, deflate=True)
    L, change = choose_interval(sig, n)
    return dict(notes=total["notes"], accs=total["accs"], chords=total["chords"], names=names, order=order, expect=expect, tight=total["tight"],
                L=L, sig=(sig, sig + change), issues=issues, pages=unread)


def put(doc, page, pix, cmds):
    """쪽 내용을 새 그림과 벡터 기호로 바꾼다 (주석은 그대로)."""
    words, cmds = [c for c in cmds if isinstance(c, tuple)], [c for c in cmds if not isinstance(c, tuple)]
    page.clean_contents()
    xref = page.get_contents()[0]
    doc.update_stream(xref, b" ")
    page.set_contents(xref)
    page.insert_image(page.rect, keep_proportion=False, stream=pix.tobytes("jpg", jpg_quality=80))
    more = doc.get_new_xref()
    doc.update_object(more, "<<>>")
    doc.update_stream(more, ("q %.6f 0 0 %.6f 0 0 cm 0 g\n" % (page.rect.width / pix.width, page.rect.height / pix.height) + "\n".join(cmds) + "\nQ").encode())
    refs = page.get_contents() + [more]
    doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in refs) + "]")
    kx, ky = page.rect.width / pix.width, page.rect.height / pix.height
    for _, x, y, font, size, text in words:
        page.insert_text((x * kx, (pix.height - y) * ky), text, fontname=font, fontsize=size * ky)
