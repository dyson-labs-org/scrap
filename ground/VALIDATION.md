# Ground adapter review evidence

[Issue #22](https://github.com/dyson-labs-org/scrap/issues/22) covers the
shared file boundary under [scrap-ground/1](../spec/CCSDS.md). The checks
below use local reference data and synthetic examples.

| Criterion | Specification or implementation | Evidence | Status |
| --- | --- | --- | --- |
| Isolate XML processing from the core, C verifier and transport | [Ground-only Python package](README.md) | No Rust or Cargo changes. Locked workspace tests and core build without default features passed. No XML dependencies in the core or FFI dependency trees. | Satisfied |
| Pin SMURF, SPDF, common entities and MPS imports and restrict resolution | [Schema validation](scrap_ground/xml.py) and the parent [digest manifest](../schemas/ccsds/SHA256SUMS) | Offline checks exercise the tagged DDOR files, common definitions and three MPS entry schemas. Negative controls cover the namespace suffix, other editions, unavailable or modified dependencies, remote references and prohibited XML features. | Satisfied |
| Provide typed agreement, environment, time, error and retention boundaries | [Records](scrap_ground/model.py) and [time conversions](scrap_ground/time.py) | Tests compare source scope, original bytes and digest, preserve metadata, separate test from operational input, reject unresolved MPS object versions and exercise unsupported time systems. An opaque external reference has no authorization or payment semantics. | Satisfied |
| Offline smoke tests and conservative time handling | [Tests](tests/) and [parent time cases](../test-vectors/ccsds/cases.json) | Positive SMURF, SPDF, MPS request, response and plan instances. Boundary tests exercise year rollover, precision loss, uncertainty at expiry and a proposed interval wider than the intersection. | Satisfied |

## Namespace regression

At `257ab30` the 13 existing tests passed. Both request roles accepted
the scalar control, but also accepted an unapproved element or attribute
inside `argSpecValue` (four failed subtests). The pinned MPS schema uses
`xs:anyType` there. Root checks and XSD validation alone missed these names.

The [XML tests](tests/test_xml.py) now exercise the shared check on expanded
element and attribute names throughout the document. Both roles reject the
four original cases and a nested CSSM element. Alternate MPS and schema-instance
prefixes, unused declarations, unqualified local fields and an explicit MAL
type pass. SMURF and SPDF accept renamed schema-instance prefixes on inert
hints and reject a foreign header attribute. Positive controls compare
the original bytes and SHA-256 digest. All 15 ground tests pass offline.

This policy checks namespace membership. XSD still checks structure,
qualification and type values. An approved namespace does not establish
the meaning or suitability of a value in open content.

## Evidence boundary

Follow the [package setup and test instructions](README.md) and
[prepare the pinned data](../schemas/ccsds/README.md) before testing offline.
The synthetic [request](tests/fixtures/request.xml) and
[response](tests/fixtures/response.xml) have the same user reference.
The planner instance has a separate identity. The response records planning
status only. The existing [plan](../test-vectors/ccsds/plan.xml) is a
separate sample. Both published DDOR instances pass XSD validation despite
the request reference mismatch documented in the parent profile.

The package relies on the caller's authenticated transfer and retained
agreement records. It cannot certify a peer, store evidence on its own,
authorize a command, or release payment. Message mappings belong to
#10–#12, reconciliation to #13, broader regression coverage to #23 and
independent exchange evidence to #16. No formal CCSDS conformance is claimed.
