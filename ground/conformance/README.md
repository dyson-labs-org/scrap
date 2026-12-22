# SCRAP ground file compatibility · v1

**Independent interoperability UNVERIFIED in all directions.** Local results
only. No certification, live service role, general CCSDS conformance or
independent exchange is claimed. No authorized peer implementation or
signed peer record was identified in this repository, its issue and review
history or the available local evidence. The [#16](https://github.com/dyson-labs-org/scrap/issues/16)
local fallback applies. No partner was contacted.

## Statement and implementation identification

For 902.9 and 902.4 A2.1.1–4 and 529.1 A2.1–3, the statement date is
22/12/2026. Serial SCRAP-16-v1 covers the [ground profile](../../spec/CCSDS.md)
`scrap-ground/1` at [67063830](https://github.com/dyson-labs-org/scrap/tree/67063830b2c4fc140da079a7fd0cb1d183835e41).
The IUT is the SCRAP ground Python adapters and offline reconciliation
model. Supplier/project is dyson-labs-org/scrap, queries via #16. No
partner or deployed user system is registered. Test machine is a local
x86-64 WSL2 VM, Arch Linux 6.6.87.2-microsoft-standard-WSL2, CPython
3.12.14, lxml 6.2.1, offline schema resolution, synthetic test agreements.
**Exceptions required for both ICSs.** Mandatory MPS core coverage is partial.

| Edition and printed tables | Exact source retrieved 22/12/2026, SHA-256 | Assessment |
| --- | --- | --- |
| [902.9-B-1, Nov 2026](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/11/902x9b1.pdf) A2.1.5, pp. A-4–31 | `7d17646e479859ab1d2b624684de54488eaade0fd9962a1850c7df9d802d1f5b` | [SMURF output, 218 items](v1/smurf.csv) |
| [902.4-B-1, Sep 2026](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/902x4b1.pdf) A2.1.5, pp. A-5–12 | `0598a1d63bb4aa18f49ac67449e9a1f6bc789234f5732ce82d773c7422a408df` | [SPDF input, 50 items](v1/spdf.csv) |
| [529.1-B-1, Sep 2026](https://ccsds.org/wp-content/uploads/gravity_forms/5-448e85c647331d9cbaf66c096458bdd5/2026/09/529x1b1.pdf) A3.1–4, pp. A-3–6 | `4ba4da2867f053692e99a40944a09eeac06d4f931452da12c5f104c84e723da3` | [MPS, 57 items](v1/mps.csv) |

Each CSV cites the printed page, table heading section, item (terminal
punctuation removed), feature and source reference. T denotes a table,
brackets refer to the book's bibliography. For 529.1 service sets the
first operation labels the whole set. The PDF controls. Check the class
and parameter tables separately, including continuations and repeated
inherited fields. The [independent inventory](__init__.py) counts parameter
rows by class, MPS sets by service and other MPS groups by item. Empty
parameter tables contribute no extra ID.

## Reading the answers

M is mandatory, O optional, C conditional. Under 902 A1.2.6 (p. A-2)
an M parameter is required when its containing class is used. Under
A1.2.3 the ICS describes generation. SPDF entries below apply that list
as a **receiver assessment only**. SCRAP produces no SPDF, consumes no
SMURF and claims no roles in the reverse MPS directions.

Y records local field or choice support **only within the stated subset**.
An abstract class is evidenced by its concrete instance. Children do
not establish parent completeness. N covers partial, omitted, raw-only
or unsupported features. N/A means the conditional trigger is inactive.
`parent-off` means the containing class is absent. Each `gap` has an
exception ID and rationale in the limit column. IDs use X, the edition's
last component and item number. For conservatism, absent M classes
(including wrappers in unselected families) are listed as exceptions
against the full list. Their inactive parameters remain visible. A
pending choice has no affirmative partner selection.

Evidence names resolve to `test_<name>` in [SMURF](../tests/test_smurf.py),
[SPDF](../tests/test_spdf.py) or [MPS](../tests/test_mps.py), the generated
`batch.xml`, or the linked adapter scope documents below. Scope documents
describe exclusions. Only executable observations support Y.

### 902.9 choices and exceptions

- [SMURF](../SMURF.md) emits new online Type 1 requests with named
  apertures, basic pass bounds and optional handover. No report,
  submission, deletion, package change, positional aperture or full
  enhanced constraints. Header window and comments are omitted.
- A-9 rows 11/12, C1/C2 select mutually exclusive named or positional
  report apertures. Neither activates here. C1 cites 11.2 (a parameter)
  and misspells the position class. Use the class names for review.
- **Pending C3/C4**, A-12 item 15 and A-13 item 16. Each note requires
  its class when the other is absent and excludes it when the other is
  present. Sections 3.6.4.1 and 3.6.5.1 (pp. 3-13–14) describe both
  classes as optional in use. Does exclusivity apply per operation, whole file or negotiated
  implementation? Will the partner accept New only and reject Replace?
  How must replacements reference prior service IDs, and can distinct
  operations coexist in a batch? Record answers before making a selection.
  The normalized replacement model supplies no replacement wire support.
- The M marks at A-28–31 items 56–61 are assessed as capabilities.
  Sections 3.10.4.1 through 3.10.9.1 (pp. 3-28–30) make their use in
  a given message optional. Absent Handover means no permission.
- SMURF 20.1 and SPDF 11.1 name `configProfileRef`. Both wire
  formats use `configurationProfileRef`. SPDF 12 and 12.1 map to
  `ddorScanPatternDetails` and `ddorScanPatternRef`.
- A-14 item 18.1 is M despite accepted omission. A-27 item 53 is M
  outside our named-only representation. A-29 item 56.2 prints
  `mimimumOverlap` while the wire uses `minimumOverlap`. Item 56.4 and
  table 3-18 use `minimumSingleDuration` while the XSD uses
  `minimunSingleDuration`. Confirm spellings, bounds and required
  references with the partner. Preserve the unusual General heading
  A2.1.5.1.1.1.1 and A2.1.5.9.1.1 as printed. The A-4 version field
  says R-1. The cover and assessed edition are B-1.

### 902.4 choices and exceptions

- [SPDF](../SPDF.md) consumes named Type 1 snapshots. A-7 items 6/7
  C1/C2 require one aperture form when location is used. Select 6 only.
  A-8 item 9 C3 and A-10 item 14 C6 require mutually exclusive types.
  Select 9 only. Their notes point to sections ending in 13 and 10,
  respectively, while the named classes occur at 14 and 9. A-11 item 19
  C7 depends on 18, absent with the Type 2 path. No inferred C4/C5.
- A-5 item 2.3 and A-8 item 9.1 are M. The importer accepts missing
  version or event sequence. Section 3.3.2.2 (p. 3-12) calls the event
  sequence reference optional. Should the ICD require it on every Type 1
  package or require receiver capability only? Keep X4-9.1 open pending
  agreement. Reconciliation still needs a versioned,
  scheduled allocation. Usage OTHER is held. DDOR references can be
  retained without resolving the pattern or proving correlation. Local
  overrides supply no inline extension support. Agree revision ordering,
  scope, definitions, header policy and usage before exchange.

### 529.1 selections

- A3.1 C.2 uses UTC. C.8 accepts a caller-supplied period identifier.
  There is no managed period list. Under A1.2 (A-2), C.4, C.9 and C.10
  are inactive without geometry and orbit positions (§§4.4.2, 4.6.3.2.5.2).
  The A-4 note leaves internal definitions and distribution to deployments.
- A3.2 has no live consumer or provider. S.1.1, S.2.1, S.3.1 and S.5.1
  would be mandatory with their parents. All S.4 sets are optional.
- A3.3 permits file support separately. [MPS](../MPS.md) implements
  **F.1 producer** for simple requests including bounded repetition,
  **F.2 consumer** for status and references, and **F.3 consumer** for
  full plan snapshots and limited activity revisions. No complete §7
  format claim. Agree catalog versions, zero-reference resolution,
  period IDs, UTC precision and alternate selection.
- A3.4 I.1 remains incomplete, including open arguments and response
  return data. Use the full printed I.1 list on A-6 with its exclusion
  of §4.5.6.3.2.3 and anomalous literal 0. I.2–3 cover only fixed start
  and activity revisions here. I.5 requires I.4 and I.7 requires I.6.
  No resources, geometry or functions.

## Reproduce and inspect

Prepare [#23 inputs](../REGRESSION.md) once. The [shared](../../schemas/ccsds/SHA256SUMS)
and [supplementary](../regression/SHA256SUMS) SHA-256 lists pin 75 XSDs,
20 XML examples and one timing file. CSSM SANA_Release-20260526 is
`56ed6a7825f7b7459ad1fa3544521995f12aaa00`. SANA MPSFileFormats-1.0.zip
has SHA-256 `17d330647957c1532ab4e371d57e37cb8036767b5fe226ab1b7e31b040849c61`.
These pins identify the actual schema inputs for 902 §2.3 and 529 §7,
without assuming equivalence to every printed obligation.

From the root in that environment, with SCRAP_SCHEMA_DIR exported, run

```sh
python -B -m unittest ground.conformance.test_record
work=$(mktemp -d)
python -B -m ground.conformance "$work/kit"
(cd "$work/kit" && sha256sum -c SHA256SUMS)
```

Use `unshare -Urn` before Python on compatible Linux hosts to isolate
network access. [Assessment pins](v1/assessment.sha256) are relative
to this directory. [Output pins](v1/outputs.sha256) are relative to the
kit. Changes require review against the cited originals and fresh tests.
These checks detect drift, not malicious replacement of the review record.

- **XML and business results** are in `regression.jsonl`, the exact
  222-line #23 report at the assessed commit. Lines 1–105 check inputs,
  106–165 separate XML, XSD and profile outcomes. All 15 SMURF, two SPDF
  and three MPS samples pass XSD, including the OtherTraj companion.
  Lines 166–181 correlate XMM and hold DDOR for mismatched IDs
  (`MEX-DDOR-Service-Request-0001` versus `MEX-Service-Request-0001`).
  The corrected reference is a derived control. Lines 182–210 include
  duplicate packages, changed profile (193), timing, unsupported operations
  and handover. Lines 211–219 check MPS including separate alternate
  selection. Lines 220–222 include 91 ground tests. Overall 194 passes,
  14 expected rejections and 14 unsupported outcomes.
- **Reconciliation** uses [#13](../tests/test_reconciliation.py) and the
  [kit checks](__main__.py). See `witnesses.txt` for named successes.
  A stale plan cannot restore revoked authority after restart. A valid
  scheduled control normalizes, a changed profile holds before dispatch,
  and two late deliveries after restart leave only the backup accepted.
  The kit also reruns the three mandatory omission probes above.
- **Binding parity** is separate. Run `python3 -B test-vectors/execution/check.py`
  and `python3 -B scrap-ffi/tests/check_profiles.py` following [#21](../../test-vectors/execution/README.md).
  The 59 Rust/C comparisons and 23 earlier comparisons share Rust code.
  The Python harness separately checks five application outcomes.
  The [#14 pilot](../../scrap-core/examples/offline_pilot/README.md)
  separately simulated two permission denials, distinct receipts, identical
  preview bytes and one acceptance after restart. No live mission, payment
  or independent CCSDS endpoint participated.

## Offline peer procedure

Keep this kit local. It includes a pinned public CSSM sample, synthetic
fixtures and test identifiers. Review rights and redact before any separately
authorized transfer. Use a fresh [capture](capture.md) per direction.
For outgoing roles have an independently maintained consumer read
`batch.xml` (XMM plus service-2) or `request.xml` (generated F.1 for
preview-07, distinct from #23's static request). Compare IDs, constraints
and decisions. For incoming roles use `allocation.xml` (pinned single pass
for the first service), `response.xml` (ACCEPTED for preview-07) and
`plan.xml` (separate plan) as examples. Require independently produced
counterparts. Replay them offline through the [same adapters](__main__.py)
with separately authenticated test scope, request index and catalog.
Record bytes and actual outcomes separately from these local baselines.
Repeat mismatched-origin, changed-profile, stale and duplicate controls.
A replay through SCRAP alone supplies no peer evidence. No scheduling or
file result authorizes execution, delivery, acceptance or payment.
