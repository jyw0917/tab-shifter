"""4줄 베이스 타브: 저장된 PDF의 숫자를 다시 읽어 실제 소리가 정확히 n반음 움직였는지 대조한다."""
import glob
import os

import fitz
import pytest

from app.engine.relocate import BASS
from app.engine.transpose import find_staves, find_tabs
from piano import bass_score, full_score
from test_api import E5, RIFF, client, make_tab_pdf, upload

LINE = [(80, 4, 0), (105, 4, 3), (130, 3, 0), (155, 3, 2), (180, 2, 0), (205, 2, 2), (230, 1, 0), (255, 1, 2),
        (280, 1, 12), (305, 4, 5), (330, 3, 7), (355, 2, 9), (380, 1, 19), (405, 4, 1), (430, 3, 3), (455, 4, 0), (480, 2, 5)]
CHORDS = [(80, 232, "Em7"), (280, 232, "A/C#")]


def read_tab(data):
    """눈에 보이는 타브 숫자 [(줄, 프렛)]. 덮어쓴 옛 숫자는 흰 칸 아래에 글자로 남아 있어서, 같은 자리에서는 나중에 그린 것만 읽는다."""
    page = fitz.open("pdf", data)[0]
    tabs = find_tabs(find_staves(page))
    assert [len(t[0]) for t in tabs] == [4]
    ys, top = tabs[0][0], {}
    for sp in page.get_texttrace():
        text = "".join(chr(c[0]) for c in sp["chars"])
        x, y = (sp["chars"][0][3][0] + sp["chars"][-1][3][2]) / 2, sp["chars"][0][2][1] - 2.2
        text = text.strip("()")
        if text.isdigit() and ys[0] - 3 < y < ys[-1] + 3:
            top[round((x - 82.5) / 5)] = (min(range(4), key=lambda k: abs(ys[k] - y)) + 1, int(text))
    return [top[k] for k in sorted(top)]


def convert(pdf, n, **kw):
    up = upload(pdf, "bass.pdf").json()
    r = client.post("/api/transpose", json=dict(dict(upload_id=up["upload_id"], semitones=n, kind="bass"), **kw))
    assert r.status_code == 200, r.text
    j = r.json()
    return up, j, client.get(f"/api/jobs/{j['job_id']}/download").content


@pytest.mark.parametrize("n", [n for n in range(-6, 7) if n])
@pytest.mark.parametrize("max_fret", [20, 24])
def test_every_bass_note_sounds_n_higher(n, max_fret):
    pdf = bass_score(LINE, chords=CHORDS).pdf()
    assert read_tab(pdf) == [(s, f) for _, s, f in LINE]
    up, j, out = convert(pdf, n, max_fret=max_fret)
    assert up["supported"] == dict(tab=False, bass=True, keys=False)
    assert j["notation"]["status"] == "done" and j["notation"]["notes"] == len(LINE)
    assert j["counts"]["chords"] == 2 and not j["counts"].get("failed")
    new, octave = read_tab(out), 0
    assert len(new) == len(LINE)
    for (_, s, f), (ns, nf) in zip(LINE, new):
        want, got = BASS[s - 1] + f + n, BASS[ns - 1] + nf
        assert 0 <= nf <= max_fret
        if got != want:  # 4번줄 개방보다 낮거나 1번줄 끝보다 높은 음만 옥타브를 바꾼다
            assert got == want + (12 if want < BASS[-1] else -12) and not BASS[-1] <= want <= BASS[0] + max_fret
            octave += 1
    assert j["counts"].get("octave", 0) == octave


def test_open_string_goes_to_lower_string_when_possible():
    _, _, out = convert(bass_score([(80, 3, 2), (120, 3, 0), (160, 4, 3)]).pdf(), -2)
    assert read_tab(out) == [(3, 0), (4, 3), (4, 1)]


def test_dashed_line_above_tab_is_not_a_fifth_line():
    _, j, out = convert(bass_score(LINE, mute_line=True).pdf(), 2)
    assert j["counts"]["frets"] == len(LINE) and read_tab(out)[0] == (4, 2)


def test_key_from_signature_when_no_chords():
    up, j, _ = convert(bass_score(LINE, sig=1).pdf(), 2)
    assert up["key"] == "G" and j["key"] == dict(original="G", target="A")


def test_wrong_kind_points_to_right_one():
    bass, guitar, keys = (upload(p).json()["reasons"] for p in (bass_score(LINE).pdf(), make_tab_pdf(E5 + RIFF), full_score().pdf()))
    assert bass["bass"] is None and "‘베이스 타브’" in bass["tab"] and "‘베이스 타브’" in bass["keys"]
    assert guitar["tab"] is None and "‘기타 타브’" in guitar["bass"]
    assert keys["keys"] is None and "‘건반 오선지’" in keys["bass"]


def test_bass_limits():
    up = upload(bass_score(LINE).pdf()).json()
    go = lambda **kw: client.post("/api/transpose", json=dict(dict(upload_id=up["upload_id"], semitones=2, kind="bass"), **kw)).status_code
    assert go(capo=True) == 422 and go(max_fret=23) == 422 and go(kind="tab") == 422 and go(max_fret=21) == 200


def test_parenthesised_number_moves_as_one_piece():
    _, _, out = convert(bass_score([(80, 4, 2), (120, 4, "(0)"), (160, 4, 2)]).pdf(), -2)
    new = read_tab(out)
    string, fret = new[1]
    assert new[0] == new[2] == (4, 0) and string != 4 and BASS[string - 1] + fret == BASS[3] - 2 + 12
    page = fitz.open("pdf", out)[0]
    ys = find_tabs(find_staves(page))[0][0]
    seen = [("".join(chr(c[0]) for c in sp["chars"]), sp["chars"][0][2][1]) for sp in page.get_texttrace()]
    assert any(t == f"({fret})" and abs(y - 2.2 - ys[string - 1]) < 0.5 for t, y in seen)
    _, _, out = convert(bass_score([(80, 4, "(12)")]).pdf(), -2)
    assert "(10)" in fitz.open("pdf", out)[0].get_text()


def test_line_is_whole_where_a_number_left():
    """숫자가 다른 줄로 가면 원래 자리의 줄을 틈 없이 잇는다."""
    s = bass_score([(80, 4, 0), (160, 4, 5)])
    y = s.tab[3]
    s.out.remove(f"0.5 w 40.00 {y:.2f} m 560.00 {y:.2f} l S")
    for x0, x1 in ((40, 80), (85, 160), (165, 560)):
        s.line(x0, y, x1, y, .5)
    _, _, out = convert(s.pdf(), -1)
    assert read_tab(out)[0][0] != 4
    page = fitz.open("pdf", out)[0]
    row = find_tabs(find_staves(page))[0][0][3]
    pix = page.get_pixmap(dpi=432, colorspace=fitz.csGRAY, clip=fitz.Rect(70, row - 1, 95, row + 1))
    assert all(min(pix.samples[r * pix.stride + c] for r in range(pix.height)) < 128 for c in range(pix.width))


def test_tight_eleven_is_one_number():
    """글꼴에 따라 '11'은 두 1이 겹칠 만큼 바짝 붙는다. 1+1로 읽으면 44 같은 숫자가 나온다."""
    pdf = bass_score([(80, 3, 2), (120, 1, 11), (160, 2, 11)]).pdf()
    doc = fitz.open("pdf", pdf)
    x = doc[0].get_contents()[0]
    body = doc.xref_stream(x).replace(b"(11) Tj", b"[(1) 110 (1)] TJ")
    doc.update_stream(x, body)
    _, j, out = convert(doc.tobytes(), 3)
    assert j["counts"]["frets"] == 3 and read_tab(out) == [(3, 5), (1, 14), (2, 14)]


def test_lines_broken_around_numbers():
    """Guitar Pro는 숫자 자리마다 타브 줄을 끊어 그린다. 줄 끝에 숫자가 있어도 보표로 알아봐야 한다."""
    tab = [(100, 4, 3), (300, 3, 5), (536, 2, 7)]
    s = bass_score(tab)
    for i, y in enumerate(s.tab):
        whole = f"0.5 w 40.00 {y:.2f} m 560.00 {y:.2f} l S"
        assert whole in s.out
        s.out.remove(whole)
        x0 = 40
        for x, string, _ in tab:
            if string == i + 1:
                s.line(x0, y, x, y, .5)
                x0 = x + 6
        s.line(x0, y, 560, y, .5)
    _, j, out = convert(s.pdf(), 2)
    assert j["counts"]["frets"] == 3 and read_tab(out) == [(4, 5), (3, 7), (2, 9)]


def test_crowded_numbers_leave_only_scraps_of_line():
    """같은 줄에 숫자가 빽빽하면 타브 줄이 짧은 토막만 남는다(Guitar Pro). 그래도 네 줄로 알아보고, 두 자리가 돼도 겹치지 않게 쓴다."""
    xs = [60 + 7.3 * i for i in range(67)]
    s = bass_score([(x, 4, 9) for x in xs])
    y = s.tab[3]
    s.out.remove(f"0.5 w 40.00 {y:.2f} m 560.00 {y:.2f} l S")
    s.line(40, y, xs[0], y, .5)
    for x in xs[:-1]:
        s.line(x + 5, y, x + 7.3, y, .5)
    s.line(xs[-1] + 5, y, 560, y, .5)
    _, j, out = convert(s.pdf(), 2)
    assert j["counts"]["frets"] == len(xs)
    page = fitz.open("pdf", out)[0]
    new = sorted((sp["chars"][0][3][0], sp["chars"][-1][3][2]) for sp in page.get_texttrace()
                 if "".join(chr(c[0]) for c in sp["chars"]) == "11")
    assert len(new) == len(xs) and all(a[1] < b[0] for a, b in zip(new, new[1:]))


def test_ledger_lines_are_not_staff_lines():
    """오선 위아래 덧줄이 여럿 늘어서도 보표 줄로 세지 않는다."""
    pdf = bass_score([(x, 1, 19) for x in range(60, 540, 15)]).pdf()
    assert sorted(len(s[0]) for s in find_staves(fitz.open("pdf", pdf)[0]) if s[2] - s[1] > 100) == [4, 5]


GP = glob.glob(os.path.join(os.path.dirname(__file__), "..", "..", "samples", "*베이스.pdf"))


@pytest.mark.skipif(not GP, reason="저작권 샘플은 저장소에 없음")
def test_real_guitar_pro_score():
    with open(GP[0], "rb") as f:
        up, j, _ = convert(f.read(), 3)
    assert up["key"] == "D" and j["key"]["target"] == "F"
    assert j["notation"] == dict(status="done", notes=655, warnings=0) and j["counts"]["frets"] == up["frets"]
