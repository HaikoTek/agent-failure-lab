import pytest
from hypothesis import given
from hypothesis import strategies as st

from agent_failure_lab.budget import (
    ALTERNATION,
    NO_PROGRESS,
    REPEAT,
    RETRIES,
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


# ---- retries: a failed step is a retry, not a loop ----------------------------------


def test_failed_steps_are_not_repeats_or_no_progress():
    d = LoopDetector()
    for _ in range(8):
        flags = d.observe(
            "w", "search", {"q": "same"}, has_result=True, result="error: 503", error=True
        )
        assert flags == []
    # The call that finally works is a first success, not the 9th repeat.
    assert d.observe("w", "search", {"q": "same"}, has_result=True, result="docs A") == []


def test_retries_layer_flags_the_ninth_failure_in_a_row():
    d = LoopDetector(only(RETRIES, max_consecutive_errors=8))
    assert all(d.observe("w", "search", error=True) == [] for _ in range(8))
    flags = d.observe("w", "search", error=True)
    assert [f.code for f in flags] == ["LOOP_RETRIES"]
    assert "failed 9x" in flags[0].message


def test_a_success_resets_the_failure_streak():
    d = LoopDetector(only(RETRIES, max_consecutive_errors=2))
    for _ in range(5):
        assert d.observe("w", "search", error=True) == []
        assert d.observe("w", "search", error=True) == []
        assert d.observe("w", "search") == []  # works, streak starts over


def test_failure_streaks_are_per_agent_and_action():
    d = LoopDetector(only(RETRIES, max_consecutive_errors=2))
    for _ in range(2):  # two failures each, interleaved: neither passes the allowance
        assert d.observe("w", "search", error=True) == []
        assert d.observe("w", "fetch", error=True) == []
    assert [f.code for f in d.observe("w", "search", error=True)] == ["LOOP_RETRIES"]


def test_changing_arguments_do_not_hide_a_failing_step():
    d = LoopDetector(only(RETRIES, max_consecutive_errors=3))
    flags = []
    for i in range(5):
        flags = d.observe("w", "search", {"q": f"query {i}"}, error=True)
    assert [f.code for f in flags] == ["LOOP_RETRIES"]


def test_retries_layer_off_means_errors_are_ignored():
    d = LoopDetector(LoopPolicy(layers=frozenset({REPEAT, NO_PROGRESS, ALTERNATION})))
    assert all(d.observe("w", "search", error=True) == [] for _ in range(50))


def test_error_default_is_off_so_old_callers_see_no_change():
    d = LoopDetector(only(REPEAT, max_repeats=3))
    for _ in range(3):
        d.observe("w", "search", {"q": "x"}, has_result=True, result="error: 503")
    assert [f.code for f in d.observe("w", "search", {"q": "x"})] == ["LOOP_REPEAT"]


def test_regression_retry_5_errors_is_not_halted_by_the_guard():
    """Used to halt on the repeat layer: the same call five times, then it worked."""
    guard = BudgetGuard(Budget())
    task = guard.task("t")
    task.record_step("supervisor", "delegate", {"i": "job"})
    for _ in range(5):
        d = task.record_step("worker", "search", {"q": "x"}, result="error: timeout", error=True)
        assert d.action is Action.ALLOW
    d = task.record_step("worker", "search", {"q": "x"}, result="docs A")
    assert d.action is Action.ALLOW
    assert task.strikes == 0


def test_endless_failures_still_halt_through_the_guard():
    guard = BudgetGuard(Budget())
    task = guard.task("t")
    with pytest.raises(LoopDetected) as err:
        for _ in range(100):
            task.record_step("worker", "search", {"q": "x"}, error=True)
    assert err.value.code == Code.LOOP_RETRIES
    assert task.steps == 11  # 9th failure warns, 10th degrades, 11th halts


@given(
    n=st.integers(min_value=0, max_value=8),
    queries=st.lists(st.text(max_size=12), min_size=8, max_size=8),
    results=st.lists(st.text(max_size=12), min_size=8, max_size=8),
)
def test_property_failures_within_the_allowance_never_flag(n, queries, results):
    d = LoopDetector()
    for i in range(n):
        assert (
            d.observe(
                "w", "search", {"q": queries[i]}, has_result=True, result=results[i], error=True
            )
            == []
        )


@given(n=st.integers(min_value=9, max_value=40))
def test_property_failures_past_the_allowance_always_flag(n):
    d = LoopDetector()
    flags = []
    for _ in range(n):
        flags = d.observe("w", "search", error=True)
    assert [f.code for f in flags] == ["LOOP_RETRIES"]


# ---- state: a changing work product is iteration, not a loop ------------------------


def test_new_state_counts_as_progress_and_repeated_state_does_not():
    d = LoopDetector(only(NO_PROGRESS, no_progress_after=2))
    assert d.observe("a", "draft", state="v1") == []
    assert d.observe("a", "draft", state="v1") == []  # unchanged: 1 step without progress
    assert [f.code for f in d.observe("a", "draft", state="V1 ")] == ["LOOP_NO_PROGRESS"]
    assert d.observe("a", "draft", state="v2") == []  # changed: resets the counter


def test_state_wins_over_a_new_looking_result():
    d = LoopDetector(only(NO_PROGRESS, no_progress_after=2))
    d.observe("a", "step", state="s", has_result=True, result="r0")
    d.observe("a", "step", state="s", has_result=True, result="r1")  # new result, same state
    flags = d.observe("a", "step", state="s", has_result=True, result="r2")
    assert [f.code for f in flags] == ["LOOP_NO_PROGRESS"]


def test_explicit_progress_wins_over_state():
    d = LoopDetector(only(NO_PROGRESS, no_progress_after=1))
    assert d.observe("a", "draft", state="v1", progress=False) != []


def test_regression_review_8_rounds_does_not_flag_alternation():
    """Used to flag on the 6th round: the (agent, action) shape repeats, the draft changes."""
    d = LoopDetector()
    for i in range(8):
        assert d.observe("author", "draft", {"t": i}, state=f"draft {i}") == []
        assert d.observe("reviewer", "review", {"t": i}) == []


def test_alternation_still_flags_when_the_state_never_changes():
    d = LoopDetector(only(ALTERNATION, alternation_repeats=3))
    flags = []
    for _ in range(3):
        d.observe("author", "draft", state="same draft")
        flags = d.observe("reviewer", "review")
    assert [f.code for f in flags] == ["LOOP_ALTERNATION"]


def test_alternation_flags_a_long_exchange_when_no_state_is_given():
    """Known false positive: without `state=` or `progress=`, the shape is all we see."""
    d = LoopDetector(only(ALTERNATION, alternation_repeats=6))
    flags = []
    for i in range(6):
        d.observe("supervisor", "delegate", {"i": i})
        flags = d.observe("worker", "report", {"i": i})
    assert [f.code for f in flags] == ["LOOP_ALTERNATION"]


def test_endless_review_with_changing_state_is_left_to_the_handoff_cap():
    """Known false negative of the state signal. Bounded by max_handoffs."""
    guard = BudgetGuard(Budget(max_handoffs=20, max_steps=500))
    task = guard.task("t")
    with pytest.raises(LoopDetected) as err:
        for i in range(500):
            task.record_step("author", "draft", {"t": f"draft {i}"}, state=f"draft {i}")
            task.record_step("reviewer", "review", {"t": f"note {i}"})
    assert err.value.code == Code.LOOP_HANDOFFS


@given(rounds=st.integers(min_value=1, max_value=60), cycle=st.integers(min_value=2, max_value=4))
def test_property_a_cycle_that_changes_state_every_round_never_flags_alternation(rounds, cycle):
    d = LoopDetector(only(ALTERNATION, alternation_repeats=2))
    agents = [(f"agent{k}", "act") for k in range(cycle)]
    for r in range(rounds):
        for k, (agent, action) in enumerate(agents):
            state = f"round {r}" if k == 0 else None
            assert d.observe(agent, action, state=state) == []
