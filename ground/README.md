# Ground file validation

This Python package implements the structural boundary of
[`scrap-ground/1`](../spec/CCSDS.md). Use it from a repository checkout.
The only extra dependency is [lxml](https://lxml.de/resolvers.html) for
XSD validation with a custom resolver. The Rust workspace, embedded
verifier and satellite transport have no dependency on this directory.

See the [acceptance evidence](VALIDATION.md) for scope and limitations.
For the complete tagged example set, cross-record checks and CI command,
follow [Offline CCSDS regression](REGRESSION.md).

## Reproduce locally

Use Python 3.12 in a fresh environment, and prepare the two pinned releases
using the [schema instructions](../schemas/ccsds/README.md). Install the
dependency during preparation. Run from the repository root.

```sh
python -m pip install -r ground/requirements.txt
export SCRAP_SCHEMA_DIR=/absolute/path/to/scratch
python -B -m unittest discover -s ground/tests -v
```

The tests require no network or credentials. They reuse the tagged DDOR
pair, the original [UTC fixtures](../test-vectors/ccsds/cases.json) and
[test plan](../test-vectors/ccsds/plan.xml). The two XML files in
`tests/fixtures` are synthetic MPS request and response examples for the
test mission. Each is tested individually. The published DDOR pair passes
XSD validation even though the request identifiers disagree.

## Select one role under a trusted ICD

The application supplies a verified transfer identity, receiver access
decision and immutable [agreement](../spec/CCSDS-ICD.md). Never populate
`AuthenticatedSource` from assertions inside a document. Here is a test
example for the plan fixture.

```python
import os
from pathlib import Path

from ground.scrap_ground.model import (
    Agreement,
    AuthenticatedSource,
    Environment,
    Family,
    Role,
    Scope,
    Selection,
)
from ground.scrap_ground.xml import Validator

scope = Scope("P", "test-42", "test-mission", Environment.TEST)
selection = Selection(
    "scrap-ground/1", Role.CONSUMER, Family.PLAN, "529.1-B-1", "MPSFileFormats-1.0"
)
agreement = Agreement(scope, selection, "test-retention-v1", default_time_system="UTC")
validator = Validator(Path(os.environ["SCRAP_SCHEMA_DIR"]), agreement)
source = AuthenticatedSource(scope, "exchange-42", ("training",))
record = validator.validate(Path("test-vectors/ccsds/plan.xml").read_bytes(), source)
handle = record.reference("plan", "plan-41", "2")
```

| Family | Role | Edition | Release | Additional checks |
| --- | --- | --- | --- | --- |
| SMURF | OUTPUT | 902.9-B-1 | SANA_Release-20260526 | New online Type 1, agreement reference, spacecraft alias, usage |
| SPDF | INPUT | 902.4-B-1 | SANA_Release-20260526 | Type 1 packages, spacecraft alias, usage |
| REQUEST, RESPONSE, PLAN | PRODUCER or CONSUMER | 529.1-B-1 | MPSFileFormats-1.0 | Configured UTC, explicit systems, header mission when present |

For CSSM supply a `Mapping` of provider, external spacecraft alias and local
spacecraft ID. Use the agreed `serviceAgreementRef` as the scope agreement.
The authenticated environment must match the agreement for all families.
MPS uses the authenticated environment. This example ICD also reserves
the topics TEST and OPERATIONAL as consistency checks. Keep test and
operational credentials, queues and storage separate.

Retain the exact bytes, digest, selection, transfer markings, mapping and
source under the named retention policy. Storage and expiration remain
the caller's responsibility. Store the original external kind, identifier,
concrete version and record alongside the 32-byte opaque reference.
For MPS object references, resolve version zero (latest) before export.
Pass the resulting positive unsigned 32-bit version as canonical decimal
text. Preserve the unresolved source separately for audit.
The handle identifies one scoped observation. Different exchanges or
revisions can yield different handles. Never infer SCRAP identity from them. The core needs only opaque bytes.

## Offline limits and failure behavior

The trusted repository manifest pins each XSD, including the 902.12
common entities and their dependencies. Use an immutable, administrator-
provisioned release directory. The validator verifies the selected
family's entire release set before compiling and serves only verified
bytes via synthetic URLs. Schema locations inside documents cannot select
files. The tagged namespace is exact. The `:1.0.0` variant described
in 902.9 Annex C fails. See [the primary sources](../spec/CCSDS.md).

This subset accepts UTF-8 XML bytes up to 2 MiB, depth 64, 20,000 elements
and 128 attributes per element. It rejects the literal DTD opener even in
comments, blocks external entity resolution and XInclude, and never runs
stylesheets. Set ingress limits before buffering and apply service-level
time and memory budgets around the parser. Use `GroundError.code` for local
routing. Return only approved diagnostics to the peer. A failure or hold
blocks dependent effects. Success records structural evidence only.

## Time checks

Use `parse_code_b` or `parse_mps` in `ground.scrap_ground.time` for every
applicable field in the eventual message mapping. They retain the source,
original representation and symmetric uncertainty in nanoseconds.
`code_b` and `mps` render integer nanoseconds exactly. MPS requires explicit
UTC configuration and three or nine fractional digits. Reject unresolved
leap seconds, unsupported systems and lossy conversion. The caller must
establish UTC and include synchronization, conversion and dispatch error.

Build `Interval.grant_seconds(start, deadline)` only from independently
verified effective grant bounds. Keep a hard half-open `Interval.track`
separate, narrowing inward for uncertain endpoints. Use `intersect` to
check a proposed interval and `position` to compare the entire possible
start just before dispatch. A scheduling preference is no hard interval.
An unknown clock or a clock straddling a boundary requires a hold.

File validation does not perform field-by-field semantic mapping, grant
checks, correlation, scheduling, replay handling or settlement. No result
authorizes execution or payment. Those mappings and reconciliation remain
in #10–#13. The smoke tests provide no independent exchange or standards
conformance evidence.

The [v1 compatibility statement](conformance/README.md) maps each file
direction to Annex A and provides a reproducible offline exchange kit.
