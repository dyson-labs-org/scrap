# Build your first SCRAP service

This reference runs an Operator API, an executor, and a customer client. The
customer discovers a service, obtains a signed capability, submits real input,
and verifies the returned output and execution proof. The example service
computes a SHA-256 digest of up to 64 KiB of supplied bytes.

The operator and executor can run in separate processes on separate computers.
The executor verifies authority locally using a provisioned operator public key.
The operator's private signing key stays with the operator service.

## Run the walkthrough

Install stable Rust and a C compiler for bundled SQLite and the HTTPS client.
Run these commands from the repository root. Linux is tested by CI. On Windows,
use the MSVC Rust toolchain and Visual Studio C++ Build Tools, and append `.exe`
to the binary name if your shell requires it.

```sh
cargo build --locked -p scrap-reference
target/debug/scrap-reference init /tmp/scrap-identities
```

Use a fresh directory. Initialization generates independent operator, executor,
and customer keys plus a customer OAuth secret. The example catalogue contains
the synthetic target `EXAMPLE-SATELLITE-99999`; its catalogue number is a local
fixture. It makes no claim about a real satellite.

In one terminal, start the operator.

```sh
target/debug/scrap-reference operator --config /tmp/scrap-identities/operator.json
```

In another terminal, start the executor.

```sh
target/debug/scrap-reference executor --config /tmp/scrap-identities/executor.json
```

In a third terminal, prepare and submit an order using a small local file.

```sh
target/debug/scrap-reference prepare --config /tmp/scrap-identities/client.json --input README.md --directory /tmp/scrap-first-task
target/debug/scrap-reference run --config /tmp/scrap-identities/client.json --directory /tmp/scrap-first-task
target/debug/scrap-reference verify --config /tmp/scrap-identities/client.json --directory /tmp/scrap-first-task
```

The client prints the verified task ID and digest. The task directory contains
`request.json`, `input.bin`, an issuance idempotency key, `task.json`,
`receipt.json`, and `output.bin`. Inspect these artifacts to see the integration
boundary. The output is the 32 raw digest bytes, displayed as hexadecimal by the
client. The proof hashes those output bytes.

Run the same `run` command again to retrieve the stored result. Restart the
executor and retry it again. Stop the operator before retrying a saved task to
exercise offline authorization verification. The token must still be valid.
The `verify` command works with both services stopped, including after token
expiry, to check historical evidence. It verifies operator authorization,
customer task signing, executor proof, and output bytes using public keys.

The servers bind to `127.0.0.1` by default. For a second device, provision only
its executor config/key and database location, update its absolute paths, and
use SSH port forwarding or an HTTPS reverse proxy to reach its loopback port.
The client accepts `--operator-url` and `--executor-url`. Share public keys with
the appropriate counterparties and pin them through operator-controlled
provisioning. Each role should receive only its own private files. On Windows,
restrict the identity and journal directories to the service account using ACLs.
On Unix, generated directories and secret files have owner-only permissions.

## Operator API

The server implements the three required operation groups from
[`spec/OPERATOR_API.md`](../../spec/OPERATOR_API.md).

| Group | Routes |
| --- | --- |
| Core | `GET /`, `GET /conformance`, `GET /operator` |
| Satellite discovery | `GET /satellites`, `GET /satellites/{norad_id}` |
| Tokens | `POST /tokens`, `GET /tokens`, `GET /tokens/{token_id}` |
| OAuth client credentials | `POST /oauth/token` |

The local walkthrough uses HTTP and file-backed development keys. The draft's
deployment requirements are HTTPS with TLS 1.2+ and an HSM or secure enclave for
the operator signing key. For deployment, terminate TLS at an operator-managed
proxy and construct `Operator::with_signer` with your implementation of
`scrap_core::Signer`. That constructor verifies the public key against the
signer and never opens the development private-key file. The advertised classes
identify the implemented API operation groups. Running the local walkthrough
alone establishes no production security conformance.

Only the landing page, conformance declaration, and credential exchange are
public. The remaining Operator API routes require the expiring bearer issued
by `/oauth/token`. Send client credentials as form fields. The executor uses
the capability-bound customer signature to authenticate each task.

The configured customer can request only its registered subject and public key,
the configured target, and `cmd:compute:sha_digest`. Tokens last at most one
hour and authorize one distinct task per token ID at this executor. The
reference supports `constraints.valid_until`, `valid_from`, and `max_tasks=1`.
`valid_from` is carried in the signed `time_window`; `iat` records issuance.
Unrecognized request properties or unsupported constraints are rejected.
Delegation and payment objects are rejected. Optional quote, channel, and
revocation classes are omitted from the conformance declaration.

`POST /tokens` accepts an optional `Idempotency-Key` header. Repeating that key
with the same customer and request returns the original token. Changing the
request returns `409 idempotency_conflict`. The customer CLI saves and reuses
this key. Token records and access tokens survive operator restarts. Listing
and status responses expose metadata, and token issuance returns the credential.
Status includes the subject, audience, capabilities and validity start. Its
`usage` is null because the offline executor owns the actual task journal.
Operator status tracks issuance and expiry; learning that a token was exhausted
requires a separate executor-to-operator usage integration.

Each service limits incoming traffic to 120 requests per minute per process and
returns `429` with `Retry-After`. The executor HTTP adapter permits four concurrent workers.
Deployments with multiple replicas should enforce shared quotas at their ingress.

### Connect an operator workflow

`AuthorizationPolicy::authorize` runs after identity, capability, target and
time checks. Its default `StandingTerms` policy grants this bounded, free
service. Implement the trait to consult your existing workflow or policy engine.
An authorization error returns before signing or storing a token.

The supplied `ApprovalRecord` implementation demonstrates a workflow decision.
Set `require_approval_record` to `true` in `operator.json` and restart the
operator. Prepare another task in a fresh directory. Submitting it initially
returns `409 operator_review_required`. After reviewing `request.json`, the
operator runs this local command with its own configuration.

```sh
target/debug/scrap-reference approve --config /tmp/scrap-identities/operator.json --directory /tmp/scrap-reviewed-task
```

Retry the customer's `run` command for that task directory. The approval is
bound to the registered customer, exact request, and saved issuance idempotency
key. Changing any of those requires another approval. Reusing all three returns
the original token, including across concurrent operator processes. The 409 response and
local approval record are example extensions to the draft's synchronous token
issuance flow. The resulting capability is issued only after approval. The
approval-record policy requires the `Idempotency-Key` header.

## Executor and your service handler

`executor::Executor` is independent of HTTP. The supplied `/tasks` route is a
transport adapter. Another integration can call `Executor::execute` with the
same signed task delivered through a queue, polling connection, or uplink.

Implement the `Handler` trait to provide a service. `capability` names its
operation, `validate` checks its input without side effects, and `execute`
performs the work and returns output bytes. The executor supplies a stable
task ID. An adapter to existing receiver or flight software belongs here.
The `ShaDigest` implementation provides the minimal working example. Update
the operator's advertised capabilities and policy alongside any new handler.

The reference verifies the operator signature, issuer, audience, time window,
exact capability, customer signing key, task signature and free-service terms
before invoking the handler. Unknown signed constraints are rejected. Add
explicit enforcement and rejection tests when introducing a new constraint.
Delegated tokens are rejected until a deployment implements full chain checking.

SQLite commits the task claim before execution. Duplicate requests for the
same task return the persisted result. A changed task with the same token ID
returns a conflict. A handler error is recorded and never automatically retried.
A crash after claiming a task leaves `IN_PROGRESS`; retries return
`execution_in_progress_or_interrupted`. Reconcile that task with the device
before accepting further work. Keep the journal across updates and restarts.
Multiple processes may share one journal; independent journals cannot coordinate
single-use authority. Hardware side effects and the journal are separate
transactions, so handlers should also use the task ID for device-side idempotency.

## Protocol mapping and limits

The reference reuses `scrap-core` for SAT-CAP creation, protected-byte signature
verification, CBOR encoding, binding hashes, and proof hashes. Tokens use the
current [`schemas/scrap.cddl`](../../schemas/scrap.cddl) protected CBOR envelope
and ES256K. Historical TLV/Schnorr passages elsewhere in the repository describe
a different profile. This example's fixtures and tests exercise the current
Rust implementation and its existing interoperability vectors.

The JSON `/tasks` envelope is an example application transport. `request` is
base64-encoded SCRAP `bound-task-request` CBOR, `input` contains base64 input
bytes, and `capability` identifies the operation. `signature` is the customer's
ES256K signature over the SHA-256 of a CBOR array containing the domain string
`SCRAP-reference/task/v1`, the request bytes, capability, and input bytes. The
Rust helper encodes the byte sequences as arrays of unsigned integers in this
outer signing message. The embedded SCRAP artifacts retain their CDDL byte
strings. This extra signature binds the actual operation and input, which the
SCRAP payment-binding signature alone does not cover.

The included service has a price of zero. Its bound request and execution proof
use a 32-byte zero payment hash, zero amount, and zero timeout as an explicit
example convention. The executor accepts only that convention. Paid services
must integrate an operator-side payment check before execution and use the
actual payment binding. The receipt proves that the executor signed a hash of
the returned bytes; payment settlement remains a separate operation.

This example has one registered customer and target. Its HTTP listeners require
loopback; remote use needs encrypted transport. Before exposing a service,
integrate your identity system, key custody, resource quotas, monitoring, and
device-specific execution limits. Token revocation is outside the advertised
classes; short lifetimes limit offline exposure. Persisted task records require
an operator retention policy. The example deliberately retains them so a
restart cannot silently restore spent authority.

## Verify the implementation

```sh
cargo test --locked -p scrap-core -p scrap-reference -j 2
cargo fmt -p scrap-reference --check
cargo clippy --locked -p scrap-reference --all-targets --no-deps -- -D warnings
python examples/operator-executor/smoke.py --binary target/debug/scrap-reference
```

The HTTP tests cover discovery, authentication, issuance, status, execution and
receipt verification. Adversarial tests cover altered inputs, stolen tokens,
wrong targets, expiry, unsupported constraints, issuance retries, concurrent
execution, restart replay, and failed handlers. The smoke test runs both servers
and the documented CLI with temporary identities, then restarts the executor,
retries with the operator offline, verifies saved evidence, and exercises the
operator approval workflow. The reference checks track stable Rust. A separate
CI job runs `cargo test --workspace --locked -j 2` on Rust 1.99.0, including the
existing core, FFI, Lightning, and interoperability tests. The existing
`lightning 0.0.125` dependency fails to compile on Rust 1.100.1 with E0277
(`!: Readable`); it is not a dependency of this reference.
