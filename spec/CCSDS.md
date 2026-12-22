# Appendix — Ground interoperability (`scrap-ground/1`)

**Draft bilateral profile.** This appendix defines requirements for the ground
systems that select it. It makes no claim of CCSDS conformance. Capitalized
MUST, MUST NOT, SHOULD and MAY have their [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119)
and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174) meanings. Selection,
restrictions and hold decisions below are SCRAP rules unless attributed to
a source.
See the [v1 implementation assessment](../ground/conformance/README.md) for tested directions and exceptions.


## 1. Select each interface independently

A partner MAY exchange only files, only use a negotiated service, or implement
no ground interface. The scheduler and vehicle controller stay with the
mission operator. The offline commercial pilot requires none of these roles.
XML, schema processing, and live service bindings stay outside the satellite
transport, core library and C verifier.

| Local role | Edition | Selectable exchange |
| --- | --- | --- |
| `smurf-output` | 902.9-B-1 | Emit `srvMgtUtilReq` with `newOnlineSrvPkgReq`, e.g. DDOR Type 1. |
| `spdf-input` | 902.4-B-1 | Ingest `servicePkgEntity` with `servicePkg` allocations, e.g. DDOR Type 1, against a known request. |
| `mps-file-producer` | 529.1-B-1 | Write any agreed subset of F.1 `MPSPlanningRequestFile`, F.2 `MPSPlanningResponseFile`, F.3 `MPSPlanFile`. |
| `mps-file-consumer` | 529.1-B-1 | Read the separately agreed subset of F.1, F.2 and F.3. |
| `mps-mal-provider` | 529.1-B-1 | Offer named live services and capability sets as provider. |
| `mps-mal-consumer` | 529.1-B-1 | Invoke named live services and capability sets as consumer. |

[529.1 Annex A, A3.2–A3.4](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/529x1b1.pdf)
allows optional services and file formats independently. For live Mission
Operations Message Abstraction Layer (MAL) use, name each service, conditional
and optional capability sets, operations, information model subset, binding
and endpoint. For example, S.1 Planning Request includes S.1.1
(`submitRequest`, `getRequestSummaries`, `getRequestStatus`). It does not
imply S.1.2 cancellation. Observe the selected service's mandatory requirements.
File encoding (§7.3) cannot be assumed to work as a live service binding.
No live service is enabled by default.

Use [Operator API §4.2](OPERATOR_API.md) for discovery. Before exchange both
peers MUST authenticate and confirm the exact profile version, complementary
directions, editions, message and feature subsets, environment and applicable
schema and time configuration in an [interface control document](CCSDS-ICD.md)
(ICD). A provider receiving SMURF or producing SPDF can agree directly via
that ICD. Discovery alone grants no access. An absent role is unsupported.
Reject an unknown version, unselected operation, missing required capability,
unhandled extension or inconsistent selection. Never silently drop a constraint,
translate to a different edition, invoke a service in place of a file or fall
back to a weaker profile. Renegotiate changes before use.

## 2. Pin and validate the exchange

Use the [local pin manifest](../schemas/ccsds/SHA256SUMS) and
[preparation instructions](../schemas/ccsds/README.md). For each selected file
family agree on its exact root name, namespace, release, schema entry point
and digest set including every include/import.

- [902.9-B-1 §§2.2–2.3, Annex C](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/11/902x9b1.pdf)
  describes the schema mapping. Its informative Annex C gives
  `urn:ccsds:schema:cssm:1.0.0`. The [tagged CSSM release](https://github.com/CCSDS-CSSM/902Releases/releases/tag/SANA_Release-20260526)
  instead uses `urn:ccsds:schema:cssm` for both `902x09b01-SMURF.xsd`
  and `902x04b01-SPDF.xsd`. This profile selects the tagged value. Reject the
  suffix variant even when local names match. Never rewrite the namespace.
  See also [902.4-B-1 §§2.2–2.3 and Annex C](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/902x4b1.pdf).
- For MPS use [SANA record 2, MPSFileFormats-1.0.zip](https://sanaregistry.org/r/mpsfileschemas/records/2),
  not a moving latest alias. Use the selected root's same-named XSD.
  [529.1 §§7.2–7.5](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/529x1b1.pdf)
  separates `urn:ccsds:schema:mo:mps` from `urn:ccsds:schema:mo:mal`.
  Apply the XSD qualification rules even to local elements.

Before accepting input, enforce authenticated transfer, access rights,
markings and size limits. Disable DTDs, external entity resolution, XInclude
and network fetches. Resolve only approved, digest-verified local schema
dependencies. Ignore instance schema hints. Reject unexpected namespaces,
missing or altered dependencies and schema failures. Validate outbound files
against the same agreement. Preserve original bytes and digest under the ICD.
XSD success still requires the checks below. The adapter belongs to #22.

## 3. Correlate without substituting identities

Maintain an authenticated ground record for each exchange. Scope external
keys by environment, peer, agreement and mission. Link them to the relevant
customer order and revision, coordinator task and, when available, attempt,
issuer-scoped grant and deliverable from [SCRAP §2.7.1](SCRAP.md).
Retain explicit many-to-many associations. Do not infer an attempt from a
package or substitute external IDs for internal ones. A SCRAP job can have
zero external references. The links do not change signed bytes or establish
portable signed context (#8).

**Request output.** Under 902.9 §§3.2.4–3.2.5 and 3.6.2–3.6.5 the requester
assigns `requestID` for the request and, for a new online service package,
a `serviceReqID` unique within
`(serviceAgreementRef, spaceUserNode)`. Require the agreement reference
explicitly by default. The [SMURF exporter](../ground/SMURF.md) MAY omit it
only under an authenticated ICD that selects omission and binds the exchange
unambiguously to one agreement. Reject any conflicting reference. Retain
the agreement, both IDs, the spacecraft alias and selected
configuration, aperture and pass constraints. A replacement requires explicit
support and links via `serviceReqRef` to the prior service request. A station
handover is **forbidden** when `handover` is absent (902.9 §3.10.4.1).
When agreed and present enforce maximum handovers, overlap bounds and any
minimum single duration. Station handover never authorizes processing
failover. Changing workers remains subject to [SCRAP §§5.3, 10.4](SCRAP.md).

**Allocation input.** Resolve the agreement through the authenticated
exchange. A partner can supply its originating request record separately
without selecting SMURF output. For a SMURF origin, `serviceReqRef` MUST
equal the exact `serviceReqID` for that agreement and `spaceUserNode`
(902.4 §3.2.4, table 3-2). Reject a mismatch. Hold ambiguous or missing
origins. Record each provider `servicePackageID`, track start and stop,
status, configuration and aperture separately (§3.2.5). Check station and
schedule constraints before applying the allocation. A missing or unknown
status MUST NOT be interpreted as confirmation.

**MPS files.** For F.1 retain the user's `userReference`. For F.2 distinguish
the planner-assigned request `instance`, status and zero or more output plan
references, including alternate or updated results (529.1 §§4.5.5, 7.6.2).
For F.3 preserve the plan identity, version, revision lineage, activities and
release state (§§4.5.6, 7.7). A plan-only exchange can use an explicit ICD
mapping. Resolve object references by domain, area, type, key and version
(§7.3.2.4). Use header defaults or type context only when unambiguous. Version
zero in a reference means latest. Hold until resolved to an immutable version
and retain both references. Never let a later lookup retarget a prior attempt.

Separate test and operational stores. Check `utilizationReqStatus` (`TEST`
or `OPERATIONAL`), `servicePkgUsage` (`INTERFACE-TEST` or `OPERATIONAL`
in this subset), and the authenticated MPS environment against the ICD.
Reject conflicting markings. Deduplicate identical deliveries by scoped
exchange ID and digest, return the earlier acknowledgment, reject changed
bytes under the same ID, and hold gaps, conflicting versions and out-of-order
updates for reconciliation. Keep predecessors through updates and cancellations.

## 4. Convert time without enlarging authority

Start with the verified effective `[start, deadline)` from
[SCRAP §2.7.3](SCRAP.md). Convert its two whole Unix second bounds exactly
and preserve their inclusivity separately in the ground record. No external
file supplies those grant bounds. The following restrictions are specific to
this profile.

| Representation | Rule | Example at Unix second 1735689599 |
| --- | --- | --- |
| CSSM UTC ASCII Time Code B | Gregorian year, ordinal day 001–365 or 366 in leap years, UTC, mandatory Z, optional decimal point with 1–9 digits | `2024-366T23:59:59Z` |
| MPS file MAL::Time | Calendar date, exactly three fractional digits, no zone suffix | `2024-12-31T23:59:59.000` |
| MPS file MAL::FineTime | Calendar date, exactly nine fractional digits, no zone suffix | `2024-12-31T23:59:59.000000000` |

For MPS, configure `defaultTimeSystem` explicitly (529.1 §4.4.1 and A3.1,
C.2). Use the applicable request or plan `timeSystem` when present, otherwise
the configured default. This subset requires UTC for both. Reject an unsupported time system at
negotiation or file validation. Hold any dependent conversion and
dispatch if the system is unsupported or configuration is missing. Never infer UTC from the host, a missing
zone or an empty identifier. Use the field's declared type (§7.3.2.1–2).

Validate calendar and clock fields independently of XSD patterns. Reject
invalid days, hours outside 00–23, minutes or seconds outside 00–59, offsets
and unsupported precision. Hold leap-second ambiguities, unknown clock
smears and conversions without a trusted UTC mapping. Use exact integer
arithmetic or equivalent, preserving the original value, scale, precision
and uncertainty. Zero padding does not improve accuracy. If the target loses
a nonzero digit, hold the conversion. Never round a fractional start down,
round an end up, or round a clock reading into a window.

A preferred pass start and duration (902.9 §3.9.3) are scheduling inputs.
Enforce any earliest and latest pass starts as specified. An inclusive
latest start cannot carry the exclusive grant deadline verbatim. A tracking
interval (902.4 table 3-3) reserves resources. MPS validity and trigger
times describe planning. None changes a grant. Where an agreed hard
scheduling constraint applies to actual start, retain its original endpoint
semantics and intersect with the grant. For an agreed half-open track
`[a,b)`, this gives `[max(start,a), min(deadline,b))`. Hold empty,
ambiguous or outward-expanded conversions. Retain any independent
completion or coverage requirements. Never substitute a delivery,
receipt, customer acceptance or settlement deadline for a start bound.

The caller MUST recheck the entire possible start interval per SCRAP §2.7.3
against both grant and applicable restrictions just before dispatch and at
queued execution. Include conversion and clock error. A point exactly at
the deadline is outside. Uncertainty touching it from below requires a hold.
An integral clock sample alone does not prove an exact instant.

## 5. Decisions and evidence

Reject malformed, conflicting and unsupported exchanges with a scoped error
and no operational effect. A hold preserves evidence for reconciliation
and prevents dispatch or other dependent effects. Acknowledge transport
receipt separately from validation and application. A successful exchange
can update planning records only.

- A request asks for service. A package allocates resources. Neither grants
  execution authority. Planning approval or a released plan cannot authorize
  a spacecraft command.
- A verifier such as the proposal in [PR #5](https://github.com/dyson-labs-org/scrap/pull/5)
  can only check its supported grant subset. Reject unsupported delegation,
  operations or constraints. Never strip fields or rely on an XML validator
  in its place. If mandatory external checks are unavailable, the caller
  MUST hold even a cryptographically valid grant. Enforce replay, the final
  clock check and independent vehicle controls outside the file exchange.
- An execution assertion and a delivery acknowledgment describe different
  observations. Neither establishes customer acceptance. Acceptance alone
  cannot release payment. Existing paid terms, evidence and settlement
  checks still apply. No exchange here settles a commercial obligation.

## 6. Reproduce the checks

Run `python3 test-vectors/ccsds/verify.py` with Python 3.10+ from the
repository root. [Cases](../test-vectors/ccsds/cases.json) use a symmetric
error bound in nanoseconds. `inside` is a time comparison only. The
[released test plan](../test-vectors/ccsds/plan.xml) deliberately omits
`timeSystem` and uses the configured UTC default. Its validity happens to
match the example grant. No code derives a grant from this plan.

Run the [separate schema checks](../schemas/ccsds/README.md) against the
pinned DDOR pair. The tagged request uses `MEX-DDOR-Service-Request-0001`
while the package references `MEX-Service-Request-0001`. Both documents
validate individually. Reject their association per table 3-2. Synthetic
controls also check the spacecraft, test environment and omitted handover.
These fixtures exercise selected rules, without demonstrating a live service or partner exchange.
