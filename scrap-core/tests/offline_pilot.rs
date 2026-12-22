#[path = "../examples/offline_pilot/pilot/mod.rs"]
mod pilot;

use pilot::{
    exchange::{assignment, digest, Assignment, Role, CUTOFF},
    image::{preview, scene},
    journal::{Approval, Journal, Permissions},
    run, Result, Run,
};
use std::{
    fs,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

fn fresh(test: &str) -> PathBuf {
    let id = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    std::env::temp_dir().join(format!("offline-pilot-{test}-{}-{id}", std::process::id()))
}

fn load(path: &Path, name: &str) -> Result<Journal> {
    Ok(serde_json::from_slice(&fs::read(path.join(name))?)?)
}

#[test]
fn comparison_and_receiver_restart() -> Result<()> {
    let path = fresh("run");
    let trace = run(&path)?;
    assert!(run(&path).is_err()); // Preserve previous evidence.
    assert_eq!(
        digest(&fs::read(path.join("source.bmp"))?),
        "f23f1623f302523f8b126579e1d3d7a81670a420729c38e0d3bb396350f585d6"
    );
    for (name, dir) in [
        ("baseline", path.join("baseline")),
        ("execution_only", path.clone()),
    ] {
        let row = &trace[name];
        assert_eq!(row["accepted_count"], 1);
        assert_eq!(row["late_candidates"], 1);
        assert_eq!(row["duplicate_returns"], 1);
        assert_eq!(row["processing_attempts"], 2);
        assert_eq!(row["external_payment_actions"], 0);
        assert_eq!(row["settlement_effects"], 0);
        assert_eq!(row["simulated_seconds"]["to_accept"], 33);
        assert_eq!(row["simulated_seconds"]["to_recover"], 27);
        let checkpoint = load(&dir, "receiver.json")?;
        assert!(checkpoint.attempts[0].acknowledgment.is_none());
        assert_eq!(
            checkpoint.accepted.as_ref().unwrap()["choice"]["attempt"],
            "attempt-B"
        );
        let mut final_state = load(&dir, "receiver-136.json")?;
        assert_eq!(final_state.accepted, checkpoint.accepted);
        assert_eq!(final_state.transfers, 2);
        for (attempt, worker) in final_state.attempts.iter().zip(["A", "B"]) {
            let ack = attempt.acknowledgment.as_ref().unwrap();
            assert_eq!(
                ack["output_sha256"],
                "5426251d8f6006347419062898961402137f3c4ff11a910a05db72d65a91e812"
            );
            let receipt = dir.join(worker).join("V.cbor");
            if name == "baseline" {
                assert!(!receipt.exists());
                assert!(ack["receipt_sha256"].is_null());
            } else {
                assert_eq!(ack["receipt_sha256"], digest(&fs::read(receipt)?));
            }
        }
        for id in ["attempt-A", "attempt-B"] {
            assert_eq!(
                final_state
                    .accept(Role::Buyer, id, 137)
                    .unwrap_err()
                    .to_string(),
                "deliverable already accepted"
            );
        }
        assert_eq!(final_state.accepted, checkpoint.accepted);
    }
    fs::remove_dir_all(path)?;
    Ok(())
}

#[test]
fn deny_before_any_transfer_or_claim() -> Result<()> {
    let path = fresh("policy");
    fs::create_dir(&path)?;
    let input = scene();
    let runner = Run::new(&path, &input, true);
    let mut journal = Journal::default();
    let primary = assignment(Role::A, &input);
    runner.execute(&mut journal, Role::A, &Permissions::both(&primary), 100)?;
    journal.attempts[0].interrupted = true;
    let backup = assignment(Role::B, &input);
    let both = Permissions::both(&backup);
    assert!(runner.execute(&mut journal, Role::B, &both, 120).is_err()); // timeout only
    journal.fence(&path)?;
    let mut other = backup.clone();
    other.job.input_digest = [0; 32];
    for policy in [
        Permissions {
            release: None,
            ..both.clone()
        },
        Permissions {
            provider: None,
            ..both.clone()
        },
        Permissions {
            release: Some(Approval::new(Role::Owner, &other)),
            ..both.clone()
        },
        Permissions {
            provider: Some(Approval::new(Role::Provider, &primary)),
            ..both.clone()
        },
        Permissions {
            repeatable: false,
            ..both.clone()
        },
        Permissions {
            replacements: 0,
            ..both.clone()
        },
    ] {
        assert!(runner.execute(&mut journal, Role::B, &policy, 120).is_err());
        assert_eq!(
            (
                journal.transfers,
                journal.dispatches,
                journal.attempts.len()
            ),
            (1, 1, 1)
        );
        assert!(!path.join("B").exists());
    }
    runner.execute(&mut journal, Role::B, &both, 120)?;
    assert_eq!(
        journal.attempts[1].claim.assignment["job"]["predecessor"],
        "attempt-A"
    );
    fs::remove_dir_all(path)?;
    Ok(())
}

#[test]
fn restored_order_rejects_changed_image_or_mode_before_reassignment() -> Result<()> {
    let path = fresh("continuity");
    fs::create_dir(&path)?;
    let source = scene();
    let original = Run::new(&path, &source, true);
    let mut journal = Journal::default();
    original.execute(
        &mut journal,
        Role::A,
        &Permissions::both(&assignment(Role::A, &source)),
        100,
    )?;
    journal.attempts[0].interrupted = true;
    journal.fence(&path)?;
    let mut changed = source.clone();
    changed[54] ^= 255;
    for (input, scrap) in [(&changed, true), (&source, false)] {
        let resumed = Run::new(&path, input, scrap);
        let permissions = Permissions::both(&assignment(Role::B, input));
        let mut saved = load(&path, "fence.json")?;
        assert!(resumed
            .execute(&mut saved, Role::B, &permissions, 120)
            .is_err());
        assert_eq!(
            (saved.transfers, saved.dispatches, saved.attempts.len()),
            (1, 1, 1)
        );
        assert!(!path.join("B").exists());
    }
    original.execute(
        &mut journal,
        Role::B,
        &Permissions::both(&assignment(Role::B, &source)),
        120,
    )?;
    let mut recovered = load(&path, "B/started.json")?;
    recovered.attempts[0].claim.assignment = assignment(Role::A, &changed).record(true);
    assert!(original.receive(&mut recovered, Role::B, 132).is_err());
    assert!(recovered.attempts[1].acknowledgment.is_none());
    fs::remove_dir_all(path)?;
    Ok(())
}

#[test]
fn conflicting_attempt_or_grant_survives_restart() -> Result<()> {
    let path = fresh("claim");
    run(&path)?;
    let mut journal = load(&path, "A/possible-dispatch.json")?;
    let original = journal.attempts[0].claim.clone();
    assert!(journal.lookup(&original)?.unwrap().possible_dispatch);
    assert!(journal.possible_dispatch(&path).is_err());
    let mut same_attempt = original.clone();
    same_attempt.authority.push('x');
    let mut same_grant = original.clone();
    same_grant.attempt.push('x');
    let mut changed_wire = original.clone();
    changed_wire.request_sha256 = None;
    for claim in [same_attempt, same_grant, changed_wire] {
        assert_eq!(
            journal.claim(&path, claim).unwrap_err().to_string(),
            "attempt or grant conflict"
        );
    }
    assert_eq!(journal.attempts.len(), 1);
    fs::remove_dir_all(path)?;
    Ok(())
}

fn signed_mismatch(mut change: impl FnMut(&mut Assignment, &mut Vec<u8>)) -> Result<()> {
    let source = scene();
    let expected = assignment(Role::A, &source);
    let mut other = expected.clone();
    let mut bytes = source.clone();
    change(&mut other, &mut bytes);
    let request = other.authorize(&bytes)?;
    let product = preview(&bytes);
    let start = other.dispatch(other.admit(&bytes, &request)?)?;
    let v = other.sign(start, &product)?;
    other.verify(&bytes, &request, &v, &product)?; // fully authentic in its own assignment
    assert!(expected.verify(&source, &request, &v, &product).is_err());
    let original = expected.authorize(&source)?;
    assert!(expected.verify(&source, &original, &v, &product).is_err());
    Ok(())
}

#[test]
fn authentic_other_source() -> Result<()> {
    signed_mismatch(|job, bytes| {
        bytes[54] ^= 0xff;
        job.job.input_digest = scrap_core::sha256(bytes);
    })
}

#[test]
fn authentic_obsolete_revision() -> Result<()> {
    signed_mismatch(|job, _| job.job.revision = 1)
}

#[test]
fn authentic_unauthorized_recipient() -> Result<()> {
    signed_mismatch(|job, _| job.job.recipient = "other".into())
}

#[test]
fn authentic_changed_recipe() -> Result<()> {
    signed_mismatch(|job, _| job.job.recipe_version = "box-v2".into())
}

#[test]
fn authentic_wrong_context() -> Result<()> {
    signed_mismatch(|job, _| job.job.task_id = "other".into())
}

#[test]
fn expiry_prevents_both_admission_and_dispatch() -> Result<()> {
    let input = scene();
    let mut job = assignment(Role::A, &input);
    let req = job.authorize(&input)?;
    job.started_at = job.root.expires;
    assert!(job
        .dispatch(job.admit(&input, &req)?)
        .unwrap_err()
        .to_string()
        .contains("Expired"));
    job.admitted_at = job.root.expires;
    assert!(job
        .admit(&input, &req)
        .unwrap_err()
        .to_string()
        .contains("Expired"));
    Ok(())
}

#[test]
fn historical_assertion_and_independent_delivery_cutoff() -> Result<()> {
    let path = fresh("cutoff");
    run(&path)?;
    let input = scene();
    let runner = Run::new(&path, &input, true);
    assert!(assignment(Role::B, &input).root.expires < CUTOFF - 1);
    let mut unknown = load(&path, "B/possible-dispatch.json")?;
    assert_eq!(
        runner
            .receive(&mut unknown, Role::B, CUTOFF - 1)
            .unwrap_err()
            .to_string(),
        "missing start evidence"
    );
    let mut timely = load(&path, "B/started.json")?;
    runner.receive(&mut timely, Role::B, CUTOFF - 1)?;
    assert!(timely.attempts[1].acknowledgment.is_some());
    assert!(timely.accepted.is_none());
    assert!(timely.accept(Role::Receiver, "attempt-B", CUTOFF).is_err());
    let mut late = load(&path, "B/started.json")?;
    assert_eq!(
        runner
            .receive(&mut late, Role::B, CUTOFF)
            .unwrap_err()
            .to_string(),
        "receipt cutoff"
    );
    assert_eq!(
        late.events.last().unwrap()["verified_executor_assertion"],
        true
    );
    assert!(late.attempts[1].acknowledgment.is_none());
    assert!(late.accept(Role::Buyer, "attempt-B", CUTOFF).is_err());
    fs::remove_dir_all(path)?;
    Ok(())
}
