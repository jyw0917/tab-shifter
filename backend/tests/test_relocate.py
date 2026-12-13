"""재배치 엔진 단위 테스트 (WORK_PLAN Phase 2 필수 케이스).  실행: cd backend && python -m pytest -q"""
from app.engine.relocate import pitch, relocate_staff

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
