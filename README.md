# agent-failure-lab

Your gateway can rate-limit every single call and still miss an agent loop that burns your budget overnight.

agent-failure-lab is a small guard library for AI agents. It comes with a "failure lab": runnable scenarios that break agents in the ways production usually breaks them, then show what changes when a guard is on.

> **Status: early, work in progress.** The budget and loop guard and scenario 1 run today. Validated memory, the idempotency wrapper, and scenarios 2-3 are still design only. See [Status](#status) and [docs/roadmap.md](docs/roadmap.md).

<!-- TODO: replace with a 20-30 second terminal GIF of `make demo` (unguarded vs guarded run) -->
<p align="center"><em>Demo GIF coming soon. Until then, run <code>make demo</code>.</em></p>

## Quick start

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/). No API key, no network.

```bash
git clone https://github.com/HaikoTek/agent-failure-lab
cd agent-failure-lab
make demo    # scenario 1: unguarded vs guarded, runs in about a second
make test    # unit tests, plus the eval gate for the scenario numbers
```

No uv? `make demo PYTHON=python3` works too. The core uses only the standard library.

## Why this exists

Most agent diagrams focus on the model and the framework. The things that hurt in production sit around them:

- A supervisor and a worker call each other in a loop. Every call looks fine to the gateway. The bill keeps growing.
- An agent writes a wrong fact into long-term memory. Next week it repeats that fact with full confidence.
- A tool call times out, the agent retries, and the customer is charged twice.

These are not model problems. They are control problems, and the control has to sit in the orchestrator, where the loop actually runs. A gateway only sees one call at a time. It cannot see the whole loop.

We want to make these failures easy to reproduce, easy to understand, and easy to test against.

## What's inside

Two main guards, one small tool wrapper, and the scenarios that test them.

**1. Budget and loop guard.** Limits on tokens, cost, steps, and wall-clock time for each task. Budgets are reserved before a call and settled after it, so parallel calls cannot overshoot. Child agents get a slice of the parent's budget. Loop detection goes beyond exact repeats: it also catches no-progress runs and A-B-A-B hand-offs. There is a kill switch, and a degrade ladder (smaller model, then trimmed context, then halt). [Design notes](docs/budget-guard.md).

**2. Validated memory.** An agent proposes a claim. The claim must carry a verbatim quote from a source. The guard checks the value against that quote (numbers, units, dates, negation) before anything is saved. Doubtful claims go to quarantine. The log is append-only: new claims supersede old ones, and raw facts are never overwritten. Compaction keeps raw facts pinned. [Design notes](docs/validated-memory.md).

**3. Idempotency wrapper.** A thin layer around tool calls that have side effects (charges, emails, writes). A retry reuses the same idempotency key, so a timeout does not turn into a double charge.

**4. Failure scenarios.** Each one runs offline with a scripted fake LLM, so you do not need an API key. Each has an unguarded run, a guarded run, and a before/after table. Each also reports where the guard itself is wrong, with false positives and false negatives.

## The first three scenarios

| # | Scenario | Symptom | Guard | Result |
|---|----------|---------|-------|--------|
| 1 | [Runaway loop](docs/scenarios/01-runaway-loop.md) | A supervisor and a worker keep handing the same task back and forth, and tokens burn | Budget and loop guard | Paraphrased loop: 650,694 tokens unguarded (still looping at a 200-step cap) vs 7,677 guarded (halted at step 17, `LOOP_NO_PROGRESS`). Of 9 test cases: 1 loop missed, 1 caught late, 0 of 4 good tasks wrongly stopped. |
| 2 | [Poisoned memory](docs/scenarios/02-poisoned-memory.md) | The agent saves a wrong fact ("100% uptime" when the source says 99.9%) | Validated memory | TBD (measured in CI) |
| 3 | [Double charge](docs/scenarios/03-double-charge.md) | A tool call times out, the agent retries, and the customer pays twice | Idempotency wrapper for tool calls | TBD (measured in CI) |

Scenario 1 numbers come from a scripted, seeded simulation (`make demo`), and the tests assert them, so CI fails if they change. The good-task set is tiny and half of it is hard on purpose, and "0 of 4 wrongly stopped" does not mean zero false positives in real use (a long back-and-forth with no `state=` is still flagged, see the scenario page), so read the error counts as "where it breaks", not as a real-world rate. Scenarios 2 and 3 show TBD until they run. We would rather show an empty cell than a guess.

## API

The budget guard API below works today. The memory API is still a design sketch. Names may change before 1.0.

### Budget and loop guard (works today)

```python
from agent_failure_lab.budget import Budget, BudgetGuard, Halt, Ladder

guard = BudgetGuard(
    Budget(
        max_tokens=50_000,
        max_cost_usd=0.50,
        max_steps=25,
        max_seconds=120,
    )
)

with guard.task("refund-4821") as task:
    while not done:
        # Reserve the worst case before the call, settle with real usage after.
        with task.reserve(tokens=4_000, cost_usd=0.04) as slot:
            reply = call_model(messages)
            slot.settle(tokens=reply.usage.total, cost_usd=reply.cost)

        # Pass tool output as `result`: a result seen before counts as "no progress".
        # If the step failed, add `error=True`: a retry is not a loop, and it has its own cap.
        # If the agents work on a draft or a plan, add `state=draft` so real edits count as progress.
        decision = task.record_step(agent="worker", action="search_docs", args=args, result=docs)
        # Returns allow / warn / degrade. Raises Halt on: budget spent, no progress,
        # A-B-A-B loop, too many failed retries, too many hand-offs, or kill switch.
        if task.ladder >= Ladder.SMALLER_MODEL:
            model = "small"  # the degrade ladder is a signal; you choose what it means

        # Child agents get a slice of the parent's budget.
        with task.child("summarizer", max_tokens=8_000) as child:
            ...
```

For a durable kill switch, pass `kill_switch=SQLiteKillSwitch("kill.sqlite")` to `BudgetGuard` and call `kill("task:refund-4821")` from any process on the same host.

### Validated memory (planned, not implemented)

```python
from agent_failure_lab.memory import Claim, MemoryStore

store = MemoryStore("memory.sqlite")

store.add_source(
    "doc-sla-v3",
    "Enterprise SLA guarantees 99.9% uptime and a response within 1 hour for P1 incidents.",
)

result = store.propose(
    Claim(
        entity="enterprise_plan",
        attribute="uptime_sla",
        value="100%",
        source_id="doc-sla-v3",
        quote="guarantees 99.9% uptime",
    )
)

print(result.status)   # "quarantined"
print(result.reason)   # "value 100% does not match source value 99.9%"
```

## Status

| Area | State |
|------|-------|
| Design docs | Written (this repo) |
| Budget and loop guard | First version works (in-memory budget, in-memory or SQLite kill switch) |
| SQLite / Redis budget store | Planned |
| Validated memory | Planned |
| Idempotency wrapper | Planned |
| Scenario 1 (runaway loop) | Runs, with numbers |
| Scenarios 2-3 | Planned |
| `make demo` | Works (scenario 1) |
| Demo GIF | Coming soon |
| LangGraph adapter | Planned |
| OpenAI Agents SDK adapter | Planned |
| OpenTelemetry export | Planned |
| Open benchmark | Planned |
| GitHub Actions CI and eval gate | Tests on Python 3.11-3.13; scenario 1 numbers are asserted |
| Rust core | Only if benchmarks show a need |

The core is Python 3.11+ and uses the standard library only. SQLite is used for the durable kill switch today and is planned for budget state. Redis will be an optional extra for parallel runs.

## Project layout

```
src/agent_failure_lab/
  budget/        budget and loop guard: limits, reserve/settle, children, loop layers, kill switch
  fakellm.py     fake clock, token estimate, made-up price table for simulations
  scenarios/     runnable failure scenarios (runaway_loop.py is scenario 1)
tests/           unit tests and the scenario eval gate
docs/            design notes and scenario write-ups
```

## Roadmap

- **Month 1:** Python library, the three scenarios, `make demo`, a terminal GIF, a LangGraph adapter.
- **Months 2-3:** Use it in at least one real project. Publish to PyPI. Open the benchmark so others can submit scenarios and guards. Publish an honest Python vs Rust overhead measurement.
- **Later:** A Rust core behind the same Python API, but only if the measurements say it is worth it. After that, a sidecar mode and a TypeScript SDK.

Details and exit criteria are in [docs/roadmap.md](docs/roadmap.md).

## Documentation

- [Concepts](docs/concepts.md): why the guards live in the orchestrator, and why memory writes must be controlled
- [Budget and loop guard](docs/budget-guard.md)
- [Validated memory](docs/validated-memory.md)
- Scenarios: [runaway loop](docs/scenarios/01-runaway-loop.md), [poisoned memory](docs/scenarios/02-poisoned-memory.md), [double charge](docs/scenarios/03-double-charge.md)
- [Benchmarks](docs/benchmarks.md)
- [Roadmap](docs/roadmap.md)

## Contributing

Ideas and new failure scenarios are welcome, even this early. If you have seen an agent fail in a way we have not listed, open an issue and tell us what happened. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to add a scenario.

## Acknowledgements

This project started from a discussion under a LinkedIn post by Gaurav Pandey about production agent architecture. One point stuck: gateway rate limits do not stop a supervisor-worker loop from burning cost inside the system. The ideas here grew from that thread. The diagrams and code in this repo are our own.

## Built by HaikoTek

agent-failure-lab is built by [HaikoTek](https://haikotek.com), an engineering studio in Saigon, Vietnam.

## License

[Apache-2.0](LICENSE). Copyright 2026 HaikoTek.
