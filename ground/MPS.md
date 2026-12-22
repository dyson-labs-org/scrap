# Mission planning file exchange

This is an offline subset of [scrap-ground/1](../spec/CCSDS.md) for
[CCSDS 529.1-B-1](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/529x1b1.pdf).
It makes no claim of full conformance. Negotiate each row separately in
the [ICD](../spec/CCSDS-ICD.md), using the exact [pins](../schemas/ccsds/README.md)
for SANA MPSFileFormats-1.0. A producer or consumer role applies only to
the selected family. No MAL service or service capability set is exposed
(§§2.5–2.6, 3.5–3.6 and Annex A3.2–A3.3).

| A3.3 option | Family / role | [Function](scrap_ground/mps.py) | [Executable examples](tests/test_mps.py) |
| --- | --- | --- | --- |
| F.1 request (§7.6.1) | REQUEST / PRODUCER | `export_request` returns validated bytes in `.original` | one_off, bounded_standing_order, unrepresentable_request |
| F.2 response (§7.6.2) | RESPONSE / CONSUMER | `import_response` retains the received file in `.record` | response_pending_rejected, response_revised_alternatives, reference_context |
| F.3 plan (§7.7) | PLAN / CONSUMER | `import_plan` retains the file, revisions and activity links | revision_and_time, unresolved_or_unsupported_plan, any_type_requires_semantics, release_selection, plan_binding_includes_latest_resolution |

Follow [ground setup](README.md) and run from the repository root.

```sh
python -B -m unittest discover -s ground/tests -p test_mps.py -v
```

## File and object mapping

Each function takes the pinned directory, trusted agreement, authenticated
transfer source, request or XML bytes, and a scope-matched immutable
`Catalog`. Populate it from an approved snapshot for exactly one
peer, agreement, mission and environment. Check the transfer rights and
mission-specific dictionary (planning periods, user access, activity
definitions, argument names and values) before use. This adapter checks
reference membership and scalar shape. It does not load definition files
or evaluate mission-specific argument ranges.

- **F.1** maps the caller's unique reference, period, PlanningUser, description
  and SimpleActivityDetails with explicit ActivityDefinition versions and
  one nonempty string per named argument. Maintain the mapping to the immutable
  order revision outside the file. Optional validity uses exact UTC millisecond
  bounds. A standing order requires validity and a positive whole-second
  cadence. It uses one ActivityNode with TemporalRepetition starting at the
  validity start, absolute spacing and zero tolerance (§§4.5.5.3.2, 4.6.9.4.1).
  A one-off omits repetition. Supply all unrepresented critical requirements
  in `critical_constraints` to stop export. Use the exact request, activity,
  reference, interval, tuple and scalar types. Subclasses may carry additional
  requirements and are held instead of being flattened. Never discard constraints or
  substitute a grant deadline for a planning boundary.
- **F.2** supply the expected `user_reference` from the scoped request index
  or an explicit ICD mapping. Keep the planner's RequestInstance and version
  separately. Missing status and REQUESTED are pending observations. Preserve
  errors, statusInfo, and zero or multiple output Plan references, including
  updated alternatives. REJECTED and other pre-planning statuses with output
  refs are held. A concrete output reference identifies a candidate pending
  separate plan resolution. No status proves execution.
- **F.3** accepts full plans, including empty plans. Retain alternate flag,
  precursor and ordered revision entries (§4.5.6). A same-key precursor
  must immediately precede the new version. This subset accepts one
  activity per logical key (domain, area, type, key) in a full plan and
  one change per such key per concrete revised plan, even across revision
  entries (§§7.3.2.4, 4.5.6.4.1). Comparisons with distinct baselines remain
  independent. NEW and MODIFIED require exact current versions. DELETED
  requires the absence of every version of the activity. Confirm revision chronology
  against the retained history before applying updates. ActivityInstance
  sources must explicitly name MPS RequestInstance. Provision these,
  definitions, and predecessor plans in the catalog, including for standalone
  plan import. Activities need TimeTrigger start and end with planned times
  overlapping the plan period. Preserve predicted and planned times separately.
  The supported TimeConstraint fixes the planned start. Other constraints,
  triggers, durations, patch plans, events, resources and effects are held.
  Section 7.7 permits DRAFT and RELEASED only. COMPLETED fails XSD.

Resolve references by ordered domain, area, type, key and version (§7.3.2.4).
Only an omitted domain can inherit the file header domain. Concrete fields
may supply MPS area and type by context. Abstract references need explicit
area and type. Require positive versions for identities. Reference zero
requires one explicit matching `Catalog.latest` pin in `known`. Retain both
the original bytes and resolved references. Never re-resolve a stored
attempt against newer definitions. For a plan, `plan.handle()` binds the
scoped file and the concrete versions chosen for zero references. Require
a separate operator selection even for a released alternate. Compare the
operator's recorded handle via `plan.select(approved_handle)` only after
checking scope, currency, lineage, validity and applicability. Passing the
current handle automatically would defeat selection. The result identifies
the chosen plan only.

| Annex rows | Local configuration and limits |
| --- | --- |
| A3.1 C.2, C.8 | Require UTC default and UTC overrides only (§4.4.1). Agree planning period identifiers externally. No additional systems, frames or geometry configuration. |
| A3.4 I.1 | Partial core support as above. MAL::Time uses three digits. Clock uncertainty remains unknown on import. No dispatch inference. Open arguments (§7.3.2.6) must be scalar text without attributes or children. Hold response return data. |
| I.2, I.3 | Absolute start constraint only (§4.6.6.2.1), time triggers (§4.6.8.2), activity revisions on full plans only. |
| I.4–I.8 | No resources, resource constraints, geometric features, geometric constraints or functions. |

## Transfer contract and safety

Annex B1 leaves transfer to the deployment. Use an authenticated,
integrity-protected confidential channel. Check sender and recipient ACLs
per mission, file role and environment. Derive `AuthenticatedSource` from
verified transfer metadata only. Isolate test and operational credentials,
queues and storage. Preserve exact bytes, digest, markings, mapping and
catalog under the agreed retention policy even for held files.

The caller owns durable sequencing and reconciliation. Atomically bind
scope and exchange ID to the digest. Return the stored acknowledgment on
exact retry, reject a different digest and hold stale, conflicting or
missing revisions. Keep separate acknowledgments for receipt, validation
and application. Authenticate replies and correlate errors by exchange ID.
Use scoped `GroundError.code` and a sanitized reason at the boundary
([Operator API §§2, 6](../spec/OPERATOR_API.md)). Reject structural errors
and mismatched roles or sources. Quarantine held semantics for operator
review. No failed exchange may advance application state.

File exchange never issues a grant, reserves a station, authorizes commands,
asserts execution or delivery, records buyer acceptance or initiates payment.
Apply independent operator authorization and the full grant, replay,
time and vehicle checks before dispatch
([SCRAP §§2.6–2.7, 4.1, 5.7](../spec/SCRAP.md)).
