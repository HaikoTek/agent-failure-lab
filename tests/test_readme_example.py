"""The budget guard example in README.md, made concrete. If this breaks, fix the README too."""

import pytest

from agent_failure_lab.budget import Budget, BudgetGuard, Halt, Ladder, SQLiteKillSwitch


def test_readme_budget_example(tmp_path):
    guard = BudgetGuard(
        Budget(max_tokens=50_000, max_cost_usd=0.50, max_steps=25, max_seconds=120),
        kill_switch=SQLiteKillSwitch(tmp_path / "kill.sqlite"),
    )
    model = "large"
    with pytest.raises(Halt) as err:
        with guard.task("refund-4821") as task:
            for i in range(100):
                with task.reserve(tokens=4_000, cost_usd=0.04) as slot:
                    slot.settle(tokens=1_200, cost_usd=0.012)
                args = {"query": f"refund rule, try {i}"}
                task.record_step(
                    agent="worker", action="search_docs", args=args, result="same docs"
                )
                if task.ladder >= Ladder.SMALLER_MODEL:
                    model = "small"
                with task.child("summarizer", max_tokens=8_000) as child:
                    child.record_step(agent="summarizer", action="summarize", args={"i": i})
    assert err.value.code == "LOOP_NO_PROGRESS"
    assert model == "small"
