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
    assert!(record.get("token").is_none());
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
        op.issue(request.clone(), None).unwrap_err().1,
        "operator_review_required"
    );
    op.approve(&request).unwrap();
    op.issue(request.clone(), None).unwrap();
    let mut changed = request.clone();
    changed.constraints.valid_until = timestamp(now() + 400);
    assert_eq!(
        op.issue(changed, None).unwrap_err().1,
        "operator_review_required"
    );
    let mut changed = request;
    changed.subject = "another customer".into();
    assert!(op.issue(changed, None).is_err());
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
