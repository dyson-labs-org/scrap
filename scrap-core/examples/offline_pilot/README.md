# One preview after an interrupted return

A schedule can tell you which worker was expected to run. Here the receiver can
also verify which issuer authorized the exact input, recipe, worker, recipient
and attempt, who requested it and which executor signed the returned bytes.
The buyer still decides whether the preview is useful.

## Two-minute briefing

After running the command below, open the generated `index.html` in a local
browser. The page works offline without a server, scripts or remote assets.
For a portable copy, zip the **whole output directory** and extract it before
opening the page. Preserve the relative paths.

1. Start with the outcome and open the source or either preview.
2. Follow the timeline through the fence, both denied proposals and the
   approved replacement. The time diagram separates start authority from
   the receipt cutoff.
3. Compare the matching preview digests with the distinct signed receipts.
   Follow the buyer’s choice across the receiver checkpoints.
4. Compare the two trust models. Expand the timings or evidence to inspect
   the underlying records.

[The presenter](pilot/report.rs) fills the [template](index.html) and embeds
[local styles](report.css) after both measured runs. It uses the in-memory
trace, saved checkpoints and artifacts from this fixed exercise. It refuses
inconsistent verification outcomes or mismatched previews and receipts.
The page is a static, unsigned snapshot. Opening it does not reverify the
files or detect edits made after generation.

## Operator walkthrough

1. **Run both paths.** Prepare the locked Rust dependency cache once with
   `cargo fetch --locked`. From the repository root, disconnect and run this
   command. Supply a fresh output directory each time. The parent must exist.

   ```sh
   cargo run --offline --locked -q -p scrap-core --example offline_pilot -- /tmp/delta-07
   ```

2. **Open `/tmp/delta-07/index.html` locally.** Compare the synthetic estuary
   and B's accepted preview. Click any image to inspect its original pixels.
   [The generator](pilot/image.rs) draws this fictional scene from integer
   coordinates under the repository license. There is no external imagery.
   `box-v1` averages each disjoint 4 × 4 block per channel, rounding down.
   The uncompressed 24-bit BMP shrinks from 256 × 192 to 64 × 48 (9,270 bytes).
3. **Follow the denials.** The requester fixes order `delta-07`, revision 2,
   task `reduce-2` and deliverable `preview-2`. A runs, but its return is held
   back. `interrupted.json` records the unknown outcome. The exclusive
   dispatcher persists a fence against further starts on A. Look for both
   denied proposals in `trace.json` under `execution_only.journal.events`.
   First the owner release is missing, then the backup provider permission.
   Each produces zero transfers and zero starts.
4. **Inspect the replacement.** This standalone computation is explicitly
   repeatable with one replacement. Only after both scoped permissions and
   the fence does the issuer sign `grant-B`. In `B/assignment.json`, compare
   `attempt-B` and its predecessor `attempt-A` with A's assignment. B keeps
   the original order, input, task, deliverable, recipient, recipe and terms.
   A timeout or a revocation alone cannot authorize the change.
5. **Check who chose the result.** Compare `receiver.json` with
   `receiver-136.json`. B's verified receipt and matching product lead to a
   receiver acknowledgment. A separate simulated buyer chooses B. The program
   drops receiver state and reloads the checkpoint from disk. A's late result
   is also authentic. Its acknowledgment stays with A, its replay is ignored
   and B remains the sole choice. There is no payment or settlement path.

## Read the comparison

Both runs use the same bytes, local approval gates, time limits, failure,
worker recipe, receiver restart, reference calculation and buyer decision.
The baseline is a local schedule **plus** trusted operator records. It checks
the transfer digest and recomputes the preview, enforces the cutoff and
retains both attempts. It relies on local attribution. SCRAP additionally
checks the issuer grant, authenticated execution-only terms, requester
signature, dispatch window and executor assertion against independent pins.
Neither path sleeps or contacts a service.

| Reading | Local schedule | SCRAP |
| --- | ---: | ---: |
| Processing attempts | 2 | 2 |
| Accepted previews | 1 | 1 |
| Late candidates / replayed returns | 1 / 1 | 1 / 1 |
| Simulated seconds to acceptance / recovery | 33 / 27 | 33 / 27 |

The simulated clock has zero uncertainty. Seconds start at 100, the return
breaks at 106, and the buyer chooses at 133. B starts at 122 within [120,130).
Its result arrives at 132. A started at 102 within [100,110) and returns at
135 and 136. The independent receipt cutoff excludes 140. Historical
verification does not reopen either grant.

`elapsed_us` reports one local wall-clock sample per run using Rust `Instant`.
Both intervals end after the accepted checkpoint is synced. Acceptance starts
before A's authorization and recovery starts at the simulated interruption.
The samples include local processing, verification and file I/O, excluding
compilation, scene and roster setup, restart and late delivery. The baseline
runs first. Build mode, disk latency, cache and host load affect these
numbers. No real communications delays, buyer review time or performance
advantage are modeled. A failed run exits with an error before reporting
success. Treat any partial output as incomplete.

## Evidence and limits

* `trace.json` links claims, SHA-256 digests, decisions and public test keys.
  `baseline/` holds the local-only run. In `A/` and `B/` the files `C.cbor`,
  `W.cbor` and `V.cbor` retain exact context, request (including grant and
  selection) and receipt bytes. The original `source.bmp`, `recipe.txt` and
  `terms.txt` are the exact agreed inputs. The redacted report and JSON
  snapshots are local records. Only the SCRAP exchange is signed.
* The direct executor asserts a start and product digest. SCRAP verifies the
  assertion against retained start evidence and the preview bytes. The
  receiver separately compares the preview with a local rerun of the same
  algorithm. That catches byte changes but can share algorithm errors.
  Quality remains the buyer's judgment.
* All identities are distinct public fixtures. Never deploy these keys.
  Requester, Issuer, A and B sign SCRAP messages. Owner and Provider approvals,
  Receiver observations and Buyer decisions model independently trusted
  local records. Real deployments must authenticate these inputs, provision
  assignments and keys independently of messages, check current status and
  enforce trusted clock bounds. No keys need to be supplied.
* This is a single Rust process with one exclusive owner, fixed permissions
  during dispatch and one order revision and deliverable. It syncs separate
  pending and possible-dispatch records before execution, then saves the
  outcome. The test restarts the receiver logically using trusted disk state.
  Storage failure aborts the run. Deployment needs protected, rollback-safe
  storage, recovery of incomplete claims and serialization across replicas.
  The pilot makes no distributed exactly-once guarantee.
* This illustrates post-downlink processing only. No mission plan, spacecraft
  command, RF contact, station handover, service package or CCSDS message is
  present. See [ground reconciliation](../../../ground/RECONCILIATION.md)
  for the distinction from CCSDS 902.9-B-1 §3.10.4, 902.4-B-1 §3.2.5 and
  529.1-B-1 §7.7.

## Verify the boundaries

```sh
cargo test --offline --locked -p scrap-core --test offline_pilot
```

[Tests](../../tests/offline_pilot.rs) verify authentic alternate assignments
in their own scope before rejecting them for this order. They also test both
timing gates, the independent delivery cutoff, conflicting claims, scoped
permissions, missing start evidence and competing buyer choices.

The pilot follows [SCRAP](../../../spec/SCRAP.md) §§2.7, 4.4, 5.3, 6.8, 10.4
and 18, [Operator API](../../../spec/OPERATOR_API.md) §4.9,
[execution context](../../../spec/EXECUTION-CONTEXT.md) and
[service modes](../../../spec/SERVICE-MODES.md). It keeps the
[operator reference](https://github.com/dyson-labs-org/scrap/pull/4)
pattern of retaining artifacts and verifying product bytes locally. It uses
the current execution-only [CDDL](../../../schemas/scrap.cddl) exchange
without legacy payment placeholders, delegation, HTTP or additional dependencies.
