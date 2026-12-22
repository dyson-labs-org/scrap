//! Authenticated service modes (SERVICE-MODES §§1–3), direct root and executor only.
//!
//! Provision one immutable [Agreement] and assignment independently at every
//! endpoint. Reject conflicting use of either the scoped grant or the attempt
//! across **all** routes, including stand-alone context and legacy handlers.
//! The unchanged inner envelopes cannot signal a stripped wrapper there.
//! Hold if authority, terms, mandatory support or current status is unknown.
//!
//! * Bind actual inputs and issue G and S together. Verify both before
//!   signing W. Preserve every wire byte for retries.
//! * Authenticate callers and W before lookup. Follow SCRAP §10.4 and the
//!   [context] caller contract, including durable comparison of the entire
//!   assignment, terms, predecessor, C and W under both keys. Return retained
//!   state on identical retries. Never re-execute unknown outcomes.
//! * For new work use [Binding::verify_request]. Only the fenced winner of
//!   the durable claim may proceed. Record possible dispatch, check current
//!   authority and pin inputs, then use [AdmittedRequest::check_dispatch]
//!   at actual start. Hold on clock rollback or unverifiable prerequisites.
//! * Persist V and start evidence before reporting. For review after expiry
//!   use [Binding::verify_historical_request] with retained records.
//!
//! Core provides no replay store, funding source, executor or settlement.
//! Scheduling, delivery, buyer acceptance, dispute and fee policy stay external.

use alloc::{vec, vec::Vec};
use ciborium::value::Value;
use core::{
    num::{NonZeroU32, NonZeroU64},
    time::Duration,
};

use crate::{
    context::{self, bytes, Envelope, ExecutionContext, RootGrant, MAX_ITEM_BYTES},
    encode, sha256, PublicKey, Sha256Hash, Signer,
};

pub const PROFILE: &str = "scrap-mode/1";
pub const REQUIRED: &[&str] = &[context::ATTEMPT, context::PROFILE, PROFILE];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    Unsupported,
    MissingTerms,
    Malformed,
    Selection,
    Confirmation,
    Assertion,
    FundingRequired,
    Context(context::Error),
}

impl From<context::Error> for Error {
    fn from(value: context::Error) -> Self {
        Self::Context(value)
    }
}

type Result<T> = core::result::Result<T, Error>;

/// The approved M. Obtain the actual payment commitment before paid issuance.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Choice {
    ExecutionOnly,
    Paid {
        payment_hash: Sha256Hash,
        amount_msat: NonZeroU64,
        timeout_blocks: NonZeroU32,
    },
}

impl Choice {
    pub fn name(self) -> &'static str {
        match self {
            Self::ExecutionOnly => "execution-only",
            Self::Paid { .. } => "paid",
        }
    }

    fn value(self) -> Value {
        let mut fields = vec![self.name().into()];
        if let Self::Paid {
            payment_hash,
            amount_msat,
            timeout_blocks,
        } = self
        {
            fields.extend([
                bytes(&payment_hash),
                amount_msat.get().into(),
                timeout_blocks.get().into(),
            ]);
        }
        Value::Array(fields)
    }
}

/// Authenticated local policy, never derived from W, V or an API echo.
/// Resolve exact nonempty T (or its agreed immutable reference) and approve M
/// against it first, including payer, payee, network and release conditions.
/// Supply the complete mandatory profile list and mutually supported modes.
#[derive(Clone, Copy, Debug)]
pub struct Agreement<'a> {
    pub required: &'a [&'a str],
    pub supported: &'a [&'a str],
    pub terms: &'a [u8],
    pub choice: Choice,
}

impl<'a> Agreement<'a> {
    /// Validate the full selection before passing the prerequisites to context.
    pub fn bind(
        self,
        job: &'a ExecutionContext,
        root: &'a RootGrant,
        context: &[u8],
        input: &[u8],
        configuration: Option<&[u8]>,
    ) -> Result<Binding<'a>> {
        if self.required.len() != REQUIRED.len()
            || !REQUIRED.iter().all(|p| self.required.contains(p))
            || self.supported.contains(&"")
            || !self.supported.contains(&self.choice.name())
        {
            return Err(Error::Unsupported);
        }
        if self.terms.is_empty() {
            return Err(Error::MissingTerms);
        }
        let inner = job.bind(
            &[context::ATTEMPT, context::PROFILE],
            context,
            root,
            input,
            configuration,
        )?;
        Ok(Binding {
            agreement: self,
            root,
            inner,
        })
    }

    fn selection(self, grant: &[u8]) -> Result<Vec<u8>> {
        array(vec![
            PROFILE.into(),
            "select".into(),
            bytes(&sha256(grant)),
            bytes(&sha256(self.terms)),
            self.choice.value(),
        ])
    }
}

fn array(fields: Vec<Value>) -> Result<Vec<u8>> {
    encode(&Value::Array(fields)).map_err(|_| Error::Malformed)
}

fn link(kind: &str, first: &[u8], second: &[u8]) -> Result<Vec<u8>> {
    array(vec![
        PROFILE.into(),
        kind.into(),
        bytes(&sha256(first)),
        bytes(&sha256(second)),
    ])
}

fn verify(wire: &[u8], expected: &[u8], key: &PublicKey, mismatch: Error) -> Result<Envelope> {
    let envelope = Envelope::authenticate(wire, key)?;
    if envelope.protected() != expected {
        return Err(mismatch);
    }
    Ok(envelope)
}

// Only arrays of 2 or 4 nonempty byte strings. Read definite, minimal
// lengths without allocating or decoding any nested untrusted values.
// Each signed envelope has the context limit independently, so a receipt
// passing context's capacity preflight always has room for its wrapper.
fn unpack<const N: usize>(wire: &[u8]) -> Result<[&[u8]; N]> {
    if wire.len() > 1 + N * (MAX_ITEM_BYTES + 3) {
        return Err(context::Error::TooLarge.into());
    }
    let mut rest = wire
        .strip_prefix(&[0x80 + N as u8])
        .ok_or(Error::Malformed)?;
    let mut parts = [&[][..]; N];
    for part in &mut parts {
        let (len, data) = match rest {
            [n @ 0x41..=0x57, data @ ..] => ((n - 0x40) as usize, data),
            [0x58, n @ 24..=255, data @ ..] => (*n as usize, data),
            [0x59, hi @ 1..=255, lo, data @ ..] => (u16::from_be_bytes([*hi, *lo]) as usize, data),
            _ => return Err(Error::Malformed),
        };
        if len > MAX_ITEM_BYTES {
            return Err(context::Error::TooLarge.into());
        }
        *part = data.get(..len).ok_or(Error::Malformed)?;
        rest = &data[len..];
    }
    if !rest.is_empty() {
        return Err(Error::Malformed);
    }
    Ok(parts)
}

/// Locally approved job and service mode.
#[derive(Debug)]
pub struct Binding<'a> {
    agreement: Agreement<'a>,
    root: &'a RootGrant,
    inner: context::Binding<'a>,
}

impl<'a> Binding<'a> {
    pub fn sign_grant(self, issuer: &dyn Signer) -> Result<VerifiedGrant<'a>> {
        let inner = self.inner.sign_grant(issuer)?;
        let selection = Envelope::sign(
            self.agreement.selection(inner.envelope().wire())?,
            issuer,
            &self.root.issuer_key,
        )?;
        Ok(VerifiedGrant {
            inner,
            selection,
            root: self.root,
        })
    }

    pub fn verify_grant(self, grant: &[u8], selection: &[u8]) -> Result<VerifiedGrant<'a>> {
        if grant.len() > MAX_ITEM_BYTES {
            return Err(context::Error::TooLarge.into());
        }
        let selection = verify(
            selection,
            &self.agreement.selection(grant)?,
            &self.root.issuer_key,
            Error::Selection,
        )?;
        Ok(VerifiedGrant {
            inner: self.inner.verify_grant(grant)?,
            selection,
            root: self.root,
        })
    }

    /// Authenticate W for recovery or evidence. No admission or dispatch path.
    pub fn verify_historical_request(self, wire: &[u8]) -> Result<HistoricalRequest<'a>> {
        let [g, s, q, a] = unpack(wire)?;
        let agreement = self.agreement;
        let root = self.root;
        let grant = self.verify_grant(g, s)?;
        verify(
            a,
            &link("confirm", s, q)?,
            &root.command_key,
            Error::Confirmation,
        )?;
        Ok(HistoricalRequest {
            agreement,
            root,
            inner: grant.inner.verify_historical_request(q)?,
            wire: wire.to_vec(),
        })
    }

    /// Authenticate W and check admission bounds. No claim or funding implied.
    pub fn verify_request(
        self,
        wire: &[u8],
        earliest: Duration,
        latest: Duration,
    ) -> Result<AdmittedRequest<'a>> {
        let request = self.verify_historical_request(wire)?;
        request.inner.check_time(earliest, latest)?;
        Ok(AdmittedRequest { request, earliest })
    }
}

/// Authenticated G and S. Exposes bytes, never an unwrapped context verifier.
#[derive(Debug)]
pub struct VerifiedGrant<'a> {
    inner: context::VerifiedGrant<'a>,
    selection: Envelope,
    root: &'a RootGrant,
}

impl VerifiedGrant<'_> {
    pub fn grant(&self) -> &[u8] {
        self.inner.envelope().wire()
    }

    pub fn selection(&self) -> &[u8] {
        self.selection.wire()
    }

    /// Return the exact W to transmit and retain. Admission must verify W.
    pub fn sign_request(self, subject: &dyn Signer) -> Result<Vec<u8>> {
        let request = self.inner.sign_request(subject)?;
        let s = self.selection.wire();
        let q = request.envelope().wire();
        let a = Envelope::sign(link("confirm", s, q)?, subject, &self.root.command_key)?;
        array(vec![
            bytes(request.grant().envelope().wire()),
            bytes(s),
            bytes(q),
            bytes(a.wire()),
        ])
    }
}

/// Authenticated W. This type cannot check dispatch or sign a receipt.
#[derive(Debug)]
pub struct HistoricalRequest<'a> {
    agreement: Agreement<'a>,
    root: &'a RootGrant,
    inner: context::VerifiedRequest<'a>,
    wire: Vec<u8>,
}

impl<'a> HistoricalRequest<'a> {
    pub fn agreement(&self) -> Agreement<'a> {
        self.agreement
    }

    pub fn context(&self) -> &'a ExecutionContext {
        self.inner.context()
    }

    pub fn grant(&self) -> context::GrantRef<'a> {
        self.inner.grant().reference()
    }

    pub fn wire(&self) -> &[u8] {
        &self.wire
    }

    /// Check V against W, the retained actual start and product bytes.
    /// Use independent evidence of admission, start checks and any funding.
    pub fn verify_receipt(
        &self,
        wire: &[u8],
        started_at: u64,
        products: &[&[u8]],
    ) -> Result<VerifiedReceipt> {
        let [r, b] = unpack(wire)?;
        verify(
            b,
            &link("assert", self.wire(), r)?,
            &self.root.executor_key,
            Error::Assertion,
        )?;
        self.inner.verify_receipt(r, started_at, products)?;
        Ok(VerifiedReceipt {
            wire: wire.to_vec(),
            started_at,
        })
    }
}

/// Trusted local paid policy. Check verified funding AND sufficient remaining
/// HTLC time for this exact W, assignment and terms through the latest start.
/// Return false on unknown or stale evidence. Use already available records,
/// without blocking or side effects. Include check latency in the time bounds.
pub trait FundingVerifier {
    fn funded_and_timely(&self, request: &HistoricalRequest<'_>, latest: Duration) -> bool;
}

/// W passed admission. No authorization to skip the durable claim or final check.
#[derive(Debug)]
pub struct AdmittedRequest<'a> {
    request: HistoricalRequest<'a>,
    earliest: Duration,
}

impl<'a> AdmittedRequest<'a> {
    pub fn request(&self) -> &HistoricalRequest<'a> {
        &self.request
    }

    /// Only for the fenced winner. Recheck after all waits, immediately
    /// before starting, with conservative closed Unix time bounds. Execution
    /// only skips the funding verifier entirely. No effect is performed here.
    pub fn check_dispatch(
        self,
        earliest: Duration,
        latest: Duration,
        funding: Option<&dyn FundingVerifier>,
    ) -> Result<Dispatch<'a>> {
        self.request.inner.check_time(earliest, latest)?;
        if latest < self.earliest {
            return Err(context::Error::UncertainTime.into());
        }
        if matches!(self.request.agreement.choice, Choice::Paid { .. })
            && !funding.is_some_and(|f| f.funded_and_timely(&self.request, latest))
        {
            return Err(Error::FundingRequired);
        }
        Ok(Dispatch {
            request: self.request,
            earliest: earliest.max(self.earliest),
            latest,
        })
    }
}

/// Passed the final start checks. Do not queue or reuse.
#[derive(Debug)]
pub struct Dispatch<'a> {
    request: HistoricalRequest<'a>,
    earliest: Duration,
    latest: Duration,
}

impl Dispatch<'_> {
    /// Sign the actual start (whole Unix seconds) and ordered products
    /// under the executor key. Retain the returned V verbatim.
    pub fn sign_receipt(
        self,
        started_at: u64,
        products: &[&[u8]],
        executor: &dyn Signer,
    ) -> Result<VerifiedReceipt> {
        if !(self.earliest.as_secs()..=self.latest.as_secs()).contains(&started_at) {
            return Err(context::Error::UncertainTime.into());
        }
        let receipt = self
            .request
            .inner
            .sign_receipt(started_at, products, executor)?;
        let r = receipt.envelope().wire();
        let assertion = Envelope::sign(
            link("assert", self.request.wire(), r)?,
            executor,
            &self.request.root.executor_key,
        )?;
        Ok(VerifiedReceipt {
            wire: array(vec![bytes(r), bytes(assertion.wire())])?,
            started_at,
        })
    }
}

/// Direct executor assertion only. Never a delivery, acceptance or release decision.
#[derive(Debug)]
pub struct VerifiedReceipt {
    wire: Vec<u8>,
    started_at: u64,
}

impl VerifiedReceipt {
    pub fn wire(&self) -> &[u8] {
        &self.wire
    }

    pub fn started_at(&self) -> u64 {
        self.started_at
    }
}
