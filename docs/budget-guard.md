# Budget and loop guard

> Status: first version implemented in `src/agent_failure_lab/budget/` (in-memory budget state, in-memory or SQLite kill switch). Where the code differs from the original design, this page now describes the code. Parts that are still planned are marked as planned.

The budget guard sits inside the orchestrator and enforces limits for each task. It answers two questions before every step: "Can this task afford the next call?" and "Is this task going anywhere?"

## What is a task

A task is one unit of work with a start and an end, for example "handle refund request 4821". All agents and tool calls that work on it share one budget. Every call is tagged with a task id. The guard keeps its state per task.

## Limits

Each task has these limits (`Budget` in the code). Each has a default, and `None` turns a limit off.

| Limit | What it caps |
|-------|--------------|
| `max_tokens` | Total input plus output tokens |
| `max_cost_usd` | Total spend |
| `max_steps` | Number of model calls and tool calls |
| `max_seconds` | Wall-clock time from task start |
| `max_handoffs` | Times control passes between agents (counted when the agent of a step differs from the one before) |
| `max_depth` | How deep child agents can nest |

Wall-clock time matters because an agent waiting on a slow tool can spend little money and still hold up a queue.

## Reserve and settle

A simple check like `if used + cost > limit` has a race. Say a task has 1,000 tokens left, and three parallel calls each cost 600. Each call checks, sees enough room, and goes ahead. The task ends at 1,800.

The fix is to reserve before a call and settle after it:

1. **Reserve.** Before the call, the caller asks for the worst case it might use (for example `max_tokens` for the call). The guard subtracts that from the remaining budget in one atomic step. If there is not enough, the reserve is refused.
2. **Call.** The model or tool runs.
3. **Settle.** After the call, the caller reports real usage. The guard returns the unused part of the reservation to the budget.

If a call crashes and never settles, the full reserved amount is counted as spent. This happens when the `with task.reserve(...)` block exits without `settle`, or when the reservation is older than `reserve_ttl_seconds`. This is the safe choice. It errs on the side of stopping too early rather than overspending. A settle that arrives after expiry is ignored.

A refused reserve raises `BudgetExceeded` and halts the task. Like every halt, it is final for that task.

Today budget state is in memory and protected by one lock per task tree. That is safe across threads in one process, and a property test races many threads on one budget to check it. Planned: a SQLite store (reserve as one transaction) and Redis (a short script) for budgets shared across processes.

## Hierarchy

A parent agent can spawn child agents. Each child gets a slice of the parent's remaining budget:

```
task (50,000 tokens)
├── planner (10,000)
├── worker-a (15,000)
│   └── summarizer (4,000)
└── worker-b (15,000)
```

Rules:

- A child's slice is reserved from the parent when the child starts.
- A child cannot spend more than its slice, even if the parent has more.
- When the child finishes, the unused part goes back to the parent.
- Spending by any child counts toward every ancestor, so the root limit always holds.
- `max_depth` stops runaway spawning.
- Steps taken by a child also count toward every ancestor's `max_steps`.
- A child cannot run past its parent's wall-clock limit.
- If no slice size is given, the child gets all of the parent's remaining tokens and cost. Give an explicit slice if the parent needs to keep working at the same time.

## Loop detection

One check is not enough, because loops come in different shapes. The guard uses layers. Each layer is cheap, and each catches something the others miss.

**Layer 1: exact repeats.** Hash the agent, the action, and the normalized arguments (lowercase, no punctuation, spaces collapsed, keys sorted). If the same hash shows up more than `max_repeats` (3) times in a task, flag it. This catches the simplest loops. It misses a loop where the wording changes each time.

**Layer 2: no progress.** Track a "progress signal" over a sliding window of steps. Examples: new tool results that were not seen before, new items added to a work list, a state field that changed, or a new draft that differs from the last one. If `no_progress_after` (3) steps in a row bring no progress, flag it. This catches loops where the agent rephrases the same query. The default signal is "a result we have not seen before": pass `result=` to `record_step` for tool calls. Steps without a result (most model calls) are neutral. Callers can pass `progress=True/False` to define progress themselves.

**Layer 3: alternation.** Watch the sequence of (agent, action) pairs for repeating cycles such as A-B-A-B or A-B-C-A-B-C. If a cycle of length 2 to `max_cycle_len` (4) repeats `alternation_repeats` (6) times, flag it. This is the supervisor-worker pattern. It works even when the content differs each turn. It only sees the shape, so a long exchange that is really making progress looks the same, unless you tell the guard about the work product: when a step passes a `state=` that has not been seen before (a new draft, a new plan), or `progress=True`, the guard forgets the cycle it was tracking. Without that signal, honest back-and-forth that runs longer than `alternation_repeats` rounds is still flagged.

**Layer 4: failed retries.** Pass `error=True` to `record_step` when a step failed (a timeout, an error result, an exception you caught). A retry is expected to look the same as the last attempt, so a failed step does not count as a repeat, as "no progress", or as part of a cycle. Instead, each (agent, action) pair gets a retry allowance: if it fails more than `max_consecutive_errors` (8) times in a row, flag it as `LOOP_RETRIES`. A success of that same pair resets the count. The arguments are not part of the key, so a loop that changes the query on every failed call is still caught. If you never pass `error=True`, nothing changes: failures are treated like any other step.

**Layer 5: hand-off count.** Cap total hand-offs (`max_handoffs`). This is a blunt backstop for anything the other layers miss. It halts at once, without the warn step. It is also the only thing that stops a loop that keeps changing `state=` on purpose or by accident, for example a draft that is reworded every round and never accepted.

When a layer flags, the guard does not always halt at once. The default is:

1. First flag: warn. The decision message ends with a note for the next prompt ("You repeated this step. Try something different or stop.").
2. Second flag: go one step down the degrade ladder.
3. Third flag: halt.

Each step that raises at least one flag counts as one strike. Strikes do not reset when progress comes back. This is conservative. The thresholds are in `LoopPolicy` (`warn_at`, `degrade_at`, `halt_at`).

## Degrade ladder

When a task is close to a limit, stopping immediately is not always best. The ladder lets it keep going cheaply:

1. **Warn.** Pass the remaining budget to the agent so it can plan.
2. **Smaller model.** At a set ratio of the budget (for example 75%), route new calls to a cheaper model.
3. **Trim context.** Drop old turns and keep pinned facts, to cut input tokens.
4. **Halt.** Stop the task with a clear reason and return a partial result if one exists.

In the code the ladder is a signal, not an action. `task.ladder` is `NORMAL`, `SMALLER_MODEL`, or `TRIM_CONTEXT`, and the caller reads it before each call to pick the model and the context size. The guard moves down the ladder when the tightest limit passes `LadderPolicy.smaller_model_at` (75%) or `trim_context_at` (90%), or on the second loop strike. Halt comes from a limit or the third strike.

## Kill switch

A kill switch lets you stop work from outside the process:

- Per task: stop one run by task id.
- Per scope: stop a whole class of runs (for example one tenant or one agent type).
- Global: stop everything.

State lives in memory (`InMemoryKillSwitch`) or in SQLite (`SQLiteKillSwitch`), which survives restarts and works across processes on one host. Redis is planned. Targets are `task:<id>`, `scope:<name>`, and `global`. Killing a task also stops its children. The guard checks the switch before every reserve and every step. A killed task fails on its next step. It does not interrupt a call that is already running, since that call has already reserved its budget and will settle normally.

## What the guard returns

`record_step` returns a `Decision`: `allow`, `warn`, or `degrade`, with the current ladder level. A halt is raised as an exception (`BudgetExceeded`, `LoopDetected`, or `Killed`, all subclasses of `Halt`), and the exception carries the `Decision`. The reason is a stable code plus a readable message, for example `LOOP_ALTERNATION: cycle [supervisor:delegate -> worker:search_docs -> worker:report] repeated 6x`. Every decision is kept in `task.decisions` and passed to the optional `on_decision` callback, so a halted run can be explained afterwards.

Codes: `BUDGET_TOKENS`, `BUDGET_COST`, `BUDGET_STEPS`, `BUDGET_TIME`, `BUDGET_DEPTH`, `BUDGET_RATIO` (degrade only), `LOOP_REPEAT`, `LOOP_NO_PROGRESS`, `LOOP_ALTERNATION`, `LOOP_RETRIES`, `LOOP_HANDOFFS`, `KILLED`.

## Known limits

We want to be clear about these.

- **Token counts are estimates before a call.** Reserve uses an upper bound, so it is safe but loose. Tight bounds need a tokenizer for the model in use.
- **Cost depends on a price table.** If prices change and the table is old, cost limits are off. Token and step limits do not have this problem.
- **Reserve is conservative.** Large reservations can block parallel calls that would have fit. This is a trade of throughput for safety.
- **Progress detection is a heuristic.** "No progress" can be wrong. A slow but legitimate task can look stuck (false positive). A loop that always produces a new random detail can look busy (false negative). The same goes for `state=`: if the snapshot you pass contains a timestamp or a request id, every step looks new, so pass only the part that is the real work product.
- **Retries and state are only as good as what you pass.** The guard cannot tell by itself that a result is an error or that a draft really improved. If you do not pass `error=True` or `state=`, a retry loop looks like a repeat and a long review looks like a cycle, and the guard can stop a task that was fine.
- **The kill switch does not interrupt running calls.** Use call timeouts for that.
- **Budget state is per process.** Until the SQLite or Redis store lands, two processes working on one task do not share a budget.
- **The guard only sees what you tell it.** If a tool call or an agent bypasses the orchestrator, the guard does not see it.
- **It does not judge answer quality.** A task can stay within budget and still give a bad answer.

[Scenario 1](scenarios/01-runaway-loop.md) reports measured false positives and false negatives for these layers. The other scenarios will do the same when they land.
