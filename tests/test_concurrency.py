import threading
from concurrent.futures import ThreadPoolExecutor

from hypothesis import given, settings
from hypothesis import strategies as st

from agent_failure_lab.budget import Budget, BudgetExceeded, BudgetGuard, LoopPolicy

NO_LOOPS = LoopPolicy(layers=frozenset())


def test_naive_check_overshoots_but_reserve_does_not():
    """The race from docs/budget-guard.md: 1,000 tokens left, three parallel calls of 600."""
    limit, cost, n = 1_000, 600, 3

    # Naive "check, then call, then add" overshoots when calls interleave.
    used = 0
    barrier = threading.Barrier(n)

    def naive():
        nonlocal used
        ok = used + cost <= limit
        barrier.wait()  # every call checks before any call adds
        if ok:
            used += cost

    threads = [threading.Thread(target=naive) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert used == 1_800

    # Reserve/settle: only one of the three gets through.
    task = BudgetGuard(Budget(max_tokens=limit), NO_LOOPS).task("t")
    barrier = threading.Barrier(n)
    results = []

    def guarded():
        barrier.wait()
        try:
            with task.reserve(cost) as slot:
                slot.settle(cost)
            results.append("ok")
        except BudgetExceeded:
            results.append("refused")

    threads = [threading.Thread(target=guarded) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["ok", "refused", "refused"]
    assert task.tokens_spent == 600


calls = st.lists(
    st.tuples(st.integers(1, 500), st.floats(0.0, 1.0)),  # (reserved, share actually used)
    min_size=1,
    max_size=60,
)


@settings(max_examples=60, deadline=None)
@given(limit=st.integers(100, 5_000), calls=calls, workers=st.integers(2, 16))
def test_parallel_spend_never_exceeds_limit(limit, calls, workers):
    task = BudgetGuard(Budget(max_tokens=limit, max_steps=None), NO_LOOPS).task("t")
    peak = 0
    peak_lock = threading.Lock()

    def one(call):
        nonlocal peak
        reserved, share = call
        try:
            slot = task.reserve(reserved)
        except BudgetExceeded:
            return
        with peak_lock:
            peak = max(peak, task.tokens_used)
        slot.settle(int(reserved * share))  # actual use is at most the reservation

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, calls))

    assert task.tokens_reserved == 0
    assert task.tokens_spent <= limit
    assert peak <= limit
