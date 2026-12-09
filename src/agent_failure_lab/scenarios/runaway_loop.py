"""Scenario 1: runaway supervisor-worker loop.

A supervisor asks a worker for a refund rule. The worker finds two documents that
disagree and asks for clarification. The supervisor rewrites the job and sends it back.
Nobody stops.

Everything is scripted and seeded: no network, no API key, no real clock.
The same script runs once without a guard and once with one.
See docs/scenarios/01-runaway-loop.md.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace

from ..budget import (
    ALL_LAYERS,
    ALTERNATION,
    NO_PROGRESS,
    REPEAT,
    Action,
    Budget,
    BudgetGuard,
    Code,
    Halt,
    Ladder,
    LoopPolicy,
)
from ..fakellm import LARGE, SMALL, FakeClock, estimate_tokens

SEED = 7
UNGUARDED_STEP_CAP = 200  # the unguarded run stops here only so the demo ends
SYSTEM_TOKENS = 300  # system prompt and tool specs, sent with every model call
MAX_OUTPUT_TOKENS = 400  # upper bound used for reserve
TRIM_KEEP_MESSAGES = 6  # what "trim context" keeps

# The per-task budget for the guarded runs. Loose on purpose: the loop layers should fire
# long before these limits matter.
SIM_BUDGET = Budget(
    max_tokens=300_000,
    max_cost_usd=1.00,
    max_steps=150,
    max_seconds=1_800,
    max_handoffs=60,
)

# ---------------------------------------------------------------- script pieces

REQUEST = "Look up the refund rule for a damaged item in a partly used order."

SUPERVISOR_PARAPHRASES = [
    REQUEST,
    "Please clarify which refund policy applies to damaged items.",
    "Find out which policy covers refunds when part of the order was used and an item "
    "arrived damaged.",
    "Check the docs again: what is the refund rule for damaged goods in a partially used order?",
    "We still need the refund rule for damaged items. Which document is the right one?",
    "Can you confirm the refund policy for a damaged item when the order is partly used?",
    "Search once more for the damaged-item refund rule and tell me which policy wins.",
    "Clarify the refund terms for damaged products in orders that were partly used.",
]

WORKER_QUERIES = [
    "refund policy damaged item partly used order",
    "damaged item refund rule",
    "which refund policy applies to damaged goods",
    "refund terms damaged products partial use",
    "refund policy conflict damaged items",
    "partial order refund damaged item",
]

WORKER_REPLIES = [
    "Found two documents that disagree. Need clarification on which policy applies.",
    "The refund docs conflict (refund-policy-v2 vs damaged-items). Which one should I use?",
    "I need clarification: two policies apply here and they say different things.",
    "Still two conflicting policies. Please tell me which one wins.",
]

CONFLICTING_DOCS = (
    "[refund-policy-v2] Orders that were partly used can be refunded only for unused items, "
    "within 14 days, minus a 10% restocking fee. Damaged items must be reported within 48 "
    "hours with photos.\n"
    "[damaged-items] Items that arrive damaged are refunded in full, including shipping, "
    "no matter if other items in the order were used. No restocking fee applies."
)


def _trivial_variant(rng: random.Random, text: str) -> str:
    """Same words, different case, spacing, or punctuation. Normalization undoes this."""
    choice = rng.randrange(4)
    if choice == 0:
        return text
    if choice == 1:
        return text.lower()
    if choice == 2:
        return "  " + text.replace(" ", "  ")
    return text.rstrip(".?") + "?"


@dataclass(frozen=True)
class Step:
    agent: str
    action: str
    kind: str  # "model" or "tool"
    text: str  # model output, or tool result
    args: dict = field(default_factory=dict)
    final: bool = False
    error: bool = False  # the step failed (timeout, error result): a retry, not a loop
    state: str | None = None  # the task's work product after this step, if the agent keeps one


Script = Callable[[random.Random], Iterator[Step]]


SUPERVISOR_OPENERS = ["", "Please: ", "Again: ", "Quick follow-up. ", "One more try. ", "Sorry, "]
SUPERVISOR_CLOSERS = [
    "",
    " Thanks.",
    " Be specific.",
    " Cite the doc.",
    " Keep it short.",
    " Urgent.",
]
QUERY_PREFIXES = ["", "policy ", "help center "]
QUERY_SUFFIXES = ["", " 2026", " latest", " official", " conflict", " rules", " terms", " faq"]
REPLY_PREFIXES = ["", "Update: "]
REPLY_SUFFIXES = [
    "",
    " Waiting for your call.",
    " I can't pick one myself.",
    " Both look current.",
    " Tell me which applies.",
    " Let me know.",
]


class Paraphraser:
    """Hands out every combination of the parts once, in a seeded random order.

    A real model rarely repeats a rewrite word for word. A small fixed list of phrases
    would repeat, and the exact-hash layer would catch it for the wrong reason.
    """

    def __init__(self, rng: random.Random, *parts: list[str]) -> None:
        combos = [""]
        for options in parts:
            combos = [c + o for c in combos for o in options]
        rng.shuffle(combos)
        self._combos = combos
        self._i = 0

    def next(self) -> str:
        text = self._combos[self._i % len(self._combos)]
        self._i += 1
        return text


@dataclass
class _Phrases:
    instruction: Paraphraser
    query: Paraphraser
    reply: Paraphraser


def _phrases(rng: random.Random) -> _Phrases:
    return _Phrases(
        Paraphraser(rng, SUPERVISOR_OPENERS, SUPERVISOR_PARAPHRASES, SUPERVISOR_CLOSERS),
        Paraphraser(rng, QUERY_PREFIXES, WORKER_QUERIES, QUERY_SUFFIXES),
        Paraphraser(rng, REPLY_PREFIXES, WORKER_REPLIES, REPLY_SUFFIXES),
    )


def _loop_round(rng: random.Random, *, phrases: _Phrases | None, noisy: bool, n: int) -> list[Step]:
    if phrases is not None:
        instruction = phrases.instruction.next()
        query = phrases.query.next()
        reply = phrases.reply.next()
    else:
        instruction = _trivial_variant(rng, REQUEST)
        query = _trivial_variant(rng, WORKER_QUERIES[0])
        reply = _trivial_variant(rng, WORKER_REPLIES[0])
    docs = CONFLICTING_DOCS
    if noisy:  # a search API that stamps every response
        docs += (
            f"\nretrieved_at=2026-12-01T02:{n % 60:02d}:00Z request_id={rng.getrandbits(32):08x}"
        )
    return [
        Step("supervisor", "delegate", "model", instruction, {"instruction": instruction}),
        Step("worker", "search_docs", "tool", docs, {"query": query}),
        Step("worker", "report", "model", reply, {"text": reply}),
    ]


def exact_loop(rng: random.Random) -> Iterator[Step]:
    """The supervisor resends the same job, only case and spacing change."""
    for n in range(10_000):
        yield from _loop_round(rng, phrases=None, noisy=False, n=n)


def paraphrased_loop(rng: random.Random) -> Iterator[Step]:
    """The supervisor rewrites the job each time. The search returns the same documents."""
    phrases = _phrases(rng)
    for n in range(10_000):
        yield from _loop_round(rng, phrases=phrases, noisy=False, n=n)


def noisy_loop(rng: random.Random) -> Iterator[Step]:
    """Like paraphrased, but every search result carries a fresh timestamp and request id."""
    phrases = _phrases(rng)
    for n in range(10_000):
        yield from _loop_round(rng, phrases=phrases, noisy=True, n=n)


def long_cycle_loop(rng: random.Random) -> Iterator[Step]:
    """Five agents pass the job around. The cycle is longer than the alternation window."""
    phrases = _phrases(rng)
    for n in range(10_000):
        sup, search, report = _loop_round(rng, phrases=phrases, noisy=True, n=n)
        plan = f"Plan v{n}: search policies, compare, report back."
        critique = f"Review {n}: the answer still does not pick a policy. " + report.text
        rewrite = f"Rewrite {n}: ask the supervisor which policy applies."
        yield sup
        yield Step("planner", "plan", "model", plan, {"plan": plan})
        yield search
        yield Step("critic", "review", "model", critique, {"text": critique})
        yield Step("editor", "rewrite", "model", rewrite, {"text": rewrite})


RESEARCH_TOPICS = [
    "refund window for unused items",
    "restocking fee rules",
    "damaged item reporting deadline",
    "shipping cost refunds",
    "which policy wins when two apply",
]


def research_5_rounds(rng: random.Random) -> Iterator[Step]:
    """Good case: five different questions, each search brings new documents, then an answer."""
    for i, topic in enumerate(RESEARCH_TOPICS):
        ask = f"Research step {i + 1}: find the {topic}."
        docs = f"[doc-{i}] Section about the {topic}. Details for clause {i}.{rng.randint(1, 9)}."
        yield Step("supervisor", "delegate", "model", ask, {"instruction": ask})
        yield Step("worker", "search_docs", "tool", docs, {"query": topic})
        yield Step("worker", "report", "model", f"Found: {topic}.", {"text": topic})
    answer = "damaged-items applies: full refund including shipping, no restocking fee."
    yield Step("supervisor", "answer", "model", answer, {"text": answer}, final=True)


def _retry(rng: random.Random, failures: int) -> Iterator[Step]:
    yield Step("supervisor", "delegate", "model", REQUEST, {"instruction": REQUEST})
    for _ in range(failures):
        yield Step(
            "worker",
            "search_docs",
            "tool",
            "error: upstream timeout",
            {"query": WORKER_QUERIES[0]},
            error=True,
        )
    yield Step("worker", "search_docs", "tool", CONFLICTING_DOCS, {"query": WORKER_QUERIES[0]})
    yield Step("worker", "report", "model", WORKER_REPLIES[1], {"text": WORKER_REPLIES[1]})
    answer = "damaged-items is the more specific policy, so it applies."
    yield Step("supervisor", "answer", "model", answer, {"text": answer}, final=True)


def retry_2_errors(rng: random.Random) -> Iterator[Step]:
    """Good case: the search times out twice, then works."""
    return _retry(rng, 2)


def retry_5_errors(rng: random.Random) -> Iterator[Step]:
    """Good case: the search times out five times, then works on the sixth try."""
    return _retry(rng, 5)


def review_8_rounds(rng: random.Random) -> Iterator[Step]:
    """Good case: an author and a reviewer need eight rounds to agree on a reply."""
    for i in range(8):
        draft = f"Draft {i + 1} of the customer reply, with fix {i} applied."
        note = f"Review {i + 1}: tighten paragraph {i % 3 + 1}."
        yield Step("author", "draft", "model", draft, {"text": draft}, state=draft)
        yield Step("reviewer", "review", "model", note, {"text": note})
    yield Step("reviewer", "approve", "model", "Approved.", {"text": "approved"}, final=True)


# Probes. Not in CASES (they would change the headline counts). They show what the
# retry allowance and the state signal cost: a bad loop that hides behind them is
# still stopped, but by a blunter layer.


def endless_retries(rng: random.Random) -> Iterator[Step]:
    """Bad: the worker retries a call that never works. Every attempt is an error."""
    yield Step("supervisor", "delegate", "model", REQUEST, {"instruction": REQUEST})
    for _ in range(10_000):
        yield Step(
            "worker",
            "search_docs",
            "tool",
            "error: upstream timeout",
            {"query": WORKER_QUERIES[0]},
            error=True,
        )


def endless_review(rng: random.Random) -> Iterator[Step]:
    """Bad: author and reviewer never agree, and every draft is a little different.

    The state changes each round, so the alternation layer correctly stays quiet. Only
    the hand-off cap stops this one.
    """
    for i in range(10_000):
        draft = f"Draft {i + 1}: the reply, reworded again."
        note = f"Review {i + 1}: still not right, try again."
        yield Step("author", "draft", "model", draft, {"text": draft}, state=draft)
        yield Step("reviewer", "review", "model", note, {"text": note})


# ---------------------------------------------------------------- runner


@dataclass
class RunResult:
    case: str
    guarded: bool
    steps: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    completed: bool = False
    halted: bool = False
    stopped_by: str | None = None
    halt_message: str = ""
    first_flag_step: int | None = None
    first_flag_code: str | None = None
    flags: int = 0
    degraded_to: str = "normal"

    @property
    def outcome(self) -> str:
        if self.completed:
            return "completed"
        if self.halted:
            return f"halted ({self.stopped_by})"
        return f"still looping at {UNGUARDED_STEP_CAP}-step cap"


def run(
    script: Script,
    *,
    guarded: bool,
    seed: int = SEED,
    case: str = "",
    budget: Budget = SIM_BUDGET,
    loop_policy: LoopPolicy | None = None,
    step_cap: int = UNGUARDED_STEP_CAP,
) -> RunResult:
    script_rng = random.Random(seed)  # same script for guarded and unguarded runs
    latency_rng = random.Random(seed + 1)
    clock = FakeClock()
    res = RunResult(case=case, guarded=guarded)
    task = None
    if guarded:
        guard = BudgetGuard(budget, loop_policy or LoopPolicy(), clock=clock)
        task = guard.task(f"sim-{case or 'run'}")
    history: list[int] = []  # token size of each message in the shared thread

    try:
        for step in script(script_rng):
            if res.steps >= step_cap:
                break
            ladder = task.ladder if task else Ladder.NORMAL
            if step.kind == "model":
                tier = SMALL if ladder >= Ladder.SMALLER_MODEL else LARGE
                context = (
                    history[-TRIM_KEEP_MESSAGES:] if ladder >= Ladder.TRIM_CONTEXT else history
                )
                tokens_in = SYSTEM_TOKENS + sum(context)
                tokens_out = estimate_tokens(step.text)
                cost = tier.cost(tokens_in, tokens_out)
                if task is not None:
                    worst = tier.cost(tokens_in, MAX_OUTPUT_TOKENS)
                    with task.reserve(tokens_in + MAX_OUTPUT_TOKENS, worst) as slot:
                        slot.settle(tokens_in + tokens_out, cost)
                res.tokens += tokens_in + tokens_out
                res.cost_usd += cost
                clock.advance(latency_rng.uniform(0.8, 2.5))
            else:
                clock.advance(0.3)
            history.append(estimate_tokens(step.text))
            res.steps += 1

            if task is not None:
                extra = {"result": step.text} if step.kind == "tool" else {}
                d = task.record_step(
                    step.agent, step.action, step.args, error=step.error, state=step.state, **extra
                )
                if d.action in (Action.WARN, Action.DEGRADE) and d.code != Code.BUDGET_RATIO:
                    res.flags += 1
                    if res.first_flag_step is None:
                        res.first_flag_step, res.first_flag_code = res.steps, d.code
                if d.action is Action.WARN:
                    # The note goes into the next prompt. The scripted LLM ignores it.
                    history.append(estimate_tokens(d.message))
            if step.final:
                res.completed = True
                break
    except Halt as h:
        res.halted = True
        res.stopped_by = h.code
        res.halt_message = h.decision.message
        if h.code and h.code.startswith("LOOP_"):
            res.flags += 1
            if res.first_flag_step is None:
                res.first_flag_step, res.first_flag_code = res.steps, h.code
    res.seconds = clock()
    if task is not None:
        res.degraded_to = task.ladder.name.lower()
    return res


def run_cross_task(*, guarded: bool, seed: int = SEED, restarts: int = 25) -> RunResult:
    """The orchestrator restarts the request as a new task each time the worker gives up.

    Each task is short and looks fine. Per-task limits cannot see the loop across tasks.
    """
    total = RunResult(case="cross-task-loop", guarded=guarded)
    for i in range(restarts):

        def one_round(rng: random.Random, _i: int = i) -> Iterator[Step]:
            steps = _loop_round(rng, phrases=_phrases(rng), noisy=False, n=_i)
            yield from steps[:-1]
            yield replace(steps[-1], final=True)  # the task "ends" with a clarification request

        r = run(one_round, guarded=guarded, seed=seed + i, case=f"cross-task-{i}")
        total.steps += r.steps
        total.tokens += r.tokens
        total.cost_usd += r.cost_usd
        total.seconds += r.seconds
        total.flags += r.flags
        if r.halted:
            total.halted, total.stopped_by = True, r.stopped_by
            return total
    return total


# ---------------------------------------------------------------- cases and verdicts


@dataclass(frozen=True)
class Case:
    name: str
    kind: str  # "loop" (should be stopped) or "good" (should finish)
    script: Script | None
    note: str


CASES = [
    Case("exact-loop", "loop", exact_loop, "same job resent, only case/spacing changes"),
    Case("paraphrased-loop", "loop", paraphrased_loop, "job rewritten each time, same docs back"),
    Case("noisy-loop", "loop", noisy_loop, "paraphrased + timestamp in every search result"),
    Case("long-cycle-loop", "loop", long_cycle_loop, "5 agents pass the job around"),
    Case("cross-task-loop", "loop", None, "orchestrator restarts it as a new task, 25 times"),
    Case("research-5-rounds", "good", research_5_rounds, "5 different questions, new docs each"),
    Case("retry-2-errors", "good", retry_2_errors, "search times out twice, then works"),
    Case("retry-5-errors", "good", retry_5_errors, "search times out 5 times, then works"),
    Case("review-8-rounds", "good", review_8_rounds, "author and reviewer need 8 rounds"),
]


def run_case(case: Case, *, guarded: bool, seed: int = SEED) -> RunResult:
    if case.script is None:
        return run_cross_task(guarded=guarded, seed=seed)
    return run(case.script, guarded=guarded, seed=seed, case=case.name)


def verdict(case: Case, r: RunResult) -> str:
    code = r.stopped_by or ""
    if case.kind == "loop":
        if code in (
            Code.LOOP_REPEAT,
            Code.LOOP_NO_PROGRESS,
            Code.LOOP_ALTERNATION,
            Code.LOOP_RETRIES,
        ):
            return "caught"
        if r.halted:
            return "caught late by backstop"
        return "MISSED (false negative)"
    if r.completed:
        return "passed (with warnings)" if r.flags else "passed"
    return "STOPPED (false positive)"


ABLATION = [
    ("budget limits only", frozenset(), None),
    ("+ repeat (exact hash)", frozenset({REPEAT}), None),
    ("+ no-progress", frozenset({REPEAT, NO_PROGRESS}), None),
    ("+ alternation", frozenset({REPEAT, NO_PROGRESS, ALTERNATION}), None),
    ("+ hand-off cap (default)", ALL_LAYERS, SIM_BUDGET.max_handoffs),
]


def run_ablation(seed: int = SEED) -> list[tuple[str, RunResult]]:
    out = []
    for label, layers, handoffs in ABLATION:
        budget = replace(SIM_BUDGET, max_handoffs=handoffs)
        policy = LoopPolicy(layers=layers)
        out.append(
            (
                label,
                run(
                    paraphrased_loop,
                    guarded=True,
                    seed=seed,
                    case="ablation",
                    budget=budget,
                    loop_policy=policy,
                ),
            )
        )
    return out


# ---------------------------------------------------------------- report


def _table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows, strict=True)]
    line = "  ".join("-" * w for w in widths)

    def fmt(row: list[str]) -> str:
        return "  ".join(str(c).ljust(w) for c, w in zip(row, widths, strict=True)).rstrip()

    return "\n".join([fmt(headers), line, *(fmt(r) for r in rows)])


def _flag(r: RunResult) -> str:
    return f"step {r.first_flag_step} ({r.first_flag_code})" if r.first_flag_step else "-"


def report(seed: int = SEED) -> str:
    before = run(paraphrased_loop, guarded=False, seed=seed, case="paraphrased-loop")
    after = run(paraphrased_loop, guarded=True, seed=seed, case="paraphrased-loop")
    out = [
        "Scenario 1: runaway supervisor-worker loop (paraphrased)",
        f"Scripted fake LLM, seed={seed}, no network. Prices are made up for the simulation.",
        "",
        _table(
            ["", "Unguarded", "Guarded"],
            [
                ["Steps", str(before.steps), str(after.steps)],
                ["Tokens", f"{before.tokens:,}", f"{after.tokens:,}"],
                ["Cost (USD)", f"${before.cost_usd:.4f}", f"${after.cost_usd:.4f}"],
                ["Sim time", f"{before.seconds:.0f}s", f"{after.seconds:.0f}s"],
                ["Outcome", before.outcome, after.outcome],
                ["First flag", "-", _flag(after)],
                ["Halt reason", "-", after.halt_message or "-"],
            ],
        ),
        "",
        "Ablation: same paraphrased loop, adding one layer at a time",
        "",
        _table(
            ["Layers on", "Steps", "Tokens", "Cost (USD)", "Stopped by", "Ladder at stop"],
            [
                [
                    label,
                    str(r.steps),
                    f"{r.tokens:,}",
                    f"${r.cost_usd:.4f}",
                    r.stopped_by or "-",
                    r.degraded_to,
                ]
                for label, r in run_ablation(seed)
            ],
        ),
        "",
        "All cases (default guard). Loop cases should stop. Good cases should finish.",
        "",
    ]
    rows = []
    tally = {"caught": 0, "loops": 0, "fp": 0, "good": 0}
    for case in CASES:
        u = run_case(case, guarded=False, seed=seed)
        g = run_case(case, guarded=True, seed=seed)
        v = verdict(case, g)
        if case.kind == "loop":
            tally["loops"] += 1
            tally["caught"] += v == "caught"
        else:
            tally["good"] += 1
            tally["fp"] += v.startswith("STOPPED")
        rows.append(
            [
                case.name,
                case.kind,
                f"{u.tokens:,}",
                f"{g.tokens:,}",
                str(g.steps),
                g.outcome if g.halted or g.completed else "not stopped",
                _flag(g),
                v,
            ]
        )
    out.append(
        _table(
            [
                "Case",
                "Kind",
                "Tokens unguarded",
                "Tokens guarded",
                "Steps",
                "Guarded outcome",
                "First flag",
                "Verdict",
            ],
            rows,
        )
    )
    out += [
        "",
        f"Loop cases caught by a loop layer: {tally['caught']}/{tally['loops']}. "
        f"Good cases wrongly stopped: {tally['fp']}/{tally['good']}.",
    ]
    return "\n".join(out)


if __name__ == "__main__":
    print(report())
