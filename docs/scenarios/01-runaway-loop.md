# Scenario 1: Runaway supervisor-worker loop

> Status: runnable. All numbers on this page come from `make demo` (seed 7, scripted fake LLM, no network). The tests in `tests/test_scenario_runaway_loop.py` assert the same numbers, so CI fails if they change.

## The story

A support agent system has two agents. The supervisor splits a customer request into jobs. The worker does a job and reports back.

A customer asks about refund rules for a damaged item in a partly used order. The supervisor asks the worker to look up the rule. The worker searches, finds two documents that disagree, and replies: "Need clarification on which policy applies."

The supervisor does not know the answer either. It rewrites the job: "Please clarify which refund policy applies to damaged items." The worker searches again, gets the same two documents, and gives the same reply.

This keeps going. Each message is a little different, each call is well under the gateway's rate limit, and nobody is watching. By morning the task has used a few hundred thousand tokens and has produced nothing.

## How it fails

- The gateway sees normal traffic from one key.
- An exact-hash check does not fire, because the supervisor rewrites the request each time.
- There is no step limit in the orchestrator, or it is set so high that it does not matter.
- The model never decides to stop, because from its side each turn is a reasonable thing to do.

## How the simulation works

Each round has three steps: the supervisor delegates (model call), the worker searches (tool call), and the worker reports (model call). All agents share one message thread, so every model call sends the whole history again. That is why the cost of a loop grows faster than the number of steps.

The supervisor's rewrites, the worker's queries, and the worker's replies are built from parts (opener, core sentence, closer) and handed out in a seeded random order, so no text repeats word for word within the run. A small fixed list of phrases would repeat, and the exact-hash layer would catch the loop for the wrong reason.

Prices are made up for the simulation ("large" model: $3 / $15 per million input / output tokens; "small": $0.25 / $1.25). They are only meant to be in a believable range.

**Unguarded run.** No guard. The run is cut at 200 steps only so the demo ends.

**Guarded run.** The default guard, with a loose per-task budget (300,000 tokens, $1.00, 150 steps, 1,800 seconds, 60 hand-offs), so the loop layers have to do the work.

What happened in the guarded run:

1. Step 11: the **no-progress** layer flags. The last three searches returned documents it had already seen. The guard warns (a note is added to the next prompt; the scripted LLM ignores it, a real model might not).
2. Step 14: it flags again. The guard moves down the **degrade ladder** to a smaller model.
3. Step 17: third flag. The task halts with `LOOP_NO_PROGRESS`.

The **alternation** layer would have fired at step 18. It did not get the chance. The **budget limits** were never reached.

## Results

```
             Unguarded                      Guarded
-----------  -----------------------------  -------------------------------------------
Steps        200                            17
Tokens       650,694                        7,677
Cost (USD)   $1.9921                        $0.0201
Sim time     232s                           19s
Outcome      still looping at 200-step cap  halted (LOOP_NO_PROGRESS)
First flag   -                              step 11 (LOOP_NO_PROGRESS)
Halt reason  -                              5 result steps in a row brought nothing new
```

| Metric | Unguarded | Guarded |
|--------|-----------|---------|
| Tokens used at stop | 650,694 (cut at 200 steps, still looping) | 7,677 |
| Cost at stop | $1.9921 | $0.0201 |
| Steps at stop | 200 | 17 |
| Steps until the loop is detected | n/a | 11 (first flag), 17 (halt) |
| Which layer fired first | n/a | no-progress |
| Halt reason is correct | n/a | yes (`LOOP_NO_PROGRESS`) |

The scripted LLM is deterministic, so these numbers are the same on every run. That is a feature for tests and a limit for realism (see below).

### Ablation

Same paraphrased loop, adding one layer at a time:

```
Layers on                 Steps  Tokens   Cost (USD)  Stopped by        Ladder at stop
------------------------  -----  -------  ----------  ----------------  --------------
budget limits only        150    283,624  $0.6889     BUDGET_STEPS      trim_context
+ repeat (exact hash)     150    283,624  $0.6889     BUDGET_STEPS      trim_context
+ no-progress             17     7,677    $0.0201     LOOP_NO_PROGRESS  smaller_model
+ alternation             17     7,677    $0.0201     LOOP_NO_PROGRESS  smaller_model
+ hand-off cap (default)  17     7,677    $0.0201     LOOP_NO_PROGRESS  smaller_model
```

- With budget limits only, the degrade ladder kicks in: a smaller model from step 113 (the tightest limit passed 75%), trimmed context from step 127 (passed 90%). Then the step limit stops the run at 150. It works, but late, and at about 37 times the tokens of the guarded run.
- The exact-hash layer adds nothing here. The text never repeats, so it never fires.
- The no-progress layer is the one that catches this loop.

## Where the guard can be wrong

The demo runs nine cases with the default guard. Four are good tasks that should finish. Two of those are hard on purpose: they look like loops but are not.

```
Case               Kind  Tokens unguarded  Tokens guarded  Steps  Guarded outcome            First flag                  Verdict
-----------------  ----  ----------------  --------------  -----  -------------------------  --------------------------  -----------------------
exact-loop         loop  601,679           4,543           12     halted (LOOP_REPEAT)       step 10 (LOOP_REPEAT)       caught
paraphrased-loop   loop  650,694           7,677           17     halted (LOOP_NO_PROGRESS)  step 11 (LOOP_NO_PROGRESS)  caught
noisy-loop         loop  708,180           10,413          20     halted (LOOP_ALTERNATION)  step 18 (LOOP_ALTERNATION)  caught
long-cycle-loop    loop  651,738           74,084          62     halted (LOOP_HANDOFFS)     step 62 (LOOP_HANDOFFS)     caught late by backstop
cross-task-loop    loop  19,094            19,094          75     not stopped                -                           MISSED (false negative)
research-5-rounds  good  4,664             4,664           16     completed                  -                           passed
retry-2-errors     good  1,210             1,210           6      completed                  -                           passed
retry-5-errors     good  1,246             1,246           9      completed                  -                           passed
review-8-rounds    good  6,719             6,719           17     completed                  -                           passed

Loop cases caught by a loop layer: 3/5. Good cases wrongly stopped: 0/4.
```

Read the last line with care. This is a tiny, hand-picked set, half of it built to be hard. It is not a real-world catch rate or false positive rate. It shows where each layer breaks. Zero wrong stops here means these four cases pass, not that the guard never stops good work.

**False positives that were fixed (and how):**

The first version of the guard stopped two of the four good tasks. Both had the same cause: the guard judged the *shape* of the steps and ignored what the steps did.

- `retry-5-errors` (the search times out five times and works on the sixth try). The repeat layer counted the sixth identical call as a loop, because a retry is by definition the same call again. It halted at step 7, right after the call that finally worked. Now the step is marked `error=True`. A failed step is not a repeat, not "no progress", and not part of a cycle. It has its own allowance instead: `max_consecutive_errors` (8) failures in a row for the same agent and action.
- `review-8-rounds` (an author and a reviewer need eight rounds to agree). The alternation layer saw author, reviewer, author, reviewer and flagged it on round 6, even though every draft was different. Now the author step passes `state=draft`. A draft that has not been seen before counts as progress and the layer forgets the cycle it was tracking.

Both fixes need the caller to say something (`error=True`, `state=`). The guard cannot know that a result is an error or that a draft got better. The demo scenario passes both. If your code does not, you get the old behavior for those steps.

**What is still wrong with these fixes:**

- A good exchange with no `state=` and no `progress=` is still flagged once it runs longer than `alternation_repeats` (6) rounds. `research-5-rounds` passes only because it has five rounds. A research task with six or more rounds of the same supervisor-worker shape would be flagged unless it reports progress. There is a test that pins this down.
- A bad loop can hide behind `state=`. the tests include a probe where author and reviewer never agree and every draft is reworded. The state changes each round, so the alternation layer stays quiet by design. Only the hand-off cap stops it: step 62 and 37,138 tokens, against 17 steps for the paraphrased loop. If the snapshot you pass contains a timestamp, it will look like progress every time.
- A bad loop of pure failures is still stopped, but later than before. With `error=True` and nothing else going on, the retries layer needs 9 failures to flag and 11 to halt (probe: 12 steps in total, including the first delegate step). That is the price of allowing 8 retries.
- Passing the wrong `error=True` (marking a step as failed when it just returned something useless) turns off the repeat and no-progress layers for that step. Keep it for real failures.

**Passed, as it should:** `research-5-rounds` (five different questions with new documents each time), `retry-2-errors`, and the two fixed cases above, with no warnings.

**False negatives (guard missed or was late on a real loop):**

- `noisy-loop`: the search API stamps every result with a timestamp and request id. The no-progress layer thinks every result is new, so it never fires. The alternation layer still catches it at step 20.
- `long-cycle-loop`: five agents pass the job around. The cycle (5 steps) is longer than the alternation window (`max_cycle_len=4`), the text is paraphrased, and results are noisy, so layers 1-3 all miss. Only the blunt hand-off cap stops it, at step 62 and 74,084 tokens (about 10 times the tokens of the paraphrased loop).
- `cross-task-loop`: the orchestrator gives up and restarts the request as a new task, 25 times. Each task is three steps and looks fine. Per-task limits cannot see this at all. Nothing stopped it. This is a known gap, not something this version tries to fix.

Each of these cases has a test that asserts its outcome.

## Limits of this scenario

- The fake LLM is scripted. Real models loop in messier ways, and a real model may react to the warning note. Months 2-3 of the [roadmap](../roadmap.md) add replay of anonymized real traces for this reason.
- Token counts are estimates (about 4 characters per token). Prices are made up.
- It measures how fast the guard reacts. It does not measure whether the final answer was good.
- The thresholds (3 repeats, 3 no-progress steps, 6 cycle repeats, 8 retries, 3 strikes) are first guesses, not tuned on real data.
- The good cases that were fixed (`retry-5-errors`, `review-8-rounds`) were the ones that exposed the problem. We fixed the cause, not the thresholds, but a fix tested on the case that found the bug is weaker evidence than a fix tested on traces nobody has seen yet. That is what the real-trace replay on the roadmap is for.

## How to run

```bash
make demo SCENARIO=01-runaway-loop    # or just: make demo
make test                             # includes the eval gate for these numbers
```

Without uv: `make demo PYTHON=python3` (the demo needs no packages).

Code: [`src/agent_failure_lab/scenarios/runaway_loop.py`](../../src/agent_failure_lab/scenarios/runaway_loop.py).
