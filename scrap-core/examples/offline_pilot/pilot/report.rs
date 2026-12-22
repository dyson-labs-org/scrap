//! A static report for the fixed two-worker exercise. Render only after both
//! timed runs finish. No signing, verification decisions or network access.
use super::{exchange::digest, Result};
use serde_json::Value;
use std::{fs, path::Path};

fn number(value: &Value) -> Result<u64> {
    value
        .as_u64()
        .ok_or_else(|| "missing pilot measurement".into())
}

fn event<'a>(events: &'a [Value], field: &str, value: &str) -> Result<&'a Value> {
    events
        .iter()
        .find(|e| e[field] == value)
        .ok_or_else(|| format!("missing {field} event for {value}").into())
}

// Only decimal numbers, checked hex, escaped labels and renderer-owned markup
// enter the template. Relative paths are fixed by the example.
fn label(value: &Value) -> Result<String> {
    Ok(value
        .as_str()
        .ok_or("missing label")?
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;"))
}

fn hash(value: &Value) -> Result<&str> {
    value
        .as_str()
        .filter(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
        .ok_or_else(|| "missing SHA-256".into())
}

fn measurement(left: &Value, right: &Value, key: &str, unit: &str) -> Result<String> {
    Ok(format!(
        "<td>{} {unit}</td><td>{} {unit}</td>",
        number(&left[key])?,
        number(&right[key])?
    ))
}

// The presenter describes this particular completed scenario. Refuse a partial
// or different history rather than silently reusing its explanatory text.
pub(crate) fn render(path: &Path, evidence: &Value) -> Result<String> {
    let local = &evidence["baseline"];
    let signed = &evidence["execution_only"];
    let journal = &signed["journal"];
    let events = journal["events"].as_array().ok_or("missing events")?;
    let [a, b] = journal["attempts"]
        .as_array()
        .ok_or("missing attempts")?
        .as_slice()
    else {
        return Err("expected two workers".into());
    };
    let job = &b["claim"]["assignment"]["job"];
    let first = &a["claim"]["assignment"]["job"];
    let order = label(&job["order_id"])?;
    let revision = number(&job["revision"])?;
    let accepted = &journal["accepted"];
    let choice = &accepted["choice"];
    let ack_a = &a["acknowledgment"];
    let ack_b = &b["acknowledgment"];
    let read = |name: &str| fs::read(path.join(name));
    let before: Value = serde_json::from_slice(&read("receiver.json")?)?;
    let late: Value = serde_json::from_slice(&read("receiver-135.json")?)?;
    let after: Value = serde_json::from_slice(&read("receiver-136.json")?)?;
    let approved = event(events, "authorized", "attempt-B")?;
    let no_release = event(events, "denied", "missing input release")?;
    let no_provider = event(events, "denied", "missing provider permission")?;
    let denials = events.iter().filter(|e| e.get("denied").is_some()).count();
    let transfer_count = number(&no_release["transfers"])? + number(&no_provider["transfers"])?;
    let dispatch_count = number(&no_release["dispatches"])? + number(&no_provider["dispatches"])?;
    let issued = number(&approved["at"])?;
    let start = number(&event(events, "dispatched", "attempt-B")?["at"])?;
    let expiry = number(&b["claim"]["assignment"]["root"]["expires"])?;

    let receipt_deadline = number(&evidence["receipt_cutoff_exclusive"])?;
    let acknowledged = event(events, "receiver", "acknowledged")?;
    let arrival = number(&acknowledged["at"])?;
    let late_event = event(events, "receiver", "late candidate retained")?;
    let replay = event(events, "receiver", "duplicate ignored")?;
    let verified = |e: &Value| {
        events.iter().any(|check| {
            check["at"] == e["at"]
                && check["attempt"] == e["attempt"]
                && check["verified_executor_assertion"] == true
                && check["matches_reference"] == true
        })
    };
    if first["executor"] != "A"
        || job["executor"] != "B"
        || first["order_id"] != job["order_id"]
        || first["revision"] != revision
        || first["input_digest"] != job["input_digest"]
        || first["configuration"] != job["configuration"]
        || a["interrupted"] != true
        || a["fenced"] != true
    {
        return Err("missing shared assignment or fence".into());
    }
    if denials != 2
        || no_release["proposal"] != "attempt-B"
        || no_provider["proposal"] != "attempt-B"
        || !no_release["permissions"]["release"].is_null()
        || no_release["permissions"]["provider"]["by"] != "Provider"
        || !no_provider["permissions"]["provider"].is_null()
        || no_provider["permissions"]["release"]["by"] != "Owner"
        || approved["permissions"]["provider"]["by"] != "Provider"
        || approved["permissions"]["release"]["by"] != "Owner"
        || transfer_count != 0
        || dispatch_count != 0
    {
        return Err("inconsistent replacement decisions".into());
    }
    if b["observed_start"] != start
        || b["claim"]["assignment"]["root"]["issued_at"] != issued
        || !(issued <= start && start < expiry && expiry < arrival && arrival < receipt_deadline)
        || acknowledged["attempt"] != "attempt-B"
        || late_event["attempt"] != "attempt-A"
        || replay["attempt"] != "attempt-A"
        || ![acknowledged, late_event, replay].into_iter().all(verified)
    {
        return Err("missing receipt verification or inconsistent timing".into());
    }
    if accepted["by"] != "Buyer"
        || choice != ack_b
        || choice["attempt"] != "attempt-B"
        || choice["by"] != "Receiver"
        || ack_a["attempt"] != "attempt-A"
        || before["accepted"] != *accepted
        || late["accepted"] != *accepted
        || after != *journal
        || !before["attempts"][0]["acknowledgment"].is_null()
        || late["attempts"][0]["acknowledgment"] != *ack_a
        || late["duplicates"] != 0
        || journal["duplicates"] != signed["duplicate_returns"]
        || signed["processing_attempts"] != journal["dispatches"]
        || signed["accepted_count"] != u64::from(!accepted.is_null())
        || signed["late_candidates"]
            != events
                .iter()
                .filter(|e| e["receiver"] == "late candidate retained")
                .count()
        || signed["duplicate_returns"]
            != events
                .iter()
                .filter(|e| e["receiver"] == "duplicate ignored")
                .count()
    {
        return Err("incomplete pilot history for presentation".into());
    }

    let output = read("B/preview.bmp")?;
    let product = hash(&choice["output_sha256"])?;
    let receipt_a = hash(&ack_a["receipt_sha256"])?;
    let receipt_b = hash(&ack_b["receipt_sha256"])?;
    let source = hash(&job["input_digest"])?;
    let config = hash(&job["configuration"]["digest"])?;
    if output != read("A/preview.bmp")?
        || digest(&output) != product
        || ack_a["output_sha256"] != product
        || receipt_a == receipt_b
        || digest(&read("A/V.cbor")?) != receipt_a
        || digest(&read("B/V.cbor")?) != receipt_b
        || digest(&read("source.bmp")?) != source
        || digest(&read("recipe.txt")?) != config
    {
        return Err("pilot artifacts disagree with receiver records".into());
    }

    let position =
        |timestamp: u64| 100.0 * (timestamp - issued) as f64 / (receipt_deadline - issued) as f64;
    let simulated = |key| {
        measurement(
            &local["simulated_seconds"],
            &signed["simulated_seconds"],
            key,
            "s",
        )
    };
    let elapsed = |key| measurement(&local["elapsed_us"], &signed["elapsed_us"], key, "µs");
    Ok(format!(
        include_str!("../index.html"),
        style = include_str!("../report.css"),
        order = order,
        revision = revision,
        task = label(&job["task_id"])?,
        deliverable = label(&job["deliverable_ids"][0])?,
        orders = usize::from(first["order_id"] == job["order_id"]),
        attempts = number(&signed["processing_attempts"])?,
        accepted = number(&signed["accepted_count"])?,
        denials = denials,
        transfers = transfer_count,
        dispatches = dispatch_count,
        late = number(&signed["late_candidates"])?,
        duplicates = number(&signed["duplicate_returns"])?,
        payments = number(&signed["external_payment_actions"])?,
        settlements = number(&signed["settlement_effects"])?,
        auth_a = number(&event(events, "authorized", "attempt-A")?["at"])?,
        dispatch_a = number(&event(events, "dispatched", "attempt-A")?["at"])?,
        interrupted = number(&event(events, "return_interrupted", "attempt-A")?["at"])?,
        fence = number(&event(events, "fence", "attempt-A")?["at"])?,
        release = number(&no_release["at"])?,
        provider = number(&no_provider["at"])?,
        auth_b = issued,
        start_pct = position(start),
        expiry_pct = position(expiry),
        arrival_pct = position(arrival),
        start = start,
        expiry = expiry,
        arrival = arrival,
        ack = number(&acknowledged["at"])?,
        choice = number(&accepted["at"])?,
        restored = number(&event(events, "receiver", "restarted from receiver.json")?["at"])?,
        returned = number(&late_event["at"])?,
        replayed = number(&replay["at"])?,
        cutoff = receipt_deadline,
        worker = label(&job["executor"])?,
        before = label(&before["accepted"]["choice"]["attempt"])?,
        after = label(&after["accepted"]["choice"]["attempt"])?,
        source = source,
        config = config,
        recipe = label(&job["recipe_version"])?,
        product = product,
        product_short = &product[..12],
        bytes = output.len(),
        receipt_a = receipt_a,
        receipt_b = receipt_b,
        short_a = &receipt_a[..12],
        short_b = &receipt_b[..12],
        both_attempts = measurement(local, signed, "processing_attempts", "")?,
        both_accepted = measurement(local, signed, "accepted_count", "")?,
        sim_accept = simulated("to_accept")?,
        sim_recover = simulated("to_recover")?,
        elapsed_accept = elapsed("to_accept")?,
        elapsed_recover = elapsed("to_recover")?,
    ))
}
