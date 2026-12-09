"""Per-task budget and loop guard.

Usage:

    guard = BudgetGuard(Budget(max_tokens=50_000, max_cost_usd=0.50, max_steps=25))
    with guard.task("refund-4821") as task:
        with task.reserve(tokens=4_000, cost_usd=0.04) as slot:
            reply = call_model(...)
            slot.settle(tokens=reply.tokens, cost_usd=reply.cost)
        decision = task.record_step(agent="worker", action="search_docs", args={...}, result=...)

`reserve` and `record_step` raise a `Halt` subclass when the task must stop.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from .decisions import Action, BudgetExceeded, Code, Decision, Halt, Killed, Ladder, LoopDetected
from .killswitch import GLOBAL, InMemoryKillSwitch, KillSwitch, scope_target, task_target
from .loops import LoopDetector, LoopPolicy

_MISSING = object()


@dataclass(frozen=True)
class Budget:
    """Limits for one task. `None` turns a limit off."""

    max_tokens: int | None = 100_000
    max_cost_usd: float | None = 1.00
    max_steps: int | None = 50
    max_seconds: float | None = 600.0
    max_handoffs: int | None = 30
    max_depth: int | None = 3
    # A reservation that is not settled within this time counts as fully spent.
    reserve_ttl_seconds: float = 300.0


@dataclass(frozen=True)
class LadderPolicy:
    """When to step down the degrade ladder, as a share of the tightest limit."""

    smaller_model_at: float = 0.75
    trim_context_at: float = 0.90


class Reservation:
    """A slot of budget held for one call. Settle it with real usage when the call ends.

    If it is never settled (crash, exception, forgot), the full amount counts as spent.
    """

    _ids = itertools.count(1)

    def __init__(self, task: Task, tokens: int, cost_usd: float, created_at: float) -> None:
        self.id = next(self._ids)
        self.task = task
        self.tokens = tokens
        self.cost_usd = cost_usd
        self.created_at = created_at
        self.closed = False
        self.expired = False
        self.ttl_exempt = False  # set for a child's slice, which lives as long as the child

    def settle(self, tokens: int, cost_usd: float = 0.0) -> None:
        self.task._settle(self, tokens, cost_usd)

    def __enter__(self) -> Reservation:
        return self

    def __exit__(self, *exc: object) -> None:
        if not self.closed:
            self.task._settle(self, self.tokens, self.cost_usd)


class Task:
    def __init__(
        self,
        guard: BudgetGuard,
        task_id: str,
        budget: Budget,
        scopes: tuple[str, ...],
        parent: Task | None = None,
        slice_reservation: Reservation | None = None,
    ) -> None:
        self.guard = guard
        self.task_id = task_id
        self.budget = budget
        self.scopes = scopes
        self.parent = parent
        self.depth = 0 if parent is None else parent.depth + 1
        self._lock: threading.RLock = parent._lock if parent else threading.RLock()
        self._slice = slice_reservation
        self.started_at = guard.clock()
        self.tokens_spent = 0
        self.cost_spent = 0.0
        self.tokens_reserved = 0
        self.cost_reserved = 0.0
        self.steps = 0
        self.handoffs = 0
        self.ladder = Ladder.NORMAL
        self.strikes = 0
        self.decisions: list[Decision] = []
        self._open: dict[int, Reservation] = {}
        self._last_agent: str | None = None
        self._halted: Halt | None = None
        self._closed = False
        self._loops = LoopDetector(guard.loop_policy)

    # ---- context manager -------------------------------------------------

    def __enter__(self) -> Task:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """End the task. For a child, unused budget goes back to the parent."""
        with self._lock:
            if self._closed:
                return
            for r in list(self._open.values()):  # unsettled calls count as spent
                self._settle(r, r.tokens, r.cost_usd)
            self._closed = True
            if self._slice is not None:
                self._slice.settle(self.tokens_spent, self.cost_spent)

    # ---- public API ------------------------------------------------------

    @property
    def tokens_used(self) -> int:
        """Spent plus currently reserved."""
        return self.tokens_spent + self.tokens_reserved

    @property
    def cost_used(self) -> float:
        return self.cost_spent + self.cost_reserved

    def remaining_tokens(self) -> int | None:
        if self.budget.max_tokens is None:
            return None
        return max(0, self.budget.max_tokens - self.tokens_used)

    def remaining_cost(self) -> float | None:
        if self.budget.max_cost_usd is None:
            return None
        return max(0.0, self.budget.max_cost_usd - self.cost_used)

    def reserve(self, tokens: int, cost_usd: float = 0.0) -> Reservation:
        """Atomically hold the worst case for one call, or raise BudgetExceeded."""
        if tokens < 0 or cost_usd < 0:
            raise ValueError("reserve amounts must be >= 0")
        with self._lock:
            self._check_live()
            b = self.budget
            if b.max_steps is not None and self.steps >= b.max_steps:
                self._halt(BudgetExceeded, Code.BUDGET_STEPS, f"step limit {b.max_steps} reached")
            if b.max_tokens is not None and self.tokens_used + tokens > b.max_tokens:
                self._halt(
                    BudgetExceeded,
                    Code.BUDGET_TOKENS,
                    f"reserve of {tokens} tokens refused: {self.tokens_used} of "
                    f"{b.max_tokens} already used or held",
                )
            if b.max_cost_usd is not None and self.cost_used + cost_usd > b.max_cost_usd + 1e-12:
                self._halt(
                    BudgetExceeded,
                    Code.BUDGET_COST,
                    f"reserve of ${cost_usd:.4f} refused: ${self.cost_used:.4f} of "
                    f"${b.max_cost_usd:.2f} already used or held",
                )
            r = Reservation(self, tokens, cost_usd, self.guard.clock())
            self._open[r.id] = r
            self.tokens_reserved += tokens
            self.cost_reserved += cost_usd
            return r

    def record_step(
        self,
        agent: str,
        action: str,
        args: Any = None,
        *,
        result: Any = _MISSING,
        progress: bool | None = None,
        error: bool = False,
        state: Any = None,
    ) -> Decision:
        """Record one model or tool step after it ran. Returns a Decision or raises Halt.

        `result` is the step's output (tool results are the usual progress signal).
        Pass `progress=True/False` to say yourself whether the step moved the task forward.
        Pass `error=True` when the step failed: a retry is not a loop, and a failing step
        is limited by `LoopPolicy.max_consecutive_errors` instead. Pass `state=` (a draft,
        a plan, a work list) so a changing work product counts as progress.
        """
        with self._lock:
            self._check_live()
            for node in self._chain():
                node.steps += 1
                cap = node.budget.max_steps
                if cap is not None and node.steps > cap:
                    node_name = "" if node is self else f" (ancestor {node.task_id})"
                    self._halt(
                        BudgetExceeded, Code.BUDGET_STEPS, f"step limit {cap} passed{node_name}"
                    )

            if self._last_agent is not None and agent != self._last_agent:
                self.handoffs += 1
                cap = self.budget.max_handoffs
                if cap is not None and self.handoffs > cap:
                    self._halt(LoopDetected, Code.LOOP_HANDOFFS, f"hand-off limit {cap} passed")
            self._last_agent = agent

            flags = self._loops.observe(
                agent,
                action,
                args,
                has_result=result is not _MISSING,
                result=None if result is _MISSING else result,
                progress=progress,
                error=error,
                state=state,
            )
            policy = self.guard.loop_policy
            if flags:
                self.strikes += 1
                first = flags[0]
                message = first.message
                if len(flags) > 1:
                    message += " (also: " + ", ".join(f.code for f in flags[1:]) + ")"
                if self.strikes >= policy.halt_at:
                    self._halt(LoopDetected, first.code, message)
                if self.strikes >= policy.degrade_at:
                    self.ladder = Ladder(min(self.ladder + 1, Ladder.TRIM_CONTEXT))
                    return self._log(Action.DEGRADE, first.code, message)
                if self.strikes >= policy.warn_at:
                    return self._log(
                        Action.WARN,
                        first.code,
                        message + ". You repeated this step. Try something different or stop.",
                    )

            level = self._ladder_from_usage()
            if level > self.ladder:
                self.ladder = level
                return self._log(
                    Action.DEGRADE, Code.BUDGET_RATIO, f"{self._usage_ratio():.0%} of a limit used"
                )
            return self._log(Action.ALLOW)

    def child(
        self,
        name: str,
        *,
        max_tokens: int | None = None,
        max_cost_usd: float | None = None,
        max_steps: int | None = None,
        max_seconds: float | None = None,
    ) -> Task:
        """Start a child task with a slice of this task's remaining budget.

        The slice is reserved from the parent now and settled when the child closes.
        Defaults: the whole remaining token and cost budget.
        """
        with self._lock:
            self._check_live()
            cap = self.budget.max_depth
            if cap is not None and self.depth + 1 > cap:
                self._halt(BudgetExceeded, Code.BUDGET_DEPTH, f"child depth limit {cap} reached")
            # None means "no limit" (the parent has none and none was asked for).
            tokens = max_tokens if max_tokens is not None else self.remaining_tokens()
            cost = max_cost_usd if max_cost_usd is not None else self.remaining_cost()
            slot = self.reserve(tokens or 0, cost or 0.0)
            slot.ttl_exempt = True
            remaining_seconds = None
            if self.budget.max_seconds is not None:
                elapsed = self.guard.clock() - self.started_at
                remaining_seconds = max(0.0, self.budget.max_seconds - elapsed)
            budget = replace(
                self.budget,
                max_tokens=tokens,
                max_cost_usd=cost,
                max_steps=max_steps if max_steps is not None else self.budget.max_steps,
                max_seconds=_min_opt(max_seconds, remaining_seconds),
            )
            return Task(
                self.guard,
                f"{self.task_id}/{name}",
                budget,
                self.scopes,
                parent=self,
                slice_reservation=slot,
            )

    # ---- internals -------------------------------------------------------

    def _chain(self) -> Iterable[Task]:
        node: Task | None = self
        while node is not None:
            yield node
            node = node.parent

    def _check_live(self) -> None:
        if self._halted is not None:
            raise self._halted
        if self._closed:
            raise RuntimeError(f"task {self.task_id} is closed")
        targets = [task_target(n.task_id) for n in self._chain()]
        targets += [scope_target(s) for s in self.scopes] + [GLOBAL]
        hit = self.guard.kill_switch.check(targets)
        if hit is not None:
            target, reason = hit
            self._halt(
                Killed, Code.KILLED, f"kill switch on {target}" + (f": {reason}" if reason else "")
            )
        self._expire_stale()
        b = self.budget
        if b.max_seconds is not None:
            elapsed = self.guard.clock() - self.started_at
            if elapsed > b.max_seconds:
                self._halt(
                    BudgetExceeded,
                    Code.BUDGET_TIME,
                    f"{elapsed:.1f}s passed the {b.max_seconds}s limit",
                )

    def _expire_stale(self) -> None:
        now = self.guard.clock()
        ttl = self.budget.reserve_ttl_seconds
        for r in list(self._open.values()):
            if r.ttl_exempt:
                continue
            if now - r.created_at > ttl:
                r.expired = True
                self._settle(r, r.tokens, r.cost_usd)

    def _settle(self, r: Reservation, tokens: int, cost_usd: float) -> None:
        with self._lock:
            if r.closed:
                return  # already settled or expired; a late settle is ignored
            r.closed = True
            self._open.pop(r.id, None)
            self.tokens_reserved -= r.tokens
            self.cost_reserved -= r.cost_usd
            # Real usage is recorded even if it is above the reservation. Reserve an upper bound.
            self.tokens_spent += max(0, tokens)
            self.cost_spent += max(0.0, cost_usd)

    def _usage_ratio(self) -> float:
        b = self.budget
        ratios = [0.0]
        if b.max_tokens:
            ratios.append(self.tokens_spent / b.max_tokens)
        if b.max_cost_usd:
            ratios.append(self.cost_spent / b.max_cost_usd)
        if b.max_steps:
            ratios.append(self.steps / b.max_steps)
        if b.max_seconds:
            ratios.append((self.guard.clock() - self.started_at) / b.max_seconds)
        return max(ratios)

    def _ladder_from_usage(self) -> Ladder:
        ratio = self._usage_ratio()
        lp = self.guard.ladder_policy
        if ratio >= lp.trim_context_at:
            return Ladder.TRIM_CONTEXT
        if ratio >= lp.smaller_model_at:
            return Ladder.SMALLER_MODEL
        return Ladder.NORMAL

    def _log(self, action: Action, code: str | None = None, message: str = "") -> Decision:
        d = Decision(action, self.task_id, self.steps, self.ladder, code, message)
        self.decisions.append(d)
        self.guard._emit(d)
        return d

    def _halt(self, exc_type: type[Halt], code: str, message: str) -> None:
        d = self._log(Action.HALT, code, message)
        self._halted = exc_type(d)
        raise self._halted


def _min_opt(a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


@dataclass
class BudgetGuard:
    """Creates guarded tasks that share one policy, kill switch, and clock."""

    budget: Budget = field(default_factory=Budget)
    loop_policy: LoopPolicy = field(default_factory=LoopPolicy)
    ladder_policy: LadderPolicy = field(default_factory=LadderPolicy)
    kill_switch: KillSwitch = field(default_factory=InMemoryKillSwitch)
    clock: Callable[[], float] = time.monotonic
    on_decision: Callable[[Decision], None] | None = None

    def task(
        self, task_id: str, *, scopes: Iterable[str] = (), budget: Budget | None = None
    ) -> Task:
        return Task(self, task_id, budget or self.budget, tuple(scopes))

    def _emit(self, decision: Decision) -> None:
        if self.on_decision is not None:
            self.on_decision(decision)
