pub mod exchange;
pub mod image;
pub mod journal;
pub(crate) mod report;

use exchange::{assignment, digest, identities, Assignment, Request, Role, CUTOFF, TERMS};
use image::{preview, scene, RECIPE};
use journal::{snapshot, store, Claim, Journal, Permissions};
use serde_json::{json, Value};
use std::{fs, path::Path, time::Instant};

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

pub struct Run<'a> {
    pub path: &'a Path,
    source: &'a [u8],
    scrap: bool,
    primary: Assignment,
    backup: Assignment,
}

impl<'a> Run<'a> {
    pub fn new(path: &'a Path, source: &'a [u8], scrap: bool) -> Self {
        Self {
            path,
            source,
            scrap,
            primary: assignment(Role::A, source),
            backup: assignment(Role::B, source),
        }
    }

    fn pinned(&self, worker: Role) -> &Assignment {
        match worker {
            Role::A => &self.primary,
            Role::B => &self.backup,
            _ => unreachable!("fixture roster"),
        }
    }

    fn claim(&self, job: &Assignment, request: Option<&Request>) -> Claim {
        Claim {
            attempt: job.job.attempt_id.clone(),
            authority: if self.scrap {
                job.root.jti.clone()
            } else {
                format!("local-{}", job.job.executor)
            },
            assignment: job.record(self.scrap),
            context_sha256: request.map(|r| digest(&r.c)),
            request_sha256: request.map(|r| digest(&r.w)),
        }
    }

    // The same attempt ID can appear in another simulation. Require the
    // entire saved order history to match this run's independent pins.
    fn check_history(&self, journal: &Journal) -> Result<()> {
        let mut pins = [&self.primary, &self.backup].into_iter();
        for saved in &journal.attempts {
            let expected = self.claim(pins.next().ok_or("unexpected attempt")?, None);
            if saved.claim.attempt != expected.attempt
                || saved.claim.authority != expected.authority
                || saved.claim.assignment != expected.assignment
            {
                return Err("saved assignment differs from pinned order".into());
            }
        }
        Ok(())
    }

    // Simulated trusted local assignment and policy are frozen for this
    // synchronous operation. Neither a proposal nor a timeout grants access.
    pub fn execute(
        &self,
        journal: &mut Journal,
        worker: Role,
        policy: &Permissions,
        at: u64,
    ) -> Result<()> {
        self.check_history(journal)?;
        let job = self.pinned(worker);
        let transfers = journal.transfers;
        let dispatches = journal.dispatches;
        if let Err(reason) = journal.permit(job, policy) {
            journal.events.push(
                json!({"at":at,"proposal":job.job.attempt_id,"permissions":policy,
                "denied":reason.to_string(),"transfers":journal.transfers-transfers,
                "dispatches":journal.dispatches-dispatches}),
            );
            return Err(reason);
        }
        if at != job.root.issued_at {
            return Err("unexpected issuance time".into());
        }
        let path = self.path.join(worker.id());
        fs::create_dir(&path)?;
        snapshot(&path.join("assignment.json"), &job.record(self.scrap))?;
        let request = if self.scrap {
            let req = job.authorize(self.source)?;
            store(&path.join("C.cbor"), &req.c)?;
            store(&path.join("W.cbor"), &req.w)?;
            Some(req)
        } else {
            None
        };

        // Actual copy across the simulated transfer boundary.
        let input = self.source.to_vec();
        journal.transfers += 1;
        if digest(&input) != hex::encode(job.job.input_digest) {
            return Err("transfer mismatch".into());
        }
        let admitted = request.as_ref().map(|r| job.admit(&input, r)).transpose()?;
        if !(at..job.root.expires).contains(&job.admitted_at) {
            return Err("local admission expired".into());
        }
        journal.events.push(
            json!({"at":at,"authorized":job.job.attempt_id,"permissions":policy,
            "transferred_bytes":input.len(),"admitted":job.admitted_at}),
        );
        journal.claim(&path, self.claim(job, request.as_ref()))?;
        journal.possible_dispatch(&path)?;
        if !(job.admitted_at..job.root.expires).contains(&job.started_at) {
            return Err("local dispatch expired".into());
        }
        let dispatch = admitted.map(|a| job.dispatch(a)).transpose()?;
        journal.dispatches += 1;
        let product = preview(&input);
        journal
            .attempts
            .last_mut()
            .ok_or("missing claim")?
            .observed_start = Some(job.started_at);
        if let Some(start) = dispatch {
            store(&path.join("V.cbor"), &job.sign(start, &product)?)?;
        }
        store(&path.join("preview.bmp"), &product)?;
        journal
            .events
            .push(json!({"at":job.started_at,"dispatched":job.job.attempt_id}));
        snapshot(&path.join("started.json"), journal)
    }

    pub fn receive(&self, journal: &mut Journal, worker: Role, at: u64) -> Result<()> {
        self.check_history(journal)?;
        let job = self.pinned(worker);
        let path = self.path.join(worker.id());
        let product = fs::read(path.join("preview.bmp"))?;
        let request = if self.scrap {
            Some(Request {
                c: fs::read(path.join("C.cbor"))?,
                w: fs::read(path.join("W.cbor"))?,
            })
        } else {
            None
        };
        let saved = journal
            .lookup(&self.claim(job, request.as_ref()))?
            .ok_or("no original assignment")?;
        if !saved.possible_dispatch
            || saved.observed_start != Some(job.started_at)
            || at < job.started_at
        {
            return Err("missing start evidence".into());
        }
        let receipt = if let Some(req) = request {
            let wire = fs::read(path.join("V.cbor"))?;
            job.verify(self.source, &req, &wire, &product)?;
            Some(digest(&wire))
        } else {
            None
        };
        // Both receivers can afford a local reference calculation for this tiny
        // deterministic recipe. This independent check is outside SCRAP.
        if product != preview(self.source) {
            return Err("unexpected preview".into());
        }
        journal.events.push(
            json!({"at":at,"attempt":job.job.attempt_id,"matches_reference":true,
            "verified_executor_assertion":receipt.as_ref().map(|_|true)}),
        );
        journal.acknowledge(&job.job.attempt_id, at, receipt, &product)
    }

    fn scenario(&self) -> Result<Value> {
        let mut journal = Journal::default();
        let requested_at = self.primary.root.issued_at;
        let interrupted_at = 106;
        let accepted_at = 133;
        let start = Instant::now();

        self.execute(
            &mut journal,
            Role::A,
            &Permissions::both(&self.primary),
            requested_at,
        )?;
        // Keep A's completed product and assertion at its worker until after
        // restart. The coordinator observes only a missing response.
        let interrupt = Instant::now();
        journal.attempts[0].interrupted = true;
        journal.events.push(
            json!({"at":interrupted_at,"return_interrupted":"attempt-A","outcome":"unknown"}),
        );
        snapshot(&self.path.join("interrupted.json"), &journal)?;

        let backup = &self.backup;
        let policy = Permissions::both(backup);
        journal.fence(self.path)?;
        for (at, proposal, reason) in [
            (
                112,
                Permissions {
                    release: None,
                    ..policy.clone()
                },
                "missing input release",
            ),
            (
                116,
                Permissions {
                    provider: None,
                    ..policy.clone()
                },
                "missing provider permission",
            ),
        ] {
            let denied = self.execute(&mut journal, Role::B, &proposal, at);
            if denied.err().map(|e| e.to_string()).as_deref() != Some(reason)
                || journal.transfers != 1
                || journal.dispatches != 1
                || self.path.join("B").exists()
            {
                return Err("unexpected transfer or authorization".into());
            }
        }
        self.execute(&mut journal, Role::B, &policy, backup.root.issued_at)?;
        self.receive(&mut journal, Role::B, 132)?;
        journal.accept(Role::Buyer, &backup.job.attempt_id, accepted_at)?;
        let checkpoint = self.path.join("receiver.json");
        snapshot(&checkpoint, &journal)?;
        let accepted = Instant::now();
        drop(journal);
        let mut restored: Journal = serde_json::from_slice(&fs::read(checkpoint)?)?;
        restored
            .events
            .push(json!({"at":134,"receiver":"restarted from receiver.json"}));
        for at in [135, 136] {
            self.receive(&mut restored, Role::A, at)?;
            snapshot(&self.path.join(format!("receiver-{at}.json")), &restored)?;
        }
        if restored
            .accepted
            .as_ref()
            .is_none_or(|a| a["choice"]["attempt"] != backup.job.attempt_id)
            || restored.duplicates != 1
            || restored.attempts.len() != 2
        {
            return Err("reconciliation failed".into());
        }
        Ok(json!({
            "processing_attempts":restored.dispatches, "accepted_count":usize::from(restored.accepted.is_some()),
            "duplicate_returns":restored.duplicates, "late_candidates":restored.attempts.iter().filter(|a|a.interrupted && a.acknowledgment.is_some()).count(),
            "simulated_seconds":{"to_accept":accepted_at-requested_at,"to_recover":accepted_at-interrupted_at},
            "elapsed_us":{"to_accept":accepted.duration_since(start).as_micros(),"to_recover":accepted.duration_since(interrupt).as_micros()},
            "external_payment_actions":0,"settlement_effects":0,
            "journal":restored
        }))
    }
}

pub fn run(path: &Path) -> Result<Value> {
    fs::create_dir(path)?;
    let source = scene();
    store(&path.join("source.bmp"), &source)?;
    store(&path.join("recipe.txt"), RECIPE)?;
    store(&path.join("terms.txt"), TERMS)?;
    let baseline = path.join("baseline");
    fs::create_dir(&baseline)?;
    let local = Run::new(&baseline, &source, false).scenario()?;
    let scrap = Run::new(path, &source, true).scenario()?;
    let evidence = json!({
        "digests":"SHA-256 hex over original bytes","scope":"Synthetic ground processing. No mission, schedule, RF, command, handover or payment records.",
        "trust":"Simulated local approvals, clock, custody, buyer and receiver. SCRAP authenticates issuer, requester and executor assertions only.",
        "test_public_keys":identities(),"input":"source.bmp","recipe":"recipe.txt",
        "receipt_cutoff_exclusive":CUTOFF,"terms":"terms.txt",
        "baseline":local,"execution_only":scrap
    });
    snapshot(&path.join("trace.json"), &evidence)?;
    store(
        &path.join("index.html"),
        report::render(path, &evidence)?.as_bytes(),
    )?;
    Ok(evidence)
}
