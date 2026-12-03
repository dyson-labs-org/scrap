//! Required Operator API classes with a single configured satellite/customer.
use crate::{
    base64,
    config::{read_key, read_secret, OperatorConfig},
    now, parse_timestamp, random_id, require,
    store::Store,
    timestamp, ApiError, ApiResult, CAPABILITY,
};
use axum::{
    extract::{rejection::JsonRejection, Path, Query, State},
    http::{HeaderMap, StatusCode},
    routing::{get, post},
    Form, Json, Router,
};
use rusqlite::{params, OptionalExtension, TransactionBehavior};
use scrap_core::{
    derive_public_key, encode_capability_token, sha256, CapabilityTokenBuilder, Constraints,
    KeySigner, Signer, TimeWindow,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::Arc;
use subtle::ConstantTimeEq;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TokenConstraints {
    pub valid_until: String,
    #[serde(default)]
    pub valid_from: Option<String>,
    #[serde(default)]
    pub max_tasks: Option<u64>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TokenRequest {
    pub subject: String,
    pub subject_pubkey: String,
    pub audience: String,
    pub capabilities: Vec<String>,
    pub constraints: TokenConstraints,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub payment: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub delegation: Option<Value>,
}

/// Runs after customer, target, capability and validity checks, before issuance.
/// Integrate an existing operator workflow here. Returning an error issues no token.
pub trait AuthorizationPolicy: Send + Sync {
    fn authorize(&self, request: &TokenRequest, request_hash: &str, store: &Store)
        -> ApiResult<()>;
}

pub struct StandingTerms;
impl AuthorizationPolicy for StandingTerms {
    fn authorize(&self, _: &TokenRequest, _: &str, _: &Store) -> ApiResult<()> {
        Ok(())
    }
}

pub struct ApprovalRecord;
impl AuthorizationPolicy for ApprovalRecord {
    fn authorize(&self, _: &TokenRequest, request_hash: &str, store: &Store) -> ApiResult<()> {
        let approved: bool = store.connection()?.query_row(
            "SELECT EXISTS(SELECT 1 FROM approvals WHERE request_hash=?1)",
            [request_hash],
            |row| row.get(0),
        )?;
        if approved {
            Ok(())
        } else {
            Err(ApiError(StatusCode::CONFLICT, "operator_review_required"))
        }
    }
}

pub struct Operator {
    pub config: OperatorConfig,
    pub public_key: String,
    signer: Arc<dyn Signer + Send + Sync>,
    secret_digest: [u8; 32],
    pub store: Store,
    policy: Arc<dyn AuthorizationPolicy>,
}

impl Operator {
    pub fn open(config: OperatorConfig) -> anyhow::Result<Self> {
        let policy: Arc<dyn AuthorizationPolicy> = if config.require_approval_record {
            Arc::new(ApprovalRecord)
        } else {
            Arc::new(StandingTerms)
        };
        Self::with_policy(config, policy)
    }

    pub fn with_policy(
        config: OperatorConfig,
        policy: Arc<dyn AuthorizationPolicy>,
    ) -> anyhow::Result<Self> {
        let key = read_key(&config.signing_key_file)?;
        let public_key = hex::encode(derive_public_key(&key)?);
        Self::with_signer(
            config,
            policy,
            public_key,
            Arc::new(KeySigner::from_slice(&key)?),
        )
    }

    /// Supply an HSM-backed `scrap_core::Signer` and its provisioned public key.
    /// This constructor never opens `signing_key_file`.
    pub fn with_signer(
        config: OperatorConfig,
        policy: Arc<dyn AuthorizationPolicy>,
        public_key: String,
        signer: Arc<dyn Signer + Send + Sync>,
    ) -> anyhow::Result<Self> {
        // Verify configuration and signer correspondence before serving requests.
        let challenge = b"SCRAP reference operator signer startup check";
        let signature = signer.sign_digest(&sha256(challenge))?;
        anyhow::ensure!(
            scrap_core::verify_signature(&hex::decode(&public_key)?, challenge, &signature)?,
            "signer and public key differ"
        );
        let secret = read_secret(&config.client_secret_file)?;
        anyhow::ensure!(
            secret.len() >= 32,
            "client secret must contain at least 32 characters"
        );
        let store = Store::open(&config.database)?;
        Ok(Self {
            public_key,
            signer,
            secret_digest: sha256(secret.as_bytes()),
            config,
            store,
            policy,
        })
    }

    fn authenticate(&self, headers: &HeaderMap) -> ApiResult<()> {
        let bearer = headers
            .get("authorization")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.strip_prefix("Bearer "))
            .filter(|v| v.len() == 64)
            .ok_or(ApiError(StatusCode::UNAUTHORIZED, "invalid_token"))?;
        let valid: bool = self.store.connection()?.query_row(
            "SELECT EXISTS(SELECT 1 FROM access_tokens WHERE digest=?1 AND client=?2 AND expires>?3)",
            params![hex::encode(sha256(bearer.as_bytes())), self.config.client_id, now()], |row| row.get(0))?;
        if valid {
            Ok(())
        } else {
            Err(ApiError(StatusCode::UNAUTHORIZED, "invalid_token"))
        }
    }

    pub fn request_hash(&self, request: &TokenRequest, idem: Option<&str>) -> ApiResult<String> {
        Ok(hex::encode(sha256(&serde_json::to_vec(&(
            self.config.client_id.as_str(),
            request,
            idem,
        ))?)))
    }

    pub fn validate_request(&self, request: &TokenRequest, current: u64) -> ApiResult<(u64, u64)> {
        if request.subject != self.config.subject
            || request.subject_pubkey != self.config.subject_pubkey
        {
            return Err(ApiError(
                StatusCode::FORBIDDEN,
                "subject_not_registered_to_client",
            ));
        }
        if request.audience != self.config.audience {
            return Err(ApiError(StatusCode::NOT_FOUND, "satellite_not_found"));
        }
        require(request.capabilities == [CAPABILITY], "invalid_capability")?;
        require(
            request.payment.is_none() && request.delegation.is_none(),
            "unsupported_payment_or_delegation",
        )?;
        require(
            request.constraints.max_tasks.unwrap_or(1) == 1,
            "single_use_required",
        )?;
        let start = request
            .constraints
            .valid_from
            .as_deref()
            .map(parse_timestamp)
            .transpose()?
            .unwrap_or(current);
        let end = parse_timestamp(&request.constraints.valid_until)?;
        require(
            end > current && end > start && end <= current + 3600 && start <= current + 3600,
            "invalid_validity_window",
        )?;
        Ok((start, end))
    }

    /// Idempotency is scoped to the registered client and the full request.
    pub fn issue(&self, request: TokenRequest, idem: Option<String>) -> ApiResult<Value> {
        if let Some(ref key) = idem {
            require(
                !key.is_empty() && key.len() <= 128,
                "invalid_idempotency_key",
            )?;
        }
        if self.config.require_approval_record {
            require(idem.is_some(), "approval_requires_idempotency_key")?;
        }
        let current = now();
        self.validate_request(&request, current)?;
        let request_hash = self.request_hash(&request, idem.as_deref())?;
        self.policy
            .authorize(&request, &request_hash, &self.store)?;
        let mut conn = self.store.connection()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        // Policy evaluation and acquisition of the journal can take time.
        let current = now();
        let (start, end) = self.validate_request(&request, current)?;
        if let Some(ref key) = idem {
            let previous: Option<(String, String)> = tx
                .query_row(
                    "SELECT request_hash,response FROM tokens WHERE client=?1 AND idem=?2",
                    params![self.config.client_id, key],
                    |row| Ok((row.get(0)?, row.get(1)?)),
                )
                .optional()?;
            if let Some((digest, response)) = previous {
                if digest != request_hash {
                    return Err(ApiError(StatusCode::CONFLICT, "idempotency_conflict"));
                }
                return Ok(serde_json::from_str(&response)?);
            }
        }
        let id = random_id();
        let token =
            CapabilityTokenBuilder::new(
                self.config.operator_id.clone(),
                request.subject,
                request.audience,
                id.clone(),
                request.capabilities,
            )
            .issued_at(current)
            .expires_at(end)
            .command_key(hex::decode(&self.config.subject_pubkey).map_err(|_| {
                ApiError(StatusCode::INTERNAL_SERVER_ERROR, "invalid_configuration")
            })?)
            .with_constraints(Constraints {
                time_window: Some(TimeWindow { start, end }),
                ..Default::default()
            })
            .sign_with(self.signer.as_ref())?;
        require(now() < end, "authorization_expired_during_issuance")?;
        let response = json!({"token_id": id, "token": base64(&encode_capability_token(&token)?),
            "token_format": "CBOR+ECDSA", "token_decoded": {"header": token.header, "payload": token.payload},
            "status": "active", "created_at": timestamp(current), "expires_at": timestamp(end),
            "links": [{"rel": "self", "href": format!("/tokens/{id}")}]});
        tx.execute("INSERT INTO tokens(id,client,request_hash,idem,expires,response) VALUES(?1,?2,?3,?4,?5,?6)",
            params![id, self.config.client_id, request_hash, idem, end, serde_json::to_string(&response)?])?;
        tx.commit()?;
        Ok(response)
    }

    pub fn approve(&self, request: &TokenRequest, idem: &str) -> ApiResult<String> {
        require(
            !idem.is_empty() && idem.len() <= 128,
            "invalid_idempotency_key",
        )?;
        self.validate_request(request, now())?;
        let digest = self.request_hash(request, Some(idem))?;
        self.store.connection()?.execute(
            "INSERT OR IGNORE INTO approvals(request_hash) VALUES(?1)",
            [&digest],
        )?;
        Ok(digest)
    }
}

pub fn router(operator: Arc<Operator>) -> Router {
    Router::new()
        .route("/", get(landing))
        .route("/conformance", get(conformance))
        .route("/oauth/token", post(oauth))
        .route("/operator", get(metadata))
        .route("/satellites", get(satellites))
        .route("/satellites/{norad_id}", get(satellite))
        .route("/tokens", post(issue).get(tokens))
        .route("/tokens/{token_id}", get(token_status))
        .with_state(operator)
}

async fn landing() -> Json<Value> {
    Json(
        json!({"title": "SCRAP reference operator", "version": "1.0.0", "scrap_version": "1.0",
        "links": [{"rel":"conformance","href":"/conformance"},{"rel":"operator","href":"/operator"},
        {"rel":"satellites","href":"/satellites"},{"rel":"tokens","href":"/tokens"}]}),
    )
}
async fn conformance() -> Json<Value> {
    Json(
        json!({"conformsTo": ["https://scrap.dev/spec/1.0/conf/core",
        "https://scrap.dev/spec/1.0/conf/satellites", "https://scrap.dev/spec/1.0/conf/tokens"]}),
    )
}

#[derive(Deserialize)]
struct OAuthRequest {
    grant_type: String,
    client_id: String,
    client_secret: String,
}
async fn oauth(
    State(op): State<Arc<Operator>>,
    Form(body): Form<OAuthRequest>,
) -> ApiResult<Json<Value>> {
    require(
        body.grant_type == "client_credentials",
        "unsupported_grant_type",
    )?;
    let matches: bool = op
        .secret_digest
        .ct_eq(&sha256(body.client_secret.as_bytes()))
        .into();
    if body.client_id != op.config.client_id || !matches {
        return Err(ApiError(StatusCode::UNAUTHORIZED, "invalid_client"));
    }
    let bearer = random_id();
    let current = now();
    let conn = op.store.connection()?;
    conn.execute("DELETE FROM access_tokens WHERE expires<=?1", [current])?;
    conn.execute(
        "INSERT INTO access_tokens VALUES(?1,?2,?3)",
        params![
            hex::encode(sha256(bearer.as_bytes())),
            op.config.client_id,
            current + 3600
        ],
    )?;
    Ok(Json(
        json!({"access_token": bearer,"token_type":"Bearer","expires_in":3600}),
    ))
}

async fn metadata(State(op): State<Arc<Operator>>, headers: HeaderMap) -> ApiResult<Json<Value>> {
    op.authenticate(&headers)?;
    Ok(Json(
        json!({"operator_id":op.config.operator_id,"name":"Reference operator",
        "signing_pubkey":op.public_key,"signing_pubkey_format":"secp256k1-compressed-hex",
        "signing_algorithm":"ES256K","capabilities_offered":[CAPABILITY],
        "token_constraints":{"max_lifetime_hours":1,"max_delegation_depth":0,"supported_currencies":[]}}),
    ))
}

fn satellite_value(op: &Operator, detailed: bool) -> Value {
    let capabilities = if detailed {
        json!([{"capability":CAPABILITY,"description":"SHA-256 of supplied bytes",
        "parameters":{"max_input_bytes":crate::MAX_INPUT},"pricing":{"currency":"BTC","rate_sats_per_task":0}}])
    } else {
        json!([CAPABILITY])
    };
    json!({"norad_id":op.config.norad_id,"name":op.config.audience,"status":"operational",
        "identity_pubkey":op.config.executor_pubkey,"identity_pubkey_format":"secp256k1-compressed-hex",
        "capabilities":capabilities,"links":[{"rel":"self","href":format!("/satellites/{}",op.config.norad_id)}]})
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct Filters {
    status: Option<String>,
    capability: Option<String>,
    audience: Option<String>,
    limit: Option<usize>,
    offset: Option<usize>,
}
impl Filters {
    fn pagination(&self) -> ApiResult<(usize, usize)> {
        let limit = self.limit.unwrap_or(100);
        require((1..=100).contains(&limit), "invalid_limit")?;
        Ok((limit, self.offset.unwrap_or(0)))
    }
}

async fn satellites(
    State(op): State<Arc<Operator>>,
    headers: HeaderMap,
    Query(query): Query<Filters>,
) -> ApiResult<Json<Value>> {
    op.authenticate(&headers)?;
    require(query.audience.is_none(), "unsupported_filter")?;
    let (limit, offset) = query.pagination()?;
    let matches = query.status.as_deref().is_none_or(|v| v == "operational")
        && query.capability.as_deref().is_none_or(|v| v == CAPABILITY);
    let records: Vec<Value> = if matches && offset == 0 {
        vec![satellite_value(&op, false)]
    } else {
        vec![]
    };
    Ok(Json(
        json!({"satellites": records,"total":usize::from(matches),"limit":limit,"offset":offset}),
    ))
}

async fn satellite(
    State(op): State<Arc<Operator>>,
    headers: HeaderMap,
    Path(id): Path<u32>,
) -> ApiResult<Json<Value>> {
    op.authenticate(&headers)?;
    if id != op.config.norad_id {
        return Err(ApiError(StatusCode::NOT_FOUND, "satellite_not_found"));
    }
    Ok(Json(satellite_value(&op, true)))
}

async fn issue(
    State(op): State<Arc<Operator>>,
    headers: HeaderMap,
    body: Result<Json<TokenRequest>, JsonRejection>,
) -> ApiResult<(StatusCode, Json<Value>)> {
    op.authenticate(&headers)?;
    let Json(request) = body.map_err(|_| ApiError(StatusCode::BAD_REQUEST, "invalid_request"))?;
    let idem = headers
        .get("idempotency-key")
        .map(|v| v.to_str().unwrap_or("").to_owned());
    if let Some(ref value) = idem {
        require(
            !value.is_empty() && value.len() <= 128,
            "invalid_idempotency_key",
        )?;
    }
    let issued = tokio::task::spawn_blocking(move || op.issue(request, idem))
        .await
        .map_err(|_| ApiError(StatusCode::INTERNAL_SERVER_ERROR, "operator_unavailable"))??;
    Ok((StatusCode::CREATED, Json(issued)))
}

fn status_record(response: &str, expires: u64) -> ApiResult<Value> {
    let mut value: Value = serde_json::from_str(response)?;
    value
        .as_object_mut()
        .expect("stored token object")
        .remove("token");
    value["status"] = json!(if now() >= expires {
        "expired"
    } else {
        "active"
    });
    let payload = value["token_decoded"]["payload"].clone();
    value["subject"] = payload["sub"].clone();
    value["audience"] = payload["aud"].clone();
    value["capabilities"] = payload["cap"].clone();
    value["valid_from"] = json!(timestamp(
        payload["cns"]["time_window"]["start"].as_u64().unwrap_or(0)
    ));
    value["usage"] = Value::Null;
    Ok(value)
}
async fn token_status(
    State(op): State<Arc<Operator>>,
    headers: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<Json<Value>> {
    op.authenticate(&headers)?;
    let record: Option<(String, u64)> = op
        .store
        .connection()?
        .query_row(
            "SELECT response,expires FROM tokens WHERE id=?1 AND client=?2",
            params![id, op.config.client_id],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()?;
    let (response, expires) = record.ok_or(ApiError(StatusCode::NOT_FOUND, "token_not_found"))?;
    Ok(Json(status_record(&response, expires)?))
}
async fn tokens(
    State(op): State<Arc<Operator>>,
    headers: HeaderMap,
    Query(query): Query<Filters>,
) -> ApiResult<Json<Value>> {
    op.authenticate(&headers)?;
    let (limit, offset) = query.pagination()?;
    require(offset <= i64::MAX as usize, "invalid_offset")?;
    require(query.capability.is_none(), "unsupported_filter")?;
    require(
        query
            .status
            .as_deref()
            .is_none_or(|v| ["active", "expired"].contains(&v)),
        "invalid_status",
    )?;
    if query
        .audience
        .as_deref()
        .is_some_and(|aud| aud != op.config.audience)
    {
        return Ok(Json(
            json!({"tokens":[],"total":0,"limit":limit,"offset":offset}),
        ));
    }
    let conn = op.store.connection()?;
    let filter = "client=?1 AND (?2 IS NULL OR (?2='active' AND expires>?3) OR (?2='expired' AND expires<=?3))";
    let total: u64 = conn.query_row(
        &format!("SELECT COUNT(*) FROM tokens WHERE {filter}"),
        params![op.config.client_id, query.status, now()],
        |row| row.get(0),
    )?;
    let mut statement = conn.prepare(&format!(
        "SELECT response,expires FROM tokens WHERE {filter} ORDER BY rowid LIMIT ?4 OFFSET ?5"
    ))?;
    let records = statement.query_map(
        params![
            op.config.client_id,
            query.status,
            now(),
            limit as i64,
            offset as i64
        ],
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, u64>(1)?)),
    )?;
    let mut values = Vec::new();
    for record in records {
        let (response, expires) = record?;
        values.push(status_record(&response, expires)?);
    }
    Ok(Json(
        json!({"tokens":values,"total":total,"limit":limit,"offset":offset}),
    ))
}
