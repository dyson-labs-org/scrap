# Import a service allocation

The [SPDF module](scrap_ground/spdf.py) implements a named-aperture Type 1
subset of [scrap-ground/1 §3](../spec/CCSDS.md) against CCSDS 902.4-B-1
§§2.2, 3.2–3.4 and Annex A. Follow the [offline setup](README.md) first.
A snapshot records the provider's schedule. It supplies no execution
authority, result, delivery proof, buyer acceptance or payment instruction
([SCRAP §§4.2, 4.4, 6.8](../spec/SCRAP.md)). It cannot change token usage
or status under [Operator API §4.7](../spec/OPERATOR_API.md).

## Correlate one body

Call `import_spdf(validator, data, source, origins, error_ns=bound)` with a
pinned SPDF input validator, exact bytes, trusted transfer identity, the
authenticated request index and an ICD UTC error bound in nanoseconds.
Authenticate the sender and enforce access and marking rules outside the
parser. Retain incoming evidence even on quarantine. Persist successful
`Allocation.record` objects including the bytes, digest, scope, mapping,
transfer markings and exchange ID under the agreed retention policy.

Each origin is the tuple
`(scope, mapping.provider, mapping.spacecraft_id, serviceReqID)`.
Use the negotiated Scope (peer, agreement, mission and environment) and
the same stable mapping of spaceUserNode to spacecraft on both sides.
Index one entry per authenticated originating operation, preserving
multiplicity. Never construct origins from the inbound SPDF. SMURF output
support is optional. Retain requestID separately for operation history
(902.9 §§3.2.4–5 and 3.6.4, table 3-8). A filename, grant ID or requestID
cannot replace serviceReqID. Exactly one key must match serviceReqRef
(902.4 table 3-2). Quarantine missing or ambiguous matches on `Code.HOLD`.
A mismatch with the negotiated spacecraft alias gives `Code.SOURCE`.
On any failure block all dependent processing.

The header preserves usage, origin, generation instant, optional version
(up to 20 characters) and security classification. Test credentials only
admit INTERFACE-TEST. Operational credentials only admit OPERATIONAL.
OTHER is quarantined with `Code.ENVIRONMENT`. Keep separate stores and
queues. Header start and end, when present, must equal the extremes of
the tracks (§3.2.3.3). Zero packages without such bounds is valid.
Each package retains its own identifier, site, aperture, times and optional
status (tables 3-1 and 3-3). Duplicate package IDs hold the whole snapshot.
A missing, unknown or even SCHEDULED status cannot enable dispatch.

## Resolve Type 1 before use

For each package, supply a trusted ICD `Manifest` to
`resolve(allocation, package, manifest, definitions)`. Approve and persist
the manifest independently. Bind it to `allocation.handle(package)` for
that exact observation. Classify services explicitly as single,
complementary (needed together) or backup (requires separate selection).
Multiple rows never imply redundancy. The caller checks grouping,
completeness and allowed alternatives across all relevant snapshots.

Pin exactly one SHA-256 digest of immutable definition bytes for every
distinct reference. Each key is the pair of CSSM attribute name and
identifier. Include all profiles, their DDOR patterns, and any referenced
event sequence, trajectory and SICF. This local ICD uses nonempty UTF-8
JSON objects mapping resource-qualified parameter names to string values.
The operator supplies these approved projections and validates units,
ranges and required references. No network or external file lookup occurs.
The resolver holds changed or missing inputs and duplicate keys. It
replaces only existing parameters of profiles, sequences and scan
patterns with explicitly approved per-reference overrides. It returns
sorted effective values alongside the manifest and the original profile
groupings. A repeated reference uses the same values throughout a package.

Supply `Pin.overrides` as a tuple of two-element tuples, for example
`(("link.rate", "2"),)`. Use `()` for no changes. Each name and value
must be a nonblank string. A mapping, list or bare string cannot stand
in for either tuple. An invalid entry anywhere in the manifest raises
`GroundError(Code.HOLD)` and leaves the approved definitions unchanged.
The JSON definition format is independent of this local representation.

These are **local ICD overrides**. The pinned CDE declares only abstract
`abstractModCProfParm` and `abstractModESeqParm` elements without concrete
substitutions. Inline extensions cannot pass this schema. Reject them
instead of silently skipping them. Type 2 is unsupported (`Code.PROFILE`),
including when the pinned schema lacks a concrete configuration wrapper.
No formal conformance or partner exchange is claimed.

## Apply update policy

This ICD treats each body as a full snapshot. Call
`reconcile(current, incoming)` within a durable transaction for the key.
An identical retransmission returns the current snapshot. Changed markings
or conflicting exchange content require review. A revision needs a fresh
exchange, strictly later generation even under uncertainty and exactly
the next positive version. Gaps and changes involving unversioned data
hold for reconciliation under scrap-ground/1 §3. Establish the initial
snapshot separately. Partners using deltas or a fixed format version need
a different update agreement.
Maintain the exchange history and prevent reuse across older snapshots
outside this pairwise check. Retain quarantined revisions and suspend
dependent actions until reconciled. Revalidate manifests for new snapshots.

Before any use, check station, pass and handover constraints against the
original request. Narrow track times with `Interval.track` and independently
intersect with verified authority. Unknown uncertainty (the default)
prevents track use. This importer performs no scheduling or failover.

## Reproduce the evidence

Run `python -B -m unittest ground.tests.test_spdf -v` with the pinned
release directories. The [tests](tests/test_spdf.py) exercise both
unchanged tagged pairs, capture and environment checks, scoped and
ambiguous keys, zero and multiple packages, interval boundaries, explicit
service relationships, definition drift, override resolution, unsupported
forms and update ordering. Both DDOR files validate, then correlation holds
because `MEX-DDOR-Service-Request-0001` differs from
`MEX-Service-Request-0001`. The single-pass pair correlates successfully.
