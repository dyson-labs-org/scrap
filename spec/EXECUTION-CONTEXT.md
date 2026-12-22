# Execution context binding (`scrap-context/1`)

## 1. Selection and scope

This optional profile adds portable binding to [SCRAP](SCRAP.md)
`scrap-attempt/1`. Uppercase requirements follow RFC 2119 and RFC 8174.
Before issuance all enforcing parties MUST agree on both exact profiles,
the expected assignment, trust policy and supported attestations through
authenticated configuration or negotiation. Cache this agreement for
offline use. [Discovery](OPERATOR_API.md) alone cannot select a profile.
Reject an absent or changed selection, unsupported rule or version,
incomplete binding or unrecognized required input. Never retry as legacy.

Use only the dedicated [CDDL](../schemas/scrap.cddl) entry points below.
The new signed arrays are structurally disjoint from the legacy
`protected-content` map. Dispatch by the agreed profile and require the
matching signed discriminator. A generic signature success is insufficient.
Do not send this form to a legacy-only verifier. Existing SAT-CAP messages,
bound payment requests, proofs and settlement checks retain their original
bytes and meaning under their existing agreements. A legacy proof cannot
satisfy a context requirement.

The context can describe a ground job without a spacecraft, external record
or payment reference. These bindings specify no payment mode, invoice,
release condition or exemption from payment. They do not by themselves
complete an executable service contract. Require separate enforceable
service terms before work, including all applicable payment preconditions.
Decline a combination whose terms cannot be authenticated and associated
unambiguously with this attempt. For [scrap-mode/1](SERVICE-MODES.md), enforce its
additional authenticated envelopes around the unchanged context exchange.

## 2. Approved context

`execution-context` is one closed CBOR map. Its CDDL defines exact key names,
types and cardinalities. Each row below is required exactly once except
where optional. A `context-id` is 1–255 UTF-8 bytes. Compare bytes exactly.
Use unsigned integers through 2^64−1, no coercion or overflow. Apply SCRAP
§2.7.1 for identity ownership, scope and revision history.

| Fields | Meaning and checks |
| --- | --- |
| `profile` | Literal `scrap-context/1`. |
| `customer`, `order_id`, `revision` | Customer's stable order and immutable unsigned revision. |
| `coordinator`, `task_id`, `attempt_id`, optional `predecessor` | Coordinator scope. Require the immediate prior attempt ID for a replacement, omit on first attempt. |
| `deliverable_ids` | Ordered, distinct expected products. Empty for an operation with none. |
| `issuer`, `executor`, `recipient` | Root authority, authorized worker and intended result recipient. Resolve each independently against trusted policy. |
| `input_digest` | SHA-256 of exact approved input bytes. A multi-input job needs an agreed immutable manifest covering all inputs and their order. Verify manifest and contents. |
| `operation`, `recipe_version` | One literal capability without wildcards and an immutable version of its procedure. Fix parameters through this procedure and the input or configuration. |
| `limits` | `start` and exclusive `deadline` in whole Unix seconds, start strictly earlier. `max_output_bytes` bounds the total size of all products. The inherited use limit is one. |
| Optional `configuration` | Required when configuration affects the task. Immutable ID, unsigned revision and SHA-256 of exact approved bytes. |
| Optional `external_refs` | If applicable, ordered nonempty list of distinct opaque 1–255 byte handles. Omit for no references. |

Ground systems own the authenticated mapping of each handle to its
source, agreement, environment, object kind, identifier and immutable
revision. Include every applicable provider request, service package,
plan and activity. A changed external revision requires a new handle.
The coordinator fixes list order. Core compares opaque bytes without
interpreting names or resolving aliases. Never substitute an external
handle for a SCRAP identity. Hold if a required mapping is unavailable.
Do not carry raw XML, mission files or product bytes in these messages.

## 3. Bytes and signatures

Encode each new item as one deterministic CBOR value per RFC 8949 §4.2.1.
Use definite lengths, shortest integer and length forms and bytewise
lexicographic order of encoded map keys. Reject duplicate or unknown keys,
trailing data, tags, floats, invalid text, incorrect types, reordered
arrays or any nonconforming encoding. Arrays use CDDL order. No optional
nulls. The explicit null parent of a root is mandatory.

Let `H(X)` be SHA-256 over the complete bytes of X, returning 32 raw bytes.
Let `C` be the exact encoded context and `D = H(C)`. Distribute C through
an authenticated path or retrieve from a preloaded store by D. The verifier
MUST also have an independently approved assignment. A matching hash from
an untrusted sender alone cannot choose the job.

For each row, encode the array **once** as P. Send a `context-envelope`
containing `protected` = P as a byte string and `signature` = strict DER,
low-S secp256k1 ECDSA over H(P), hashed once. Use compressed public keys.
As in SCRAP §2.2.1 verify the received protected bytes verbatim. Never
substitute a decoded and re-encoded value. G and Q below are complete
encoded envelopes, including signatures. Preserve the original bytes
for retries, evidence and every reference. Re-signing can change a link.

| Entry | Protected array in diagnostic notation | Signer |
| --- | --- | --- |
| `context-grant` G | `["scrap-context/1", "grant", D, header, claims, parent_hash]` | Trusted issuer of this link |
| `context-request` Q | `["scrap-context/1", "request", D, H(G)]` | Authorized subject of the presented leaf G |
| `context-receipt` | `["scrap-context/1", "receipt", D, H(Q), attester, role, started_at, outputs]` | Executor or explicitly trusted observing gateway |

No concatenated JSON, hexadecimal text, extra prehash or TLV signing tag
enters these inputs. The signed profile and kind distinguish each use.
Fields outside the envelopes, such as an API projection, routing hint,
thumbnail, quality estimate or legacy `output_metadata`, are informational.
They MUST NOT supply missing authenticated fields or alter trust, routing
of the product, acceptance or payment decisions.

## 4. Verification and delegation

1. Load the authenticated selection, operator and participant keys with
   roles and validity policy, expected assignment and immutable records.
   Compare **all** context fields to that assignment and recompute D.
   Require every signed link to carry D. Reject changed inputs, unexpected
   versions, missing references and conflicts even with valid signatures.
2. Verify every envelope, key authorization, shape and discriminator. The
   grant uses `cap-header` and the narrower `context-claims`. Require ES256K
   and CBOR. Root `iss` equals context issuer. For every grant require
   `aud` equal to executor, exactly the approved operation in `cap` and
   `cmd_pub` bound to its authenticated `sub`. Match the presented
   `(iss, jti)` to the assigned execution grant. For delegation this
   pair identifies the leaf, while context `issuer` identifies the root.
   Reject conflicting uses.
3. Apply SCRAP §5.3 throughout. For a root require null parent hash. A
   delegated grant carries H(immediate parent envelope) and the same D.
   Its issuer is the parent's subject and signs with the authorized parent
   command key. Require the complete ordered chain, matching `prf`, exact
   depths, inherited constraints, explicit permission and durable exclusive
   transfer. No delegation changes the executor or recipient. Replacement
   requires a fresh context and authority. Decline unsupported delegation.
4. Verify Q with the leaf command key. Require H(G) for the exact assigned
   grant and the approved operation, recipe, bytes, configuration, local
   executor and recipient. The operation executes only on those checked
   inputs. Never accept substitutions via unsigned arguments. Intersect
   the context interval with the effective grant chain (§2.7.3).
   Reject empty intervals. Apply §10.4 durable claims and enforce output
   limits. At actual dispatch the entire possible start interval including
   uncertainty MUST fit the intersection. Hold on lost time, unverifiable
   status or missing prerequisites. The same rules apply offline.
5. For evidence, recheck that chain, Q and the exact H(Q), role and signer.
   Check the asserted `started_at` (whole Unix seconds) against the
   intersection and retained start evidence. A reported timestamp cannot
   replace the dispatch clock check. Historical evidence can be checked
   after expiry. Require one `[deliverable_id, H(product bytes), size_bytes]`
   per expected product in order, without omissions or extras. Check the
   total and recompute sizes and hashes before confirming received bytes.
   Hold uncertain outcomes and reconcile late successes under §10.4.

## 5. Who observed what

| Observation | Responsibility and limits |
| --- | --- |
| Authorization | Issuer signs the grant. The subject signs Q. Neither asserts execution. |
| Execution assertion | Role `executor` requires the named executor's key and ID. It asserts start and production of the listed outputs. |
| Gateway observation | Role `gateway` identifies a separate gateway attester. Its own signature reports observed legacy execution evidence for this worker, start and products. Require policy permitting that exact gateway and scope, and retained observation evidence. Never treat it as the worker's signature. If direct proof is required, reject it. |
| Receiver acknowledgment | Only the intended recipient can attest receipt of the identified bytes and sizes. Require its separate authenticated observation linked to the exact receipt and products. |
| Customer acceptance | Only the customer or authorized buyer representative selects an accepted product under the order terms. Bind the decision to that revision, attempt, receipt and deliverable. Serialize competing results. |
| Commercial settlement | The applicable settlement mechanism and parties verify separate payment terms, evidence and release conditions. No context message alone releases funds. |

This profile defines only the grant, request and execution observation
encodings. It does not introduce acknowledgment, buyer or settlement
signatures. As in SCRAP §6.8, attribution cannot prove physical behavior,
product quality, computation correctness or customer satisfaction.

## 6. Reproducible fixtures

From the repository root with Python 3.12, `cbor2`, `secp256k1` and the
`cddl` CLI 0.10.7, run `python -B test-vectors/context/verify.py`.
Use `--write` only to regenerate [vectors.json](../test-vectors/context/vectors.json).
[The executable examples](../test-vectors/context/verify.py) use public test
keys, deterministic libsecp256k1 signatures and two independent assignments.
The ground job's D in hex is
`0b4a1ecf90e0585e0fdba13c63ba94dcf4fb704d94cb9ad5f137dfb31faa45b2`.

Decode each hex value into exact bytes. Each scoped case replaces the
named bytes of `jobs.scoped` independently under the indicated selection.
An empty context or envelope represents absence. Metadata is a separate unsigned
sidecar. The other-job case substitutes an authentic worker receipt from
`jobs.ground`. Only `verified-assertion` succeeds in this fixture policy.
The decision labels describe test outcomes, not wire errors. These cases
exercise a pinned root grant (`grant-ground` or `grant-scoped`),
its exact 100–120 issue and expiration values and [105,120) window.
The fixture requires direct execution evidence and a closed set of
claims. It does not exercise general parsing, delegation or gateway
acceptance. The `authentic-gateway-direct-required` receipt is
valid under the gateway key but fails verification with the required
worker key. A verifier must not relabel the gateway as the worker.

Rust enforcement (#18), binding parity (#21) and independent interoperability
require separate evidence. See the [acceptance matrix](CONTEXT-VALIDATION.md).
