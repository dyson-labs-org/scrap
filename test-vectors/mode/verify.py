"""Fixed #9 assignments, signed byte examples and policy decisions. No runtime I/O."""

import argparse
import json
import sys
from pathlib import Path

import cbor2

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from context.verify import (
    KEYS,
    authentic,
    context,
    decision,
    digest,
    encode,
    schema,
    sign,
)
from verify_profiles import examples, validate

PROFILE = "scrap-mode/1"
REQUIRED = ("scrap-attempt/1", "scrap-context/1", PROFILE)
OFFLINE = ["execution-only"]
PAID = ["paid", digest(b"test payment secret"), 3500, 144]
TERMS = {"execution-only": b"preview service v1", "paid": b"paid preview v1"}
JOBS = json.loads((HERE.parent / "context/vectors.json").read_text())["jobs"]


def selection(grant, terms, choice):
    return [PROFILE, "select", digest(grant), digest(terms), choice]


def confirmation(selected, request):
    return [PROFILE, "confirm", digest(selected), digest(request)]


def assertion(wire, receipt):
    return [PROFILE, "assert", digest(wire), digest(receipt)]


def issue(name, choice, terms):
    job = JOBS[name]
    g, q, r = (bytes.fromhex(job[k]) for k in ("grant", "request", "receipt"))
    s = sign("operator", selection(g, terms, choice))
    a = sign("customer", confirmation(s, q))
    w = encode([g, s, q, a])
    b = sign("worker", assertion(w, r))
    return w, encode([r, b])


def matches(raw, signer, expected):
    env = cbor2.loads(raw)
    return (
        isinstance(env, dict)
        and set(env) == {"protected", "signature"}
        and encode(env) == raw
        and isinstance(env["signature"], bytes)
        and 8 <= len(env["signature"]) <= 72
        and isinstance(env["protected"], bytes)
        and authentic(KEYS[signer].pubkey, env)
        and env["protected"] == encode(expected)
    )


def items(raw, count):
    parts = cbor2.loads(raw)
    if not (
        isinstance(parts, list)
        and len(parts) == count
        and encode(parts) == raw
        and all(isinstance(x, bytes) and x for x in parts)
    ):
        raise ValueError("unexpected shape")
    return parts


def check(name, wire, evidence, *, required=REQUIRED, supported=None, funded=False):
    """Expected modes and terms come from trusted fixtures, never the wire."""
    expected = OFFLINE if name == "ground" else PAID
    mode = expected[0]
    if (
        not isinstance(required, (tuple, list))
        or len(required) != len(REQUIRED)
        or not all(isinstance(profile, str) for profile in required)
        or set(required) != set(REQUIRED)
        or not isinstance(supported, (tuple, list))
        or not all(isinstance(item, str) and item for item in supported)
        or mode not in supported
    ):
        return "unsupported"
    try:
        g, s, q, a = items(wire, 4)
        if not matches(s, "operator", selection(g, TERMS[mode], expected)):
            return "selection"
        if not matches(a, "customer", confirmation(s, q)):
            return "confirmation"
        r, b = items(evidence, 2)
        if not matches(b, "worker", assertion(wire, r)):
            return "assertion"
        messages = {
            "context": bytes.fromhex(JOBS[name]["context"]),
            "grant": g,
            "request": q,
            "receipt": r,
        }
        result = decision(context(name == "scoped"), "grant-" + name, messages)
        if result != "verified-assertion":
            return result
        if mode == "paid" and funded is not True:
            return "hold"
        return result
    # secp256k1.ecdsa_deserialize raises AssertionError for malformed DER
    # in both the outer mode signatures and the nested context envelopes.
    except (AssertionError, ValueError, TypeError, cbor2.CBORDecodeError, KeyError):
        return "malformed"


def legacy_shapes():
    examples_dir = HERE.parents[1] / "schemas/examples"
    for name in ("bound-task-request", "execution-proof", "dispute-message"):
        schema(name, (examples_dir / (name.replace("-", "_") + ".cbor")).read_bytes())
    # Shape only. Fee signature coverage and release policy belong to the agreement.
    record = {
        "recognized_transaction": True,
        "fee_bps": 100,
        "fee_amount": {"amount": 1, "currency": "SAT"},
        "settlement_record_hash": digest(b"settlement example"),
        "fee_mode": "accrued",
        "fee_status": "disputed",
    }
    record["signatures"] = [cbor2.loads(sign("customer", record))["signature"]]
    schema("fee-bearing-settlement-record", encode(record))


def generate():
    (profiles,) = examples("4.2.2")
    modes = profiles[-1]["modes"]
    assert tuple(p["id"] for p in profiles) == REQUIRED
    assert modes == ["execution-only", "paid"]
    (api,) = examples("4.6.3")
    assert api == {
        "mode_profile": PROFILE,
        "service_mode": OFFLINE[0],
        "terms_sha256": digest(TERMS[OFFLINE[0]]).hex(),
    }
    legacy_shapes()
    for amount, timeout in ((1, 1), (2**64 - 1, 2**32 - 1)):
        schema("service-choice", encode(["paid", PAID[1], amount, timeout]))
    result = {}
    cases = []
    for name, choice in (("ground", OFFLINE), ("scoped", PAID)):
        mode = choice[0]
        terms = TERMS[mode]
        w, v = issue(name, choice, terms)
        g, s, q, a = items(w, 4)
        r, b = items(v, 2)
        schema("mode-request", w)
        schema("mode-receipt", v)
        for root, raw in (("selection", s), ("confirmation", a), ("assertion", b)):
            schema("context-envelope", raw)
            schema("mode-" + root, cbor2.loads(raw)["protected"])
        result[mode] = {
            "job": name,
            "terms": terms.hex(),
            "request": w.hex(),
            "receipt": v.hex(),
        }

        def test(label, want, wire=w, receipt=v, mode=mode, name=name, **policy):
            trusted = {"supported": [mode], "funded": mode == "paid"} | policy
            got = check(name, wire, receipt, **trusted)
            assert got == want, (label, got, want)
            cases.append({"case": label, "mode": mode, "expect": want, **policy})

        test("exact", "verified-assertion")
        test("reordered", "verified-assertion", required=list(reversed(REQUIRED)))
        test("duplicate", "unsupported", required=list(REQUIRED) + [PROFILE])
        test("missing-profiles", "unsupported", required=None)
        test("nested-profile", "unsupported", required=[*REQUIRED[:2], [PROFILE]])
        test("string-support", "unsupported", supported=mode)
        test("nested-support", "unsupported", supported=[mode, []])
        test("missing-support", "unsupported", supported=None)
        test("no-peer-support", "unsupported", supported=[])
        test(
            "wrong-peer-mode", "unsupported", supported=[m for m in modes if m != mode]
        )
        test("mandatory-unknown", "unsupported", required=list(REQUIRED) + ["future/1"])
        test("downgrade", "unsupported", required=list(REQUIRED[:2]))
        test("stripped", "malformed", q, r)
        test("missing-selection", "malformed", encode([g, q, a]))
        test("trailing", "malformed", w + b"\x00")

        # Re-sign dependent envelopes so malformed inner DER reaches the verifier.
        def bad_der(raw):
            return encode(cbor2.loads(raw) | {"signature": b"12345678"})

        test("malformed-selection", "malformed", encode([g, bad_der(s), q, a]))
        test("malformed-confirmation", "malformed", encode([g, s, q, bad_der(a)]))
        test("malformed-assertion", "malformed", receipt=encode([r, bad_der(b)]))
        for kind in ("grant", "request", "receipt"):
            grant = bad_der(g) if kind == "grant" else g
            request = bad_der(q) if kind == "request" else q
            receipt = bad_der(r) if kind == "receipt" else r
            selected = sign("operator", selection(grant, terms, choice))
            confirmed = sign("customer", confirmation(selected, request))
            wire = encode([grant, selected, request, confirmed])
            asserted = sign("worker", assertion(wire, receipt))
            test("malformed-" + kind, "malformed", wire, encode([receipt, asserted]))
        test("wrong-terms", "selection", *issue(name, choice, b"other"))
        test(
            "other-mode",
            "selection",
            *issue(name, PAID if choice == OFFLINE else OFFLINE, terms),
        )
        test("unknown-mode", "selection", *issue(name, ["v2"], terms))
        test(
            "wrong-issuer",
            "selection",
            encode([g, sign("customer", selection(g, terms, choice)), q, a]),
        )
        test("wrong-grant", "selection", encode([g + b"x", s, q, a]))
        test(
            "wrong-subject",
            "confirmation",
            encode([g, s, q, sign("operator", confirmation(s, q))]),
        )
        test("wrong-request", "confirmation", encode([g, s, q + b"x", a]))
        test(
            "wrong-worker",
            "assertion",
            receipt=encode([r, sign("gateway", assertion(w, r))]),
        )
        test(
            "wrong-link",
            "assertion",
            receipt=encode([r, sign("worker", assertion(w + b"x", r))]),
        )
        fields = cbor2.loads(cbor2.loads(r)["protected"])
        for at, want in (
            (104, "outside"),
            (105, "verified-assertion"),
            (119, "verified-assertion"),
            (120, "outside"),
        ):
            fields[6] = at
            changed = sign("worker", fields)
            test(
                "start-" + str(at),
                want,
                receipt=encode([changed, sign("worker", assertion(w, changed))]),
            )
        if mode == "paid":
            test("missing-funding", "hold", funded=False)
            test("invalid-funding-status", "hold", funded="unknown")
            for i, field in enumerate(("hash", "amount", "timeout"), 1):
                test(
                    "changed-" + field,
                    "selection",
                    *issue(
                        name,
                        PAID[:i] + [digest(b"x") if i == 1 else 1] + PAID[i + 1 :],
                        terms,
                    ),
                )
            malformed = [
                ["paid"],
                PAID[:3],
                ["paid", b"", 1, 1],
                PAID[:2] + [0, 144],
                PAID[:2] + [True, 144],
                PAID[:3] + [0],
                PAID[:3] + [2**32],
            ]
        else:
            malformed = [OFFLINE + [None], OFFLINE + [bytes(32)], OFFLINE + PAID[1:]]
        for index, invalid in enumerate(malformed):
            validate("service-choice", encode(invalid), valid=False)
            test(
                "invalid-choice-" + str(index),
                "selection",
                *issue(name, invalid, terms),
            )
    result["cases"] = cases
    return result


def settlement():
    # Illustrative paid terms requiring recipient acknowledgment and buyer acceptance.
    required = {
        "terms",
        "funded",
        "verified-assertion",
        "recipient-ack",
        "buyer-acceptance",
        "release-checks",
    }

    def eligible(mode, observations):
        return mode == "paid" and required <= observations

    assert eligible("paid", required)
    assert not eligible("execution-only", required)
    for record in (
        "service-request",
        "scheduled-package",
        "planning-response",
        "released-plan",
        "gateway-observation",
    ):
        assert not eligible("paid", {record})
        for missing in required:
            assert not eligible("paid", required - {missing} | {record})


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    target = HERE / "vectors.json"
    vectors = generate()
    settlement()
    if parser.parse_args().write:
        target.write_text(json.dumps(vectors, indent=2) + "\n")
    assert json.loads(target.read_text()) == vectors, "vector drift"
    print(len(vectors["cases"]), "mode cases and 37 settlement decisions passed")
