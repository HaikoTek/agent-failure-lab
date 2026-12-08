# Contributing

Thanks for taking a look. This project is early. The budget and loop guard and scenario 1 run today. The most useful help right now is real failure stories, review of the design and the guard, and new scenarios.

## Ways to help

- **Tell us about a failure.** If you have seen an agent break in production, open an issue and describe it. Remove anything private. The best reports say what the agent was doing, what went wrong, and how you noticed.
- **Review the design.** Read [docs/budget-guard.md](docs/budget-guard.md) and [docs/validated-memory.md](docs/validated-memory.md). If you see a hole, say so. "This guard would miss X" is a very good issue.
- **Add a scenario.** See below.
- **Fix docs.** Typos, unclear sentences, and wrong claims are all fair game.
- **Code.** The budget guard is in `src/agent_failure_lab/budget/`. Issues labeled `good first issue` will be open for anyone.

Please open an issue before starting a large piece of work, so we can agree on the direction first.

## Adding a scenario

A scenario is a small, runnable failure with a guard and an honest report. Good scenarios are specific and boring. "The agent charged the customer twice" is better than "the agent behaved badly".

Steps:

1. **Open an issue** with a short description of the failure. We will help you decide if it fits.
2. **Copy the template.** Use [docs/scenarios/TEMPLATE.md](docs/scenarios/TEMPLATE.md) and name the file `docs/scenarios/NN-short-name.md`.
3. **Write the story first.** Before any code, write the story, how it fails, and what the guard should do. We review this part first.
4. **Build the simulation.** Put it in `src/agent_failure_lab/scenarios/short_name.py`, give it a `report()` function, and register it in `scenarios/__init__.py` so `make demo SCENARIO=NN-short-name` runs it. See `runaway_loop.py` for an example.
   - Use a scripted fake LLM. No network, no API key.
   - Make it deterministic: fixed seed, no real clock.
   - Include an unguarded run and a guarded run of the same script.
   - Make it finish in under 30 seconds.
5. **Report the metrics from code.** Tables in the docs must be copied from the demo output. Do not type numbers by hand. Add a test (`tests/test_scenario_short_name.py`) that asserts the same numbers, so CI fails if they drift. Use `TBD (measured in CI)` until then.
6. **Add false positive and false negative cases.** At least two of each, with tests. A scenario that only shows the guard winning will not be merged.
7. **Open a pull request.**

### What we look for in review

- Is the failure real? Have you, or someone you know, seen it?
- Is the simulation fair? It must not be rigged so the guard looks good.
- Does the doc say where the guard is wrong?
- Is the writing plain? Short sentences, no hype.

## Writing style

We care about this in docs and in code comments.

- Short sentences. Plain words.
- Say what it does today, not what it might do. Mark planned things as planned.
- No marketing language. No "revolutionary", "game-changing", or "enterprise-grade".
- No numbers without a source or a command that produces them.
- If you are not sure, say you are not sure.

## Code style

- Python 3.11+. The core uses the standard library only. Optional features go in extras.
- Type hints on public functions.
- Tests with `pytest`. Concurrency-sensitive code also gets property tests.
- Formatting and linting use `ruff`. Run `make check` (lint + tests) before opening a PR.
- If your change moves a scenario number, update the test and the docs in the same PR and say why the new number is better.

## Pull requests

- Keep them small and focused.
- Explain what changed and why.
- Add or update tests and docs.
- Be patient. This is a small team.

## Conduct and security

Be kind. See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). For security issues, see [SECURITY.md](SECURITY.md) and do not post them in public issues.

## License

By contributing, you agree that your contribution is licensed under the [Apache License 2.0](LICENSE).
