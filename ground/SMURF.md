# SMURF output under scrap-ground/1

[Exporter](scrap_ground/smurf.py) for one authenticated partner, agreement,
spacecraft and environment per file. Select `Family.SMURF`, `Role.OUTPUT`,
`902.9-B-1`, `SANA_Release-20260526` using the [ground setup](README.md).
This implements a bounded subset of [902.9-B-1](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/11/902x9b1.pdf)
with the [pinned CSSM and common schemas](../schemas/ccsds/README.md).
It makes no conformance claim.

## Support matrix

| 902.9 class family (Annex A2.1.5) | Local support | Offline evidence in [test_smurf.py](tests/test_smurf.py) |
| --- | --- | --- |
| Structure and header §3.2 | One or more operations in input order, exact origin and UTC generation time, positive version, purpose, description, classification. TEST or OPERATIONAL from authenticated scope. | `test_single`, `test_batch`, `test_operational` |
| Communications planning §3.3 | Unsupported | `test_atomic_unsupported` |
| Reports §3.4 | Unsupported | `test_atomic_unsupported` |
| Data entity requests §3.5 | Unsupported | `test_atomic_unsupported` |
| Online new §§3.6.2–3.6.12 | Type 1 with one configuration profile, optional SICF, trajectory and event sequence references. No inline definitions, overrides, Type 2 or DDOR details. | `test_single`, `test_identifiers_and_omission`, `test_reject_unrepresentable` |
| Replace request §3.6.5, delete or replace package §3.7 | Unsupported | `test_atomic_unsupported` |
| Submission §3.8 | Unsupported | `test_atomic_unsupported` |
| Basic constraints §§3.9.3–3.9.4 | One BasicPass and one or more named site/aperture pairs. No positions. | `test_bounds`, `test_pass_boundaries`, `test_batch` |
| Enhanced constraints §3.10 | Handover only (§3.10.4). Others unsupported. | `test_handover`, `test_bounds`, `test_atomic_unsupported` |

## Use and limitations

After setup, run `python -B -m unittest discover -s ground/tests -v`.
The executable fixtures include a synthetic reconstruction of the tagged
XMM single pass, a second operation with handover and invalid requests.
From the repository root, reproduce a batch without a transfer service.

```python
from ground.tests.test_smurf import INPUTS, ICD, SOURCE, HEADER, SINGLE, MULTI
from ground.scrap_ground.smurf import export_smurf

result = export_smurf(INPUTS, ICD, SOURCE, HEADER, (SINGLE, MULTI))
assert len(result.keys) == 2
assert result.record.source == SOURCE
```

The requester reserves unique operation IDs and scoped service IDs in
durable storage before export. The exporter writes each `requestID` and
`serviceReqID` separately, rejects duplicates within a batch and returns
`(Scope, provider, spacecraft_id, serviceReqID)` for each operation.
The trusted ICD binds the external `spaceUserNode` to the canonical ID.
Keep this mapping unambiguous across aliases. Retain both IDs, exact
validated bytes, digest, transfer markings and authenticated agreement.
Across exports, serialize reservations and replay the original artifact
for an identical retry. Enforce retention and marking policy before transfer.

By default the agreement reference is required. 902.9 table 3-2 allows
omission. Set `Agreement.omit_smurf_agreement_ref=True` only under the
[explicit ICD option](../spec/CCSDS.md#3-correlate-without-substituting-identities).
The source scope must still agree and a conflicting reference fails.
For zero or more allocations, match SPDF `serviceReqRef` only to the scoped
`serviceReqID` ([902.4-B-1 table 3-2](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/902x4b1.pdf)).
Hold an absent or ambiguous origin. Never use the operation ID, filename
or a grant as the link.

Pass a tuple of `NewOnline` operations. Signal any unmapped constraints in
`unsupported_constraints`. Never discard unsupported input while mapping.
An unsupported operation or constraint raises `GroundError(Code.PROFILE)`
for the whole file. Inconsistent bounds and duplicate IDs raise `Code.HOLD`.
The [validator](scrap_ground/xml.py) checks every emitted file offline before
returning it. No partial output is submitted.

## Physical limits

- Ignore header start and end for online requests. Supply exact UTC Code B
  times with Z and up to nine fractional digits. Preferred values must
  fit all supplied inclusive start and duration bounds. Duration is integer
  seconds. The minimum defaults to zero, the maximum to unbounded. This
  subset requires a positive preferred duration and limits positive integer
  fields to 32 unsigned bits. Aperture preference is stable in ascending
  numeric order, with 1 highest and the default.
- Without Handover a station handover is forbidden. Table 3-18 calls the
  minimum single contact duration `minimumSingleDuration`. The pinned
  XSD requires the spelling `minimunSingleDuration` when supplied. Agree
  this spelling with the peer. Overlaps are signed 32-bit seconds on the
  wire. A negative overlap permits a gap within the specified limits.
- `check_pass` screens ordered nominal `Contact` intervals in Unix
  nanoseconds. This ICD counts each transition, uses previous end minus
  next start as overlap, and measures total elapsed span including gaps.
  Enforce every single duration, allowed aperture and handover count.
  A preferred aperture is a ranking, not an exclusion of other named
  choices. Neither retries nor delegation can bypass these checks.
- Establish availability, approved definitions, contact relationships,
  clock uncertainty and separate authority before acting. Apply the
  [ground interval rules](../spec/CCSDS.md#4-convert-time-without-enlarging-authority)
  to hard bounds. A request never establishes allocation, dispatch,
  execution, delivery, acceptance or payment. Scheduling, persistence,
  reconciliation and live antenna access are outside this adapter.
