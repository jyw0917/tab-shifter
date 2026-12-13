"""오선보와 타브가 같은 음인지 대조. 원본끼리, 변환본끼리 각각 맞춰 본다(기타 오선보는 실제보다 한 옥타브 높게 적음)."""
import os
import sys
import tempfile
from collections import Counter

import fitz

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from app.engine import notation as N  # noqa: E402
from app.engine.transpose import find_staves, find_tab_tokens, page_chars, process  # noqa: E402

OPEN = [64, 59, 55, 50, 45, 40]
NAT = [0, 2, 4, 5, 7, 9, 11]


def midi(p, alter):
    d = p + 2
    return 64 + (d // 7) * 12 + NAT[d % 7] - 4 + alter


def read(heads, bars, state, new):
    """그려진 기호대로 악보를 읽는다: 조표 + 마디 안 임시표 유지."""
    mem, out = {}, []
    for h in sorted(heads, key=lambda h: (h["x"], "acc" not in h)):
        st = h["st"]
        bar = sum(b < h["x"] for b in bars[id(st)])
        p = h["p"] + (h["sig"]["L"] if new else 0)
        f = h["sig"]["new" if new else "f"]
        key = (id(st), bar, p)
        if "acc" in h:
            mem[key] = h["acc"][1 if new else 0]
        out.append((h, midi(p, mem.get(key, N.sig_alter(f, p + 2)))))
    return out


def compare(page, notes, n=0):
    H, st = page.rect.height, find_staves(page)
    tabs = [s for s in st if len(s[0]) == 6]
    toks, _ = find_tab_tokens(page_chars(page), tabs)
    c, bad = Counter(), []
    cols = {}
    for h, m in notes:
        if h["ch"] in "¿O":
            continue
        y = H - h["st"]["bot"]
        below = [(t[0][0] - y, i) for i, t in enumerate(tabs) if 0 < t[0][0] - y < 70]
        others = [s[0][0] for s in st if len(s[0]) == 5 and s[0][0] > y + 2]
        if not below or others and min(others) < y + min(below)[0]:
            continue
        k = next((k for k in cols if k[0] == min(below)[1] and abs(k[1] - h["x"]) < 5.7), (min(below)[1], h["x"]))
        cols.setdefault(k, []).append(m)
    for (i, x), ms in cols.items():
        ts = [OPEN[t["string"] - 1] + t["fret"] + n for t in toks if t["staff"] == i and abs(t["chars"][0]["bbox"].x0 - x) < 6.5]
        a, b = sorted({m - 12 for m in ms}), sorted(set(ts))
        if not b:
            c["no_tab"] += 1
        elif a == b:
            c["same"] += 1
        elif {m % 12 for m in a} == {m % 12 for m in b}:
            c["octave"] += 1
        else:
            c["diff"] += 1
            bad.append((page.number + 1, round(x), round(tabs[i][0][0]), a, b))
    return c, bad


def run(src, n, dst=None):
    d = tempfile.mkdtemp()
    doc, state, per, stat = fitz.open(src), {}, [], Counter()
    for p in doc:
        ops, gl, subs = N.parse(p)
        r = N.convert_page(p, n, state)
        if not r:
            per.append(None)
            continue
        bars = {}
        for h in r[1]:
            st = h["st"]
            bars.setdefault(id(st), [s["x0"] for s in subs if s["x1"] - s["x0"] < 3 and s["y0"] < st["bot"] + 1 and s["y1"] > st["top"] - 1
                                     and not any(abs(s["x0"] - k["x"]) < 1.3 or abs(s["x0"] - k["x"] - k["w"]) < 1.3 for k in r[1] if k["st"] is st)])
        per.append((r[1], bars))
        stat += r[0]
    mid = os.path.join(d, "m.pdf")
    doc.save(mid, garbage=3, deflate=True)
    dst = dst or os.path.join(d, "o.pdf")
    res = process(mid, n, dst)
    A = fitz.open(src)
    wrong = 0
    ca, cb, ba, bb = Counter(), Counter(), [], []
    for i, q in enumerate(per):
        if q:
            x, y = compare(A[i], read(q[0], q[1], state, False))
            ca += x
            old = {id(h): m for h, m in read(q[0], q[1], state, False)}
            wrong += sum(m != old[id(h)] + n for h, m in read(q[0], q[1], state, True))
            ba += y
            x, y = compare(A[i], read(q[0], q[1], state, True), n)
            cb += x
            bb += y
    return state, dict(stat), res, ca, cb, ba, bb, wrong


if __name__ == "__main__":
    for n in map(int, sys.argv[2].split(",")):
        s, stat, res, ca, cb, ba, bb, wrong = run(sys.argv[1], n)
        print("%+d 조표 %d→%d L%d 코드키 %s" % (n, s["f"], s["f"] + s["df"], s["L"], res["key"]), stat)
        print("   틀리게 읽히는 음표", wrong, " 원본", dict(ca), " 변환", dict(cb), " 엔진", {k: v for k, v in res["counts"].items() if k in ("octave", "filled", "failed", "harm_plain")})
        if "-v" in sys.argv:
            print("   ", ba[:12], "\n   ", bb[:12])
