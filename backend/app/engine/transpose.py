"""타브 악보 PDF 키 변환 엔진 (PoC poc/transpose_poc.py에서 옮김).

- 타브 보표: 간격이 일정한 가로선 6개(기타) 또는 4개(베이스) 묶음
- 타브 숫자: 보표 안 숫자 글자를 글자 단위로 다시 묶음 (위아래 쌓인 숫자가 한 span에 합쳐지는 경우 대응)
- 코드 이름: 보표 밖 A~G 글자에 가장 많이 쓰인 글꼴 + (악보 글꼴 #/b/괄호) + 접미사
- 개방현/범위 밖 음: relocate.py 규칙으로 다른 줄·옥타브로 재배치, 내추럴 하모닉스는 하모닉스 자리로 이동
- 결과: 바뀌는 글자 자리만 흰 박스로 덮고 같은 자리에 새 글자 삽입 (원본 Finale도 숫자 뒤 흰 박스 사용)
"""
import re
from collections import Counter, defaultdict

import fitz

from .relocate import DROP_D, STANDARD, TUNINGS, relocate_staff, transpose_harmonic


MAX_FRET = 24
NOTE_SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NOTE_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
PC = {n: i for i, n in enumerate(NOTE_SHARP)}
PC.update({n: i for i, n in enumerate(NOTE_FLAT)})
PC.update({"Cb": 11, "Fb": 4, "E#": 5, "B#": 0})


# 표준 악보 글꼴(SMuFL: Guitar Pro의 Bravura 등) → 이 엔진이 쓰는 Maestro 글자
SMUFL = {0xE050: "&", 0xE051: "&", 0xE052: "&", 0xE053: "&", 0xE054: "&", 0xE07A: "&", 0xE05C: "B",
         0xE062: "?", 0xE063: "?", 0xE064: "?", 0xE065: "?", 0xE066: "?", 0xE07C: "?",
         0xE0A0: "w", 0xE0A2: "w", 0xE0A3: "˙", 0xE0A4: "œ", 0xE0A7: "¿", 0xE0A8: "¿", 0xE0A9: "¿",
         0xE0D9: "O", 0xE0DB: "O", 0xE0DD: "O", 0xE0F5: "(", 0xE0F6: ")",
         0xE100: "Û", 0xE101: "Û", 0xE102: "Û", 0xE103: "Û", 0xE1E7: ".", 0xE4A2: ".", 0xE4A3: ".",
         0xE260: "b", 0xE261: "n", 0xE262: "#", 0xE263: "‹", 0xE264: "∫",
         0xE4A0: ">", 0xE4A1: ">", 0xE4A4: "-", 0xE4A5: "-", 0xE4AC: "^", 0xE4AD: "^",
         0xE4E3: "∑", 0xE4E4: "Ó", 0xE4E5: "Œ", 0xE4E6: "‰", 0xE4E7: "≈", 0xE4E8: "®", 0xE4E9: "®"}
SMUFL.update({c: "J" for c in range(0xE240, 0xE250)})  # 꼬리


# ---------------------------------------------------------------- 구조 인식
def drawings(page):
    """쪽의 선·도형 목록. 읽는 데 오래 걸려서 한 번만 읽는다 (쪽을 고치기 전에만 쓴다)."""
    if not hasattr(page, "_drawings"):
        page._drawings = page.get_drawings()
    return page._drawings


def find_staves(page):
    """가로선 y좌표를 모아 일정 간격 묶음으로 나눈다. → [(ys, x0, x1)]"""
    lines = defaultdict(lambda: [1e9, -1e9])
    short = defaultdict(list)
    for p in drawings(page):
        for it in p["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                y = round((a.y + b.y) / 2, 1)
                if abs(a.y - b.y) < 0.3 and 1 < abs(a.x - b.x) <= 20:
                    short[y].append((min(a.x, b.x), max(a.x, b.x)))
                if abs(a.y - b.y) < 0.3 and abs(a.x - b.x) > 20:
                    lines[y][0] = min(lines[y][0], a.x, b.x)
                    lines[y][1] = max(lines[y][1], a.x, b.x)
            elif it[0] == "re":  # 일부 PDF는 선을 얇은 사각형으로 그림
                r = it[1]
                if r.height < 0.8 and r.width > 20:
                    y = round((r.y0 + r.y1) / 2, 1)
                    lines[y][0] = min(lines[y][0], r.x0)
                    lines[y][1] = max(lines[y][1], r.x1)
    for y, span in lines.items():  # 숫자 자리마다 줄을 끊어 그리는 악보(Guitar Pro): 줄 끝의 짧은 토막까지 잇는다
        for x0, x1 in sorted(short.get(y, [])):
            if span[1] < x1 and x0 - span[1] < 25:
                span[1] = x1
        for x0, x1 in sorted(short.get(y, []), reverse=True):
            if span[0] > x0 and span[0] - x1 < 25:
                span[0] = x0
    # 숫자가 빽빽하면 짧은 토막만 남거나 토막 사이가 멀다. 토막들의 양 끝이 가까운 진짜 긴 줄과 딱 맞으면 같은 보표의 줄이다.
    # 덧줄도 짧은 토막이지만 음자리표 뒤에서 시작하므로 보표의 왼쪽 끝과 맞지 않는다
    real = {y: tuple(span) for y, span in lines.items() if span[1] - span[0] > 100}
    for y, parts in short.items():
        parts = parts + [lines[y]] if y in lines else parts
        x0, x1 = min(p[0] for p in parts), max(p[1] for p in parts)
        if any(0 < abs(o - y) < 45 and abs(x0 - a) < 1 and abs(x1 - b) < 1 for o, (a, b) in real.items()):
            lines[y] = [x0, x1]
    # 보표 줄은 가까이에 양 끝이 같은 줄이 셋 이상 더 있다. 'Mute' 점선·도돌이 괄호 같은 짧은 선이 보표에 붙지 않게 따로 묶는다
    alike = lambda a, b: abs(lines[a][0] - lines[b][0]) < 3 and abs(lines[a][1] - lines[b][1]) < 3
    staff = [y for y in lines if sum(0 < abs(o - y) < 45 and alike(y, o) for o in lines) >= 3]
    groups = []
    for ys in (sorted(staff), sorted(set(lines) - set(staff))):
        cur = []
        for y in ys:
            if cur and (len(cur) >= 2 and abs((y - cur[-1]) - (cur[-1] - cur[-2])) > 0.6 or y - cur[-1] > 8):
                groups.append(cur)
                cur = []
            cur.append(y)
        if cur:
            groups.append(cur)
    out = []
    for g in sorted(groups):
        x0 = min(lines[y][0] for y in g)
        x1 = max(lines[y][1] for y in g)
        out.append((g, x0, x1))
    return out


def find_tabs(staves):
    """타브 보표만: 6줄(기타), 4줄(베이스)."""
    return [s for s in staves if len(s[0]) in TUNINGS and s[2] - s[1] > 40]


def page_chars(page):
    """rawdict의 글자 단위 목록."""
    chars = []
    d = page.get_text("rawdict")
    sid = 0
    for b in d["blocks"]:
        for l in b.get("lines", []):
            for s in l["spans"]:
                sid += 1
                for k, c in enumerate(s["chars"]):
                    o = ord(c["c"])
                    pua = 0xF020 <= o <= 0xF0FF  # 심볼 글꼴: 글꼴 이름이 숨겨진 PDF에서는 악보 기호가 이 영역에 들어 있음
                    chars.append(dict(c=c["c"], sym=chr(o - 0xF000) if pua else SMUFL.get(o, c["c"]),
                                      music=pua or 0xE000 <= o < 0xF020 or s["font"].startswith("Maestro"),
                                      bbox=fitz.Rect(c["bbox"]), origin=fitz.Point(c["origin"]),
                                      font=s["font"], size=s["size"], color=s["color"], span=sid, idx=k))
    return chars


def tight_box(ch):
    """글자 실제 잉크 영역에 가까운 박스 (위아래로 쌓인 숫자와 겹치지 않게)."""
    o, sz, bb = ch["origin"], ch["size"], ch["bbox"]
    return fitz.Rect(bb.x0, o.y - sz * 0.74, bb.x1, o.y + sz * 0.02)


def find_tab_tokens(chars, tab_staves):
    """타브 보표 안 숫자 → 토큰 [{string, fret, chars, staff}]"""
    cand = []
    for ch in chars:
        if not ch["c"].isdigit():
            continue
        tb = tight_box(ch)
        cy = (tb.y0 + tb.y1) / 2
        for si, (ys, x0, x1) in enumerate(tab_staves):
            gap = (ys[-1] - ys[0]) / (len(ys) - 1)
            if ys[0] - gap * 0.6 <= cy <= ys[-1] + gap * 0.6 and x0 - 2 <= tb.x0 <= x1 + 2:
                string = min(range(len(ys)), key=lambda k: abs(ys[k] - cy))
                if abs(ys[string] - cy) < gap * 0.45:
                    cand.append((si, string, ch))
                break
    # 가장 많이 쓰인 (글꼴, 크기)를 타브 숫자 글꼴로 본다 (셋잇단 '3' 같은 기호 제외)
    fonts = Counter((ch["font"], round(ch["size"], 1)) for _, _, ch in cand)
    if not fonts:
        return [], None
    main_font = fonts.most_common(1)[0][0]
    # 같은 글꼴의 작은 숫자(꾸밈음)도 포함: 본 숫자 크기의 70~100%
    cand = [c for c in cand if c[2]["font"] == main_font[0] and main_font[1] * 0.7 <= c[2]["size"] <= main_font[1] + 0.05]
    # 같은 보표·같은 줄에서 가로로 붙은 숫자를 묶는다 (1,4 → 14)
    cand.sort(key=lambda c: (c[0], c[1], c[2]["bbox"].x0))
    tokens = []
    for si, string, ch in cand:
        t = tokens[-1] if tokens else None
        last = t["chars"][-1] if t else None
        # 한 숫자의 자리는 같은 span 안에서 연달아 나온 글자 (다른 span이면 옆 박자의 다른 숫자)
        if t and t["staff"] == si and t["string"] == string + 1 and last["span"] == ch["span"]                 and ch["idx"] == last["idx"] + 1 and -0.15 * ch["size"] <= ch["bbox"].x0 - last["bbox"].x1 < ch["size"] * 0.3 \
                and int("".join(c["c"] for c in t["chars"]) + ch["c"]) <= MAX_FRET:
            t["chars"].append(ch)
        else:
            tokens.append(dict(staff=si, string=string + 1, chars=[ch]))
    for t in tokens:
        t["fret"] = int("".join(c["c"] for c in t["chars"]))
    marks = [c for c in chars if c["c"] in "()" and c["font"] == main_font[0]]
    for t in tokens:  # '(7)': 괄호도 숫자와 한 덩어리로 옮긴다
        a, b, size = t["chars"][0], t["chars"][-1], t["chars"][0]["size"]
        same = [c for c in marks if abs(c["origin"].y - a["origin"].y) < size * 0.25]
        left = [c for c in same if c["c"] == "(" and -0.3 < a["bbox"].x0 - c["bbox"].x1 < size * 0.4]
        right = [c for c in same if c["c"] == ")" and -0.3 < c["bbox"].x0 - b["bbox"].x1 < size * 0.4]
        t["paren"] = left[:1] + right[:1]
    return tokens, main_font


# 코드 기호 문법: 루트 + (정해진 꼬리 기호만) + 선택적 /베이스. 'Chorus', 'Guitar', 'FOR' 같은 단어는 통과하지 못한다.
CHORD_SUFFIX = r"(?:maj|min|dim|aug|sus|add|alt|omit|no|m|M|\u0394|\u00f8|\u00b0|o|\+|-|#|b|\d{1,2}|[(),])*"
CHORD_RE = re.compile(r"^([A-G])([#b]?)(" + CHORD_SUFFIX + r")(?:/([A-G])([#b]?))?$")
CHORD_ABOVE_STAFF = 90  # 코드 줄은 보표(오선보 포함) 바로 위에 있다: 타브 보표 윗줄에서 이 거리(pt) 안쪽만 본다


def find_chords(chars, staves):
    """보표 바로 위에 따로 떨어져 있는 'A~G' 코드 기호 → 코드 토큰.

    제목·가수 이름·섹션 이름(Chorus)·튜닝 안내(①=E) 같은 글자는 바꾸지 않는다:
    1) 꼬리 문법이 코드 기호여야 하고, 2) 앞뒤에 붙은 글자가 없는 독립된 토큰이어야 하며,
    3) 어떤 타브 보표의 바로 위(위쪽 보표와의 사이)에 있어야 한다.
    """
    def in_staff(r):
        for ys, x0, x1 in staves:
            if ys[0] - 3 <= (r.y0 + r.y1) / 2 <= ys[-1] + 3 and x0 <= r.x0 <= x1:
                return True
        return False

    def above_staff(ch):
        y, x = ch["origin"].y, (ch["bbox"].x0 + ch["bbox"].x1) / 2
        for ys, x0, x1 in staves:
            if not (x0 - 5 <= x <= x1 + 5):
                continue
            if not (0 < ys[0] - y <= CHORD_ABOVE_STAFF):
                continue
            # 사이에 다른 타브 보표가 있으면(= 그 보표의 아래쪽 글자) 제외
            if any(ys[0] > o[0][-1] > y and o[1] - 5 <= x <= o[2] + 5 for o in staves if o[0] is not ys):
                continue
            return True
        return False

    visible = [c for c in chars if not c["c"].isspace()]
    roots = [ch for ch in visible if ch["c"] in "ABCDEFG" and not ch["music"] and not in_staff(ch["bbox"])
             and above_staff(ch)]
    root_ids = {id(c) for c in roots}
    candidates = []
    used = set()
    for r in sorted(roots, key=lambda c: (round(c["origin"].y), c["bbox"].x0)):
        if id(r) in used:
            continue
        base_y, font = r["origin"].y, r["font"]
        group = [r]
        ids = {id(r)}
        while True:
            last = group[-1]
            nxt = None
            for ch in visible:
                if id(ch) in used or id(ch) in ids:
                    continue
                # 'D sus4'처럼 루트와 꼬리 사이에 좁은 빈칸을 넣은 악보가 있다
                far = 2.2 if last is r and ch["c"].islower() else 1.5
                if -1.2 <= ch["bbox"].x0 - last["bbox"].x1 < far and ch["bbox"].x0 > last["bbox"].x0:
                    if ch["music"] and ch["sym"] in "#b()" and abs(ch["origin"].y - base_y) < 6:
                        nxt = ch
                    elif ch["font"] == font and abs(ch["origin"].y - base_y) < 2                             and (id(ch) not in root_ids or last["c"] == "/"):  # 붙어 있는 다음 코드는 따로 센다
                        nxt = ch
                    if nxt:
                        break
            if not nxt:
                break
            group.append(nxt)
            ids.add(id(nxt))
        text = "".join(c["sym"] for c in group)
        m = CHORD_RE.match(text)
        if not m:
            continue
        used |= ids
        candidates.append(dict(text=text, chars=group, m=m))
    # 옆 글자가 '코드'면 붙어 있어도 되고, 단어면 탈락. 탈락한 코드 때문에 옆 코드도 단어가 될 수 있어 변화가 없을 때까지 반복
    while True:
        owner = {id(c): cand["chars"] for cand in candidates for c in cand["chars"]}
        kept = [c for c in candidates if _standalone(c["chars"], visible, owner)
                and not _in_text_line(c["chars"], visible, owner)]
        if len(kept) == len(candidates):
            break
        candidates = kept
    if not candidates:
        return []
    # 같은 악보의 코드는 한 글꼴·크기로 찍힌다: 가장 많은 (글꼴, 크기)만 남겨 가사 속 'A' 같은 우연을 거른다
    key = lambda c: (c["chars"][0]["font"], round(c["chars"][0]["size"]))
    main = Counter(key(c) for c in candidates).most_common(1)[0][0]
    return [c for c in candidates if key(c) == main]


def _standalone(group, visible, owner):
    """코드 바로 앞뒤(같은 줄, 띄어쓰기 한 칸 안쪽)에 코드가 아닌 글자가 있으면 단어의 일부로 본다.

    owner: 글자 id → 그 글자가 속한 코드 후보. 코드끼리는 좁게 붙어 있어도 된다('F#7 F#/A# G/C').
    """
    first, last = group[0], group[-1]
    y, size = first["origin"].y, first["size"]
    ids = {id(c) for c in group}
    line = [c for c in visible if id(c) not in ids and not c["music"] and abs(c["origin"].y - y) <= size * 0.3]

    def slash_before(g):
        """앞 코드를 생략하고 베이스만 적은 '/B'의 빗금."""
        for c in line:
            if c["c"] == "/" and id(c) not in owner and abs(g[0]["bbox"].x0 - c["bbox"].x1) < 1.5:
                if not any(o is not c and o["font"] == c["font"] and id(o) not in owner
                           and -1.2 <= c["bbox"].x0 - o["bbox"].x1 < 1.5 for o in line):
                    return c
        return None

    slash = slash_before(group)
    for ch in line:
        if ch is slash or ch["c"] in "()[]":
            continue
        if ch["font"] != first["font"] and (ch["c"].isdigit() or ch["c"] == "."):
            continue  # 도돌이 괄호 번호 '1.' '2.', 마디 번호는 코드 옆에 붙어 있어도 별개다
        left, right = first["bbox"].x0 - ch["bbox"].x1, ch["bbox"].x0 - last["bbox"].x1
        before, after = ch["bbox"].x0 < first["bbox"].x0, ch["bbox"].x0 > last["bbox"].x0
        gap = left if before else right if after else None
        if gap is None or not -1.2 <= gap < size * 0.5:
            continue
        other = owner.get(id(ch))
        if other is None:
            if after and ch["c"] == "/":
                continue  # 뒤따르는 '/B' 표기
            return False
        # 'BAD', 'DADGAD'처럼 한 글자끼리 딱 붙어 있으면 코드가 아니라 단어
        if gap < 1.5 and len(group) == 1 and len(other) == 1 and not slash and not slash_before(other):
            return False
    return True


WORD_RE = re.compile(r"[A-Za-zÀ-ɏ가-힣]{3,}")
NOT_WORDS = {"add", "sus", "maj", "min", "dim", "aug", "alt", "omit"}


def _in_text_line(group, visible, owner):
    """같은 줄(같은 글꼴·기준선)에 코드가 아닌 단어가 있으면 'A Intro', 'Drop D Tuning' 같은 글 줄로 본다."""
    first = group[0]
    y, font, size = first["origin"].y, first["font"], first["size"]
    line = sorted((c for c in visible if id(c) not in owner and c["font"] == font
                   and abs(c["origin"].y - y) < size * 0.2),
                  key=lambda c: c["bbox"].x0)
    tokens, cur, prev = [], "", None
    for c in line:
        if prev is not None and c["bbox"].x0 - prev["bbox"].x1 > size * 0.15:
            tokens.append(cur)
            cur = ""
        cur += c["c"]
        prev = c
    tokens.append(cur)
    for t in tokens:
        if CHORD_RE.match(t):
            continue
        w = WORD_RE.search(t)
        if w and w.group(0).lower() not in NOT_WORDS:
            return True
    return False


# ---------------------------------------------------------------- 변환 규칙
LETTERS = "CDEFGAB"
LETTER_PC = [0, 2, 4, 5, 7, 9, 11]
# 장조 으뜸음 표기 (C장조는 차용화음 Bb·Eb·Ab가 흔하므로 b 계열로 취급)
MAJOR_KEY = {0: "C", 1: "Db", 2: "D", 3: "Eb", 4: "E", 5: "F", 6: "Gb", 7: "G", 8: "Ab", 9: "A", 10: "Bb", 11: "B"}
FLAT_KEYS = {0, 1, 3, 5, 8, 10}


def key_plan(semitones, chords):
    """원곡 장조 으뜸음(첫 코드 기준, 마이너면 나란한조) → 목표 장조 → 음이름 간격.
    반환: (글자 간격, b 선호 여부)"""
    first = chords[0]["m"]
    root = first.group(1) + first.group(2)
    q = first.group(3).strip()
    li, pc = LETTERS.index(root[0]), PC[root]
    if q.startswith("m") and not q.startswith("maj"):  # 마이너 → 나란한조(장조)
        li, pc = (li + 2) % 7, (pc + 3) % 12
    new_pc = (pc + semitones) % 12
    new_name = MAJOR_KEY[new_pc]
    if new_pc == 6 and sum(c["m"].group(2) == "#" for c in chords) > sum(c["m"].group(2) == "b" for c in chords):
        new_name = "F#"
    offset = (LETTERS.index(new_name[0]) - li) % 7
    return offset, new_pc in FLAT_KEYS or new_name == "Gb"


def shift_note(name, n, plan):
    """음이름 간격을 지켜서 이동 (Eb→F 조옮김이면 B → C#, Db 아님). 겹임시표가 되면 단순 표기."""
    offset, flat = plan
    pc = (PC[name] + n) % 12
    nli = (LETTERS.index(name[0]) + offset) % 7
    diff = (pc - LETTER_PC[nli]) % 12
    if diff > 6:
        diff -= 12
    if abs(diff) <= 1:
        out = LETTERS[nli] + ("#" if diff == 1 else "b" if diff == -1 else "")
        # B#, E#, Cb, Fb는 이론상 맞아도 기타 악보에서 낯설어서 흔한 표기로
        return {"B#": "C", "E#": "F", "Cb": "B", "Fb": "E"}.get(out, out)
    return (NOTE_FLAT if flat else NOTE_SHARP)[pc]


def transpose_chord(m, n, plan):
    s = shift_note(m.group(1) + m.group(2), n, plan) + m.group(3)
    if m.group(4):
        s += "/" + shift_note(m.group(4) + m.group(5), n, plan)
    return s


# ---------------------------------------------------------------- PDF 재작성
def pick_font(name):
    n = name.lower()
    bold = "bold" in n
    if "times" in n:
        return "tibo" if bold else "tiro"
    return "hebo" if bold else "helv"


def group_beats(tokens):
    """한 보표의 토큰을 가로 위치(중심 x)로 묶어 비트를 만든다. 같은 비트 안에서 줄이 겹치면 새 비트."""
    def cx(t):
        return (t["chars"][0]["bbox"].x0 + t["chars"][-1]["bbox"].x1) / 2

    beats = []
    for t in sorted(tokens, key=cx):
        b = beats[-1] if beats else None
        tol = t["chars"][0]["size"] * 0.6
        if b and abs(cx(t) - b["x"]) < tol and t["string"] not in {u["string"] for u in b["tokens"]}:
            b["tokens"].append(t)
        else:
            beats.append(dict(x=cx(t), tokens=[t]))
    return [b["tokens"] for b in beats]


def token_cx(t):
    return (t["chars"][0]["bbox"].x0 + t["chars"][-1]["bbox"].x1) / 2


def diamond_rect(d):
    """◇ 기호의 실제 잉크 영역 (측정값: 글리프 가로 폭 × 기준선 ±0.105em)."""
    return fitz.Rect(d["bbox"].x0 + 0.2, d["origin"].y - d["size"] * 0.105, d["bbox"].x1 - 0.2, d["origin"].y + d["size"] * 0.105)


def find_harmonics(chars, tokens, tab_staves):
    """◇(악보 글꼴 'O') 기호와 같은 세로줄에서 가장 가까운 타브 숫자를 내추럴 하모닉스로 본다.
    바로 뒤에 같은 줄·같은 프렛 숫자가 오면 타이로 이어진 하모닉스로 함께 처리한다.
    반환: {id(token): {"diamond": 글자 또는 None, "head": 하모닉스 첫 음 토큰}}"""
    out = {}
    for d in chars:
        if not (d["music"] and d["sym"] == "O"):
            continue
        r = diamond_rect(d)
        dcx, dcy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        best = None
        for t in tokens:
            ys = tab_staves[t["staff"]][0]
            if not (ys[0] - 12 <= dcy <= ys[-1] + 12) or abs(token_cx(t) - dcx) > 3.5:
                continue
            tb = tight_box(t["chars"][0])
            dist = abs((tb.y0 + tb.y1) / 2 - dcy)
            if best is None or dist < best[0]:
                best = (dist, t)
        if best:
            out[id(best[1])] = dict(diamond=d, head=best[1])
    for h in list(out.values()):
        t = h["head"]
        later = sorted([u for u in tokens if u["staff"] == t["staff"] and u["string"] == t["string"]
                        and token_cx(u) > token_cx(t)], key=token_cx)
        if later and later[0]["fret"] == t["fret"] and token_cx(later[0]) - token_cx(t) < 14 and id(later[0]) not in out:
            out[id(later[0])] = dict(diamond=None, head=t)
    return out


def staff_tunings(doc):
    """6줄 타브 보표마다 튜닝을 정한다 → {(쪽, 타브 보표 순번): DROP_D} (표준 튜닝은 넣지 않는다).

    6번줄 숫자와 바로 위 오선보의 맨 아래 음을 견주어, 오선보가 한 음(반음 2개) 낮으면 드롭 D다.
    기타 1은 표준, 기타 2는 드롭 D인 악보도 있어서 보표마다 따로 본다."""
    from .notation import sig_alter
    votes, counts, sig = {}, [], 0
    for pno, page in enumerate(doc):
        staves, chars = find_staves(page), page_chars(page)
        tabs = find_tabs(staves)
        counts.append(len(tabs))
        if not any(len(t[0]) == 6 for t in tabs):
            continue
        found = signature(chars, staves)
        sig = sig if found is None else found
        heads = [c for c in chars if c["music"] and c["sym"] in "œ˙w"]
        tokens = find_tab_tokens(chars, tabs)[0]
        for si, (ys, _, _) in enumerate(tabs):
            above = [s[0] for s in staves if len(s[0]) == 5 and 0 < ys[0] - s[0][-1] < 110]
            if len(ys) != 6 or not above:
                continue
            note = max(above, key=lambda s: s[-1])
            half = (note[-1] - note[0]) / 8
            vote = Counter()
            for t in (t for t in tokens if t["staff"] == si and t["string"] == 6):
                column = [c["origin"].y for c in heads if abs((c["bbox"].x0 + c["bbox"].x1) / 2 - token_cx(t)) < 4
                          and note[0] - 16 * half < c["origin"].y < ys[0]]
                if column:
                    step = round((note[-1] - max(column)) / half) + 2  # 도(C4)에서 몇 칸 위인지. 기타는 적힌 음보다 한 옥타브 낮게 울린다
                    sound = 48 + 12 * (step // 7) + (0, 2, 4, 5, 7, 9, 11)[step % 7] + sig_alter(sig, step % 7)
                    vote[sound - t["fret"]] += 1
            std, drop = vote[STANDARD[5]], vote[DROP_D[5]]
            if std != drop:
                votes[pno, si] = drop > std
    if not votes:  # 오선보가 없으면 첫 쪽에 적힌 안내를 따른다
        text = doc[0].get_text() if doc.page_count else ""
        drop = re.search(r"drop(?:ped)?[ -]?D\b|드롭 ?D", text, re.I) and not re.search(r"standard", text, re.I)
        return {(p, i): DROP_D for p, k in enumerate(counts) for i in range(k)} if drop else {}
    # 6번줄을 쓰지 않은 보표는 같은 기타의 다른 보표를 따른다: 한 단에 타브가 m줄이면 m줄마다 같은 기타
    for m in range(1, 5):
        same = defaultdict(set)
        for (_, si), v in votes.items():
            same[si % m].add(v)
        if all(k % m == 0 for k in counts) and all(len(v) == 1 for v in same.values()):
            votes.update({(p, i): next(iter(same[i % m])) for p, k in enumerate(counts) for i in range(k) if same.get(i % m)})
            break
    return {k: DROP_D for k, v in votes.items() if v}


def staff_line_width(page):
    """보표 줄 굵기: 그은 길이를 모두 더해 가장 긴 굵기. 줄을 토막 내 그린 악보에서는 긴 선이 'let ring' 점선뿐일 수 있다."""
    total = Counter()
    for p in drawings(page):
        for it in p["items"]:
            if it[0] == "l" and abs(it[1].y - it[2].y) < 0.3:
                total[p.get("width") or 0.5] += abs(it[1].x - it[2].x)
    return max(total, key=total.get) if total else 0.5


def spread_crowded(writes):
    """한 줄에 빽빽한 숫자가 두 자리로 늘어 서로 겹치면, 겹친 것들만 같은 비율로 줄인다. writes를 고친다."""
    rows = defaultdict(list)
    for k, (_, items, _, _) in enumerate(writes):
        for txt, pt, fn, fs, _why in items:
            w = fitz.get_text_length(txt, fontname=fn, fontsize=fs)
            rows[round(pt.y)].append((pt.x + w / 2, w, k))
    tight, scale = set(), 1
    for row in rows.values():
        row.sort()
        for (xa, wa, a), (xb, wb, b) in zip(row, row[1:]):
            if xb - xa < (wa + wb) / 2 + 0.1:
                tight |= {a, b}
                scale = min(scale, (xb - xa - 0.7) / ((wa + wb) / 2))
    for row in rows.values():  # 줄인 숫자 바로 옆의 두 자리 숫자도 크기를 맞춘다
        for near in (row, row[::-1]):
            for (xa, _, a), (xb, _, b) in zip(near, near[1:]):
                if a in tight and abs(xb - xa) < 12 and len(writes[b][1][0][0]) > 1:
                    tight.add(b)
    scale = max(scale, 0.6)
    for k in tight:
        clear, [(txt, pt, fn, fs, why)], lines, diamonds = writes[k]
        w = fitz.get_text_length(txt, fontname=fn, fontsize=fs)
        pt = fitz.Point(pt.x + w * (1 - scale) / 2, pt.y - fs * 0.36 * (1 - scale))
        writes[k] = (clear, [(txt, pt, fn, fs * scale, why)], lines, diamonds)


COLORS = {"relocated": (0.0, 0.35, 0.85), "octave": (0.9, 0.4, 0.0),
          "harmonic": (0.55, 0.1, 0.75), "harm_plain": (0.85, 0.1, 0.1), "filled": (0.0, 0.55, 0.3)}


def local_plan(rows, o):
    """코드(기준점 o) 바로 아래 오선보에서 그 자리에 걸린 조표의 plan."""
    below = [r for r in rows if 0 < r[0] - o.y < 60]
    if not below:
        return None
    sigs = min(below, key=lambda r: r[0])[1]
    return ([p for x, p in sigs if x <= o.x + 2] or [sigs[0][1]])[-1]


def overlay(page, writes, lw, highlight=False, debug=False):
    """바뀐 자리를 흰 박스로 덮고 새 글자를 쓴다 (redaction은 큰 bbox를 가진 쉼표·꼬리 글꼴까지 지워서 쓰지 않는다).

    PyMuPDF 새 버전은 글자 하나를 넣을 때마다 쪽 전체를 다시 훑어서 몹시 느리다 → 그리기 명령을 모아 한 번에 넣는다.
    """
    if not writes:
        return
    to_pdf = ~page.transformation_matrix
    at = lambda x, y: "%.4f %.4f" % tuple(fitz.Point(x, y) * to_pdf)
    rgb = lambda c, op: "%g %g %g %s" % (*c, op)
    out = ["1 1 1 rg"]
    for clear, *_ in writes:
        r = fitz.Rect(clear) * to_pdf
        out.append("%.4f %.4f %.4f %.4f re f" % (r.x0, r.y0, r.width, r.height))
    out.append("0 0 0 RG 0 J 0 j [] 0 d")
    text, fonts = [], set()
    mended = [ln for w in writes for ln in w[2]]
    for y, x0, x1 in mended:
        out.append(f"{lw:g} w {at(x0, y)} m {at(x1, y)} l S")
    for clear, items, lines, _ in writes:  # 이은 줄이, 다른 줄에서 그 자리로 옮겨 온 숫자를 가로지르지 않게 다시 비운다
        if items and not lines and any(clear.y0 < y < clear.y1 and x0 < clear.x1 and x1 > clear.x0 for y, x0, x1 in mended):
            r = fitz.Rect(clear) * to_pdf
            out.append("%.4f %.4f %.4f %.4f re f" % (r.x0, r.y0, r.width, r.height))
    for clear, items, lines, diamonds in writes:
        for r in diamonds:  # 속이 빈 ◇ (원본 글리프 크기)
            cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            out.append(f"0.55 w {at(r.x0, cy)} m {at(cx, r.y0)} l {at(r.x1, cy)} l {at(cx, r.y1)} l h B")
        for txt, pt, fn, fs, why in items:
            fonts.add(fn)
            color = COLORS.get(why, (0, 0, 0)) if highlight else (0, 0, 0)
            code = txt.encode("latin-1", "replace").hex()
            text.append(f"BT {rgb(color, 'rg')} 0 Tr /{fn} {fs:g} Tf 1 0 0 1 {at(*pt)} Tm <{code}> Tj ET")
        if debug:
            r = fitz.Rect(clear) * to_pdf
            text.append("1 0 0 RG 0.3 w %.4f %.4f %.4f %.4f re S" % (r.x0, r.y0, r.width, r.height))
    for fn in sorted(fonts):
        page.insert_font(fontname=fn)
    shape = page.new_shape()
    shape.totalcont = "\nq\n" + "\n".join(out + text) + "\nQ\n"
    shape.commit()


def process(src, n, dst, debug=False, highlight=False, max_fret=22, plan=None, plans=None, capo=0, marked=None, bass_fret=20, tunings=None):
    """plan: 코드 표기용 (음이름 칸, ♭ 선호). 오선보를 함께 옮길 때 조표와 #·♭을 맞추려고 넘긴다.
    plans: 조가 중간에 바뀌는 곡용. 쪽 번호 → [(오선보 윗줄 y, [(조표 x, plan)])]
    capo: 이만큼 카포로 올린다. 악보는 그대로 두고(n=0) 카포 때문에 닿지 않는 높은 음만 옮긴 뒤 'Capo N'을 적는다.
    bass_fret: 4줄 베이스 타브에 쓸 최대 프렛 (max_fret은 6줄 기타용)
    tunings: staff_tunings의 결과. src의 오선보를 이미 옮겼으면(plan이 있으면) 숫자와 견줄 수 없으므로 원본에서 구해 넘긴다.
    marked: 바뀐 곳을 색으로 표시한 사본도 함께 저장할 경로."""
    doc = fitz.open(src)
    doc2 = fitz.open(src) if marked else None
    report = Counter()
    if capo:
        n, capo_fret = 0, original_capo(doc) + capo
        max_fret, bass_fret = max_fret - capo_fret, bass_fret - capo_fret  # 악보 숫자는 카포에서부터 센다
    issues = []
    chord_map = {}
    flat = plan
    first_chords = None
    if tunings is None:
        tunings = {} if plan else staff_tunings(doc)
    for pno, page in enumerate(doc):
        staves = find_staves(page)
        tab_staves = find_tabs(staves)
        chars = page_chars(page)
        tokens, tab_font = find_tab_tokens(chars, tab_staves)
        chords = find_chords(chars, staves)
        if chords and first_chords is None:
            first_chords = chords
            flat = flat or key_plan(n, chords)

        # writes: (덮을 영역, [(글자, 위치, 글꼴, 크기, 바뀐 이유)], [다시 그릴 선 (y, x0, x1)], [새로 그릴 ◇ 영역])
        writes = []
        lw = staff_line_width(page)
        harm = find_harmonics(chars, tokens, tab_staves)
        for si, (ys, sx0, sx1) in enumerate(tab_staves):
            neck = dict(tuning=tunings.get((pno, si), TUNINGS[len(ys)]) if len(ys) == 6 else TUNINGS[len(ys)], max_fret=bass_fret if len(ys) == 4 else max_fret)
            staff_toks = [t for t in tokens if t["staff"] == si]
            beats = group_beats([t for t in staff_toks if id(t) not in harm])
            res = relocate_staff([[(t["string"], t["fret"]) for t in b] for b in beats], n, **neck)
            jobs = [(t, ns, nf, why) for b, r in zip(beats, res) for t, (ns, nf, why) in zip(b, r)]
            harm_res = {}
            for t in staff_toks:
                h = harm.get(id(t))
                if h:
                    head = h["head"]
                    if id(head) not in harm_res:
                        harm_res[id(head)] = transpose_harmonic(head["string"], head["fret"], n, **neck)
                    jobs.append((t, *harm_res[id(head)]))

            first = len(writes)

            def lines_in(r):
                return [(y, r.x0, r.x1) for y in ys if r.y0 <= y <= r.y1]

            for t, ns, nf, why in jobs:
                loc = f"{si+1}번째 타브 줄"
                h = harm.get(id(t))
                if h and h["diamond"] is not None:
                    report["harmonics"] += 1
                if why == "failed":
                    report["failed"] += 1
                    kind = "하모닉스" if h else "숫자"
                    issues.append(dict(page=pno + 1, kind="failed",
                                       text=f"{loc} {t['string']}번줄 {t['fret']} ({kind}) → 배치 불가 (원래 값 유지)"))
                    continue
                if ns == t["string"] and nf == t["fret"]:
                    continue
                c0 = t["chars"][0]
                box = fitz.Rect(tight_box(c0))
                for c in t["chars"][1:]:
                    box |= tight_box(c)
                for c in t["paren"]:
                    r = tight_box(c)
                    box |= fitz.Rect(r.x0, r.y0, r.x1, r.y1 + c["size"] * 0.2)
                fs, fn = c0["size"], pick_font(c0["font"])
                cx = (box.x0 + box.x1) / 2
                old_clear = fitz.Rect(box.x0 - 0.2, box.y0 - 0.2, box.x1 + 0.2, box.y1 + 0.2)
                # 숫자 둘레에 비워 둔 틈(약 0.8pt)까지 이어야 줄이 끊겨 보이지 않는다
                mend = max(old_clear.x0 - 0.9, sx0), min(old_clear.x1 + 0.9, sx1)
                if why == "dropped":
                    report["dropped"] += 1
                    issues.append(dict(page=pno + 1, kind="dropped",
                                       text=f"{loc} {t['string']}번줄 {t['fret']} → 삭제 (옥타브 중복음, 운지 불가)"))
                    writes.append((old_clear, [], [(ys[t["string"] - 1], *mend)], []))
                    continue
                new_text = "".join(c["c"] for c in t["paren"][:1] if c["c"] == "(") + str(nf) + "".join(c["c"] for c in t["paren"][-1:] if c["c"] == ")")
                new_w = fitz.get_text_length(new_text, fontname=fn, fontsize=fs)
                x = cx - new_w / 2
                dy = ys[ns - 1] - ys[t["string"] - 1]
                y = c0["origin"].y + dy
                new_clear = fitz.Rect(x - 0.4, box.y0 + dy - 0.2, x + new_w + 0.4, box.y1 + dy + 0.2)
                if ns == t["string"]:
                    writes.append((old_clear | new_clear, [(new_text, fitz.Point(x, y), fn, fs, why)], [], []))
                else:
                    # 원래 자리: 덮고 타브 선 복구 / 새 자리: 흰 배경 + 숫자
                    writes.append((old_clear, [], [(ys[t["string"] - 1], *mend)], []))
                    writes.append((new_clear, [(new_text, fitz.Point(x, y), fn, fs, why)], [], []))
                # ◇ 기호: 줄이 바뀌면 같이 옮기고, 일반음으로 바뀌면 지운다
                if h and h["diamond"] is not None and (why == "harm_plain" or ns != t["string"]):
                    dr = diamond_rect(h["diamond"])
                    dclear = fitz.Rect(dr.x0 - 0.6, dr.y0 - 0.7, dr.x1 + 0.6, dr.y1 + 0.7)
                    new_d = [] if why == "harm_plain" else [dr + (0, dy, 0, dy)]
                    writes.append((dclear, [], lines_in(dclear), new_d))
                report["frets"] += 1
                label = {"relocated": "다른 줄", "octave": "옥타브 대체", "harmonic": "하모닉스 자리 이동",
                         "filled": "빈 줄을 코드 구성음으로 채움 (옥타브 중복음 대신)",
                         "harm_plain": "⚠ 하모닉스 → 같은 음 일반음 (내추럴 하모닉스 자리 없음)"}
                if why in label:
                    report[why] += 1
                    issues.append(dict(page=pno + 1, kind=why,
                                       text=f"{loc} {t['string']}번줄 {t['fret']} → {ns}번줄 {nf} ({label[why]})"))

            tab_writes = writes[first:]
            spread_crowded(tab_writes)
            writes[first:] = tab_writes

        for ch in chords:
            if n == 0:
                break
            new = transpose_chord(ch["m"], n, local_plan((plans or {}).get(pno, []), ch["chars"][0]["origin"]) or flat)
            if new == ch["text"]:
                continue
            first = ch["chars"][0]
            box = fitz.Rect(tight_box(first))
            for c in ch["chars"][1:]:
                top, bottom = first["origin"].y - first["size"] * 0.74, first["origin"].y + 0.5
                if c["music"]:
                    top = min(top, c["origin"].y - c["size"] * (0.37 if c["sym"] == "#" else 0.5))  # 더 높이면 윗단 타브 줄·제목을 지운다
                    bottom = max(bottom, c["origin"].y + c["size"] * 0.22)
                box |= fitz.Rect(c["bbox"].x0, top, c["bbox"].x1, bottom)
            m2 = CHORD_RE.match(new)
            root_sz = first["size"]
            suf_sz = ch["chars"][-1]["size"] if len(ch["chars"]) > 1 and not ch["chars"][-1]["music"] else root_sz * 0.9
            parts = [(m2.group(1) + m2.group(2), root_sz), (m2.group(3), suf_sz)]
            if m2.group(4):
                parts.append(("/" + m2.group(4) + m2.group(5), root_sz))
            x, y = box.x0, first["origin"].y
            items = []
            for txt, sz in parts:
                if txt:
                    items.append((txt, fitz.Point(x, y), "helv", sz, None))
                    x += fitz.get_text_length(txt, fontname="helv", fontsize=sz)
            clear = fitz.Rect(box.x0 - 0.2, box.y0 - 0.3, max(box.x1, x) + 0.3, box.y1 + 0.3)
            # 덮은 자리에 걸친 보표 줄은 다시 긋는다
            cut = [(y, max(clear.x0, sx0), min(clear.x1, sx1)) for ys, sx0, sx1 in staves if len(ys) in (4, 5, 6) and sx1 - sx0 > 40
                   for y in ys if clear.y0 - lw < y < clear.y1 + lw and clear.x0 < sx1 and clear.x1 > sx0]
            writes.append((clear, items, cut, []))
            report["chords"] += 1
            seen = chord_map.get(ch["text"])
            if seen is None:
                chord_map[ch["text"]] = new
            elif new not in seen.split(" · "):  # 조바꿈 뒤에는 같은 코드도 표기가 다를 수 있다 (Ab · G#)
                chord_map[ch["text"]] = seen + " · " + new

        overlay(page, writes, lw, highlight, debug)
        if marked:
            overlay(doc2[pno], writes, lw, True, debug)
        report["tab_staves"] += len(tab_staves)
        report["tokens_seen"] += len(tokens)
    keys = None
    if first_chords:
        orig = key_name(first_chords)
        keys = dict(original=orig, target=transpose_key_name(orig, capo or n, key_plan(capo, first_chords) if capo else flat))
    if capo:
        for d in filter(None, (doc, doc2)):
            write_capo(d, f"Capo {capo_fret}")
    doc.save(dst, garbage=3, deflate=True)
    if marked:
        doc2.save(marked, garbage=3, deflate=True)
    return dict(counts=dict(report), issues=issues, chords=chord_map, key=keys, capo=capo_fret if capo else None)


def original_capo(doc):
    """원본 첫 쪽에 적힌 'Capo 2', '카포 2프렛'의 숫자. 없으면 0."""
    m = re.search(r"(?:capo|카포)[^\d\n]{0,10}(\d{1,2})(?!\d)", doc[0].get_text(), re.I)
    return int(m.group(1)) if m and int(m.group(1)) <= 11 else 0


def write_capo(doc, text):
    """첫 쪽 첫 보표 위의 빈자리에 카포 안내를 적는다."""
    page = next((p for p in doc if any(len(s[0]) in (4, 5, 6) for s in find_staves(p))), doc[0])
    staves = [s for s in find_staves(page) if len(s[0]) in (4, 5, 6) and s[2] - s[1] > 40]
    ys, x0, x1 = min(staves, key=lambda s: s[0][0])
    size = 11
    w, h = fitz.get_text_length(text, "hebo", size) + 8, size + 6
    pix = page.get_pixmap(colorspace=fitz.csGRAY)  # 1pt = 1px
    best = None
    for top in range(int(ys[0] - 28 - h), 7, -3):
        for k, x in enumerate((x0, (x0 + x1 - w) / 2, x1 - w)):
            ink = sum(sum(v < 200 for v in pix.samples[yy * pix.stride + max(0, int(x) - 2):yy * pix.stride + int(x + w) + 3])
                      for yy in range(max(0, top - 2), int(top + h) + 3))
            if best is None or ink < best[0]:
                best = (ink, x, top)
        if best[0] == 0:
            break
    _, x, top = best or (0, x0, 4)
    r = fitz.Rect(x, top, x + w, top + h)
    page.draw_rect(r, color=(0, 0, 0), fill=(1, 1, 1), width=0.8)
    page.insert_text((x + 4, r.y1 - 5), text, fontname="hebo", fontsize=size)


def key_name(chords):
    """첫 코드로 원키 추정 (마이너 코드면 'Bm'처럼)."""
    m = chords[0]["m"]
    q = m.group(3).strip()
    minor = q.startswith("m") and not q.startswith("maj")
    return m.group(1) + m.group(2) + ("m" if minor else "")


def transpose_key_name(name, n, plan):
    minor = name.endswith("m")
    root = name[:-1] if minor else name
    return shift_note(root, n, plan) + ("m" if minor else "")


def signature(chars, staves):
    """첫 오선보 음자리표 뒤의 조표 (♯ +개수, ♭ -개수). 음자리표가 없으면 None."""
    from .notation import CLEF, SIG
    for ys, x0, x1 in staves:
        if len(ys) != 5 or x1 - x0 <= 40:
            continue
        g = (ys[-1] - ys[0]) / 4
        row = sorted((c for c in chars if c["music"] and not c["c"].isspace() and ys[0] - g < c["origin"].y < ys[-1] + g and x0 - 5 < c["origin"].x < x1), key=lambda c: c["origin"].x)
        clef = next((c for c in row if c["sym"] in CLEF and c["origin"].x - x0 < 6 * g), None)
        if not clef:
            continue
        run, x = [], clef["origin"].x + 5 * g
        for c in (c for c in row if c["origin"].x > clef["origin"].x + 1):
            sign = {"#": 1, "b": -1}.get(c["sym"])
            if not sign or run and c["sym"] != run[0]["sym"] or len(run) == 7 or c["origin"].x > x + 2.2 * g:
                break
            if abs((ys[-1] - c["origin"].y) / (g / 2) - SIG[sign][len(run)] - CLEF[clef["sym"]][0]) > .35:
                break
            run.append(c)
            x = c["origin"].x
        return len(run) * (1 if run and run[0]["sym"] == "#" else -1)
    return None


def signature_key(f, minor=False):
    """조표 → 조 이름."""
    majors = ["Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#"]
    minors = ["Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#", "G#", "D#", "A#"]
    return minors[f + 7] + "m" if minor else majors[f + 7]


def analyze(src):
    """업로드 직후 분석: 페이지 수, 타브 줄·숫자·오선보·음표·코드 수, 원키 추정. supported는 악보 종류별 지원 여부."""
    doc = fitz.open(src)
    out = dict(pages=doc.page_count, tab_staves=0, frets=0, bass_frets=0, chords=0, note_staves=0, notes=0, has_text=False, key=None)
    first_chords = last_chord = sig = None
    for page in doc:
        chars = page_chars(page)
        if chars:
            out["has_text"] = True
        staves = find_staves(page)
        tab_staves = find_tabs(staves)
        tokens, _ = find_tab_tokens(chars, tab_staves)
        chords = find_chords(chars, staves)
        out["tab_staves"] += len(tab_staves)
        out["frets"] += len(tokens)
        out["bass_frets"] += sum(len(tab_staves[t["staff"]][0]) == 4 for t in tokens)
        out["note_staves"] += sum(len(ys) == 5 and x1 - x0 > 40 for ys, x0, x1 in staves)
        out["notes"] += sum(c["music"] and c["sym"] in "œ˙w\xcf\xfa" for c in chars)
        out["chords"] += len(chords)
        if sig is None:
            sig = signature(chars, staves)
        if chords:
            first_chords = first_chords or chords
            last_chord = max(chords, key=lambda c: (round(c["chars"][0]["origin"].y), c["chars"][0]["origin"].x))
    if first_chords:
        out["key"] = key_name(first_chords)
    if sig is not None and not (out["frets"] and first_chords):  # 타브나 코드가 없으면 조표로 정한다. 첫·끝 코드가 나란한 단조면 단조로 본다
        from .notation import choose_interval
        minor = signature_key(sig, True) in ([key_name([c]) for c in (first_chords[0], last_chord)] if first_chords else [])
        out["key"] = signature_key(sig, minor)
        out["targets"] = {n: signature_key(sig + choose_interval(sig, n)[1], minor) for n in range(-6, 7) if n}
    out["capo"] = original_capo(doc)
    out["supported"] = dict(tab=out["frets"] > out["bass_frets"], bass=out["bass_frets"] > 0, keys=out["note_staves"] > 0 and out["notes"] > 0 and not out["frets"])
    return out
