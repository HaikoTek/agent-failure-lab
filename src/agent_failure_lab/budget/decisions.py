"""Decision objects and exceptions returned by the budget guard."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum


class Action(StrEnum):
    ALLOW = "allow"
    WARN = "warn"
    DEGRADE = "degrade"
    HALT = "halt"


class Ladder(IntEnum):
    """Degrade ladder levels. Callers read `task.ladder` to pick a model and context size."""

    NORMAL = 0
    SMALLER_MODEL = 1
    TRIM_CONTEXT = 2


class Code:
    """Stable reason codes. Safe to match on in code and in logs."""

    BUDGET_TOKENS = "BUDGET_TOKENS"
    BUDGET_COST = "BUDGET_COST"
    BUDGET_STEPS = "BUDGET_STEPS"
    BUDGET_TIME = "BUDGET_TIME"
    BUDGET_DEPTH = "BUDGET_DEPTH"
    BUDGET_RATIO = "BUDGET_RATIO"  # degrade because a limit is close
    LOOP_REPEAT = "LOOP_REPEAT"
    LOOP_NO_PROGRESS = "LOOP_NO_PROGRESS"
    LOOP_ALTERNATION = "LOOP_ALTERNATION"
    LOOP_RETRIES = "LOOP_RETRIES"
    LOOP_HANDOFFS = "LOOP_HANDOFFS"
    KILLED = "KILLED"


@dataclass(frozen=True)
class Decision:
    action: Action
    task_id: str
    step: int
    ladder: Ladder = Ladder.NORMAL
    code: str | None = None
    message: str = ""

    def __str__(self) -> str:
        if self.code:
            return f"{self.action.value}: {self.code}: {self.message}"
        return self.action.value


class Halt(Exception):
    """Raised when a task must stop. `decision.code` says why."""

    def __init__(self, decision: Decision) -> None:
        super().__init__(f"{decision.code}: {decision.message}")
        self.decision = decision

    @property
    def code(self) -> str | None:
        return self.decision.code


class BudgetExceeded(Halt):
    """A token, cost, step, time, or depth limit would be broken."""


class LoopDetected(Halt):
    """A loop layer flagged too many times, or the hand-off cap was hit."""


class Killed(Halt):
    """The kill switch is on for this task, one of its scopes, or globally."""
