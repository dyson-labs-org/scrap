//! Transport-independent executor with a replaceable service handler.
use crate::{
    base64,
    config::{read_key, ExecutorConfig},
    now, require,
    store::Store,
    unbase64, ApiError, ApiResult, CAPABILITY, MAX_INPUT,
};
use axum::{
    extract::{rejection::JsonRejection, State},
    http::StatusCode,
    routing::post,
    Json, Router,
};
use ciborium::value::Value;
use rusqlite::{params, OptionalExtension, TransactionBehavior};
use scrap_core::{
    compute_binding_hash, compute_proof_hash, decode_capability_token, decode_execution_proof,
    decode_task_request, encode, encode_execution_proof, encode_task_request, sha256,
    verify_signature, BoundTaskRequest, CapabilityToken, ExecutionProof, KeySigner, Signer,
    TokenValidator,
};
use serde::{Deserialize, Serialize};
use std::{collections::HashSet, sync::Arc};

/// Application transport envelope. The embedded request is SCRAP CDDL CBOR.
/// The additional signature binds operation and input as well as payment fields.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Task {
    pub request: String,
    pub capability: String,
    pub input: String,
    pub signature: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Completed {
    pub task_jti: String,
    pub status: String,
    pub output: String,
    pub proof: String,
}

/// Implement one service operation. Validation must have no external side effects.
/// Execution receives a stable task ID for idempotency at the hardware boundary.
pub trait Handler: Send + Sync {
    fn capability(&self) -> &str;
    fn validate(&self, input: &[u8]) -> ApiResult<()>;
    fn execute(&self, task_id: &str, input: &[u8]) -> ApiResult<Vec<u8>>;
}

pub struct ShaDigest;
impl Handler for ShaDigest {
    fn capability(&self) -> &str {
        CAPABILITY
    }
    fn validate(&self, input: &[u8]) -> ApiResult<()> {
        require(input.len() <= MAX_INPUT, "input_too_large")
    }
    fn execute(&self, _: &str, input: &[u8]) -> ApiResult<Vec<u8>> {
        Ok(sha256(input).to_vec())
    }
}

pub(crate) fn task_message(request: &[u8], capability: &str, input: &[u8]) -> ApiResult<Vec<u8>> {
    Ok(encode(&(
        "SCRAP-reference/task/v1",
        request,
        capability,
        input,
    ))?)
}

/// Create a zero-price task. Zero payment fields are the documented free-service
/// convention of this example and must never be interpreted as payment evidence.
pub fn make_task(
    token: &[u8],
    input: &[u8],
    capability: &str,
    signer: &dyn Signer,
) -> ApiResult<Task> {
    require(input.len() <= MAX_INPUT, "input_too_large")?;
    let decoded = decode_capability_token(token)?;
    let request = BoundTaskRequest {
        capability_token: token.to_vec(),
        payment_hash: vec![0; 32],
        payment_amount_msat: 0,
        htlc_timeout_blocks: 0,
        binding_sig: signer.sign_digest(&compute_binding_hash(&decoded.payload.jti, &[0; 32]))?,
    };
    let request = encode_task_request(&request)?;
    let message = task_message(&request, capability, input)?;
    Ok(Task {
        request: base64(&request),
        capability: capability.into(),
        input: base64(input),
        signature: base64(&signer.sign_digest(&sha256(&message))?),
    })
}

// Examine signed fields before typed decoding, which otherwise ignores unknown
// constraints. Unknown restrictions must never silently widen authorization.
fn cbor_value(bytes: &[u8]) -> ApiResult<Value> {
    let mut remaining = bytes;
    let value = ciborium::de::from_reader(&mut remaining)
        .map_err(|_| ApiError(StatusCode::BAD_REQUEST, "invalid_cbor"))?;
    require(remaining.is_empty(), "trailing_cbor")?;
    Ok(value)
}

fn fields<'a>(value: &'a Value, allowed: &[&str]) -> ApiResult<Vec<(&'a str, &'a Value)>> {
    let map = value
        .as_map()
        .ok_or(ApiError(StatusCode::BAD_REQUEST, "expected_cbor_map"))?;
    let mut seen = HashSet::new();
    let mut result = Vec::new();
    for (key, value) in map {
        let key = key
            .as_text()
            .ok_or(ApiError(StatusCode::BAD_REQUEST, "invalid_cbor_key"))?;
        require(
            allowed.contains(&key) && seen.insert(key),
            "unsupported_or_duplicate_field",
        )?;
        result.push((key, value));
    }
    Ok(result)
}

pub(crate) fn strict_token(bytes: &[u8]) -> ApiResult<CapabilityToken> {
    let wire = cbor_value(bytes)?;
    for (_, value) in fields(&wire, &["protected", "signature"])? {
        require(value.as_bytes().is_some(), "expected_cbor_byte_string")?;
    }
    let token = decode_capability_token(bytes)?;
    let content = cbor_value(&token.protected)?;
    for (key, value) in fields(&content, &["header", "payload"])? {
        if key == "header" {
            fields(value, &["alg", "typ", "enc", "chn"])?;
        }
        if key == "payload" {
            for (name, value) in fields(
                value,
                &[
                    "iss", "sub", "aud", "iat", "exp", "jti", "cap", "cns", "prf", "cmd_pub",
                ],
            )? {
                if name == "cns" {
                    for (_, window) in fields(value, &["time_window"])? {
                        fields(window, &["start", "end"])?;
                    }
                }
            }
        }
    }
    Ok(token)
}

pub struct Executor {
    config: ExecutorConfig,
    issuer_key: Vec<u8>,
    signer: KeySigner,
    pub store: Store,
    handler: Arc<dyn Handler>,
    workers: Arc<tokio::sync::Semaphore>,
}

impl Executor {
    pub fn open(config: ExecutorConfig, handler: Arc<dyn Handler>) -> anyhow::Result<Self> {
        let key = read_key(&config.signing_key_file)?;
        let issuer_key = hex::decode(&config.operator_pubkey)?;
        anyhow::ensure!(
            issuer_key.len() == 33,
            "operator public key must be compressed secp256k1"
        );
        Ok(Self {
            store: Store::open(&config.database)?,
            signer: KeySigner::from_slice(&key)?,
            config,
            issuer_key,
            handler,
            workers: Arc::new(tokio::sync::Semaphore::new(4)),
        })
    }

    pub fn execute(&self, task: Task) -> ApiResult<Completed> {
        let request_bytes = unbase64(&task.request, 16 * 1024)?;
        fields(
            &cbor_value(&request_bytes)?,
            &[
                "capability_token",
                "payment_hash",
                "payment_amount_msat",
                "htlc_timeout_blocks",
                "binding_sig",
            ],
        )?;
        let request = decode_task_request(&request_bytes)?;
        let token = strict_token(&request.capability_token)?;
        let current = now();
        TokenValidator::new(&token)
            .with_issuer_key(&self.issuer_key)
            .at_time(current)
            .validate()?;
        require(current < token.payload.exp, "token_expired")?;
        require(
            token.header.typ == "SAT-CAP"
                && token.header.chn.unwrap_or(0) == 0
                && token.payload.prf.is_none(),
            "delegation_unsupported",
        )?;
        require(
            token.header.enc.as_deref().is_none_or(|enc| enc == "CBOR"),
            "unsupported_encoding",
        )?;
        require(
            token.payload.iss == self.config.operator_id
                && token.payload.aud == self.config.audience,
            "wrong_issuer_or_audience",
        )?;
        require(
            !token.payload.sub.is_empty()
                && !token.payload.jti.is_empty()
                && token.payload.jti.len() <= 64,
            "invalid_identity",
        )?;
        require(
            task.capability == self.handler.capability()
                && token.payload.cap == [task.capability.clone()],
            "capability_denied",
        )?;
        if let Some(window) = token
            .payload
            .cns
            .as_ref()
            .and_then(|c| c.time_window.as_ref())
        {
            require(
                current >= window.start && current < window.end && window.end <= token.payload.exp,
                "outside_time_window",
            )?;
        }
        require(
            request.payment_hash == [0; 32]
                && request.payment_amount_msat == 0
                && request.htlc_timeout_blocks == 0,
            "paid_task_unsupported",
        )?;
        let commander = token
            .payload
            .cmd_pub
            .as_ref()
            .ok_or(ApiError(StatusCode::BAD_REQUEST, "missing_command_key"))?;
        require(commander.len() == 33, "invalid_command_key")?;
        let binding = [
            token.payload.jti.as_bytes(),
            request.payment_hash.as_slice(),
        ]
        .concat();
        require(
            verify_signature(commander, &binding, &request.binding_sig)?,
            "invalid_binding_signature",
        )?;
        let input = unbase64(&task.input, MAX_INPUT)?;
        let message = task_message(&request_bytes, &task.capability, &input)?;
        require(
            verify_signature(commander, &message, &unbase64(&task.signature, 80)?)?,
            "invalid_task_signature",
        )?;
        self.handler.validate(&input)?;
        let fingerprint = hex::encode(sha256(&message));
        let id = &token.payload.jti;
        {
            let mut conn = self.store.connection()?;
            let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
            let previous: Option<(String, String, Option<String>)> = tx
                .query_row(
                    "SELECT fingerprint,state,result FROM tasks WHERE id=?1",
                    [id],
                    |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
                )
                .optional()?;
            if let Some((digest, state, result)) = previous {
                if digest != fingerprint {
                    return Err(ApiError(StatusCode::CONFLICT, "task_replay_conflict"));
                }
                if let Some(result) = result {
                    return Ok(serde_json::from_str(&result)?);
                }
                let code = if state == "FAILED" {
                    "task_failed"
                } else {
                    "execution_in_progress_or_interrupted"
                };
                return Err(ApiError(StatusCode::CONFLICT, code));
            }
            tx.execute(
                "INSERT INTO tasks(id,fingerprint,state) VALUES(?1,?2,'IN_PROGRESS')",
                params![id, fingerprint],
            )?;
            tx.commit()?;
        }
        // Persist the claim before crossing the device boundary. A crash leaves
        // IN_PROGRESS and requires reconciliation; it never automatically reruns.
        let deadline = token
            .payload
            .cns
            .as_ref()
            .and_then(|c| c.time_window.as_ref())
            .map_or(token.payload.exp, |window| window.end);
        if now() >= deadline {
            self.store
                .connection()?
                .execute("UPDATE tasks SET state='FAILED' WHERE id=?1", [id])?;
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                "authorization_expired_before_execution",
            ));
        }
        let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            self.handler.execute(id, &input)
        }))
        .unwrap_or(Err(ApiError(
            StatusCode::INTERNAL_SERVER_ERROR,
            "handler_failed",
        )));
        let output = match outcome {
            Ok(output) if output.len() <= MAX_INPUT => output,
            _ => {
                self.store
                    .connection()?
                    .execute("UPDATE tasks SET state='FAILED' WHERE id=?1", [id])?;
                return Err(ApiError(StatusCode::BAD_GATEWAY, "handler_failed"));
            }
        };
        let output_hash = sha256(&output);
        let execution_timestamp = now();
        let proof = ExecutionProof {
            task_jti: id.clone(),
            payment_hash: request.payment_hash,
            output_hash: output_hash.to_vec(),
            execution_timestamp,
            output_metadata: None,
            executor_sig: self.signer.sign_digest(&compute_proof_hash(
                id,
                &[0; 32],
                &output_hash,
                execution_timestamp,
            ))?,
        };
        let completed = Completed {
            task_jti: id.clone(),
            status: "COMPLETED".into(),
            output: base64(&output),
            proof: base64(&encode_execution_proof(&proof)?),
        };
        self.store.connection()?.execute(
            "UPDATE tasks SET state='DONE',result=?2 WHERE id=?1",
            params![id, serde_json::to_string(&completed)?],
        )?;
        Ok(completed)
    }
}

/// Verify both the executor's receipt and its association with the submitted task.
pub fn verify_result(
    task: &Task,
    completed: &Completed,
    executor_key: &[u8],
) -> ApiResult<Vec<u8>> {
    let request = decode_task_request(&unbase64(&task.request, 16 * 1024)?)?;
    let token = decode_capability_token(&request.capability_token)?;
    let proof = decode_execution_proof(&unbase64(&completed.proof, 16 * 1024)?)?;
    let output = unbase64(&completed.output, MAX_INPUT)?;
    require(
        completed.status == "COMPLETED"
            && completed.task_jti == token.payload.jti
            && proof.task_jti == token.payload.jti,
        "wrong_receipt_task",
    )?;
    require(
        proof.payment_hash == request.payment_hash && proof.output_hash == sha256(&output),
        "wrong_receipt_output_or_payment",
    )?;
    require(
        proof.execution_timestamp >= token.payload.iat && proof.execution_timestamp <= now() + 60,
        "invalid_receipt_time",
    )?;
    let preimage = [
        proof.task_jti.as_bytes(),
        proof.payment_hash.as_slice(),
        proof.output_hash.as_slice(),
        &proof.execution_timestamp.to_be_bytes(),
    ]
    .concat();
    require(
        verify_signature(executor_key, &preimage, &proof.executor_sig)?,
        "invalid_receipt_signature",
    )?;
    Ok(output)
}

pub fn router(executor: Arc<Executor>) -> Router {
    Router::new()
        .route("/tasks", post(execute))
        .with_state(executor)
}
async fn execute(
    State(executor): State<Arc<Executor>>,
    body: Result<Json<Task>, JsonRejection>,
) -> ApiResult<Json<Completed>> {
    let Json(task) = body.map_err(|_| ApiError(StatusCode::BAD_REQUEST, "invalid_request"))?;
    let permit = executor
        .workers
        .clone()
        .try_acquire_owned()
        .map_err(|_| ApiError(StatusCode::TOO_MANY_REQUESTS, "executor_busy"))?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        executor.execute(task)
    })
    .await
    .map_err(|_| ApiError(StatusCode::INTERNAL_SERVER_ERROR, "executor_unavailable"))?
    .map(Json)
}
