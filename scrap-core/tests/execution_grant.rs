use ciborium::value::Value;
use scrap_core::{
    decode, decode_capability_token, decode_task_request, encode, encode_capability_token,
    sign_message, verify_execution_grant, verify_signature, GrantContext, PublicKey,
};

const VECTOR: &str = include_str!("../../test-vectors/execution-grant.json");
const TEST_OPERATOR: [u8; 32] = [1; 32];

fn bytes(v: &serde_json::Value) -> Vec<u8> {
    hex::decode(v.as_str().unwrap()).unwrap()
}

#[test]
fn published_order_authenticates_both_signers_and_rechecks_dispatch_time() {
    let f: serde_json::Value = serde_json::from_str(VECTOR).unwrap();
    let cmd = &f["command"];
    let expected = &f["verified"];
    let key: PublicKey = bytes(&f["issuer_key_hex"]).try_into().unwrap();
    let ctx = GrantContext {
        issuer: f["issuer"].as_str().unwrap(),
        issuer_key: &key,
        audience: f["audience"].as_str().unwrap(),
        operation: f["operation"].as_str().unwrap(),
        now: f["now"].as_u64().unwrap(),
    };
    let request_bytes = bytes(&cmd["bound_request_hex"]);
    let request = decode_task_request(&request_bytes).unwrap();
    assert_eq!(request.capability_token, bytes(&f["grant_hex"]));
    let grant = verify_execution_grant(&request.capability_token, &ctx).unwrap();
    let claims = grant.claims();
    assert_eq!(
        (&*claims.issuer, &*claims.audience, &*claims.operation),
        (ctx.issuer, ctx.audience, ctx.operation)
    );
    assert_eq!(claims.subject, expected["subject"]);
    assert_eq!(claims.jti, expected["jti"]);
    assert_eq!(
        hex::encode(claims.commander_key),
        expected["commander_key_hex"]
    );
    assert_eq!(claims.valid_from, expected["valid_from"].as_u64().unwrap());
    assert_eq!(claims.deadline, expected["deadline"].as_u64().unwrap());

    // Verify the reference's free-service binding and the actual command bytes.
    assert_eq!(request.payment_hash, [0; 32]);
    assert_eq!(
        (request.payment_amount_msat, request.htlc_timeout_blocks),
        (0, 0)
    );
    let binding = [claims.jti.as_bytes(), &request.payment_hash].concat();
    assert!(verify_signature(&claims.commander_key, &binding, &request.binding_sig).unwrap());
    let message = |input: &[u8]| {
        encode(&(
            "SCRAP-reference/task/v1",
            &request_bytes,
            &claims.operation,
            input,
        ))
        .unwrap()
    };
    let signature = bytes(&cmd["signature_der_hex"]);
    assert!(verify_signature(
        &claims.commander_key,
        &message(&bytes(&cmd["input_hex"])),
        &signature
    )
    .unwrap());
    assert!(!verify_signature(
        &claims.commander_key,
        &message(b"different input"),
        &signature
    )
    .unwrap());
    assert!(grant.check_time(claims.valid_from).is_ok());
    assert!(grant.check_time(claims.deadline - 1).is_ok());
    assert!(grant.check_time(claims.deadline).is_err());
    assert!(grant.check_time(claims.valid_from - 1).is_err());
}

fn member<'a>(v: &'a mut Value, field: &str) -> &'a mut Value {
    &mut v
        .as_map_mut()
        .unwrap()
        .iter_mut()
        .find(|(k, _)| k.as_text() == Some(field))
        .unwrap()
        .1
}

#[test]
fn rejects_ambiguous_or_unsupported_signed_grants() {
    let f: serde_json::Value = serde_json::from_str(VECTOR).unwrap();
    let key = bytes(&f["issuer_key_hex"]).try_into().unwrap();
    let ctx = GrantContext {
        issuer: "EXAMPLE-OPERATOR",
        audience: "EXAMPLE-SAT-A",
        operation: "cmd:compute:sha_digest",
        issuer_key: &key,
        now: 1_800_000_001,
    };
    let token = decode_capability_token(&bytes(&f["grant_hex"])).unwrap();
    let check = |edit: fn(&mut Value)| {
        let mut token = token.clone();
        let mut content = decode(&token.protected).unwrap();
        edit(&mut content);
        token.protected = encode(&content).unwrap();
        token.signature = sign_message(&TEST_OPERATOR, &token.protected).unwrap();
        verify_execution_grant(&encode_capability_token(&token).unwrap(), &ctx)
    };
    assert!(check(|_| {}).is_ok());
    assert!(check(|c| *member(member(c, "header"), "alg") = "unknown".into()).is_err());
    assert!(check(|c| member(c, "payload")
        .as_map_mut()
        .unwrap()
        .push(("prf".into(), "parent".into())))
    .is_err());
    assert!(check(|c| member(member(c, "payload"), "cns")
        .as_map_mut()
        .unwrap()
        .push(("new_limit".into(), 1.into())))
    .is_err());
    assert!(check(|c| member(c, "payload")
        .as_map_mut()
        .unwrap()
        .push(("aud".into(), "EXAMPLE-SAT-A".into())))
    .is_err());
    assert!(
        check(|c| *member(member(c, "payload"), "cmd_pub") = Value::Bytes(vec![0; 33])).is_err()
    );
    assert!(check(
        |c| *member(member(c, "payload"), "cap") = Value::Array(vec!["cmd:compute:*".into()])
    )
    .is_err());
    let mut trailing = bytes(&f["grant_hex"]);
    trailing.push(0);
    assert!(verify_execution_grant(&trailing, &ctx).is_err());
}
