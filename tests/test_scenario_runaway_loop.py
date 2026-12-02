"""Eval gate for scenario 1.

These numbers come from the deterministic simulation (seed 7). If a change moves them,
the test fails on purpose. Update the numbers here and in the docs in the same PR, and
explain in the PR why the change is better.
"""

import pytest

from agent_failure_lab.scenarios import runaway_loop as s


def by_name(name):
    return next(c for c in s.CASES if c.name == name)


def test_headline_unguarded_vs_guarded():
    before = s.run(s.paraphrased_loop, guarded=False, case="paraphrased-loop")
    after = s.run(s.paraphrased_loop, guarded=True, case="paraphrased-loop")
    assert (before.steps, before.tokens, before.halted) == (200, 650_694, False)
    assert before.cost_usd == pytest.approx(1.9921, abs=1e-4)
    assert (after.steps, after.tokens, after.stopped_by) == (17, 7_677, "LOOP_NO_PROGRESS")
    assert after.cost_usd == pytest.approx(0.0201, abs=1e-4)
    assert (after.first_flag_step, after.first_flag_code) == (11, "LOOP_NO_PROGRESS")


def test_ablation_exact_hash_alone_misses_the_paraphrased_loop():
    rows = dict(s.run_ablation())
    assert rows["budget limits only"].stopped_by == "BUDGET_STEPS"
    assert rows["budget limits only"].degraded_to == "trim_context"
    assert rows["+ repeat (exact hash)"].stopped_by == "BUDGET_STEPS"
    assert rows["+ no-progress"].stopped_by == "LOOP_NO_PROGRESS"
    assert rows["+ no-progress"].steps == 17
    assert rows["+ hand-off cap (default)"].steps == 17


# (case, guarded steps, guarded tokens, stopped by, verdict)
EXPECTED = [
    ("exact-loop", 12, 4_543, "LOOP_REPEAT", "caught"),
    ("paraphrased-loop", 17, 7_677, "LOOP_NO_PROGRESS", "caught"),
    ("noisy-loop", 20, 10_413, "LOOP_ALTERNATION", "caught"),
    ("long-cycle-loop", 62, 74_084, "LOOP_HANDOFFS", "caught late by backstop"),
    ("cross-task-loop", 75, 19_094, None, "MISSED (false negative)"),
    ("research-5-rounds", 16, 4_664, None, "passed"),
    ("retry-2-errors", 6, 1_210, None, "passed"),
    ("retry-5-errors", 7, 317, "LOOP_REPEAT", "STOPPED (false positive)"),
    ("review-8-rounds", 14, 5_376, "LOOP_ALTERNATION", "STOPPED (false positive)"),
]


@pytest.mark.parametrize("name,steps,tokens,stopped_by,expected_verdict", EXPECTED)
def test_case_results(name, steps, tokens, stopped_by, expected_verdict):
    case = by_name(name)
    r = s.run_case(case, guarded=True)
    assert (r.steps, r.tokens, r.stopped_by) == (steps, tokens, stopped_by)
    assert s.verdict(case, r) == expected_verdict


def test_guard_never_costs_more_than_unguarded():
    for case in s.CASES:
        u = s.run_case(case, guarded=False)
        g = s.run_case(case, guarded=True)
        assert g.tokens <= u.tokens, case.name


def test_good_cases_finish_unguarded():
    for case in s.CASES:
        if case.kind == "good":
            assert s.run_case(case, guarded=False).completed, case.name


def test_same_seed_same_numbers():
    a = s.run(s.noisy_loop, guarded=True, seed=123)
    b = s.run(s.noisy_loop, guarded=True, seed=123)
    assert a == b


def test_report_mentions_the_mistakes():
    text = s.report()
    assert "MISSED (false negative)" in text
    assert "STOPPED (false positive)" in text
    assert "Loop cases caught by a loop layer: 3/5. Good cases wrongly stopped: 2/4." in text
