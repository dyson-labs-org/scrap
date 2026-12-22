# Review evidence for the attempt and ground profiles

Status applies to the specification and fixture requirements in
[#6](https://github.com/dyson-labs-org/scrap/issues/6) and
[#7](https://github.com/dyson-labs-org/scrap/issues/7). Each row follows one
issue checkbox in order. **Satisfied** means the specified rule or artifact
was checked against executable cases or primary evidence. It does not
certify a deployed operator, executor or partner.

## #6 — Task identity, grant timing and retry semantics

| Acceptance criterion | Specification location | Test evidence | Status |
| --- | --- | --- | --- |
| Scoped grant, order version, task, attempt, deliverables, ownership and external references | [SCRAP](SCRAP.md) §2.7.1, [CDDL](../schemas/scrap.cddl) `attempt-assignment` | [Integration checks](../test-vectors/verify_profiles.py) validate two deliverables, reject each missing required key and compare protected bytes by issuer and grant ID. [Lifecycle cases](../test-vectors/identity/cases.json) exercise the same JTI with two issuers and changed revisions. | Satisfied |
| One grant per attempt, remaining uses, multi-use exclusion and replay | SCRAP §§2.7.2, 5.3, 10.4, [API](OPERATOR_API.md) §§4.6–4.9 | [Identity checks](../test-vectors/identity/verify.py) exercise 32 use-limit cases and check remaining uses after rejection, restart, expiry and revocation. Delegation checks reject missing permission, excessive or boolean depth and changed audience. | Satisfied |
| API bounds, issuance, window, exclusive deadline, precision, uncertainty and independent deadlines | SCRAP §2.7.3, API §4.6.1 | Integration checks compare the API times to signed-field projections. Timing cases cover fractional bounds, missing clocks and straddling estimates. Existing paid vectors independently check HTLC deadlines. | Satisfied |
| Exact boundaries, expired parent, final clock check and PR #5 scope | SCRAP §§2.7.3, 4.3, 5.3 | Timing cases include 105, 109.999 and 110 seconds, inherited expiry, invalid child and a queued request admitted before expiry but denied at dispatch. | Satisfied |
| Durable duplicate detection, conflicts, fresh authority and predecessor | SCRAP §10.4, API §§4.6.1, 7.3 | Serialized journal model reloads pending and completed states from disk, compares dispatch history and rejects changed requests, reused grants and missing predecessors. | Satisfied |
| Restart, altered reuse, expired delegation, late success, revision and uncertain non-repeatable work | SCRAP §§2.7, 10.4 | Four lifecycle scenarios and 20 timing cases include a late first success after backup acceptance and a revised order held until non-execution and fencing are established. | Satisfied |

### Single-use fixture boundary

[Use cases](../test-vectors/identity/cases.json) supply projections of already
authenticated inputs. The model checks every supplied limit before replay
lookup or claim. Omission means one. Only the integer 1 is valid, even when
multiple representations agree. A valid limit cannot override an invalid one.

| Fixture path | Meaning |
| --- | --- |
| `max_tasks` | Original fixture shorthand only |
| `constraints.max_tasks` | Operator API §4.6 request |
| `cns.max_tasks` | Direct grant extension illustrated by the legacy API view |
| `cns.rate_limits.max_tasks` | Nested extension illustrated by SCRAP §2.4 |

Malformed containers, nulls, booleans, floats, strings and conflicting
counts return `invalid`. A wrapper outside these paths or an unmodeled
quota returns `unsupported`. Both outcomes leave the journal and dispatch
list unchanged. The model does not recursively interpret arbitrary metadata
or accept complete API envelopes. These labels describe the fixture's
coverage, without defining new API or wire fields.

The integration check passes a nested ten-use extension through the CDDL
`constraints` rule and verifies rejection under §2.7.2. A restart scenario
also distinguishes an identical retry from a changed representation with
the same effective count. The separate timing and delegation checks cover
malformed windows, clock estimates and depth types.

## #7 — Ground profile and mission time

| Acceptance criterion | Specification location | Test evidence | Status |
| --- | --- | --- | --- |
| Select and discover independent roles, editions, subsets and unsupported behavior | [Ground appendix](CCSDS.md) §1, API §4.2.1 | Integration checks parse discovery, compare the consumer to the test agreement and verify the separate S.2.1 example against 529.1 Annex A. [Exchange cases](../test-vectors/ccsds/exchange.json) reject an unknown version and unselected MAL role. | Satisfied |
| Peer ICD with scope, identity, aliases, markings, transfer, errors, acknowledgments, updates, retention and environment | [ICD](CCSDS-ICD.md), ground §§3, 5 | The test agreement exercises a released plan, wrong peer, missing or mistyped authentication, boolean sequence, wrong environment, replay, changed bytes and sequence gap. The template assigns the remaining operational choices to the peers. | Satisfied |
| Pin schemas and imports, reconcile namespaces and disable external resolution | Ground §§2–3, [pins](../schemas/ccsds/SHA256SUMS) | [Offline check](../schemas/ccsds/verify.py) stages digest-verified assets, disables entity resolution and network access, rejects the suffix namespace, validates both tagged DDOR files and rejects their association. It tests wrong node, operational marking and prohibited handover and validates the sample plan. | Satisfied |
| Convert core bounds to Code B and configured MPS time without widening | Ground §4, SCRAP §2.7.3 | [Conversion checks](../test-vectors/ccsds/verify.py) compare UTC plan bounds, apply the configured default and intersect fractional tracking intervals. Wider proposals, lost precision and unknown uncertainty cannot pass. | Satisfied |
| Boundary, fractional, rollover and unsupported system vectors, verifier limitations | Ground §§4–6 | [17 samples and four windows](../test-vectors/ccsds/cases.json) cover year rollover, last nanosecond, exact expiry, missing or unsupported system and clock overlap. Core controls reject unsupported delegation. No dependency on PR #5. | Satisfied |

## Reproduce

Use Python 3.12 with `cbor2`, `secp256k1`, `lxml` and Ruff, plus the
Rust `cddl` CLI 0.10.7. Only the separate schema regression needs lxml
and the [external reference inputs](../schemas/ccsds/README.md).
Run from the repository root. The generator rewrites structural samples.

```sh
cargo test --workspace --locked
cargo build --locked -p scrap-core --no-default-features
cargo doc --locked --workspace --no-deps
python test-vectors/verify.py test-vectors/computed.json
cddl --ci compile-cddl --cddl schemas/scrap.cddl
python schemas/validate_examples.py --validate
python test-vectors/identity/verify.py
python test-vectors/ccsds/verify.py
python -B test-vectors/verify_profiles.py
python schemas/ccsds/verify.py /path/to/scratch
```

## Implementation limits

- Rust accepts equality at expiry in the current token validator. Neither
  the signed vectors nor this change implement the stricter dispatch gate,
  restart-safe atomic storage or cross-replica fencing. The lifecycle model
  simulates recovery with serialized steps. Portable context binding and
  runtime enforcement belong to #8 and #18.
- Payment fields and signature inputs remain unchanged. Existing paid
  tests cover the current scheme. This work does not define payment-free
  execution (#9) or select a settlement policy (#3).
- The ground fixtures assume a trusted test agreement and simulate status
  decisions. They do not authenticate a live transfer, validate a partner
  deployment or establish CCSDS conformance. XML adapters belong to #22.
  Non-UTC conversion and live MAL interoperation remain unevidenced.
- On the base commit `1b28b00` and this branch, `cargo fmt --all -- --check`
  reports 137 differences and `cargo clippy --workspace --all-targets --locked`
  reports 58 raw-pointer diagnostics in `scrap-ffi`. No Rust files changed.
