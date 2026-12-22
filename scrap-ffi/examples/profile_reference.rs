//! Generate public example bytes and direct Rust decisions. Test keys only.
//! tests/check_profiles.py checks these against the published vectors before C runs.
use scrap_core::{
    context::{Configuration, Error as Context, ExecutionContext, Limits, RootGrant},
    derive_public_key,
    mode::{Agreement, Choice, Error, FundingVerifier, HistoricalRequest, REQUIRED},
    sha256, KeySigner, PublicKey, TimeWindow,
};
use std::time::Duration;

fn participant(n: u8) -> (PublicKey, KeySigner) {
    let mut secret = [0; 32];
    secret[31] = n;
    (
        derive_public_key(&secret).unwrap().try_into().unwrap(),
        KeySigner::from_slice(&secret).unwrap(),
    )
}

struct Approved<'a>(&'a [u8]);
impl FundingVerifier for Approved<'_> {
    fn funded_and_timely(&self, request: &HistoricalRequest<'_>, latest: Duration) -> bool {
        request.wire() == self.0 && latest == Duration::from_secs(110)
    }
}

fn bytes(name: &str, data: &[u8]) {
    println!("bytes {name} {}", hex::encode(data));
}

// Independent expectations for this small example only. The C client checks
// the corresponding named constants and the runner compares both transcripts.
fn decision<T>(name: &str, result: Result<T, Error>, expected: Option<Error>) {
    assert_eq!(result.err(), expected, "{name}");
    println!(
        "case {name} {}",
        match expected {
            None => 0,
            Some(Error::Unsupported) => -102,
            Some(Error::Malformed) => -104,
            Some(Error::Selection) => -105,
            Some(Error::Assertion) => -107,
            Some(Error::FundingRequired) => -108,
            Some(Error::Context(Context::WrongContext)) => -112,
            Some(Error::Context(Context::WrongInput)) => -113,
            Some(Error::Context(Context::Expired)) => -120,
            Some(Error::Context(Context::UncertainTime)) => -121,
            Some(other) => panic!("unmapped decision {other:?}"),
        }
    );
}

fn main() -> Result<(), Error> {
    let (issuer_key, issuer) = participant(1);
    let (command_key, subject) = participant(2);
    let (executor_key, worker) = participant(3);
    bytes("issuer_key", &issuer_key);
    bytes("command_key", &command_key);
    bytes("executor_key", &executor_key);
    let input = b"archived scene";
    let config = b"scale=2";
    let products: &[&[u8]] = &[b"preview bytes"];
    let commitment = sha256(b"test payment secret");
    bytes("input_digest", &sha256(input));
    bytes("config_digest", &sha256(config));
    bytes("payment_hash", &commitment);
    let time = Duration::from_secs;
    let mut previous = Vec::new();
    for paid in [false, true] {
        let job = ExecutionContext {
            customer: "customer".into(),
            order_id: if paid { "order-18" } else { "order-17" }.into(),
            revision: 2,
            coordinator: "ops".into(),
            task_id: if paid { "preview-ext" } else { "preview" }.into(),
            attempt_id: if paid { "try-4" } else { "try-2" }.into(),
            predecessor: Some(if paid { "try-3" } else { "try-1" }.into()),
            deliverable_ids: vec![if paid { "image-ext" } else { "image" }.into()],
            issuer: "operator".into(),
            executor: "worker".into(),
            recipient: "receiver".into(),
            input_digest: sha256(input),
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
                digest: sha256(config),
            }),
            external_refs: if paid {
                vec![b"scope-1/ref-42/v2".to_vec()]
            } else {
                vec![]
            },
        };
        let root = RootGrant {
            jti: if paid { "grant-scoped" } else { "grant-ground" }.into(),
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
            supported: &["execution-only", "paid"],
            terms: if paid {
                b"paid preview v1"
            } else {
                b"preview service v1"
            },
            choice: if paid {
                Choice::Paid {
                    payment_hash: commitment,
                    amount_msat: 3500.try_into().unwrap(),
                    timeout_blocks: 144.try_into().unwrap(),
                }
            } else {
                Choice::ExecutionOnly
            },
        };
        let c = job.encode()?;
        let bind = || agreement.bind(&job, &root, &c, input, Some(config));
        let issued = bind()?.sign_grant(&issuer)?;
        let g = issued.grant();
        let s = issued.selection();
        let w = bind()?.verify_grant(g, s)?.sign_request(&subject)?;
        let admit = || bind()?.verify_request(&w, time(105), time(105));
        let dispatch = || admit()?.check_dispatch(time(110), time(110), Some(&Approved(&w)));
        let v = dispatch()?.sign_receipt(110, products, &worker)?;
        let prefix = if paid { "paid" } else { "offline" };
        for (label, data) in [
            ("context", c.as_slice()),
            ("grant", g),
            ("selection", s),
            ("terms", agreement.terms),
            ("request", &w),
            ("receipt", v.wire()),
        ] {
            bytes(&format!("{prefix}_{label}"), data);
        }
        decision("context", bind(), None);
        decision("grant", bind()?.verify_grant(g, s), None);
        decision("admission", admit(), None);
        decision(
            if paid {
                "paid-dispatch"
            } else {
                "offline-dispatch"
            },
            dispatch(),
            None,
        );
        let history = || bind()?.verify_historical_request(&w);
        decision("historical", history(), None);
        decision(
            "receipt",
            history()?.verify_receipt(v.wire(), 110, products),
            None,
        );
        if paid {
            decision(
                "missing-funding",
                admit()?.check_dispatch(time(110), time(110), None),
                Some(Error::FundingRequired),
            );
            decision(
                "other-receipt",
                history()?.verify_receipt(&previous, 110, products),
                Some(Error::Assertion),
            );
            let downgraded = Agreement {
                choice: Choice::ExecutionOnly,
                ..agreement
            };
            decision(
                "downgrade",
                downgraded
                    .bind(&job, &root, &c, input, Some(config))?
                    .verify_historical_request(&w),
                Some(Error::Selection),
            );
        } else {
            let unsupported = Agreement {
                supported: &["paid"],
                ..agreement
            };
            decision(
                "unsupported",
                unsupported.bind(&job, &root, &c, input, Some(config)),
                Some(Error::Unsupported),
            );
            decision(
                "invalid-request",
                bind()?.verify_historical_request(&w[..w.len() - 1]),
                Some(Error::Malformed),
            );
            decision(
                "wrong-input",
                agreement.bind(&job, &root, &c, b"changed", Some(config)),
                Some(Error::Context(Context::WrongInput)),
            );
            let mut other = job.clone();
            other.revision += 1;
            decision(
                "revision",
                agreement.bind(&other, &root, &c, input, Some(config)),
                Some(Error::Context(Context::WrongContext)),
            );
            let other = ExecutionContext {
                recipient: "other".into(),
                ..job.clone()
            };
            decision(
                "recipient",
                agreement.bind(&other, &root, &c, input, Some(config)),
                Some(Error::Context(Context::WrongContext)),
            );
            decision(
                "expired",
                bind()?.verify_request(&w, time(120), time(120)),
                Some(Error::Context(Context::Expired)),
            );
            decision(
                "expired-dispatch",
                admit()?.check_dispatch(time(120), time(120), None),
                Some(Error::Context(Context::Expired)),
            );
            decision(
                "uncertain",
                admit()?.check_dispatch(time(119), time(120), None),
                Some(Error::Context(Context::UncertainTime)),
            );
            previous = v.wire().to_vec();
        }
    }
    Ok(())
}
