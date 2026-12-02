import pytest

from agent_failure_lab.budget import (
    Action,
    Budget,
    BudgetExceeded,
    BudgetGuard,
    Code,
    Ladder,
    LoopPolicy,
)

NO_LOOPS = LoopPolicy(layers=frozenset())


def make(clock, **limits):
    return BudgetGuard(Budget(**limits), NO_LOOPS, clock=clock)


def test_reserve_refused_when_tokens_would_overshoot(clock):
    task = make(clock, max_tokens=1_000).task("t")
    with task.reserve(600) as slot:
        slot.settle(600)
    with pytest.raises(BudgetExceeded) as err:
        task.reserve(600)
    assert err.value.code == Code.BUDGET_TOKENS
    assert task.tokens_spent == 600


def test_settle_returns_unused_part(clock):
    task = make(clock, max_tokens=1_000).task("t")
    slot = task.reserve(800)
    assert task.remaining_tokens() == 200
    slot.settle(100)
    assert task.remaining_tokens() == 900
    assert task.tokens_reserved == 0


def test_cost_limit(clock):
    task = make(clock, max_cost_usd=0.10).task("t")
    with task.reserve(10, cost_usd=0.06) as slot:
        slot.settle(10, cost_usd=0.06)
    with pytest.raises(BudgetExceeded) as err:
        task.reserve(10, cost_usd=0.05)
    assert err.value.code == Code.BUDGET_COST


def test_step_limit_counts_model_and_tool_steps(clock):
    task = make(clock, max_steps=3).task("t")
    for i in range(3):
        task.record_step("worker", "tool", {"i": i})
    with pytest.raises(BudgetExceeded) as err:
        task.reserve(1)  # a 4th call is refused before it runs
    assert err.value.code == Code.BUDGET_STEPS


def test_wall_clock_limit(clock):
    task = make(clock, max_seconds=60).task("t")
    task.record_step("worker", "tool", {})
    clock.advance(61)
    with pytest.raises(BudgetExceeded) as err:
        task.record_step("worker", "tool", {"x": 1})
    assert err.value.code == Code.BUDGET_TIME


def test_unsettled_reservation_counts_as_fully_spent(clock):
    task = make(clock, max_tokens=1_000).task("t")
    with pytest.raises(RuntimeError):
        with task.reserve(700):
            raise RuntimeError("model call crashed")
    assert task.tokens_spent == 700
    assert task.tokens_reserved == 0


def test_stale_reservation_expires_as_spent_and_late_settle_is_ignored(clock):
    task = make(clock, max_tokens=1_000, reserve_ttl_seconds=30).task("t")
    slot = task.reserve(400)
    clock.advance(31)
    task.record_step("worker", "tool", {})  # any guard call expires stale slots
    assert slot.expired
    assert task.tokens_spent == 400
    slot.settle(10)  # too late
    assert task.tokens_spent == 400


def test_halt_is_sticky(clock):
    task = make(clock, max_tokens=100).task("t")
    with pytest.raises(BudgetExceeded):
        task.reserve(200)
    with pytest.raises(BudgetExceeded):
        task.reserve(1)


def test_degrade_ladder_by_usage(clock):
    guard = make(clock, max_tokens=1_000, max_steps=None, max_seconds=None, max_cost_usd=None)
    task = guard.task("t")
    with task.reserve(700) as s:
        s.settle(700)
    assert task.record_step("w", "a", {"i": 1}).action is Action.ALLOW
    with task.reserve(100) as s:
        s.settle(100)
    d = task.record_step("w", "a", {"i": 2})
    assert (d.action, d.code, task.ladder) == (
        Action.DEGRADE,
        Code.BUDGET_RATIO,
        Ladder.SMALLER_MODEL,
    )
    with task.reserve(100) as s:
        s.settle(100)
    task.record_step("w", "a", {"i": 3})
    assert task.ladder is Ladder.TRIM_CONTEXT


def test_decisions_are_logged_and_emitted(clock):
    seen = []
    guard = BudgetGuard(Budget(max_tokens=10), NO_LOOPS, clock=clock, on_decision=seen.append)
    task = guard.task("t")
    task.record_step("w", "a")
    with pytest.raises(BudgetExceeded):
        task.reserve(50)
    assert [d.action for d in task.decisions] == [Action.ALLOW, Action.HALT]
    assert seen == task.decisions
    assert "BUDGET_TOKENS" in str(seen[-1])
