import pytest

from agent_failure_lab.budget import (
    ALTERNATION,
    NO_PROGRESS,
    REPEAT,
    Action,
    Budget,
    BudgetGuard,
    Code,
    Ladder,
    LoopDetected,
    LoopDetector,
    LoopPolicy,
)
from agent_failure_lab.budget.loops import fingerprint, normalize


def only(layer, **kw):
    return LoopPolicy(layers=frozenset({layer}), **kw)


def test_normalize_ignores_case_spacing_punctuation_and_key_order():
    assert normalize("  Refund   POLICY?") == "refund policy"
    assert fingerprint("w", "a", {"q": "Refund policy", "k": 1}) == fingerprint(
        "w", "a", {"k": 1, "q": "refund  policy!"}
    )
    assert fingerprint("w", "a", {"q": "refund rule"}) != fingerprint(
        "w", "a", {"q": "refund policy"}
    )


def test_repeat_layer_flags_after_max_repeats():
    d = LoopDetector(only(REPEAT, max_repeats=3))
    for _ in range(3):
        assert d.observe("worker", "search", {"q": "Refund policy"}) == []
    flags = d.observe("worker", "search", {"q": "refund POLICY"})
    assert [f.code for f in flags] == ["LOOP_REPEAT"]


def test_repeat_layer_misses_paraphrase():
    d = LoopDetector(only(REPEAT))
    for q in ["refund rule", "which refund policy", "refund terms", "refund policy damaged"]:
        assert d.observe("worker", "search", {"q": q}) == []


def test_no_progress_layer_same_result():
    d = LoopDetector(only(NO_PROGRESS, no_progress_after=3))
    assert d.observe("w", "search", {"q": 1}, has_result=True, result="docs A") == []  # new
    assert d.observe("w", "search", {"q": 2}, has_result=True, result="docs A") == []
    assert d.observe("w", "report", {"t": "?"}) == []  # no result: neutral
    assert d.observe("w", "search", {"q": 3}, has_result=True, result="docs  a") == []
    flags = d.observe("w", "search", {"q": 4}, has_result=True, result="DOCS A")
    assert [f.code for f in flags] == ["LOOP_NO_PROGRESS"]


def test_no_progress_resets_on_new_result_and_explicit_signal():
    d = LoopDetector(only(NO_PROGRESS, no_progress_after=2))
    d.observe("w", "s", has_result=True, result="A")
    d.observe("w", "s", has_result=True, result="A")
    d.observe("w", "s", has_result=True, result="B")  # progress
    assert d.observe("w", "s", has_result=True, result="B") == []
    assert d.observe("w", "s", progress=True) == []
    assert d.observe("w", "s", progress=False) == []
    assert d.observe("w", "s", progress=False) != []


def test_no_progress_misses_noisy_results():
    """Known false negative: a timestamp in every result looks like progress."""
    d = LoopDetector(only(NO_PROGRESS))
    for i in range(10):
        assert d.observe("w", "s", has_result=True, result=f"docs A t={i}") == []


def test_alternation_layer_two_agents():
    d = LoopDetector(only(ALTERNATION, alternation_repeats=3))
    seq = [("supervisor", "delegate"), ("worker", "report")] * 3
    flags = [d.observe(a, b, {"i": i}) for i, (a, b) in enumerate(seq)]
    assert all(f == [] for f in flags[:-1])
    assert flags[-1][0].code == "LOOP_ALTERNATION"
    assert "supervisor:delegate -> worker:report" in flags[-1][0].message


def test_alternation_layer_three_step_cycle():
    d = LoopDetector(only(ALTERNATION, alternation_repeats=2))
    seq = [("s", "delegate"), ("w", "search"), ("w", "report")] * 2
    flags = [d.observe(a, b) for a, b in seq]
    assert flags[-1] and flags[-1][0].code == "LOOP_ALTERNATION"


def test_alternation_misses_cycle_longer_than_window():
    """Known false negative: a 5-step cycle with max_cycle_len=4."""
    d = LoopDetector(only(ALTERNATION, alternation_repeats=2, max_cycle_len=4))
    seq = [("a", "x"), ("b", "x"), ("c", "x"), ("d", "x"), ("e", "x")] * 4
    assert all(d.observe(a, b) == [] for a, b in seq)


def test_alternation_ignores_a_run_of_one_step():
    d = LoopDetector(only(ALTERNATION, alternation_repeats=2))
    assert all(d.observe("w", "search", {"i": i}) == [] for i in range(10))


def test_escalation_warn_then_degrade_then_halt():
    guard = BudgetGuard(Budget(), only(REPEAT, max_repeats=1))
    task = guard.task("t")
    assert task.record_step("w", "search", {"q": "x"}).action is Action.ALLOW
    d1 = task.record_step("w", "search", {"q": "x"})
    assert (d1.action, d1.code) == (Action.WARN, Code.LOOP_REPEAT)
    assert "Try something different" in d1.message
    d2 = task.record_step("w", "search", {"q": "x"})
    assert d2.action is Action.DEGRADE and task.ladder is Ladder.SMALLER_MODEL
    with pytest.raises(LoopDetected) as err:
        task.record_step("w", "search", {"q": "x"})
    assert err.value.code == Code.LOOP_REPEAT


def test_handoff_cap(clock):
    guard = BudgetGuard(Budget(max_handoffs=2), LoopPolicy(layers=frozenset()), clock=clock)
    task = guard.task("t")
    task.record_step("a", "x")
    task.record_step("b", "x")  # hand-off 1
    task.record_step("b", "y")  # same agent, not a hand-off
    task.record_step("a", "x")  # hand-off 2
    with pytest.raises(LoopDetected) as err:
        task.record_step("b", "x")
    assert err.value.code == Code.LOOP_HANDOFFS


def test_disabled_layers_do_not_flag():
    d = LoopDetector(LoopPolicy(layers=frozenset()))
    for _ in range(20):
        assert d.observe("w", "s", {"q": 1}, has_result=True, result="same") == []
