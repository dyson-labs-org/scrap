//! SERVICE-MODES §4. Offline ground exchange with a simulated clock and job.
//! Run with cargo run --offline -p scrap-core --no-default-features --example execution_only

use scrap_core::{
    context::{self, Configuration, ExecutionContext, Limits, RootGrant},
    derive_public_key,
    mode::{Agreement, Choice, Error, REQUIRED},
    sha256, KeySigner, PublicKey, TimeWindow,
};
use std::time::Duration;

const INPUT: &[u8] = b"archived scene";
const CONFIG: &[u8] = b"scale=2";

// Public fixture keys only. Provision each participant independently in deployment.
fn participant(n: u8) -> (PublicKey, KeySigner) {
    let mut secret = [0; 32];
    secret[31] = n;
    let public = derive_public_key(&secret).unwrap().try_into().unwrap();
    (public, KeySigner::from_slice(&secret).unwrap())
}

fn main() -> Result<(), Error> {
    let (issuer_key, issuer) = participant(1);
    let (command_key, subject) = participant(2);
    let (executor_key, worker) = participant(3);

    // Offline provisioned records for the ground vector. The prior attempt
    // is assumed reconciled and this replacement independently authorized.
    let job = ExecutionContext {
        customer: "customer".into(),
        order_id: "order-17".into(),
        revision: 2,
        coordinator: "ops".into(),
        task_id: "preview".into(),
        attempt_id: "try-2".into(),
        predecessor: Some("try-1".into()),
        deliverable_ids: vec!["image".into()],
        issuer: "operator".into(),
        executor: "worker".into(),
        recipient: "receiver".into(),
        input_digest: sha256(INPUT),
        operation: "task:execute:preview".into(),
        recipe_version: "v3".into(),
        limits: Limits {
            start: 105,
            deadline: 120,
            max_output_bytes: 1024,
        },
        configuration: Some(Configuration {
            id: "scale".into(),
            revision: 1,
            digest: sha256(CONFIG),
        }),
        external_refs: vec![],
    };
    let root = RootGrant {
        jti: "grant-ground".into(),
        subject: "customer".into(),
        issued_at: 100,
        expires: 120,
        window: Some(TimeWindow {
            start: 105,
            end: 120,
        }),
        issuer_key,
        command_key,
        executor_key,
    };
    let agreement = Agreement {
        required: REQUIRED,
        supported: &["execution-only"],
        terms: b"preview service v1",
        choice: Choice::ExecutionOnly,
    };
    let c = job.encode()?;
    let bind = || agreement.bind(&job, &root, &c, INPUT, Some(CONFIG));

    // Issuer sends both envelopes. Subject verifies them and sends exact W.
    let issued = bind()?.sign_grant(&issuer)?;
    let grant = bind()?.verify_grant(issued.grant(), issued.selection())?;
    let w = grant.sign_request(&subject)?;

    // Single simulated worker. In production, recover existing claims first,
    // then persist a new exclusive claim and possible dispatch (SCRAP §10.4).
    let now = Duration::from_secs(110);
    let admitted = bind()?.verify_request(&w, now, now)?;
    let start = admitted.check_dispatch(now, now, None)?;
    let products: &[&[u8]] = &[b"preview bytes"];
    let v = start.sign_receipt(now.as_secs(), products, &worker)?;

    // An independent new-work check at the exclusive deadline must fail.
    let stale = Duration::from_secs(120);
    let error = bind()?.verify_request(&w, stale, stale).unwrap_err();
    assert_eq!(error, Error::Context(context::Error::Expired));
    println!("stale grant rejected before dispatch at 120");

    // Historical review of the saved exchange uses the retained start.
    let history = bind()?.verify_historical_request(&w)?;
    let checked = history.verify_receipt(v.wire(), now.as_secs(), products)?;
    println!(
        "verified-assertion for {} at {} (execution-only)",
        job.task_id,
        checked.started_at()
    );
    Ok(())
}
