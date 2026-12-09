"""Loop detection layers.

Each layer is cheap and catches something the others miss:

- repeat:      the same (agent, action, normalized args) shows up too often.
- no_progress: several steps in a row bring no new result.
- alternation: the sequence of (agent, action) pairs repeats as a cycle, like A-B-A-B.
- retries:     the same (agent, action) keeps failing, with no success in between.

Failed steps (`error=True`) are retries, not loops. They do not count as repeats, as
"no progress", or as part of a cycle. Only the retries layer limits them. A step that
changes the task's real state (`state=` changed, or `progress=True`) breaks a cycle:
back-and-forth that keeps changing the work product is iteration, not a loop.

The hand-off cap (layer 5) is a plain limit and lives in the guard.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any

REPEAT = "repeat"
NO_PROGRESS = "no_progress"
ALTERNATION = "alternation"
RETRIES = "retries"
ALL_LAYERS = frozenset({REPEAT, NO_PROGRESS, ALTERNATION, RETRIES})

_NOT_WORD = re.compile(r"[^\w]+")


@dataclass(frozen=True)
class LoopPolicy:
    layers: frozenset[str] = ALL_LAYERS
    max_repeats: int = 3  # flag on the 4th identical step
    no_progress_after: int = 3  # flag after 3 result steps in a row with nothing new
    alternation_repeats: int = 6  # flag when a cycle repeats 6 times
    max_cycle_len: int = 4  # longest cycle the alternation layer looks for
    max_consecutive_errors: int = 8  # flag on the 9th failure in a row of the same step
    # Escalation: flags are counted per task ("strikes").
    warn_at: int = 1
    degrade_at: int = 2
    halt_at: int = 3


@dataclass(frozen=True)
class Flag:
    layer: str
    code: str
    message: str


def normalize(value: Any) -> Any:
    """Lowercase, drop punctuation, collapse spaces, sort dict keys.

    This catches trivial changes ("Refund policy?" vs "refund  policy"),
    not paraphrases. Paraphrases are what the no-progress layer is for.
    """
    if isinstance(value, str):
        return " ".join(_NOT_WORD.sub(" ", value.lower()).split())
    if isinstance(value, dict):
        return {str(k): normalize(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [normalize(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return normalize(repr(value))


def fingerprint(*parts: Any) -> str:
    blob = json.dumps(normalize(list(parts)), sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass
class LoopDetector:
    policy: LoopPolicy = field(default_factory=LoopPolicy)

    def __post_init__(self) -> None:
        self._arg_counts: Counter[str] = Counter()
        self._seen_results: set[str] = set()
        self._seen_states: set[str] = set()
        self._error_streaks: Counter[tuple[str, str]] = Counter()
        self._no_progress = 0
        size = self.policy.max_cycle_len * (self.policy.alternation_repeats + 1)
        self._sequence: deque[tuple[str, str]] = deque(maxlen=size)

    def observe(
        self,
        agent: str,
        action: str,
        args: Any = None,
        *,
        has_result: bool = False,
        result: Any = None,
        progress: bool | None = None,
        error: bool = False,
        state: Any = None,
    ) -> list[Flag]:
        """Record one step and return the flags it raised (often none).

        `error=True` marks a failed step (a timeout, an error result). It is a retry: only
        the retries layer looks at it. `state` is a snapshot of the task's work product
        (a draft, a plan, a work list). A state not seen before counts as progress; a
        state seen before counts as no progress. An explicit `progress` wins over both.
        """
        flags: list[Flag] = []
        layers = self.policy.layers

        if error:
            key = (agent, action)
            self._error_streaks[key] += 1
            streak = self._error_streaks[key]
            if RETRIES in layers and streak > self.policy.max_consecutive_errors:
                flags.append(
                    Flag(
                        RETRIES,
                        "LOOP_RETRIES",
                        f"{agent}:{action} failed {streak}x in a row without a success",
                    )
                )
            return flags
        self._error_streaks.pop((agent, action), None)

        # Layer 1: exact repeats of normalized arguments.
        fp = fingerprint(agent, action, args)
        self._arg_counts[fp] += 1
        count = self._arg_counts[fp]
        if REPEAT in layers and count > self.policy.max_repeats:
            flags.append(
                Flag(
                    REPEAT, "LOOP_REPEAT", f"{agent}:{action} repeated with the same args {count}x"
                )
            )

        # Layer 2: no progress. The signal, strongest first: an explicit `progress`, then
        # a `state` snapshot, then a result we have not seen before. Steps with none of
        # these are neutral.
        made_progress = progress
        declared = progress is True
        if state is not None:
            sh = fingerprint(state)
            state_is_new = sh not in self._seen_states
            self._seen_states.add(sh)
            if made_progress is None:
                made_progress = state_is_new
                declared = state_is_new
        if has_result:
            rh = fingerprint(result)
            result_is_new = rh not in self._seen_results
            self._seen_results.add(rh)
            if made_progress is None:
                made_progress = result_is_new
        if declared:
            # The work product changed, so an earlier run of steps is not a cycle any more.
            self._sequence.clear()
        if made_progress is True:
            self._no_progress = 0
        elif made_progress is False:
            self._no_progress += 1
            if NO_PROGRESS in layers and self._no_progress >= self.policy.no_progress_after:
                flags.append(
                    Flag(
                        NO_PROGRESS,
                        "LOOP_NO_PROGRESS",
                        f"{self._no_progress} result steps in a row brought nothing new",
                    )
                )

        # Layer 3: alternation / cycles in the (agent, action) sequence.
        self._sequence.append((agent, action))
        if ALTERNATION in layers:
            cycle = self._find_cycle()
            if cycle is not None:
                pairs, repeats = cycle
                shape = " -> ".join(f"{a}:{b}" for a, b in pairs)
                flags.append(
                    Flag(ALTERNATION, "LOOP_ALTERNATION", f"cycle [{shape}] repeated {repeats}x")
                )
        return flags

    def _find_cycle(self) -> tuple[list[tuple[str, str]], int] | None:
        seq = list(self._sequence)
        n = len(seq)
        for length in range(2, self.policy.max_cycle_len + 1):
            if n < length * self.policy.alternation_repeats:
                continue
            tail = seq[n - length :]
            if len(set(tail)) == 1:
                continue  # a run of one step is not a cycle; layers 1 and 2 cover it
            # How far back does the sequence keep repeating with this period?
            matched = 0
            i = n - 1
            while i - length >= 0 and seq[i] == seq[i - length]:
                matched += 1
                i -= 1
            repeats = (matched + length) // length
            if repeats >= self.policy.alternation_repeats:
                return tail, repeats
        return None
