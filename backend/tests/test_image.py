"""그림으로만 된 건반 악보. 음표를 직접 그려 그림 PDF로 만든 뒤, 옮긴 결과를 다시 읽어 음높이를 견준다(저작권 샘플 없음)."""
import functools
import json

import fitz
import pytest

from app import browser
from app.engine import analyze, transpose_images
from app.engine.image_chords import find_image_chords
from app.engine.image_read import read_page
from app.engine.image_score import sort_parts
from app.engine.photo import photo_to_pdf
from app.engine.transpose import shift_note
from piano import BOTTOM, FLATS, SHARPS, midi, sig_alter

GAP = 5.0
SIGN = {"#": 1, "b": -1, "n": 0, "x": 2, "bb": -2}
# 기호: (글자, 기준 줄에서 위·아래로 뻗는 칸 수). 내장 글꼴에 없는 음악 기호는 Noto Music으로 이어진다
GLYPH = {1: ("\u266f", 1.4, 1.4), -1: ("\u266d", 1.76, .7), 0: ("\u266e", 1.36, 1.36), "&": ("\U0001d11e", 4.39, 2.63), "?": ("\U0001d122", 1.05, 2.54)}


@functools.cache
def glyph(ch):
    """100pt로 찍었을 때 글자가 차지하는 자리 (왼쪽, 위, 아래)"""
    page = fitz.open().new_page(width=300, height=300)
    w = fitz.TextWriter(page.rect)
    w.append((100, 150), ch, font=fitz.Font("helv"), fontsize=100)
    w.write_text(page)
    pix = page.get_pixmap(colorspace=fitz.csGRAY)
    dark = [(i % pix.stride, i // pix.stride) for i, v in enumerate(pix.samples) if v < 128]
    return min(x for x, _ in dark) - 100, min(y for _, y in dark) - 150, max(y for _, y in dark) - 149


class Picture:
    """큰보표 두 단. note()로 찍으면서 기대하는 음높이를 notes에 적는다."""

    def __init__(self, sig=0, font="helv", tight=1.2):
        self.doc = fitz.open()
        self.sig, self.chord_font, self.tight = sig, font, tight
        self.new_page()

    def new_page(self):
        self.page = self.doc.new_page(width=595, height=420)
        self.top = [90.0, 160.0, 270.0, 340.0]
        for s, y in enumerate(self.top):
            for i in range(5):
                self.page.draw_line((40, y + i * GAP), (555, y + i * GAP), width=.6)
            low = 0 if s % 2 == 0 else -2
            self.sign("&?"[s % 2], 44, y + (3 if s % 2 == 0 else 1) * GAP)
            for k in range(abs(self.sig)):
                p = (SHARPS if self.sig > 0 else FLATS)[k] + low
                self.sign(1 if self.sig > 0 else -1, 66 + k * self.tight * GAP, y + 4 * GAP - p * GAP / 2)
        for a, b in ((0, 1), (2, 3)):
            for x in (40, 555):
                self.page.draw_line((x, self.top[a]), (x, self.top[b] + 4 * GAP), width=.8)

    def sign(self, kind, x, y):
        """기호를 왼쪽 끝 x, 기준 줄 y에 맞춰 찍는다."""
        ch, up, down = GLYPH[kind]
        left, top, bottom = glyph(ch)
        size = (up + down) * GAP / (bottom - top)
        w = fitz.TextWriter(self.page.rect)
        w.append((x - left * size, y - up * GAP - top * size), ch, font=fitz.Font("helv"), fontsize=100 * size)
        w.write_text(self.page)

    def note(self, s, x, d, alter=None, up=True, hollow=False):
        """d: C0=0에서 센 음이름 칸. alter: 붙일 임시표"""
        k = d - BOTTOM["&?"[s % 2]]
        y = self.top[s] + 4 * GAP - k * GAP / 2
        turn = (fitz.Point(x, y), fitz.Matrix(1, 1).prerotate(24))
        sh = self.page.new_shape()
        sh.draw_oval(fitz.Rect(x - .64 * GAP, y - .46 * GAP, x + .64 * GAP, y + .46 * GAP))
        sh.finish(fill=(0, 0, 0), color=None, morph=turn)
        if hollow:
            sh.draw_oval(fitz.Rect(x - .56 * GAP, y - .22 * GAP, x + .56 * GAP, y + .22 * GAP))
            sh.finish(fill=(1, 1, 1), color=None, morph=turn)
        for m in [m for m in range(-12, 22, 2) if k <= m < 0 or 8 < m <= k]:
            q = self.top[s] + 4 * GAP - m * GAP / 2
            sh.draw_line((x - GAP, q), (x + GAP, q))
        side = .58 * GAP if up else -.58 * GAP
        sh.draw_line((x + side, y - (.15 if up else -.15) * GAP), (x + side, y - (3.5 if up else -3.5) * GAP))
        sh.finish(width=.6)
        sh.commit()
        if alter is not None:
            self.sign(alter, x - 1.9 * GAP, y)

    def word(self, x, y, text, size=9):
        self.page.insert_text((x, y), text, fontname=self.chord_font, fontsize=size)

    def pdf(self, path, dpi=300, tilt=0):
        """쪽마다 그림 한 장짜리 PDF로 저장한다."""
        out = fitz.open()
        for p in self.doc:
            m = fitz.Matrix(dpi / 72, dpi / 72).prerotate(tilt)
            pix = p.get_pixmap(matrix=m, colorspace=fitz.csGRAY)
            new = out.new_page(width=pix.width * 72 / dpi, height=pix.height * 72 / dpi)
            new.insert_image(new.rect, stream=pix.tobytes("jpg", jpg_quality=90))
        out.save(str(path))
        return str(path)


class Lead(Picture):
    """재즈 리드시트: 한 줄짜리 높은음 보표 넷, 음자리표와 조표는 첫 줄에만. bold면 획이 굵다."""

    def __init__(self, sig=1, bold=False):
        self.bold = bold
        super().__init__(sig)

    def new_page(self):
        self.page = self.doc.new_page(width=595, height=420)
        self.top = [80.0, 165.0, 250.0, 335.0]
        for y in self.top:
            for i in range(5):
                self.page.draw_line((40, y + i * GAP), (555, y + i * GAP), width=.5)
            for x in (40, 300, 555):
                self.page.draw_line((x, y), (x, y + 4 * GAP), width=1.6 if self.bold else .8)
        self.sign("&", 44, self.top[0] + 3 * GAP)
        for k in range(abs(self.sig)):
            p = (SHARPS if self.sig > 0 else FLATS)[k]
            self.sign(1 if self.sig > 0 else -1, 66 + k * 1.2 * GAP, self.top[0] + 4 * GAP - p * GAP / 2)

    def note(self, s, x, d, alter=None, up=True, hollow=False):
        top, self.top = self.top, [y for y in self.top for _ in range(2)]  # 짝수 번째 보표가 높은음자리표
        super().note(2 * s, x, d, alter, up, hollow)
        if self.bold:
            y = top[s] + 4 * GAP - (d - BOTTOM["&"]) * GAP / 2
            side = .55 * GAP if up else -.55 * GAP
            self.page.draw_line((x + side, y), (x + side, y - (3.5 if up else -3.5) * GAP), width=1.1)
        self.top = top


def lead_page(sig=1, bold=False):
    p = Lead(sig, bold)
    for s in range(4):
        for i, k in enumerate((-2, 0, 2, 4, 6, 8, 10)):
            p.note(s, (120, 165, 210, 255, 335, 380, 425)[i], BOTTOM["&"] + k, up=k < 4)
        p.note(s, 500, BOTTOM["&"] + 5, alter=1 if s % 2 else None, up=False)
    return p


def pitches(page):
    """그 쪽의 음높이를 [(보표, x, 음높이)]로 읽는다. 임시표는 바로 붙은 음에만 적용한다(시험 악보는 음마다 따로 붙인다)."""
    r = read_page(page)
    out = []
    for h in r["heads"]:
        s = r["staves"][h["staff"]]
        d = h["k"] + BOTTOM[s["clefs"][0]["sym"]]
        own = [SIGN[g["sym"]] for g in r["accs"] if g["head"] is h]
        out.append((h["staff"], round(h["x"] / r["scale"]), midi(d, own[0] if own else sig_alter(s["sig"], d))))
    return sorted(out)


def full_page(sig, font="helv"):
    """높은음·낮은음, 덧줄, 흰 음표, 화음, 임시표가 고루 든 한 쪽"""
    p = Picture(sig, font)
    for s in range(4):
        base = BOTTOM["&?"[s % 2]]
        for i, k in enumerate((-3, -1, 1, 4, 6, 9, 11)):
            p.note(s, 130 + 45 * i, base + k, up=k < 4, hollow=i % 3 == 1)
        p.note(s, 450, base + 1)
        p.note(s, 450, base + 3)
        own = sig_alter(sig, base + 5)
        p.note(s, 500, base + 5, alter=0 if own else 1, up=False)
        p.note(s, 530, base + 2, alter=0 if sig_alter(sig, base + 2) else -1)
    return p


@pytest.mark.parametrize("sig", [0, 3, -2])
def test_reads_every_note(tmp_path, sig):
    doc = fitz.open(full_page(sig).pdf(tmp_path / "a.pdf"))
    r = read_page(doc[0])
    assert {s["sig"] for s in r["staves"]} == {sig}
    assert len(r["heads"]) == 4 * 11 and sum(h["hollow"] for h in r["heads"]) == 4 * 2
    assert len(r["accs"]) == 8 and sort_parts(r) == []


@pytest.mark.parametrize("sig,n", [(0, 2), (0, -3), (0, 6), (3, 1), (3, -2), (-2, 3), (-2, -5)])
def test_every_pitch_moves_by_the_same_amount(tmp_path, sig, n):
    src = full_page(sig).pdf(tmp_path / "a.pdf")
    r = transpose_images(src, str(tmp_path / "b.pdf"), n, marked=str(tmp_path / "m.pdf"))
    before, after = pitches(fitz.open(src)[0]), pitches(fitz.open(str(tmp_path / "b.pdf"))[0])
    assert r["notes"] == len(before) == len(after) == 44 and r["issues"] == [] and not (tmp_path / "m.pdf").exists()
    room = max(b[1] - a[1] for a, b in zip(before, after))  # 조표가 길어지면 음표가 오른쪽으로 비킨다
    assert 0 <= room < 25
    assert [(s, m + n) for s, _, m in before] == [(s, m) for s, _, m in after]


@pytest.mark.parametrize("tilt", [.25, -.8])
def test_slightly_tilted_scans_are_straightened(tmp_path, tilt):
    src = full_page(0).pdf(tmp_path / "a.pdf", tilt=tilt)
    r = transpose_images(src, str(tmp_path / "b.pdf"), 2)
    before = pitches(fitz.open(full_page(0).pdf(tmp_path / "c.pdf"))[0])
    after = pitches(fitz.open(str(tmp_path / "b.pdf"))[0])
    assert r["notes"] == 44 and [(s, m + 2) for s, _, m in before] == [(s, m) for s, _, m in after]


def test_joined_and_broken_signatures(tmp_path):
    """♯끼리 맞닿은 조표도 읽고, 한 보표만 조표가 다르면 알린다."""
    for sig, tight in ((4, 1.0), (1, 1.2), (-1, 1.2), (-6, 1.0), (7, 1.2)):
        p = Picture(sig, tight=tight)
        p.note(0, 200, 34)
        r = read_page(fitz.open(p.pdf(tmp_path / "a.pdf"))[0])
        assert {s["sig"] for s in r["staves"]} == {sig}
    p = Picture(0)
    p.sign(1, 66, p.top[0])
    p.note(0, 200, 34)
    r = read_page(fitz.open(p.pdf(tmp_path / "b.pdf"))[0])
    assert any("조표" in q["text"] for q in sort_parts(r))


CHORDS = ["C", "G", "Em7", "F#m7", "Bb/D", "A7sus4", "Dm7", "Gmaj7"]


@pytest.mark.parametrize("font", ["helv", "tiro"])
def test_chords_change_and_words_stay(tmp_path, font):
    p = full_page(0, font)
    for i, c in enumerate(CHORDS):
        p.word(75 + 60 * i, 58, c)
    p.word(200, 25, "Great Day by Abe", 14)
    p.word(130, 137, "Go and be")
    src = p.pdf(tmp_path / "a.pdf")
    r = transpose_images(src, str(tmp_path / "b.pdf"), 2)
    assert set(r["names"]) == set(CHORDS) and r["order"] == CHORDS
    assert r["names"]["C"] == shift_note("C", 2, (1, False)) == "D" and r["names"]["Bb/D"] == "C/E" and r["names"]["F#m7"] == "G#m7"
    again = read_page(fitz.open(str(tmp_path / "b.pdf"))[0])
    sort_parts(again)
    assert [c["name"] for c in sorted(find_image_chords(again)[0], key=lambda c: c["x"])] == [r["names"][c] for c in CHORDS]
    a, b = (fitz.open(f)[0].get_pixmap(dpi=100, clip=fitz.Rect(150, 5, 400, 32), colorspace=fitz.csGRAY) for f in (src, str(tmp_path / "b.pdf")))
    assert sum(abs(x - y) for x, y in zip(a.samples, b.samples)) / len(a.samples) < 6 and min(b.samples) < 90  # 제목은 그대로


@pytest.fixture
def ask(tmp_path, monkeypatch):
    monkeypatch.setattr(browser, "STORAGE", tmp_path / "scores")

    def call(op, data=None, **args):
        ok, r = browser.call(op, json.dumps(args), data)
        return ok, json.loads(r) if ok and isinstance(r, str) else r
    return call


def test_whole_flow_with_several_pages(tmp_path, ask, monkeypatch):
    p = full_page(0)
    for i in range(2):  # 오선이 없는 표지 한 쪽과 악보 한 쪽
        p.doc.new_page(width=595, height=420).insert_text((200, 200), "Cover", fontsize=30)
        p.new_page()
        p.note(0, 200, 34)
    p.doc.delete_page(3)
    seen = []
    monkeypatch.setattr(browser, "on_progress", lambda done, total: seen.append(done / total))
    ok, up = ask("analyze", open(p.pdf(tmp_path / "a.pdf"), "rb").read(), filename="그림.pdf")
    assert ok and up["image"] == "keys" and up["key"] == "C" and up["targets"]["2"] == "D"
    assert up["reasons"]["keys"] is None and "건반 오선지" in up["reasons"]["tab"]
    ok, job = ask("transpose", upload_id=up["upload_id"], kind="keys", semitones=2, max_fret=None, capo=False)
    assert ok and job["notation"]["image"] and job["notation"]["sig"] == [0, 2] and job["notation"]["notes"] == 46
    assert job["pages"] == 4 and job["notation"]["unread"] == [2] and job["key"] == dict(original="C", target="D")
    assert seen == sorted(seen) and seen[-1] == 1
    ok, png = ask("preview", job_id=job["job_id"], which="result", page=1)
    assert ok and png.startswith(b"\x89PNG")


def tab_picture(lines):
    p = Picture()
    p.doc = fitz.open()
    p.page = p.doc.new_page(width=595, height=420)
    for y in (80, 180, 280):
        for i in range(lines):
            p.page.draw_line((40, y + 7 * i), (555, y + 7 * i), width=.6)
        for x in range(60, 540, 40):
            p.page.insert_text((x, y + 9), str(x % 9), fontsize=8)
    return p


@pytest.mark.parametrize("lines", [6, 4])
def test_tab_pictures_are_refused(tmp_path, ask, lines):
    ok, up = ask("analyze", open(tab_picture(lines).pdf(tmp_path / "a.pdf"), "rb").read(), filename="a.pdf")
    assert ok and up["image"] == "tab" and all("타브" in r for r in up["reasons"].values())


def test_pictures_without_staves_are_refused(tmp_path, ask):
    p = Picture()
    p.doc = fitz.open()
    p.doc.new_page(width=595, height=420).insert_text((100, 100), "Hello", fontsize=40)
    ok, up = ask("analyze", open(p.pdf(tmp_path / "a.pdf"), "rb").read(), filename="a.pdf")
    assert ok and up["image"] is None and all("스캔" in r for r in up["reasons"].values())


@pytest.mark.parametrize("dpi,image,coarse", [(300, "keys", False), (150, "keys", True), (90, "blurry", None)])
def test_low_resolution_is_told_or_refused(tmp_path, ask, dpi, image, coarse):
    ok, up = ask("analyze", open(full_page(0).pdf(tmp_path / "a.pdf", dpi=dpi), "rb").read(), filename="a.pdf")
    assert ok and up["image"] == image and up.get("coarse") == coarse
    assert (up["reasons"]["keys"] is None) == (image == "keys")


def test_vector_scores_do_not_go_the_picture_way(tmp_path):
    from piano import Score
    s = Score()
    (tmp_path / "v.pdf").write_bytes(s.pdf())
    assert analyze(str(tmp_path / "v.pdf"))["note_staves"] == 2


@pytest.mark.parametrize("sig,n", [(1, 2), (-2, 3)])
def test_lead_sheet_with_a_clef_only_on_the_first_line(tmp_path, sig, n):
    src, out = lead_page(sig).pdf(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")
    before = pitches(fitz.open(src)[0])
    r = transpose_images(src, out, n)
    after = pitches(fitz.open(out)[0])
    assert r["notes"] == len(before) == len(after) == 32 and r["issues"] == []
    assert {b[2] - a[2] for a, b in zip(before, after)} == {n}
    assert [bool(s["implied"]) for s in read_page(fitz.open(out)[0])["staves"]] == [False, True, True, True]  # 없던 조표를 새로 그리지 않는다


def test_jazz_chord_spellings(tmp_path):
    p = lead_page()
    names = ["Gma7", "F#\u00f87", "A-7", "E-", "Cma7", "D7"]
    for i, name in enumerate(names):
        p.word(110 + 70 * i, p.top[1] - 22, name, size=11)
    doc = fitz.open(p.pdf(tmp_path / "a.pdf"))
    r = read_page(doc[0])
    sort_parts(r)
    chords, lost = find_image_chords(r)
    assert [c["name"] for c in sorted(chords, key=lambda c: c["x"])] == ["Gmaj7", "F#\u00f87", "A-7", "E-", "Cmaj7", "D7"] and not lost


def test_small_pictures_are_read_only_when_the_strokes_are_bold(tmp_path, ask):
    for bold, image in ((True, "keys"), (False, "blurry")):
        data = open(lead_page(1, bold).pdf(tmp_path / f"{bold}.pdf", dpi=84), "rb").read()
        assert ask("analyze", data, filename="a.pdf")[1]["image"] == image


def photo(p, kind, dpi=200, shade=False, turned=False):
    """악보 첫 쪽을 사진 파일로. shade: 한쪽이 어두운 종이, turned: 옆으로 누인 채 회전 정보만 적힌 JPG"""
    pix = p.doc[0].get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72).prerotate(-90 if turned else 0), colorspace=fitz.csGRAY)
    if shade:
        w, st, src = pix.width, pix.stride, pix.samples
        cols = [bytes(v * (110 + 110 * x // w) // 255 for v in range(256)) for x in range(0, w, 8)]
        data = b"".join(src[y * st + x:y * st + min(x + 8, w)].translate(cols[x // 8]) for y in range(pix.height) for x in range(0, w, 8))
        pix = fitz.Pixmap(fitz.csGRAY, w, pix.height, data, False)
    data = pix.tobytes(kind)
    if turned:
        exif = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
        data = data[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + data[2:]
    return data


@pytest.mark.parametrize("kind,how", [("png", {}), ("jpg", {"shade": True}), ("jpg", {"turned": True})])
def test_photos_are_read_like_picture_pdfs(tmp_path, ask, kind, how):
    data = photo(full_page(3), kind, **how)
    ok, up = ask("analyze", data, filename=f"내 악보.{kind}")
    assert ok and up["image"] == "keys" and up["filename"] == "내 악보" and up["key"] == "A"
    ok, job = ask("transpose", upload_id=up["upload_id"], kind="keys", semitones=-2, max_fret=None, capo=False)
    assert ok and job["notation"]["notes"] == 44 and not job["issues"] and job["filename"] == "내 악보_-2.pdf"


def test_broken_photos_are_told(ask):
    ok, msg = ask("analyze", b"\xff\xd8\xff" + b"x" * 50, filename="a.jpg")
    assert not ok and "사진을 열 수 없습니다" in msg


def test_clean_pictures_keep_their_tones():
    p = Picture()
    out = fitz.open("pdf", photo_to_pdf(photo(p, "png")))[0]
    assert out.rect.width == 842 and max(out.get_pixmap(colorspace=fitz.csGRAY).samples) == 255
