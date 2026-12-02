import pytest

from agent_failure_lab.budget import Budget, BudgetExceeded, BudgetGuard, Code, Killed, LoopPolicy

NO_LOOPS = LoopPolicy(layers=frozenset())


def guard(clock, **kw):
    limits = dict(max_tokens=50_000, max_cost_usd=None, max_steps=None, max_seconds=None)
    limits.update(kw)
    return BudgetGuard(Budget(**limits), NO_LOOPS, clock=clock)


def test_child_slice_is_reserved_from_parent_and_returned(clock):
    root = guard(clock).task("task")
    child = root.child("worker-a", max_tokens=15_000)
    assert root.remaining_tokens() == 35_000
    with child.reserve(4_000) as s:
        s.settle(1_000)
    child.close()
    assert root.tokens_spent == 1_000
    assert root.remaining_tokens() == 49_000


def test_child_cannot_spend_more_than_its_slice(clock):
    root = guard(clock).task("task")
    child = root.child("summarizer", max_tokens=4_000)
    with pytest.raises(BudgetExceeded):
        child.reserve(4_001)
    assert root.remaining_tokens() == 46_000  # parent is fine


def test_root_limit_holds_across_children(clock):
    root = guard(clock).task("task")
    a = root.child("a", max_tokens=30_000)
    with pytest.raises(BudgetExceeded):
        root.child("b", max_tokens=30_000)
    a.close()


def test_nested_children(clock):
    root = guard(clock).task("task")
    worker = root.child("worker-a", max_tokens=15_000)
    summarizer = worker.child("summarizer", max_tokens=4_000)
    with summarizer.reserve(3_000) as s:
        s.settle(3_000)
    summarizer.close()
    assert worker.tokens_spent == 3_000
    worker.close()
    assert root.tokens_spent == 3_000
    assert summarizer.task_id == "task/worker-a/summarizer"


def test_max_depth(clock):
    root = guard(clock, max_depth=1).task("task")
    child = root.child("a", max_tokens=100)
    with pytest.raises(BudgetExceeded) as err:
        child.child("b", max_tokens=10)
    assert err.value.code == Code.BUDGET_DEPTH


def test_child_steps_count_toward_parent(clock):
    root = guard(clock, max_steps=3).task("task")
    child = root.child("a", max_tokens=100, max_steps=10)
    root.record_step("supervisor", "delegate")
    child.record_step("worker", "x", {"i": 1})
    child.record_step("worker", "x", {"i": 2})
    with pytest.raises(BudgetExceeded) as err:
        child.record_step("worker", "x", {"i": 3})
    assert err.value.code == Code.BUDGET_STEPS


def test_child_time_limited_by_parent(clock):
    root = guard(clock, max_seconds=100).task("task")
    clock.advance(80)
    child = root.child("a", max_tokens=100)
    assert child.budget.max_seconds == pytest.approx(20)


def test_killing_parent_stops_child(clock):
    g = guard(clock)
    root = g.task("task")
    child = root.child("a", max_tokens=100)
    g.kill_switch.kill("task:task", "operator stop")
    with pytest.raises(Killed):
        child.record_step("worker", "x")
