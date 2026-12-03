//! Verify a root SAT-CAP for one concrete operation at the execution boundary.

use alloc::{string::String, vec::Vec};
use ciborium::value::Value;

use crate::{validate_capability, verify_signature, PublicKey, ScrapError, Timestamp};

/// Maximum encoded grant accepted by this execution profile.
pub const MAX_GRANT_BYTES: usize = 16 * 1024;

/// The executor supplies these values from its own configuration, command and clock.
pub struct GrantContext<'a> {
    pub issuer: &'a str,
    pub issuer_key: &'a PublicKey,
    pub audience: &'a str,
    pub operation: &'a str,
    pub now: Timestamp,
}

/// Claims for the specific operation that was verified.
#[non_exhaustive]
#[derive(Debug)]
pub struct GrantClaims {
    pub issuer: String,
    pub audience: String,
    pub subject: String,
    pub operation: String,
    pub jti: String,
    pub commander_key: PublicKey,
    /// Inclusive start of the effective validity window.
    pub valid_from: Timestamp,
    /// Exclusive deadline for starting the operation.
    pub deadline: Timestamp,
}

/// Constructed only by [`verify_execution_grant`]. Claims are read-only.
#[derive(Debug)]
pub struct VerifiedGrant(GrantClaims);

impl VerifiedGrant {
    /// Borrow the verified fields for the lifetime of this handle.
    ///
    /// ```compile_fail
    /// fn extend(grant: &mut scrap_core::VerifiedGrant) {
    ///     grant.claims().deadline += 1;
    /// }
    /// ```
    pub fn claims(&self) -> &GrantClaims {
        &self.0
    }

    /// Call again immediately before dispatch if the command was queued or validation took time.
    pub fn check_time(&self, now: Timestamp) -> Result<(), ScrapError> {
        if now == 0 || now < self.0.valid_from {
            return Err(ScrapError::TokenNotYetValid);
        }
        if now >= self.0.deadline {
            return Err(ScrapError::TokenExpired);
        }
        Ok(())
    }
}

fn invalid() -> ScrapError {
    ScrapError::CborDecode("unexpected field or CBOR type in execution grant".into())
}

fn denied(reason: &str) -> ScrapError {
    ScrapError::ConstraintViolation(reason.into())
}

fn decode_one(mut bytes: &[u8]) -> Result<Value, ScrapError> {
    let value =
        ciborium::de::from_reader_with_recursion_limit(&mut bytes, 16).map_err(|_| invalid())?;
    if !bytes.is_empty() {
        return Err(invalid());
    }
    Ok(value)
}

// Consume known fields exactly once. Ordinary typed deserialization can discard
// unknown restrictions; leftover fields (including duplicates) must cause denial.
struct Fields(Vec<(Value, Value)>);

impl Fields {
    fn new(value: Value) -> Result<Self, ScrapError> {
        value.into_map().map(Self).map_err(|_| invalid())
    }

    fn take(&mut self, name: &str) -> Option<Value> {
        let i = self.0.iter().position(|(k, _)| k.as_text() == Some(name))?;
        Some(self.0.swap_remove(i).1)
    }

    fn required(&mut self, name: &str) -> Result<Value, ScrapError> {
        self.take(name)
            .ok_or_else(|| ScrapError::MissingField(name.into()))
    }

    fn text(&mut self, name: &str) -> Result<String, ScrapError> {
        self.required(name)?.into_text().map_err(|_| invalid())
    }

    fn uint(&mut self, name: &str) -> Result<u64, ScrapError> {
        self.required(name)?
            .as_integer()
            .and_then(|i| u64::try_from(i).ok())
            .ok_or_else(invalid)
    }

    fn bytes(&mut self, name: &str) -> Result<Vec<u8>, ScrapError> {
        self.required(name)?.into_bytes().map_err(|_| invalid())
    }

    fn finish(self) -> Result<(), ScrapError> {
        if self.0.is_empty() {
            Ok(())
        } else {
            Err(denied("unsupported or repeated grant field"))
        }
    }
}

fn check_header(header: Value) -> Result<(), ScrapError> {
    let mut header = Fields::new(header)?;
    if header.text("alg")? != "ES256K"
        || header.text("typ")? != "SAT-CAP"
        || header
            .take("enc")
            .is_some_and(|v| v.as_text() != Some("CBOR"))
        || header
            .take("chn")
            .is_some_and(|v| v.as_integer() != Some(0.into()))
    {
        return Err(denied("expected a root ES256K/CBOR grant"));
    }
    header.finish()
}

fn validity(payload: &mut Fields) -> Result<(Timestamp, Timestamp), ScrapError> {
    let iat = payload.uint("iat")?;
    let exp = payload.uint("exp")?;
    let mut interval = (iat, exp);
    if let Some(value) = payload.take("cns") {
        let mut constraints = Fields::new(value)?;
        if let Some(value) = constraints.take("time_window") {
            let mut window = Fields::new(value)?;
            let start = window.uint("start")?;
            let end = window.uint("end")?;
            window.finish()?;
            if end > exp {
                return Err(denied("time window exceeds token expiry"));
            }
            interval = (iat.max(start), end);
        }
        constraints.finish()?;
    }
    if interval.0 >= interval.1 {
        return Err(denied("empty validity window"));
    }
    Ok(interval)
}

/// Verify the issuer signature on the received protected bytes and authorize the
/// requested operation. Supports explicitly listed concrete capabilities and
/// the optional signed time window. Other constraints and delegation fail closed.
/// The executor must still authenticate the actual command with the returned key,
/// enforce replay and service policy, and recheck the time at dispatch.
pub fn verify_execution_grant(
    bytes: &[u8],
    ctx: &GrantContext<'_>,
) -> Result<VerifiedGrant, ScrapError> {
    if bytes.len() > MAX_GRANT_BYTES {
        return Err(invalid());
    }
    let mut wire = Fields::new(decode_one(bytes)?)?;
    let protected = wire.bytes("protected")?;
    let signature = wire.bytes("signature")?;
    wire.finish()?;
    if !verify_signature(ctx.issuer_key, &protected, &signature)? {
        return Err(ScrapError::VerificationFailed);
    }

    let mut content = Fields::new(decode_one(&protected)?)?;
    check_header(content.required("header")?)?;
    let mut payload = Fields::new(content.required("payload")?)?;
    content.finish()?;
    let issuer = payload.text("iss")?;
    let audience = payload.text("aud")?;
    if issuer.is_empty() || audience.is_empty() || issuer != ctx.issuer || audience != ctx.audience
    {
        return Err(denied("issuer or audience mismatch"));
    }
    let subject = payload.text("sub")?;
    let jti = payload.text("jti")?;
    if subject.is_empty() || !(1..=64).contains(&jti.len()) {
        return Err(denied("invalid subject or token ID"));
    }
    let caps = payload
        .required("cap")?
        .into_array()
        .map_err(|_| invalid())?;
    let mut operation = None;
    for cap in caps {
        let cap = cap.into_text().map_err(|_| invalid())?;
        validate_capability(&cap)?;
        if cap == ctx.operation
            && cap
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b == b'_' || b == b':')
        {
            operation = Some(cap);
        }
    }
    let operation = operation.ok_or_else(|| denied("operation not explicitly granted"))?;
    let commander_key: PublicKey = payload
        .bytes("cmd_pub")?
        .try_into()
        .map_err(|_| ScrapError::InvalidPublicKey)?;
    k256::ecdsa::VerifyingKey::from_sec1_bytes(&commander_key)
        .map_err(|_| ScrapError::InvalidPublicKey)?;
    let (valid_from, deadline) = validity(&mut payload)?;
    payload.finish()?; // Includes rejecting any parent reference.
    let grant = VerifiedGrant(GrantClaims {
        issuer,
        audience,
        subject,
        operation,
        jti,
        commander_key,
        valid_from,
        deadline,
    });
    grant.check_time(ctx.now)?;
    Ok(grant)
}
