# Offline CCSDS regression

Run the [ground profile](../spec/CCSDS.md) checks from the SCRAP root.
With the inputs prepared, the complete command is

```sh
python -B -m ground.regression
```

No partner credentials, operator service or mission connection are used.
These are local examples and synthetic controls. They establish no
independent exchange or formal CCSDS conformance. No scheduling result
confers authorization, proves execution or delivery, or releases payment.
See [SCRAP §§1.4, 6.8, 18](../spec/SCRAP.md) and
[Operator API §§2, 4.2](../spec/OPERATOR_API.md).

## Prepare once

Use a fresh directory outside the checkout. Follow the
[schema preparation commands](../schemas/ccsds/README.md) in that
directory, including the commit and ZIP checksum checks before extraction.
Preserve original line endings. Return to the SCRAP root. For the same
environment as [CI](../.github/workflows/ccsds.yml) on Linux x86-64,
use CPython 3.12.14 and the hashed PyPI wheels.

```sh
export SCRAP_SCHEMA_DIR=/absolute/path/to/prepared-directory
python3.12 -m venv "$SCRAP_SCHEMA_DIR/venv"
. "$SCRAP_SCHEMA_DIR/venv/bin/activate"
python -m pip install --only-binary=:all: --require-hashes --no-deps -r ground/regression/linux-requirements.txt
python -B -m ground.regression --verify-only
```

Other platforms can install the same version via
[requirements.txt](requirements.txt) during preparation. Keep the release
directory immutable while checking it. The verifier stages bounded regular
files that match the checked-in digests. It rejects missing files, symlinks
below the prepared root and changed bytes. Unlisted imports cannot resolve.
A full run repeats verification before importing the fixture modules.

| Inventory | Source and pin |
| --- | --- |
| 15 SMURF and two SPDF instances, CSSM and common schemas | [SANA_Release-20260526](https://github.com/CCSDS-CSSM/902Releases/releases/tag/SANA_Release-20260526) at `56ed6a7825f7b7459ad1fa3544521995f12aaa00`. The [shared manifest](../schemas/ccsds/SHA256SUMS) pins the DDOR pair and XSD trees including CDE, trajectory, OtherTraj and functional resources. The [supplement](regression/SHA256SUMS) pins the remaining 15 XML files. |
| MPS schemas and MAL imports | [SANA record 2](https://sanaregistry.org/r/mpsfileschemas/records/2), `MPSFileFormats-1.0.zip`. The preparation instructions pin the archive and the shared manifest pins each XSD. The two releases contribute 75 XSDs in total. |
| Synthetic 529.1 files and timing cases | The supplement also pins SCRAP's [request](tests/fixtures/request.xml), [response](tests/fixtures/response.xml), independent [plan](../test-vectors/ccsds/plan.xml) and [UTC cases](../test-vectors/ccsds/cases.json). |

## Read the results

Standard output is JSON Lines. A row identifies the fixture, stage, expected
and observed result, and outcome. The command stops with status 1 on the
first unexpected failure. A negative control must produce the expected
adapter code **and reason**. Acceptance, an earlier schema error or a
different hold fails the check. To save the report locally, redirect
standard output to a file outside the checkout.

1. **XML and schema** run separately on every file. The regression-only
   wrapper imports the OtherTraj companion alongside SMURF for its strict
   wildcard. Deleting the required nested trajectory fails validation.
   Instance schema hints are inert.
2. **Profile** applies the selected role, namespace, source and environment
   checks. Communications planning and submission requests are unsupported.
   The OtherTraj namespace remains outside the adapter allowlist. A
   schema-valid synthetic deletion also fails the new-request-only profile.
3. **Semantics** exercise the actual adapters. [SMURF](SMURF.md) is output
   only. The checks project the two-pass IDs and basic bounds onto a typed
   fixture and expect rejection of the repeated scoped service ID. For
   boundary constraints, unnamed apertures and DDOR details, the harness
   detects the feature and explicitly signals it to the exporter. This
   exercises refusal to drop constraints without claiming wire import.
4. **Correlation** uses the [SPDF](SPDF.md) import path. The published XMM
   pair matches. DDOR has `MEX-DDOR-Service-Request-0001` in the request
   and `MEX-Service-Request-0001` in the package. The unmodified pair holds
   for missing origin. Changing only the reference in memory admits the
   control. Multiple exact origins hold as ambiguous. Two providers or
   agreements sharing the ID without a match to the authenticated scope
   hold as missing. One exact scoped match among unrelated records succeeds.
   The caller supplies the trusted agreement and identity mapping.
5. **Derived controls** check empty and multiple allocations, duplicates,
   handover, changed profile references, malformed local overrides, test
   isolation and uncertain track endpoints. [MPS](MPS.md) checks the
   request/response user reference, foreign nested content, and selection
   of a released alternate by its own handle. The plan is a separate
   example, independent of the response.

The full command also discovers [ground tests](tests/) including any
reconciliation tests present in the checkout. Each case listed in the
[required test inventory](regression/required-tests.txt) must report success.
This catches missing tests even if other additions preserve the total.
Update the inventory alongside intentional renames. New tests run
automatically. Skips and unexpected successes fail the run.

The runner blocks Python socket events and uses
the adapter's offline XML resolver. CI prepares dependencies first and
runs the suite as an unprivileged user in a fresh network namespace. On
Linux with unprivileged user namespaces enabled, reproduce isolation with
`unshare -Urn python -B -m ground.regression`.

The [ground profile references](../spec/CCSDS.md) give the editions.
The checks target 902.9-B-1 §§2.3, 3.2, 3.6–3.10 and Annexes A, C,
902.4-B-1 §§2.3, 3.2–3.4 and Annexes A, C, and 529.1-B-1 §§2.6,
3.2, 4.2, 7.5–7.8 and Annex A3.1–A3.4. The adapter support matrices
describe the implemented subsets.

See the [v1 conformance assessment and offline kit](conformance/README.md)
for item-level gaps, evidence checks and pending partner decisions.
