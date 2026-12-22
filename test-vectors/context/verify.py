"""Reproduce scrap-context/1 producer bytes and check selected verifier decisions.

Fixed test keys only. This oracle checks a provisioned single-root job against
its authorized bytes. It is not a general CBOR decoder or an execution engine.
"""

import argparse
import json
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import cbor2
import secp256k1

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROFILE = "scrap-context/1"
INPUT = b"archived scene"
OUTPUT = b"preview bytes"
CONFIG = b"scale=2"
KEYS = {
    role: secp256k1.PrivateKey(n.to_bytes(32, "big"), raw=True)
    for n, role in enumerate(("operator", "customer", "worker", "gateway"), 1)
}


def digest(data):
    return sha256(data).digest()


def encode(value):
    return cbor2.dumps(value, canonical=True)


def sign(identity, value):
    protected = encode(value)
    key = KEYS[identity]
    signature = key.ecdsa_serialize(key.ecdsa_sign(protected))
    return encode({"protected": protected, "signature": signature})


def authentic(key, envelope):
    sig = key.ecdsa_deserialize(envelope["signature"])
    return key.ecdsa_verify(envelope["protected"], sig)


def context(external):
    job = {
        "profile": PROFILE,
        "customer": "customer",
        "order_id": "order-17",
        "revision": 2,
        "coordinator": "ops",
        "task_id": "preview",
        "attempt_id": "try-2",
        "predecessor": "try-1",
        "deliverable_ids": ["image"],
        "issuer": "operator",
        "executor": "worker",
        "input_digest": digest(INPUT),
        "operation": "task:execute:preview",
        "recipe_version": "v3",
        "recipient": "receiver",
        "limits": {"start": 105, "deadline": 120, "max_output_bytes": 1024},
        "configuration": {"id": "scale", "revision": 1, "digest": digest(CONFIG)},
    }
    if external:
        job.update(
            order_id="order-18",
            task_id="preview-ext",
            attempt_id="try-4",
            predecessor="try-3",
            deliverable_ids=["image-ext"],
            external_refs=[b"scope-1/ref-42/v2"],
        )
    return job


def produce(job, handle):
    raw = encode(job)
    ref = digest(raw)
    header = {"alg": "ES256K", "typ": "SAT-CAP", "enc": "CBOR"}
    claims = {
        "iss": "operator",
        "sub": "customer",
        "aud": "worker",
        "iat": 100,
        "exp": 120,
        "jti": handle,
        "cap": [job["operation"]],
        "cns": {"time_window": {"start": 105, "end": 120}},
        "cmd_pub": KEYS["customer"].pubkey.serialize(),
    }
    grant = sign("operator", [PROFILE, "grant", ref, header, claims, None])
    request = sign("customer", [PROFILE, "request", ref, digest(grant)])
    receipt = sign(
        "worker",
        [
            PROFILE,
            "receipt",
            ref,
            digest(request),
            "worker",
            "executor",
            110,
            [[job["deliverable_ids"][0], digest(OUTPUT), len(OUTPUT)]],
        ],
    )
    return {"context": raw, "grant": grant, "request": request, "receipt": receipt}


def schema(rule, data):
    with TemporaryDirectory() as tmp:
        cddl = Path(tmp) / "root.cddl"
        cddl.write_text(f"root = {rule}\n" + (ROOT / "schemas/scrap.cddl").read_text())
        path = Path(tmp) / "input.cbor"
        path.write_bytes(data)
        subprocess.run(
            ["cddl", "--ci", "validate", "--cddl", cddl, "--cbor", path],
            stdout=subprocess.DEVNULL,
            check=True,
        )


def decision(expected, assigned_jti, messages, negotiated=PROFILE):
    """Only generated fixture shapes. Keys and expected context come from local policy."""
    if negotiated != PROFILE:
        return "unsupported"
    if not all(
        messages.get(name) for name in ("context", "grant", "request", "receipt")
    ):
        return "missing"
    raw = messages["context"]
    job = cbor2.loads(raw)
    if job.get("profile") != PROFILE:
        return "unsupported"
    if raw != encode(expected):
        return "wrong-assignment"
    ref = digest(raw)
    for kind, identity in (
        ("grant", "operator"),
        ("request", "customer"),
        ("receipt", "worker"),
    ):
        envelope = cbor2.loads(messages[kind])
        if (
            not isinstance(envelope, dict)
            or set(envelope) != {"protected", "signature"}
            or encode(envelope) != messages[kind]
        ):
            return "unsupported"
        if not authentic(KEYS[identity].pubkey, envelope):
            return "bad-signature"
        fields = cbor2.loads(envelope["protected"])
        if not isinstance(fields, list) or fields[:2] != [PROFILE, kind]:
            return "unsupported"
        if len(fields) < 3 or fields[2] is None:
            return "missing"
        if fields[2] != ref:
            return "wrong-context"
        if len(fields) != {"grant": 6, "request": 4, "receipt": 8}[kind]:
            return "unsupported"
        if encode(fields) != envelope["protected"]:
            return "unsupported"
        if kind == "grant":
            _, _, _, header, claims, parent = fields
            # Fixture policy requires the provisioned root and its exact timing.
            if (
                header != {"alg": "ES256K", "typ": "SAT-CAP", "enc": "CBOR"}
                or parent is not None
                or not isinstance(claims, dict)
                or set(claims)
                != {"iss", "sub", "aud", "cmd_pub", "cap", "jti", "iat", "exp", "cns"}
                or encode(claims["cns"])
                != encode({"time_window": {"start": 105, "end": 120}})
                or encode([claims["iat"], claims["exp"]]) != encode([100, 120])
            ):
                return "unsupported"
            key = KEYS["customer"].pubkey.serialize()
            if (
                claims["iss"] != job["issuer"]
                or claims["jti"] != assigned_jti
                or claims["aud"] != job["executor"]
                or claims["sub"] != "customer"
                or claims["cmd_pub"] != key
                or claims["cap"] != [job["operation"]]
            ):
                return "wrong-authority"
            window = claims["cns"]["time_window"]
            start = max(claims["iat"], window["start"], job["limits"]["start"])
            deadline = min(claims["exp"], window["end"], job["limits"]["deadline"])
        elif kind == "request":
            if fields[3] != digest(messages["grant"]):
                return "wrong-grant"
        else:
            _, _, _, request, signer, role, started, outputs = fields
            if request != digest(messages["request"]):
                return "wrong-request"
            if signer != job["executor"] or role != "executor":
                return "wrong-attester"
            if type(started) is not int or not start <= started < deadline:
                return "outside"
            if (
                encode(outputs)
                != encode([[job["deliverable_ids"][0], digest(OUTPUT), len(OUTPUT)]])
                or len(OUTPUT) > job["limits"]["max_output_bytes"]
            ):
                return "wrong-output"
    return "verified-assertion"


def legacy():
    original = json.loads((ROOT / "test-vectors/computed.json").read_text())[
        "capability_token"
    ]
    key = bytes.fromhex(
        original["keys"]["operator"]["public_key_hex"].removeprefix("0x")
    )
    computed = original["computed"]
    grant = {
        "protected": bytes.fromhex(computed["protected_hex"]),
        "signature": bytes.fromhex(computed["protected_signature_der_hex"]),
    }
    assert authentic(secp256k1.PublicKey(key, raw=True), grant)
    assert isinstance(cbor2.loads(grant["protected"]), dict)
    return encode(grant)


def generate():
    keys = {name: key.pubkey.serialize().hex() for name, key in KEYS.items()}
    fixtures = {}
    for name, external in (("ground", False), ("scoped", True)):
        job = context(external)
        messages = produce(job, "grant-" + name)
        schema("execution-context", messages["context"])
        for kind in ("grant", "request", "receipt"):
            schema("context-envelope", messages[kind])
            schema("context-" + kind, cbor2.loads(messages[kind])["protected"])
        assert decision(job, "grant-" + name, messages) == "verified-assertion"
        fixtures[name] = {k: v.hex() for k, v in messages.items()}
        fixtures[name]["context_hash"] = digest(messages["context"]).hex()
    expected = context(True)
    messages = produce(expected, "grant-scoped")
    api = (ROOT / "spec/OPERATOR_API.md").read_text().split("#### 4.6.2", 1)[1]
    selection = json.loads(api.split("```json", 1)[1].split("```", 1)[0])
    assert selection == {
        "context_profile": PROFILE,
        "context_sha256": fixtures["ground"]["context_hash"],
    }
    cases = []

    def case(name, changes, want, negotiated=PROFILE):
        result = decision(expected, "grant-scoped", messages | changes, negotiated)
        assert result == want, (name, result, want)
        cases.append(
            {
                "case": name,
                "replace": {k: v.hex() for k, v in changes.items()},
                "negotiated": negotiated,
                "expect": want,
            }
        )

    for field, value in (
        ("input_digest", digest(b"other scene")),
        ("executor", "other"),
        ("recipient", "other"),
        ("revision", 3),
        ("attempt_id", "try-5"),
        ("predecessor", "try-2"),
        ("deliverable_ids", ["substitute"]),
        ("coordinator", "other"),
        ("order_id", "order-17"),
        ("customer", "other"),
        ("recipe_version", "v4"),
        ("configuration", expected["configuration"] | {"revision": 2}),
        ("operation", "task:execute:other"),
        ("external_refs", [b"scope-1/ref-42/v3"]),
        ("limits", expected["limits"] | {"deadline": 121}),
        ("unexpected", True),
    ):
        case(field, {"context": encode(expected | {field: value})}, "wrong-assignment")
    case(
        "version",
        {"context": encode(expected | {"profile": "scrap-context/2"})},
        "unsupported",
    )
    for kind in ("context", "grant", "request", "receipt"):
        absent = {k: v for k, v in messages.items() if k != kind}
        assert decision(expected, "grant-scoped", absent) == "missing"
        case("missing-" + kind, {kind: b""}, "missing")
    case("fallback", {}, "unsupported", "scrap-attempt/1")
    case(
        "unsigned-metadata",
        {"metadata": encode({"recipient": "other"})},
        "verified-assertion",
    )

    # This worker's direct signature is required for the example agreement.
    # A gateway can truthfully name itself without becoming the worker.
    observation = cbor2.loads(cbor2.loads(messages["receipt"])["protected"])
    observation[4:6] = ["gateway", "gateway"]
    gateway = sign("gateway", observation)
    schema("context-receipt", cbor2.loads(gateway)["protected"])
    assert authentic(KEYS["gateway"].pubkey, cbor2.loads(gateway))
    case("authentic-gateway-direct-required", {"receipt": gateway}, "bad-signature")

    def change(kind, index, value, signer):
        fields = cbor2.loads(cbor2.loads(messages[kind])["protected"])
        fields[index] = value
        return {kind: sign(signer, fields)}

    grant_fields = cbor2.loads(cbor2.loads(messages["grant"])["protected"])
    header, claims = grant_fields[3:5]
    for label, patch, want in (
        ("other-audience", {"aud": "other"}, "wrong-authority"),
        ("other-issuer", {"iss": "other"}, "wrong-authority"),
        ("other-jti", {"jti": "substitute"}, "wrong-authority"),
        ("unexpected-claim", {"extra": 1}, "unsupported"),
        (
            "multi-use",
            {"cns": claims["cns"] | {"rate_limits": {"max_tasks": 2}}},
            "unsupported",
        ),
    ):
        case(label, change("grant", 4, claims | patch, "operator"), want)
    case(
        "unexpected-header",
        change("grant", 3, header | {"extra": 1}, "operator"),
        "unsupported",
    )
    case(
        "legacy-shaped",
        {"grant": sign("operator", {"header": header, "payload": claims})},
        "unsupported",
    )
    case("missing-grant-binding", change("grant", 2, None, "operator"), "missing")
    case("missing-request-binding", change("request", 2, None, "customer"), "missing")
    case("missing-receipt-binding", change("receipt", 2, None, "worker"), "missing")
    case(
        "other-grant", change("request", 3, digest(b"other"), "customer"), "wrong-grant"
    )
    case(
        "other-request",
        change("receipt", 3, digest(b"other"), "worker"),
        "wrong-request",
    )
    case("at-deadline", change("receipt", 6, 120, "worker"), "outside")
    case("incorrect-output", change("receipt", 7, [], "worker"), "wrong-output")
    case(
        "untrusted-gateway", change("receipt", 5, "gateway", "worker"), "wrong-attester"
    )
    case("wrong-key", change("receipt", 5, "executor", "gateway"), "bad-signature")
    # Both jobs have the same executor. A valid signature for one cannot satisfy the other.
    other = bytes.fromhex(fixtures["ground"]["receipt"])
    assert authentic(KEYS["worker"].pubkey, cbor2.loads(other))
    case("valid-receipt-other-job", {"receipt": other}, "wrong-context")
    return {
        "public_keys": keys,
        "jobs": fixtures,
        "expect": "verified-assertion",
        "scoped_cases": cases,
        "legacy_grant": legacy().hex(),
        "legacy_expect": "valid-legacy-only",
    }


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    expected_vectors = HERE / "vectors.json"
    vectors = generate()
    if parser.parse_args().write:
        expected_vectors.write_text(json.dumps(vectors, indent=2) + "\n")
    assert json.loads(expected_vectors.read_text()) == vectors, "vector drift"
    print(
        "Two context jobs, legacy grant and",
        len(vectors["scoped_cases"]),
        "cases passed",
    )
