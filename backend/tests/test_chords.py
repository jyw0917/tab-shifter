"""코드 인식: 타브 보표 위 코드 기호만 바꾸고 제목·가수·섹션 이름·튜닝 안내는 건드리지 않는다."""
import os
import tempfile

import fitz

from app.engine.transpose import CHORD_RE, find_chords, find_staves, page_chars, process

HEADER = [  # (x, y, 글) — 코드보다 A~G 글자가 훨씬 많은 머리말 (글꼴도 코드와 다름)
    (150, 30, "LOVE SONG"),
    (300, 14, "1/Guitar 1&2"),
    (40, 46, "MEMI 'LOVE SONG' (2024.10) Ending"),
    (40, 58, "<Gt.2 - Drop D Tuning>"),
    (40, 70, "6 = D  5 = A  4 = D  3 = G  2 = B  1 = E"),
]


def make_pdf():
    doc = fitz.open()
    page = doc.new_page(width=400, height=260)
    ys = [170 + 5 * i for i in range(6)]
    for y in ys:
        page.draw_line((40, y), (380, y), width=0.5)
    page.draw_line((40, ys[0]), (40, ys[-1]), width=0.8)
    for x, s, f in [(70, 6, 5), (70, 5, 7), (200, 3, 2)]:
        y = ys[s - 1]
        page.draw_rect(fitz.Rect(x - 1, y - 2.5, x + 6, y + 2.5), color=None, fill=(1, 1, 1))
        page.insert_text((x, y + 1.8), str(f), fontname="hebo", fontsize=5.4)
    for x, y, t in HEADER:
        page.insert_text((x, y), t, fontname="tiro", fontsize=9)
    page.insert_text((60, 130), "A Intro", fontname="tiro", fontsize=9)   # 섹션 표시
    page.insert_text((60, 150), "DM7", fontname="helv", fontsize=8.3)      # 첫 줄 맨 위 코드
    page.insert_text((200, 150), "Gm", fontname="helv", fontsize=8.3)
    page.insert_text((300, 150), "A/C#", fontname="helv", fontsize=8.3)
    return doc


def test_chord_grammar_rejects_words():
    for w in ["Chorus", "Guitar", "Ending", "FOR", "EMI)", "G'", "Gt.2", "Bass", "Drop"]:
        assert not CHORD_RE.match(w), w
    for c in ["DM7", "Gm", "A/C#", "D(add9)", "Esus4", "G7(b5)", "F#m7", "Bbmaj7", "Cdim7", "Baug", "Am7(b5)"]:
        assert CHORD_RE.match(c), c


def test_only_chords_above_staff_are_found():
    doc = make_pdf()
    page = doc[0]
    chords = find_chords(page_chars(page), find_staves(page))
    assert [c["text"] for c in chords] == ["DM7", "Gm", "A/C#"]


def test_header_text_unchanged_and_top_chords_transposed():
    d = tempfile.mkdtemp()
    src, dst = os.path.join(d, "in.pdf"), os.path.join(d, "out.pdf")
    make_pdf().save(src)
    r = process(src, 1, dst)
    assert r["chords"] == {"DM7": "EbM7", "Gm": "Abm", "A/C#": "Bb/D"}
    out = fitz.open(dst)
    text = out[0].get_text()
    for _, _, t in HEADER:
        assert t in text, t
    assert "A Intro" in text
    for new in ["EbM7", "Abm", "Bb/D"]:
        assert new in text, new


def found(*texts):
    """보표 위 한 줄에 (x, 글, 글꼴, 크기)를 찍고 인식된 코드를 왼쪽부터 돌려준다."""
    doc = fitz.open()
    page = doc.new_page(width=400, height=260)
    for i in range(6):
        page.draw_line((40, 170 + 5 * i), (380, 170 + 5 * i), width=0.5)
    for x, t, font, size in texts:
        page.insert_text((x, 150), t, fontname=font, fontsize=size)
    chords = find_chords(page_chars(page), find_staves(page))
    return [c["text"] for c in sorted(chords, key=lambda c: c["chars"][0]["bbox"].x0)]


def test_chord_next_to_volta_number():
    assert found((100, "E", "helv", 8.8), (108, "1.", "tiro", 7.3)) == ["E"]
    assert found((92, "2.", "tiro", 7.3), (100, "E", "helv", 8.8)) == ["E"]


def test_tightly_packed_chords():
    assert found((100, "F#7 F#/A# G/CEM7", "helv", 8.3)) == ["F#7", "F#/A#", "G/C", "EM7"]


def test_bass_only_slash():
    assert found((100, "A", "helv", 8.3), (200, "/B", "helv", 8.3)) == ["A", "B"]
    assert found((200, "/BE", "helv", 8.3)) == ["B", "E"]


def test_words_made_of_note_letters_are_not_chords():
    for w in ["BAD", "DADGAD", "N.C.", "Drop D Tuning", "A Intro", "5 = A"]:
        assert found((100, w, "helv", 8.3)) == [], w
