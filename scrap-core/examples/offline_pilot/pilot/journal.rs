//! One exclusive local owner, one immutable order revision and deliverable.
//! Persist each transition before releasing its effects. Abort on any I/O error.
use super::{
    exchange::{digest, Assignment, Role, CUTOFF},
    Result,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    fs::{File, OpenOptions},
    io::Write,
    path::Path,
};

pub fn store(path: &Path, bytes: &[u8]) -> Result<()> {
    let mut file = OpenOptions::new().create_new(true).write(true).open(path)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    #[cfg(unix)]
    File::open(path.parent().unwrap())?.sync_all()?;
    Ok(())
}

pub fn snapshot(path: &Path, value: &impl Serialize) -> Result<()> {
    store(path, &serde_json::to_vec_pretty(value)?)
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Claim {
    pub attempt: String,
    pub authority: String,
    pub assignment: Value,
    pub context_sha256: Option<String>,
    pub request_sha256: Option<String>,
}

#[derive(Serialize, Deserialize, Debug)]
pub struct Attempt {
    pub claim: Claim,
    pub possible_dispatch: bool,
    pub observed_start: Option<u64>,
    pub interrupted: bool,
    pub fenced: bool,
    pub acknowledgment: Option<Value>,
}

#[derive(Debug, Serialize, Deserialize, Default)]
pub struct Journal {
    pub attempts: Vec<Attempt>,
    pub events: Vec<Value>,
    pub accepted: Option<Value>,
    pub transfers: usize,
    pub dispatches: usize,
    pub duplicates: usize,
}

// Administrative permissions supplied independently by the simulated trusted
// operator. Both name the exact proposed assignment, including source and worker.
#[derive(Serialize, Clone, PartialEq)]
pub struct Approval {
    by: String,
    scope: String,
}

impl Approval {
    pub fn new(by: Role, job: &Assignment) -> Self {
        Self {
            by: by.id(),
            scope: digest(&serde_json::to_vec(&job.record(false)).expect("fixture assignment")),
        }
    }
}

#[derive(Clone, Serialize)]
pub struct Permissions {
    pub release: Option<Approval>,
    pub provider: Option<Approval>,
    pub repeatable: bool,
    pub replacements: usize,
}

impl Permissions {
    pub fn both(job: &Assignment) -> Self {
        Self {
            release: Some(Approval::new(Role::Owner, job)),
            provider: Some(Approval::new(Role::Provider, job)),
            repeatable: true,
            replacements: 1,
        }
    }
}

impl Journal {
    pub fn permit(&self, job: &Assignment, policy: &Permissions) -> Result<()> {
        if policy.release != Some(Approval::new(Role::Owner, job)) {
            return Err("missing input release".into());
        }
        if policy.provider != Some(Approval::new(Role::Provider, job)) {
            return Err("missing provider permission".into());
        }
        if job.worker == Role::A && self.attempts.is_empty() && job.job.predecessor.is_none() {
            return Ok(());
        }
        if job.worker != Role::B || !policy.repeatable || policy.replacements < 1 {
            return Err("replacement not authorized".into());
        }
        let [a] = self.attempts.as_slice() else {
            return Err("expected one predecessor".into());
        };
        if Some(&a.claim.attempt) != job.job.predecessor.as_ref()
            || !a.possible_dispatch
            || !a.interrupted
            || !a.fenced
            || a.acknowledgment.is_some()
            || self.accepted.is_some()
        {
            return Err("need fenced, unresolved predecessor".into());
        }
        Ok(())
    }

    // The only source of A's fence is the durable, consumed claim under this
    // exclusive dispatch owner. It prevents another start, never undoes one.
    pub fn fence(&mut self, path: &Path) -> Result<()> {
        let [a] = self.attempts.as_mut_slice() else {
            return Err("no unique primary".into());
        };
        if !a.interrupted || !a.possible_dispatch {
            return Err("no interrupted claim".into());
        }
        a.fenced = true;
        self.events.push(json!({"at":110,"fence":a.claim.attempt,"basis":"exclusive owner blocks further starts"}));
        snapshot(&path.join("fence.json"), self)
    }

    pub fn lookup(&self, claim: &Claim) -> Result<Option<&Attempt>> {
        for saved in &self.attempts {
            if saved.claim.attempt == claim.attempt || saved.claim.authority == claim.authority {
                if saved.claim != *claim {
                    return Err("attempt or grant conflict".into());
                }
                return Ok(Some(saved));
            }
        }
        Ok(None)
    }

    pub fn claim(&mut self, path: &Path, claim: Claim) -> Result<()> {
        if self.lookup(&claim)?.is_some() {
            return Err("already claimed".into());
        }
        self.attempts.push(Attempt {
            claim,
            possible_dispatch: false,
            observed_start: None,
            interrupted: false,
            fenced: false,
            acknowledgment: None,
        });
        snapshot(&path.join("pending.json"), self)
    }

    pub fn possible_dispatch(&mut self, path: &Path) -> Result<()> {
        let a = self.attempts.last_mut().ok_or("missing claim")?;
        if a.possible_dispatch || a.fenced {
            return Err("start blocked".into());
        }
        a.possible_dispatch = true;
        snapshot(&path.join("possible-dispatch.json"), self)
    }

    pub fn acknowledge(
        &mut self,
        attempt: &str,
        at: u64,
        receipt: Option<String>,
        product: &[u8],
    ) -> Result<()> {
        if at >= CUTOFF {
            return Err("receipt cutoff".into());
        }
        let saved = self
            .attempts
            .iter_mut()
            .find(|a| a.claim.attempt == attempt)
            .ok_or("no claim")?;
        let evidence = json!({"by":Role::Receiver.id(),"attempt":attempt,"receipt_sha256":receipt,
            "output_sha256":digest(product),"output_bytes":product.len()});
        let decision = match &saved.acknowledgment {
            Some(previous) if previous == &evidence => {
                self.duplicates += 1;
                "duplicate ignored"
            }
            Some(_) => return Err("conflicting receipt".into()),
            None => {
                saved.acknowledgment = Some(evidence);
                if self.accepted.is_some() {
                    "late candidate retained"
                } else {
                    "acknowledged"
                }
            }
        };
        self.events
            .push(json!({"at":at,"attempt":attempt,"receiver":decision}));
        Ok(())
    }

    pub fn accept(&mut self, by: Role, attempt: &str, at: u64) -> Result<()> {
        if by != Role::Buyer {
            return Err("unauthorized buyer".into());
        }
        if self.accepted.is_some() {
            return Err("deliverable already accepted".into());
        }
        let ack = self
            .attempts
            .iter()
            .find(|a| a.claim.attempt == attempt)
            .and_then(|a| a.acknowledgment.as_ref())
            .ok_or("unacknowledged")?;
        self.accepted = Some(
            json!({"by":by.id(),"at":at,"choice":ack,"quality":"simulated buyer approves preview"}),
        );
        Ok(())
    }
}
