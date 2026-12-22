//! Cross-implementation tests. Public fixture keys only.
use std::time::Duration;

use scrap_core::{context::*, derive_public_key, sha256, KeySigner, PublicKey, TimeWindow};
use serde_json::Value;

const REQUIRED: &[&str] = &[ATTEMPT, PROFILE];
const INPUT: &[u8] = b"archived scene";
const CONFIG: &[u8] = b"scale=2";
const PRODUCTS: &[&[u8]] = &[b"preview bytes"];

fn secret(n: u8) -> [u8; 32] {
    let mut key = [0; 32];
    key[31] = n;
    key
}

fn signer(n: u8) -> KeySigner {
    KeySigner::from_slice(&secret(n)).unwrap()
}
fn key(n: u8) -> PublicKey {
    derive_public_key(&secret(n)).unwrap().try_into().unwrap()
}

fn vectors() -> Value {
    serde_json::from_str(include_str!("../../test-vectors/context/vectors.json")).unwrap()
}

fn raw(v: &Value) -> Vec<u8> {
    hex::decode(v.as_str().unwrap()).unwrap()
}

fn job(scoped: bool) -> (ExecutionContext, RootGrant) {
    let assignment = ExecutionContext {
        customer: "customer".into(),
        order_id: if scoped { "order-18" } else { "order-17" }.into(),
        revision: 2,
        coordinator: "ops".into(),
        task_id: if scoped { "preview-ext" } else { "preview" }.into(),
        attempt_id: if scoped { "try-4" } else { "try-2" }.into(),
        predecessor: Some(if scoped { "try-3" } else { "try-1" }.into()),
        deliverable_ids: vec![if scoped { "image-ext" } else { "image" }.into()],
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
        external_refs: if scoped {
            vec![b"scope-1/ref-42/v2".to_vec()]
        } else {
            vec![]
        },
    };
    let grant = RootGrant {
        jti: if scoped {
            "grant-scoped"
        } else {
            "grant-ground"
        }
        .into(),
        subject: "customer".into(),
        issued_at: 100,
        expires: 120,
        window: Some(TimeWindow {
            start: 105,
            end: 120,
        }),
        issuer_key: key(1),
        command_key: key(2),
        executor_key: key(3),
    };
    (assignment, grant)
}

fn bind<'a>(job: &'a ExecutionContext, root: &'a RootGrant) -> Binding<'a> {
    job.bind(REQUIRED, &job.encode().unwrap(), root, INPUT, Some(CONFIG))
        .unwrap()
}

fn produce<'a>(job: &'a ExecutionContext, root: &'a RootGrant) -> VerifiedRequest<'a> {
    bind(job, root)
        .sign_grant(&signer(1))
        .unwrap()
        .sign_request(&signer(2))
        .unwrap()
}

fn verify(
    job: &ExecutionContext,
    root: &RootGrant,
    profile: &str,
    values: &Value,
) -> Result<VerifiedReceipt, Error> {
    job.bind(
        &[ATTEMPT, profile],
        &raw(&values["context"]),
        root,
        INPUT,
        Some(CONFIG),
    )?
    .verify_grant(&raw(&values["grant"]))?
    .verify_request(
        &raw(&values["request"]),
        Duration::from_secs(110),
        Duration::from_secs(110),
    )?
    .verify_receipt(&raw(&values["receipt"]), 110, PRODUCTS)
}

#[test]
fn both_python_chains_reproduce_and_verify_offline() {
    let all = vectors();
    for (name, scoped) in [("ground", false), ("scoped", true)] {
        let v = &all["jobs"][name];
        let (job, root) = job(scoped);
        assert_eq!(job.encode().unwrap(), raw(&v["context"]));
        assert_eq!(
            bind(&job, &root).digest().as_slice(),
            raw(&v["context_hash"])
        );
        let q = produce(&job, &root);
        let r = q.sign_receipt(110, PRODUCTS, &signer(3)).unwrap();
        for (kind, envelope) in [
            ("grant", q.grant().envelope()),
            ("request", q.envelope()),
            ("receipt", r.envelope()),
        ] {
            assert_eq!(envelope.wire(), raw(&v[kind]));
            let decoded: ciborium::value::Value = scrap_core::decode(envelope.wire()).unwrap();
            assert_eq!(
                decoded.as_map().unwrap()[0].1.as_bytes().unwrap(),
                envelope.protected()
            );
        }
        let checked = verify(&job, &root, PROFILE, v).unwrap();
        assert_eq!(checked.started_at(), 110);
        assert_eq!(checked.envelope().wire(), r.envelope().wire());
    }
}

#[test]
fn all_published_decisions_and_stable_rejection_stages() {
    let all = vectors();
    let cases = all["scoped_cases"].as_array().unwrap();
    let (job, root) = job(true);
    assert_eq!(cases.len(), 41);
    for case in cases {
        let mut input = all["jobs"]["scoped"].clone();
        let changes = case["replace"].as_object().unwrap();
        input.as_object_mut().unwrap().extend(changes.clone());
        let result = verify(&job, &root, case["negotiated"].as_str().unwrap(), &input).map(|_| ());
        let want = match case["expect"].as_str().unwrap() {
            "verified-assertion" => Ok(()),
            "bad-signature" => Err(Error::BadSignature),
            _ if case["case"] == "fallback" => Err(Error::UnsupportedProfile),
            _ if changes.values().any(|v| v == "") => Err(Error::MissingBinding),
            _ if changes.contains_key("context") => Err(Error::WrongContext),
            _ if changes.contains_key("grant") => Err(Error::WrongGrant),
            _ if changes.contains_key("request") => Err(Error::WrongRequest),
            _ if changes.contains_key("receipt") => Err(Error::WrongReceipt),
            _ => panic!("unmapped case {case}"),
        };
        assert_eq!(result, want, "{}", case["case"]);
    }
    let legacy = raw(&all["legacy_grant"]);
    let token = scrap_core::decode_capability_token(&legacy).unwrap();
    let computed: Value =
        serde_json::from_str(include_str!("../../test-vectors/computed.json")).unwrap();
    let public = computed["capability_token"]["keys"]["operator"]["public_key_hex"]
        .as_str()
        .unwrap();
    let issuer = hex::decode(public.strip_prefix("0x").unwrap()).unwrap();
    assert!(scrap_core::verify_signature(&issuer, &token.protected, &token.signature).unwrap());
    assert!(bind(&job, &root).verify_grant(&legacy).is_err());
}

#[test]
fn closed_uncertainty_exclusive_deadline_and_historical_evidence() {
    use Duration as D;
    let (mut job, mut root) = job(false);
    job.limits.start = 101;
    root.issued_at = 106;
    root.window.as_mut().unwrap().end = 115;
    let q = produce(&job, &root);
    assert_eq!(
        q.interval(),
        &TimeWindow {
            start: 106,
            end: 115
        }
    );
    let start = D::from_secs(106);
    let end = D::from_secs(115);
    let tick = D::from_nanos(1);
    assert_eq!(
        q.check_time(start - tick, start - tick),
        Err(Error::BeforeStart)
    );
    assert_eq!(q.check_time(start - tick, start), Err(Error::UncertainTime));
    assert_eq!(q.check_time(start, end - tick), Ok(()));
    assert_eq!(q.check_time(end - tick, end), Err(Error::UncertainTime));
    assert_eq!(q.check_time(end, start), Err(Error::UncertainTime));
    assert_eq!(q.check_time(end, end), Err(Error::Expired));
    assert_eq!(
        bind(&job, &root)
            .verify_grant(q.grant().envelope().wire())
            .unwrap()
            .verify_request(q.envelope().wire(), end, end)
            .unwrap_err(),
        Error::Expired
    );
    assert_eq!(
        q.sign_receipt(115, PRODUCTS, &signer(3)).unwrap_err(),
        Error::Expired
    );
    let r = q.sign_receipt(114, PRODUCTS, &signer(3)).unwrap();
    q.verify_receipt(r.envelope().wire(), 114, PRODUCTS)
        .unwrap();
    root.expires = 106;
    assert_eq!(
        job.bind(REQUIRED, &job.encode().unwrap(), &root, INPUT, Some(CONFIG))
            .unwrap_err(),
        Error::InvalidInterval
    );
}

#[test]
fn missing_or_unsupported_selections_and_substitutions() {
    let (job, root) = job(false);
    let c = job.encode().unwrap();
    let mut invalid = root.clone();
    invalid.command_key = [0; 33];
    assert_eq!(
        job.bind(REQUIRED, &c, &invalid, INPUT, Some(CONFIG))
            .unwrap_err(),
        Error::InvalidAssignment
    );
    for profiles in [
        &[][..],
        &[PROFILE],
        &[ATTEMPT],
        &[PROFILE, ATTEMPT, "extra/1"],
    ] {
        assert_eq!(
            job.bind(profiles, &c, &root, INPUT, Some(CONFIG))
                .unwrap_err(),
            Error::UnsupportedProfile
        );
    }
    assert_eq!(
        job.bind(REQUIRED, &c, &root, b"other", Some(CONFIG))
            .unwrap_err(),
        Error::WrongInput
    );
    for config in [None, Some(&b"scale=3"[..])] {
        assert_eq!(
            job.bind(REQUIRED, &c, &root, INPUT, config).unwrap_err(),
            Error::WrongConfiguration
        );
    }
    let q = produce(&job, &root);
    let r = q.sign_receipt(110, PRODUCTS, &signer(3)).unwrap();
    for (start, outputs) in [(109, PRODUCTS), (110, &[&b"other"[..]][..])] {
        assert_eq!(
            q.verify_receipt(r.envelope().wire(), start, outputs)
                .unwrap_err(),
            Error::WrongReceipt
        );
    }
    let mut other = job.clone();
    other.input_digest = sha256(b"different scene");
    let other_q = other
        .bind(
            REQUIRED,
            &other.encode().unwrap(),
            &root,
            b"different scene",
            Some(CONFIG),
        )
        .unwrap()
        .sign_grant(&signer(1))
        .unwrap()
        .sign_request(&signer(2))
        .unwrap();
    assert_eq!(
        other_q
            .verify_receipt(r.envelope().wire(), 110, PRODUCTS)
            .unwrap_err(),
        Error::WrongReceipt
    );
}

#[test]
fn limits_order_and_omitted_options() {
    let (mut job, mut root) = job(false);
    job.configuration = None;
    job.predecessor = None;
    root.window = None;
    job.deliverable_ids = vec!["x".into(), "y".into()];
    job.limits.max_output_bytes = 3;
    let q = job
        .bind(REQUIRED, &job.encode().unwrap(), &root, INPUT, None)
        .unwrap()
        .sign_grant(&signer(1))
        .unwrap()
        .sign_request(&signer(2))
        .unwrap();
    let products: &[&[u8]] = &[b"ab", b"c"];
    let r = q.sign_receipt(110, products, &signer(3)).unwrap();
    assert_eq!(
        q.verify_receipt(r.envelope().wire(), 110, &[b"c", b"ab"])
            .unwrap_err(),
        Error::WrongReceipt
    );
    for wrong in [&[][..], &[&b"ab"[..], &b"cd"[..]]] {
        assert_eq!(
            q.sign_receipt(110, wrong, &signer(3)).unwrap_err(),
            Error::WrongProducts
        );
    }
    job.external_refs = vec![vec![0, 255], vec![0, 255]];
    assert_eq!(job.encode(), Err(Error::InvalidAssignment));
    job.external_refs.clear();
    job.operation = "task:execute:*".into();
    assert_eq!(job.encode(), Err(Error::InvalidAssignment));
}

#[test]
fn strict_envelope_and_exact_protected_bytes() {
    let (job, root) = job(false);
    let grant = bind(&job, &root).sign_grant(&signer(1)).unwrap();
    let wire = grant.envelope().wire();
    let check = |data: &[u8]| bind(&job, &root).verify_grant(data).unwrap_err();
    assert_eq!(check(&[wire, &[0]].concat()), Error::Encoding);
    assert_eq!(check(&[&[0xb8, 2], &wire[1..]].concat()), Error::Encoding);
    assert_eq!(check(&vec![0; MAX_ITEM_BYTES + 1]), Error::TooLarge);
    let mut tampered = wire.to_vec();
    *tampered.last_mut().unwrap() ^= 1;
    assert_eq!(check(&tampered), Error::BadSignature);

    // A correctly signed non-shortest array length is still invalid.
    use ciborium::value::Value::{Bytes, Map};
    let protected = [&[0x98, 6], &grant.envelope().protected()[1..]].concat();
    let signature = scrap_core::sign_message(&secret(1), &protected).unwrap();
    let value = Map(vec![
        ("protected".into(), Bytes(protected)),
        ("signature".into(), Bytes(signature)),
    ]);
    assert_eq!(
        check(&scrap_core::encode(&value).unwrap()),
        Error::WrongGrant
    );
}

#[test]
fn caller_recovers_exact_retry_and_blocks_both_kinds_of_reuse() {
    let (job, root) = job(false);
    let q = produce(&job, &root);
    let g = q.grant().reference();
    assert_eq!((g.issuer, g.jti), ("operator", "grant-ground"));
    assert_eq!(g.digest, sha256(q.grant().envelope().wire()));

    // Model the caller's existing durable pending row, already found by
    // either unique index. Real deployments also compare separate service terms.
    let saved = (
        job.encode().unwrap(),
        q.grant().envelope().wire().to_vec(),
        q.envelope().wire().to_vec(),
    );
    let recover = |request: &VerifiedRequest| {
        let other = request.grant().reference();
        let context = request.context();
        assert!(
            (g.issuer, g.jti) == (other.issuer, other.jti)
                || (&job.customer, &job.coordinator, &job.attempt_id)
                    == (&context.customer, &context.coordinator, &context.attempt_id)
        );
        if saved
            == (
                context.encode().unwrap(),
                request.grant().envelope().wire().to_vec(),
                request.envelope().wire().to_vec(),
            )
        {
            "pending"
        } else {
            "conflict"
        }
    };
    let retry = bind(&job, &root)
        .verify_grant(&saved.1)
        .unwrap()
        .verify_historical_request(&saved.2)
        .unwrap();
    assert_eq!(recover(&retry), "pending");
    let mut reassigned = job.clone();
    reassigned.attempt_id = "try-3".into();
    assert_eq!(recover(&produce(&reassigned, &root)), "conflict");
    let mut replaced = root.clone();
    replaced.jti = "another".into();
    assert_eq!(recover(&produce(&job, &replaced)), "conflict");
}

#[test]
fn bind_reserves_room_for_every_product_and_the_full_signature() {
    let (mut job, root) = job(false);
    job.deliverable_ids = (0..500).map(|i| format!("d{i}")).collect();
    let rejected = |job: &ExecutionContext| {
        let context = job.encode().unwrap();
        assert_eq!(
            job.bind(REQUIRED, &context, &root, INPUT, Some(CONFIG))
                .err(),
            Some(Error::TooLarge)
        );
    };
    rejected(&job);

    // 397 empty products and five extra ID bytes bring the maximum signed
    // envelope to exactly 16 KiB. The actual signature length can vary.
    job.deliverable_ids.truncate(397);
    job.limits.max_output_bytes = 0;
    job.deliverable_ids[0].push_str("xxxxx");
    let q = produce(&job, &root);
    let empty = vec![&[][..]; job.deliverable_ids.len()];
    let receipt = q.sign_receipt(119, &empty, &signer(3)).unwrap();
    let wire = receipt.envelope().wire();
    q.verify_receipt(wire, 119, &empty).unwrap();
    let decoded: ciborium::value::Value = scrap_core::decode(wire).unwrap();
    let sig_len = decoded.as_map().unwrap()[1].1.as_bytes().unwrap().len();
    assert_eq!(wire.len() - sig_len + 72, MAX_ITEM_BYTES);
    job.deliverable_ids[0].push('x');
    rejected(&job);
}
