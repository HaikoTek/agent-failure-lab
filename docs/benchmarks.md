# Benchmarks

> Status: mostly a plan. The first guard-quality results exist for [scenario 1](scenarios/01-runaway-loop.md) (scripted cases only). There are no overhead results yet. This page itself does not contain any numbers, on purpose.

We want two kinds of benchmarks:

1. **Guard quality:** do the guards stop real failures without blocking good work?
2. **Guard overhead:** what does a guard cost, and does the language it is written in matter?

Both need to be reproducible by someone who does not trust us.

## Honesty rules

These apply to every number we publish.

1. **No number without a command.** Each result links to the exact command, commit, and config that produced it.
2. **CI checks the numbers.** Results in docs come from a deterministic run that CI repeats and asserts (the scenario eval-gate tests), not from memory. If CI gets a different number, the build fails.
3. **Report the bad cases.** Every quality table has false positives and false negatives next to the catch rate. A catch rate alone is not shown.
4. **Say what the test set is.** If scenarios are scripted and easy, say so. Do not call a result "production-ready" because a toy test passes.
5. **Fixed seeds and no network.** Guard-quality runs must be deterministic.
6. **Show the spread.** Overhead results show median and tail latency (p50, p95, p99) and the number of runs. Not only the mean.
7. **Name the hardware.** CPU, RAM, OS, and language versions go next to every performance result.
8. **Publish the losses.** If Python is enough, or Rust is slower in some case, we say so.
9. **Old results get dated.** Each result page shows the commit it was run against. Out-of-date numbers are marked.

## Guard quality

### Metrics

For each scenario and each guard layer:

| Metric | Meaning |
|--------|---------|
| Catch rate | Share of bad cases where the guard acted |
| False positive rate | Share of good cases the guard blocked or stopped |
| False negative rate | Share of bad cases the guard missed (1 - catch rate) |
| Time to detect | Steps (or tokens) between the start of the failure and the guard acting |
| Cost avoided | Tokens or money not spent compared with the unguarded run |
| Correct reason | Share of halts where the reported reason matches the real cause |

Time to detect and cost avoided only make sense next to the false positive rate. A guard that halts everything at step 1 has great numbers on those two and is useless.

### Test sets

Each scenario ships three groups of cases:

- **Bad cases:** the failure we are testing for, in several forms (easy, medium, hard).
- **Good cases:** normal work that should pass. Includes cases that look suspicious but are fine.
- **Edge cases:** known weak spots listed in the scenario page.

Once real traces exist (see roadmap), we add anonymized replays alongside the scripted cases and report them separately. Scripted and real results are never mixed in one number.

## Guard overhead

The question: how much time and memory does the guard add to an agent step, and when does the language of the guard matter?

An agent step is usually dominated by waiting on a model. That usually takes hundreds of milliseconds to several seconds. A guard check should take microseconds. We expect that for a normal agent, the guard overhead is too small to notice in any language. We want to measure that, not assume it.

### What we measure

- **Per-call overhead:** time added by `reserve` + `settle` + one loop check, with no model call.
- **Overhead vs a model call:** the same number, shown next to the latency of a real model call (measured separately and reported with its own spread).
- **Throughput under parallelism:** reserve/settle operations per second with 1, 100, and 10,000 concurrent tasks.
- **Correctness under parallelism:** with many threads or processes racing on one budget, total spend never exceeds the limit. This is a pass/fail test, not a speed test.
- **Memory:** resident memory with 1, 100, and 10,000 active tasks.
- **Storage:** in-memory vs SQLite vs Redis, because the store may cost more than the language.

### Implementations to compare

| Implementation | When it exists |
|----------------|----------------|
| Python, standard library only (in-memory) | Month 1 |
| Python with SQLite | Month 1 |
| Python with Redis | Months 2-3 |
| Rust core called from Python (PyO3) | Only if the numbers below say it is worth building |
| Rust sidecar over a local socket | Only after the PyO3 version |

C++ is not on the list. We do not expect it to give anything that Rust does not for this job, and the memory-safety cost under concurrency is higher. If someone wants to contribute a C++ or Go implementation and run it through the same harness, we will accept it.

### Method

- Same API surface and same test harness for every implementation.
- Warm-up runs are discarded.
- Each result is the median of at least N independent runs (N is stated next to the result).
- Run on a fixed CI runner type and on at least one local machine. Both are reported.
- Tail latency is reported with p95 and p99.
- The harness includes a "do nothing" baseline, so we know the measurement floor.

### The decision rule for Rust

We write this down now, before measuring, so that we cannot move the goalposts later.

We build the Rust core only if **at least one** of these holds in our measurements:

- Python guard overhead is a noticeable share (we will fix a number, such as more than 1%) of end-to-end step time in a realistic setup.
- Python cannot keep correctness and throughput at the concurrency real users report needing.
- Python memory per task makes a target scale (for example 10,000 tasks on one host) impractical.

If none of these holds, we stay in Python and we publish that result. A result like "Python is enough up to this scale, and here is where it stops being enough" is a good outcome.

## Open benchmark

The scenarios double as a public benchmark. Anyone should be able to run their guard, framework, or memory layer against them and submit a result.

Planned shape:

- A stable runner interface: your guard implements a small protocol, and the runner feeds it scripted events.
- A results file format (JSON) with the metrics above, the commit, and the environment.
- A results page generated from submitted files. Submissions must include the command to reproduce them.
- New scenarios follow [the template](scenarios/TEMPLATE.md) and must include false positive and false negative cases.

Rules and format will be written when the runner exists. Until then this section is a plan.
