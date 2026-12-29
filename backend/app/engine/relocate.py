"""타브 재배치 엔진 (PDF와 무관한 순수 로직).

입력: 한 보표(타브 한 줄)의 비트 목록. 비트 = 같은 시점에 치는 음 [(줄, 프렛), ...]
출력: 비트별 [(새 줄, 새 프렛, 이유), ...]   이유: shift | relocated | octave | dropped | filled | failed

규칙 (PRD F-TR-1, 3, 4)
1. 기본: 같은 줄에서 프렛 + n
2. 결과가 0 미만이거나 최대 프렛 초과인 음이 있는 비트는 비트 전체를 다시 배치한다.
   - 같은 음높이를 낼 수 있는 (줄, 프렛) 후보를 모두 만든다.
   - 한 줄에 한 음, 프렛 폭 ≤ 4 제약 아래에서 비용이 가장 낮은 조합을 고른다.
   - 비용 = 손 위치(앞뒤 비트의 프렛)와의 거리 + 원래 줄에서 벗어난 정도 + 직전 음과의 줄 거리 + 스트레치
            + 코드 안에서 건너뛴 줄
3. 칠 수 있는 조합이 없으면 비트 전체를 한 옥타브 올리거나(너무 낮을 때) 내린다(너무 높을 때).
4. 그래도 없으면(예: 개방 G코드 -1) 옥타브가 겹치는 음을 빼서 칠 수 있는 조합을 찾는다 → 뺀 음은 'dropped'(프렛 None).
   빼고 나서 코드 중간에 빈 줄이 생기면 그 줄에 코드 구성음을 넣는다 → 'filled'.
5. 기타로 낼 수 없는 음(최저음보다 낮거나 최고음보다 높음)이 섞인 코드는 그 음만 한 옥타브 옮겨 다시 찾는다.
6. 그래도 없으면 코드 전체를 한 옥타브 옮긴 뒤 4처럼 겹치는 음을 뺀다.
7. 그래도 없으면 원래 값 그대로 두고 'failed' (틀린 음을 조용히 쓰지 않는다).
"""
from itertools import combinations, product

STANDARD = (64, 59, 55, 50, 45, 40)  # 1번줄(e) ~ 6번줄(E)의 개방현 MIDI 음높이

DROP_D = STANDARD[:5] + (38,)  # 6번줄만 한 음 내린 튜닝
BASS = (43, 38, 33, 28)  # 4현 베이스 1번줄(G) ~ 4번줄(E)
TUNINGS = {6: STANDARD, 4: BASS}  # 타브 줄 수 → 튜닝

# 비용 가중치 (Phase 6 기타리스트 검수 때 조정)
W_HAND = 1.0       # 손 위치와 프렛 거리
W_OPEN = 1.0       # 개방현 사용 비용 (손 위치와 무관하게 치기 쉬움)
W_MOVE = 1.5       # 원래 줄에서 줄 하나 옮길 때마다
W_STRING = 0.4     # 직전 음과의 줄 거리 (단음 리프의 흐름)
W_STRETCH = 4.0    # 프렛 폭 3 초과 1칸마다
W_GAP = 3.0        # 코드 안에서 건너뛴 줄 1개마다 (스트로크할 때 뮤트하기 어려움)
MAX_SPAN = 4       # 한 비트 안 프렛 폭 한계 (개방현 제외)


def pitch(string, fret, tuning=STANDARD):
    return tuning[string - 1] + fret


def candidates(p, tuning=STANDARD, max_fret=22):
    """음높이 p를 낼 수 있는 (줄, 프렛) 목록."""
    out = []
    for s in range(1, len(tuning) + 1):
        f = p - tuning[s - 1]
        if 0 <= f <= max_fret:
            out.append((s, f))
    return out


def hand_position(decided, upcoming, max_fret=22):
    """앞(이미 결정된 결과)과 뒤(단순 이동 결과)의 프렛으로 손 위치를 추정한다.
    가까운 비트일수록 가중치를 크게 준 가중 중앙값을 쓴다. 개방현과 범위 밖 값은 뺀다."""
    pts = []
    for dist, beat in enumerate(reversed(decided), start=1):
        for _, f, *_ in beat:
            if f is not None and 0 < f <= max_fret:  # 뺀 음(None) 제외
                pts.append((f, 1.0 / dist))
    for dist, beat in enumerate(upcoming, start=1):
        for _, f in beat:
            if 0 < f <= max_fret:
                pts.append((f, 0.8 / dist))
    if not pts:
        return None
    pts.sort()
    half = sum(w for _, w in pts) / 2
    acc = 0.0
    for f, w in pts:
        acc += w
        if acc >= half:
            return f
    return pts[-1][0]


def best_assignment(pitches, orig_strings, hand, prev_string, tuning=STANDARD, max_fret=22):
    """각 음높이에 (줄, 프렛)을 정해서 비용이 가장 낮은 조합을 고른다. 없으면 None."""
    options = [candidates(p, tuning, max_fret) for p in pitches]
    if any(not o for o in options):
        return None
    best, best_cost = None, None
    for combo in product(*options):
        strings = [s for s, _ in combo]
        if len(set(strings)) != len(strings):
            continue
        fretted = [f for _, f in combo if f > 0]
        span = (max(fretted) - min(fretted)) if fretted else 0
        if span > MAX_SPAN:
            continue
        cost = 0.0
        for (s, f), os_ in zip(combo, orig_strings):
            if f == 0:
                cost += W_OPEN
            elif hand is None:
                cost += W_HAND * f * 0.5  # 문맥이 없으면 낮은 포지션 선호
            else:
                cost += W_HAND * abs(f - hand)
            cost += W_MOVE * abs(s - os_)
        if prev_string is not None and len(combo) == 1:
            cost += W_STRING * abs(combo[0][0] - prev_string)
        cost += W_STRETCH * max(0, span - 3)
        if len(strings) > 1:
            cost += W_GAP * (max(strings) - min(strings) + 1 - len(strings))
        key = (cost, strings)  # 비용이 같으면 결정적으로 고른다
        if best_cost is None or key < best_cost:
            best, best_cost = combo, key
    return list(best) if best else None


def drop_duplicates(pitches, orig_strings, hand, prev_string, tuning=STANDARD, max_fret=22):
    """옥타브가 겹치는 음(같은 음이름)을 적게 빼는 순서로 시도한다. 맨 아래 음(베이스)은 뺄 수 없다."""
    bass = pitches.index(min(pitches))
    dup = [i for i, p in enumerate(pitches)
           if i != bass and any(j != i and pitches[j] % 12 == p % 12 for j in range(len(pitches)))]
    for k in range(1, len(dup) + 1):
        for removed in combinations(dup, k):
            keep = [i for i in range(len(pitches)) if i not in removed]
            # 같은 음이름을 모두 빼버리면 코드 성격이 바뀌므로 금지
            if {pitches[i] % 12 for i in keep} != {p % 12 for p in pitches}:
                continue
            sol = best_assignment([pitches[i] for i in keep], [orig_strings[i] for i in keep],
                                  hand, prev_string, tuning, max_fret)
            if sol is not None:
                out, it = [], iter(sol)
                for i in range(len(pitches)):
                    if i in removed:
                        out.append((orig_strings[i], None, "dropped"))
                    else:
                        s, f = next(it)
                        out.append((s, f, "relocated"))
                return fill_gaps(out, {p % 12 for p in pitches}, tuning, max_fret)
    return None


def fill_gaps(out, pcs, tuning=STANDARD, max_fret=22):
    """뺀 음이 있고 코드 중간에 빈 줄이 생겼으면, 뺀 음 대신 그 줄에 코드 구성음을 넣는다.
    (G 3-0-0-0-2-3 을 -2 → 1-x-2-3-3-1 이 아니라 F 바레 1-1-2-3-3-1)"""
    out = list(out)
    for i, (s0, f0, why) in enumerate(out):
        if why != "dropped":
            continue
        used = {s for s, f, _ in out if f is not None}
        gaps = [g for g in range(min(used) + 1, max(used)) if g not in used]
        if not gaps:
            break
        fretted = [f for _, f, _ in out if f]
        lo, hi = (min(fretted), max(fretted)) if fretted else (0, 0)
        best = None
        for g in gaps:
            for f in range(0, max_fret + 1):
                if (tuning[g - 1] + f) % 12 not in pcs:
                    continue
                if f and max(hi, f) - min(lo, f) > MAX_SPAN:
                    continue
                cost = 0 if f == 0 else min(abs(f - lo), abs(f - hi))
                if best is None or (cost, g, f) < best:
                    best = (cost, g, f)
        if best:
            out[i] = (best[1], best[2], "filled")
    return out


def relocate_staff(beats, n, tuning=STANDARD, max_fret=22, window=8, relocate_open_up=False):
    """beats: [[(줄, 프렛), ...], ...] (시간 순서). 반환: [[(줄, 프렛, 이유), ...], ...] (입력과 같은 순서)"""
    simple = [[(s, f + n) for s, f in beat] for beat in beats]
    result = []
    memo = {}  # 같은 보표에서 같은 모양의 비트는 같은 운지로 (반복 코드가 들쭉날쭉하지 않게)
    for i, beat in enumerate(beats):
        key = tuple(sorted(beat))
        if len(beat) > 1 and key in memo:
            prev = dict(zip(memo[key][0], memo[key][1]))
            result.append([prev[(s, f)] for s, f in beat])
            continue
        shifted = simple[i]
        out_of_range = any(f < 0 or f > max_fret for _, f in shifted)
        had_open = any(f == 0 for _, f in beat)
        if not out_of_range and not (relocate_open_up and had_open and n > 0):
            result.append([(s, f, "shift") for s, f in shifted])
            continue

        hand = hand_position(result[max(0, i - window):], simple[i + 1:i + 1 + window], max_fret)
        prev_string = None
        if result and len(result[-1]) == 1:
            prev_string = result[-1][0][0]
        pitches = [pitch(s, f, tuning) + n for s, f in beat]
        orig_strings = [s for s, _ in beat]

        sol = best_assignment(pitches, orig_strings, hand, prev_string, tuning, max_fret)
        reason = "relocated"
        if sol is None:
            # 옥타브 대체: 가장 낮은 음이 최저 개방현보다 낮으면 위로, 아니면 아래로
            shift = 12 if min(pitches) < min(tuning) else -12
            sol = best_assignment([p + shift for p in pitches], orig_strings, hand, prev_string, tuning, max_fret)
            reason = "octave"
        if sol is None:
            lo, hi = min(tuning), max(tuning) + max_fret
            pitches = [p + 12 if p < lo else p - 12 if p > hi else p for p in pitches]
            sol = best_assignment(pitches, orig_strings, hand, prev_string, tuning, max_fret)
        if sol is None:
            out = drop_duplicates(pitches, orig_strings, hand, prev_string, tuning, max_fret)
            for shift in (12, -12):  # 옥타브를 옮기고 겹치는 음도 빼야 칠 수 있는 코드
                if out is None:
                    out = drop_duplicates([p + shift for p in pitches], orig_strings, hand, prev_string, tuning, max_fret)
                    out = out and [(s, f, "octave" if why == "relocated" else why) for s, f, why in out]
            if out is not None:
                result.append(out)
                memo[key] = (list(beat), out)
                continue
            result.append([(s, f, "failed") for s, f in beat])  # 원래 값 그대로
            continue
        # 원래 줄에 그대로 남은 음은 'shift'로 표시
        out = []
        for (s, f), (os_, of) in zip(sol, shifted):
            out.append((s, f, "shift" if (s == os_ and f == of) else reason))
        result.append(out)
        memo[key] = (list(beat), out)
    return result


# ---------------------------------------------------------------- 내추럴 하모닉스
# 하모닉스 프렛(노드) → 개방현보다 몇 반음 위 소리가 나는지
HARM_NODES = {12: 12, 7: 19, 19: 19, 5: 24, 24: 24, 4: 28, 9: 28, 16: 28}
HARM_PREF = [12, 7, 5, 19, 24, 4, 9, 16]  # 치기 쉬운 순서


def transpose_harmonic(string, fret, n, tuning=STANDARD, max_fret=22):
    """내추럴 하모닉스를 n반음 이동한다. 숫자만 바꿀 수 없어서(12→10은 하모닉스가 아님):
    1. 같은 소리를 내는 다른 하모닉스 자리(줄, 노드)를 찾는다 → 'harmonic'
    2. 없으면 같은 음높이의 일반음으로 바꾼다 → 'harm_plain' (경고 대상)
    3. 알 수 없는 노드면 원래 값 유지 → 'failed'
    """
    if n == 0:  # 카포: 하모닉스 자리도 카포를 따라 그대로 옮겨진다
        return (string, fret, "harmonic")
    if fret not in HARM_NODES:
        return (string, fret, "failed")
    target = tuning[string - 1] + HARM_NODES[fret] + n
    best = None
    for node in HARM_PREF:
        if node > max_fret:
            continue
        for s in range(1, len(tuning) + 1):
            if tuning[s - 1] + HARM_NODES[node] == target:
                cost = HARM_PREF.index(node) + 0.7 * abs(s - string) + (0 if node == fret else 0.5)
                if best is None or cost < best[0]:
                    best = (cost, s, node)
    if best:
        return (best[1], best[2], "harmonic")
    plain = candidates(target, tuning, max_fret)
    if plain:
        s, f = min(plain, key=lambda c: (abs(c[1] - fret) + 1.5 * abs(c[0] - string), c))
        return (s, f, "harm_plain")
    return (string, fret, "failed")
