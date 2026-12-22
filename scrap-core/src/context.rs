//! Direct root grants and executor assertions for `scrap-context/1`.
//!
//! # Caller contract
//!
//! Follow EXECUTION-CONTEXT §§1–5, SCRAP §§2.7 and 10.4, and Operator API
//! §4.6.2. This implementation accepts the provisioned producer subset
//! (explicit CBOR, root SAT-CAP with no depth field, absent constraints
//! or one time window, null parent, direct executor). It rejects delegated
//! grants and gateway attestations. Never fall back to a legacy verifier.
//!
//! 1. Authenticate the exact two required profiles, assignment, current
//!    issuer/subject/executor keys and roles independently of the messages.
//!    Hold for unknown status or missing service terms. Resolve opaque
//!    references, verify manifests and pin the approved revision, recipe,
//!    recipient, input and configuration through actual use. Apply local
//!    resource limits before allocation. The module uses alloc without I/O.
//! 2. Encode C with [ExecutionContext::encode]. Use [ExecutionContext::bind]
//!    with the actual supplied C and data, then [Binding::verify_grant] and
//!    [VerifiedGrant::verify_request]. Each protected array has one exact
//!    expected encoding. Signature checks use received bytes verbatim.
//!    WrongGrant, WrongRequest and WrongReceipt indicate an authenticated
//!    mismatch at that stage, including unsupported fields or missing links.
//! 3. Authenticate callers before recovery. Atomically claim both the
//!    issuer-scoped grant and customer/coordinator-scoped attempt across all
//!    replicas. Include exact C, G, Q, assignments, predecessor and service
//!    terms in the durable comparison. Reject either key with changed data.
//!    On identical retry return the retained state, even after restart or
//!    expiry. Never repeat dispatch or payment. Use
//!    [VerifiedGrant::verify_historical_request] for recovery and evidence.
//! 4. Before any effect durably record possible dispatch. Only the fenced
//!    winner may start. Check current authority, terms and the complete
//!    uncertainty interval again at actual start with
//!    [VerifiedRequest::check_time]. Hold on clock rollback, unavailable
//!    storage or missing evidence. Retain reuse barriers. Reconcile unknown
//!    outcomes and fence earlier attempts before authorizing a replacement
//!    under the applicable repeatability policy and fresh grant.
//! 5. Persist observations before reporting. Verify the direct receipt
//!    against retained start evidence and actual products. This checks an
//!    assertion only. Delivery, buyer acceptance and settlement are separate.
//!
//! # Composing other agreements
//!
//! Use [crate::mode] for mode-bound assignments. It checks the full required
//! profile set and enforces the mode and terms separately for this exact
//! attempt. Only after accounting for every mandatory rule may it pass
//! the two context-layer profiles to `bind`. Never filter unknown requirements
//! to make a selection pass. Context success supplies no payment decision.
//!
//! See `scrap-core/tests/context.rs` for offline producer, receiver and
//! caller-side retry examples. No persistent store or time source is supplied.

use alloc::{collections::BTreeSet, string::String, vec, vec::Vec};
use ciborium::value::Value;
use core::time::Duration;

use crate::{encode, sha256, verify_signature, PublicKey, Sha256Hash, Signer, TimeWindow};

pub const PROFILE: &str = "scrap-context/1";
pub const ATTEMPT: &str = "scrap-attempt/1";
/// Per item, including the signature. Apply transport and allocation limits upstream.
pub const MAX_ITEM_BYTES: usize = 16 * 1024;
const MAX_SIGNATURE_BYTES: usize = 72;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    UnsupportedProfile,
    InvalidAssignment,
    InvalidInterval,
    MissingBinding,
    TooLarge,
    Encoding,
    WrongContext,
    WrongInput,
    WrongConfiguration,
    Signing,
    BadSignature,
    WrongGrant,
    WrongRequest,
    WrongReceipt,
    BeforeStart,
    Expired,
    UncertainTime,
    WrongProducts,
}

type Result<T> = core::result::Result<T, Error>;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Limits {
    pub start: u64,
    pub deadline: u64,
    pub max_output_bytes: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Configuration {
    pub id: String,
    pub revision: u64,
    pub digest: Sha256Hash,
}

/// Independently approved assignment, including any resolved ground references.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExecutionContext {
    pub customer: String,
    pub order_id: String,
    pub revision: u64,
    pub coordinator: String,
    pub task_id: String,
    pub attempt_id: String,
    pub predecessor: Option<String>,
    pub deliverable_ids: Vec<String>,
    pub issuer: String,
    pub executor: String,
    pub recipient: String,
    pub input_digest: Sha256Hash,
    pub operation: String,
    pub recipe_version: String,
    pub limits: Limits,
    pub configuration: Option<Configuration>,
    /// Empty means omit the field. A present empty list is invalid on the wire.
    pub external_refs: Vec<Vec<u8>>,
}

/// Authenticated root assignment. The context supplies issuer, executor and operation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RootGrant {
    pub jti: String,
    pub subject: String,
    pub issued_at: u64,
    pub expires: u64,
    pub window: Option<TimeWindow>,
    pub issuer_key: PublicKey,
    pub command_key: PublicKey,
    pub executor_key: PublicKey,
}

/// Issuer-scoped grant identity and exact link to G.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GrantRef<'a> {
    pub issuer: &'a str,
    pub jti: &'a str,
    pub digest: Sha256Hash,
}

pub(crate) fn bytes(data: &[u8]) -> Value {
    Value::Bytes(data.to_vec())
}

// Every key here is ASCII text shorter than 24 bytes. Its CBOR encoding
// sorts first by byte length, then lexicographically by the text bytes.
fn map(mut fields: Vec<(&str, Value)>) -> Value {
    fields.sort_unstable_by(|(a, _), (b, _)| a.len().cmp(&b.len()).then(a.cmp(b)));
    Value::Map(fields.into_iter().map(|(k, v)| (k.into(), v)).collect())
}

fn encoded(value: Value) -> Result<Vec<u8>> {
    let data = encode(&value).map_err(|_| Error::Encoding)?;
    if data.len() > MAX_ITEM_BYTES {
        return Err(Error::TooLarge);
    }
    Ok(data)
}

fn id(name: &str) -> bool {
    (1..=255).contains(&name.len())
}

fn literal(operation: &str) -> bool {
    let mut parts = operation.split(':');
    let first = parts.next().unwrap_or_default();
    !first.is_empty()
        && first.bytes().all(|b| b.is_ascii_lowercase())
        && operation.contains(':')
        && parts.all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_lowercase() || b == b'_'))
}

impl ExecutionContext {
    /// Encode C in deterministic CBOR, enforcing the closed profile.
    pub fn encode(&self) -> Result<Vec<u8>> {
        if ![
            &self.customer,
            &self.order_id,
            &self.coordinator,
            &self.task_id,
            &self.attempt_id,
            &self.issuer,
            &self.executor,
            &self.recipient,
            &self.recipe_version,
        ]
        .iter()
        .all(|s| id(s))
            || self
                .predecessor
                .as_ref()
                .is_some_and(|s| !id(s) || s == &self.attempt_id)
            || self.configuration.as_ref().is_some_and(|c| !id(&c.id))
            || !literal(&self.operation)
            || !self.deliverable_ids.iter().all(|s| id(s))
            || self.deliverable_ids.iter().collect::<BTreeSet<_>>().len()
                != self.deliverable_ids.len()
            || !self
                .external_refs
                .iter()
                .all(|r| (1..=255).contains(&r.len()))
            || self.external_refs.iter().collect::<BTreeSet<_>>().len() != self.external_refs.len()
        {
            return Err(Error::InvalidAssignment);
        }
        let l = &self.limits;
        if l.start >= l.deadline {
            return Err(Error::InvalidInterval);
        }
        let mut fields = vec![
            ("profile", PROFILE.into()),
            ("customer", self.customer.clone().into()),
            ("order_id", self.order_id.clone().into()),
            ("revision", self.revision.into()),
            ("coordinator", self.coordinator.clone().into()),
            ("task_id", self.task_id.clone().into()),
            ("attempt_id", self.attempt_id.clone().into()),
            (
                "deliverable_ids",
                Value::Array(
                    self.deliverable_ids
                        .iter()
                        .cloned()
                        .map(Value::Text)
                        .collect(),
                ),
            ),
            ("issuer", self.issuer.clone().into()),
            ("executor", self.executor.clone().into()),
            ("recipient", self.recipient.clone().into()),
            ("input_digest", bytes(&self.input_digest)),
            ("operation", self.operation.clone().into()),
            ("recipe_version", self.recipe_version.clone().into()),
            (
                "limits",
                map(vec![
                    ("start", l.start.into()),
                    ("deadline", l.deadline.into()),
                    ("max_output_bytes", l.max_output_bytes.into()),
                ]),
            ),
        ];
        if let Some(p) = &self.predecessor {
            fields.push(("predecessor", p.clone().into()));
        }
        if let Some(c) = &self.configuration {
            fields.push((
                "configuration",
                map(vec![
                    ("id", c.id.clone().into()),
                    ("revision", c.revision.into()),
                    ("digest", bytes(&c.digest)),
                ]),
            ));
        }
        if !self.external_refs.is_empty() {
            fields.push((
                "external_refs",
                Value::Array(self.external_refs.iter().map(|r| bytes(r)).collect()),
            ));
        }
        encoded(map(fields))
    }

    /// Compare the complete authenticated selection and assignment before accepting G.
    /// Reject a job before dispatch if the signed receipt could exceed
    /// [MAX_ITEM_BYTES]. This conservative bound reserves the maximum
    /// encoded size of each product length independently, even though the
    /// byte budget is shared. A particular smaller result might still fit.
    /// Pass the actual input and exact configuration (or None if inapplicable).
    pub fn bind<'a>(
        &'a self,
        required: &[&str],
        context: &[u8],
        grant: &'a RootGrant,
        input: &[u8],
        configuration: Option<&[u8]>,
    ) -> Result<Binding<'a>> {
        if !matches!(required, [ATTEMPT, PROFILE] | [PROFILE, ATTEMPT]) {
            return Err(Error::UnsupportedProfile);
        }
        if context.is_empty() {
            return Err(Error::MissingBinding);
        }
        if self.encode()? != context {
            return Err(Error::WrongContext);
        }
        if self.input_digest != sha256(input) {
            return Err(Error::WrongInput);
        }
        if self.configuration.as_ref().map(|c| c.digest) != configuration.map(sha256) {
            return Err(Error::WrongConfiguration);
        }
        if !id(&grant.subject)
            || !(1..=64).contains(&grant.jti.len())
            || [&grant.issuer_key, &grant.command_key, &grant.executor_key]
                .iter()
                .any(|key| k256::ecdsa::VerifyingKey::from_sec1_bytes(*key).is_err())
        {
            return Err(Error::InvalidAssignment);
        }
        let mut start = self.limits.start.max(grant.issued_at);
        let mut end = self.limits.deadline.min(grant.expires);
        if let Some(w) = &grant.window {
            start = start.max(w.start);
            end = end.min(w.end);
        }
        if start >= end {
            return Err(Error::InvalidInterval);
        }
        let binding = Binding {
            job: self,
            root: grant,
            digest: sha256(context),
            interval: TimeWindow { start, end },
        };
        binding.check_receipt_capacity()?;
        Ok(binding)
    }
}

/// Exact envelope bytes and the byte string that was signed. Never re-sign for retry.
#[derive(Debug)]
pub struct Envelope {
    wire: Vec<u8>,
    protected: Vec<u8>,
}

impl Envelope {
    pub fn wire(&self) -> &[u8] {
        &self.wire
    }
    pub fn protected(&self) -> &[u8] {
        &self.protected
    }

    fn wrap(protected: &[u8], signature: &[u8]) -> Result<Vec<u8>> {
        encoded(map(vec![
            ("protected", bytes(protected)),
            ("signature", bytes(signature)),
        ]))
    }

    pub(crate) fn sign(protected: Vec<u8>, signer: &dyn Signer, key: &PublicKey) -> Result<Self> {
        let signature = signer
            .sign_digest(&sha256(&protected))
            .map_err(|_| Error::Signing)?;
        authenticate(&protected, &signature, key)?;
        Ok(Self {
            wire: Self::wrap(&protected, &signature)?,
            protected,
        })
    }

    // Only the outer map needs parsing. Every approved protected array is
    // fully determined by trusted records and earlier authenticated links.
    fn verify(wire: &[u8], expected: &[u8], key: &PublicKey, mismatch: Error) -> Result<Self> {
        let envelope = Self::authenticate(wire, key)?;
        if envelope.protected != expected {
            return Err(mismatch);
        }
        Ok(envelope)
    }

    pub(crate) fn authenticate(wire: &[u8], key: &PublicKey) -> Result<Self> {
        if wire.is_empty() {
            return Err(Error::MissingBinding);
        }
        if wire.len() > MAX_ITEM_BYTES {
            return Err(Error::TooLarge);
        }
        let envelope: Value =
            ciborium::de::from_reader_with_recursion_limit(wire, 4).map_err(|_| Error::Encoding)?;
        let Some(
            [(Value::Text(p), Value::Bytes(protected)), (Value::Text(s), Value::Bytes(signature))],
        ) = envelope.as_map().map(Vec::as_slice)
        else {
            return Err(Error::Encoding);
        };
        if p != "protected" || s != "signature" || Self::wrap(protected, signature)? != wire {
            return Err(Error::Encoding);
        }
        authenticate(protected, signature, key)?;
        Ok(Self {
            wire: wire.to_vec(),
            protected: protected.clone(),
        })
    }
}

fn authenticate(protected: &[u8], signature: &[u8], key: &PublicKey) -> Result<()> {
    // k256 rejects high-S and parses strict DER in verify_signature.
    if !(8..=MAX_SIGNATURE_BYTES).contains(&signature.len())
        || !matches!(verify_signature(key, protected, signature), Ok(true))
    {
        return Err(Error::BadSignature);
    }
    Ok(())
}

/// Selected profiles, checked assignment and effective authorization interval.
#[derive(Debug)]
pub struct Binding<'a> {
    job: &'a ExecutionContext,
    root: &'a RootGrant,
    digest: Sha256Hash,
    interval: TimeWindow,
}

fn output(id: &str, digest: &Sha256Hash, size: u64) -> Value {
    Value::Array(vec![id.into(), bytes(digest), size.into()])
}

impl<'a> Binding<'a> {
    fn check_receipt_capacity(&self) -> Result<()> {
        // Every output contains at least a 32-byte digest. Bound allocation
        // before building the worst-case receipt with the real encoder.
        if self.job.deliverable_ids.len() > MAX_ITEM_BYTES / 32 {
            return Err(Error::TooLarge);
        }
        let outputs = self
            .job
            .deliverable_ids
            .iter()
            .map(|id| output(id, &[0; 32], self.job.limits.max_output_bytes))
            .collect();
        let protected = self.receipt(&[0; 32], self.interval.end - 1, outputs)?;
        Envelope::wrap(&protected, &[0; MAX_SIGNATURE_BYTES])?;
        Ok(())
    }

    fn receipt(
        &self,
        request_digest: &Sha256Hash,
        started_at: u64,
        outputs: Vec<Value>,
    ) -> Result<Vec<u8>> {
        encoded(Value::Array(vec![
            PROFILE.into(),
            "receipt".into(),
            bytes(&self.digest),
            bytes(request_digest),
            self.job.executor.clone().into(),
            "executor".into(),
            started_at.into(),
            Value::Array(outputs),
        ]))
    }

    pub fn digest(&self) -> Sha256Hash {
        self.digest
    }

    fn grant_bytes(&self) -> Result<Vec<u8>> {
        let g = self.root;
        let header = map(vec![
            ("typ", "SAT-CAP".into()),
            ("alg", "ES256K".into()),
            ("enc", "CBOR".into()),
        ]);
        let mut claims = vec![
            ("iss", self.job.issuer.clone().into()),
            ("sub", g.subject.clone().into()),
            ("aud", self.job.executor.clone().into()),
            ("iat", g.issued_at.into()),
            ("exp", g.expires.into()),
            ("jti", g.jti.clone().into()),
            ("cap", Value::Array(vec![self.job.operation.clone().into()])),
            ("cmd_pub", bytes(&g.command_key)),
        ];
        if let Some(w) = &g.window {
            let window = map(vec![("start", w.start.into()), ("end", w.end.into())]);
            claims.push(("cns", map(vec![("time_window", window)])));
        }
        encoded(Value::Array(vec![
            PROFILE.into(),
            "grant".into(),
            bytes(&self.digest),
            header,
            map(claims),
            Value::Null,
        ]))
    }

    pub fn sign_grant(self, signer: &dyn Signer) -> Result<VerifiedGrant<'a>> {
        let envelope = Envelope::sign(self.grant_bytes()?, signer, &self.root.issuer_key)?;
        Ok(VerifiedGrant {
            binding: self,
            envelope,
        })
    }

    pub fn verify_grant(self, wire: &[u8]) -> Result<VerifiedGrant<'a>> {
        let envelope = Envelope::verify(
            wire,
            &self.grant_bytes()?,
            &self.root.issuer_key,
            Error::WrongGrant,
        )?;
        Ok(VerifiedGrant {
            binding: self,
            envelope,
        })
    }
}

/// Authenticated direct grant G. No dispatch or replay decision is implied.
#[derive(Debug)]
pub struct VerifiedGrant<'a> {
    binding: Binding<'a>,
    envelope: Envelope,
}

impl<'a> VerifiedGrant<'a> {
    pub fn envelope(&self) -> &Envelope {
        &self.envelope
    }

    pub fn reference(&self) -> GrantRef<'a> {
        GrantRef {
            issuer: &self.binding.job.issuer,
            jti: &self.binding.root.jti,
            digest: sha256(self.envelope.wire()),
        }
    }

    fn request_bytes(&self) -> Result<Vec<u8>> {
        encoded(Value::Array(vec![
            PROFILE.into(),
            "request".into(),
            bytes(&self.binding.digest),
            bytes(&self.reference().digest),
        ]))
    }

    pub fn sign_request(self, signer: &dyn Signer) -> Result<VerifiedRequest<'a>> {
        let envelope = Envelope::sign(
            self.request_bytes()?,
            signer,
            &self.binding.root.command_key,
        )?;
        Ok(VerifiedRequest {
            grant: self,
            envelope,
        })
    }

    /// Authenticate Q for new work and check its admission time. Recheck at dispatch.
    pub fn verify_request(
        self,
        wire: &[u8],
        earliest: Duration,
        latest: Duration,
    ) -> Result<VerifiedRequest<'a>> {
        let request = self.verify_historical_request(wire)?;
        request.check_time(earliest, latest)?;
        Ok(request)
    }

    /// Authenticate Q without current-time authorization, for historical evidence or recovery.
    pub fn verify_historical_request(self, wire: &[u8]) -> Result<VerifiedRequest<'a>> {
        let envelope = Envelope::verify(
            wire,
            &self.request_bytes()?,
            &self.binding.root.command_key,
            Error::WrongRequest,
        )?;
        Ok(VerifiedRequest {
            grant: self,
            envelope,
        })
    }
}

/// Authenticated Q and G. The caller must serialize durable claims by
/// (issuer, jti) AND (customer, coordinator, attempt_id) before dispatch.
#[derive(Debug)]
pub struct VerifiedRequest<'a> {
    grant: VerifiedGrant<'a>,
    envelope: Envelope,
}

impl<'a> VerifiedRequest<'a> {
    pub fn envelope(&self) -> &Envelope {
        &self.envelope
    }
    pub fn grant(&self) -> &VerifiedGrant<'a> {
        &self.grant
    }
    pub fn context(&self) -> &'a ExecutionContext {
        self.grant.binding.job
    }
    pub fn interval(&self) -> &TimeWindow {
        &self.grant.binding.interval
    }

    /// Closed conservative Unix bounds, including resolution, drift and latency.
    /// Call at admission and again at actual start. Hold without a reliable clock.
    pub fn check_time(&self, earliest: Duration, latest: Duration) -> Result<()> {
        let w = self.interval();
        if earliest > latest {
            return Err(Error::UncertainTime);
        }
        if latest.as_secs() < w.start {
            return Err(Error::BeforeStart);
        }
        if earliest.as_secs() >= w.end {
            return Err(Error::Expired);
        }
        if earliest.as_secs() < w.start || latest.as_secs() >= w.end {
            return Err(Error::UncertainTime);
        }
        Ok(())
    }

    fn receipt_bytes(&self, started_at: u64, products: &[&[u8]]) -> Result<Vec<u8>> {
        let job = self.context();
        let start = Duration::from_secs(started_at);
        self.check_time(start, start)?;
        if products.len() != job.deliverable_ids.len() {
            return Err(Error::WrongProducts);
        }
        let mut remaining = job.limits.max_output_bytes;
        let mut outputs = Vec::new();
        for (id, product) in job.deliverable_ids.iter().zip(products) {
            let size = u64::try_from(product.len()).map_err(|_| Error::WrongProducts)?;
            remaining = remaining.checked_sub(size).ok_or(Error::WrongProducts)?;
            outputs.push(output(id, &sha256(product), size));
        }
        self.grant
            .binding
            .receipt(&sha256(self.envelope.wire()), started_at, outputs)
    }

    /// Sign the retained actual start and products in assignment order.
    pub fn sign_receipt(
        &self,
        started_at: u64,
        products: &[&[u8]],
        signer: &dyn Signer,
    ) -> Result<VerifiedReceipt> {
        let envelope = Envelope::sign(
            self.receipt_bytes(started_at, products)?,
            signer,
            &self.grant.binding.root.executor_key,
        )?;
        Ok(VerifiedReceipt {
            envelope,
            started_at,
        })
    }

    /// Recheck the exact signed assertion against independent start evidence
    /// and actual product bytes in deliverable order, even after expiry.
    pub fn verify_receipt(
        &self,
        wire: &[u8],
        started_at: u64,
        products: &[&[u8]],
    ) -> Result<VerifiedReceipt> {
        let envelope = Envelope::verify(
            wire,
            &self.receipt_bytes(started_at, products)?,
            &self.grant.binding.root.executor_key,
            Error::WrongReceipt,
        )?;
        Ok(VerifiedReceipt {
            envelope,
            started_at,
        })
    }
}

/// Direct worker assertion only. Receiver acknowledgment, buyer acceptance and
/// settlement require independent evidence and decisions.
#[derive(Debug)]
pub struct VerifiedReceipt {
    envelope: Envelope,
    started_at: u64,
}

impl VerifiedReceipt {
    pub fn envelope(&self) -> &Envelope {
        &self.envelope
    }
    pub fn started_at(&self) -> u64 {
        self.started_at
    }
}
