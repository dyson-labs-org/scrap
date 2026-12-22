# Execution context review evidence

[Issue #8](https://github.com/dyson-labs-org/scrap/issues/8) defines a wire
contract and reproducible examples. The status below applies to that scope.
See the [context specification](EXECUTION-CONTEXT.md), [CDDL](../schemas/scrap.cddl)
and [decision cases](../test-vectors/context/vectors.json).

| Criterion | Specification or implementation | Evidence | Status |
| --- | --- | --- | --- |
| Versioned context, scoped identities and optional external references | `execution-context` and [SCRAP §2.7](SCRAP.md) | The ground job has no external references. The scoped job includes an opaque handle. Both validate against CDDL. Mutations cover revision, attempt, input, worker, operation, recipe, configuration, limits, recipient and handle. | Satisfied |
| Exact authenticated bytes and mandatory negotiation | `context-grant`, `context-request`, `context-receipt` and SCRAP §2.2.1 | Producer reproduces CBOR bytes and signatures. Omitting any envelope or context hash, switching grant or request, changing the profile or starting at the deadline fails. | Satisfied |
| Align API, schema and illustrative formats without downgrade | [Operator API](OPERATOR_API.md), SCRAP §§4, 12 and 18 | Legacy protected signature verifies independently. Profile fallback is rejected. Existing signed vectors, paid examples and 12 structural CBOR examples still pass. | Satisfied |
| Distinguish execution, receipt, acceptance, gateway attribution and settlement | Context evidence rules and SCRAP §6.8 | Valid results produce only an executor assertion. Wrong keys and a valid gateway signature under a direct-worker policy fail. Changing unsigned metadata cannot change the authenticated recipient. No buyer, delivery or settlement decision is inferred. | Satisfied |
| Reproducible producer bytes and negative verifier decisions | [Fixture producer and oracle](../test-vectors/context/verify.py) | Both positive chains and all 41 stored case outcomes are compared on every run. A receipt valid under the same worker key for the other job fails context comparison. | Satisfied |

## Reproduce and interpret

Use the Python and CDDL prerequisites in [the parent validation guide](PROFILE-VALIDATION.md).
From the repository root run `python -B test-vectors/context/verify.py` without
`--write`. The checked-in bytes are the comparison target. Test keys are public.
The ground profile and its XML inputs are unnecessary for this test.

A separate local check used OpenSSL to verify the six grant, request and
receipt signatures over their original protected byte strings and confirmed
the wrong-job receipt also has a valid signature. This checks signatures
and digest links only. It does not establish independent protocol interoperability.

The Python oracle exercises provisioned examples. Production validation
and durable replay controls remain with #18 and its callers. Payment mode
negotiation belongs to #9. Rust and C agreement belongs to #21. Existing
paid exchanges retain their original signature inputs. No XML processing,
live peer exchange or formal conformance claim is involved.
