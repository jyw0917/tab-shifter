"""그림 악보의 코드 글자 읽기. 글자 덩어리를 표준 글꼴(헬베티카·타임스)로 그린 본보기와 20×20 칸으로 견준다.

통째로 코드 문법에 맞을 때만 코드로 친다. 애매하면 읽지 않고 unread에 적는다.
"""
import re
from collections import defaultdict
from itertools import product

import fitz

from .image_read import G, mask, runs
from .notation import draw_acc
from .transpose import CHORD_RE

N = 20
FONTS = ("helv", "hebo", "tiro", "tibo", "tiit")
CAPS = {"helv": .718, "hebo": .718, "tiro": .662, "tibo": .676, "tiit": .653}  # 글자 크기 1에 대한 대문자 높이
ROOTS = "ABCDEFG"
TAIL = "0123456789mMajindsugtlo+-#b(),/°øΔ"
OTHERS = "HIJKLNOPQRSTUVWXYZcefhkpqrvwxyz&!?'."
_shapes = {}
# 손글씨 느낌의 재즈 악보 글자: 글자 → (가로/세로, 20×20 칸 그림). 내장 글꼴에 닮은 것이 없어 모양만 적어 둔다
JAZZ = {
    "A": (0.49, 0x1801efc03ffc03ffc03ffc1ffffffeffffcffffcffffcfe0fcfe1f8ff1f87f1f07fff03ffe03ffc03ff801ff001fe000f800),
    "B": (0.52, 0xffc03fff0ffff3fc7e7e07cf807cf0078f00f8ffff8ffff87fff81ffff0ffff1f87f3e0fe7c3fc7fff07ffe07ff803fe00),
    "C": (0.54, 0x3ffc0ffff0ffffcffffc7fffe0003f0001f0000f0001f0001f0003f7003ff807efc0fcfe3fcffff87fff07ffc03ff800fe00),
    "D": (0.62, 0x3ffc0ffff1ffff3ffff7ffff7fc3f7e03cfc03cf803cf803cf001cf001ef001ff803ffc1ffffffe7fffc7fff81ffe00ffc0),
    "E": (0.50, 0x3fffe7ffff7ffff7ffff3ffff0003f0007f01fff07fff07fff07fff03c3f0003f0003f003fe3fffe7fffeffffeffffcfff00),
    "F": (0.46, 0xe0000f0001f0001e0001f0003f001fe0fffe1fffe3fffe3fffe1f01e0001c0003c0007c1fffcffffcffffcffff8fff80),
    "G": (0.47, 0x60000f0000e0000e0ff0e7ffcffffeffffefffffff81fff80fff80f7f81f0001e1c03e1e07c1fff81fff81ffe00ffc007f00),
    "a": (0.51, 0xf801ff803ff807ff83fef8ffe7fffe7fffe7fff87f3f07e1f07e3f07e3f07ffe07ffe07ffc07ff807fe007fe003fc001f000),
    "#": (0.37, 0xc0078c0078ec07dfe07ffc3ffe77ffff7ffff0fffc7ffc0fffc0ff7c0073c0071c0073c0073800f0000f0000e0000e000),
    "ø": (1.09, 0x3f870ffff0fffe1f0fc3c0fc3c0fc781fc787de7078e71e0e71e0e7fc1e3f81c3f0383e0783f9f07ffe0f3f80e1e00e0000),
    "M": (0.77, 0xe000ff000ff020f70f0f70f8f70fff73fff73fff77fff7fcff7f8ff7f0feff07efe07efc07efc03ef801ef000ee000ec0004),
}


def grid(rows, a, t, b, d):
    """{y: 점들}의 a~b, t~d를 N×N 칸으로 줄인 비트 그림"""
    w, h, out = b - a + 1, d - t + 1, 0
    for j in range(N):
        y0, y1 = t + j * h // N, max(t + j * h // N, t + (j + 1) * h // N - 1)
        ys = (y0, (y0 + y1) // 2, y1)
        for i in range(N):
            x0, x1 = a + i * w // N, max(a + i * w // N, a + (i + 1) * w // N - 1)
            n = sum(rows.get(y, 0) >> x & 1 for y in ys for x in (x0, (x0 + x1) // 2, x1))
            if n >= 3:
                out |= 1 << (j * N + i)
    return out


def shapes(jazz=False):
    """→ [(글자, 글꼴, 그림, 가로/세로, 대문자 대비 높이, 대문자 대비 바닥 위치)]"""
    if "all" in _shapes:
        return _shapes["jazz" if jazz else "all"]
    out = []
    size = 72
    cell = 110
    for font in FONTS:  # 글꼴마다 한 장에 늘어놓고 한 번만 그린다
        chars = [ch for ch in ROOTS + TAIL + OTHERS if ch not in "Δ°"]
        page = fitz.open().new_page(width=cell * len(chars), height=140)
        for i, ch in enumerate(chars):
            page.insert_text((cell * i + 25, 90), ch, fontname=font, fontsize=size)
        pix = page.get_pixmap(colorspace=fitz.csGRAY)
        for i, ch in enumerate(chars):
            add_shape(out, pix, ch, font, 90, CAPS[font] * size, cell * i, cell)
    for kind, ch in ((1, "#"), (-1, "b")):
        page = fitz.open().new_page(width=140, height=140)
        doc = page.parent
        page.draw_line((0, 0), (0, 0))
        xref = page.get_contents()[0]
        g = 18
        doc.update_stream(xref, ("0 g\n" + draw_acc(kind, 50, 70, g)[0]).encode())
        add_shape(out, page.get_pixmap(colorspace=fitz.csGRAY), ch, "music", 95, 46, 0, 140)
    _shapes["jazz"] = out + [(ch, "jazz", v, ratio, 1, 0, fat(v)) for ch, (ratio, v) in JAZZ.items()]
    _shapes["all"] = out
    return _shapes["jazz" if jazz else "all"]


def add_shape(out, pix, ch, font, base, cap, left, width):
    rows, samples = {}, pix.samples
    for y in range(pix.height):
        line = samples[y * pix.stride + left:y * pix.stride + left + width]
        v = sum(1 << x for x, g in enumerate(line) if g < 128)
        if v:
            rows[y] = v
    if not rows:
        return
    allv = 0
    for v in rows.values():
        allv |= v
    a, b, t, d = (allv & -allv).bit_length() - 1, allv.bit_length() - 1, min(rows), max(rows)
    out.append((ch, font, grid(rows, a, t, b, d), (b - a + 1) / (d - t + 1), (d - t + 1) / cap, (base - 1 - d) / cap, 0))
    out[-1] = out[-1][:6] + (fat(out[-1][2]),)


LEFT = sum(((1 << N - 1) - 1) << j * N for j in range(N))  # 맨 오른쪽 칸을 뺀 모든 칸
ALL = (1 << N * N) - 1


def fat(v):
    """한 칸 옆까지 넓힌 그림 (획이 한 칸 어긋난 것은 같은 것으로 보려고)"""
    v |= (v & LEFT) << 1 | (v >> 1) & LEFT
    return (v | v << N | v >> N) & ALL


def score(glyph, shape):
    """0~1. 모양이 같은 정도에서 가로세로 비율 차이를 뺀다."""
    a, b = glyph["grid"], shape[2]
    same = 1 - 2.2 * ((a & ~shape[6]).bit_count() + (b & ~glyph["fat"]).bit_count()) / (N * N)
    r = glyph["ratio"] / shape[3]
    return same - .22 * min(1.5, max(r, 1 / r) - 1)


def glyphs_of(parts):
    """떨어진 점(i·j)을 몸통에 붙여 글자 단위로 만든다."""
    out = []
    for c in sorted(parts, key=lambda c: c["box"][0]):
        a, t, b, d = c["box"]
        host = next((g for g in out[-4:] if min(b, g["box"][2]) - max(a, g["box"][0]) > .5 * min(b - a, g["box"][2] - g["box"][0])
                     and (0 < g["box"][1] - d < .5 * G or 0 < t - g["box"][3] < .5 * G) and min(d - t, g["box"][3] - g["box"][1]) < .45 * G), None)
        if not host:  # 획이 끊겨 떨어진 세리프 조각
            host = next((g for g in out[-3:] if g["box"][0] < a < g["box"][2] + 4 and g["box"][1] - 2 <= t and d <= g["box"][3] + 2
                         and d - t < .5 * (g["box"][3] - g["box"][1]) and b - a < .3 * (g["box"][2] - g["box"][0])), None)
        if host:
            p, q, x, y = host["box"]
            host["box"] = (min(a, p), min(t, q), max(b, x), max(d, y))
            host["parts"].append(c)
        else:
            out.append(dict(box=c["box"], parts=[c]))
    return out


def look(g):
    rows = defaultdict(int)
    for c in g["parts"]:
        for y, a, b in c["runs"]:
            rows[y] |= mask(a, b)
    a, t, b, d = g["box"]
    g["grid"], g["ratio"] = grid(rows, a, t, b, d), (b - a + 1) / (d - t + 1)
    g["fat"] = fat(g["grid"])
    best = {}
    for s in shapes(g.get("jazz")):
        v = score(g, s)
        if v > best.get(s[0], (0,))[0]:
            best[s[0]] = (v, s[1], s[4], s[5], s[2])
    # 닮은 글자끼리(C·G, E·F, B·8)는 서로 다른 칸만 놓고 다시 겨룬다
    top = max(v[0] for v in best.values())
    rivals = [k for k, v in best.items() if v[0] > top - .1]
    for k in rivals:
        mine, worst = best[k], 1
        for q in rivals:
            if q == k:
                continue
            only, his = mine[4] & ~fat(best[q][4]), best[q][4] & ~fat(mine[4])  # 나만 가진 획, 상대만 가진 획
            cover = lambda v: (v & g["fat"]).bit_count() / v.bit_count() if v.bit_count() > 2 else .5
            worst = min(worst, .5 + .5 * (cover(only) - cover(his)))
        g.setdefault("duel", {})[k] = worst
    g["best"] = {k: (v[0] + (.16 * (g["duel"][k] - .5) if k in g["duel"] else -.08),) + v[1:] for k, v in best.items()}
    return g


def sure(g):
    if "best" not in g:
        look(g)
    return max(v[0] for v in g["best"].values())


def joined(parts, jazz=False):
    """덩어리들을 한 글자로 묶는다."""
    boxes = [c["box"] for c in parts]
    g = dict(box=(min(q[0] for q in boxes), min(q[1] for q in boxes), max(q[2] for q in boxes), max(q[3] for q in boxes)), parts=list(parts))
    g["h"], g["w"], g["jazz"] = g["box"][3] - g["box"][1] + 1, g["box"][2] - g["box"][0] + 1, jazz
    return g


def mend(chain, cap, r, gs):
    """확신이 낮은 글자는 끊긴 것(이웃과 합쳐 본다)이거나 붙은 것(둘로 나눠 본다)이다. 뚜렷이 나아질 때만 고치고, 모든 글자 목록 gs에도 반영한다."""
    out = list(chain)
    i = 0
    while i < len(out):
        g = out[i]
        if g["h"] < .3 * cap or sure(g) > .93:
            i += 1
            continue
        done = False
        for j in (i, i - 1):
            if 0 <= j < len(out) - 1 and out[j + 1]["box"][0] - out[j]["box"][2] < .12 * cap:
                both = joined(out[j]["parts"] + out[j + 1]["parts"], g["jazz"])
                if both["w"] < 1.4 * cap and sure(both) > max(.93, sure(g) + .06):
                    swap(gs, out[j:j + 2], [both])
                    out[j:j + 2] = [both]
                    i, done = j, True
                    break
        for j, n in ((i, 1), (i, 2), (i - 1, 2)):  # 혼자, 또는 옆 글자에 제 조각이 섞였을 때는 옆 글자와 함께 나눈다
            if done or j < 0 or j + n > len(out):
                continue
            old = out[j:j + n]
            both = joined([c for q in old for c in q["parts"]], g["jazz"])
            some = cut_glyph(both, cap) if .5 * cap < both["w"] < 2.6 * cap and (n == 1 or old[1]["box"][0] - old[0]["box"][2] < .12 * cap) else None
            if some and j == 0 and not root_of(some[0] if "best" in some[0] else look(some[0])):
                some = None  # 코드는 근음으로 시작한다
            if some:
                some = tear(both, [q["box"] for q in some], r)
                swap(gs, old, some)
                out[j:j + n] = some
                i, done = j + len(some) - 1, True
        i += 1
    return out


def swap(gs, old, new):
    at = next(i for i, q in enumerate(gs) if q is old[0])
    gs[at:at + 1] = new
    for g in old[1:]:
        gs[:] = [q for q in gs if q is not g]


def tear(g, boxes, r):
    """실제 덩어리도 글자 자리(boxes)대로 나눠 따로 지우고 옮길 수 있게 한다."""
    groups = [[] for _ in boxes]
    for c in g["parts"]:
        whole, first = c["runs"], True
        for k, (lo, _, hi, _) in enumerate(boxes):
            bits = clip(whole, lo, hi)
            if bits:
                if first:
                    first = False
                    c.update(boxed(bits))
                    groups[k].append(c)
                else:
                    r["parts"].append(dict(c, **boxed(bits)))
                    groups[k].append(r["parts"][-1])
    return [joined(q, g["jazz"]) for q in groups]


def clip(runs_, lo, hi):
    return [(y, max(p, lo), min(q, hi)) for y, p, q in runs_ if q >= lo and p <= hi]


def boxed(bits):
    ys = [q[0] for q in bits]
    return dict(runs=bits, box=(min(q[1] for q in bits), min(ys), max(q[2] for q in bits), max(ys)))


def cut_glyph(g, cap, depth=2):
    """붙은 글자들을 획이 얇은 세로줄에서 나눈다. 모두 뚜렷한 글자가 될 때만 → [글자, …] 또는 None"""
    whole = [q for c in g["parts"] for q in c["runs"]]
    a, _, b, _ = g["box"]
    ink = [0] * (b - a + 2)
    for y, p, q in whole:
        for x in range(p, q + 1):
            ink[x - a] += 1
    thin = [x for x in range(round(.2 * cap), b - a - round(.2 * cap)) if ink[x] < .3 * cap and ink[x] <= min(ink[x - 1], ink[x + 1])]
    best = None
    for x in sorted(thin, key=lambda x: (ink[x], x))[:16]:
        two = [joined([boxed(bits)], g["jazz"]) for bits in (clip(whole, a, a + x), clip(whole, a + x + 1, b)) if bits]
        if len(two) < 2 or sure(two[0]) < .9:
            continue
        if sure(two[1]) < .9 and depth and two[1]["w"] > .5 * cap:
            two[1:] = cut_glyph(two[1], cap, depth - 1) or two[1:]
        v = min(sure(q) for q in two)
        if v > max(.9, sure(g) + .03) and (best is None or v > best[0]):
            best = (v, two)
    return best and best[1]


def root_of(g):
    """대문자 A~G로 읽히면 (글자, 점수, 글꼴)"""
    best = g["best"]
    top = max(best, key=lambda k: best[k][0])
    ch = max(ROOTS, key=lambda k: best[k][0] if k in best else 0)
    if best[ch][0] < .84 or best[top][0] > best[ch][0] + .012 and top not in "c08":
        return None
    return ch, best[ch][0], best[ch][1]


def find_image_chords(r):
    """보통 글꼴로 먼저 읽고, 코드가 하나도 없으면 손글씨 느낌의 재즈 글꼴로 본다."""
    out, lost = read_chords(r)
    if out:
        return out, lost
    jazz, missed = read_chords(r, True)
    return (jazz, missed) if len(jazz) >= 3 else (out, lost)


def boxed_in(r, g):
    """네모 안에 든 글자(구간 표시 A·B)인가"""
    a, t, b, d = g["box"]
    return any(q[0] < a - 2 and q[1] < t - 2 and q[2] > b + 2 and q[3] > d + 2 and q[2] - q[0] < 6 * G and q[3] - q[1] < 6 * G for q in (c["box"] for c in r["parts"]))


def read_chords(r, jazz=False):
    """→ (코드 [dict(m, glyphs, root, acc, bass, bass_acc, cap, base, font)], 못 읽은 자리 [(x, y)])"""
    staves = r["staves"]
    text = []
    for c in r["parts"]:
        a, t, b, d = c["box"]
        if c["kind"] is None and not c["heads"] and c["runs"] and c.get("move") is None and .1 * G < d - t + 1 < (5.2 if jazz else 3) * G and b - a < 3 * G:
            y = (t + d) / 2
            if not any(s["ys"][0] - .4 * G < y < s["ys"][4] + .4 * G and s["x0"] < b for s in staves):
                text.append(c)
    if not text:
        return [], []
    gs = glyphs_of(text)
    for g in gs:
        g["h"], g["w"], g["jazz"] = g["box"][3] - g["box"][1] + 1, g["box"][2] - g["box"][0] + 1, jazz
    out, unread, used = [], [], set()
    below = lambda g: min((s["ys"][0] - g["box"][3] for s in staves if s["ys"][0] > g["box"][3]), default=1e9) < 8 * G
    for i, g in enumerate(gs):
        if not (.75 * G < g["h"] < (5 if jazz else 2.6) * G and .35 < g["w"] / g["h"] < 1.5 and below(g)) or id(g) in used or boxed_in(r, g):
            continue
        cap, base = g["h"], g["box"][3]
        near = [q for q in gs if q is not g and q["box"][3] > base - 1.3 * cap and q["box"][1] < base + .1 * cap and abs(q["box"][0] - g["box"][0]) < 14 * cap]
        if any(-.1 * cap < g["box"][0] - q["box"][2] < .42 * cap and q["h"] > .3 * cap for q in near):
            continue  # 낱말 가운데 글자
        root = root_of(look(g)) if "best" not in g else root_of(g)
        if not root:
            continue
        chain, x = [g], g["box"][2]
        for q in sorted((q for q in near if q["box"][0] > g["box"][0]), key=lambda q: q["box"][0]):
            if q["box"][0] - x > .55 * cap:
                break
            chain.append(q)
            x = max(x, q["box"][2])
        chain = mend(chain, cap, r, gs)
        got = split(chain, cap, base)
        if got:
            for one, part in got:
                out.append(dict(one, glyphs=part, cap=cap, base=base, x=part[0]["box"][0]))
            used |= {id(q) for q in chain}
        elif len(chain) < 9:
            unread.append((g, chain))
    # 같은 줄에 코드가 아닌 글자가 더 많으면 가사·제목이다
    kept = []
    for c in out:
        row = [q for q in gs if abs(q["box"][3] - c["base"]) < .35 * c["cap"] and q["h"] > .45 * c["cap"]]
        stray = [q for q in row if id(q) not in used]
        if len(stray) <= 1.2 * (len(row) - len(stray)):
            kept.append(c)
    if jazz and kept:  # 큰 코드 글자보다 훨씬 작은 것은 다른 글(END, 8VA)이다
        caps = sorted(c["cap"] for c in kept)
        kept = [c for c in kept if c["cap"] > .75 * caps[len(caps) // 2]]
    lost = []
    for g, chain in unread:
        peers = [c for c in kept if abs(c["base"] - g["box"][3]) < .3 * c["cap"] and .8 < g["h"] / c["cap"] < 1.25]
        if peers:
            lost.append(((g["box"][0] + chain[-1]["box"][2]) / 2, (g["box"][1] + g["box"][3]) / 2))
    return kept, lost


def split(chain, cap, base):
    """한 코드로 읽히면 그대로, 아니면 바짝 붙은 두세 코드로 나눠 본다 → [(코드, 글자들)]"""
    one = spell(chain, cap, base)
    if one:
        return [(one, chain)]
    for j in sorted(range(1, len(chain)), key=lambda j: chain[j - 1]["box"][2] - chain[j]["box"][0]):
        if chain[j]["h"] > .85 * cap and root_of(chain[j] if "best" in chain[j] else look(chain[j])):
            one = spell(chain[:j], cap, base)
            rest = one and split(chain[j:], cap, base)
            if rest:
                return [(one, chain[:j])] + rest
    return None


def spell(chain, cap, base):
    """글자 덩어리들을 코드 이름으로. 문법에 맞는 가장 그럴듯한 조합만 받는다."""
    choices = []
    for i, g in enumerate(chain):
        if "best" not in g:
            look(g)
        opts = []
        rel, foot = g["h"] / cap, (base - g["box"][3]) / cap
        for ch, (v, font, tall, low, _) in g["best"].items():
            if i == 0 and ch not in ROOTS or ch in OTHERS or ch in ROOTS and i and v < .84 or ch == "a" and rel > .8:
                continue
            if ch in "-" and not (g["ratio"] > 1.3 and .15 < foot < .8) or ch == "," and foot > .1 or ch == "+" and rel > .9:
                continue
            if ch == "/" and rel < .85 or ch == "m" and v < .9:
                continue
            opts.append((v, ch, font))
        opts.sort(reverse=True)
        opts = [o for o in opts if o[0] > max(.76, opts[0][0] - .06)][:5]
        if not opts:
            return None
        choices.append(opts)
    if len(choices) > 9:
        return None
    best = None
    choices = [c[:2] if len(choices) > 6 else c[:4] for c in choices]
    for combo in product(*choices):
        name = "".join(c[1] for c in combo)
        m = CHORD_RE.match(plain(name))
        if not m or not sensible(m):
            continue
        v = sum(c[0] for c in combo)
        if best is None or v > best[0]:
            best = (v, m, combo)
    if not best:
        return None
    _, m, combo = best
    k = 1 + len(m.group(2))
    out = dict(m=m, name=m.group(0), root=chain[0], acc=chain[1] if m.group(2) else None, font=combo[0][2], bass=None, bass_acc=None)
    if m.group(4):
        j = "".join(c[1] for c in combo).index("/") + 1
        out["bass"], out["bass_acc"] = chain[j], chain[j + 1] if m.group(5) else None
    return out


def plain(name):
    """재즈식 표기(Ma7·ma7, Mi7·mi7)를 흔한 표기로"""
    return re.sub(r"[Mm]i(?!n)", "m", re.sub(r"[Mm]a(?!j)", "maj", name))


KNOWN = ("ø", "°", "Δ", "maj", "min", "dim", "aug", "sus", "add", "alt", "omit", "no", "m", "M", "o", "+", "-", "#", "b", "(", ")", ",",
         "13", "11", "10", "2", "4", "5", "6", "7", "9")


def sensible(m):
    """꼬리가 실제로 쓰는 코드 기호로만 이루어졌는가 (1·3·8 같은 숫자 홀로는 없다)"""
    s = m.group(3)
    if s.count("(") != s.count(")"):
        return False
    while s:
        k = next((k for k in KNOWN if s.startswith(k)), None)
        if not k:
            return False
        s = s[len(k):]
    return True
