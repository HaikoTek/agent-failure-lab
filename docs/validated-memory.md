# Validated memory

> Status: design. Nothing described here is implemented yet. Field names are examples, not final.

Validated memory is a controlled write path for agent memory. The agent does not write to memory. It proposes a claim, and the guard decides what happens to it.

## Parts

- **Source store.** Raw documents or records, kept as they were received. Each has a `source_id`.
- **Claim.** A structured statement the agent wants to remember.
- **Validator.** Checks a claim against its source.
- **Memory log.** Append-only list of accepted, quarantined, and superseded claims.
- **Compactor.** Shrinks conversation context and pins raw facts.

## Claims

A claim is not free text. It has fields:

```python
Claim(
    entity="enterprise_plan",
    attribute="uptime_sla",
    value="99.9%",
    source_id="doc-sla-v3",
    quote="guarantees 99.9% uptime",
)
```

- `entity` and `attribute` say what the claim is about, so two claims about the same thing can be compared.
- `value` is what the agent says is true.
- `source_id` points to a stored source.
- `quote` is a verbatim piece of that source.

Structure makes checks possible. It is hard to check a paragraph. It is easy to check "uptime_sla = 99.9%".

## Checks

A claim goes through these checks in order. A failure at any step stops the claim.

1. **Source exists.** The `source_id` must be in the source store. A claim that cites a Slack rumor that was never stored is rejected.
2. **Quote is verbatim.** The `quote` must appear in the source text. Whitespace and case are normalized. Nothing else is. If the agent paraphrased, the quote check fails.
3. **Value appears in the quote.** The claim's `value` must be supported by the quote, using value-level checks below.
4. **Conflict check.** If an active claim exists for the same entity and attribute, note it. It is not an error. It triggers a supersede (see below), or quarantine if the new claim comes from a weaker source.

### Value-level checks

Word overlap is not enough. "Enterprise SLA guarantees 100% uptime and a 5 minute response on weekends" shares most of its words with "Enterprise SLA guarantees 99.9% uptime and a response within 1 hour." A similarity score would pass it. The important parts, 100% and 5 minutes and weekends, are exactly the parts that are wrong.

So the validator extracts typed values from both the claim and the quote, and compares them:

- **Numbers.** `99.9` is not `100`. Compare after normalizing separators and formats (`1,000` vs `1000`).
- **Units.** `1 hour` is `60 minutes`. `1 hour` is not `1 minute`. Convert within a unit family, and reject mixed families.
- **Dates and times.** Normalize formats, compare as dates.
- **Negation.** "does not include" and "includes" are opposites. Flag claims where negation words on one side don't match the other.
- **Qualifiers.** Words like "only", "except", "at least", "up to", "on weekends". If the claim adds a qualifier that the quote does not contain, flag it.

A claim passes when every typed value in the claim is found in the quote with the same meaning, and the claim adds no qualifier that the quote lacks.

## Quarantine

Not every failure is clear. A claim that fails a check goes to quarantine, with a reason, instead of being thrown away. Examples:

- the quote is not verbatim, but is close
- the value matches, but the claim adds a qualifier
- the claim conflicts with an active claim from a stronger source

Quarantined claims are:

- stored in the log with status `quarantined`
- not returned to the agent as facts
- available for human review through a simple API (accept, reject)

A claim that fails the source or quote checks outright (source missing, quote not in the source at all) is `rejected`, and also logged.

## Append-only log with supersede

Memory is a log. Rows are never updated or deleted. Each row has:

- a claim id and a sequence number
- the claim fields
- a status: `active`, `quarantined`, `rejected`, or `superseded`
- the time and a reason
- `supersedes`: the id of the claim it replaces, if any

When a new valid claim covers the same entity and attribute as an active claim, the guard appends the new one as `active` and appends a status event marking the old one `superseded`. The old row's content stays as it was. "What does the agent believe now?" is a view over the log. "What did it believe last Tuesday?" is the same view cut at a time.

With SQLite this is one table with insert-only access in code, and a trigger that blocks `UPDATE` and `DELETE` on claim content. Status changes are separate event rows.

## Compaction

Long runs need shorter context. The compactor can shrink old conversation turns into a summary. It follows two rules:

1. **Raw facts are pinned.** Active claims and their quotes that matter for the task are copied into the compacted context as they were. They are never summarized.
2. **Summaries are not memory.** A summary is for the prompt. It is not written to long-term memory. If the agent wants to remember something from a summary, it has to go through the claim path with a source quote.

The compactor output has three parts: a short summary of older turns, the pinned facts (with `source_id`), and the most recent turns as they were.

## Known limits

- **We check the quote against the source, not the source against the world.** A wrong source gives a wrong, valid memory.
- **Typed value extraction is rule-based and will miss things.** Written numbers ("ninety-nine point nine"), unusual units, locale formats, and complex sentences can slip through. These are false negatives. We will measure and list them.
- **Strict checks reject good claims.** A correct claim that needs a small inference ("1 hour" to "within 60 minutes") may be quarantined if the unit rules do not cover it. This costs review time.
- **Negation and qualifier detection is shallow.** It uses word lists and patterns, not full language understanding. Clever phrasing can pass.
- **The agent can pick a true but irrelevant quote.** The claim checks out against the quote, but the quote does not answer the question. We do not catch this.
- **Review takes people.** Quarantine only helps if someone looks at it.
- **No semantic search yet.** This design is about writes. Retrieval is out of scope for now.
