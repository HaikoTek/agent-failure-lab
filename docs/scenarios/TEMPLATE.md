# Scenario N: Short name of the failure

> Status: planned | in progress | runnable
>
> Result numbers are TBD until CI produces them. Do not write numbers by hand.

## The story

A short, concrete story, in 3-6 short paragraphs. Use a made-up but believable case. Name the agents and the tools. Say what the user wanted and what went wrong. Keep it plain.

## How it fails

A bullet list of the causes. Why does the failure get past the usual checks (gateway, tests, logs)?

## How the guard helps

Describe two runs of the same scripted conversation.

**Unguarded run.** What happens with no guard.

**Guarded run.** Which guard or guard layer is on, what it should catch, and what the run looks like after.

If there is more than one layer, say which fires first and why.

## What we measure

A table. Use `TBD (measured in CI)` for every number until CI has real results.

| Metric | Unguarded | Guarded |
|--------|-----------|---------|
| Example metric | TBD (measured in CI) | TBD (measured in CI) |

## Where the guard can be wrong

This section is required. A scenario without it will not be merged.

**False positives (guard blocks something fine):**

- At least two real cases. Add a test for each.

**False negatives (guard misses something bad):**

- At least two real cases. Add a test for each.

## Limits of this scenario

What the fake LLM, fake tools, or test data cannot show. What a real run might do differently.

## How to run

```bash
make demo SCENARIO=NN-short-name
```

## Checklist for authors

- [ ] Runs offline with no API key
- [ ] Uses a scripted fake LLM and is fully deterministic (fixed seed, no clock, no network)
- [ ] Has an unguarded run and a guarded run
- [ ] Reports the metrics above, produced by code
- [ ] Includes test cases for false positives and false negatives
- [ ] Finishes in under 30 seconds
- [ ] Written in plain English
