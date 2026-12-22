# Reconciliation and failover

This document defines a conservative operator policy for [SCRAP](../spec/SCRAP.md)
§§2.6–2.7, 4.3–4.4, 5.3, 5.7 and 10.4. Uppercase MUST and MUST NOT
are normative for this policy. The [journal](scrap_ground/reconciliation/__init__.py)
and [schedule checks](scrap_ground/reconciliation/schedule.py) implement a
deterministic offline reference model. They change no signed messages.

The operator controls scheduling, requests for authority, budget and replacement
selection. Each executor enforces its local single-use state machine. In the
[control loop](https://github.com/dyson-labs-org/scrap/issues/1), provider events,
executor observations, receiver acknowledgments and customer decisions arrive
independently. A timeout reports missing feedback. Even a genuine issuer revocation
cannot prove a disconnected worker stopped. Priority and emergency preemption
remain local operator decisions.

## Normative transitions

Each row MUST use the indicated authoritative evidence. A transition absent
from this table MUST be rejected or held. Keep the preceding confirmed state
and original evidence on every failure. A hold blocks dependent action.
An exact replay returns the recorded decision or current state without
repeating an effect.

| Domain and authority | Allowed transition and preconditions | Refusal and retained evidence |
| --- | --- | --- |
| Order, customer and designated coordinator | New → current → superseded. A higher revision of this order needs fresh task and deliverable IDs. Preserve the effect history. | Reject stale revisions and identity reuse. Keep all assignments, inputs, recipe, recipient, terms and retry limits. |
| Service request, requester intent and provider confirmation | Absent or closed → proposed booking → active. Active → change pending → active replacement or closed. A failed operation cancels only that proposal. | Hold new starts throughout an unresolved change. Keep scoped origin, requestID, serviceReqID, constraints, prior request reference, operation and acknowledgment. |
| Allocation and package, provider | Explicit confirmation creates zero or more pending rows. Pending → executing → completed or aborted. A terminal report may skip executing. Only pending rows may be deleted or superseded. | Require exact originating request, fresh package and allocation identities and valid contacts. Keep the approval, configuration, original status trail and sequence. No erasure of an in-progress or completed row. |
| Plan, planner file plus operator selection | Candidate → explicitly selected released version → effective → superseded. Only full, consecutively versioned successors with a checked precursor and concrete activity versions qualify. | Hold drafts, gaps, unresolved versions and inconsistent changes. Keep file, catalog, resolved identities, selection handle, alternate flag, interval, revision evidence and activity mapping. |
| Grant, issuer and authorized subject | Scoped assignment → reserved → claimed once. Revocation independently prohibits future use. Enforce the entire verified interval and current status at admission and start. | No new use after claim, revocation or expiry. Keep issuer and jti, exact context, grant and request, profile and terms evidence, delegation barriers and revocations. |
| Attempt, durable owner and executor | Verified request → pending → possible dispatch (unknown) → verified success. Only the transaction winner can simulate a start. A fenced pending claim, or authoritative non-execution plus a fence, can become prevented. | Hold an uncertain effect. Keep immediate predecessor, admitted and start clock bounds, executor, fence, exact receipt and product evidence under the original attempt. |
| Delivery, designated receiver | Verified candidate → acknowledged product. Require the matching recipient and exact product. | Reject conflicting acknowledgments. Keep receiver evidence separate from the execution assertion. |
| Acceptance, customer | Delivered candidate → explicitly chosen result. Serialize the first decision per customer, order, revision and deliverable. | Reject a competing choice. Preserve other results as candidates, including late successes. Never relabel results under a later revision. |
| Settlement eligibility, independent paid verifier | Unevaluated → recorded eligible only for the accepted paid attempt with separate verified evidence. Execution-only remains ineligible. | No default approval, no payment operation. Keep the decision reference with the original service obligation. |

### Provider changes and physical handover

Apply [902.9-B-1](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/11/902x9b1.pdf)
§§3.6.5, 3.7.3–3.7.5 and 3.10.4, and
[902.4-B-1](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/902x4b1.pdf)
§§2.2.1–2.2.2 and 3.2.4–3.2.5 under [scrap-ground/1](../spec/CCSDS.md).
The following are explicit local ICD choices.

* Use [SMURF](SMURF.md) to export a new request and [SPDF](SPDF.md)
  to validate and correlate an allocation. Match the full scope, provider,
  spacecraft and exact serviceReqID. Apply the SPDF snapshot and exchange
  rules before normalization, including §3 of the ground profile and
  `spdf.reconcile` for updates. `from_spdf` accepts one versioned
  SCHEDULED Type 1 package with exact nominal UTC bounds and independently
  pinned configuration. A provider confirmation is still mandatory.
* `propose` takes a distinct operation ID and exact target. A successful
  `replace-request` installs a fresh request and full confirmed allocation
  set, superseding that request's pending children. `replace-package`
  requires one full matching replacement and supersedes only its target.
  `delete-package` deletes one pending row. `delete-request` closes
  the request. An explicit `deletePending=true` deletes its pending rows.
  False preserves them under their original constraints and references.
  A new booking MUST obtain its own allocation. Retain globally distinct
  package IDs within this journal. Report subsequent completions against
  the original parent even after replacement. A failed change keeps the
  last confirmed rows, including intervening status reports.
* `provider` consumes one authenticated ordered event stream starting
  at 1. An exact duplicate is inert. A gap is durable and suspends starts
  until all predecessors and the exact held event have been applied.
  Conflicting reuse quarantines this stream. The sequence belongs to the
  local event agreement. It is separate from SPDF version and generation.
* Physical handover is the complete provider-confirmed contact sequence
  within that pass. Apply `smurf.check_pass` to the retained request for
  aperture, start, total duration, count, signed overlap and minimum contact.
  Absence of Handover prohibits any transition. An executor can only start
  within a confirmed contact, excluding gaps. This model uses exact nominal
  schedules. Hold uncertain hard bounds before constructing these events.
  An already executing pass keeps its confirmed sequence. Renegotiating a
  live track or changing a spacecraft command is outside this subset.

The [fixtures](tests/test_reconciliation.py) explicitly construct normalized
changes, confirmations, grouped contacts and status updates. Current adapters
do not exchange those operations on the wire. A package reference binds
the original request, provider allocation handle, approved configuration
projection and full contacts. An input adapter MUST validate all provider
constraints and configuration against the agreement before constructing
a normalized event. Never guess an allocation from another booking.

### Planning

Apply [529.1-B-1](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/529x1b1.pdf)
§§3.5.3, 3.7.5.5–3.7.5.7, 3.9, 4.5.6 and 7.7 via [MPS](MPS.md).
A planning request update creates a new request instance version.
Cancellation prevents future planning use and cannot prove termination.
Retain that mapping externally. This model uses plan-only exchange.

Import the full file against an approved catalog. Pin latest references
to concrete versions. Select a released plan using an independently
approved handle, including for alternates. An unselected file cannot
activate or displace a plan. The model supports one plan identity beginning
at version 1, with strictly increasing effective times and predecessor-based
revision lists. Hold patch plans, unsupported edits, unapproved activation
and ambiguous timing. Compare each full activity set to the preceding one,
including exact versions for additions, modifications and deletions. An
unchanged version requires identical semantics. Do not reuse a deleted key.

For §4.5.6.4.1.2–3 this local ICD interprets each revision interval as
the earliest planned start through the latest planned end of its changed
activities. Use the predecessor's planned times for deletions and the
current times for additions and modifications. Each item MUST overlap
the successor period. Order entries by nondecreasing planned start and
require nonempty, ordered, nonoverlapping revision groups. Compare the
nominal UTC values here. Check uncertainty separately at dispatch.

At the successor's planned period start it supersedes its predecessor
for subsequent starts. Require the whole possible start interval inside
the selected plan's validity, period, activity bounds and any fixed start.
Shrink windows by the independently supplied UTC error bound. Hold
uncertainty across a transition and never fall back to the predecessor.
Even an unchanged activity changes its plan binding. A new selection
cannot reset the use, undo revocation or revive old pending work.

### Authority, retry and feedback

Use [Operator API](../spec/OPERATOR_API.md) §§4.7 and 4.9 and the
[context](../spec/EXECUTION-CONTEXT.md) and [service](../spec/SERVICE-MODES.md)
contracts. All methods are internal to an authenticated owner. A caller
MUST verify transfer identity, ACLs, applicable profiles, exact bytes,
keys, current status, limits, input and immutable configuration, and all
service and vehicle preconditions. A `Verified` value is the trusted
projection of that work. Never accept it from a client. Use the original
approved context digest and ordered opaque references for each assignment.
Check paid funding independently when required. Recheck authorization and
terms immediately before dispatch. Authentication and permission to
recover historical outcomes are required even after expiry.

* `approve` reserves a proposed assignment. Only `claim` consumes its use
  and takes operational ownership. Compare the exact verification record
  on retries. Use fresh authority, attempt ID and immediate predecessor
  for a replacement of the same task. A new task has no same-task
  predecessor. Preserve the prior effect barrier across revisions.
  All claims in this single-effect journal count toward one original try
  plus the approved replacement budget. Revisions MUST NOT increase that
  budget or promote non-repeatable work to repeatable. Keep the primary
  worker, issuer and post-downlink classification fixed. Retain every
  required activity key and package dependency. Selecting a different
  package requires a new confirmed allocation and exact assignment.
* Only explicitly marked standalone post-downlink compute may change
  workers here. Independently authenticate both input-owner release and
  backup-provider permission for the exact input digest, worker and new
  attempt. Preserve task, deliverable, terms and input. Never infer either
  permission from the physical pass or a delegation.
* `transfer` is a separate administrative check for an externally verified
  one-link delegation. Require explicit depth permission, subject continuity,
  exact parent, unchanged scope and audience, narrower or equal bounds,
  exclusive transfer evidence and unused identities. The immutable scope
  covers recipient, capability, constraints, retries and fanout. Check
  signatures, issuance under an effective parent and all inherited rules
  before this step. Reserve both identities permanently. The Rust context
  verifier accepts direct roots only. Delegated execution MUST be declined.
* A fence is authoritative evidence preventing a later start. Operator
  revocation, loss of contact and timeout are insufficient. Require a
  fence for every displaced attempt. For non-repeatable or unknown work
  require affirmative non-execution too. Only explicitly repeatable compute
  with remaining replacement budget may overlap an unresolved prior result.
  A known success blocks another start. An assertion arriving after another
  worker started remains attached to its own attempt.
* `dispatch` commits possible dispatch, then rechecks current authority,
  assignment, time, supersession and fencing before the simulated start.
  Use a trusted nanosecond clock including drift and dispatch latency.
  Hold on rollback, uncertainty touching the exclusive deadline or missing
  clock evidence. The simulation performs no physical effect. A real worker
  MUST repeat all gates at actual start under exclusive control.
* Verify historical receipts against the original chain, retained start
  evidence and product bytes. Receiver acknowledgment, buyer choice and
  settlement decision references MUST come from independent authenticated
  observations attached to that exact attempt. This model records only a
  positive paid assessment under a contract requiring customer acceptance.
  Apply funding, deadlines, disputes, prior releases, fee policy and all
  agreed conditions outside the journal before recording it.

## Persistence and limits

Provision one local SQLite file per isolated test or operational simulation.
Use `Journal.create` exactly once and `Journal(path)` to reopen it. All
writers share this one database with reliable locking and durable storage.
`BEGIN IMMEDIATE` serializes decisions. Full snapshots and their predecessors
are retained with synchronous FULL commits. Never copy the file to make
another active owner. Recovery after a possible dispatch retains unknown
even if the final check or commit failed. An uncommitted claim has no effect.
The guarantee is at most one accepted candidate per revision and deliverable
under this single-owner model. It makes no distributed exactly-once claim.

One file models one scoped stream, one customer order, one logical effect
and a single task and deliverable per revision. It conservatively serializes
even unrelated changes in that stream. A deployment MUST provide global
issuer and coordinator uniqueness, effect conflicts and durable ownership
across any larger namespace. Authenticate and retain raw files, markings,
catalogs, definitions, external evidence and opaque handle mappings in the
associated immutable archive. Before admitting traffic verify storage
integrity, freshness and continuity externally. Stop on loss, rollback,
corruption or storage errors. The model has no rollback detector or pruning.

Rejected methods raise `GroundError` and roll back. Conflicting event IDs
record a durable hold. The trusted intake MUST serialize validation and
dependent work, retain rejected evidence and call `hold` for any unresolved
external change, including failed correlation, before resuming other traffic.
Permanent quarantine requires external investigation. There is no automatic
clear, retry, worker transport, funds movement or conformance claim.

## Reproduce

Follow the [ground setup](README.md). Run from the repository root with
the pinned schema directory set. For the second check use a populated
locked Cargo cache and an isolated native target directory.

```sh
python -B -m unittest discover -s ground/tests -p 'test_reconciliation*.py' -v
set -o pipefail
cargo run --locked --offline -q -p scrap-core --example reconciliation_context | python -B -m ground.tests.reconciliation_context
```

The first suite uses synthetic trusted verification events. It exercises
real adapter input and confirmations, overlapping plan files, restarts,
competing owners, injected failure, missing storage and out-of-order
feedback. The second pipes the [Rust verifier example](../scrap-core/examples/reconciliation_context.rs)
directly to a [local test consumer](tests/reconciliation_context.py).
It uses public test keys, real signed context bytes, grant, request and
receipt verification and an independent pinned assignment. It rejects a
different signed recipient and an expired admission and replays the durable
result after expiry. These are precomputed observations for a simulation.
Service checks are fixtures. The pipe is not a production trust boundary.
