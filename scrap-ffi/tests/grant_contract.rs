//! Compile a real C caller and give it the same grants and context as Rust.
#![cfg(target_os = "linux")]

use scrap_core::{
    derive_public_key, encode_capability_token, verify_execution_grant, CapabilityTokenBuilder,
    Constraints, GrantContext, PublicKey,
};
use std::{
    env,
    io::Write,
    process::{Command, Stdio},
};

#[test]
fn rust_and_compiled_c_agree() {
    let dir = tempfile::tempdir().unwrap();
    let exe = dir.path().join("grant-client");
    let deps = env::current_exe().unwrap().parent().unwrap().to_owned();
    assert!(Command::new("cc")
        .args([
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Iinclude",
            "tests/grant_client.c"
        ])
        .arg("-L")
        .arg(&deps)
        .arg(format!("-Wl,-rpath,{}", deps.display()))
        .args(["-lscrap_ffi", "-o"])
        .arg(&exe)
        .status()
        .unwrap()
        .success());

    let f: serde_json::Value =
        serde_json::from_str(include_str!("../../test-vectors/execution-grant.json")).unwrap();
    let bytes = hex::decode(f["grant_hex"].as_str().unwrap()).unwrap();
    let key: PublicKey = hex::decode(f["issuer_key_hex"].as_str().unwrap())
        .unwrap()
        .try_into()
        .unwrap();
    let ctx = GrantContext {
        issuer_key: &key,
        issuer: f["issuer"].as_str().unwrap(),
        audience: f["audience"].as_str().unwrap(),
        operation: f["operation"].as_str().unwrap(),
        now: f["now"].as_u64().unwrap(),
    };
    let check = |bytes: &[u8], ctx: &GrantContext, allowed| {
        let rust = verify_execution_grant(bytes, ctx);
        assert_eq!(rust.is_ok(), allowed, "{rust:?}");
        let expected = rust.map_or_else(
            |_| "denied\n".to_owned(),
            |grant| {
                let c = grant.claims();
                format!(
                    "{}\n{}\n{}\n{}\n{}\n{}\n{}\n{}\n",
                    c.issuer,
                    c.audience,
                    c.subject,
                    c.operation,
                    c.jti,
                    hex::encode(c.commander_key),
                    c.valid_from,
                    c.deadline
                )
            },
        );
        let mut child = Command::new(&exe)
            .args([ctx.issuer, ctx.audience, ctx.operation])
            .arg(ctx.now.to_string())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut stdin = child.stdin.take().unwrap();
        stdin.write_all(ctx.issuer_key).unwrap();
        stdin.write_all(bytes).unwrap();
        drop(stdin);
        let result = child.wait_with_output().unwrap();
        assert!(result.status.success());
        assert_eq!(String::from_utf8(result.stdout).unwrap(), expected);
    };
    let start = f["verified"]["valid_from"].as_u64().unwrap();
    let end = f["verified"]["deadline"].as_u64().unwrap();
    check(&bytes, &ctx, true);
    check(
        &bytes,
        &GrantContext {
            audience: "EXAMPLE-SAT-B",
            ..ctx
        },
        false,
    );
    check(
        &bytes,
        &GrantContext {
            issuer: "OTHER",
            ..ctx
        },
        false,
    );
    check(
        &bytes,
        &GrantContext {
            operation: "cmd:compute:other",
            ..ctx
        },
        false,
    );
    let other = derive_public_key(&[3; 32]).unwrap().try_into().unwrap();
    check(
        &bytes,
        &GrantContext {
            issuer_key: &other,
            ..ctx
        },
        false,
    );
    for (now, allowed) in [
        (0, false),
        (start - 1, false),
        (start, true),
        (end - 1, true),
        (end, false),
        (end + 1, false),
    ] {
        check(&bytes, &GrantContext { now, ..ctx }, allowed);
    }

    let root = || {
        CapabilityTokenBuilder::new(
            ctx.issuer.into(),
            "subject".into(),
            ctx.audience.into(),
            "order-2".into(),
            vec![ctx.operation.into()],
        )
        .valid_for(start, 60)
        .command_key(derive_public_key(&[2; 32]).unwrap())
    };
    let wire = |builder: CapabilityTokenBuilder| {
        encode_capability_token(&builder.sign(&[1; 32]).unwrap()).unwrap()
    };
    let ordinary = wire(root());
    check(&ordinary, &ctx, true);
    // Token exp alone, without a time_window, is also an exclusive boundary.
    check(
        &ordinary,
        &GrantContext {
            now: end - 1,
            ..ctx
        },
        true,
    );
    check(&ordinary, &GrantContext { now: end, ..ctx }, false);
    check(
        &ordinary,
        &GrantContext {
            now: end + 1,
            ..ctx
        },
        false,
    );
    check(
        &wire(root().delegated_from("parent".into()).chain_depth(1)),
        &ctx,
        false,
    );
    check(
        &wire(root().with_constraints(Constraints {
            max_area_km2: Some(5),
            ..Default::default()
        })),
        &ctx,
        false,
    );
}
