//! Reproduce both producers and the mutations in test-vectors/mode/verify.py.
//! The JSON records decisions, but only the two positive exchanges have bytes.
mod common;
use common::*;

use ciborium::value::Value as Cbor;
use scrap_core::{
    context::{self, ExecutionContext, RootGrant},
    decode, encode,
    mode::*,
    sha256, sign_message,
};
use serde_json::Value;
use std::time::Duration;

fn policy(paid: bool) -> Agreement<'static> {
    if paid {
        Agreement {
            required: REQUIRED,
            supported: &["paid"],
            terms: b"paid preview v1",
            choice: Choice::Paid {
                payment_hash: sha256(b"test payment secret"),
                amount_msat: 3500u64.try_into().unwrap(),
                timeout_blocks: 144u32.try_into().unwrap(),
            },
        }
    } else {
        Agreement {
            required: REQUIRED,
            supported: &["execution-only"],
            terms: b"preview service v1",
            choice: Choice::ExecutionOnly,
        }
    }
}

fn bind<'a>(policy: Agreement<'a>, job: &'a ExecutionContext, root: &'a RootGrant) -> Binding<'a> {
    policy
        .bind(job, root, &job.encode().unwrap(), INPUT, Some(CONFIG))
        .unwrap()
}

// The paid fixture assumes external verification for this exact W only.
struct Funded<'a>(&'a [u8]);

impl FundingVerifier for Funded<'_> {
    fn funded_and_timely(&self, request: &HistoricalRequest<'_>, latest: Duration) -> bool {
        assert_eq!(request.agreement().choice, policy(true).choice);
        request.wire() == self.0 && latest < sec(120)
    }
}

fn sec(n: u64) -> Duration {
    Duration::from_secs(n)
}

fn vectors() -> Value {
    serde_json::from_str(include_str!("../../test-vectors/mode/vectors.json")).unwrap()
}

#[test]
fn exact_producers_and_verifiers_preserve_all_context_bytes() {
    let modes = vectors();
    let contexts: Value =
        serde_json::from_str(include_str!("../../test-vectors/context/vectors.json")).unwrap();
    for paid in [false, true] {
        let (job, root) = job(paid);
        let agreement = policy(paid);
        let mode = &modes[agreement.choice.name()];
        let context = &contexts["jobs"][mode["job"].as_str().unwrap()];
        assert_eq!(agreement.terms, raw(&mode["terms"]));
        let local = || {
            agreement
                .bind(&job, &root, &raw(&context["context"]), INPUT, Some(CONFIG))
                .unwrap()
        };
        let grant = local().sign_grant(&signer(1)).unwrap();
        assert_eq!(grant.grant(), raw(&context["grant"]));
        let w = local()
            .verify_grant(grant.grant(), grant.selection())
            .unwrap()
            .sign_request(&signer(2))
            .unwrap();
        assert_eq!(w, raw(&mode["request"]));
        assert_eq!(parts::<4>(&w)[2], raw(&context["request"]));
        let admitted = local().verify_request(&w, sec(105), sec(105)).unwrap();
        assert_eq!(admitted.request().context(), &job);
        assert_eq!(admitted.request().grant().digest, sha256(grant.grant()));
        // Funded would panic if called for execution-only.
        let dispatch = admitted
            .check_dispatch(sec(110), sec(110), Some(&Funded(&w)))
            .unwrap();
        let v = dispatch.sign_receipt(110, PRODUCTS, &signer(3)).unwrap();
        assert_eq!(v.wire(), raw(&mode["receipt"]));
        assert_eq!(parts::<2>(v.wire())[0], raw(&context["receipt"]));
        let history = local().verify_historical_request(&w).unwrap();
        let checked = history.verify_receipt(v.wire(), 110, PRODUCTS).unwrap();
        assert_eq!(checked.wire(), v.wire());
        assert_eq!(checked.started_at(), 110);
        assert!(history.verify_receipt(v.wire(), 111, PRODUCTS).is_err());
        assert!(history.verify_receipt(v.wire(), 110, &[b"wrong"]).is_err());
    }
}

fn parts<const N: usize>(data: &[u8]) -> [Vec<u8>; N] {
    let array: Cbor = decode(data).unwrap();
    let fields = array.as_array().unwrap();
    assert_eq!(fields.len(), N);
    std::array::from_fn(|i| fields[i].as_bytes().unwrap().clone())
}

fn pack(items: &[&[u8]]) -> Vec<u8> {
    encode(&Cbor::Array(
        items
            .iter()
            .map(|item| Cbor::Bytes(item.to_vec()))
            .collect(),
    ))
    .unwrap()
}

fn fields(data: &[u8]) -> Vec<Cbor> {
    let env: Cbor = decode(data).unwrap();
    let protected = env.as_map().unwrap()[0].1.as_bytes().unwrap();
    let array: Cbor = decode(protected).unwrap();
    array.into_array().unwrap()
}

fn signed(n: u8, fields: Vec<Cbor>) -> Vec<u8> {
    let protected = encode(&Cbor::Array(fields)).unwrap();
    let signature = sign_message(&secret(n), &protected).unwrap();
    encode(&Cbor::Map(vec![
        ("protected".into(), Cbor::Bytes(protected)),
        ("signature".into(), Cbor::Bytes(signature)),
    ]))
    .unwrap()
}

fn bad_der(data: &[u8]) -> Vec<u8> {
    let mut env: Cbor = decode(data).unwrap();
    env.as_map_mut().unwrap()[1].1 = Cbor::Bytes(b"12345678".to_vec());
    encode(&env).unwrap()
}

fn hash(data: &[u8]) -> Cbor {
    Cbor::Bytes(sha256(data).to_vec())
}

fn invalid(paid: bool, index: &str) -> Vec<Cbor> {
    let h = || hash(b"test payment secret");
    let name: Cbor = if paid { "paid" } else { "execution-only" }.into();
    match (paid, index) {
        (true, "0") => vec![name],
        (true, "1") => vec![name, h(), 3500.into()],
        (true, "2") => vec![name, Cbor::Bytes(vec![]), 1.into(), 1.into()],
        (true, "3") => vec![name, h(), 0.into(), 144.into()],
        (true, "4") => vec![name, h(), true.into(), 144.into()],
        (true, "5") => vec![name, h(), 3500.into(), 0.into()],
        (true, "6") => vec![name, h(), 3500.into(), (1u64 << 32).into()],
        (false, "0") => vec![name, Cbor::Null],
        (false, "1") => vec![name, Cbor::Bytes(vec![0; 32])],
        (false, "2") => vec![name, h(), 3500.into(), 144.into()],
        _ => panic!("unexpected invalid choice {index}"),
    }
}

// Re-sign dependent messages so a negative test reaches the intended layer.
fn mutate(label: &str, paid: bool, w: Vec<u8>, v: Vec<u8>) -> (Vec<u8>, Vec<u8>, u64) {
    let [mut g, mut s, mut q, mut a] = parts(&w);
    let [mut r, mut b] = parts(&v);
    let mut start = 110;
    match label {
        "stripped" => return (q, r, start),
        "missing-selection" => return (pack(&[&g, &q, &a]), v, start),
        "trailing" => return ([w, vec![0]].concat(), v, start),
        "malformed-selection" => s = bad_der(&s),
        "malformed-confirmation" => a = bad_der(&a),
        "malformed-assertion" => b = bad_der(&b),
        "wrong-issuer" => s = signed(2, fields(&s)),
        "wrong-grant" => g.push(b'x'),
        "wrong-subject" => a = signed(1, fields(&a)),
        "wrong-request" => q.push(b'x'),
        "wrong-worker" => b = signed(4, fields(&b)),
        "wrong-link" => {
            let mut assertion = fields(&b);
            assertion[2] = hash(&[w, vec![b'x']].concat());
            b = signed(3, assertion);
        }
        _ => {
            let mut selection = fields(&s);
            let choice = selection[4].as_array_mut().unwrap();
            match label {
                "malformed-grant" => g = bad_der(&g),
                "malformed-request" => q = bad_der(&q),
                "malformed-receipt" => r = bad_der(&r),
                "wrong-terms" => selection[3] = hash(b"other"),
                "other-mode" => {
                    *choice = if paid {
                        vec!["execution-only".into()]
                    } else {
                        vec![
                            "paid".into(),
                            hash(b"test payment secret"),
                            3500.into(),
                            144.into(),
                        ]
                    }
                }
                "unknown-mode" => *choice = vec!["v2".into()],
                "changed-hash" => choice[1] = hash(b"x"),
                "changed-amount" => choice[2] = 1.into(),
                "changed-timeout" => choice[3] = 1.into(),
                _ if label.starts_with("invalid-choice-") => *choice = invalid(paid, &label[15..]),
                _ if label.starts_with("start-") => {
                    start = label[6..].parse().unwrap();
                    let mut receipt = fields(&r);
                    receipt[6] = start.into();
                    r = signed(3, receipt);
                }
                _ => return (w, v, start), // Only local policy changes.
            }
            selection[2] = hash(&g);
            s = signed(1, selection);
            a = signed(
                2,
                vec![PROFILE.into(), "confirm".into(), hash(&s), hash(&q)],
            );
            b = signed(
                3,
                vec![
                    PROFILE.into(),
                    "assert".into(),
                    hash(&pack(&[&g, &s, &q, &a])),
                    hash(&r),
                ],
            );
        }
    }
    (pack(&[&g, &s, &q, &a]), pack(&[&r, &b]), start)
}

// A malformed JSON policy must fail at the typed boundary, never be flattened.
fn strings<'a>(value: Option<&'a Value>, default: &[&'a str]) -> Result<Vec<&'a str>, Error> {
    match value {
        None => Ok(default.to_vec()),
        Some(v) => v
            .as_array()
            .ok_or(Error::Unsupported)?
            .iter()
            .map(|s| s.as_str().ok_or(Error::Unsupported))
            .collect(),
    }
}

fn check(case: &Value, modes: &Value) -> Result<(), Error> {
    let name = case["mode"].as_str().unwrap();
    let paid = name == "paid";
    let (job, root) = job(paid);
    let mut agreement = policy(paid);
    let required = strings(case.get("required"), agreement.required)?;
    let supported = strings(case.get("supported"), agreement.supported)?;
    agreement.required = &required;
    agreement.supported = &supported;
    let local = agreement.bind(&job, &root, &job.encode()?, INPUT, Some(CONFIG))?;
    let (w, v, start) = mutate(
        case["case"].as_str().unwrap(),
        paid,
        raw(&modes[name]["request"]),
        raw(&modes[name]["receipt"]),
    );
    let request = local.verify_request(&w, sec(110), sec(110))?;
    request.request().verify_receipt(&v, start, PRODUCTS)?;
    let funded = Funded(&w);
    let proof = case
        .get("funded")
        .map_or(paid, |f| f == true)
        .then_some(&funded as &dyn FundingVerifier);
    request.check_dispatch(sec(110), sec(110), proof)?;
    Ok(())
}

#[test]
fn all_published_mode_decisions() {
    use context::Error::{BadSignature, BeforeStart, Expired};
    let modes = vectors();
    let cases = modes["cases"].as_array().unwrap();
    assert_eq!(cases.len(), 83);
    for case in cases {
        let name = case["case"].as_str().unwrap();
        let expected = match case["expect"].as_str().unwrap() {
            "verified-assertion" => Ok(()),
            "unsupported" => Err(Error::Unsupported),
            "hold" => Err(Error::FundingRequired),
            "outside" => Err(Error::Context(if name == "start-104" {
                BeforeStart
            } else {
                Expired
            })),
            "malformed" if name.starts_with("malformed-") => Err(Error::Context(BadSignature)),
            "malformed" => Err(Error::Malformed),
            _ if matches!(name, "wrong-issuer" | "wrong-subject" | "wrong-worker") => {
                Err(Error::Context(BadSignature))
            }
            "selection" => Err(Error::Selection),
            "confirmation" => Err(Error::Confirmation),
            "assertion" => Err(Error::Assertion),
            other => panic!("unmapped case {other}"),
        };
        assert_eq!(check(case, &modes), expected, "{case}");
    }
}

#[test]
fn paid_funding_is_bound_to_exact_w_and_never_inferred() {
    let (job, root) = job(true);
    let w = raw(&vectors()["paid"]["request"]);
    let admitted = || {
        bind(policy(true), &job, &root)
            .verify_request(&w, sec(110), sec(110))
            .unwrap()
    };
    for proof in [
        None,
        Some(&Funded(b"another obligation") as &dyn FundingVerifier),
    ] {
        let result = admitted().check_dispatch(sec(110), sec(110), proof);
        assert_eq!(result.unwrap_err(), Error::FundingRequired);
    }
    let [g, s, q, _] = parts(&w);
    for stripped in [&q, &pack(&[&g, &s, &q])] {
        assert!(bind(policy(true), &job, &root)
            .verify_historical_request(stripped)
            .is_err());
    }
    // Same assignment and G, both modes advertised. Independently valid
    // alternate terms still cannot change this claim, even with fresh signatures.
    for other in [
        Agreement {
            supported: &["execution-only", "paid"],
            ..policy(false)
        },
        Agreement {
            terms: b"new terms",
            ..policy(true)
        },
    ] {
        let alternate = bind(other, &job, &root).sign_grant(&signer(1)).unwrap();
        assert_eq!(alternate.grant(), g);
        let changed = alternate.sign_request(&signer(2)).unwrap();
        for (local, incoming) in [(policy(true), &changed), (other, &w)] {
            assert_eq!(
                bind(local, &job, &root)
                    .verify_historical_request(incoming)
                    .unwrap_err(),
                Error::Selection
            );
        }
    }
    let empty = Agreement {
        terms: b"",
        ..policy(true)
    };
    assert_eq!(
        empty
            .bind(&job, &root, &job.encode().unwrap(), INPUT, Some(CONFIG))
            .unwrap_err(),
        Error::MissingTerms
    );
}

#[test]
fn dispatch_rechecks_closed_bounds_and_recovery_uses_retained_evidence() {
    use context::Error::{Expired, UncertainTime};
    let (job, root) = job(false);
    let local = || bind(policy(false), &job, &root);
    let saved = &vectors()["execution-only"];
    let (w, v) = (raw(&saved["request"]), raw(&saved["receipt"]));
    let admit = || local().verify_request(&w, sec(110), sec(110)).unwrap();
    let last = sec(120) - Duration::from_nanos(1);
    let dispatch = |lo, hi| admit().check_dispatch(lo, hi, None);
    assert!(dispatch(sec(110), last).is_ok());
    assert_eq!(
        dispatch(last, sec(120)).unwrap_err(),
        Error::Context(UncertainTime)
    );
    assert_eq!(
        dispatch(sec(120), sec(120)).unwrap_err(),
        Error::Context(Expired)
    );
    assert_eq!(
        dispatch(sec(109), sec(109)).unwrap_err(),
        Error::Context(UncertainTime)
    );
    // A wider dispatch estimate cannot move the actual start before admission.
    let sign = |at| {
        dispatch(sec(109), sec(111))
            .unwrap()
            .sign_receipt(at, PRODUCTS, &signer(3))
    };
    assert_eq!(sign(109).err(), Some(Error::Context(UncertainTime)));
    assert_eq!(sign(110).unwrap().wire(), v);
    assert_eq!(
        dispatch(sec(111), sec(112))
            .unwrap()
            .sign_receipt(110, PRODUCTS, &signer(3))
            .unwrap_err(),
        Error::Context(UncertainTime)
    );
    assert_eq!(
        local().verify_request(&w, sec(124), sec(124)).unwrap_err(),
        Error::Context(Expired)
    );
    let retry = local().verify_historical_request(&w).unwrap();
    assert_eq!(retry.wire(), w);
    assert_eq!(retry.verify_receipt(&v, 110, PRODUCTS).unwrap().wire(), v);
}

#[test]
fn strict_framing_and_size_preflight() {
    use context::{Error::TooLarge, MAX_ITEM_BYTES};
    let (mut job, root) = job(false);
    let w = raw(&vectors()["execution-only"]["request"]);
    let [g, s, q, a] = parts(&w);
    for malformed in [
        [&[0x98, 4][..], &w[1..]].concat(),
        [&[0x84, 0x5a, 0, 0][..], &w[2..]].concat(),
        pack(&[&g, &s, &q, &a, b"extra"]),
        pack(&[&g, &[], &q, &a]),
        vec![0x84, 0x59, 0x01, 0x00],
    ] {
        assert_eq!(
            bind(policy(false), &job, &root)
                .verify_historical_request(&malformed)
                .unwrap_err(),
            Error::Malformed
        );
    }
    let large = pack(&[&g, &s, &q, &vec![0; MAX_ITEM_BYTES + 1]]);
    assert_eq!(
        bind(policy(false), &job, &root)
            .verify_historical_request(&large)
            .unwrap_err(),
        Error::Context(TooLarge)
    );
    // Context's maximum-size R must still fit inside V.
    job.deliverable_ids = (0..397).map(|i| format!("d{i}")).collect();
    job.limits.max_output_bytes = 0;
    job.deliverable_ids[0].push_str("xxxxx");
    let products = vec![&[][..]; 397];
    let local = || bind(policy(false), &job, &root);
    let w = local()
        .sign_grant(&signer(1))
        .unwrap()
        .sign_request(&signer(2))
        .unwrap();
    let receipt = local()
        .verify_request(&w, sec(110), sec(110))
        .unwrap()
        .check_dispatch(sec(110), sec(110), None)
        .unwrap()
        .sign_receipt(110, &products, &signer(3))
        .unwrap();
    assert!(receipt.wire().len() > MAX_ITEM_BYTES);
    local()
        .verify_historical_request(&w)
        .unwrap()
        .verify_receipt(receipt.wire(), 110, &products)
        .unwrap();
    job.deliverable_ids[0].push('x');
    assert_eq!(
        policy(false)
            .bind(&job, &root, &job.encode().unwrap(), INPUT, Some(CONFIG))
            .unwrap_err(),
        Error::Context(TooLarge)
    );
}

#[test]
fn scheduling_records_cannot_supply_missing_paid_evidence() {
    // Model only the illustrative external policy in mode/verify.py. Assume
    // authentic normalized records, never parse XML or trigger a payment.
    let modes = vectors();
    let (job, root) = job(true);
    let w = raw(&modes["paid"]["request"]);
    let v = raw(&modes["paid"]["receipt"]);
    let local = || bind(policy(true), &job, &root);
    let request = local().verify_historical_request(&w).unwrap();
    let required = [
        "terms",
        "funded",
        "verified-assertion",
        "recipient-ack",
        "buyer-acceptance",
        "release-checks",
    ];
    let eligible = |choice: Choice, records: &[&str]| {
        matches!(choice, Choice::Paid { .. }) && required.iter().all(|r| records.contains(r))
    };
    let paid = request.agreement().choice;
    request.verify_receipt(&v, 110, PRODUCTS).unwrap();
    assert!(eligible(paid, &required));
    assert!(!eligible(Choice::ExecutionOnly, &required));
    for record in [
        "service-request",
        "scheduled-package",
        "planning-response",
        "released-plan",
        "gateway-observation",
    ] {
        assert!(local()
            .verify_historical_request(record.as_bytes())
            .is_err());
        assert!(request
            .verify_receipt(record.as_bytes(), 110, PRODUCTS)
            .is_err());
        assert!(!eligible(paid, &[record]));
        for missing in 0..required.len() {
            let mut incomplete = required;
            incomplete[missing] = record;
            assert!(!eligible(paid, &incomplete));
        }
    }
}
