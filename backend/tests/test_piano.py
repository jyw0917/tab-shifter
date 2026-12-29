"""건반용(큰보표) 변환: 음마다 정확히 n반음 움직였는지, 저장된 PDF를 다시 읽어 대조한다."""
import fitz
import pytest

from app.engine import notation as N
from test_api import client, make_tab_pdf, upload, E5
from piano import BOTTOM, G, Score, full_score, midi


def convert(score, n, tmp_path):
    src, dst = tmp_path / "a.pdf", tmp_path / "b.pdf"
    src.write_bytes(score.pdf())
    doc, state = fitz.open(str(src)), {}
    stat, heads = N.convert_page(doc[0], n, state, True)
    assert N.transpose_notation(str(src), str(dst), n, True)["notes"] == len(heads)
    return stat, heads, fitz.open(str(dst))


def read_result(score, heads, out):
    """저장된 PDF의 음표 위치 + 새 조표·임시표로 읽은 음높이."""
    _, glyphs, _ = N.parse(out[0])
    shown = [g for g in glyphs if g["ch"] in "œw" and g["music"]]
    assert len(shown) == len(heads)
    got, mem = [], {}
    bars = [195, 290, 410]
    for h, g in sorted(zip(heads, shown), key=lambda q: (q[0]["x"], "acc" not in q[0])):
        st = h["st"]
        clef = ([c["ch"] for c in st["clefs"] if c["x"] < h["x"]])[-1]
        pos = (g["y"] - st["bot"]) / (G / 2)
        assert abs(pos - round(pos)) < .05
        d = round(pos) + BOTTOM[clef]
        key = (id(st), sum(b < h["x"] for b in bars), d)
        if "acc" in h:
            mem[key] = h["acc"][1]
        got.append((round(h["x"], 1), midi(d, mem.get(key, N.sig_alter(h["sig"]["new"], d)))))
    return sorted(got)


@pytest.mark.parametrize("sig", [-5, -3, -1, 1, 2, 4, 6])
@pytest.mark.parametrize("n", [n for n in range(-6, 7) if n])
def test_every_piano_note_moves_by_n(sig, n, tmp_path):
    s = full_score(sig)
    stat, heads, out = convert(s, n, tmp_path)
    assert len(heads) == len(s.notes) and not stat["unassigned_head"] and not stat["lone_acc"]
    assert read_result(s, heads, out) == sorted((x, m + n) for x, m in s.notes)
    assert stat["key_change"] == (2 if sig not in (-3, 3) else 0)


def request(pdf, **kw):
    up = upload(pdf, "piano.pdf").json()
    return up, client.post("/api/transpose", json=dict(dict(upload_id=up["upload_id"], semitones=3, kind="keys"), **kw))


def test_piano_end_to_end():
    up, r = request(full_score(2).pdf())
    assert up["supported"] == dict(tab=False, bass=False, keys=True) and up["reasons"]["keys"] is None and up["note_staves"] == 2
    assert "건반 오선지" in up["reasons"]["tab"]
    j = r.json()
    assert r.status_code == 200, j
    assert j["kind"] == "keys" and j["chords"] == {"D": "F", "Bm7": "Dm7"}
    assert j["notation"] == dict(status="done", notes=24, warnings=0, missed=0, sig=[2, -1], chords_lost=0)
    out = fitz.open("pdf", client.get(f"/api/jobs/{j['job_id']}/download").content)
    assert "A Song for Emma" in out[0].get_text()


def test_piano_without_chords():
    s = Score(0)
    s.note(0, 120, 32)
    s.note(1, 120, 20)
    j = request(s.pdf())[1].json()
    assert j["notation"]["notes"] == 2 and j["notation"]["sig"] == [0, -3] and j["key"] == dict(original="C", target="Eb")


def test_kind_must_match_score():
    pdf = full_score(2).pdf()
    assert request(pdf, kind="tab")[1].status_code == 422
    assert request(make_tab_pdf(E5))[1].status_code == 422
    assert request(pdf, capo=True)[1].status_code == 422
    assert request(pdf, kind="drum")[1].status_code == 422


def test_unreadable_clef_is_refused_not_guessed():
    s = Score(1, clefs="&?")
    s.out = [o for o in s.out if "<3f>" not in o]  # 왼손 음자리표가 안 읽히는 악보
    s.note(0, 120, 32)
    s.note(1, 120, 20)
    r = request(s.pdf())[1]
    assert r.status_code == 422 and "Finale" in r.json()["detail"]


@pytest.mark.parametrize("sig,key,up1", [(-5, "Db", "D"), (0, "C", "Db"), (1, "G", "Ab"), (4, "E", "F")])
def test_key_comes_from_signature_not_first_chord(sig, key, up1):
    s = Score(sig)
    s.note(0, 120, 32)
    s.text(120, 235, "Bb")
    up = upload(s.pdf()).json()
    assert up["key"] == key and up["targets"]["1"] == up1


def test_minor_key_when_last_chord_is_relative_minor():
    s = Score(1)
    s.note(0, 120, 32)
    s.text(120, 235, "C")
    s.text(300, 235, "Em7")
    up = upload(s.pdf()).json()
    assert up["key"] == "Em" and up["targets"]["-2"] == "Dm"


@pytest.mark.parametrize("gap", [0, 1.4, 1.6, 2])
def test_chord_suffix_after_narrow_gap(gap):
    s = Score(1)
    s.note(0, 120, 32)
    s.text(120, 235, "D")
    s.text(120 + 6.5 + gap, 235, "sus4")
    up, r = request(s.pdf(), semitones=2)
    assert r.json()["chords"] == {"Dsus4": "Esus4"}
