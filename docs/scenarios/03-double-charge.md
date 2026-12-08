# Scenario 3: Tool timeout, retry, and a double charge

> Status: planned. The simulation does not exist yet. Result numbers are TBD (measured in CI).

## The story

A billing agent has a tool called `charge_customer`. A customer asks to renew a plan. The agent calls the tool with the amount and the customer id.

The payment service takes the request and charges the card. But the response is slow, and the tool client times out after 10 seconds. The agent sees an error: "timeout". It does not know the charge went through.

The agent does the reasonable thing and retries. The payment service sees a second request and charges the card again.

The customer is charged twice. The agent then tells them the renewal went fine.

## How it fails

- A timeout does not mean the call failed. It only means no answer came back in time.
- The tool has no way to say "this is the same request as before".
- The agent framework retries on error by default, and the model may also decide to retry by itself.
- Logging shows two valid, separate calls.

## How the guard helps

The guard here is a thin wrapper around tool calls. It is the third, smaller piece of the library, next to the budget guard and validated memory.

The wrapper does these things:

1. **Creates an idempotency key** for each logical action. The key comes from the task id and a hash of the action and its arguments, not from the attempt. A retry of the same action gets the same key.
2. **Records the call** before sending it (state: `in_flight`) in SQLite.
3. **Passes the key** to the tool. If the downstream service supports idempotency keys, it uses them.
4. **Records the outcome** (`succeeded`, `failed`) when the call returns.
5. **On retry**, looks up the key first:
   - `succeeded`: return the saved result and do not call the tool.
   - `in_flight` (we do not know): do not call again blindly. Ask the tool's status endpoint if there is one, or halt for review.
   - `failed` with a safe-to-retry error: retry with the same key.

Tools are marked as `safe_to_retry` (reads) or `side_effect` (charges, emails, writes). Only `side_effect` tools get this treatment.

The simulation runs the same scripted conversation twice:

**Unguarded run.** The fake payment service charges on every request. The timeout happens once. The agent retries. The sim counts charges.

**Guarded run.** The wrapper sends the same idempotency key on the retry. The fake payment service honors it, so the charge happens once. The sim also tests the case where the service does *not* honor keys, to show what the wrapper can and cannot do.

## What we measure

| Metric | Unguarded | Guarded |
|--------|-----------|---------|
| Charges per logical action | TBD (measured in CI) | TBD (measured in CI) |
| Duplicate side effects | TBD (measured in CI) | TBD (measured in CI) |
| Extra tool calls from retries | TBD (measured in CI) | TBD (measured in CI) |
| Cases sent to review instead of auto-retried | n/a | TBD (measured in CI) |

## Where the guard can be wrong

We will report each of these.

**False positives (guard blocks a retry that was needed):**

- The first call really failed, but the record says `in_flight` because the process crashed. The wrapper will halt for review when it could have retried.
- Two actions that look the same but are meant to be separate (for example, two real $20 charges to the same customer on purpose). The key makes them look like one. The caller must add a distinguishing field, such as an order id.

**False negatives (guard lets a duplicate through):**

- The downstream service ignores idempotency keys, and there is no status endpoint. The wrapper can limit retries, but cannot guarantee no duplicates. This is the biggest limit.
- The agent changes the arguments slightly on the retry (a different note field), so the hash differs. The caller must choose which arguments define the action.
- A crash between "call sent" and "call recorded" in a design that does not write the record first. The wrapper writes first, but a failure of the local database itself is not covered.

## Limits of this scenario

- The payment service is a fake with simple rules. Real payment systems have more states.
- The guard cannot make a non-idempotent service safe. It only reduces risk and makes the unsafe cases visible.

## How to run

Coming soon:

```bash
make demo SCENARIO=03-double-charge
```
