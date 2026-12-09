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
    ("retry-5-errors", 9, 1_246, None, "passed"),
    ("review-8-rounds", 17, 6_719, None, "passed"),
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


def test_good_cases_are_not_stopped_and_not_even_warned():
    for case in s.CASES:
        if case.kind == "good":
            r = s.run_case(case, guarded=True)
            assert (r.completed, r.flags) == (True, 0), case.name


def test_report_shows_the_remaining_mistakes_and_the_counts():
    text = s.report()
    assert "MISSED (false negative)" in text
    assert "caught late by backstop" in text
    assert "Loop cases caught by a loop layer: 3/5. Good cases wrongly stopped: 0/4." in text


def test_probe_endless_retries_is_stopped_by_the_retries_layer():
    r = s.run(s.endless_retries, guarded=True, case="probe")
    assert (r.steps, r.stopped_by) == (12, "LOOP_RETRIES")


def test_probe_endless_review_is_only_stopped_by_the_handoff_cap():
    r = s.run(s.endless_review, guarded=True, case="probe")
    assert (r.steps, r.tokens, r.stopped_by) == (62, 37_138, "LOOP_HANDOFFS")
