"""Рушій балів: таблиця прикладів частини 1 (М-13), відзнаки, рівень, база."""

import pytest

from raund import scoring as S


@pytest.mark.parametrize("base,level,expect", [
    (1, 2, 20), (0, 2, 30), (2, 3, 30), (3, 3, 30), (2, 2, 10), (0, 0, 10), (2, 1, 0), (3, 2, 0), (1, None, None),
    (0, 1, 20), (1, 3, 30), (0, 3, 30), (1, 1, 10), (1, 0, 0),
])
def test_pts_table(base, level, expect):
    assert S.pts(base, level) == expect


def test_pts_note_every_branch():
    assert "у середнє не входить" in S.pts_note(1, None)
    assert "завжди 30" in S.pts_note(1, 3)
    assert "нижче бази" in S.pts_note(2, 1)
    assert "той самий" in S.pts_note(2, 2)
    assert "на рівень вище" in S.pts_note(1, 2)
    assert "на 2 рівні вище" in S.pts_note(0, 2)


def test_team_example_from_card():
    score = S.team_score([S.pts(3, 3), S.pts(2, 2), S.pts(1, 1)])      # (30 + 10 + 10) / 3
    assert round(score, 1) == 16.7
    assert S.honor(score, 3) == 1
    assert S.team_score([None, None]) is None
    assert S.team_score([10, None, 30]) == 20


def test_honor_rules():
    assert S.honor(30, 1) is None          # менше двох — не показується (М-14)
    assert S.honor(None, 3) is None
    assert S.honor(25, 2) == 2 and S.honor(24.9, 2) == 1 and S.honor(15, 2) == 1 and S.honor(14.9, 2) == 0
    assert S.honor(20, 2, lo=10, hi=20) == 2


def test_level_highest_fully_done():
    # М-11: рівень 1 не виконано, рівень 2 виконано → 2 (питання 1, типове значення)
    assert S.level_from_parts({1: [0, 1], 2: [1, 1], 3: [0]}) == (2, [])
    # «сходинки»: рівень 2 не зараховується без рівня 1
    assert S.level_from_parts({1: [0, 1], 2: [1, 1], 3: [0]}, staircase=True) == (0, [])
    assert S.level_from_parts({1: [1], 2: [1], 3: [1]}, staircase=True) == (3, [])
    assert S.level_from_parts({1: [], 2: [], 3: []}) == (0, [])


def test_level_waiting_for_teacher():
    # «2, рівень 3 чекає»
    assert S.level_from_parts({1: [1], 2: [1, 1], 3: [1, None]}) == (2, [3])
    assert S.level_from_parts({1: [1], 2: [1], 3: [0, None]}) == (2, [])
    assert S.level_from_parts({1: [None], 2: [1], 3: [0]}, staircase=True) == (0, [1, 2])
    assert S.level_from_parts({1: [0], 2: [None], 3: [0]}, staircase=True) == (0, [])


def test_lowest_unmet():
    assert S.lowest_unmet({1: [(1, "L1.a")], 2: [(0, "L2.b"), (0, "L2.b"), (1, "L2.t")], 3: [(0, "L3.a")]}) == (2, ["L2.b"])
    assert S.lowest_unmet({1: [(1, "a")], 2: [(None, "b")]}) == (None, [])


def test_resolve_base_all_branches():
    assert S.resolve_base(last=(2, "урок 10.11")) == (2, "урок 10.11: 2")
    b, note = S.resolve_base(last=(1, "урок 10.11"), retake=(2, "12.11"))
    assert b == 2 and "кращий 2" in note
    assert S.resolve_base(last=(2, "урок"), retake=(1, "12.11"))[0] == 2
    b, note = S.resolve_base(entry=(1, "вхідна"), prev_topic=(2, "попередня тема"))
    assert b == 2 and "більший 2" in note
    assert S.resolve_base(entry=(0, "вхідна")) == (0, "вхідна: 0")
    assert S.resolve_base(default=1)[0] == 1
    assert S.resolve_base(default=0)[0] == 0
