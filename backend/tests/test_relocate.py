"""재배치 엔진 단위 테스트 (WORK_PLAN Phase 2 필수 케이스).  실행: cd backend && python -m pytest -q"""
import fitz
import pytest

from app.engine import transpose_notation
from app.engine.relocate import DROP_D, STANDARD, pitch, relocate_staff
from app.engine.transpose import staff_tunings
from piano import bass_score

E6, A5, D4, G3, B2, E1 = 6, 5, 4, 3, 2, 1


def frets(beat):
    return sorted((s, f) for s, f, _ in beat)


def test_simple_shift_up():
    # 14프렛 +1 → 15프렛 (같은 줄)
    assert relocate_staff([[(B2, 14)]], 1) == [[(B2, 15, "shift")]]


def test_open_string_up_stays_on_string():
    # 키 업일 때 0은 같은 줄 2프렛이면 충분
    assert relocate_staff([[(D4, 0)]], 2) == [[(D4, 2, "shift")]]


def test_open_string_down_moves_to_other_string():
    # 4번줄 0(D3) -2 → C3: 5번줄 3프렛 (6번줄 8프렛보다 주변 손 위치에 가까움)
    beats = [[(G3, 2)], [(D4, 0)], [(B2, 3)]]
    out = relocate_staff(beats, -2)
    assert out[0] == [(G3, 0, "shift")]
    assert out[1] == [(A5, 3, "relocated")]
    assert out[2] == [(B2, 1, "shift")]


def test_relocation_keeps_pitch():
    beats = [[(D4, 0)], [(G3, 0)], [(E1, 0)]]
    out = relocate_staff(beats, -2)
    for orig, new in zip(beats, out):
        (s, f), (ns, nf, _) = orig[0], new[0]
        assert pitch(ns, nf) == pitch(s, f) - 2


def test_context_high_position():
    # 손이 높은 포지션(7~9프렛)에 있으면 개방현 대체도 그 근처로 간다
    beats = [[(G3, 9)], [(G3, 0)], [(B2, 10)]]
    out = relocate_staff(beats, -2)
    s, f, why = out[1][0]
    assert pitch(s, f) == pitch(G3, 0) - 2
    assert why == "relocated" and 3 <= f <= 10


def test_power_chord_e5_down_two_becomes_octave_up_d5():
    # 개방 E5 (6번줄 0, 5번줄 2, 4번줄 2) -2 → D2는 칠 수 없음 → 한 옥타브 위 D5
    e5 = [(E6, 0), (A5, 2), (D4, 2)]
    out = relocate_staff([e5], -2)[0]
    assert all(why == "octave" for *_, why in out)
    assert sorted(pitch(s, f) for s, f, _ in out) == sorted(pitch(s, f) - 2 + 12 for s, f in e5)


def test_power_chord_octave_follows_context():
    # 앞뒤 파워코드가 5프렛 근처면 → 같은 모양의 D5 x-5-7-7
    a5 = [(E6, 5), (A5, 7), (D4, 7)]   # A5 → -2 → G5 (3-5-5)
    e5 = [(E6, 0), (A5, 2), (D4, 2)]
    out = relocate_staff([a5, e5, a5], -2)
    assert frets(out[1]) == [(G3, 7), (D4, 7), (A5, 5)]


def test_chord_strings_unique_and_playable():
    # 개방 G 코드 (3-2-0-0-0-3) -1 → 6음 그대로는 불가 → 옥타브 겹친 음을 빼고 칠 수 있게
    g = [(E6, 3), (A5, 2), (D4, 0), (G3, 0), (B2, 0), (E1, 3)]
    out = relocate_staff([g], -1)[0]
    kept = [(s, f) for s, f, why in out if why not in ("dropped", "filled")]
    assert len({s for s, _ in kept}) == len(kept)
    fretted = [f for _, f in kept if f > 0]
    assert max(fretted) - min(fretted) <= 4
    target = [pitch(s, f) - 1 for s, f in g]
    assert all(pitch(s, f) in target for s, f in kept)          # 없는 음을 만들지 않음
    assert {pitch(s, f) % 12 for s, f in kept} == {p % 12 for p in target}  # 구성음(Gb, Bb, Db) 유지
    assert min(pitch(s, f) for s, f in kept) == min(target)      # 베이스 유지


def test_failed_keeps_original_value():
    # 어떤 방법으로도 안 되면 틀린 음을 쓰지 않고 원래 값 그대로
    # 줄 1개·최대 1프렛인 가상 악기: -2도, 옥타브 위(+10프렛)도 불가능
    out = relocate_staff([[(1, 0)]], -2, tuning=(40,), max_fret=1)
    assert out == [[(1, 0, "failed")]]


def test_above_max_fret_moves_down():
    # 22프렛 기타에서 1번줄 21 +3 → 24 불가 → 더 높은 줄이 없으므로 옥타브 아래
    out = relocate_staff([[(E1, 21)]], 3, max_fret=22)
    s, f, why = out[0][0]
    assert why == "octave" and pitch(s, f) == pitch(E1, 21) + 3 - 12


def test_above_max_fret_other_string():
    # 2번줄 21 +3 → 24 불가 → 1번줄 19로 같은 음
    out = relocate_staff([[(B2, 21)]], 3, max_fret=22)
    assert out[0] == [(E1, 19, "relocated")]


def test_unchanged_notes_in_relocated_chord_marked_shift():
    # 비트 일부만 옮겨지면 제자리 음은 'shift'
    out = relocate_staff([[(D4, 0), (G3, 2)]], -2)
    reasons = {(s, f): why for s, f, why in out[0]}
    assert reasons.get((G3, 0)) == "shift"


def test_power_chord_no_skipped_string():
    # E5 두 음(6번줄 0, 5번줄 2) -2 → 옥타브 위 D5: 가운데 줄을 건너뛰지 않는다 (x-5-x-2 금지)
    out = relocate_staff([[(E6, 0), (A5, 2)]], -2)[0]
    strings = sorted(s for s, _, _ in out)
    assert strings[1] - strings[0] == 1


def test_repeated_chord_gets_same_voicing():
    # 같은 코드가 반복되면 문맥이 조금 달라도 같은 운지
    c = [(B2, 2), (G3, 2), (D4, 2), (A5, 0)]
    beats = [[(E1, 9)], c, [(E1, 1)], c]
    out = relocate_staff(beats, -2)
    assert frets(out[1]) == frets(out[3])


# ---------------------------------------------------------------- 하모닉스
from app.engine.relocate import transpose_harmonic, HARM_NODES, STANDARD


def harm_pitch(s, f):
    return STANDARD[s - 1] + HARM_NODES[f]


def test_harmonic_moves_to_other_string_12th():
    # 2번줄 7프렛 하모닉스(F#5) -2 → E5 = 1번줄 12프렛 하모닉스
    assert transpose_harmonic(B2, 7, -2) == (E1, 12, "harmonic")
    # 4번줄 7프렛 하모닉스(A4) -2 → G4 = 3번줄 12프렛 하모닉스
    assert transpose_harmonic(D4, 7, -2) == (G3, 12, "harmonic")


def test_harmonic_12th_up_fourth():
    # 6번줄 12프렛(E3) +5 → A3 = 5번줄 12프렛
    assert transpose_harmonic(E6, 12, 5) == (A5, 12, "harmonic")


def test_harmonic_without_natural_position_becomes_plain_note():
    # 1번줄 7프렛 하모닉스(B5) -2 → A5: 내추럴 하모닉스 자리 없음 → 같은 음 일반음
    s, f, why = transpose_harmonic(E1, 7, -2)
    assert why == "harm_plain" and STANDARD[s - 1] + f == harm_pitch(E1, 7) - 2


def test_harmonic_pitch_always_correct():
    for s in range(1, 7):
        for node in (12, 7, 5):
            for n in range(-6, 7):
                ns, nf, why = transpose_harmonic(s, node, n)
                target = harm_pitch(s, node) + n
                if why == "failed":  # 기타 최고음(1번줄 22프렛)보다 높아서 칠 방법이 없을 때만
                    assert target > STANDARD[0] + 22 and (ns, nf) == (s, node)
                    continue
                got = harm_pitch(ns, nf) if why == "harmonic" else STANDARD[ns - 1] + nf
                assert got == target


def test_unknown_harmonic_node_kept():
    assert transpose_harmonic(G3, 3, -2) == (G3, 3, "failed")


def test_dropped_note_does_not_break_next_beat():
    # 음을 뺀 비트(프렛 None) 다음에도 계속 처리된다
    g = [(E6, 3), (A5, 2), (D4, 0), (G3, 0), (B2, 0), (E1, 3)]
    out = relocate_staff([g, [(D4, 0)]], -1)
    assert any(why in ("dropped", "filled") for *_, why in out[0])
    assert out[1][0][2] in ("relocated", "shift")


def test_dropped_note_fills_gap_with_chord_tone():
    # 개방 G (3-0-0-0-2-3, 1번줄→6번줄 순) -2 → 빈 줄 없이 F 바레 모양 1-1-2-3-3-1
    g = [(E1, 3), (B2, 0), (G3, 0), (D4, 0), (A5, 2), (E6, 3)]
    out = relocate_staff([g], -2)[0]
    used = sorted(s for s, f, _ in out if f is not None)
    assert used == list(range(used[0], used[-1] + 1))            # 빈 줄 없음
    f_major = {5, 9, 0}                                           # F, A, C
    assert all(pitch(s, f) % 12 in f_major for s, f, _ in out if f is not None)
    assert sorted((s, f) for s, f, _ in out) == [(E1, 1), (B2, 1), (G3, 2), (D4, 3), (A5, 3), (E6, 1)]


def sounds(beat, tuning):
    return sorted(tuning[s - 1] + f for s, f, *_ in beat if f is not None)


def test_wide_chord_with_too_low_bass_moves_only_the_bass():
    """드롭 D의 0-9-11-11-10-9를 2키 내리면 맨 아래 음만 기타에 없다 → 그 음만 한 옥타브 올리고 나머지는 그대로."""
    chord = [(1, 9), (2, 10), (3, 11), (4, 11), (5, 9), (6, 0)]
    out = relocate_staff([chord], -2, DROP_D)[0]
    assert {s: f for s, f, _ in out} == {1: 7, 2: 8, 3: 9, 4: 9, 5: 7, 6: 10}


def test_chord_that_needs_both_octave_and_dropping_a_double():
    chord = [(1, 0), (2, 3), (3, 4), (4, 4), (5, 2)]
    out = relocate_staff([chord], -6)[0]
    assert all(why != "failed" for *_, why in out)
    assert {p % 12 for p in sounds(out, STANDARD)} == {(STANDARD[s - 1] + f - 6) % 12 for s, f in chord}


def test_power_chord_in_drop_d_keeps_its_notes():
    for n in range(-6, 7):
        out = relocate_staff([[(6, 0), (5, 0), (4, 0)]], n, DROP_D)[0]
        assert all(why != "failed" for *_, why in out)
        assert {p % 12 for p in sounds(out, DROP_D)} == {(38 + n) % 12, (45 + n) % 12}


def drop_d_score(tuning):
    beats = [(80, [(6, 0), (5, 0), (4, 0)]), (120, [(6, 5), (5, 5), (4, 7)]), (160, [(6, 2)]), (200, [(5, 0)]), (240, [(4, 0)]), (280, [(6, 3)])]
    return bass_score([(x, s, f) for x, b in beats for s, f in b], tuning=tuning), [b for _, b in beats]


@pytest.mark.parametrize("tuning", [STANDARD, DROP_D])
def test_tuning_is_read_from_the_staff_above(tuning, tmp_path):
    score, beats = drop_d_score(tuning)
    src = tmp_path / "a.pdf"
    src.write_bytes(score.pdf())
    assert staff_tunings(fitz.open(src)) == ({(0, 0): DROP_D} if tuning is DROP_D else {})
    for n in range(-6, 7):  # 오선보를 먼저 옮긴 뒤에도 원본에서 본 튜닝을 쓴다
        r = transpose_notation(str(src), str(tmp_path / "m.pdf"), n) if n else None
        assert r is None or r["tunings"] == staff_tunings(fitz.open(src))


def test_drop_d_label_is_used_when_there_is_no_staff():
    for label, want in (("<Drop D Tuning>", True), ("Standard tuning", False), ("Drop Dead", False)):
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((60, 60), label)
        for i in range(6):
            page.draw_line((40, 150 + 6.4 * i), (560, 150 + 6.4 * i))
        assert bool(staff_tunings(doc)) == want
