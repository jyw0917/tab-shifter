"""오선보 조옮김 (Finale/Maestro PDF, 높은음·낮은음자리표). 페이지 그리기 명령의 좌표를 직접 고친다.

핵심: 곡 전체를 같은 음정(반음 n, 음이름 L칸)으로 옮기면
  - 모든 음표 머리는 똑같이 L칸 움직이고
  - 임시표가 필요한 음도 원본과 정확히 같다(기호 모양만 새 조표에 맞게 바뀜).
기둥·꼬리는 묶음째 옮기되, 리듬 슬래시와 묶인 꼬리는 두고 기둥 길이만 바꾼다.
지원하지 않는 악보면 Unsupported를 던지고 아무것도 저장하지 않는다(일부 페이지만 바뀐 악보를 만들지 않으려고).
검증 도구: poc/check_notation.py
"""
import re
from collections import Counter, defaultdict

import fitz

from .transpose import SMUFL, find_chords, find_staves, find_tabs, page_chars, staff_tunings


class Unsupported(Exception):
    """이 악보의 오선보는 안전하게 옮길 수 없다."""


# Maestro 글자: 일반/맥 인코딩(사설 영역) 둘 다
MAC = {0xCF: "œ", 0xFA: "˙", 0xC0: "¿", 0xF3: "Û", 0xEE: "Ó", 0xCE: "Œ", 0xE4: "‰", 0xC5: "≈", 0xB7: "∑", 0xBA: "∫", 0xDC: "‹"}
HEADS = set("œ˙w¿O")
SLASH = set("Û")
RESTS = set("ÓŒ‰≈∑®")
FLAGS = set("JjKkRr")
ACC = {"#": 1, "b": -1, "n": 0, "∫": -2, "‹": 2}
SIG = {1: [8, 5, 9, 6, 3, 7, 4], -1: [4, 7, 3, 6, 2, 5, 1]}  # 높은음자리표 조표 자리 (맨 아랫줄=0)
CLEF = {"&": (0, 2), "V": (0, 2), "?": (-2, 4)}  # 음자리표 → (조표 자리 차이, 맨 아랫줄 음이름 C=0)
ARTIC = set(">^v-")  # 악센트·마르카토·테누토
SHARP_ORDER = [3, 0, 4, 1, 5, 2, 6]  # F C G D A E B (C=0)

TOK = re.compile(rb"\s+|%[^\r\n]*|<<|>>|<[0-9A-Fa-f\s]*>|/[^\s()<>\[\]{}/%]*|[\[\]]|[+-]?(?:\d+\.?\d*|\.\d+)(?![^\s()<>\[\]{}/%])|[^\s()<>\[\]{}/%]+")


def lex(s):
    i, args = 0, []
    while i < len(s):
        if s[i:i + 1] == b"(":
            j, dep = i + 1, 1
            while dep:
                if j >= len(s):
                    raise Unsupported("string")
                c = s[j:j + 1]
                if c == b"\\":
                    j += 1
                elif c == b"(":
                    dep += 1
                elif c == b")":
                    dep -= 1
                j += 1
            args.append(s[i:j])
            i = j
            continue
        m = TOK.match(s, i)
        t = m.group(0)
        i = m.end()
        if t.isspace() or t[:1] == b"%":
            continue
        if t[:1] in b"/<>[]+-.0123456789" or t in (b"true", b"false", b"null"):
            args.append(t)
        else:
            if t == b"BI":
                raise Unsupported("inline image")
            yield args, t
            args = []


def unstr(t):
    if t[:1] == b"<":
        h = re.sub(rb"\s", b"", t[1:-1])
        return bytes.fromhex((h + b"0" * (len(h) % 2)).decode())
    out, i, s = bytearray(), 0, t[1:-1]
    esc = {b"n": 10, b"r": 13, b"t": 9, b"b": 8, b"f": 12}
    while i < len(s):
        c = s[i:i + 1]
        if c != b"\\":
            out += c
            i += 1
            continue
        m = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
        if m:
            out.append(int(m.group(0), 8) & 255)
            i += 1 + m.end()
        else:
            e = s[i + 1:i + 2]
            if e == b"\r" and s[i + 2:i + 3] == b"\n":
                i += 1
            elif e not in b"\r\n":
                out.append(esc.get(e, e[0]))
            i += 2
    return bytes(out)


def mul(a, b):
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def app(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def inv(m, x, y):
    d = m[0] * m[3] - m[1] * m[2]
    x, y = x - m[4], y - m[5]
    return (x * m[3] - y * m[2]) / d, (y * m[0] - x * m[1]) / d


PAINT = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}


def parse(page):
    """→ ops[(args, op)], glyphs[...], subs[...] (좌표는 PDF 좌표계, 위가 +)"""
    doc = page.parent
    if page.rotation or tuple(page.mediabox)[:2] != (0, 0) or page.cropbox != page.mediabox:
        raise Unsupported("page box")
    ops = list(lex(page.read_contents()))
    type0 = {f[4].encode() for f in page.get_fonts(full=True) if f[2] == "Type0" and f[6] == 0}
    # 워터마크(Do) 없이 글자 순서를 뽑아 명령과 1:1로 짝짓는다
    tmp = fitz.open()
    tmp.insert_pdf(doc, from_page=page.number, to_page=page.number)
    tp = tmp[0]
    x = tp.get_contents()[0]
    tmp.update_stream(x, b"\n".join(b" ".join(a + [o]) for a, o in ops if o != b"Do"))
    tp.set_contents(x)
    tp = tmp.reload_page(tp)
    H = page.rect.height
    trace, prev = [], None
    for sp in tp.get_texttrace():
        # 채우기+테두리(2 Tr) 글자는 두 번 나온다
        if prev is not None and sp["type"] == 1 and prev["type"] == 0 and [c[2] for c in sp["chars"]] == [c[2] for c in prev["chars"]]:
            continue
        prev = sp
        trace += [(c, sp) for c in sp["chars"] if c[1] >= 0]

    ctm, stack, tm = (1, 0, 0, 1, 0, 0), [], (1, 0, 0, 1, 0, 0)
    font, fs, lw, tr = None, 1, 1, b"0"
    glyphs, subs, cur, start, pt = [], [], [], None, (0, 0)
    for i, (a, o) in enumerate(ops):
        if o == b"q":
            stack.append((ctm, font, fs, lw, tr))
        elif o == b"Q":
            ctm, font, fs, lw, tr = stack.pop()
        elif o == b"cm":
            ctm = mul(tuple(map(float, a)), ctm)
        elif o == b"w":
            lw = float(a[0])
        elif o == b"BT":
            tm = (1, 0, 0, 1, 0, 0)
        elif o == b"Tf":
            font, fs = a[0][1:], float(a[1])
        elif o == b"Tr":
            tr = a[0]
        elif o == b"Tm":
            tm = tuple(map(float, a))
        elif o in (b"Tj", b"TJ", b"'", b'"'):
            for k, t in enumerate(a):
                if t[:1] not in b"(<":
                    continue
                raw, w = unstr(t), 2 if font in type0 else 1
                for j in range(0, len(raw), w):
                    c, sp = trace[len(glyphs)]
                    u = c[0]
                    music = 0xE000 <= u <= 0xF0FF or "Maestro" in sp["font"]
                    ch = MAC.get(u - 0xF000, chr(u - 0xF000)) if 0xF020 <= u <= 0xF0FF else SMUFL.get(u, chr(u))
                    glyphs.append(dict(op=i, arg=k, raw=raw[j:j + w], ch=ch, music=music, x=c[2][0], y=H - c[2][1],
                                       w=c[3][2] - c[3][0], size=sp["size"], m=mul(tm, ctm), fs=fs, tr=tr, dx=0, dy=0, hide=False))
        elif o in (b"m", b"l", b"c", b"v", b"y", b"h", b"re"):
            if start is None:
                start = i
            v = list(map(float, a))
            if o == b"re":
                X, Y, W, Hh = v
                cur.append([("m", (X, Y)), ("l", (X + W, Y)), ("l", (X + W, Y + Hh)), ("l", (X, Y + Hh)), ("h",)])
            elif o == b"m":
                cur.append([("m", (v[0], v[1]))])
                pt = (v[0], v[1])
            elif o == b"h":
                cur[-1].append(("h",))
            else:
                P = [(v[q], v[q + 1]) for q in range(0, len(v), 2)]
                if o == b"v":
                    P = [pt] + P
                if o == b"y":
                    P = P + [P[-1]]
                cur[-1].append(("l" if o == b"l" else "c",) + tuple(P))
                pt = P[-1]
        elif o in PAINT:
            if start is not None:
                clip = any(ops[q][1] in (b"W", b"W*") for q in range(start, i))
                for s in cur:
                    if len(s) > 1 and not clip and o != b"n":
                        P = [app(ctm, *p) for seg in s for p in seg[1:]]
                        subs.append(dict(a=start, b=i, segs=s, ctm=ctm, paint=o, lw=lw, curve=any(g[0] == "c" for g in s), pts=P,
                                         x0=min(p[0] for p in P), x1=max(p[0] for p in P), y0=min(p[1] for p in P),
                                         y1=max(p[1] for p in P), fx=None, dy=0, hide=False, new=None))
            cur, start = [], None
    if len(glyphs) != len(trace):
        raise Unsupported("glyph count mismatch %d/%d" % (len(glyphs), len(trace)))
    return ops, glyphs, subs


# ---------------------------------------------------------------- 그리기
def num(*v):
    return " ".join("%.3f" % x for x in v)


def draw_acc(kind, x, y, g):
    """임시표를 벡터로 그린다. x=왼쪽, y=음 높이, g=오선 간격. → (명령, 폭)"""
    o = []
    poly = lambda P: o.append(" ".join(num(x + px * g, y + py * g) + (" l" if k else " m") for k, (px, py) in enumerate(P)) + " h f")
    if kind == 1:
        for c, d in ((.30, -.08), (.68, .08)):
            poly([(c - .045, -1.38 + d), (c + .045, -1.38 + d), (c + .045, 1.38 + d), (c - .045, 1.38 + d)])
        for c in (-.5, .5):
            poly([(0, c - .27), (.98, c - .03), (.98, c + .27), (0, c + .03)])
        return "\n".join(o), .98 * g
    if kind == 0:
        poly([(0, -.78), (.09, -.78), (.09, 1.38), (0, 1.38)])
        poly([(.56, -1.38), (.65, -1.38), (.65, .78), (.56, .78)])
        for c in (-.5, .5):
            poly([(0, c - .24), (.65, c - .08), (.65, c + .2), (0, c + .04)])
        return "\n".join(o), .65 * g
    if kind == -1:
        poly([(0, -.7), (.1, -.7), (.1, 1.75), (0, 1.75)])
        p = lambda *q: num(*[(x if k % 2 == 0 else y) + c * g for k, c in enumerate(q)])
        o.append(p(.02, -.72) + " m " + p(.45, -.42, .82, -.1, .82, .25) + " c " + p(.82, .62, .38, .7, .08, .34) + " c "
                 + p(.08, .2) + " l " + p(.34, .45, .54, .42, .54, .17) + " c " + p(.54, -.08, .3, -.36, .08, -.5) + " c h f")
        return "\n".join(o), .8 * g
    if kind == -2:
        a, w = draw_acc(-1, x, y, g)
        b, w2 = draw_acc(-1, x + w * .9, y, g)
        return a + "\n" + b, w * .9 + w2
    if kind == 2:
        for s in (1, -1):
            poly([(0, -.5 * s), (.14, -.5 * s), (1, .5 * s), (.86, .5 * s)])
        for px, py in ((0, -.5), (.72, -.5), (0, .22), (.72, .22)):
            poly([(px, py), (px + .28, py), (px + .28, py + .28), (px, py + .28)])
        return "\n".join(o), g
    raise Unsupported("임시표 %s" % kind)


def sig_alter(fifths, letter):
    k = SHARP_ORDER.index(letter % 7)
    return 1 if fifths > 0 and k < fifths else -1 if fifths < 0 and 6 - k < -fifths else 0


def clef_at(st, x):
    """x 자리에 걸린 음자리표. 단 중간에 바뀌면 그 뒤 음표부터 새 음자리표로 읽는다."""
    return CLEF[([c["ch"] for c in st["clefs"] if c["x"] < x] or ["&"])[-1]]


def choose_interval(fifths, n):
    """새 조표의 기호가 가장 적은 음이름 이동 칸수 L과 조표 변화량."""
    best = min((abs(fifths + 7 * n - 12 * L), abs(L * 12 - n * 7), L) for L in range(-5, 6))
    return best[2], 7 * n - 12 * best[2]


ADV = {1: 1.02, -1: .9}  # 조표 기호 간격 (오선 간격 단위)


def make_room(page, staves, glyphs, mus, subs, vert, stat):
    """새 조표가 길어져 첫 음과 겹치면, 그 마디의 기호 폭은 두고 빈틈만 줄여 자리를 만든다.

    같은 단(system)의 오선보·타브·코드·가사가 함께 움직인다.
    """
    H = page.rect.height
    allst = [(H - ys[-1], H - ys[0], x0, x1) for ys, x0, x1 in find_staves(page) if len(ys) in (4, 5, 6) and x1 - x0 > 40]
    systems = []  # 왼쪽 끝 세로선으로 이어진 보표 묶음
    for b, t, x0, x1 in sorted(allst, key=lambda a: -a[1]):
        link = systems and any(abs(v["x0"] - x0) < 2 and v["y1"] > systems[-1][0] + 1 and v["y0"] < t - 1 for v in vert)
        if link:
            systems[-1][0] = b
        else:
            systems.append([b, t])
    hd = [g for g in mus if "st" in g]
    walls = [v for v in vert if not any(min(abs(v["x0"] - h["x"]), abs(v["x0"] - h["x"] - h["w"])) < 1.3 and v["y0"] - 2 < h["y"] < v["y1"] + 2 for h in hd)]
    for i, (b, t) in enumerate(systems):
        lo = systems[i + 1][1] + .78 * (b - systems[i + 1][1]) if i + 1 < len(systems) else 0
        hi = t + .78 * (systems[i - 1][0] - t) if i else t + 45
        inside = [st for st in staves if b - 1 < st["bot"] < t + 1]
        zones = defaultdict(list)
        for st in inside:
            for s in st["sigs"]:
                f, g = s["new"], st["g"]
                ids = {id(a) for a in s["run"] + s.get("cancel", [])}
                bars = [v["x0"] for v in walls if v["y0"] < st["bot"] + 1 and v["y1"] > st["top"] - 1 and v["x0"] > s["x"] + g]
                zones[round(s["x"] / 6)].append((s["x"], s["x"] + (ADV[1 if f > 0 else -1] * abs(f) + .8) * g, ids, min(bars + [st["x1"]])))
        for z in zones.values():
            sx, want, bar = min(q[0] for q in z), max(q[1] for q in z), min(q[3] for q in z)
            ids = set().union(*[q[2] for q in z])
            # 움직이지 않는 덩어리: 음표·쉼표·박자표·타브 숫자
            col = sorted((g["x"], g["x"] + g["w"]) for g in glyphs if sx + .5 < g["x"] < bar - 1 and id(g) not in ids and not g["ch"].isspace()
                         and any(y0 - 14 < g["y"] < y1 + 10 for y0, y1, _, _ in allst if b - 1 < y0 < t + 1)
                         and (g["music"] and g["ch"] not in "~" or g["ch"].isdigit() and any(y0 - 4 < g["y"] < y1 + 2 for y0, y1, _, _ in allst)))
            blocks = []
            for a, c in col:
                if blocks and a < blocks[-1][1] + .8:
                    blocks[-1][1] = max(blocks[-1][1], c)
                else:
                    blocks.append([a, c])
            if not blocks or want <= blocks[0][0]:
                continue
            need = want - blocks[0][0]
            edges = [q[0] for q in blocks[1:]] + [bar]
            gaps = [max(0, e - q[1]) for q, e in zip(blocks, edges)]
            k = max(.3, 1 - need / (sum(gaps) or 1))
            shift = (1 - k) * sum(gaps)
            knots = [(sx, 0)]
            for (a, c), gap in zip(blocks, gaps):
                knots += [(a - .6, shift), (c + .3, shift)]
                shift -= gap * (1 - k)
            knots.append((bar - .5, 0))
            stat["room_made" if k > .3 else "room_short"] += 1

            def fx(x, kn=knots):
                for (x0, d0), (x1, d1) in zip(kn, kn[1:]):
                    if x0 <= x <= x1:
                        return d0 + (d1 - d0) * (x - x0) / max(x1 - x0, 1e-6)
                return 0

            top = hi if i else t + 32  # 첫 단 위의 쪽 머리글(제목)은 건드리지 않는다
            band = [g for g in glyphs if lo < g["y"] < top and id(g) not in ids]
            on = lambda g: any(y0 - 2 < g["y"] < y1 + 2 for y0, y1, _, _ in allst)
            done = []
            for g in sorted((g for g in band if not g["ch"].isspace()), key=lambda g: g["x"]):
                word = None
                if not on(g) and not ("st" in g or g["ch"] in FLAGS and g["music"]):  # 코드·가사·글은 낱말째 움직인다
                    word = next((q for q in reversed(done[-40:]) if abs(q["y"] - g["y"]) < (6 if q["music"] or g["music"] else 3) and -1.6 < g["x"] - q["x"] - q["w"] < .3 * g["size"]), None)
                    done.append(g)
                if word:
                    g["dx"] = word["dx"]
                elif sx + .5 < g["x"] < bar - 1:
                    g["dx"] += fx(g["x"] + min(1, g["w"] / 2))
            for s in subs:
                if lo < (s["y0"] + s["y1"]) / 2 < hi and s["x1"] > sx and s["x0"] < bar and any(fx(q[0]) for q in s["pts"]):
                    s["fx"] = fx if not s["fx"] else (lambda x, a=s["fx"], c=fx: a(x) + c(x))


def chord_glyphs(page, glyphs):
    """→ [(기준점, 그 코드의 글자들)] 첫 글자가 루트."""
    H = page.rect.height
    at = defaultdict(list)
    for g in glyphs:
        at[round(g["x"]), round(H - g["y"])].append(g)
    return [(c["chars"][0]["origin"], [g for ch in c["chars"] for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                                       for g in at[round(ch["origin"].x) + dx, round(ch["origin"].y) + dy]
                                       if abs(g["x"] - ch["origin"].x) < .6 and abs(H - g["y"] - ch["origin"].y) < .6])
            for c in find_chords(page_chars(page), find_staves(page))]


def lift_chords(page, staves, heads, stems, chords, glyphs, stat, gap=1.5, curves=()):
    """음표가 위로 올라와 코드 글자와 부딪히면 그 단의 코드 줄을 윗단과의 빈틈 안에서 올린다."""
    H = page.rect.height
    bottoms = [H - ys[-1] for ys, x0, x1 in find_staves(page)]  # 도돌이 괄호선도 포함
    rows = defaultdict(list)
    for o, gl in chords:
        below = [st for st in staves if 0 < H - o.y - st["top"] < 60]
        if below:
            st = max(below, key=lambda st: st["top"])
            rows[id(st)].append((st, H - o.y, gl))
    for row in rows.values():
        st = row[0][0]
        tops = [(h["x"] + h["dx"], h["x"] + h["dx"] + h["w"], h["y"] + h["dy"] + .5 * st["g"]) for h in heads if h["st"] is st and h["dy"] > 0]
        tops += [(h["x"] + h["dx"] - 1.3 * st["g"], h["x"] + h["dx"], h["y"] + h["dy"] + 1.75 * st["g"]) for h in heads
                 if h["st"] is st and h["dy"] > 0 and "acc" in h]
        for s in stems:
            if not s["fixed"] and s["heads"][0]["st"] is st and s["dy"] > 0:
                d = s["heads"][0]["dx"]
                tops.append((s["x0"] + d - .5, s["x0"] + d + .5, s["y1"] + s["dy"]))
        for c in curves:  # 음표와 함께 올라온 이음줄: 짧은 조각으로 나눠 그 자리의 높이를 본다
            if c["dy"] > 0 and st["bot"] < c["y1"] < st["top"] + 30:
                tops += [(x - 2, x + 2, y + c["dy"]) for x, y in c["pts"]]
        need = 0
        for _, y, gl in row:
            if gl:
                a, b = min(g["x"] + g["dx"] for g in gl) - 1, max(g["x"] + g["dx"] + g["w"] for g in gl) + 1
                need = max([need] + [t + gap - y for x0, x1, t in tops if x0 < b and x1 > a])
        if need > 0:
            y = max(q[1] for q in row)
            room = min([b - y - 9 for b in bottoms if b > y + 1] + [H - y - 12])
            mine = {id(g): g for _, _, gl in row for g in gl}
            above = [q for q in glyphs if y + 4 < q["y"] < y + 45 and id(q) not in mine and not q["music"] and not q["ch"].isspace()]
            for g in mine.values():  # 제목·반복 기호 같은 다른 글자 바로 아래까지만
                room = min([room] + [q["y"] - .25 * q["size"] - g["y"] - .8 * min(g["size"], 10) for q in above
                                     if q["x"] < g["x"] + g["dx"] + g["w"] + 2 and q["x"] + q["w"] > g["x"] + g["dx"] - 2])
            for g in mine.values():
                g["dy"] += max(0, min(need, room))
            stat["chords_lifted" if need <= room else "chords_tight"] += 1


# ---------------------------------------------------------------- 페이지 처리
def convert_page(page, n, state, strict=False):
    ops, glyphs, subs = parse(page)
    H = page.rect.height
    staves = []
    for ys, x0, x1 in find_staves(page):
        if len(ys) == 5 and x1 - x0 > 40:
            staves.append(dict(bot=H - ys[-1], top=H - ys[0], g=(ys[-1] - ys[0]) / 4, x0=x0, x1=x1))
    mus = [g for g in glyphs if g["music"] and not g["ch"].isspace()]
    horiz = [s for s in subs if not s["curve"] and s["y1"] - s["y0"] < .9 and 3 < s["x1"] - s["x0"] < 16]
    vert = [s for s in subs if not s["curve"] and s["x1"] - s["x0"] < .9 and s["y1"] - s["y0"] > 3]
    pos = lambda st, y: (y - st["bot"]) / (st["g"] / 2)
    stat, extra = Counter(), []

    def ledgers(st, x0, x1, p):
        """머리 위치 p까지 필요한 덧줄들. 하나라도 없으면 None"""
        need = list(range(10, p + 1, 2)) if p > 8 else list(range(-2, p - 1, -2))
        got = []
        for q in need:
            y = st["bot"] + q * st["g"] / 2
            hit = [h for h in horiz if abs((h["y0"] + h["y1"]) / 2 - y) < .6 and h["x0"] < x1 - 1 and h["x1"] > x0 + 1]
            if not hit:
                return None
            got += hit
        return got

    # 1) 머리 → 보표
    heads, slashes = [], [g for g in mus if g["ch"] in SLASH]
    for g in mus:
        if g["ch"] not in HEADS:
            continue
        for st in sorted(staves, key=lambda s: max(s["bot"] - g["y"], g["y"] - s["top"], 0)):
            p = pos(st, g["y"])
            if not st["x0"] < g["x"] < st["x1"] or not -14 < p < 22 or abs(p - round(p)) > .3:
                continue
            led = ledgers(st, g["x"], g["x"] + g["w"], round(p))
            if led is None:
                continue
            g.update(st=st, p=round(p), led=led)
            heads.append(g)
            break
        else:
            stat["unassigned_head"] += 1

    # 가운데 줄의 ×(뮤트)는 음높이가 없는 리듬 표시라 슬래시처럼 제자리에 둔다
    mute = [h for h in heads if h["ch"] == "¿" and h["p"] == 4
            and not any(o["ch"] != "¿" and o["st"] is h["st"] and abs(o["x"] - h["x"]) < 1 for o in heads)]
    ids = {id(h) for h in mute}
    heads = [h for h in heads if id(h) not in ids]
    for h in mute:
        del h["st"]
    slashes += mute

    # 2) 조표와 임시표
    taken = set()
    for st in staves:
        inside = sorted((g for g in mus if st["bot"] - st["g"] < g["y"] < st["top"] + st["g"] and st["x0"] - 5 < g["x"] < st["x1"]), key=lambda g: g["x"])
        clefs = st["clefs"] = [g for g in inside if g["ch"] in "&V" or g["ch"] == "?" and abs(pos(st, g["y"]) - 6) < .5]
        full = [c for c in clefs if c["size"] > .9 * max(q["size"] for q in clefs)]  # 작은 것은 단 중간의 음자리표 바꿈
        st["sigs"] = []
        if any(g["ch"] in "?Bt" and g not in clefs and 0 < g["x"] - st["x0"] < 6 * st["g"] for g in inside):
            raise Unsupported("clef")  # 가온음자리표 등
        if strict and not (clefs and clefs[0]["x"] - st["x0"] < 6 * st["g"]) and any(h["st"] is st for h in heads):
            raise Unsupported("음자리표를 찾지 못한 보표")
        accs = sorted((g for g in mus if g["ch"] in ACC and st["bot"] - 5 * st["g"] < g["y"] < st["top"] + 5 * st["g"]
                       and st["x0"] < g["x"] < st["x1"]), key=lambda g: g["x"])
        k = 0
        while k < len(accs):
            run = []
            sign = ACC[accs[k]["ch"]]
            low = clef_at(st, accs[k]["x"])[0]
            while sign in SIG and k + len(run) < len(accs) and len(run) < 7:
                a = accs[k + len(run)]
                if ACC[a["ch"]] != sign or abs(pos(st, a["y"]) - SIG[sign][len(run)] - low) > .35 \
                        or run and a["x"] - run[-1]["x"] > 2.2 * st["g"]:
                    break
                run.append(a)
            x = accs[k]["x"]
            after_clef = any(0 < x - c["x"] < 7 * st["g"] for c in full)
            if len(run) == 1 and after_clef and not any(2 < abs(c["y"] - st["bot"]) < 170 and abs(c["x"] - x) < 1 and c["ch"] == run[0]["ch"]
                                                        for c in mus if c is not run[0])                     and any(h["st"] is st and abs(h["y"] - run[0]["y"]) < .3 * st["g"] and 0 < h["x"] - x < 2.6 * st["g"] for h in heads):
                run = []  # 첫 음에 붙은 임시표 (조표라면 위아래 보표에도 같은 자리에 있다)
            if run and after_clef:
                st["sigs"].append(dict(x=x, f=sign * len(run), run=run))
                taken.update(id(a) for a in run)
                k += len(run)
            else:
                k += 1
        if clefs and not st["sigs"]:
            st["sigs"].append(dict(x=clefs[0]["x"] + 3.1 * st["g"], f=0, run=[]))
        # 중간 조바꿈: 겹세로줄 바로 뒤의 (제자리표들) + 새 조표
        bars = sorted((s["x0"] + s["x1"]) / 2 for s in vert + [s for s in subs if not s["curve"] and .9 <= s["x1"] - s["x0"] < 4]
                      if s["y0"] < st["bot"] + 1 and s["y1"] > st["top"] - 1)
        for b1, b2, b3 in zip([-99] + bars, bars, bars[1:] + [1e9]):
            double = .8 < b2 - b1 < 5
            if .8 < b3 - b2 < 5 or not (double or strict) or not st["sigs"] or b2 < st["sigs"][-1]["x"]:
                continue
            low = clef_at(st, b2)[0]
            cl, last = [], b2
            for a in accs:
                if id(a) not in taken and a["x"] > b2 and a["x"] - last < (4 if not cl else 2.2) * st["g"]:
                    cl.append(a)
                    last = a["x"]
            prev = st["sigs"][-1]["f"]
            k = 0
            old = SIG[1 if prev > 0 else -1][:abs(prev)]
            while k < len(cl) and cl[k]["ch"] == "n" and any(abs(pos(st, cl[k]["y"]) - q - low) < .35 for q in old):
                k += 1
            run = []
            for a in cl[k:]:
                sg = ACC[cl[k]["ch"]]
                if sg not in SIG or a["ch"] != cl[k]["ch"] or len(run) > 6 or abs(pos(st, a["y"]) - SIG[sg][len(run)] - low) > .35:
                    break
                run.append(a)
            whole = cl[:k] + run
            if not whole or any(h["st"] is st and abs(h["y"] - a["y"]) < .3 * st["g"] and 0 < h["x"] - a["x"] < 2.2 * st["g"]
                                for h in heads for a in whole):
                continue  # 첫 음에 붙은 보통 임시표
            if not double and not all(any(st["g"] * 5 < abs(c["y"] - a["y"]) < 170 and abs(c["x"] - a["x"]) < 1 and c["ch"] == a["ch"] for c in mus) for a in whole):
                continue  # 홑세로줄 뒤에서는 위아래 보표에 나란히 있어야 조바꿈으로 본다
            f = (ACC[run[0]["ch"]] * len(run)) if run else 0
            st["sigs"].append(dict(x=whole[0]["x"], f=f, run=run, cancel=cl[:k], prev=st["sigs"][-1], end=True))
            taken.update(id(a) for a in whole)
            stat["key_change"] += 1
    sigs = [s for st in staves for s in st["sigs"]]
    if sigs and "L" not in state:
        state["f"] = Counter(s["f"] for s in sigs).most_common(1)[0][0]
        state["L"], state["df"] = choose_interval(state["f"], n)
    if "L" not in state:
        return None
    for s in sigs:  # 중간에 조가 바뀌면 그 조에 맞는 음정을 따로 고른다
        s["L"], s["df"] = choose_interval(s["f"], n)
        s["new"] = s["f"] + s["df"]
    for st in sorted(staves, key=lambda st: -st["top"]):  # 코드 표기도 그 자리의 조표를 따른다
        here = [(s["x"], (s["L"] % 7, s["new"] < 0)) for s in st["sigs"]] or state.get("carry") or [(0, (state["L"] % 7, state["f"] + state["df"] < 0))]
        state["carry"] = [(0, here[-1][1])]
        state.setdefault("plans", {}).setdefault(page.number, []).append((H - st["top"], here))

    for h in heads:
        s = ([s for s in h["st"]["sigs"] if s["x"] < h["x"]] or [None])[-1]
        if s:
            state["last"] = s
        h["sig"] = s or state.get("last") or sigs[0]
        h["dy"] = h["sig"]["L"] * h["st"]["g"] / 2
        for l in h["led"]:
            l["hide"] = True
    make_room(page, staves, glyphs, mus, subs, vert, stat)
    chords = chord_glyphs(page, glyphs)
    for _, gl in chords:  # 단 경계에 걸친 코드의 글자가 흩어지지 않게 루트와 함께 움직인다
        for g in gl:
            g["dx"] = gl[0]["dx"]
    # 조표 다시 쓰기: 같은 종류면 앞에서부터 겹치는 만큼 그대로 쓴다
    for st in staves:
        for s in st["sigs"]:
            low = clef_at(st, s["x"] + .1)[0]
            f = s["new"]
            sign = 1 if f > 0 else -1
            keep = min(abs(f), len(s["run"])) if f and s["f"] * f > 0 else 0
            if s.get("cancel") is not None:  # 조바꿈은 통째로 다시 그린다 (제자리표는 C조가 될 때만)
                keep = 0
                for a in s["cancel"]:
                    a["hide"] = True
                if f == 0 and s["prev"]["new"]:
                    pf, x = s["prev"]["new"], s["x"]
                    for q in SIG[1 if pf > 0 else -1][:abs(pf)]:
                        extra.append(draw_acc(0, x, st["bot"] + (q + low) * st["g"] / 2, st["g"])[0])
                        x += .85 * st["g"]
            for a in s["run"][keep:]:
                a["hide"] = True
            if keep < abs(f):
                ids = {id(a) for a in s["run"] + s.get("cancel", [])}
                nxt = [g["x"] + g["dx"] for g in mus if g["x"] > s["x"] + .1 and id(g) not in ids and st["bot"] - st["g"] < g["y"] < st["top"] + st["g"]]
                adv = ADV[sign] * st["g"]
                x = s["x"] if not keep else s["run"][keep - 1]["x"] + adv
                room = min(nxt + [st["x1"]]) - .3 * st["g"] - x
                cnt = abs(f) - keep
                if adv * cnt > room:
                    adv = max(.6 * st["g"], room / cnt)
                    stat["tight_sig"] += 1
                for q in range(keep, abs(f)):
                    extra.append(draw_acc(sign, x, st["bot"] + (SIG[sign][q] + low) * st["g"] / 2, st["g"])[0])
                    x += adv
            stat["sig"] += 1
    # 임시표: 오른쪽 같은 높이의 머리에 붙어 있다
    for a in mus:
        if a["ch"] not in ACC or id(a) in taken:
            continue
        c = [h for h in heads if -1 < h["x"] - a["x"] < 9 * h["st"]["g"] and abs(h["y"] - a["y"]) < .3 * h["st"]["g"]]
        if not c:
            if any(st["bot"] - 4 < a["y"] < st["top"] + 4 for st in staves):
                stat["lone_acc"] += 1
            continue
        h = min(c, key=lambda h: h["x"])
        st, letter = h["st"], h["p"] + clef_at(h["st"], h["x"])[1]
        delta = ACC[a["ch"]] - sig_alter(h["sig"]["f"], letter)
        new = sig_alter(h["sig"]["new"], letter + h["sig"]["L"]) + delta
        stat["acc"] += 1
        h["acc"] = (ACC[a["ch"]], new)
        if new == ACC[a["ch"]]:
            a["dy"] = h["dy"]
        else:
            a["hide"] = True
            g = st["g"] * min(1, a["size"] / (4 * st["g"]))
            w = draw_acc(new, 0, 0, g)[1]
            old_w = {1: .98, 0: .65, -1: .8, -2: 1.5, 2: 1}[ACC[a["ch"]]] * g
            extra.append(draw_acc(new, a["x"] + a["dx"] + old_w - w, a["y"] + h["dy"], g)[0])
            stat["acc_changed"] += 1

    # 3) 기둥·꼬리 묶음
    def touch(s, g):
        x = (s["x0"] + s["x1"]) / 2
        return min(abs(x - g["x"]), abs(x - g["x"] - g["w"])) < 1.3 and s["y0"] - 2 < g["y"] < s["y1"] + 2

    def cross(s, g):
        """×의 기둥은 머리에서 한 칸쯤 떨어져 시작한다 (아래로 = 왼쪽 끝, 위로 = 오른쪽 끝)."""
        x = (s["x0"] + s["x1"]) / 2
        return g["ch"] == "¿" and (abs(x - g["x"]) < 1 and 2 < g["y"] - s["y1"] < 6 or abs(x - g["x"] - g["w"]) < 1 and 2 < s["y0"] - g["y"] < 6)

    stems = []
    for s in vert:
        hs = [h for h in heads if touch(s, h)]
        if not any(s["y0"] <= h["y"] <= s["y1"] for h in hs):
            if any(cross(s, g) for g in mute):
                hs = []
            else:
                hs = [h for h in heads if cross(s, h)] or hs
        fixed = not hs and any(touch(s, dict(g, y=min(max(g["y"], s["y0"]), s["y1"]))) and s["y0"] - 8 < g["y"] < s["y1"] + 8 for g in slashes)
        if not hs and not fixed:
            continue
        if hs and s["y1"] - s["y0"] > 60:  # 세로줄이거나, 두 보표에 걸친 기둥
            bar = any(abs(s["y0"] - st["bot"]) < 1 for st in staves) and any(abs(s["y1"] - st["top"]) < 1 for st in staves)
            if not strict or bar or s["y1"] - s["y0"] > 130:
                continue
        s.update(heads=hs, fixed=fixed, grp=len(stems))
        stems.append(s)
    root = list(range(len(stems)))

    def find(i):
        while root[i] != i:
            i = root[i]
        return i

    beams = []
    for b in subs:
        if b["curve"] or b["paint"] in (b"S", b"s") or b["x1"] - b["x0"] < 2.5 or b["y1"] - b["y0"] > 40 or len(b["pts"]) > 6:
            continue
        if b["y1"] - b["y0"] < .9:
            continue
        on = [s for s in stems if b["x0"] - 1 < (s["x0"] + s["x1"]) / 2 < b["x1"] + 1 and b["y0"] < s["y1"] + 2 and b["y1"] > s["y0"] - 2]
        if on:
            beams.append((b, on[0]["grp"]))
            for s in on[1:]:
                root[find(s["grp"])] = find(on[0]["grp"])
    fixed = {find(s["grp"]) for s in stems if s["fixed"]}
    for b, i in beams:
        if find(i) not in fixed:
            hs = [h for s in stems if find(s["grp"]) == find(i) for h in s["heads"]]
            b["dy"] = hs[0]["dy"]
    for s in stems:
        if s["fixed"]:
            continue
        dy = s["heads"][0]["dy"]
        if find(s["grp"]) not in fixed:
            s["dy"] = dy
            s["free"] = None
            for g in mus:
                if g["ch"] in FLAGS and abs(g["x"] - s["x0"]) < 1.6 and s["y0"] - 3 < g["y"] < s["y1"] + 3:
                    g["dy"] = dy
        else:  # 슬래시와 같은 꼬리: 머리 쪽 끝만 늘이거나 줄인다
            ys = [h["y"] for h in s["heads"]]
            up = s["y1"] - max(ys) > min(ys) - s["y0"]
            a, b = (s["y0"] + dy, s["y1"]) if up else (s["y0"], s["y1"] + dy)
            s["new"] = (a, b)
            stat["stretched"] += 1

    # 잇단음표 숫자와 ⌐3¬ 괄호: 꼬리 위(아래)의 숫자는 꼬리와 함께, 괄호는 음표가 다가올 때만 양쪽을 함께 옮긴다
    def hook(s):
        P = s["pts"]
        return len(P) == 3 and not s["curve"] and any(abs(a[1] - b[1]) < .2 and abs(a[0] - b[0]) > 2 and abs(c[0] - b[0]) < .2 and 1 < abs(c[1] - b[1]) < 9
                                                      for a, b, c in (P, P[::-1]))

    groups = defaultdict(list)
    for s in stems:
        if not s["fixed"] and s["dy"]:
            groups[find(s["grp"])].append(s)
    skip = {id(g) for _, gl in chords for g in gl}
    tabs = [(H - ys[-1] - 4, H - ys[0] + 4) for ys, _, _ in find_tabs(find_staves(page))]
    for d in glyphs:
        if d["music"] or d["ch"] not in "3567" or id(d) in skip or any(a < d["y"] < b for a, b in tabs):
            continue
        cx, cy = d["x"] + d["w"] / 2, d["y"] + .33 * d["size"]
        if any(g is not d and abs(g["y"] - d["y"]) < 1 and not g["ch"].isspace() and g["x"] < d["x"] + d["w"] + 1 and g["x"] + g["w"] > d["x"] - 1 for g in glyphs):
            continue  # 여러 자리 숫자·글의 일부
        arms = [s for s in subs if hook(s) and s["y0"] - 4 < cy < s["y1"] + 4 and min(abs(s["x1"] - d["x"]), abs(s["x0"] - d["x"] - d["w"])) < 8]
        if arms:
            x0, x1 = min(s["x0"] for s in arms), max(s["x1"] for s in arms)
            near = [h for h in heads if x0 - 6 < h["x"] < x1 + 2 and abs(h["y"] - cy) < 45]
            if near:
                h = min(near, key=lambda h: abs(h["y"] - cy))
                if (h["y"] < cy) == (h["dy"] > 0):
                    for s in arms + [d]:
                        s["dy"] = h["dy"]
                    stat["tuplets"] += 1
            continue
        for grp in groups.values():
            xs = [s["x0"] for s in grp]
            tips = [s["y1"] if s["y1"] - max(h["y"] for h in s["heads"]) > min(h["y"] for h in s["heads"]) - s["y0"] else s["y0"] for s in grp]
            if len(grp) > 1 and min(xs) - 1 < cx < max(xs) + 1 and min(tips) - 11 < cy < max(tips) + 11:
                d["dy"] = grp[0]["dy"]
                stat["tuplets"] += 1
                break

    # 4) 점, 괄호, 이음줄, 미끄럼표
    marks = heads + slashes + [g for g in mus if g["ch"] in RESTS]
    for g in mus:
        if g["ch"] == ".":
            left = [m for m in marks if -.5 < g["x"] - m["x"] - m["w"] < 9 and abs(m["y"] - g["y"]) < 4.6]
            over = [h for h in heads if h["x"] - 1 < g["x"] < h["x"] + h["w"] - .5 and abs(h["y"] - g["y"]) < 12]
            if left:
                m = min(left, key=lambda m: (round(g["x"] - m["x"]), abs(m["y"] - g["y"])))
                if "st" in m:
                    st, q = m["st"], m["p"] + m["sig"]["L"]
                    off = round(pos(st, g["y"])) - m["p"]
                    off = 0 if q % 2 else (off if off in (1, -1) else 1)
                    g["dy"] = st["bot"] + (q + off) * st["g"] / 2 - (st["bot"] + round(pos(st, g["y"])) * st["g"] / 2)
            elif over:
                g["dy"] = over[0]["dy"]
        elif strict and g["ch"] in ARTIC:
            near = [h for h in heads if abs(g["x"] + g["w"] / 2 - h["x"] - h["w"] / 2) < 3 and abs(h["y"] - g["y"]) < 3.5 * h["st"]["g"]]
            if near:
                g["dy"] = min(near, key=lambda h: abs(h["y"] - g["y"]))["dy"]
        elif g["ch"] in "()" or g["ch"] == "~" and abs(g["m"][1]) > 1e-3:
            near = [h for h in heads if abs(g["x"] - h["x"] - h["w"] / 2) < (9 if g["ch"] != "~" else 30) and abs(h["y"] - g["y"]) < (4 if g["ch"] != "~" else 20)]
            if near:
                g["dy"] = near[0]["dy"]
    for s in subs:
        w, h = s["x1"] - s["x0"], s["y1"] - s["y0"]
        slide = not s["curve"] and s["paint"] in (b"S", b"s") and w > 2 and h > 1 and w < 60 and h < 30 and not hook(s)
        if not (s["curve"] and w > 2 and h < 40 or slide) or s["dy"] or s["hide"]:
            continue
        a, b = min(s["pts"]), max(s["pts"])
        for e in (a, b):
            near = sorted((abs(e[0] - m["x"] - m["w"] / 2) + abs(e[1] - m["y"]), k) for k, m in enumerate(marks)
                          if abs(e[0] - m["x"] - m["w"] / 2) < 9 and abs(e[1] - m["y"]) < 9)
            if near and "st" in marks[near[0][1]]:
                s["dy"] = marks[near[0][1]]["dy"]
                stat["curves"] += 1
                break
            tip = [q for q in stems if strict and not q["fixed"] and q["dy"] and abs(q["x0"] - e[0]) < 7 and min(abs(q["y0"] - e[1]), abs(q["y1"] - e[1])) < 9]
            if tip:  # 기둥 끝·꼬리 위에 걸친 이음줄
                s["dy"] = tip[0]["dy"]
                break

    # 5) 새 덧줄
    for h in heads:
        st, q = h["st"], h["p"] + h["sig"]["L"]
        e = .1 * h["size"] * .9
        for k in (range(10, q + 1, 2) if q > 8 else range(-2, q - 1, -2)):
            y = st["bot"] + k * st["g"] / 2
            extra.append(num(.6) + " w " + num(h["x"] + h["dx"] - e, y) + " m " + num(h["x"] + h["dx"] + h["w"] + e, y) + " l S")
    lift_chords(page, staves, heads, stems, chords, glyphs, stat, 3.5 if strict else 1.5, [s for s in subs if s["curve"]] if strict else ())
    stat["heads"] += len(heads)
    write(page, ops, glyphs, subs, extra)
    return stat, heads


def write(page, ops, glyphs, subs, extra):
    by_op, by_path = defaultdict(list), defaultdict(list)
    for g in glyphs:
        by_op[g["op"]].append(g)
    for s in subs:
        by_path[s["a"]].append(s)
    out, i = [b"q"], 0
    while i < len(ops):
        a, o = ops[i]
        ch = by_op.get(i)
        ps = by_path.get(i)
        if ch and any(g["dx"] or g["dy"] or g["hide"] for g in ch):
            if o in (b"'", b'"'):
                raise Unsupported("quote operator")
            for k, t in enumerate(a):
                if t[:1] not in b"(<":
                    if t not in (b"[", b"]"):
                        out.append(b"[" + t + b"] TJ")
                    continue
                for g in (g for g in ch if g["arg"] == k):
                    s = b"<" + g["raw"].hex().encode() + b">"
                    if g["hide"]:
                        out.append(b"3 Tr " + s + b" Tj " + g["tr"] + b" Tr")
                    elif g["dx"] or g["dy"]:
                        u, r = inv(g["m"][:4] + (0, 0), g["dx"], g["dy"])
                        adj = -u * 1000 / g["fs"]
                        out.append(("%.4f Ts [%.2f " % (r, adj)).encode() + s + (" %.2f] TJ 0 Ts" % -adj).encode())
                    else:
                        out.append(s + b" Tj")
            i += 1
            continue
        if ps and any(s["fx"] or s["dy"] or s["hide"] or s["new"] for s in ps):
            for s in ps:
                if s["hide"]:
                    continue
                m = s["ctm"]
                fx = s["fx"] or (lambda x: 0)
                f = lambda p: inv(m, app(m, *p)[0] + fx(app(m, *p)[0]), app(m, *p)[1] + s["dy"])
                if s["new"]:
                    old = (s["y0"], s["y1"])

                    def f(p):
                        x, y = app(m, *p)
                        return inv(m, x + fx(x), s["new"][0] if abs(y - old[0]) < abs(y - old[1]) else s["new"][1])
                for seg in s["segs"]:
                    out.append((" ".join(num(*f(p)) for p in seg[1:]) + " " + seg[0]).encode())
                out.append(s["paint"])
            i = ps[0]["b"] + 1
            continue
        out.append(b" ".join(a + [o]))
        i += 1
    out += [b"Q q", b"0 g 0 G"] + [e.encode() for e in extra] + [b"Q"]
    doc = page.parent
    x = doc.get_new_xref()
    doc.update_object(x, "<<>>")
    doc.update_stream(x, b"\n".join(out), new=True)
    page.set_contents(x)


def transpose_notation(src, dst, n, strict=False):
    """오선보를 n반음 옮겨 dst에 저장. → None(오선보 없음) 또는 dict(notes, plan=(음이름 칸, ♭ 선호), plans=쪽별 [(보표 윗줄 y, [(조표 x, plan)])], warnings, missed, sig)

    strict: 건반용. 오선보가 전부라서 음자리표를 못 찾은 보표가 있으면 짐작하지 않고 물러난다."""
    doc, state, stat, staves = fitz.open(src), {}, Counter(), 0
    tunings = staff_tunings(fitz.open(src))
    for page in doc:
        five = sum(len(ys) == 5 and x1 - x0 > 40 for ys, x0, x1 in find_staves(page))
        if not five:
            continue
        staves += five
        r = convert_page(page, n, state, strict)
        if r is None:
            raise Unsupported("조표·음자리표를 찾지 못함")
        stat += r[0]
    if not staves:
        return None
    if not stat["heads"]:
        raise Unsupported("음표를 찾지 못함")
    doc.save(dst, garbage=3, deflate=True)
    return dict(notes=stat["heads"], plan=(state["L"] % 7, state["f"] + state["df"] < 0),
                plans=state["plans"], tunings=tunings, warnings=stat["lone_acc"], missed=stat["unassigned_head"],
                sig=[state["f"], state["f"] + state["df"]], stat=dict(stat))
