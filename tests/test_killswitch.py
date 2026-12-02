import threading

import pytest

from agent_failure_lab.budget import (
    GLOBAL,
    Budget,
    BudgetGuard,
    Code,
    InMemoryKillSwitch,
    Killed,
    SQLiteKillSwitch,
)


@pytest.fixture(params=["memory", "sqlite"])
def switch(request, tmp_path):
    if request.param == "memory":
        return InMemoryKillSwitch()
    return SQLiteKillSwitch(tmp_path / "kill.sqlite")


def test_kill_one_task(switch):
    guard = BudgetGuard(Budget(), kill_switch=switch)
    a, b = guard.task("a"), guard.task("b")
    switch.kill("task:a", "stuck")
    with pytest.raises(Killed) as err:
        a.record_step("w", "x")
    assert err.value.code == Code.KILLED and "stuck" in str(err.value)
    b.record_step("w", "x")  # other tasks keep going


def test_kill_scope_and_global(switch):
    guard = BudgetGuard(Budget(), kill_switch=switch)
    acme = guard.task("a", scopes=["tenant-acme"])
    other = guard.task("b", scopes=["tenant-other"])
    switch.kill("scope:tenant-acme")
    with pytest.raises(Killed):
        acme.reserve(10)
    other.reserve(10)
    switch.kill(GLOBAL, "incident")
    with pytest.raises(Killed):
        other.reserve(10)


def test_revive(switch):
    guard = BudgetGuard(Budget(), kill_switch=switch)
    switch.kill("task:a")
    switch.revive("task:a")
    guard.task("a").record_step("w", "x")


def test_sqlite_kill_survives_restart(tmp_path):
    path = tmp_path / "kill.sqlite"
    SQLiteKillSwitch(path).kill("task:refund-4821", "operator stop")
    # A new process would open a new switch on the same file.
    guard = BudgetGuard(Budget(), kill_switch=SQLiteKillSwitch(path))
    with pytest.raises(Killed):
        guard.task("refund-4821").reserve(1)


def test_kill_from_another_thread_stops_next_step(tmp_path):
    switch = SQLiteKillSwitch(tmp_path / "kill.sqlite")
    guard = BudgetGuard(Budget(max_steps=None, max_handoffs=None), kill_switch=switch)
    task = guard.task("long")
    killed_at = threading.Event()
    step_done = threading.Event()

    def operator():
        step_done.wait()
        switch.kill("task:long", "runaway")
        killed_at.set()

    t = threading.Thread(target=operator)
    t.start()
    task.record_step("w", "x", {"i": 0})
    step_done.set()
    killed_at.wait(5)
    with pytest.raises(Killed):
        task.record_step("w", "x", {"i": 1})
    t.join()


def test_running_call_is_not_interrupted(switch):
    guard = BudgetGuard(Budget(), kill_switch=switch)
    task = guard.task("a")
    slot = task.reserve(100)
    switch.kill("task:a")
    slot.settle(80)  # the call already in flight settles normally
    assert task.tokens_spent == 80
    with pytest.raises(Killed):
        task.reserve(1)
