# Interface control document — SCRAP ground exchange

Complete one agreement per peer pair and environment. Attach authenticated
approval from both sides. An unresolved required field blocks activation.
Mark unused roles explicitly unsupported. See the [ground profile](CCSDS.md).

| Agreement field | Values to record |
| --- | --- |
| Control | ICD ID, revision, predecessor, effective interval, owners, contacts, approval records, change and rollback procedure |
| Peers | Legal and operational identities, endpoint IDs, credential bindings, trust roots, key rollover and revocation process |
| Scope | Mission, service agreement reference, permitted operations and data uses, excluded actions, command authority owner |
| Environment | Test or operational, isolated endpoints, credentials, stores and routing. Record accepted SMURF and SPDF usage values and authenticated MPS environment |
| Identity mapping | Spacecraft aliases and canonical node IDs, sites, apertures, handover restrictions, planner domain and default rules, provider and customer namespaces, owners of the mapping to each order revision and task |
| Data handling | Required markings, classification, allowed recipients, access controls and audit responsibility |
| Transfer | Protocol and addresses, mutual authentication, integrity and confidentiality controls, replay window, size and resource limits, outage procedure |
| XML | Exact roots and namespace URIs, releases, XSD entry points, local dependency manifest hashes, allowed extension types, parser restrictions and negative tests |
| Time | UTC source, defaultTimeSystem, precision per field, clock and conversion error bounds, leap policy, interval conventions, pass and tracking restrictions, hold authority |
| Updates | Exchange ID and digest, sequence scope, version and supersession rules, duplicate response, gap recovery, cancellation and stale update handling |
| Acknowledgments | Receipt, validation and application responses, correlation ID, sender, deadlines, retry limits and escalation contact |
| Errors | Peer error codes for unsupported features, invalid XML, wrong scope, ID conflicts and time holds. Specify quarantine, reconciliation owner, release evidence and notification path |
| Retention | Duration per record type for original bytes, digests, mappings, versions, decisions, acknowledgments and audit logs. Specify legal holds, access and deletion controls |
| Verification | Positive and negative exchange IDs, expected decisions, observed results, unresolved deviations, independent sign-off and expiry |

## Selected interfaces

Record `scrap-ground/1` and any separately selected core profile. Use one row
per direction and subset. For a live service include the MAL binding,
endpoint, authorization policy, capability sets and operations. For files
record supported optional content, revisions, constraints and defaults.

| Local role | Peer role | Edition | Message subset or service | Configuration reference | Unsupported features |
| --- | --- | --- | --- | --- | --- |
| … | … | … | … | … | … |

## Example test agreement excerpt

In [test-42](../test-vectors/ccsds/exchange.json), test planner P produces 529.1-B-1 F.3 files for consumer C. The selected root
is `MPSPlanFile`. Only full plans with absolute time triggers are accepted.
Use [the pinned MPS 1.0 set](../schemas/ccsds/README.md), UTC default,
millisecond MAL::Time, domain `test-mission` and isolated test credentials.
No patch, live invocation or operational routing is enabled. For
[plan-41 version 2](../test-vectors/ccsds/plan.xml), acknowledge receipt
and record the validated empty plan. A changed file reusing that exchange
ID is a conflict. A version gap is held for reconciliation. Neither a
`RELEASED` state nor the acknowledgment permits dispatch or payment.
