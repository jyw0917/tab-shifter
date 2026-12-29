"""그림으로만 된 오선 악보 읽기 (선명하고 반듯한 그림). 넘파이 없이, 한 줄을 큰 정수 하나(비트 = 점)로 다뤄 휴대폰 브라우저에서도 빠르다.

순서: 오선 찾기 → 오선 간격이 20점이 되게 다시 그리기 → 오선·마디선·덧줄 지우기 → 음표 머리 → 이어진 덩어리 → 임시표·점·음자리표·조표
"""
import math
import re
from collections import defaultdict
from types import SimpleNamespace

import fitz

G = 20  # 맞춰 읽는 오선 간격(점)
INK = 128
RUN = re.compile("1+")
FAINT = 190  # 오선이 아주 가늘어 흐리게 그려진 그림


def runs(v):
    """정수 한 줄 → 검은 토막 [(x0, x1)]"""
    if not v:
        return []
    low = (v & -v).bit_length() - 1
    return [(m.start() + low, m.end() + low - 1) for m in RUN.finditer(bin(v >> low)[:1:-1])]


def mask(a, b):
    """x가 a~b인 비트"""
    a = max(a, 0)
    return ((1 << (b - a + 1)) - 1) << a if b >= a else 0


def shrink(v, n):
    """bit x가 남으려면 x~x+n-1이 모두 검어야 한다."""
    have = 1
    while have < n and v:
        step = min(have, n - have)
        v &= v >> step
        have += step
    return v


def grow(v, n):
    """shrink의 반대: 점마다 오른쪽으로 n칸이 되게 늘린다."""
    have = 1
    while have < n:
        step = min(have, n - have)
        v |= v << step
        have += step
    return v


class Page:
    """한 쪽을 읽은 결과. rows[y] = 그 줄의 검은 점."""

    def __init__(self, pix, ink=INK):
        self.w, self.h, self.gray, self.stride = pix.width, pix.height, pix.samples, pix.stride
        t = self.gray.translate(bytes(49 if v < ink else 48 for v in range(256)))
        self.ink = [int(t[y * self.stride:y * self.stride + self.w][::-1], 2) for y in range(self.h)]


def find_lines(pg):
    """오선 → [dict(ys 다섯 줄 가운데, rows 줄마다 (위, 아래), g, x0, x1)]"""
    need, rows = pg.w * 0.2, []
    for y, v in enumerate(pg.ink):
        if v.bit_count() > need:
            r = max(runs(v), key=lambda q: q[1] - q[0])
            if r[1] - r[0] > need:
                rows.append((y, *r))
    lines = []
    for y, a, b in rows:
        if lines and y - lines[-1][1] <= 1:
            lines[-1][1] = y
            lines[-1][2] = min(a, lines[-1][2])
            lines[-1][3] = max(b, lines[-1][3])
        else:
            lines.append([y, y, a, b])
    pg.tabs = [0, 0]  # 여섯 줄(기타) 타브 수, 네 줄(베이스) 타브 수
    mid = [(a + b) / 2 for a, b, _, _ in lines]
    for k in range(len(lines) - 3):
        g = (mid[k + 3] - mid[k]) / 3
        if g > 5 and all(abs(mid[q + 1] - mid[q] - g) < g * .15 for q in range(k, k + 3)) and (k == 0 or mid[k] - mid[k - 1] > 1.5 * g) \
                and (k + 4 == len(lines) or mid[k + 4] - mid[k + 3] > 1.5 * g):
            pg.tabs[1] += 1
    out, k = [], 0
    while k + 4 < len(lines):
        five = lines[k:k + 5]
        c = [(a + b) / 2 for a, b, _, _ in five]
        gaps = [q - p for p, q in zip(c, c[1:])]
        g = (c[4] - c[0]) / 4
        if k + 5 < len(lines) and abs(lines[k + 5][0] + lines[k + 5][1] - 2 * c[4] - 2 * g) < g * .3 and max(gaps) - min(gaps) < g * .15:
            n = 5  # 같은 간격으로 여섯 줄 이상이면 타브
            while k + n < len(lines) and abs((lines[k + n][0] + lines[k + n][1] - lines[k + n - 1][0] - lines[k + n - 1][1]) / 2 - g) < g * .15:
                n += 1
            pg.tabs[0] += 1
            k += n
            continue
        same = max(x0 for _, _, x0, _ in five) - min(x0 for _, _, x0, _ in five) < 2 * g
        if max(gaps) - min(gaps) < max(2, g * 0.13) and g > 5 and same and max(b - a for a, b, _, _ in five) < g * 0.35:
            out.append(dict(ys=c, rows=[(a, b) for a, b, _, _ in five], g=g, x0=min(q[2] for q in five), x1=max(q[3] for q in five)))
            k += 5
        else:
            k += 1
    return out


def erase_flat(rows, a, b, span):
    """a~b줄에 있는 얇은 가로줄을 span 안에서 지운다. 위아래로 이어지는 것(머리·기둥)은 남긴다."""
    if a < 3 or b + 3 >= len(rows):
        return
    up, down = rows[a - 1] & rows[a - 2], rows[b + 1] & rows[b + 2]
    keep = up | down | ~span
    for k in range(1, 5):  # 비스듬히 지나가는 획(음자리표·플랫의 배)은 위아래를 잇는다
        keep |= grow(up & down >> k, k + 1) | grow(down & up >> k, k + 1)
    for y in range(a, b + 1):
        rows[y] &= keep
    rows[a - 1] &= rows[a - 2] | (down & rows[a]) | ~span
    rows[b + 1] &= rows[b + 2] | (up & rows[b]) | ~span


def components(rows, y0=0, y1=None):
    """8방향으로 이어진 덩어리 → [dict(runs=[(y, x0, x1)], box=(x0, y0, x1, y1))]"""
    par, cells, prev = [], [], []

    def root(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    for y in range(y0, len(rows) if y1 is None else y1):
        cur, j = [], 0
        for a, b in runs(rows[y]) if rows[y] else ():
            i = len(par)
            par.append(i)
            cells.append((y, a, b))
            cur.append((a, b, i))
            while j < len(prev) and prev[j][1] < a - 1:
                j += 1
            q = j
            while q < len(prev) and prev[q][0] <= b + 1:
                par[root(prev[q][2])] = root(i)
                q += 1
        prev = cur
    groups = defaultdict(list)
    for i, r in enumerate(cells):
        groups[root(i)].append(r)
    return [dict(runs=rs, box=(min(r[1] for r in rs), rs[0][0], max(r[2] for r in rs), rs[-1][0])) for rs in groups.values()]


def fill_small_holes(rows, areas):
    """속이 빈 머리(2분음표·온음표)를 메운다: 사방이 막힌 작은 흰 곳만."""
    out = list(rows)
    for y0, y1, x0, x1 in areas:
        span = mask(x0, x1)
        white = [0] * len(rows)
        for y in range(y0, y1):
            v = ~rows[y] & span
            # 넓은 흰 토막은 어차피 구멍이 아니다. 빼 두면 훨씬 빠르지만, 닿아 있으면 구멍이 아님을 알 수 있게 표시한다
            white[y] = v
        wide = [0] * len(rows)
        for y in range(y0, y1):
            n = int(1.15 * G)
            wide[y] = grow(shrink(white[y], n), n)
            white[y] &= ~wide[y]
        for c in components(white, y0, y1):
            a, t, b, d = c["box"]
            if not (3 <= b - a + 1 <= 1.15 * G and 2 <= d - t + 1 <= 1.05 * G) or t <= y0 or d >= y1 - 1:
                continue
            if any((wide[y + dy] & mask(p - 1, q + 1)) for y, p, q in c["runs"] for dy in (-1, 0, 1)):
                continue
            for y, p, q in c["runs"]:
                out[y] |= mask(p, q)
    return out


def ellipse_rows(a, b, deg):
    """기울어진 타원이 차지하는 줄별 칸 [(dy, x0, x1)]"""
    t, out = math.radians(deg), []
    for dy in range(-G, G + 1):
        xs = [dx for dx in range(-G, G + 1)
              if ((dx * math.cos(t) - dy * math.sin(t)) / a) ** 2 + ((dx * math.sin(t) + dy * math.cos(t)) / b) ** 2 <= 1]
        if xs:
            out.append((dy, min(xs), max(xs)))
    return out


def find_blobs(rows, shape, y0, y1, biggest, steps=(), slide=False):
    """shape(타원)가 통째로 들어가는 자리 → 가운데 [(x, y)]
    여럿이 붙어 자리가 넓게 번졌으면(2도로 붙은 화음) steps(음이 놓일 수 있는 높이)마다 따로 본다."""
    hit, cache = [0] * len(rows), {}

    def thin(y, n):
        if (y, n) not in cache:
            cache[y, n] = shrink(rows[y], n)
        return cache[y, n]

    order = sorted(shape, key=lambda s: s[1] - s[2])  # 넓은 줄부터 견주면 빨리 끝난다
    for y in range(max(y0, G), min(y1, len(rows) - G)):
        v = -1
        for dy, a, b in order:
            e = thin(y + dy, b - a + 1)
            v &= e >> a if a >= 0 else e << -a
            if not v:
                break
        hit[y] = v if v > 0 else 0
    out = []
    for c in components(hit, y0, y1):
        a, t, b, d = c["box"]
        if b - a < biggest and d - t < min(biggest, .4 * G):
            n = sum(q - p + 1 for _, p, q in c["runs"])
            out.append((sum((p + q) / 2 * (q - p + 1) for _, p, q in c["runs"]) / n, sum(y * (q - p + 1) for y, p, q in c["runs"]) / n))
            continue
        for y in steps:
            if t <= y <= d:
                for p, q in runs(hit[y] & mask(a, b)):
                    if q - p < biggest:
                        out.append(((p + q) / 2, y))
                    elif slide and q - p < 2.5 * G:
                        out += [(x, y, True) for x in range(p, q + 1, 2)]
    return out


def render(page, scale):
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, annots=False)
    pg = Page(pix)
    staves = find_lines(pg)
    other = Page(pix, FAINT)
    more = find_lines(other)
    return (other, more) if len(more) > len(staves) else (pg, staves)


def load(page):
    """오선 간격이 G점이 되는 크기로 그린다. → (Page, 오선 목록, 배율) 또는 None"""
    scale = 300 / 72
    for _ in range(3):
        pg, staves = render(page, scale)
        if not staves:
            if scale == 300 / 72:
                scale = 200 / 72
                continue
            return None
        g = sorted(s["g"] for s in staves)[len(staves) // 2]
        if abs(g - G) < 0.6:
            break
        scale *= G / g
    if bent(pg, staves):
        return None
    return pg, staves, scale


def bent(pg, staves):
    """휘었거나 기울어 일부 오선만 이어져 보이는가: 세로로 삼등분한 한쪽에서 오선이 더 많이 보이면 그렇다."""
    third = pg.w // 3
    for k in range(3):
        side = SimpleNamespace(w=third, ink=[v >> k * third & (1 << third) - 1 for v in pg.ink])
        if len(find_lines(side)) + sum(side.tabs) > len(staves) + sum(pg.tabs):
            return True
    return False


def skew(page):
    """쪽이 기운 각도(도). 세로 띠마다 줄별 먹의 양을 재고, 띠끼리 어긋난 만큼 밀었을 때 오선이 가장 또렷이 겹치는 기울기를 찾는다."""
    pix = page.get_pixmap(dpi=130, colorspace=fitz.csGRAY, annots=False)
    pg, bands = Page(pix, FAINT), 16
    wide = pg.w // bands
    ink = [[(v >> k * wide & (1 << wide) - 1).bit_count() for v in pg.ink] for k in range(bands)]

    def sharp(slope):
        total = [0] * pg.h
        for k, band in enumerate(ink):
            d = round(slope * (k - bands / 2 + .5) * wide)
            part = band[d:] + [0] * d if d >= 0 else [0] * -d + band[:d]
            total = list(map(int.__add__, total, part))
        return sum(v * v for v in total)

    step = 1 / pg.w
    best = max((i for i in range(-60, 61, 2)), key=lambda i: (sharp(i * step), -abs(i)))
    best = max((best + j / 2 for j in range(-4, 5)), key=lambda i: (sharp(i * step), -abs(i)))
    if abs(best) < 1.5 or sharp(best * step) < 1.03 * sharp(0):
        return 0.0
    return math.degrees(math.atan(best * step))


def erase_bars(rows, bars):
    """마디선을 지운다. 양옆으로 이어지는 붙임줄이 지나가는 줄은 남긴다."""
    for a, b, t, d in bars:
        wide, left, right = mask(a - 2, b + 2), 1 << max(a - 3, 0), 1 << b + 3
        ys = [y for y in range(max(t - 2, 1), min(d + 3, len(rows) - 1))]
        cross = {y for y in ys if any(rows[y + i] & left for i in (-1, 0, 1)) and any(rows[y + i] & right for i in (-1, 0, 1))}
        for y in ys:
            if y not in cross:
                rows[y] &= ~wide


def find_barlines(rows, staves):
    """보표를 꼭 맞게 가로지르는 얇은 세로줄 → 지우고 [(x0, x1, y0, y1)]"""
    tops, bottoms = [s["ys"][0] for s in staves], [s["ys"][4] for s in staves]
    seen, out = set(), []
    for s in staves:
        v = -1
        for y in range(round(s["ys"][0]) + 3, round(s["ys"][4]) - 2):
            v &= rows[y]
            if not v:
                break
        for a, b in runs(v) if v > 0 else ():
            if b - a + 1 > 0.75 * G:
                continue
            x, t, d = (a + b) // 2, round(s["ys"][2]), round(s["ys"][2])
            while t > 0 and rows[t - 1] >> x & 1:
                t -= 1
            while d < len(rows) - 1 and rows[d + 1] >> x & 1:
                d += 1
            top, low = min(tops, key=lambda y: abs(t - y)), min(bottoms, key=lambda y: abs(d - y))
            if 4 < top - t < .8 * G:  # 보표 바로 위를 지나는 붙임줄에 닿은 마디선
                t = round(top) - 1
            if 4 < d - low < .8 * G:
                d = round(low) + 1
            if (a, t) in seen or abs(t - top) > 4 or abs(d - low) > 4:
                continue
            near = (mask(a - G // 2, a - 4) | mask(b + 4, b + G // 2)) & ~(grow(v, 5) >> 2)
            if sum(1 for y in range(t, d + 1) if rows[y] & near) > 0.3 * (d - t):  # 기둥에는 머리나 꼬리가 붙어 있다
                continue
            headed = 0
            for e in (t, d):
                one_side = 0
                for y in range(max(0, e - G // 2), min(len(rows), e + G // 2)):
                    for p, q in runs(rows[y] & mask(a - 2 * G, b + 2 * G)):
                        if p <= x <= q or p - 2 <= b < p or q < a <= q + 2:
                            one_side += (a - p > .6 * G) != (q - b > .6 * G)
                headed = max(headed, one_side)
            if headed > .35 * G:
                continue
            seen.add((a, t))
            out.append((a, b, t, d))
    erase_bars(rows, out)
    return out


def has_ledger(ink, s, x, k, size=1, both=False):
    """보표 밖 음표에는 덧줄이 머리보다 넓게 지나간다 (가사·글자의 동그라미와 가르는 기준)"""
    m = k - k % 2 if k > 0 else k + k % 2
    y = round(s["ys"][4] - m * s["g"] / 2)
    v = ink[y - 2] | ink[y - 1] | ink[y] | ink[y + 1] | ink[y + 2]
    left, right = mask(round(x - 0.86 * G * size), round(x - 0.72 * G * size)), mask(round(x + 0.72 * G * size), round(x + 0.86 * G * size))
    ends = v & left == left, v & right == right
    if both:  # 양쪽으로 얇게 나온 줄 (글자의 굵은 획이 아니다)
        thick = [ink[y - 6] & ink[y - 5] & m == m or ink[y + 6] & ink[y + 5] & m == m for m in (left, right)]
        return all(ends) and not any(thick)
    return any(ends)


CORE = ellipse_rows(.42 * G, .24 * G, 25)
def rim(a, b, deg):
    t = math.radians(deg)
    return [(round(a * G * math.cos(q) * math.cos(t) + b * G * math.sin(q) * math.sin(t)),
             round(-a * G * math.cos(q) * math.sin(t) + b * G * math.sin(q) * math.cos(t))) for q in [i * math.pi / 8 for i in range(16)]]


HALF, WHOLE = rim(.58, .4, 26), rim(.78, .42, 0)


def has_stem(rows, x, y, thin=.24):
    """머리 옆에 얇은 세로줄이 위나 아래로 이어지는가"""
    x, y = round(x), round(y)
    for side in (mask(x - round(.85 * G), x - round(.4 * G)), mask(x + round(.4 * G), x + round(.85 * G))):
        for up in (-1, 1):
            v = side
            ys = [y + up * d for d in range(round(.3 * G), round(1.7 * G)) if 0 <= y + up * d < len(rows)]
            for q in ys:
                v &= rows[q]
            if v:
                c = v.bit_length() - 1
                around, long, q = mask(c - G, c + G), 0, ys[0]
                while 0 <= q < len(rows) and abs(q - y) < 6 * G and rows[q] >> c & 1:  # 숫자의 굵은 획과 가르려고 가늘게 이어지는 길이를 잰다
                    long += any(b - a < thin * G for a, b in runs(rows[q] & around) if a <= c <= b)
                    if long >= .5 * G:
                        return True
                    q += up
    return False


def in_sign(rows, x, y):
    """♮·♯의 네모 속인가: 양옆에 곧은 세로획이 하나씩 있고, 둘 다 임시표만 한 길이다. 음표는 기둥이 한쪽뿐이고 훨씬 길다.
    ♭의 배도 가린다: 왼쪽 획이 위로만 짧게 뻗는다(머리 왼쪽의 기둥은 아래로 가거나 훨씬 길다)."""
    x, y = round(x), round(y)

    def tall(c):
        ends = []
        for way in (-1, 1):
            q = y
            while 0 <= q < len(rows) and rows[q] >> c & 1 and abs(q - y) < 4 * G:
                q += way
            ends.append(abs(q - y))
        return sum(ends), ends[0]

    side = lambda a, b: max(tall(c) for c in range(x + round(a * G), x + round(b * G)))
    (left, up), (right, _) = side(-.85, -.25), side(.25, .85)
    return 1.4 * G < left < 3.3 * G and 1.4 * G < right < 3.3 * G or 1.8 * G < left < 2.75 * G and up > 1.2 * G


def is_hollow(ink, rows, x, y, thin=.24):
    """메우기 전에는 가운데가 비고 둘레는 검었던 자리. 2분음표는 기둥이 닿아 있고, 온음표는 옆으로 넓고 기둥이 없다."""
    x, y = round(x), round(y)
    white = sum((~ink[y + dy] & mask(x + a, x + b)).bit_count() for dy, a, b in CORE)
    if white <= 0.22 * sum(b - a + 1 for _, a, b in CORE):
        return 0
    around = lambda pts: sum(any(ink[y + dy + j] & mask(x + dx - 2, x + dx + 2) for j in (-1, 0, 1)) for dx, dy in pts)
    for up in (-1, 1):  # 빔 두 줄 사이의 틈
        v = -1
        for d in range(round(.36 * G), round(.56 * G) + 1):
            v &= rows[y + up * d]
        if any(p <= x <= q and q - p > G for p, q in runs(v & mask(x - 3 * G, x + 3 * G))):
            return 0
    n = around(HALF if has_stem(rows, x, y, thin) else WHOLE)
    return n if n >= 14 else 0


def read_page(page):
    """→ dict(pg, staves, scale, heads, parts, bars …) 또는 None(오선을 못 찾음)"""
    got = load(page)
    if got is None:
        return None
    pg, staves, scale = got
    for i, s in enumerate(staves):
        s["i"] = i
        s["top"] = (staves[i - 1]["ys"][4] + 1.2 * G) if i else max(0, s["ys"][0] - 9 * G)
        s["bot"] = (staves[i + 1]["ys"][0] - 1.2 * G) if i + 1 < len(staves) else min(pg.h - 1, s["ys"][4] + 9 * G)
    area = (int(staves[0]["top"]), int(staves[-1]["bot"]))
    x0, x1 = min(s["x0"] for s in staves), max(s["x1"] for s in staves)
    full = fill_small_holes(pg.ink, [(*area, x0, x1)])
    rows, solid = list(pg.ink), full
    for r in (rows, solid):
        for s in staves:
            for a, b in s["rows"]:
                erase_flat(r, a, b, mask(s["x0"] - 3, s["x1"] + 3))
    for s in staves:
        for a, b in s["rows"]:
            for y in range(max(a - 3, 2), min(b + 4, len(solid) - 2)):  # 메운 머리에 남은 한두 점짜리 틈
                solid[y] |= (solid[y - 1] | solid[y - 2]) & solid[y + 1] | solid[y - 1] & solid[y + 2]
    bars = find_barlines(rows, staves)
    erase_bars(solid, bars)
    find_clefs(rows, solid, staves, area)
    heads = []
    wide = sorted(b - a + 1 for a, b, _, _ in bars)
    thin = .38 if bars and wide[len(wide) // 4] > .19 * G else .24  # 마디선까지 굵은 손글씨 느낌의 악보는 기둥도 굵다
    steps = sorted({round(s["ys"][4] - k * s["g"] / 2) for s in staves for k in range(-14, 23) if s["top"] < s["ys"][4] - k * s["g"] / 2 < s["bot"]})
    def add(x, y, size, hollow):
        s = min(staves, key=lambda s: max(s["ys"][0] - y, y - s["ys"][4]))
        k = round(2 * (s["ys"][4] - y) / s["g"])
        if abs(s["ys"][4] - k * s["g"] / 2 - y) > 0.22 * G or (k < -1 or k > 9) and not has_ledger(pg.ink, s, x, k, size):
            return
        if all(abs(h["x"] - x) > 0.6 * G * size or abs(h["y"] - y) > (0.4 if h["hollow"] == hollow else 0.8) * G * size for h in heads):
            heads.append(dict(x=x, y=y, k=k, staff=s["i"], size=size, hollow=hollow))

    for x, y in find_blobs(rows, ellipse_rows(.56 * G, .35 * G, 28), *area, .5 * G, steps):
        add(x, y, 1, False)
    open_ones = [(is_hollow(pg.ink, rows, *q[:2], thin), len(q), *q[:2]) for q in find_blobs(solid, ellipse_rows(.54 * G, .34 * G, 25), *area, .6 * G, steps, True)]
    for score, kind, x, y in sorted(open_ones, reverse=True):  # 둘레가 가장 잘 맞는 자리부터. 넓게 번진 곳(kind 3)은 더 엄하게
        pair = [h["x"] > x for h in heads if not h["hollow"] and abs(h["y"] - y) < .7 * G and .5 * G < abs(h["x"] - x) < 1.4 * G]
        if len(set(pair)) == 2:  # 나란히 붙은 두 머리 사이의 틈
            continue
        if score and not in_sign(rows, x, y) and (kind == 2 or score == 16 and has_stem(rows, x, y, thin)):
            add(x, y, 1, True)
    for h in heads:
        erase_ledgers(rows, staves[h["staff"]], h)
    parts = components(rows, *area)
    parts = join_flats(parts, heads)
    where = defaultdict(list)
    for i, c in enumerate(parts):
        c["heads"], c["kind"] = [], None
        for y, a, b in c["runs"]:
            where[y].append((a, b, i))

    def part_at(x, y):
        return next((i for a, b, i in where.get(round(y), ()) if a <= x <= b), None)

    large = lambda c: c["box"][3] - c["box"][1] > 1.3 * G or c["box"][2] - c["box"][0] > 1.8 * G
    kept = []
    for h in sorted(heads, key=lambda h: h["hollow"]):
        pts = [(0, 0)] if not h["hollow"] else HALF if has_stem(rows, h["x"], h["y"], thin) else WHOLE
        got = [i for i in (part_at(h["x"] + dx, h["y"] + dy) for dx, dy in pts) if i is not None]
        if not got:
            continue
        if h["hollow"] and pts is WHOLE:  # 쌓인 온음표가 오선에 잘려 좌우로 나뉜 것도 제 조각이다
            big = lambda c, x=h["x"]: large(c) and not (c["box"][0] > x - 1.1 * G and c["box"][2] < x + 1.1 * G)
        else:
            big = large
        i = max(set(got), key=lambda j: (big(parts[j]) if h["hollow"] else 0, got.count(j)))
        mine = [parts[j]["box"] for j in set(got) if j == i or not big(parts[j])]
        if h["hollow"] and (sum(big(parts[j]) for j in got if j != i) > 2 or sum(j == i or not big(parts[j]) for j in got) < 8
                            or max(q[2] for q in mine) - min(q[0] for q in mine) < G or len(mine) == 1 and (shape_of(parts[i]) or ("",))[0] in ("#", "n")):
            continue
        # 16분음표 꼬리 두 개 사이의 빈칸은 2분음표처럼 보인다: 같은 덩어리에 꽉 찬 머리가 있고 기둥이 위아래로 지나가면 버린다
        if h["hollow"] and any(not o["hollow"] and abs(o["x"] - h["x"]) < 1.5 * G for o in parts[i]["heads"]) and passes(rows, h):
            continue
        s = staves[h["staff"]]
        sure = -1 <= h["k"] <= 9 or all_ledgers(pg.ink, s, h["x"], h["k"], 1)
        if thin > .3 and not h["hollow"] and (not sure and not has_stem(rows, h["x"], h["y"], thin) or not_note(parts, parts[i], s, sure, h)):
            continue
        h["part"] = i
        h["bits"] = {j for j in got if j != i and not big(parts[j])}  # 오선과 함께 깎여 떨어진 머리 조각
        parts[i]["heads"].append(h)
        kept.append(h)
    for h in [h for h in kept if h["hollow"] and not has_stem(rows, h["x"], h["y"], thin)]:
        # 박자표 숫자·C: 기둥이 없는데, 위아래로 이어진 키가 쌓인 온음표보다 크다
        near = sorted((c["box"] for c in parts if c["box"][0] < h["x"] + .6 * G and c["box"][2] > h["x"] - .6 * G and c["box"][2] - c["box"][0] < 2.4 * G
                       and c["box"][3] - c["box"][1] < 4.4 * G), key=lambda q: q[1])
        top = low = h["y"]
        for _ in near:
            for q in near:
                if q[1] <= low + .25 * G and q[3] >= top - .25 * G:
                    top, low = min(top, q[1]), max(low, q[3])
        ks = [o["k"] for o in kept if o["hollow"] and abs(o["x"] - h["x"]) < .5 * G and top <= o["y"] <= low]
        h["digit"] = low - top > (max(ks) - min(ks)) / 2 * G + 1.35 * G
    for h in kept:
        if h.get("digit"):
            parts[h["part"]]["heads"].remove(h)
    kept = [h for h in kept if not h.get("digit")]
    small_heads(pg, rows, staves, steps, area, parts, part_at, kept, thin > .3)
    out = dict(thin=thin, pg=pg, staves=staves, scale=scale, rows=rows, bars=bars, heads=kept, parts=parts, area=area)
    classify(out)
    return out


def thumb(c, n=16):
    """덩어리를 n×n 칸으로 줄인 그림 (크기가 달라도 견줄 수 있게)"""
    a, t, b, d = c["box"]
    w, h = b - a + 1, d - t + 1
    grid = [0] * h
    for y, p, q in c["runs"]:
        grid[y - t] |= mask(p - a, q - a)
    return [grid[int((j + .5) * h / n)] >> int((i + .5) * w / n) & 1 for j in range(n) for i in range(n)]


def find_clefs(rows, solid, staves, area):
    """음자리표를 찾아 s["clefs"]에 적고, 음표로 헷갈리지 않게 그림에서 뺀다."""
    parts = components(rows, *area)
    parts = [c for c in parts if c["box"][2] - c["box"][0] > 1]
    known = defaultdict(list)
    for s, first in [(s, first) for first in (True, False) for s in staves]:  # 줄 첫머리에서 본 모양과 같은 것만 줄 중간의 음자리표로 친다
        if first:
            s["clefs"] = []
        mine = [c for c in parts if c["box"][3] > s["ys"][0] - 2 * G and c["box"][1] < s["ys"][4] + 2 * G and (c["box"][0] >= s["x0"] + 2 or first and c["box"][0] > s["x0"] - 3.4 * G and c["box"][3] - c["box"][1] < 8.8 * G)]  # 오선 앞에 나와 있는 음자리표도 있다
        if first:  # 오선과 함께 깎여 두 토막 난 음자리표를 잇는다
            bits = [c for c in mine if c["box"][0] < s["x0"] + 2.6 * G and c["box"][2] - c["box"][0] > .3 * G and c["box"][3] - c["box"][1] > .8 * G
                    and c["box"][2] - c["box"][0] < 3.4 * G]
            for c in bits:
                for e in bits:
                    if c is not e and c["runs"] and e["runs"] and min(c["box"][2], e["box"][2]) - max(c["box"][0], e["box"][0]) > -2 \
                            and min(c["box"][3], e["box"][3]) - max(c["box"][1], e["box"][1]) > 0:
                        p, q = c["box"], e["box"]
                        c.update(runs=sorted(c["runs"] + e["runs"]), box=(min(p[0], q[0]), min(p[1], q[1]), max(p[2], q[2]), max(p[3], q[3])))
                        e["runs"] = []
            mine = [c for c in mine if c["runs"]]
        for c in mine:
            a, t, b, d = c["box"]
            w, h, top, low = (b - a) / G, (d - t) / G, (s["ys"][0] - t) / G, (d - s["ys"][4]) / G
            if not (1.5 < w < 3.6 and 1.9 < h < 8.8) or first != (a < s["x0"] + 2 * G):
                continue
            dots = [e for e in mine if e is not c and .1 * G < e["box"][2] - e["box"][0] < .75 * G and .1 * G < e["box"][3] - e["box"][1] < .75 * G
                    and -.4 * G < e["box"][0] - b < 1.1 * G and abs((e["box"][1] + e["box"][3]) / 2 - s["ys"][1]) < 1.1 * G]
            if h > 4.4 and top > .2 and low > .2 and w < 3.4:
                sym = "&"
            elif h < 3.9 and -1.2 < top < .5 and low < -.4 and len(dots) == 2:
                sym = "?"
                a, b = a, max(e["box"][2] for e in dots)
            elif a < s["x0"] + 1.5 * G and h > 3.4:
                sym = None  # 모르는 음자리표 (가온음자리표 등)
            else:
                continue
            look = thumb(c)
            if first:
                known[sym].append(look)
            elif not any(sum(p == q for p, q in zip(look, k)) > .84 * len(look) for k in known[sym]):
                continue
            s["clefs"].append(dict(x=a, x1=b, y0=t, y1=d, sym=sym))
            for e in [c] + (dots if sym == "?" else []):
                for y, p, q in e["runs"]:
                    rows[y] &= ~mask(p, q)
                    solid[y] &= ~mask(p, q)
        s["clefs"].sort(key=lambda q: q["x"])
    share_clef(staves, parts)


def all_ledgers(ink, s, x, k, size):
    """그 높이까지의 덧줄이 빠짐없이 뚜렷한가"""
    return all(has_ledger(ink, s, x, m, size, True) for m in (range(10, k + 1, 2) if k > 9 else range(-2, k - 1, -2)))


def not_note(parts, c, s, sure, h):
    """검은 머리처럼 보이지만 보표 밖의 굵은 글자이거나 박자표 숫자인가. 획이 굵은 악보에만 쓴다(보통 악보에서는 진짜 음표를 버릴 수 있다)."""
    box = a, t, b, d = c["box"]
    if not sure:  # 덧줄이 뚜렷하지 않은데 기둥도 보표까지 닿지 않는다
        return d < s["ys"][0] - .3 * G or t > s["ys"][4] + .3 * G
    y0, y2, y4 = s["ys"][0], s["ys"][2], s["ys"][4]
    if a < s["x0"] + 9 * G and b - a < 2 * G and abs(t - y0) < .5 * G and abs(d - y4) < .5 * G and h["y"] > y2:  # 위아래 숫자가 붙은 박자표
        top = [q for q in c["runs"] if q[0] < y2 - .2 * G]
        if any(q[1] < a + .3 * (b - a) for q in top) and any(q[2] > a + .75 * (b - a) for q in top):
            return True
    fits = lambda q, p, r: abs(q[1] - p) < .4 * G and abs(q[3] - r) < .4 * G and q[2] - q[0] < 2 * G
    pairs = ((fits(box, y0, y2), y2, y4), (fits(box, y2, y4), y0, y2))
    return any(ok and any(fits(e["box"], p, r) and abs(e["box"][0] + e["box"][2] - a - b) < .8 * G for e in parts) for ok, p, r in pairs)


def share_clef(staves, parts):
    """첫 줄에만 음자리표를 적는 악보(재즈 리드시트): 빈 줄은 첫 줄의 것을 이어받는다."""
    first = lambda s: s["clefs"] and s["clefs"][0]["x"] < s["x0"] + 3 * G
    if not staves or not first(staves[0]) or len({c["sym"] for s in staves for c in s["clefs"]}) != 1 or staves[0]["clefs"][0]["sym"] is None:
        return
    rest = [s for s in staves if not first(s)]
    # 줄머리에 음자리표만 한 것이 남아 있으면 못 읽은 것이다
    unread = lambda s: any(c["box"][0] < s["x0"] + 2 * G and c["box"][2] > s["x0"] - 3 * G and 1.6 * G < c["box"][2] - c["box"][0] < 3.6 * G and c["box"][3] - c["box"][1] > 2.6 * G
                           and c["box"][1] < s["ys"][3] and c["box"][3] > s["ys"][1] for c in parts)
    if len(rest) != len(staves) - 1 or any(unread(s) for s in rest):
        return
    for s in rest:
        s["clefs"].insert(0, dict(x=s["x0"], x1=round(s["x0"] + .35 * G), y0=round(s["ys"][0]), y1=round(s["ys"][4]), sym=staves[0]["clefs"][0]["sym"], implied=True))


def join_flats(parts, heads):
    """오선과 겹쳐 기둥과 배가 떨어진 ♭을 도로 잇는다."""
    gone = set()
    size = lambda c: ((c["box"][2] - c["box"][0] + 1) / G, (c["box"][3] - c["box"][1] + 1) / G)
    bits = [c for c in parts if .25 < size(c)[0] < .85 and .5 < size(c)[1] < 1.5]
    for c in parts:
        w, h = size(c)
        if not (w < .6 and 1.7 < h < 3):
            continue
        a, t, b, d = c["box"]
        for e in bits:
            p, q, x, y = e["box"]
            if id(e) in gone or e is c or not -2 <= p - b <= 5 or abs(y - d) > .4 * G or q < t + .5 * G:
                continue
            both = dict(runs=sorted(c["runs"] + e["runs"]), box=(min(a, p), min(t, q), max(b, x), max(d, y)))
            got = shape_of(both)
            if got and got[0] == "b" and not any(p - 2 <= h["x"] <= x + 2 and q - 2 <= h["y"] <= y + 2 for h in heads if not h["hollow"]):
                c.update(both)
                gone.add(id(e))
                break
    return [c for c in parts if id(c) not in gone]


def erase_ledgers(rows, s, h):
    for m in list(range(-14, 0, 2)) + list(range(10, 24, 2)):
        if h["k"] <= m < 0 or 8 < m <= h["k"]:
            y = s["ys"][4] - m * s["g"] / 2
            span = mask(round(h["x"] - 1.35 * G), round(h["x"] + 1.35 * G))
            line = [q for q in range(round(y) - 3, round(y) + 4) if (rows[q] & span).bit_count() > 0.9 * G * h["size"]]
            if line:
                near = sorted(line, key=lambda q: abs(q - y))[:4]
                erase_flat(rows, min(near), max(near), span)


def passes(rows, h):
    x, y = round(h["x"]), round(h["y"])
    for side in (mask(x - round(.85 * G), x - round(.2 * G)), mask(x + round(.2 * G), x + round(.85 * G))):
        v = side
        for d in range(-round(.95 * G), round(.95 * G) + 1):
            v &= rows[y + d]
        if v:
            return True
    return False


def small_heads(pg, rows, staves, steps, area, parts, part_at, heads, bold):
    """꾸밈음: 머리를 못 찾은 덩어리 가운데 기둥이 있고 작은 머리가 끝에 달린 것"""
    want = {i for i, c in enumerate(parts) if not c["heads"] and 1.3 * G < c["box"][3] - c["box"][1] < 4 * G
            and 0.7 * G < c["box"][2] - c["box"][0] < 8 * G}
    if not want:
        return
    big = [h for h in heads if h["size"] == 1]
    for x, y in find_blobs(rows, ellipse_rows(.3 * G, .17 * G, 26), *area, .4 * G, steps):
        i = part_at(x, y)
        if i not in want:
            continue
        s = min(staves, key=lambda s: max(s["ys"][0] - y, y - s["ys"][4]))
        k = round(2 * (s["ys"][4] - y) / s["g"])
        a, t, b, d = parts[i]["box"]
        stem = False
        for side in (mask(round(x - .6 * G), round(x - .2 * G)), mask(round(x + .2 * G), round(x + .6 * G))):
            for up in (-1, 1):
                v = side
                for q in range(round(.2 * G), round(1.1 * G)):
                    v &= rows[round(y) + up * q]
                stem = stem or bool(v)
        if stem and min(abs(y - t), abs(d - y)) < .45 * G and abs(s["ys"][4] - k * s["g"] / 2 - y) < .2 * G:
            h = dict(x=x, y=y, k=k, staff=s["i"], size=.6, hollow=False, part=i)
            if (k < -1 or k > 9) and (not has_ledger(pg.ink, s, x, k, .6) or bold and not any(q["staff"] == s["i"] and 0 < q["x"] - x < 4 * G and abs(q["y"] - y) < 4 * G for q in big)):
                continue  # 꾸밈음 바로 뒤에는 본음이 온다 (아니면 코드·가사 글자)
            if bold and not_note(parts, parts[i], s, -1 <= k <= 9 or all_ledgers(pg.ink, s, x, k, .6), h):
                continue
            parts[i]["heads"].append(h)
            heads.append(h)


def shape_of(c):
    """임시표 모양이면 ('#' | 'b' | 'n' | 'x', 음 높이 y, 크기). 아니면 None"""
    a, t, b, d = c["box"]
    w, h = b - a + 1, d - t + 1
    for size in (1, .62, .45):
        W, H = w / G / size, h / G / size
        if 1.3 <= W <= 2.1 and 1.7 <= H <= 3:  # 겹내림표
            tall = [x for x in range(w) if sum(p - a <= x <= q - a for _, p, q in c["runs"]) > .75 * h]
            if tall and tall[0] < .2 * w and .35 * w < tall[-1] < .7 * w and tall[-1] - tall[0] > .5 * G * size:
                return "bb", d - .55 * G * size, size
        if not (.45 <= W <= (1.55 if H <= 1.3 else 1.65 if H > 2.1 else 1.35) and .7 <= H <= 4.35):
            continue
        cols, grid = [0] * w, [0] * h
        for y, p, q in c["runs"]:
            grid[y - t] |= mask(p - a, q - a)
        for v in grid:
            for p, q in runs(v):
                for x in range(p, q + 1):
                    cols[x] += 1
        left, right = max(cols[:max(2, w // 3)]), max(cols[-max(2, w // 3):])
        part = lambda y0, y1, x0, x1: sum((grid[y] & mask(int(x0 * w), int(x1 * w) - 1)).bit_count() for y in range(int(y0 * h), int(y1 * h)))
        if 2.1 <= H <= 3.4:
            corners = part(0, .2, .5, 1) <= 3 and part(.82, 1, 0, .5) <= 3  # ♮은 오른쪽 위와 왼쪽 아래가 비어 있다
            tall = [x for x in range(w) if cols[x] > .6 * h]
            hug = bool(tall) and tall[0] < .1 * w and tall[-1] >= .9 * w - 1  # 그리고 세로획이 양 끝에 있다(♯은 가로획이 밖으로 나온다)
            natural = corners or hug
            if not natural and W >= .72 and max(cols[:w // 2]) > .72 * h and max(cols[w // 2:]) > .72 * h and part(.2, .8, 0, .2) > 3 * size and part(.2, .8, .85, 1) > 3 * size:
                return "#", (t + d) / 2, size
            if W <= 1.2 and left > .55 * h and right > .55 * h and natural:
                return "n", (t + d) / 2, size
        if 2.3 <= H <= 4.35 and W >= .9 and max(cols[:w // 2]) > .5 * h and max(cols[w // 2:]) > .5 * h \
                and part(0, .13, 0, .35) <= .005 * w * h and part(.87, 1, .7, 1) <= .005 * w * h and part(.25, .85, 0, .14) > 3 * size and part(.15, .75, .87, 1) > 3 * size \
                and part(0, .2, 0, .14) + part(.85, 1, 0, .14) + part(0, .15, .87, 1) + part(.8, 1, .87, 1) <= .006 * w * h:
            # 손글씨 느낌의 긴 ♯: 오른쪽 획이 위로, 왼쪽 획이 아래로 치우쳐 있다(♮과 반대). 높이는 양옆으로 나온 가로획의 가운데로 잰다
            mids = [[y for y in range(h) if grid[y] & m] for m in (mask(0, int(.14 * w)), mask(int(.87 * w), w))]
            return "#", t + sum(sum(q) / len(q) for q in mids if q) / max(1, sum(map(bool, mids))), size
        if 1.7 <= H <= 3 and W <= 1.1 and left > .8 * h and part(0, .3, .45, 1) <= 3 and part(.55, .95, .5, 1) > .12 * w * h * .4:
            bowl = [y for y in range(h) if grid[y] & mask(int(.5 * w), w)]
            if bowl[-1] - bowl[0] > 1.15 * G * size:  # 배가 큰 손글씨 느낌의 ♭
                return "b", t + (bowl[0] + bowl[-1]) / 2, size
            return "b", d - .55 * G * size, size
        if 3.4 < H <= 4.35 and .55 <= W <= 1.15 and min(max(cols[:w // 2]), max(cols[w // 2:])) > .5 * h and part(0, .2, .55, 1) <= 3 and part(.8, 1, 0, .45) <= 3:
            return "n", (t + d) / 2, size  # 손글씨 느낌의 긴 ♮
        if .7 <= H <= 1.3 and .75 <= W <= 1.55 and part(.35, .65, .35, .65) > .05 * w * h and min(part(0, .3, 0, .3), part(0, .3, .7, 1), part(.7, 1, 0, .3), part(.7, 1, .7, 1)) > .02 * w * h \
                and max(part(.38, .62, 0, .15), part(.38, .62, .85, 1), part(0, .15, .38, .62), part(.85, 1, .38, .62)) <= 2:
            return "x", (t + d) / 2, size
    return None


SIG = {1: [8, 5, 9, 6, 3, 7, 4], -1: [4, 7, 3, 6, 2, 5, 1]}


def glued_signature(s, parts, run, end, shift):
    """조표의 ♯·♭끼리 붙거나 조각이 섞였을 때, 조표 자리를 통째로 놓고 정해진 차례와 높이대로 하나씩 떼어 본다.

    run: 낱개로 읽은 기호들, end: 거기까지의 오른쪽 끝 → (덩어리 번호들, [기호]) 또는 None. 남김없이 읽힐 때만 인정한다.
    """
    near = [i for i, c in enumerate(parts) if not c["heads"] and c["runs"] and s["clef_end"] - 2 < c["box"][0] < s["clef_end"] + 11 * G
            and c["box"][3] > s["ys"][0] - G and c["box"][1] < s["ys"][4] + G and c["box"][3] - c["box"][1] > .3 * G]
    if not any(end - .7 * G < parts[i]["box"][0] < end + (1.7 if run else 2.8) * G and parts[i]["box"][3] - parts[i]["box"][1] > 1.4 * G and i not in s["sigparts"] for i in near):
        return None
    rows = defaultdict(int)
    for i in near:
        for y, p, q in parts[i]["runs"]:
            rows[y] |= mask(p, q)
    first = min(parts[i]["box"][0] for i in near)
    for sym, up, down in (("#", 1.42, 1.42), ("b", 1.95, .8)):
        found, left, edge = 0, first, first
        while found < 7:
            y = s["ys"][4] - (SIG[1 if sym == "#" else -1][found] + shift) * s["g"] / 2
            span = range(round(y - up * G), round(y + down * G) + 1)
            fits = []
            for x0 in range(left, left + round((.6 if found else .3) * G), 2):
                for right in range(x0 + round(.7 * G), x0 + round(1.35 * G)):
                    got = shape_of(cut_out(rows, span, x0, right))
                    if got and got[0] == sym and got[2] == 1:
                        fits.append((round(abs(got[1] - y) / 3), x0, right))
            if not fits:
                break
            found += 1
            left, edge = min(fits)[2] - 1, max(f[2] for f in fits)  # 다음 기호를 찾기 시작할 곳, 이 기호가 끝날 수 있는 곳
        used = [i for i in near if parts[i]["box"][0] < left - .3 * G]
        if found > max(1, len(run)) and all(parts[i]["box"][2] < max(left + .6 * G, edge + .3 * G) for i in used):
            return used, [dict(sym=sym)] * found
    return None


def cut_out(rows, span, x0, x1):
    """그 네모 안만 잘라 낸 덩어리"""
    window = mask(x0, x1)
    bits = [(y, p, q) for y in span for p, q in runs(rows.get(y, 0) & window)]
    if not bits:
        return dict(runs=[], box=(x0, span[0], x0, span[0]))
    return dict(runs=bits, box=(min(q[1] for q in bits), bits[0][0], max(q[2] for q in bits), bits[-1][0]))


def free_signs(r, signs):
    """쉼표나 머리에 달라붙었거나 오선에 깎여 토막 난 임시표를 떼어 내거나 모은다."""
    parts = r["parts"]
    rows = defaultdict(list)
    for i, c in enumerate(parts):
        for y, a, b in c["runs"]:
            rows[y].append((a, b, i))
    for h in r["heads"]:
        s, size = r["staves"][h["staff"]], h["size"]
        if any(g["k"] == h["k"] and 0 < h["x"] - g["x1"] < 4.2 * G and g["off"] < .3 * G for g in signs[h["staff"]]):
            continue
        for edge, kinds in ((.62, (None,)), (.74, (None,)), (.74, (None, "note"))):  # 음표와 떨어진 조각에서 못 찾으면, 음표에 붙은 것까지 기둥을 빼고 본다
            if free_sign(r, signs, rows, h, size, edge, kinds):
                break


def free_sign(r, signs, rows, h, size, edge, kinds):
    parts = r["parts"]
    x0, x1 = round(h["x"] - 1.95 * G * size), round(h["x"] - edge * G * size)
    y0, y1 = round(h["y"] - 1.9 * G * size), round(h["y"] + 1.75 * G * size)
    cut = [(y, max(a, x0), min(b, x1), i) for y in range(y0, y1 + 1) for a, b, i in rows.get(y, ()) if a <= x1 and b >= x0
           and parts[i]["kind"] in kinds and "sign" not in parts[i] and not any(o is not h and o["x"] < h["x"] for o in parts[i]["heads"])]
    if len(cut) < 1.2 * G * size:
        return False
    for left in range(x0, x1 - round(.45 * G * size), 1):
        sub = sorted((y, max(a, left), b, i) for y, a, b, i in cut if b >= left)
        if not sub:
            break
        if min(q[1] for q in sub) > left:
            continue
        piece = dict(runs=[q[:3] for q in sub], box=(min(q[1] for q in sub), sub[0][0], max(q[2] for q in sub), sub[-1][0]))
        got = shape_of(piece)
        if not got or got[0] not in ("#", "b", "n", "x") or (got[2] < 1) != (size < 1) or abs(got[1] - h["y"]) > .3 * G * size:
            continue
        if got[0] == "n" and sum(a < left <= b for y, _, _, i in sub for a, b, j in rows.get(y, ()) if j == i) > 8:
            continue  # ♯의 왼쪽이 잘려 ♮처럼 보인 것
        for i in {q[3] for q in sub}:
            own = defaultdict(int)
            for y, a, b in parts[i]["runs"]:
                own[y] |= mask(a, b)
            for y, a, b, j in sub:
                if j == i:
                    own[y] &= ~mask(a, b)
            if parts[i]["heads"]:  # 잘린 오른쪽 끝에 남은 토막도 지운다 (그쪽으로 뻗은 기둥은 둔다)
                for y in range(sub[0][0], sub[-1][0] + 1):
                    if abs(y - h["y"]) > .5 * G * size:
                        scrap = own[y] & mask(x1 + 1, round(h["x"] - .4 * G * size)) & ~own.get(round(h["y"] + (2.3 if y > h["y"] else -2.3) * G), 0)
                        own[y] &= ~scrap
                        piece["runs"] += [(y, a, b) for a, b in runs(scrap)]
            left_ = [(y, a, b) for y, v in sorted(own.items()) for a, b in runs(v)]
            parts[i]["runs"] = left_
            if left_:
                parts[i]["box"] = (min(q[1] for q in left_), left_[0][0], max(q[2] for q in left_), left_[-1][0])
        piece.update(heads=[], kind=None, staff=h["staff"])
        a, t, b, d = piece["box"]
        piece["sign"] = dict(sym=got[0], x=a, x1=b, y=got[1], size=got[2], k=h["k"], part=len(parts), off=0)
        parts.append(piece)
        signs[h["staff"]].append(piece["sign"])
        return True
    return False


def find_key_changes(s, signs, r):
    """마디선 바로 뒤에서 조표가 바뀌는 곳 → s["changes"] = [dict(x, x1, parts, sig)]"""
    s["changes"] = []
    shift = {"&": 0, "?": -2}.get(s["clefs"][0]["sym"] if s["clefs"] else "&", 0)
    walls = [b for a, b, t, d in r["bars"] if t < s["ys"][2] < d]
    free = [g for g in signs if g["size"] == 1 and not r["parts"][g["part"]]["kind"]]
    for g0 in free:
        if any(q["x"] <= g0["x"] <= q["x1"] for q in s["changes"]) or not any(0 < g0["x"] - b < 2.2 * G for b in walls):
            continue
        run, x = [], g0["x"]
        for g in free:
            if g["x"] >= g0["x"] and g["x"] <= x + 1.3 * G:
                run.append(g)
                x = g["x1"]
        gone = [g for g in run if g["sym"] == "n"]
        new = [g for g in run if g["sym"] != "n"]
        fit = lambda gs, kind: [g["k"] - shift for g in gs] == SIG[kind][:len(gs)]
        kind = 1 if new and new[0]["sym"] == "#" else -1
        cancels = not gone or any([g["k"] - shift for g in gone] == SIG[q][i:i + len(gone)] for q in (1, -1) for i in range(7))
        if not cancels or new and not fit(new, kind) or any(g["sym"] not in "#bn" for g in run):
            continue
        near = any(h["staff"] == s["i"] and h["k"] == run[-1]["k"] and 0 < h["x"] - x < 1.6 * G for h in r["heads"])
        if len(run) == 1 and near:
            continue  # 음표 앞의 임시표
        for g in run:
            r["parts"][g["part"]]["kind"] = "sig"
        s["changes"].append(dict(x=g0["x"], x1=x, parts=[g["part"] for g in run], sig=kind * len(new)))


def sig_at(s, x):
    """x 자리에 걸린 조표"""
    return ([s["sig"]] + [c["sig"] for c in s.get("changes", ()) if c["x"] < x])[-1]


def classify(r):
    """음자리표·조표·임시표·점을 가려낸다."""
    staves, parts = r["staves"], r["parts"]
    home = lambda y: min(staves, key=lambda s: max(s["ys"][0] - y, y - s["ys"][4]))
    signs = defaultdict(list)
    for i, c in enumerate(parts):
        a, t, b, d = c["box"]
        s = home((t + d) / 2)
        c["staff"] = s["i"]
        if c["heads"]:
            c["kind"] = "note"
            c["staff"] = min(h["staff"] for h in c["heads"])
            continue
        got = shape_of(c)
        if got:
            sym, y, size = got
            c["sign"] = dict(sym=sym, x=a, x1=b, y=y, size=size, k=round(2 * (s["ys"][4] - y) / s["g"]), part=i, off=abs(s["ys"][4] - round(2 * (s["ys"][4] - y) / s["g"]) * s["g"] / 2 - y))
            signs[s["i"]].append(c["sign"])
    for s in staves:
        s["sig"], s["sigparts"] = 0, []
        s["clef_end"] = s["clefs"][0]["x1"] if s["clefs"] and s["clefs"][0]["x"] < s["x0"] + 3 * G else None
        if s["clef_end"] is None:
            continue
        shift = {"&": 0, "?": -2}.get(s["clefs"][0]["sym"], 0)
        x, run = s["clef_end"] + 2.8 * G, []
        for g in sorted((g for g in signs[s["i"]] if g["x"] > s["clef_end"] - 2 and g["size"] == 1), key=lambda g: g["x"]):
            if g["x"] > x or len(run) == 7:
                break
            if g["sym"] in ("#", "b") and not (run and run[0]["sym"] != g["sym"]):
                if g["k"] - shift != SIG[1 if g["sym"] == "#" else -1][len(run)]:
                    break
                if not run and g["x"] > s["clef_end"] + 1.6 * G and any(h["staff"] == s["i"] and h["k"] == g["k"] and 0 < h["x"] - g["x1"] < 1.4 * G for h in r["heads"]):
                    break  # 첫 음에 붙은 임시표
                run.append(g)
            elif g["sym"] != "n" or run:
                break
            s["sigparts"].append(g["part"])
            x = g["x1"] + 1.1 * G
        more = glued_signature(s, parts, run, max([parts[i]["box"][2] for i in s["sigparts"]] + [s["clef_end"]]), shift)
        if more:
            s["sigparts"], run = more
        for i in s["sigparts"]:
            parts[i]["kind"] = "sig"
        s["sig"] = len(run) * (1 if run and run[0]["sym"] == "#" else -1)
        s["implied"] = bool(s["clefs"][0].get("implied")) and not run
        if s["implied"]:  # 조표도 첫 줄에만 적은 악보
            s["sig"] = staves[0]["sig"]
    r["accs"] = []
    free_signs(r, signs)
    for s in staves:
        find_key_changes(s, sorted(signs[s["i"]], key=lambda g: g["x"]), r)
    for s in staves:
        for g in signs[s["i"]]:
            c = parts[g["part"]]
            if c["kind"]:
                continue
            near = [h for h in r["heads"] if h["staff"] == s["i"] and h["k"] == g["k"] and 0 < h["x"] - g["x1"] < 4.2 * G * h["size"] and g["off"] < .3 * G and (g["size"] < 1) == (h["size"] < 1)]
            if near:
                c["kind"], g["head"], g["staff"] = "acc", min(near, key=lambda h: h["x"]), s["i"]
                twin = next((q for q in r["accs"] if q["sym"] == g["sym"] == "b" and q["staff"] == s["i"] and q["k"] == g["k"] and abs(g["x"] - q["x1"]) < .5 * G), None)
                if twin:  # 나란한 ♭ 두 개
                    twin["sym"], twin["x"], twin["x1"] = "bb", min(g["x"], twin["x"]), max(g["x1"], twin["x1"])
                    twin.setdefault("more", []).append(g["part"])
                    continue
                r["accs"].append(g)


def find_faint_staves(pix):
    """아주 작은 그림에서 흐릿한 오선을 줄별 어둡기로 찾는다 → [(첫 줄 y, 간격, x0, x1)] (그림의 점 단위, 소수)"""
    w, h, st, b = pix.width, pix.height, pix.stride, pix.samples
    a, z = round(.08 * w), round(.92 * w)
    dark = [255 - sum(b[y * st + a:y * st + z]) / (z - a) for y in range(h)]

    def at(y):
        i = int(y)
        return dark[i] * (i + 1 - y) + dark[i + 1] * (y - i)

    def fit(y, g):
        """다섯 줄이 모두 진하고 줄 사이는 밝을수록 크다"""
        on = [at(y + k * g) for k in range(5)]
        off = [at(y + (k + .5) * g) for k in range(4)]
        return min(on) + .3 * sum(on) / 5 - sum(off) / 4

    found = []
    for g4 in range(16, 52):
        g = g4 / 4
        for y2 in range(2, int((h - 4 * g - 2) * 2)):
            v = fit(y2 / 2, g)
            if v > 12:
                found.append((v, y2 / 2, g))
    found.sort(reverse=True)
    out = []
    for v, y, g in found:
        if v < .35 * found[0][0]:
            break
        if all(y > q[1] + 5.5 * q[2] or y + 5.5 * g < q[1] for q in out):
            out.append((v, y, g))
    if not out:
        return []
    mid = sorted(q[2] for q in out)[len(out) // 2]
    staves = []
    for v, y, g in sorted(out, key=lambda q: q[1]):
        if abs(g - mid) > .12 * mid:
            continue
        v, y, g = max((fit(y + i / 8, mid + j / 40), y + i / 8, mid + j / 40) for i in range(-6, 7) for j in range(-10, 11) if 0 < y + i / 8 < h - 4.2 * (mid + j / 40) - 1)
        lines = [round(y + k * g) for k in range(5)]
        on = [sum(255 - min(b[(q + d) * st + x] for d in (-1, 0, 1)) > 60 for q in lines) >= 4 for x in range(w)]
        reach = round(2 * g)
        xs = [x for x in range(w - reach) if sum(on[x:x + reach]) > .85 * reach]
        if xs and xs[-1] - xs[0] > .2 * w:
            staves.append((y, g, xs[0], xs[-1] + reach - 1))
    return staves


def enlarge(page, ink=110):
    """오선 한 칸이 8점도 안 되는 작은 그림을 키우고 오선을 또렷이 다시 그은 한 쪽짜리 문서 (필요 없거나 못 하면 None).
    획이 굵은 손글씨풍 악보만 이렇게 해서 믿을 만하게 읽힌다. 부르는 쪽에서 read_page의 thin으로 확인한다."""
    big = max(page.get_image_info(), key=lambda i: abs(fitz.Rect(i["bbox"])), default=None)
    if not big or big["width"] < 300:
        return None
    zoom = big["width"] / fitz.Rect(big["bbox"]).width
    if zoom * 72 > 175:
        return None
    got = load(page)
    if got and G / got[2] * zoom >= 8:  # 그대로도 오선이 넉넉히 크다
        return None
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, annots=False)
    staves = find_faint_staves(pix)
    gap = sorted(q[1] for q in staves)[len(staves) // 2] if staves else 99
    if gap >= 8:
        return None
    k = max(2, math.ceil(G / gap))
    large = fitz.Pixmap(pix, pix.width * k, pix.height * k, None)
    st, data = large.stride, bytearray(large.samples.translate(bytes(0 if v < ink else 255 for v in range(256))))
    for y, g, x0, x1 in staves:
        for n in range(5):
            row = round((y + n * g + .5) * k)
            for q in (row - 1, row):
                data[q * st + x0 * k:q * st + x1 * k] = bytes((x1 - x0) * k)
    doc = fitz.open()
    new = doc.new_page(width=page.rect.width, height=page.rect.height)
    new.insert_image(new.rect, pixmap=fitz.Pixmap(fitz.csGRAY, large.width, large.height, bytes(data), False))
    return doc
