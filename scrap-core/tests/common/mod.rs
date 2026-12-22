//! Shared #18 and #19 fixture inputs. Never deploy these keys.
use scrap_core::{context::*, derive_public_key, sha256, KeySigner, PublicKey, TimeWindow};
use serde_json::Value;

pub const INPUT: &[u8] = b"archived scene";
pub const CONFIG: &[u8] = b"scale=2";
pub const PRODUCTS: &[&[u8]] = &[b"preview bytes"];

pub fn secret(n: u8) -> [u8; 32] {
    let mut key = [0; 32];
    key[31] = n;
    key
}

pub fn signer(n: u8) -> KeySigner {
    KeySigner::from_slice(&secret(n)).unwrap()
}
pub fn key(n: u8) -> PublicKey {
    derive_public_key(&secret(n)).unwrap().try_into().unwrap()
}

pub fn raw(v: &Value) -> Vec<u8> {
    hex::decode(v.as_str().unwrap()).unwrap()
}

pub fn job(scoped: bool) -> (ExecutionContext, RootGrant) {
    let assignment = ExecutionContext {
        customer: "customer".into(),
        order_id: if scoped { "order-18" } else { "order-17" }.into(),
        revision: 2,
        coordinator: "ops".into(),
        task_id: if scoped { "preview-ext" } else { "preview" }.into(),
        attempt_id: if scoped { "try-4" } else { "try-2" }.into(),
        predecessor: Some(if scoped { "try-3" } else { "try-1" }.into()),
        deliverable_ids: vec![if scoped { "image-ext" } else { "image" }.into()],
        issuer: "operator".into(),
        executor: "worker".into(),
        recipient: "receiver".into(),
        input_digest: sha256(INPUT),
        operation: "task:execute:preview".into(),
        recipe_version: "v3".into(),
        limits: Limits {
            start: 105,
            deadline: 120,
            max_output_bytes: 1024,
        },
        configuration: Some(Configuration {
            id: "scale".into(),
            revision: 1,
            digest: sha256(CONFIG),
        }),
        external_refs: if scoped {
            vec![b"scope-1/ref-42/v2".to_vec()]
        } else {
            vec![]
        },
    };
    let grant = RootGrant {
        jti: if scoped {
            "grant-scoped"
        } else {
            "grant-ground"
        }
        .into(),
        subject: "customer".into(),
        issued_at: 100,
        expires: 120,
        window: Some(TimeWindow {
            start: 105,
            end: 120,
        }),
        issuer_key: key(1),
        command_key: key(2),
        executor_key: key(3),
    };
    (assignment, grant)
}
