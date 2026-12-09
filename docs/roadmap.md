# Roadmap

This is a plan, not a promise. Dates are estimates for a small team working part time. Items marked "if" depend on measurements.

## Where we are now

The budget and loop guard and scenario 1 run, with tests and CI. The guard no longer stops the good cases in scenario 1 (0 of 4 wrongly stopped), but that needs the caller to pass `error=True` and `state=`, and a cross-task loop is still missed. Nothing is on PyPI yet. Validated memory, the idempotency wrapper, and scenarios 2-3 are design only.

## Month 1: Python library and three scenarios

Goal: someone can clone the repo, run one command, and watch three failures happen and then get stopped.

- [x] Repo setup: `pyproject.toml`, `uv`, `Makefile`, `pytest`, CI
- [x] Scripted fake LLM (no API key needed)
- [x] Budget and loop guard: limits, reserve/settle, hierarchy, loop layers, kill switch, degrade ladder (budget state is in memory for now)
- [x] Loop guard: failed retries have their own allowance, and a changing work product breaks a cycle (fixes the two false positives from the first version of scenario 1)
- [ ] SQLite store for budget state
- [ ] Validated memory: claims, quote and value checks, quarantine, append-only log, compaction
- [ ] Idempotency wrapper for tool calls
- [x] Scenario 1: runaway loop
- [ ] Scenario 2: poisoned memory
- [ ] Scenario 3: double charge
- [ ] Before/after tables with false positives and false negatives, checked in CI (done for scenario 1)
- [x] `make demo`
- [ ] Terminal GIF
- [ ] LangGraph adapter
- [ ] Launch post

Exit criteria: all three scenarios run in under 30 seconds each on a laptop, tests pass in CI, and the README has real numbers in place of every "TBD".

## Months 2-3: Use it for real, then open it up

Goal: prove it works outside our own toy cases.

- [ ] Use the library in at least one real HaikoTek project
- [ ] Replay a few anonymized traces from real model runs and report them separately from scripted results
- [ ] Publish to PyPI (check the package name first)
- [ ] OpenAI Agents SDK adapter
- [ ] OpenTelemetry export for guard decisions
- [ ] Optional Redis backend for parallel runs
- [ ] Detect loops across tasks (the `cross-task-loop` case is still missed), and look at ways to spot errors and real progress without asking the caller to pass `error=` and `state=`
- [ ] GitHub Actions eval gate: a change that makes guard results worse cannot merge (first step done: scenario 1 numbers are asserted in tests, so any change to them fails CI until the numbers and docs are updated on purpose)
- [ ] Open benchmark: runner, results format, submission guide
- [ ] Python vs Rust overhead measurement, as described in [benchmarks.md](benchmarks.md), published whatever the result
- [ ] `good first issue` labels and a short contributor guide

Exit criteria: the library runs in a real project, at least one person outside the team has opened an issue or PR, and the overhead measurement is published.

## Later: only if the data says so

- **If** the overhead benchmark meets the decision rule: Rust core behind the same Python API, using PyO3. The Python API does not change.
- **If** teams want to guard agents without changing their code: a sidecar mode that sits between the agent and the model or tools.
- **If** there is demand: a TypeScript SDK.
- More scenarios from the community, such as prompt injection through tool output and tool permission creep.
- More validators for memory, such as better number and date handling.

## What we are not planning

- A hosted service or dashboard
- A new agent framework
- Retrieval or vector search
- A UI

These may change, but they are not on the list today.

## How we will measure whether it worked

After about three months:

- People outside the team have opened issues or PRs.
- People have installed the package.
- At least one real project uses it.
- At least one conversation about agent reliability work started from the repo.

Stars are nice but they are not the goal.
