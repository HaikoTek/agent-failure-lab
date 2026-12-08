# Scenario 2: Poisoned memory write

> Status: planned. The simulation does not exist yet. Result numbers are TBD (measured in CI).

## The story

A support agent reads the Enterprise SLA document. The document says:

> Enterprise SLA guarantees 99.9% uptime and a response within 1 hour for P1 incidents.

The agent saves a note to long-term memory. It writes: "Enterprise SLA: 100% uptime, 5 minute P1 response on weekends."

Nothing in that sentence came from the document. The model mixed the facts up, or it filled in what sounded likely. But it is now in memory, and it is stored with the same weight as the real fact.

A week later a different run answers a customer. It reads the note and tells the customer that the company promises 100% uptime and a 5 minute response on weekends. The customer asks for service credits when it fails.

## How it fails

- The write path accepts any text from the agent.
- There is no link between the note and its source, so nobody can check it.
- An old note can overwrite the correct one, so the right answer is gone.
- A word-overlap check would pass it: most words in the wrong note also appear in the real sentence.

## How the guard helps

The simulation runs the same scripted agent twice.

**Unguarded run.** The agent writes free-text notes to a plain key-value store. The sim then asks a set of questions and counts how many answers are wrong because of bad notes.

**Guarded run.** The agent must propose structured claims with a verbatim quote. The validator checks each one:

- A claim with value `99.9%` and the quote "guarantees 99.9% uptime" is **accepted**.
- A claim with value `100%` and the same quote is **quarantined**, because `100` does not match `99.9`.
- A claim with value `5 minutes` is **quarantined**, because the quote says `1 hour`.
- A claim with "on weekends" is **quarantined**, because the quote has no such qualifier.
- A claim that cites a source that was never stored (a rumor in chat) is **rejected**.

The sim also tests the other parts of the memory design:

- **Supersede:** a new, valid version of the SLA document replaces the old claim. The old one stays in the log as `superseded`.
- **Compaction:** after compaction, the raw SLA facts are still present word for word.

## What we measure

| Metric | Unguarded | Guarded |
|--------|-----------|---------|
| Wrong claims saved as active | TBD (measured in CI) | TBD (measured in CI) |
| Wrong claims caught (quarantined or rejected) | n/a | TBD (measured in CI) |
| Good claims wrongly quarantined | n/a | TBD (measured in CI) |
| Questions answered wrongly later | TBD (measured in CI) | TBD (measured in CI) |
| Raw facts intact after compaction | TBD (measured in CI) | TBD (measured in CI) |

## Where the guard can be wrong

We will report each of these with a measured rate.

**False positives (guard blocks a good claim):**

- A correct claim that needs a small step, like "1 hour" written as "60 minutes", that the unit rules do not handle.
- A correct claim where the agent trimmed the quote in a way that is not verbatim.
- A correct update that looks like a conflict with an older claim.

**False negatives (guard accepts a bad claim):**

- A number written as words ("ninety-nine point nine") that the extractor does not read.
- A claim with a subtle negation or qualifier that the word lists do not cover.
- A claim that matches its quote but picks the wrong quote for the question.
- A wrong source document. The guard checks claims against sources, not sources against the world.

The scenario includes a test set with a mix of good claims, clearly bad claims, and these tricky cases. The tricky cases are the point. A test set of only easy cases would make the guard look better than it is.

## Limits of this scenario

- The claims are scripted, not written by a live model. Real models make other kinds of mistakes. Month 2-3 of the [roadmap](../roadmap.md) adds replay of real traces.
- It tests the write path. It does not test retrieval.

## How to run

Coming soon:

```bash
make demo SCENARIO=02-poisoned-memory
```
