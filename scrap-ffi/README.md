# Verifying SCRAP execution profiles from C

Use the maintained [scrap.h](include/scrap.h) and the matching library. This
additive API verifies the direct root and executor exchange specified in
[Execution context §§1–4](../spec/EXECUTION-CONTEXT.md) and
[Service modes §§1–3](../spec/SERVICE-MODES.md). It enforces the mode
wrapper throughout. No delegated, gateway-only or stand-alone context
fallback is available. Existing token and paid interfaces remain separate.

## Run the offline example

From the repository root on Linux with Python 3, a C11 compiler, Rust and
the locked dependencies already cached, run

```sh
python3 -B scrap-ffi/tests/check_profiles.py
```

The [runner](tests/check_profiles.py) builds the release library and a
[direct Rust reference](examples/profile_reference.rs) with Cargo offline.
It checks reproduced C, G, terms, W and V bytes against the published
[context](../test-vectors/context/vectors.json) and
[mode](../test-vectors/mode/vectors.json) vectors. Only public example bytes
go into a temporary C include file. The runner compiles the
[token](examples/example.c) and [profile](examples/profiles.c) clients with
strict C11 warnings, links the actual shared library, runs both and compares
the profile transcript against Rust. The last line reports 23 matching
decisions. Boundary checks exercise inputs that safe Rust cannot express.
This is a focused example for issue #20. The [versioned parity suite](../test-vectors/execution/README.md)
also checks both entry points against published expectations. Run
`python3 -B test-vectors/execution/check.py` from the root. All signing keys and funding records here are test data.

## Calling convention

Resolve `scrap_profile_verify_v1` at link or load time. Missing symbol
means no v1 support. The first two arguments must be
`SCRAP_PROFILE_ABI_V1` and the exact native `sizeof(scrap_profile_v1_t)`.
A mismatch returns `SCRAP_PROFILE_VERSION` before reading the record.
Use default platform alignment, matching data models and no packing.
Future incompatible layouts need another symbol. Never infer wire support
from this ABI version or from `scrap_version()`.

```c
#include "scrap.h"

/* p already contains trusted assignments and retained C, W, start and products. */
int32_t review(scrap_profile_v1_t p, const uint8_t *v, size_t len) {
    p.operation = SCRAP_PROFILE_RECEIPT;
    p.receipt = (scrap_view_v1_t){v, len};
    return scrap_profile_verify_v1(SCRAP_PROFILE_ABI_V1, sizeof p, &p);
}
```

Start with `scrap_profile_v1_t p = {0};` and populate the named fields
shown in the example. The verifier borrows them synchronously. The caller
owns every buffer and descriptor, including callback state. Release them
only after return. There is no output buffer, handle, retained pointer or
call to `scrap_buffer_free`. Calls share no mutable verifier state and can
run concurrently with immutable inputs and thread-safe policy.

All used pointers must remain aligned, readable, initialized and immutable
for their declared extent within a single allocation, including through
callbacks. Give actual byte lengths without terminators and actual view
counts within capacity. Length in bytes must fit `PTRDIFF_MAX` on the
supported Linux targets and address ranges must not wrap. The adapter
checks representable shape errors. Only the caller can establish pointer
provenance, accessible capacity and lifetime. Unsafe Rust is needed to
borrow these native records and slices and invoke the supplied function.
No callback may unwind, throw or longjmp across the ABI. Rust catches
unwinding panics at the boundary. The workspace release profile uses
`panic = "abort"`, so panics there terminate the process. Allocation
failure can also abort. Apply application resource limits before entry.

- Use UTF-8 text except for opaque external references, wire bytes, terms,
  inputs, configuration content, products, keys and hashes. View lengths
  count bytes. Use 32 raw bytes per SHA-256 value and 33 per compressed key.
- A null pointer with zero length means absent for optional fields. Use it
  for absent predecessor and configuration. Zero absent revisions, window
  fields and payment scalars. Required views need non-null pointers even
  for empty payloads. A present empty value uses a valid pointer and zero
  length. Core decides which empty values are legal. A list may be null
  only at count zero.
- V1 caps each text field, list count and aggregate byte length of each
  metadata list at 16,384. Core enforces its own context and envelope
  limits. Product lists carry actual bytes in deliverable order. The
  approved aggregate product budget is `max_output_bytes`.
- Use whole Unix seconds for limits and retained start. Admission and
  dispatch each use a closed interval of Unix seconds plus fractional
  nanoseconds below one billion. Include clock uncertainty and all check
  latency. Stop on unreliable time or rollback. The deadline is exclusive.

## What each operation establishes

Every operation calls Rust `Agreement::bind` with independently approved
assignment, root grant, required profiles, supported modes, exact terms
and choice, plus exact context C, actual input and optional configuration.
Supply the full mandatory set, including unknown requirements. Preserve
original signed envelopes and wrapper bytes verbatim. Each operation
rechecks its prerequisites and ignores fields used only by other operations.

| Operation after `SCRAP_PROFILE_` | Additional inputs and Rust decision |
| --- | --- |
| BIND | Policy, context and input consistency only. No signature or time decision. |
| GRANT | G and S via `verify_grant`. Checks issuer authentication and mode selection. |
| ADMIT | Complete W and admission bounds via `verify_request`. No funding or claim. |
| DISPATCH | Rechecks the same W and admission bounds, then `check_dispatch` with fresh start bounds and paid policy. |
| HISTORY | W via `verify_historical_request`. No permission to start work. |
| RECEIPT | HISTORY plus V, retained actual start and ordered products via `verify_receipt`. A historically valid assertion can verify after expiry. |

Execution-only omits all payment fields. Rust skips the funding callback
entirely. There is no payment service, XML parser or settlement action.
Paid mode requires the exact approved commitment, positive msat amount and
positive timeout in blocks. Check payer, payee, network and release terms
independently. At paid dispatch Rust calls the local funding function with
the user's state, authenticated W and latest possible start. The W view
expires **when the callback returns**. Return exactly 1 only for verified
funding and sufficient remaining HTLC time for this exact assignment, W
and terms through that instant. Use prevalidated local records without
blocking or side effects. Missing policy, stale evidence or any other
return value denies paid dispatch. Historical review does not prove funding.

The application provisions trusted keys and the authenticated agreement,
checks current authorization and revocation, pins inputs, obtains data-owner
release and provider permission, and authenticates callers. Persist immutable
selection and exact bytes under both attempt and scoped grant across routes.
Recover previous outcomes, reject conflicting reuse, enforce exclusive
ownership and fencing, record possible dispatch and recheck authority
immediately before the final check. Never queue a dispatch result or
re-execute from history. Preserve independent admission, funding and start
evidence. Enforce receipt cutoff, recipient acknowledgment, buyer acceptance,
disputes and settlement separately. Verification alone proves no physical
execution, delivery, acceptance or settlement. Scheduling records cannot
supply authority. See [SCRAP §§2.2.1, 2.7, 4, 6.8, 10.4 and 12](../spec/SCRAP.md),
[Operator API §4.6](../spec/OPERATOR_API.md) and the [CDDL](../schemas/scrap.cddl).

## Stable result mapping

The signed 32-bit result uses the distinct `SCRAP_PROFILE_` namespace in
the header. Only OK (0) succeeds for the selected operation. Reject unknown
errors. Where several conditions fail, callers must not rely on precedence.

| C suffix | Source |
| --- | --- |
| VERSION, INVALID | ABI version or size mismatch, or invalid representation such as null, bad UTF-8, fixed width, option shape or nanoseconds |
| UNSUPPORTED | Unknown selector or mode, Rust Unsupported or UnsupportedProfile |
| MISSING_TERMS, MALFORMED | MissingTerms, or Malformed / Encoding |
| SELECTION, CONFIRMATION, ASSERTION, FUNDING | Selection, Confirmation, Assertion, FundingRequired |
| ASSIGNMENT, INTERVAL, TOO_LARGE | InvalidAssignment, InvalidInterval, TooLarge or adapter metadata cap |
| CONTEXT, INPUT, CONFIGURATION | MissingBinding / WrongContext, WrongInput, WrongConfiguration |
| SIGNATURE, WRONG_GRANT, WRONG_REQUEST, WRONG_RECEIPT | BadSignature, WrongGrant, WrongRequest, WrongReceipt |
| EARLY, EXPIRED, UNCERTAIN, PRODUCTS | BeforeStart, Expired, UncertainTime, WrongProducts |
| INTERNAL | Unexpected Signing error or caught panic |
