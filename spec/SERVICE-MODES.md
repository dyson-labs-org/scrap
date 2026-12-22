# Service modes (`scrap-mode/1`)

## 1. Agreement

The key words MUST, MUST NOT and SHOULD have their BCP 14 meaning
(RFC 2119 and RFC 8174). This optional profile selects one service mode
for one [single-use attempt](SCRAP.md#27-single-use-execution-profile-scrap-attempt1).
It requires [scrap-context/1](EXECUTION-CONTEXT.md) with a root grant
and direct executor assertion. Decline delegated or gateway-only operation
in this version. Other SCRAP profiles retain their own delegation rules.

Before issuance the issuer, customer, authorized subject, executor and
enforcing verifiers MUST explicitly support and agree on the full set
`scrap-attempt/1`, `scrap-context/1`, `scrap-mode/1`, a single mode,
approved assignment, keys and exact service terms. Authenticate the
agreement independently of received messages, e.g. by provisioning
trusted records offline. Follow [Operator API §§4.2.2 and 4.6.3](OPERATOR_API.md)
for discovery and issuance. Advertising both choices selects neither.
An execution-only peer needs no paid capability.

Store one immutable selection against both the scoped grant and the
attempt, including all expected bindings. Each enforcing endpoint MUST
require that selection even if all mode wrappers are stripped. Never
reuse this grant through a stand-alone context or legacy route. Reject
unknown mandatory features, missing support or material, mode changes,
conflicts and downgrade attempts before side effects. Do not strip
unknown requirements before calling a narrower verifier. After enforcing
the complete selection, supply just the two context prerequisites to
the context verifier and require success of **both** layers.

## 2. Authenticated exchange

Use the [CDDL](../schemas/scrap.cddl) roots below and the deterministic
CBOR, exact-byte verification, H, envelope and signature rules of
[context §3](EXECUTION-CONTEXT.md). G, Q and R are complete unchanged
context grant, request and receipt envelopes. T is the exact nonempty
octet string of the agreed immutable service terms or an agreed unique
reference to them. Resolve and verify the complete terms before use.
Do not hash a mutable lookup result or a reserialized document.

The issuer fixes one `service-choice` array M.

* `["execution-only"]` means no in-protocol payment. Omit all payment
  data. Reject even a null, zero or placeholder payment field.
* `["paid", payment_hash, payment_amount_msat, htlc_timeout_blocks]`
  requires the exact SHA-256 payment commitment (32 raw bytes), positive
  uint64 amount and positive uint32 timeout. Obtain the actual payment
  commitment under the agreed paid procedure before issuance. Verify
  these values and the payer, payee, network and release conditions
  against independent authenticated terms. A budget cap is insufficient.

Each signer produces a separate `context-envelope` over the indicated
protected array. Hash complete original bytes including signatures for
all links. The signed mode profile fixes both prerequisite versions.

| Envelope | CDDL root for protected bytes | Exact protected array | Required signer |
| --- | --- | --- | --- |
| S | `mode-selection` | `["scrap-mode/1", "select", H(G), H(T), M]` | G issuer |
| A | `mode-confirmation` | `["scrap-mode/1", "confirm", H(S), H(Q)]` | G subject using its authorized command key |
| B | `mode-assertion` | `["scrap-mode/1", "assert", H(W), H(R)]` | Context executor |

1. Issue G and S together. Require the issuer's selection, grant link,
   terms and M to match local approval exactly. Require the full context
   bytes from the agreed store or authenticated transfer. Verify G.
2. The subject verifies these inputs and sends **W**, the encoded
   `mode-request` array `[G,S,Q,A]`. Each item is a byte string. Verify A
   and both links and repeat all selection, grant and Q checks before
   accepting work. Reject any extra element, alternate encoding,
   unexpected signer or mismatched digest. Never infer mode from Q.
3. Enforce [context §4](EXECUTION-CONTEXT.md) and SCRAP §§2.7, 10.4,
   including approved inputs, durable claims, fencing, explicit replacement
   authority and the final clock check with uncertainty. For paid work
   require verified funding and sufficient remaining HTLC time under
   the terms before dispatch. Hold if unavailable. For execution-only
   work skip all payment setup and checks, including invoices, Lightning
   calls, channel access and HTLCs. Apply no settlement or fee side effects.
4. Return **V**, the encoded `mode-receipt` array `[R,B]` of byte strings.
   Require exact W and verify its full chain again, then B and both
   links, and R including the start evidence, sizes and product hashes.
   Historical review uses retained admission and start evidence, even
   after expiry. Never dispatch on that basis. A valid V establishes
   the executor's assertion only.
5. Retain W and V verbatim. Recover the original outcome on an identical
   retry without repeating execution or financial effects. Reject changed
   bytes for a claimed assignment. Mode and service terms are fixed for
   the logical task. A change to either requires a new order revision
   with new task and deliverable IDs, a new context and a separately
   authorized attempt and grant (SCRAP §2.7.1). Preserve supersession
   history and reconcile outstanding effects before authorizing conflicting
   work. A replacement attempt under unchanged terms keeps its task and
   deliverable IDs and requires fresh authority (§10.4).

## 3. Paid compatibility and evidence

Existing paid agreements keep their own `bound-task-request`,
`execution-proof`, dispute and optional fee-record encodings, signatures
and commercial behavior (SCRAP §§3, 4, 6.8 and 12). Never make their
payment fields optional. No legacy verification requires mode discovery.
Conversely those messages alone cannot satisfy this profile. Here the
signed S, A and B bind the payment commitment through W and V. Do not
mint a second spendable grant or reinterpret R as a legacy payment proof.
Decline if a required payment or dispute mechanism cannot verify these
bindings. Preserve unsigned metadata as informational only.

For this paid profile the settlement verifier MUST separately check the
funded obligation, exact W and V, actual products, authenticated recipient
acknowledgment and agreed acceptance evidence linked to this revision,
attempt, receipt and deliverables. Check the authorized decision maker,
deadlines, release condition, remedies, prior releases and dispute state
before any payment action. Keep buyer acceptance separate from byte
receipt. Apply any fee policy only to a separately eligible event.

Specify whether acceptance concerns the individual service or assured
final delivery in T. Under individual terms later mission failure alone
does not undo an accepted service. Under assured terms require the agreed
final delivery and acceptance evidence. Never infer the risk allocation
from routing, the initiator or a handoff. [Issue #3](https://github.com/dyson-labs-org/scrap/issues/3)
owns the settlement policy and PTLC details.

A service request, allocation status, planning response, released plan
or gateway observation cannot authorize execution, establish delivery
or release payment. See [ground profile §5](CCSDS.md) and CCSDS
902.9-B-1 §3.6, 902.4-B-1 §3.2.5 and 529.1-B-1 §§7.6.2–7.7.

## 4. Normative offline example and acceptance evidence

Use [jobs.ground](../test-vectors/context/vectors.json) and its test
keys, direct worker, input, configuration and product as defined in
[context §6](EXECUTION-CONTEXT.md). Provision execution-only with T
equal to the ASCII bytes `preview service v1` identifying that service.
[Mode vectors](../test-vectors/mode/vectors.json) give W and V as
hexadecimal bytes under `execution-only`. Start at 110 with zero error
inside [105,120). The expected result is `verified-assertion`. The
separate paid example uses the scoped job, T = ASCII `paid preview v1`,
H(ASCII `test payment secret`), 3500 msat and a 144-block timeout.
Its successful case assumes confirmed funding. Neither example sends funds.

Run `python -B test-vectors/mode/verify.py` with the context fixture
dependencies. Use `--write` only to regenerate. The [oracle](../test-vectors/mode/verify.py)
checks provisioned examples, without a network or payment library.

| #9 criterion | Contract | Executable evidence |
| --- | --- | --- |
| Selection and discovery | §§1–2, API §§4.2.2, 4.6.3 | API examples, required support, signed selection and link cases |
| Offline request and receipt | §§2, 4 | Exact ground W and V, CDDL, verification and deadline cases |
| Paid compatibility | §§2–3 | Paid W and V, missing or changed payment, downgrade, existing paid vectors and CBOR examples, structural dispute and fee checks |
| Settlement boundary | §3 | Missing evidence and scheduling-only cases |

## 5. Rust implementation and pilot example

With the locked Cargo dependencies cached, run from the repository root.

```sh
cargo run --offline --locked -p scrap-core --no-default-features --example execution_only
cargo test --offline --locked -p scrap-core --no-default-features
```

The [standalone example](../scrap-core/examples/execution_only.rs) uses
public test keys, a simulated clock and fixed preview bytes. It checks
the signed exchange at 110, rejects new work at 120 and verifies retained
evidence after expiry. It needs no C binding, network, payment provider,
spacecraft, ground adapter or external schema. The host program uses
`std`. The [mode module](../scrap-core/src/mode.rs) needs only core and
allocation with the existing Rust dependencies.

The [Rust tests](../scrap-core/tests/mode.rs) reproduce both signed
exchanges and exercise the generator's negative cases, including freshly
signed substitutions. The settlement checks model §3 with assumed
authentic observations. The example and tests exercise no live funding,
dispute resolution, fee collection or payment release.

### Caller responsibilities

1. Load the independently authenticated `Agreement`, assignment and
   keys for every endpoint. Validate the complete original policy before
   converting it to typed inputs. Keep malformed or unknown required
   fields from being dropped during conversion. `Agreement::bind` checks
   the required profile set, support for the chosen mode, nonempty terms
   and context prerequisites. It cannot determine the meaning of T.
   Route by the retained agreement even if a peer supplies bare Q.
2. Keep all bindings immutable and retain C, W and V verbatim. Each
   envelope has the context implementation's 16 KiB limit. Reserve
   capacity for the wrapper too. `verify_historical_request` authenticates
   W for recovery and receipt review without granting dispatch rights.
   Supply independent admission and start evidence and actual products.
3. Use `verify_request` for new work. Apply [SCRAP §10.4](SCRAP.md#104-durable-claims-and-recovery)
   including current authority, exclusive durable ownership, predecessor
   reconciliation and possible-dispatch recording. Only the fenced winner
   calls `check_dispatch` immediately before starting. For paid work a
   trusted `FundingVerifier` must check funding and remaining HTLC time for
   that exact W and terms. Execution-only skips this callback. Retain the
   actual start and outcome before reporting. The library supplies no
   clock, journal, fencing mechanism or commercial policy.
