"""오선보 변환: 조옮김 이론 규칙, PDF 명령 해석, 지원하지 않는 악보에서 안전하게 물러나는지."""
import glob
import os

import fitz
import pytest

from app.engine import notation as N
from app.engine.transpose import local_plan, shift_note
from test_api import E5, RIFF, client, make_tab_pdf, upload

NAT = [0, 2, 4, 5, 7, 9, 11]


def midi(d, alter):  # d: C0에서 센 음이름 칸
    return d // 7 * 12 + NAT[d % 7] + alter


@pytest.mark.parametrize("n", [n for n in range(-6, 7) if n])
@pytest.mark.parametrize("f", range(-7, 8))
def test_every_note_moves_by_exactly_n(f, n):
    """모든 조표·이동폭·음·임시표에서: 새 조표 + 같은 어긋남 = 정확히 n반음 이동."""
    L, df = N.choose_interval(f, n)
    assert abs(f + df) <= 6
    for d in range(28, 42):
        for alter in (-1, 0, 1):
            delta = alter - N.sig_alter(f, d)
            assert midi(d + L, N.sig_alter(f + df, d + L) + delta) == midi(d, alter) + n


def test_known_keys():
    assert N.choose_interval(3, -2) == (-1, -2)   # A(#3) → G(#1), 한 칸 아래
    assert N.choose_interval(2, 1) == (1, -5)     # D(#2) → Eb(b3)
    assert [N.sig_alter(1, d) for d in range(7)] == [0, 0, 0, 1, 0, 0, 0]      # F#
    assert [N.sig_alter(-2, d) for d in range(7)] == [0, 0, -1, 0, 0, 0, -1]   # Bb Eb


def test_lexer_strings():
    ops = list(N.lex(rb"BT /F1 12 Tf (a\)b(c)\101) Tj <4 14> Tj [(x) -20.5 (y)] TJ ET"))
    assert [o for _, o in ops] == [b"BT", b"Tf", b"Tj", b"Tj", b"TJ", b"ET"]
    assert N.unstr(ops[2][0][0]) == b"a)b(c)A" and N.unstr(ops[3][0][0]) == b"A@"
    with pytest.raises(N.Unsupported):
        list(N.lex(b"(never closed"))


def run(pdf, **kw):
    up = upload(pdf).json()
    r = client.post("/api/transpose", json=dict(upload_id=up["upload_id"], semitones=-2, **kw))
    assert r.status_code == 200, r.text
    return r.json()


def test_status_without_notation_and_off():
    assert run(make_tab_pdf(E5 + RIFF))["notation"]["status"] == "none"
    assert run(make_tab_pdf(E5 + RIFF), notation=False)["notation"]["status"] == "off"


def test_unknown_notation_falls_back_to_tab_only():
    doc = fitz.open("pdf", make_tab_pdf(E5 + RIFF))
    for i in range(5):  # 음자리표·음표 글꼴을 알 수 없는 오선보
        doc[0].draw_line((40, 30 + 4 * i), (380, 30 + 4 * i), width=0.5)
    j = run(doc.tobytes())
    assert j["notation"]["status"] == "unsupported"
    assert j["chords"] == {"E": "D", "A": "G"} and j["counts"]["frets"] == 6


def test_chord_spelling_follows_local_key_signature():
    flat, sharp = (1, True), (0, False)
    rows = [(100, [(50, flat), (300, sharp)]), (200, [(50, sharp)])]
    at = lambda x, y: local_plan(rows, fitz.Point(x, y))
    assert [at(40, 90), at(200, 90), at(310, 90), at(60, 190)] == [flat, flat, sharp, sharp]
    assert at(60, 20) is None
    assert shift_note("G", 1, flat) == "Ab" and shift_note("G", 1, sharp) == "G#"


SAMPLE = glob.glob(os.path.join(os.path.dirname(__file__), "..", "..", "samples", "Orange*.pdf"))


@pytest.mark.skipif(not SAMPLE, reason="저작권 샘플은 저장소에 없음")
def test_real_score_end_to_end():
    with open(SAMPLE[0], "rb") as f:
        j = run(f.read())
    assert j["notation"] == dict(status="done", notes=1386, warnings=0)
    assert j["counts"]["frets"] == 995 and j["counts"]["chords"] == 104 and j["key"]["target"] == "Em"
