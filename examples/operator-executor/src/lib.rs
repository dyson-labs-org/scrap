//! Customer integration reference. Protocol cryptography stays in `scrap-core`.
pub mod client;
pub mod config;
pub mod executor;
pub mod operator;
pub mod store;
pub mod transport;

use axum::{
    http::StatusCode,
    response::{IntoResponse, Response},
    Json,
};
use base64::{engine::general_purpose::STANDARD, Engine};
use rand::{rngs::OsRng, RngCore};
use serde_json::json;
use std::time::{SystemTime, UNIX_EPOCH};

pub const CAPABILITY: &str = "cmd:compute:sha_digest";
pub const MAX_INPUT: usize = 64 * 1024;
pub const MAX_BODY: usize = 256 * 1024;

#[derive(Debug)]
pub struct ApiError(pub StatusCode, pub &'static str);
pub type ApiResult<T> = Result<T, ApiError>;
impl std::fmt::Display for ApiError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.1)
    }
}
impl std::error::Error for ApiError {}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (
            self.0,
            Json(json!({"error": {"code": self.1, "message": self.1}})),
        )
            .into_response()
    }
}

impl From<rusqlite::Error> for ApiError {
    fn from(_: rusqlite::Error) -> Self {
        Self(StatusCode::INTERNAL_SERVER_ERROR, "storage_error")
    }
}
impl From<scrap_core::ScrapError> for ApiError {
    fn from(_: scrap_core::ScrapError) -> Self {
        Self(StatusCode::BAD_REQUEST, "invalid_protocol_artifact")
    }
}
impl From<serde_json::Error> for ApiError {
    fn from(_: serde_json::Error) -> Self {
        Self(StatusCode::BAD_REQUEST, "invalid_json")
    }
}

pub fn require(condition: bool, code: &'static str) -> ApiResult<()> {
    if condition {
        Ok(())
    } else {
        Err(ApiError(StatusCode::BAD_REQUEST, code))
    }
}

pub fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("clock before epoch")
        .as_secs()
}
pub fn random_id() -> String {
    let mut bytes = [0; 32];
    OsRng.fill_bytes(&mut bytes);
    hex::encode(bytes)
}
pub fn base64(bytes: &[u8]) -> String {
    STANDARD.encode(bytes)
}
pub fn unbase64(value: &str, max_bytes: usize) -> ApiResult<Vec<u8>> {
    require(
        value.len() <= max_bytes.div_ceil(3) * 4,
        "artifact_too_large",
    )?;
    let bytes = STANDARD
        .decode(value)
        .map_err(|_| ApiError(StatusCode::BAD_REQUEST, "invalid_base64"))?;
    require(bytes.len() <= max_bytes, "artifact_too_large")?;
    Ok(bytes)
}
pub fn timestamp(value: u64) -> String {
    chrono::DateTime::from_timestamp(value as i64, 0)
        .expect("bounded timestamp")
        .to_rfc3339_opts(chrono::SecondsFormat::Secs, true)
}
pub fn parse_timestamp(value: &str) -> ApiResult<u64> {
    let seconds = chrono::DateTime::parse_from_rfc3339(value)
        .map_err(|_| ApiError(StatusCode::BAD_REQUEST, "invalid_timestamp"))?
        .timestamp();
    require(seconds >= 0, "invalid_timestamp")?;
    Ok(seconds as u64)
}
