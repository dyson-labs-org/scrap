//! Test-only direct Rust client for test-vectors/execution. Trusted JSONL inputs.
use scrap_core::{
    compute_binding_hash, compute_proof_hash,
    context::{Configuration, Error as Context, ExecutionContext, Limits, RootGrant},
    mode::{Agreement, Choice, Error, FundingVerifier, HistoricalRequest},
    sha256, verify_signature, TimeWindow,
};
use serde_json::Value;
use std::{
    io::{self, BufRead},
    time::Duration,
};

fn text(v: &Value) -> &str {
    v.as_str().unwrap()
}
fn number(v: &Value) -> u64 {
    v.as_u64().unwrap()
}
fn bytes(v: &Value) -> Vec<u8> {
    hex::decode(text(v)).unwrap()
}
fn fixed<const N: usize>(v: &Value) -> [u8; N] {
    bytes(v).try_into().unwrap()
}
fn strings(v: &Value) -> Vec<&str> {
    v.as_array().unwrap().iter().map(text).collect()
}
fn buffers(v: &Value) -> Vec<Vec<u8>> {
    v.as_array().unwrap().iter().map(bytes).collect()
}

struct Funding<'a>(&'a Value);

impl FundingVerifier for Funding<'_> {
    fn funded_and_timely(&self, request: &HistoricalRequest<'_>, latest: Duration) -> bool {
        request.wire() == bytes(&self.0["request"])
            && latest == Duration::from_nanos(number(&self.0["latest_ns"]))
    }
}

fn profile(data: &Value) -> Result<(), Error> {
    let c = &data["call"];
    let a = &c["assignment"];
    let r = &c["root"];
    let p = &c["agreement"];
    let job = ExecutionContext {
        customer: text(&a["customer"]).into(),
        order_id: text(&a["order_id"]).into(),
        revision: number(&a["revision"]),
        coordinator: text(&a["coordinator"]).into(),
        task_id: text(&a["task_id"]).into(),
        attempt_id: text(&a["attempt_id"]).into(),
        predecessor: a["predecessor"].as_str().map(String::from),
        deliverable_ids: strings(&a["deliverable_ids"])
            .into_iter()
            .map(String::from)
            .collect(),
        issuer: text(&a["issuer"]).into(),
        executor: text(&a["executor"]).into(),
        recipient: text(&a["recipient"]).into(),
        input_digest: fixed(&a["input_digest"]),
        operation: text(&a["operation"]).into(),
        recipe_version: text(&a["recipe_version"]).into(),
        limits: Limits {
            start: number(&a["start"]),
            deadline: number(&a["deadline"]),
            max_output_bytes: number(&a["max_output_bytes"]),
        },
        configuration: Some(Configuration {
            id: text(&a["configuration_id"]).into(),
            revision: number(&a["configuration_revision"]),
            digest: fixed(&a["configuration_digest"]),
        }),
        external_refs: buffers(&a["external_refs"]),
    };
    let root = RootGrant {
        jti: text(&r["jti"]).into(),
        subject: text(&r["subject"]).into(),
        issued_at: number(&r["issued_at"]),
        expires: number(&r["expires"]),
        window: (number(&r["has_window"]) == 1).then(|| TimeWindow {
            start: number(&r["window_start"]),
            end: number(&r["window_end"]),
        }),
        issuer_key: fixed(&r["issuer_key"]),
        command_key: fixed(&r["command_key"]),
        executor_key: fixed(&r["executor_key"]),
    };
    let choice = match text(&p["mode"]) {
        "execution-only" => Choice::ExecutionOnly,
        "paid" => Choice::Paid {
            payment_hash: fixed(&p["payment_hash"]),
            amount_msat: number(&p["amount_msat"]).try_into().unwrap(),
            timeout_blocks: u32::try_from(number(&p["timeout_blocks"]))
                .unwrap()
                .try_into()
                .unwrap(),
        },
        unknown => panic!("unknown fixture mode {unknown}"),
    };
    let agreement = Agreement {
        required: &strings(&p["required"]),
        supported: &strings(&p["supported"]),
        terms: &bytes(&p["terms"]),
        choice,
    };
    let binding = agreement.bind(
        &job,
        &root,
        &bytes(&c["context"]),
        &bytes(&c["input"]),
        Some(&bytes(&c["configuration"])),
    )?;
    let op = text(&c["operation"]);
    let time = |field: &str, index: usize| Duration::from_nanos(number(&c[field][index]));
    match op {
        "BIND" => (),
        "GRANT" => {
            binding.verify_grant(&bytes(&c["grant"]), &bytes(&c["selection"]))?;
        }
        "ADMIT" | "DISPATCH" => {
            let admitted = binding.verify_request(
                &bytes(&c["request"]),
                time("admission", 0),
                time("admission", 1),
            )?;
            if op == "DISPATCH" {
                let funding = data.get("funding").map(Funding);
                admitted.check_dispatch(
                    time("dispatch", 0),
                    time("dispatch", 1),
                    funding.as_ref().map(|f| f as &dyn FundingVerifier),
                )?;
            }
        }
        "HISTORY" | "RECEIPT" => {
            let history = binding.verify_historical_request(&bytes(&c["request"]))?;
            if op == "RECEIPT" {
                let products = buffers(&c["products"]);
                let views = products.iter().map(Vec::as_slice).collect::<Vec<_>>();
                history.verify_receipt(&bytes(&c["receipt"]), number(&c["started_at"]), &views)?;
            }
        }
        _ => panic!("unknown fixture operation {op}"),
    }
    Ok(())
}

// Map public errors independently of the FFI. Fail loudly on unmapped outcomes.
fn category(result: Result<(), Error>) -> &'static str {
    match result {
        Ok(()) => "OK",
        Err(Error::Unsupported) => "UNSUPPORTED",
        Err(Error::Malformed) => "MALFORMED",
        Err(Error::MissingTerms) => "MISSING_TERMS",
        Err(Error::Selection) => "SELECTION",
        Err(Error::Assertion) => "ASSERTION",
        Err(Error::FundingRequired) => "FUNDING",
        Err(Error::Context(err)) => match err {
            Context::MissingBinding | Context::WrongContext => "CONTEXT",
            Context::WrongInput => "INPUT",
            Context::WrongConfiguration => "CONFIGURATION",
            Context::BadSignature => "SIGNATURE",
            Context::WrongReceipt => "WRONG_RECEIPT",
            Context::WrongProducts => "PRODUCTS",
            Context::Expired => "EXPIRED",
            Context::BeforeStart => "EARLY",
            Context::UncertainTime => "UNCERTAIN",
            other => panic!("unmapped context error {other:?}"),
        },
        Err(e) => panic!("unmapped mode error {e:?}"),
    }
}

fn legacy(c: &Value) -> &'static str {
    let jti = text(&c["jti"]);
    let payment = bytes(&c["payment"]);
    let message = bytes(&c["message"]);
    let hash = if c["operation"] == "BINDING" {
        compute_binding_hash(jti, &payment)
    } else {
        compute_proof_hash(jti, &payment, &bytes(&c["output"]), number(&c["timestamp"]))
    };
    assert_eq!(hash, sha256(&message));
    if verify_signature(&bytes(&c["key"]), &message, &bytes(&c["signature"])).unwrap() {
        "OK"
    } else {
        "SIGNATURE"
    }
}

fn main() {
    for line in io::stdin().lock().lines() {
        let data: Value = serde_json::from_str(&line.unwrap()).unwrap();
        let result = match text(&data["call"]["operation"]) {
            "BINDING" | "PROOF" => legacy(&data["call"]),
            _ => category(profile(&data)),
        };
        println!("{result}");
    }
}
