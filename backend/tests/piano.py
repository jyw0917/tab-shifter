"""시험용 건반 악보 PDF 만들기 (Maestro 글꼴 코드로 찍은 큰보표). 저작권 샘플 없이 오선보 변환을 검증한다."""
import fitz

G = 4.4  # 오선 간격
NAT = [0, 2, 4, 5, 7, 9, 11]
BOTTOM = {"&": 30, "?": 18}  # 맨 아랫줄: E4, G2 (C0=0에서 센 음이름 칸)
SHARPS, FLATS = [8, 5, 9, 6, 3, 7, 4], [4, 7, 3, 6, 2, 5, 1]
ORDER = [3, 0, 4, 1, 5, 2, 6]


def sig_alter(f, letter):
    k = ORDER.index(letter % 7)
    return 1 if f > 0 and k < f else -1 if f < 0 and 6 - k < -f else 0


def midi(d, alter):
    return 12 + d // 7 * 12 + NAT[d % 7] + alter


class Score:
    """note(보표, x, 음이름 칸, 변화음)으로 음을 찍으면서 기대하는 음높이를 notes에 적어 둔다."""

    def __init__(self, sig=2, font=None, clefs="&?"):
        self.doc = fitz.open()
        self.page = self.doc.new_page(width=595, height=300)
        self.out, self.notes, self.font = [], [], font
        self.sigs, self.clefs = [sig, sig], list(clefs)
        self.bot = [200.0, 140.0]
        self.mem = {}
        for s, b in enumerate(self.bot):
            for i in range(5):
                self.line(40, b + i * G, 560, b + i * G, .5)
            self.clef(s, 44, clefs[s])
            self.signature(s, 60, sig)
        self.line(40, self.bot[1], 40, self.bot[0] + 4 * G, .8)
        self.bar(560)

    def line(self, x0, y0, x1, y1, w=.6):
        self.out.append(f"{w} w {x0:.2f} {y0:.2f} m {x1:.2f} {y1:.2f} l S")

    def char(self, ch, x, y, size=17.6):
        code = ch.encode("cp1252").hex()
        self.out.append(f"BT /M {size:g} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm <{code}> Tj ET")

    def clef(self, s, x, ch, small=False):
        self.clefs[s] = ch
        self.char(ch, x, self.bot[s] + (1 if ch == "&" else 3) * G, 13.2 if small else 17.6)

    def signature(self, s, x, f):
        low = 0 if self.clefs[s] == "&" else -2
        for k in range(abs(f)):
            p = (SHARPS if f > 0 else FLATS)[k] + low
            self.char("#" if f > 0 else "b", x + k * G, self.bot[s] + p * G / 2)
        self.sigs[s] = f

    def bar(self, x):
        self.line(x, self.bot[1], x, self.bot[0] + 4 * G, .8)
        self.mem = {}

    def note(self, s, x, d, alter=None, stem=1, ch="œ", length=3.5):
        """→ 기둥 끝 y. alter가 지금 읽히는 값과 다르면 임시표를 찍는다."""
        p = d - BOTTOM[self.clefs[s]]
        y = self.bot[s] + p * G / 2
        now = self.mem.get((s, d), sig_alter(self.sigs[s], d))
        alter = now if alter is None else alter
        if alter != now:
            self.char({1: "#", -1: "b", 0: "n"}[alter], x - 5.5, y)
            self.mem[s, d] = alter
        for q in list(range(10, p + 1, 2)) + list(range(-2, p - 1, -2)):
            self.line(x - 1.5, self.bot[s] + q * G / 2, x + 6.7, self.bot[s] + q * G / 2)
        self.char(ch, x, y)
        self.notes.append((round(x, 1), midi(d, alter)))
        tip = y + stem * length * G
        if stem:
            self.line(x + 5.1 if stem > 0 else x + .2, y, x + 5.1 if stem > 0 else x + .2, tip)
        return tip

    def beam(self, x0, y0, x1, y1, t=2.2):
        self.out.append(f"{x0} {y0} m {x1} {y1} l {x1} {y1 - t} l {x0} {y0 - t} l h f")

    def text(self, x, y, s, size=9):
        self.out.append(f"BT /H {size} Tf 1 0 0 1 {x} {y} Tm ({s}) Tj ET")

    def pdf(self):
        page, doc = self.page, self.doc
        fx = doc.get_new_xref()
        if self.font:  # 눈으로 볼 때: 실제 글꼴
            ff = doc.get_new_xref()
            doc.update_object(ff, f"<</Length1 {len(self.font)}>>")
            doc.update_stream(ff, self.font, new=True)
            fd = doc.get_new_xref()
            doc.update_object(fd, f"<</Type/FontDescriptor/FontName/AAAAAA+Maestro/Flags 32/FontBBox[-500 -1000 2000 2000]/ItalicAngle 0/Ascent 1000/Descent -500/CapHeight 700/StemV 80/FontFile2 {ff} 0 R>>")
            desc = f"/FontDescriptor {fd} 0 R"
        else:
            desc = ""
        w = {0x9C: 300, 0x77: 420, 0x23: 250, 0x62: 220, 0x6E: 170, 0x26: 640, 0x3F: 660, 0x2E: 120, 0x6A: 250, 0x4A: 250}
        widths = " ".join(str(w.get(c, 300)) for c in range(32, 256))
        doc.update_object(fx, f"<</Type/Font/Subtype/TrueType/BaseFont/{'AAAAAA+' if self.font else ''}Maestro/Encoding/WinAnsiEncoding/FirstChar 32/LastChar 255/Widths[{widths}]{desc}>>")
        hx = doc.get_new_xref()
        doc.update_object(hx, "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>")
        doc.xref_set_key(page.xref, "Resources", f"<</Font<</M {fx} 0 R/H {hx} 0 R>>>>")
        cx = doc.get_new_xref()
        doc.update_object(cx, "<<>>")
        doc.update_stream(cx, "\n".join(self.out).encode(), new=True)
        page.set_contents(cx)
        return doc.tobytes()


def full_score(sig=2, font=None):
    """큰보표 한 단: 화음·덧줄·임시표·꼬리·두 보표에 걸친 꼬리·중간 음자리표·조바꿈·코드·이음줄."""
    s = Score(sig, font)

    def off(d, way=1):
        """조표에서 반음 벗어난 변화음 (♯이 붙은 음은 제자리로, 겹임시표는 안 만든다)."""
        a = sig_alter(s.sigs[0], d)
        return 0 if a else way

    s.text(100, 235, "D")
    s.text(300, 235, "Bm7")
    s.text(230, 280, "A Song for Emma", 14)
    # 1마디: 오른손 화음(임시표 포함), 왼손 8분음표 꼬리
    s.note(0, 105, 35, off(35))
    s.note(0, 105, 37)
    s.note(0, 105, 39, length=2)
    s.char(".", 113, s.bot[0] + 5 * G / 2)
    a = [s.note(1, 100 + 20 * i, d, stem=1, length=n) for i, (d, n) in enumerate(((16, 5), (20, 3.5), (23, 3.5), (20, 3.5)))]
    top = max(a)
    for i, d in enumerate((16, 20, 23, 20)):
        s.line(105.1 + 20 * i, s.bot[1] + (d - 18) * G / 2, 105.1 + 20 * i, top)
    s.beam(105.1, top, 165.1, top)
    s.note(0, 150, 42, off(42, -1), stem=-1)  # 덧줄 위
    s.note(0, 175, 26, stem=1)                      # 덧줄 아래
    s.bar(195)
    # 2마디: 두 보표에 걸친 꼬리 (왼손에서 오른손으로)
    y = 188.0
    for st, x, d, up in ((1, 210, 21, 1), (1, 230, 25, 1), (0, 250, 32, -1), (0, 270, 35, -1)):
        s.note(st, x, d, stem=0)
        xs = x + (5.1 if up > 0 else .2)
        s.line(xs, s.bot[st] + (d - BOTTOM[s.clefs[st]]) * G / 2, xs, y)
    s.beam(215.1, y, 270.2, y)
    s.bar(290)
    # 3마디: 왼손이 높은음자리표로 바뀌었다가 돌아온다
    s.note(0, 300, 34, stem=0, ch="w")
    s.clef(1, 298, "&", True)
    s.note(1, 315, 33, off(33))
    s.note(1, 335, 35)
    s.clef(1, 350, "?", True)
    s.note(1, 365, 22, stem=-1)
    s.note(1, 385, 17, stem=1)
    s.out.append("302 230 m 320 238 360 238 390 226 c 360 236 320 236 302 230 c h f")
    s.bar(410)
    # 홑세로줄 뒤 조바꿈 (두 보표 나란히)
    new = sig - 3 if sig > 0 else sig + 3
    for st in (0, 1):
        s.signature(st, 415, new)
    if new:
        for st, d in ((0, 34), (0, 36), (1, 20), (1, 23)):
            s.note(st, 450 + 5 * (d % 7), d)
        s.note(0, 500, 38, off(38))
        s.note(1, 500, 19, off(19))
    return s


BASS = (43, 38, 33, 28)
SPELL = [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (3, 0), (3, 1), (4, 0), (4, 1), (5, 0), (5, 1), (6, 0)]


def bass_score(tab, sig=0, chords=(), font=None, mute_line=False, tab_size=6.2, tuning=BASS):
    """낮은음자리표 오선보 + 4줄 타브. tab: [(x, 줄, 프렛)]. 오선보는 실제보다 한 옥타브 높게 적는다.
    tuning에 줄 여섯 개를 넣으면 높은음자리표 오선보 + 6줄 기타 타브."""
    s = Score(sig, font, clefs="??" if len(tuning) == 4 else "&?")
    keep = [o for o in s.out if not any(f" {s.bot[1] + k * G:.2f} " in o for k in (0, 1, 2, 3, 4))]
    low = [f"{s.bot[1] + (q - 2) * G / 2:.2f} Tm" for q in SHARPS + FLATS]
    s.out = [o for o in keep if not any(v in o for v in low)]
    s.tab = [160 - 6.4 * i for i in range(len(tuning))]
    for y in s.tab:
        s.line(40, y, 560, y, .5)
    s.line(40, s.tab[-1], 40, s.bot[0] + 4 * G, .8)
    s.line(560, s.tab[-1], 560, s.tab[0], .8)
    if mute_line:  # 타브 바로 위 점선 (줄 간격과 비슷한 거리)
        s.line(200, s.tab[0] + 6.4, 320, s.tab[0] + 6.4, .5)
    for x, y, name in chords:
        s.text(x, y, name)
    for x, string, fret in tab:
        paren, fret = isinstance(fret, str), int(str(fret).strip('()'))
        m = tuning[string - 1] + fret + 12
        letter, alter = SPELL[m % 12]
        s.note(0, x, m // 12 * 7 - 7 + letter, alter, stem=0)
        y = s.tab[string - 1]
        w = 3.45 * len(str(fret))
        s.out.append(f"1 1 1 rg {x + 2.5 - w / 2 - .3:.2f} {y - 2.4:.2f} {w + .6:.2f} 4.8 re f 0 g")
        text = f"\\({fret}\\)" if paren else str(fret)
        left = x + 2.5 - w / 2 - (2.06 if paren else 0)
        s.out.append(f"BT /H {tab_size} Tf 1 0 0 1 {left:.2f} {y - 2.2:.2f} Tm ({text}) Tj ET")
    return s
