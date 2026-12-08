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
-----------------  ----  ----------------  --------------  -----  -------------------------  --------------------------  ------------------------
exact-loop         loop  601,679           4,543           12     halted (LOOP_REPEAT)       step 10 (LOOP_REPEAT)       caught
paraphrased-loop   loop  650,694           7,677           17     halted (LOOP_NO_PROGRESS)  step 11 (LOOP_NO_PROGRESS)  caught
noisy-loop         loop  708,180           10,413          20     halted (LOOP_ALTERNATION)  step 18 (LOOP_ALTERNATION)  caught
long-cycle-loop    loop  651,738           74,084          62     halted (LOOP_HANDOFFS)     step 62 (LOOP_HANDOFFS)     caught late by backstop
cross-task-loop    loop  19,094            19,094          75     not stopped                -                           MISSED (false negative)
research-5-rounds  good  4,664             4,664           16     completed                  -                           passed
retry-2-errors     good  1,210             1,210           6      completed                  -                           passed
retry-5-errors     good  1,246             317             7      halted (LOOP_REPEAT)       step 5 (LOOP_REPEAT)        STOPPED (false positive)
review-8-rounds    good  6,719             5,376           14     halted (LOOP_ALTERNATION)  step 12 (LOOP_ALTERNATION)  STOPPED (false positive)

Loop cases caught by a loop layer: 3/5. Good cases wrongly stopped: 2/4.
```

Read the last line with care. This is a tiny, hand-picked set, half of it built to be hard. It is not a real-world catch rate or false positive rate. It shows where each layer breaks.

**False positives (guard stopped a task that was fine):**

- `retry-5-errors`: the search times out five times and works on the sixth try. The repeat and no-progress layers both see the same call and the same error again and again. The guard halts at step 7, right after the call that finally worked. Strikes do not reset when progress comes back. That is a deliberate, conservative choice, and this case shows its cost.
- `review-8-rounds`: an author and a reviewer need eight rounds to agree. The alternation layer only looks at the shape (author, reviewer, author, reviewer) and not the content, so it halts at step 14. Any honest back-and-forth that runs longer than `alternation_repeats` (6) rounds will be flagged.
- Passed, as it should: `research-5-rounds` (five different questions with new documents each time) and `retry-2-errors`. Note that a research task with six or more rounds of the same supervisor-worker shape would hit the alternation layer too.

**False negatives (guard missed or was late on a real loop):**

- `noisy-loop`: the search API stamps every result with a timestamp and request id. The no-progress layer thinks every result is new, so it never fires. The alternation layer still catches it at step 20.
- `long-cycle-loop`: five agents pass the job around. The cycle (5 steps) is longer than the alternation window (`max_cycle_len=4`), the text is paraphrased, and results are noisy, so layers 1-3 all miss. Only the blunt hand-off cap stops it, at step 62 and 74,084 tokens (about 10 times the tokens of the paraphrased loop).
- `cross-task-loop`: the orchestrator gives up and restarts the request as a new task, 25 times. Each task is three steps and looks fine. Per-task limits cannot see this at all. Nothing stopped it.

Each of these cases has a test that asserts its outcome.

## Limits of this scenario

- The fake LLM is scripted. Real models loop in messier ways, and a real model may react to the warning note. Months 2-3 of the [roadmap](../roadmap.md) add replay of anonymized real traces for this reason.
- Token counts are estimates (about 4 characters per token). Prices are made up.
- It measures how fast the guard reacts. It does not measure whether the final answer was good.
- The thresholds (3 repeats, 3 no-progress steps, 6 cycle repeats, 3 strikes) are first guesses, not tuned on real data.

## How to run

```bash
make demo SCENARIO=01-runaway-loop    # or just: make demo
make test                             # includes the eval gate for these numbers
```

Without uv: `make demo PYTHON=python3` (the demo needs no packages).

Code: [`src/agent_failure_lab/scenarios/runaway_loop.py`](../../src/agent_failure_lab/scenarios/runaway_loop.py).
