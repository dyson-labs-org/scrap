use axum::{
    body::Body,
    http::{Request, StatusCode},
    Router,
};
use http_body_util::BodyExt;
use scrap_core::{
    derive_public_key, encode_capability_token, sha256, CapabilityTokenBuilder, Constraints,
    KeySigner,
};
use scrap_reference::{
    base64,
    config::{self, read_config, read_key, ClientConfig, ExecutorConfig, OperatorConfig},
    executor::{self, make_task, verify_result, Executor, Handler, ShaDigest, Task},
    now,
    operator::{self, Operator, TokenConstraints, TokenRequest},
    timestamp, transport, unbase64, ApiResult, CAPABILITY,
};
use serde_json::{json, Value};
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc,
};
use tempfile::TempDir;
use tower::ServiceExt;

struct Fixture {
    _dir: TempDir,
    operator: OperatorConfig,
    executor: ExecutorConfig,
    client: ClientConfig,
}
impl Fixture {
    fn new() -> Self {
        let dir = tempfile::tempdir().unwrap();
        let identities = dir.path().join("identities");
        config::init(&identities).unwrap();
        Self {
            operator: read_config(&identities.join("operator.json")).unwrap(),
            executor: read_config(&identities.join("executor.json")).unwrap(),
            client: read_config(&identities.join("client.json")).unwrap(),
            _dir: dir,
        }
    }
    fn request(&self) -> TokenRequest {
        TokenRequest {
            subject: self.client.subject.clone(),
            subject_pubkey: self.operator.subject_pubkey.clone(),
            audience: self.client.audience.clone(),
            capabilities: vec![CAPABILITY.into()],
            constraints: TokenConstraints {
                valid_from: None,
                valid_until: timestamp(now() + 600),
                max_tasks: Some(1),
            },
            payment: None,
            delegation: None,
        }
    }
    fn task(&self) -> Task {
        let op = Operator::open(self.operator.clone()).unwrap();
        let response = op
            .issue(self.request(), Some("first-order".into()))
            .unwrap();
        let token = unbase64(response["token"].as_str().unwrap(), 16384).unwrap();
        self.task_for_token(&token)
    }
    fn task_for_token(&self, token: &[u8]) -> Task {
        let signer =
            KeySigner::from_slice(&read_key(&self.client.signing_key_file).unwrap()).unwrap();
        make_task(token, b"customer input", CAPABILITY, &signer).unwrap()
    }
    fn signed_token(
        &self,
        audience: &str,
        expires: u64,
        caps: Vec<String>,
        constraints: Option<Constraints>,
    ) -> Vec<u8> {
        let mut builder = CapabilityTokenBuilder::new(
            self.operator.operator_id.clone(),
            self.client.subject.clone(),
            audience.into(),
            scrap_reference::random_id(),
            caps,
        )
        .issued_at(now().saturating_sub(20))
        .expires_at(expires)
        .command_key(hex::decode(&self.operator.subject_pubkey).unwrap());
        if let Some(constraints) = constraints {
            builder = builder.with_constraints(constraints);
        }
        encode_capability_token(
            &builder
                .sign(&read_key(&self.operator.signing_key_file).unwrap())
                .unwrap(),
        )
        .unwrap()
    }
}

async fn call(
    router: &Router,
    method: &str,
    path: &str,
    bearer: Option<&str>,
    body: Option<Value>,
) -> (StatusCode, Value) {
    let mut builder = Request::builder().method(method).uri(path);
    if let Some(bearer) = bearer {
        builder = builder.header("authorization", format!("Bearer {bearer}"));
    }
    let body = match body {
        Some(value) => {
            builder = builder.header("content-type", "application/json");
            Body::from(value.to_string())
        }
        None => Body::empty(),
    };
    let response = router
        .clone()
        .oneshot(builder.body(body).unwrap())
        .await
        .unwrap();
    assert_eq!(response.headers()["cache-control"], "no-store");
    let status = response.status();
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    (
        status,
        serde_json::from_slice(&bytes).unwrap_or_else(|_| json!({"non_json":true})),
    )
}

async fn login(router: &Router, f: &Fixture) -> String {
    let secret = config::read_secret(&f.operator.client_secret_file).unwrap();
    let body = format!(
        "grant_type=client_credentials&client_id={}&client_secret={}",
        f.operator.client_id,
        secret.as_str()
    );
    let response = router
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/oauth/token")
                .header("content-type", "application/x-www-form-urlencoded")
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice::<Value>(&bytes).unwrap()["access_token"]
        .as_str()
        .unwrap()
        .into()
}

#[tokio::test]
async fn required_operator_routes_and_executor_http_roundtrip() {
    let f = Fixture::new();
    let op = Arc::new(Operator::open(f.operator.clone()).unwrap());
    let router = transport::bounded(operator::router(op));
    assert_eq!(
        call(&router, "GET", "/", None, None).await.0,
        StatusCode::OK
    );
    let (_, classes) = call(&router, "GET", "/conformance", None, None).await;
    assert_eq!(classes["conformsTo"].as_array().unwrap().len(), 3);
    assert_eq!(
        call(&router, "GET", "/operator", None, None).await.0,
        StatusCode::UNAUTHORIZED
    );
    let bearer = login(&router, &f).await;
    for path in ["/operator", "/satellites", "/satellites/99999", "/tokens"] {
        assert_eq!(
            call(&router, "GET", path, Some(&bearer), None).await.0,
            StatusCode::OK
        );
    }
    let (status, issued) = call(
        &router,
        "POST",
        "/tokens",
        Some(&bearer),
        Some(serde_json::to_value(f.request()).unwrap()),
    )
    .await;
    assert_eq!(status, StatusCode::CREATED);
    let id = issued["token_id"].as_str().unwrap();
    let (_, record) = call(
        &router,
        "GET",
        &format!("/tokens/{id}"),
        Some(&bearer),
        None,
    )
    .await;
    assert_eq!(record["status"], "active");
    assert_eq!(record["subject"], f.client.subject);
    assert_eq!(record["audience"], f.client.audience);
    assert_eq!(record["capabilities"], json!([CAPABILITY]));
    assert!(record.get("token").is_none());
    let (_, empty) = call(
        &router,
        "GET",
        "/tokens?audience=OTHER",
        Some(&bearer),
        None,
    )
    .await;
    assert_eq!(empty["total"], 0);
    let (_, listed) = call(
        &router,
        "GET",
        &format!("/tokens?audience={}", f.client.audience),
        Some(&bearer),
        None,
    )
    .await;
    assert_eq!(listed["total"], 1);
    let task = f.task_for_token(&unbase64(issued["token"].as_str().unwrap(), 16384).unwrap());
    let router = transport::bounded(executor::router(Arc::new(
        Executor::open(f.executor.clone(), Arc::new(ShaDigest)).unwrap(),
    )));
    let (status, result) = call(
        &router,
        "POST",
        "/tasks",
        None,
        Some(serde_json::to_value(&task).unwrap()),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let result = serde_json::from_value(result).unwrap();
    let output = verify_result(
        &task,
        &result,
        &hex::decode(&f.client.executor_pubkey).unwrap(),
    )
    .unwrap();
    assert_eq!(output, sha256(b"customer input"));
}

#[test]
fn token_issuance_is_durable_and_idempotent() {
    let f = Fixture::new();
    let request = f.request();
    let op = Operator::open(f.operator.clone()).unwrap();
    let first = op.issue(request.clone(), Some("retry".into())).unwrap();
    drop(op);
    let op = Operator::open(f.operator.clone()).unwrap();
    assert_eq!(
        first,
        op.issue(request.clone(), Some("retry".into())).unwrap()
    );
    let mut changed = request;
    changed.constraints.valid_until = timestamp(now() + 400);
    assert_eq!(
        op.issue(changed, Some("retry".into())).unwrap_err().1,
        "idempotency_conflict"
    );
}

#[test]
fn approval_is_bound_to_registered_customer_and_exact_request() {
    let mut f = Fixture::new();
    f.operator.require_approval_record = true;
    let op = Operator::open(f.operator.clone()).unwrap();
    let request = f.request();
    assert_eq!(
        op.issue(request.clone(), Some("review".into()))
            .unwrap_err()
            .1,
        "operator_review_required"
    );
    op.approve(&request, "review").unwrap();
    op.issue(request.clone(), Some("review".into())).unwrap();
    assert_eq!(
        op.issue(request.clone(), Some("another-issuance".into()))
            .unwrap_err()
            .1,
        "operator_review_required"
    );
    let mut changed = request.clone();
    changed.constraints.valid_until = timestamp(now() + 400);
    assert_eq!(
        op.issue(changed, Some("review".into())).unwrap_err().1,
        "operator_review_required"
    );
    let mut changed = request;
    changed.subject = "another customer".into();
    assert!(op.issue(changed, Some("review".into())).is_err());
}

struct Counting {
    calls: AtomicUsize,
    fail: bool,
}
impl Handler for Counting {
    fn capability(&self) -> &str {
        CAPABILITY
    }
    fn validate(&self, input: &[u8]) -> ApiResult<()> {
        ShaDigest.validate(input)
    }
    fn execute(&self, id: &str, input: &[u8]) -> ApiResult<Vec<u8>> {
        self.calls.fetch_add(1, Ordering::SeqCst);
        if self.fail {
            return Err(scrap_reference::ApiError(
                StatusCode::BAD_GATEWAY,
                "device_failed",
            ));
        }
        ShaDigest.execute(id, input)
    }
}

#[test]
fn retries_restart_and_concurrent_executors_run_once() {
    let f = Fixture::new();
    let task = f.task();
    let handler = Arc::new(Counting {
        calls: AtomicUsize::new(0),
        fail: false,
    });
    // Separate SQLite connections model two processes sharing the same journal.
    let first = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    let second = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    let a = task.clone();
    let b = task.clone();
    let (ra, rb) = std::thread::scope(|s| {
        let a = s.spawn(|| first.execute(a));
        let b = s.spawn(|| second.execute(b));
        (a.join().unwrap(), b.join().unwrap())
    });
    assert!(ra.is_ok() || rb.is_ok());
    assert_eq!(handler.calls.load(Ordering::SeqCst), 1);
    drop(first);
    drop(second);
    let restarted = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    let result = restarted.execute(task.clone()).unwrap();
    assert_eq!(result.output, ra.or(rb).unwrap().output);
    assert_eq!(handler.calls.load(Ordering::SeqCst), 1);
    let token = scrap_core::decode_task_request(&unbase64(&task.request, 16384).unwrap())
        .unwrap()
        .capability_token;
    let signer = KeySigner::from_slice(&read_key(&f.client.signing_key_file).unwrap()).unwrap();
    let changed = make_task(&token, b"different input", CAPABILITY, &signer).unwrap();
    assert_eq!(
        restarted.execute(changed).unwrap_err().1,
        "task_replay_conflict"
    );
}

#[test]
fn failed_handler_is_never_reexecuted() {
    let f = Fixture::new();
    let task = f.task();
    let handler = Arc::new(Counting {
        calls: AtomicUsize::new(0),
        fail: true,
    });
    let executor = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    assert_eq!(
        executor.execute(task.clone()).unwrap_err().1,
        "handler_failed"
    );
    assert_eq!(executor.execute(task).unwrap_err().1, "task_failed");
    assert_eq!(handler.calls.load(Ordering::SeqCst), 1);
}

#[test]
fn rejects_expired_wrong_target_wrong_capability_and_unenforced_constraints() {
    let f = Fixture::new();
    let handler = Arc::new(Counting {
        calls: AtomicUsize::new(0),
        fail: false,
    });
    let executor = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    let tokens = [
        f.signed_token(&f.client.audience, now(), vec![CAPABILITY.into()], None),
        f.signed_token("OTHER-TARGET", now() + 100, vec![CAPABILITY.into()], None),
        f.signed_token(
            &f.client.audience,
            now() + 100,
            vec!["cmd:imaging:msi".into()],
            None,
        ),
        f.signed_token(
            &f.client.audience,
            now() + 100,
            vec![CAPABILITY.into()],
            Some(Constraints {
                max_area_km2: Some(1),
                ..Default::default()
            }),
        ),
    ];
    for token in tokens {
        assert!(executor.execute(f.task_for_token(&token)).is_err());
    }
    assert_eq!(handler.calls.load(Ordering::SeqCst), 0);
}

#[test]
fn rejects_tampered_input_stolen_token_and_corrupt_receipt() {
    let f = Fixture::new();
    let executor = Executor::open(f.executor.clone(), Arc::new(ShaDigest)).unwrap();
    let task = f.task();
    let mut changed = task.clone();
    changed.input = base64(b"tampered");
    assert_eq!(
        executor.execute(changed).unwrap_err().1,
        "invalid_task_signature"
    );
    let token = scrap_core::decode_task_request(&unbase64(&task.request, 16384).unwrap())
        .unwrap()
        .capability_token;
    let thief = KeySigner::from_slice(&[3; 32]).unwrap();
    assert!(executor
        .execute(make_task(&token, b"customer input", CAPABILITY, &thief).unwrap())
        .is_err());
    let mut result = executor.execute(task.clone()).unwrap();
    result.output = base64(b"forged");
    assert!(verify_result(
        &task,
        &result,
        &hex::decode(&f.client.executor_pubkey).unwrap()
    )
    .is_err());
    assert!(verify_result(&task, &result, &derive_public_key(&[3; 32]).unwrap()).is_err());
}

#[tokio::test]
async fn rejects_unknown_fields_oversize_requests_and_expired_access() {
    let f = Fixture::new();
    let op = Arc::new(Operator::open(f.operator.clone()).unwrap());
    let router = transport::bounded(operator::router(op.clone()));
    let bearer = login(&router, &f).await;
    let mut request = serde_json::to_value(f.request()).unwrap();
    request["constraints"]["ignored_limit"] = json!(1);
    assert_eq!(
        call(&router, "POST", "/tokens", Some(&bearer), Some(request))
            .await
            .0,
        StatusCode::BAD_REQUEST
    );
    let huge = json!({"subject":"x".repeat(scrap_reference::MAX_BODY)});
    assert!(!call(&router, "POST", "/tokens", Some(&bearer), Some(huge))
        .await
        .0
        .is_success());
    op.store
        .connection()
        .unwrap()
        .execute("UPDATE access_tokens SET expires=0", [])
        .unwrap();
    assert_eq!(
        call(&router, "GET", "/operator", Some(&bearer), None)
            .await
            .0,
        StatusCode::UNAUTHORIZED
    );
}

#[test]
fn concurrent_operator_connections_issue_one_token() {
    let f = Fixture::new();
    let request = f.request();
    let first = Operator::open(f.operator.clone()).unwrap();
    let second = Operator::open(f.operator.clone()).unwrap();
    let barrier = std::sync::Barrier::new(2);
    let (a, b) = std::thread::scope(|s| {
        let a = s.spawn(|| {
            barrier.wait();
            first.issue(request.clone(), Some("concurrent".into()))
        });
        let b = s.spawn(|| {
            barrier.wait();
            second.issue(request.clone(), Some("concurrent".into()))
        });
        (a.join().unwrap().unwrap(), b.join().unwrap().unwrap())
    });
    assert_eq!(a, b);
    assert_eq!(
        first
            .store
            .connection()
            .unwrap()
            .query_row("SELECT COUNT(*) FROM tokens", [], |r| r.get::<_, u64>(0))
            .unwrap(),
        1
    );
}

#[test]
fn restart_keeps_an_interrupted_claim_closed() {
    let f = Fixture::new();
    let task = f.task();
    let bytes = unbase64(&task.request, 16384).unwrap();
    let request = scrap_core::decode_task_request(&bytes).unwrap();
    let token = scrap_core::decode_capability_token(&request.capability_token).unwrap();
    let input = unbase64(&task.input, scrap_reference::MAX_INPUT).unwrap();
    let message = scrap_core::encode(&(
        "SCRAP-reference/task/v1",
        bytes.as_slice(),
        task.capability.as_str(),
        input.as_slice(),
    ))
    .unwrap();
    let handler = Arc::new(Counting {
        calls: AtomicUsize::new(0),
        fail: false,
    });
    let executor = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    executor
        .store
        .connection()
        .unwrap()
        .execute(
            "INSERT INTO tasks(id,fingerprint,state) VALUES(?1,?2,'IN_PROGRESS')",
            rusqlite::params![token.payload.jti, hex::encode(sha256(&message))],
        )
        .unwrap();
    drop(executor);
    let executor = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    assert_eq!(
        executor.execute(task).unwrap_err().1,
        "execution_in_progress_or_interrupted"
    );
    assert_eq!(handler.calls.load(Ordering::SeqCst), 0);
}

#[test]
fn external_signer_works_without_local_operator_private_key() {
    let f = Fixture::new();
    let key = read_key(&f.operator.signing_key_file).unwrap();
    let public = hex::encode(derive_public_key(&key).unwrap());
    let mut config = f.operator.clone();
    config.signing_key_file = f._dir.path().join("absent.key");
    let signer = Arc::new(KeySigner::from_slice(&key).unwrap());
    let op =
        Operator::with_signer(config, Arc::new(operator::StandingTerms), public, signer).unwrap();
    let response = op.issue(f.request(), None).unwrap();
    let task = f.task_for_token(&unbase64(response["token"].as_str().unwrap(), 16384).unwrap());
    Executor::open(f.executor.clone(), Arc::new(ShaDigest))
        .unwrap()
        .execute(task)
        .unwrap();
}

#[test]
fn rejects_future_window_delegation_and_trailing_cbor() {
    let f = Fixture::new();
    let executor = Executor::open(f.executor.clone(), Arc::new(ShaDigest)).unwrap();
    let token = f.signed_token(
        &f.client.audience,
        now() + 100,
        vec![CAPABILITY.into()],
        Some(Constraints {
            time_window: Some(scrap_core::TimeWindow {
                start: now() + 50,
                end: now() + 100,
            }),
            ..Default::default()
        }),
    );
    assert_eq!(
        executor.execute(f.task_for_token(&token)).unwrap_err().1,
        "outside_time_window"
    );
    let token = CapabilityTokenBuilder::new(
        f.operator.operator_id.clone(),
        f.client.subject.clone(),
        f.client.audience.clone(),
        "delegated".into(),
        vec![CAPABILITY.into()],
    )
    .valid_for(now(), 100)
    .delegated_from("parent".into())
    .chain_depth(1)
    .command_key(hex::decode(&f.client.subject_pubkey).unwrap())
    .sign(&read_key(&f.operator.signing_key_file).unwrap())
    .unwrap();
    assert_eq!(
        executor
            .execute(f.task_for_token(&encode_capability_token(&token).unwrap()))
            .unwrap_err()
            .1,
        "delegation_unsupported"
    );
    let mut task = f.task();
    let mut request = unbase64(&task.request, 16384).unwrap();
    request.push(0);
    task.request = base64(&request);
    assert_eq!(executor.execute(task).unwrap_err().1, "trailing_cbor");
}

#[test]
fn signed_unknown_constraint_and_duplicate_fields_fail_closed() {
    use ciborium::value::Value as Cbor;
    let f = Fixture::new();
    let wire = f.signed_token(
        &f.client.audience,
        now() + 100,
        vec![CAPABILITY.into()],
        None,
    );
    let mut token = scrap_core::decode_capability_token(&wire).unwrap();
    let mut protected: Cbor = scrap_core::decode(&token.protected).unwrap();
    let payload = protected
        .as_map_mut()
        .unwrap()
        .iter_mut()
        .find(|(k, _)| k.as_text() == Some("payload"))
        .unwrap();
    payload.1.as_map_mut().unwrap().push((
        Cbor::Text("cns".into()),
        Cbor::Map(vec![(
            Cbor::Text("unrecognized_safety_limit".into()),
            Cbor::Bool(true),
        )]),
    ));
    token.protected = scrap_core::encode(&protected).unwrap();
    token.signature = scrap_core::sign_message(
        &read_key(&f.operator.signing_key_file).unwrap(),
        &token.protected,
    )
    .unwrap();
    let wire = encode_capability_token(&token).unwrap();
    let executor = Executor::open(f.executor.clone(), Arc::new(ShaDigest)).unwrap();
    assert_eq!(
        executor.execute(f.task_for_token(&wire)).unwrap_err().1,
        "unsupported_or_duplicate_field"
    );
    let mut outer: Cbor = scrap_core::decode(&wire).unwrap();
    let entry = outer.as_map().unwrap()[0].clone();
    outer.as_map_mut().unwrap().push(entry);
    // make_task's typed decoder also rejects duplicates. Build the bound request
    // directly to exercise the executor's strict decoder on hostile wire bytes.
    let mut task = f.task();
    let mut request =
        scrap_core::decode_task_request(&unbase64(&task.request, 16384).unwrap()).unwrap();
    request.capability_token = scrap_core::encode(&outer).unwrap();
    task.request = base64(&scrap_core::encode_task_request(&request).unwrap());
    assert_eq!(
        executor.execute(task).unwrap_err().1,
        "unsupported_or_duplicate_field"
    );
}

#[test]
fn offline_verifier_checks_operator_and_customer_signatures_without_private_keys() {
    let f = Fixture::new();
    let task = f.task();
    let result = Executor::open(f.executor.clone(), Arc::new(ShaDigest))
        .unwrap()
        .execute(task.clone())
        .unwrap();
    let dir = f._dir.path().join("saved");
    std::fs::create_dir(&dir).unwrap();
    std::fs::write(dir.join("task.json"), serde_json::to_vec(&task).unwrap()).unwrap();
    std::fs::write(
        dir.join("receipt.json"),
        serde_json::to_vec(&result).unwrap(),
    )
    .unwrap();
    std::fs::write(dir.join("input.bin"), b"customer input").unwrap();
    std::fs::write(dir.join("output.bin"), sha256(b"customer input")).unwrap();
    let mut config = f.client.clone();
    config.signing_key_file = dir.join("missing.key");
    scrap_reference::client::verify(&config, &dir).unwrap();
    let mut forged = task.clone();
    forged.signature = base64(&[0; 71]);
    std::fs::write(dir.join("task.json"), serde_json::to_vec(&forged).unwrap()).unwrap();
    assert!(scrap_reference::client::verify(&config, &dir).is_err());
    std::fs::write(dir.join("task.json"), serde_json::to_vec(&task).unwrap()).unwrap();
    config.operator_pubkey = hex::encode(derive_public_key(&[3; 32]).unwrap());
    assert!(scrap_reference::client::verify(&config, &dir).is_err());
}

#[tokio::test]
async fn api_rate_limit_returns_retry_after() {
    let f = Fixture::new();
    let router = transport::bounded(operator::router(Arc::new(
        Operator::open(f.operator).unwrap(),
    )));
    for _ in 0..120 {
        assert_eq!(
            call(&router, "GET", "/", None, None).await.0,
            StatusCode::OK
        );
    }
    let response = router
        .oneshot(Request::builder().uri("/").body(Body::empty()).unwrap())
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(response.headers()["retry-after"], "60");
}

#[test]
fn authorization_is_rechecked_at_the_device_boundary() {
    struct SlowValidation {
        deadline: u64,
        validations: AtomicUsize,
        executions: AtomicUsize,
    }
    impl Handler for SlowValidation {
        fn capability(&self) -> &str {
            CAPABILITY
        }
        fn validate(&self, _: &[u8]) -> ApiResult<()> {
            self.validations.fetch_add(1, Ordering::SeqCst);
            while now() < self.deadline {
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
            Ok(())
        }
        fn execute(&self, _: &str, _: &[u8]) -> ApiResult<Vec<u8>> {
            self.executions.fetch_add(1, Ordering::SeqCst);
            Ok(vec![])
        }
    }
    let f = Fixture::new();
    let deadline = now() + 3;
    let handler = Arc::new(SlowValidation {
        deadline,
        validations: AtomicUsize::new(0),
        executions: AtomicUsize::new(0),
    });
    let token = f.signed_token(&f.client.audience, deadline, vec![CAPABILITY.into()], None);
    let executor = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    let error = executor.execute(f.task_for_token(&token)).unwrap_err();
    assert_eq!(handler.validations.load(Ordering::SeqCst), 1);
    assert_eq!(error.1, "authorization_expired_before_execution");
    assert_eq!(handler.executions.load(Ordering::SeqCst), 0);
}

#[test]
fn paid_requests_and_wrong_operator_signatures_never_reach_the_handler() {
    let f = Fixture::new();
    let handler = Arc::new(Counting {
        calls: AtomicUsize::new(0),
        fail: false,
    });
    let executor = Executor::open(f.executor.clone(), handler.clone()).unwrap();
    let mut task = f.task();
    let mut request =
        scrap_core::decode_task_request(&unbase64(&task.request, 16384).unwrap()).unwrap();
    request.payment_amount_msat = 1000;
    let request_bytes = scrap_core::encode_task_request(&request).unwrap();
    let input = unbase64(&task.input, scrap_reference::MAX_INPUT).unwrap();
    let message = scrap_core::encode(&(
        "SCRAP-reference/task/v1",
        request_bytes.as_slice(),
        task.capability.as_str(),
        input.as_slice(),
    ))
    .unwrap();
    task.request = base64(&request_bytes);
    task.signature = base64(
        &scrap_core::sign_message(&read_key(&f.client.signing_key_file).unwrap(), &message)
            .unwrap(),
    );
    assert_eq!(
        executor.execute(task).unwrap_err().1,
        "paid_task_unsupported"
    );
    let token = CapabilityTokenBuilder::new(
        f.operator.operator_id.clone(),
        f.client.subject.clone(),
        f.client.audience.clone(),
        "wrong-signer".into(),
        vec![CAPABILITY.into()],
    )
    .valid_for(now(), 100)
    .command_key(hex::decode(&f.client.subject_pubkey).unwrap())
    .sign(&[3; 32])
    .unwrap();
    assert!(executor
        .execute(f.task_for_token(&encode_capability_token(&token).unwrap()))
        .is_err());
    assert_eq!(handler.calls.load(Ordering::SeqCst), 0);
}

#[test]
fn private_artifact_publication_never_overwrites_existing_content() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("task.json");
    config::write_private(&path, b"original complete artifact").unwrap();
    assert!(config::write_private(&path, b"replacement").is_err());
    assert_eq!(std::fs::read(&path).unwrap(), b"original complete artifact");
    assert_eq!(std::fs::read_dir(dir.path()).unwrap().count(), 1);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            std::fs::metadata(path).unwrap().permissions().mode() & 0o077,
            0
        );
    }
}
