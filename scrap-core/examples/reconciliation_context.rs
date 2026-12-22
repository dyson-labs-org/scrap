//! Test keys only. Emit authenticated context evidence to the ground simulation.
//! This checks scrap-context/1 only. It cannot verify service terms or authorize work.
use scrap_core::{
    context::{ExecutionContext, Limits, RootGrant, ATTEMPT, PROFILE},
    derive_public_key, sha256, KeySigner,
};
use serde_json::{json, Value};
use std::time::Duration;

fn checked(recipient: &str) -> Value {
    let issuer = KeySigner::from_slice(&[1; 32]).unwrap();
    let subject = KeySigner::from_slice(&[2; 32]).unwrap();
    let worker = KeySigner::from_slice(&[3; 32]).unwrap();
    let input = b"archived scene";
    let products: &[&[u8]] = &[b"preview bytes"];
    let job = ExecutionContext {
        customer: "buyer".into(),
        order_id: "order".into(),
        revision: 1,
        coordinator: "ops".into(),
        task_id: "preview".into(),
        attempt_id: "try-1".into(),
        predecessor: None,
        deliverable_ids: vec!["image".into()],
        issuer: "operator".into(),
        executor: "worker".into(),
        recipient: recipient.into(),
        input_digest: sha256(input),
        operation: "task:execute:preview".into(),
        recipe_version: "v3".into(),
        limits: Limits {
            start: 105,
            deadline: 120,
            max_output_bytes: 1024,
        },
        configuration: None,
        external_refs: vec![],
    };
    let root = RootGrant {
        jti: "root-1".into(),
        subject: job.customer.clone(),
        issued_at: 100,
        expires: 119,
        window: None,
        issuer_key: derive_public_key(&[1; 32]).unwrap().try_into().unwrap(),
        command_key: derive_public_key(&[2; 32]).unwrap().try_into().unwrap(),
        executor_key: derive_public_key(&[3; 32]).unwrap().try_into().unwrap(),
    };
    let c = job.encode().unwrap();
    let bind = || {
        job.bind(&[ATTEMPT, PROFILE], &c, &root, input, None)
            .unwrap()
    };
    let signed = bind()
        .sign_grant(&issuer)
        .unwrap()
        .sign_request(&subject)
        .unwrap();
    let g = signed.grant().envelope().wire();
    let q = signed.envelope().wire();
    let received = bind().verify_grant(g).unwrap();
    let start = Duration::from_secs(110);
    let request = received.verify_request(q, start, start).unwrap();
    request.check_time(start, start).unwrap();
    assert!(request.check_time(start, Duration::from_secs(119)).is_err());
    let result = signed.sign_receipt(110, products, &worker).unwrap();
    let historical = bind()
        .verify_grant(g)
        .unwrap()
        .verify_historical_request(q)
        .unwrap();
    let r = historical
        .verify_receipt(result.envelope().wire(), 110, products)
        .unwrap();

    let j = request.context();
    let grant = request.grant().reference();
    json!({
        "customer":j.customer, "order":j.order_id, "revision":j.revision,
        "coordinator":j.coordinator, "task":j.task_id, "deliverable":j.deliverable_ids[0],
        "issuer":grant.issuer, "executor":j.executor, "recipient":j.recipient,
        "operation":j.operation, "recipe":j.recipe_version, "input_digest":hex::encode(j.input_digest),
        "attempt":j.attempt_id, "predecessor":j.predecessor, "grant_id":grant.jti,
        "context_digest":hex::encode(bind().digest()),
        "start":request.interval().start, "deadline":request.interval().end,
        "context":hex::encode(&c), "grant":hex::encode(g), "request":hex::encode(q),
        "started_at":r.started_at(), "receipt":hex::encode(r.envelope().wire()),
        "product":hex::encode(sha256(products[0])),
    })
}

fn main() {
    // Independent worlds: the other recipient has a valid, but different, signed job.
    println!("{}", json!([checked("receiver"), checked("other")]));
}
