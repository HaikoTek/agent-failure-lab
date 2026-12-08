# Concepts

> Status: the budget and loop guard part is implemented (see [budget-guard.md](budget-guard.md)). The memory part is still design only.

This page explains two ideas behind the project:

1. Budget and loop limits must live in the orchestrator, not the gateway.
2. Agent memory should be a set of controlled writes, not a place where the agent can put anything.

## Why guards belong in the orchestrator

Many teams put an LLM gateway in front of their model calls. A gateway is useful. It can log requests, apply rate limits, track spend per key, and switch providers.

But a gateway has a narrow view. It sees one request at a time. It does not know:

- which task the request belongs to
- how many steps that task has taken
- whether the last ten requests were the same request in different words
- whether the supervisor and the worker are passing the same job to each other

Here is a simple example. A supervisor asks a worker to research a refund rule. The worker replies "I need more context." The supervisor rewrites the request and sends it back. The worker asks again. Each call is small. Each call is under the rate limit. The gateway sees a healthy, steady stream of traffic. The loop runs for hours.

The orchestrator is the one place that knows the shape of the whole run. It knows the task, the agents involved, the steps taken, and the hand-offs. So that is where limits can be enforced, and where a loop can be noticed.

This does not replace the gateway. The two do different jobs:

| | Gateway | Orchestrator guard |
|---|---|---|
| Sees | One call | The whole task |
| Good at | Rate limits, key spend, provider routing | Per-task budget, step limits, loop detection, kill switch |
| Cannot do | Tell a loop from busy traffic | Protect other services or other teams' calls |

Use both. If you only have one, a gateway alone will not stop an internal loop.

### What a guard must do

A guard that only logs is not a guard. To count, it has to be able to stop the run. In this project, a guard can:

- **Stop** the task (halt) with a clear reason.
- **Degrade** the task: switch to a smaller model or trim context, then continue.
- **Refuse** a single call that would break a limit, before the call is made.

It must also fail in a known direction. When the guard is unsure, we want a documented default (for example, "halt and ask a human") and not a silent pass.

## Memory as controlled writes

Long-term memory looks like a feature, but it works more like a database that the model can write to. And the model sometimes writes wrong things with total confidence.

If the agent can write anything it likes, three problems show up:

- **Wrong facts get saved.** The agent mixes up a number, drops a "not", or invents a detail. Later runs read it back as truth.
- **Raw facts get overwritten.** A summary replaces the original, and now nobody can check the summary.
- **Nothing is traceable.** When the agent says something odd, you cannot tell where it learned it.

The idea here is to treat memory writes the way you would treat writes from an untrusted client:

1. **The agent proposes, it does not write.** It sends a structured claim: entity, attribute, value.
2. **Every claim cites a source.** It must include a verbatim quote from a stored source document.
3. **The guard checks the claim against the quote.** Not just "are the words similar", but "is the value the same". Numbers, units, dates, and negation are compared.
4. **Doubtful claims go to quarantine.** They are kept for review, and they are not served to the agent as facts.
5. **The log is append-only.** A new claim supersedes an old one. It does not erase it. You can always see what was believed, when, and why.
6. **Raw facts stay raw.** Compaction can shrink conversation history, but it pins the original facts and never rewrites them.

This is close to event sourcing: the current state is a view over an ordered log of events. The benefit is the same too. You can audit it, replay it, and roll it back.

### What this does not solve

Validation checks a claim against a source. It does not check that the source is correct. A wrong document produces a wrong but "valid" memory. Source quality is a separate problem, and we do not claim to fix it.

See [validated-memory.md](validated-memory.md) for the design and its known limits.

## Failures are the product

The scenarios are not demos for show. They are the tests. Each guard is only as good as the failures we can reproduce and measure. That is why every scenario reports false positives (the guard stopped something fine) and false negatives (the guard missed something bad). A guard that never reports its own mistakes is a guard you should not trust.
