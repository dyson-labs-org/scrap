# Execution fixtures v1

Compare two entry points against 59 published decisions on synthetic
public examples. The [C11 client](client.c) includes the maintained
[scrap.h](../../scrap-ffi/include/scrap.h) and links the release shared
library. The [Rust client](../../scrap-core/examples/execution_fixtures.rs)
calls scrap-core directly. **The C binding calls Rust.** This checks
binding parity only. Independent peer and CCSDS exchanges belong to #16.
There is no network, live funding, execution, delivery or payment.

## Run or consume the fixtures

On Linux with Python 3.10+, a C11 compiler, Rust and Cargo, prepare the
locked dependencies once with `cargo fetch --locked`. Run offline from the
repository root.

```sh
python3 -B test-vectors/execution/check.py
```

The checker first compares each expanded input with [its SHA-256
inventory](v1/inputs.sha256). It passes only the call and optional test
funding to the clients via JSON lines and a temporary C include. It
requires both results to match the same reviewed category, checks the
public numeric constants at compile time and separately tests five
application decisions. A build error, missing row, unknown result or
disagreement fails the command. The [workflow](../../.github/workflows/execution-fixtures.yml)
runs this and the existing 23-decision example on relevant PR changes,
including stacked branches, and supports manual dispatch.

To implement another verifier, export complete test records using only
the Python standard library. No compiler or generated decisions are needed.

```sh
python3 -B test-vectors/execution/check.py --export > execution-v1.jsonl
```

Each line is one independent case with a stable `id`, `version`,
`example`, `call` and `expect`. Start from a fresh policy for each row.
Load the assignment, root, agreement and test funding independently
of the messages. Apply `call.operation` and check the result against
`expect`. Only `OK` succeeds, for that operation alone. If present,
evaluate `prior` separately against the expected `application` action.
For example, `attempt-conflict` authenticates successfully through both
HISTORY calls and still requires the application to reject reuse.

### Exact inputs and field conventions

- For profiles, the named `call` fields follow [the v1 interface](../../scrap-ffi/README.md).
  Use the original bytes of context C, grant G, selection S, request W,
  receipt V, input, configuration and ordered products. Decode lowercase
  hex for those fields, terms, external references, keys and digests
  (including payment_hash). An empty string in a byte field means an
  empty byte sequence. Names and IDs use UTF-8 without terminators.
  The root window flag is 1 when present. Omitted payment fields are absent.
- Every operation starts by binding policy and inputs. GRANT authenticates G
  and S. ADMIT authenticates W and checks time. DISPATCH repeats admission,
  then checks the final start interval and, for paid work, funding. The
  synthetic funding record approves only the exact W and latest instant
  named there. HISTORY authenticates W without dispatch authority. RECEIPT
  also verifies V against retained start and actual product bytes.
- `admission` and `dispatch` are two-element closed bounds in integer Unix
  nanoseconds. Funding `latest_ns` uses the same unit. Other times are
  whole Unix seconds. The grant issued at 100 intersects the approved
  window and task limits at **[105,120)**. Both endpoints of a start
  interval must fit. At 120 new starts fail. The historical review at
  `review_at=130` checks a start at 110. The review clock is application
  context and does not enter the receipt verifier.
- Legacy BINDING and PROOF use the original paid hash and signature APIs
  on both sides. The message, key, signature, payment and output hashes
  are hex. The binding message is JTI bytes followed by the payment hash.
  The proof adds the output hash and big-endian uint64 timestamp.
  Each client recomputes the hash and verifies the supplied DER signature
  over the message. The harness normalizes signature failure to SIGNATURE.
  A legacy proof preimage submitted as W fails the separate mode API.
  These cases exercise paid evidence, without claiming legacy settlement.
- `metadata` is an unsigned sidecar. Changing it leaves the actual call
  identical. It cannot select a recipient, grant rights or establish quality.

## Expected decisions and ownership

The [reviewed manifest](v1/cases.json) lists
`[id, example, operation, changes, expect, optional application]`.
The 26 successful and 33 rejected verifier calls include four legacy
checks, 26 execution-only calls without external references and 29 paid
profile calls using the scoped job. The paid example includes the
external reference `scope-1/ref-42/v2`. The category names are stable
fixture labels corresponding to `SCRAP_PROFILE_*` suffixes. They are
local decisions, never transmitted as protocol errors.

| Cases | Results and requirement |
| --- | --- |
| Legacy, downgrade, stripped wrapper | SIGNATURE, SELECTION or MALFORMED on changed proof, changed choice or absent mode framing. [Service modes §§2–3](../../spec/SERVICE-MODES.md) |
| Context, inputs and policy | CONTEXT on wrong or missing C, changed assignment, unexpected field or external reference. INPUT and CONFIGURATION for wrong bytes. UNSUPPORTED for unknown mandatory profile or absent mode support. MISSING_TERMS or SELECTION when terms are absent or changed. [Context §§2–4](../../spec/EXECUTION-CONTEXT.md) and service modes §1 |
| Admission and dispatch | EARLY, EXPIRED or UNCERTAIN for bounds outside, crossing or rolling back. FUNDING for absent or stale paid approval. [SCRAP §2.7.3](../../spec/SCRAP.md) and service modes §2 |
| Historical receipt | MALFORMED on empty W or V, SIGNATURE on an altered signature, ASSERTION on a swapped V signed by the same executor, WRONG_RECEIPT on changed bytes or retained start, PRODUCTS on missing product, EXPIRED on a start at 120. Context §§4–5 |
| Retry, conflicting attempts and grants | Stateless HISTORY returns OK. The application must recover the prior outcome or reject conflicting reuse. SCRAP §§2.7.1 and 10.4 |

The caller must authenticate the customer and exact assignment under
[Operator API §4.6](../../spec/OPERATOR_API.md). A coordinator allocates
unique attempt IDs within its namespace even across customers. Compare
both `(coordinator, attempt_id)` and `(issuer, jti)` for collisions.
The synthetic prior record models one lookup hit. It compares both keys,
customer and W fingerprint. An identical retry returns `recover`.
Differences on either lookup return `conflict`, including a new customer
or a changed request under both original keys. This illustration assumes
a trusted saved record and holds other bindings fixed. Production callers
must persist and compare complete immutable bytes, policies and assignments,
serialize competing claims, fence starts and check current authority and
time. Neither client implements durable storage. Receiver acknowledgment,
buyer acceptance, delivery deadlines and settlement remain separate.

## Regeneration and review

[fixtures.py](fixtures.py) expands the hand-authored cases against the
[legacy](../computed.json), [context](../context/vectors.json) and
[mode](../mode/vectors.json) bytes. It extracts the exact signed pieces
of W and cross-checks G and Q. Regenerate upstream examples only under
their existing [context §6](../../spec/EXECUTION-CONTEXT.md) and
[mode §4](../../spec/SERVICE-MODES.md) procedures. Review any change
to inputs and expectations independently against the contracts.

```sh
python3 -B test-vectors/execution/check.py --write
git diff -- test-vectors/execution/v1
python3 -B test-vectors/execution/check.py
```

`--write` only rebuilds the input inventory. Each line hashes an exported
row without the two expected results (`expect` and `application`), using
Python's ASCII-escaped, sorted-key JSON with compact separators and no
trailing newline. The inventory detects drift relative to the reviewed
commit. It cannot authenticate that commit. Ordinary runs never rewrite
answers. Keep IDs and meanings stable within v1, add new IDs for new
cases and introduce a new version for incompatible input or result changes.
