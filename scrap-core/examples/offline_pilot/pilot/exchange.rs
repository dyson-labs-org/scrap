//! Independently provisioned assignments. Never derive expected policy from W or V.
use super::{image::RECIPE, Result};
use scrap_core::{
    context::{Configuration, ExecutionContext, Limits, RootGrant},
    derive_public_key,
    mode::{self, Agreement, Choice, REQUIRED},
    sha256, KeySigner, PublicKey,
};
use serde_json::{json, Value};
use std::time::Duration;

pub const TERMS: &[u8] = b"estuary-v1: execution-only; repeatable offline preview; one fenced replacement with owner release and provider permission; receive before 140; buyer chooses one acknowledged preview";
pub const CUTOFF: u64 = 140;

// Public test identities. Only issuer, requester and executors sign SCRAP
// messages. Administrative identities represent trusted local observations.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    Requester = 1,
    Owner,
    Issuer,
    A,
    B,
    Receiver,
    Buyer,
    Provider,
}

impl Role {
    fn signer(self) -> KeySigner {
        KeySigner::from_slice(&[self as u8; 32]).expect("fixture key")
    }

    fn key(self) -> PublicKey {
        derive_public_key(&[self as u8; 32])
            .unwrap()
            .try_into()
            .unwrap()
    }

    pub fn id(self) -> String {
        format!("{self:?}")
    }
}

pub fn identities() -> Value {
    use Role::*;
    [Requester, Owner, Issuer, A, B, Receiver, Buyer, Provider]
        .into_iter()
        .map(|r| (r.id(), Value::from(hex::encode(r.key()))))
        .collect()
}

#[derive(Clone)]
pub struct Assignment {
    pub job: ExecutionContext,
    pub root: RootGrant,
    pub worker: Role,
    pub admitted_at: u64,
    pub started_at: u64,
}

pub fn assignment(worker: Role, source: &[u8]) -> Assignment {
    let (issued_at, predecessor) = match worker {
        Role::A => (100, None),
        Role::B => (120, Some("attempt-A".into())),
        _ => unreachable!("fixed roster"),
    };
    let job = ExecutionContext {
        customer: Role::Requester.id(),
        order_id: "delta-07".into(),
        revision: 2,
        coordinator: "ground".into(),
        task_id: "reduce-2".into(),
        attempt_id: format!("attempt-{worker:?}"),
        predecessor,
        deliverable_ids: vec!["preview-2".into()],
        issuer: Role::Issuer.id(),
        executor: worker.id(),
        recipient: Role::Receiver.id(),
        input_digest: sha256(source),
        operation: "task:execute:preview".into(),
        recipe_version: "box-v1".into(),
        limits: Limits {
            start: 100,
            deadline: 135,
            max_output_bytes: 10000,
        },
        configuration: Some(Configuration {
            id: "box".into(),
            revision: 1,
            digest: sha256(RECIPE),
        }),
        external_refs: vec![],
    };
    let root = RootGrant {
        jti: format!("grant-{worker:?}"),
        subject: job.customer.clone(),
        issued_at,
        expires: issued_at + 10,
        window: None,
        issuer_key: Role::Issuer.key(),
        command_key: Role::Requester.key(),
        executor_key: worker.key(),
    };
    Assignment {
        job,
        root,
        worker,
        admitted_at: issued_at + 1,
        started_at: issued_at + 2,
    }
}

pub fn digest(bytes: &[u8]) -> String {
    hex::encode(sha256(bytes))
}

fn checked<T>(outcome: std::result::Result<T, mode::Error>) -> Result<T> {
    outcome.map_err(|e| format!("SCRAP: {e:?}").into())
}

impl Assignment {
    pub fn record(&self, scrap: bool) -> Value {
        let j = &self.job;
        let r = &self.root;
        let c = j.configuration.as_ref().unwrap();
        let root = scrap.then(|| json!({
            "subject":r.subject, "jti":r.jti, "issued_at":r.issued_at, "expires":r.expires, "window":null,
            "issuer_key":hex::encode(r.issuer_key), "command_key":hex::encode(r.command_key),
            "executor_key":hex::encode(r.executor_key)
        }));
        json!({
            "job":{
                "customer":j.customer, "order_id":j.order_id, "revision":j.revision,
                "coordinator":j.coordinator, "task_id":j.task_id, "attempt_id":j.attempt_id,
                "predecessor":j.predecessor, "deliverable_ids":j.deliverable_ids,
                "issuer":j.issuer, "executor":j.executor, "recipient":j.recipient,
                "input_digest":hex::encode(j.input_digest), "operation":j.operation, "recipe_version":j.recipe_version,
                "limits":{"start":j.limits.start,"deadline":j.limits.deadline,"max_output_bytes":j.limits.max_output_bytes},
                "configuration":{"id":c.id,"revision":c.revision,"digest":hex::encode(c.digest)},
                "external_refs":[]
            },
            "root":root, "admitted_at": self.admitted_at, "started_at":self.started_at,
            "local_authority":[r.issued_at,r.expires], "terms_digest":digest(TERMS)
        })
    }

    fn bind(&self, context: &[u8], input: &[u8]) -> Result<mode::Binding<'_>> {
        checked(
            Agreement {
                required: REQUIRED,
                supported: &["execution-only"],
                terms: TERMS,
                choice: Choice::ExecutionOnly,
            }
            .bind(&self.job, &self.root, context, input, Some(RECIPE)),
        )
    }

    pub fn authorize(&self, input: &[u8]) -> Result<Request> {
        let c = self.job.encode().map_err(|e| format!("context: {e:?}"))?;
        let issued = checked(self.bind(&c, input)?.sign_grant(&Role::Issuer.signer()))?;
        let grant = checked(
            self.bind(&c, input)?
                .verify_grant(issued.grant(), issued.selection()),
        )?;
        let w = checked(grant.sign_request(&Role::Requester.signer()))?;
        Ok(Request { c, w })
    }

    pub fn admit(&self, input: &[u8], request: &Request) -> Result<mode::AdmittedRequest<'_>> {
        let now = Duration::from_secs(self.admitted_at);
        checked(
            self.bind(&request.c, input)?
                .verify_request(&request.w, now, now),
        )
    }

    pub fn dispatch<'a>(&self, admitted: mode::AdmittedRequest<'a>) -> Result<mode::Dispatch<'a>> {
        let now = Duration::from_secs(self.started_at);
        checked(admitted.check_dispatch(now, now, None))
    }

    pub fn sign(&self, start: mode::Dispatch<'_>, product: &[u8]) -> Result<Vec<u8>> {
        Ok(
            checked(start.sign_receipt(self.started_at, &[product], &self.worker.signer()))?
                .wire()
                .to_vec(),
        )
    }

    pub fn verify(
        &self,
        input: &[u8],
        request: &Request,
        receipt: &[u8],
        product: &[u8],
    ) -> Result<()> {
        let history = checked(
            self.bind(&request.c, input)?
                .verify_historical_request(&request.w),
        )?;
        checked(history.verify_receipt(receipt, self.started_at, &[product]))?;
        Ok(())
    }
}

pub struct Request {
    pub c: Vec<u8>,
    pub w: Vec<u8>,
}
