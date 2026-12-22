"""Expand reviewed v1 cases into independent public inputs. No verifier calls."""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
V1 = HERE / "v1"
VERSION = "scrap-execution-fixtures/1"


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def parts(w):
    """Read four definite byte strings in the pinned #9 requests, without re-encoding."""
    data = bytes.fromhex(w)
    if data[0] != 0x84:
        raise ValueError("expected mode-request")
    pos = 1
    result = []
    for _ in range(4):
        width = {0x58: 1, 0x59: 2}[data[pos]]
        pos += 1
        size = int.from_bytes(data[pos : pos + width], "big")
        pos += width
        result.append(data[pos : pos + size].hex())
        pos += size
    if pos != len(data):
        raise ValueError("inconsistent mode-request length")
    return result


def legacy(computed, op, changes):
    proof = op == "PROOF"
    vector = computed["execution_proof" if proof else "payment_binding"]
    key = vector["keys"]["executor" if proof else "requester"]
    source, expected = vector["input"], vector["computed"]
    jti = source["task_jti"]
    payment = source["payment_hash_hex"].removeprefix("0x")
    output = source["output_hash_hex"].removeprefix("0x") if proof else None
    timestamp = source.get("execution_timestamp", 0)
    prefix = "proof" if proof else "binding"
    message = jti.encode() + bytes.fromhex(payment)
    if proof:
        message += bytes.fromhex(output) + timestamp.to_bytes(8, "big")
    if (
        message.hex() != expected[prefix + "_preimage_hex"]
        or digest(message) != expected[prefix + "_hash_hex"]
    ):
        raise ValueError("legacy preimage or digest drift")
    if changes.pop("change_output", False):
        output = "00" * 32
        message = (
            jti.encode()
            + bytes.fromhex(payment + output)
            + timestamp.to_bytes(8, "big")
        )
    return {
        "operation": op,
        "jti": jti,
        "payment": payment,
        "output": output,
        "timestamp": timestamp,
        "message": message.hex(),
        "key": key["public_key_hex"].removeprefix("0x"),
        "signature": expected[
            "signature_der_hex" if proof else "binding_signature_der_hex"
        ],
    }


def profile(name, op, changes, sources, profiles):
    contexts, modes, computed = sources
    paid = name == "paid"
    m = modes[name]
    base = contexts["jobs"]["scoped" if paid else "ground"]
    g, selection, q, _ = parts(m["request"])
    if (g, q) != (base["grant"], base["request"]):
        raise ValueError("mode and context chains disagree")
    keys = contexts["public_keys"]
    source, config = b"archived scene", b"scale=2"
    assignment = {
        "customer": "customer",
        "order_id": "order-18" if paid else "order-17",
        "revision": changes.pop("revision", 2),
        "coordinator": "ops",
        "task_id": "preview-ext" if paid else "preview",
        "attempt_id": "try-4" if paid else "try-2",
        "predecessor": "try-3" if paid else "try-1",
        "deliverable_ids": ["image-ext" if paid else "image"],
        "issuer": "operator",
        "executor": "worker",
        "recipient": changes.pop("recipient", "receiver"),
        "input_digest": digest(source),
        "operation": "task:execute:preview",
        "recipe_version": "v3",
        "start": 105,
        "deadline": 120,
        "max_output_bytes": 1024,
        "configuration_id": "scale",
        "configuration_revision": 1,
        "configuration_digest": digest(config),
        "external_refs": [b"scope-1/ref-42/v2".hex()] if paid else [],
    }
    root = {
        "jti": "grant-scoped" if paid else "grant-ground",
        "subject": "customer",
        "issued_at": 100,
        "expires": 120,
        "has_window": 1,
        "window_start": 105,
        "window_end": 120,
        "issuer_key": keys["operator"],
        "command_key": keys["customer"],
        "executor_key": keys["worker"],
    }
    required = list(profiles)
    if "require" in changes:
        required.append(changes.pop("require"))
    agreement = {
        "required": required,
        "supported": changes.pop("supported", ["execution-only", "paid"]),
        "terms": m["terms"],
        "mode": changes.pop("choice", name),
    }
    if agreement["mode"] == "paid":
        agreement.update(
            payment_hash=digest(b"test payment secret"),
            amount_msat=3500,
            timeout_blocks=144,
        )
    if "terms" in changes:
        agreement["terms"] = changes.pop("terms")
    call = {
        "operation": op,
        "assignment": assignment,
        "root": root,
        "agreement": agreement,
        "context": base["context"],
        "input": source.hex(),
        "configuration": config.hex(),
        "grant": g,
        "selection": selection,
        "request": m["request"],
        "receipt": m["receipt"],
        "products": [b"preview bytes".hex()],
        "started_at": 110,
        "admission": [105000000000] * 2,
        "dispatch": [110000000000] * 2,
    }
    if "replace_context" in changes:
        key = changes.pop("replace_context")
        case = next(c for c in contexts["scoped_cases"] if c["case"] == key)
        call["context"] = case["replace"]["context"]
    if changes.pop("alter_signature", False):
        # The final byte of the pinned V belongs to B's DER signature.
        receipt = bytearray.fromhex(call["receipt"])
        receipt[-1] ^= 1
        call["receipt"] = receipt.hex()
    if changes.pop("other_receipt", False):
        call["receipt"] = modes["execution-only"]["receipt"]
    if changes.pop("bare_request", False):
        call["request"] = q
    if changes.pop("legacy_proof", False):
        call["request"] = computed["execution_proof"]["computed"]["proof_preimage_hex"]
    for field in (
        "admission",
        "dispatch",
        "started_at",
        "input",
        "configuration",
        "context",
        "request",
        "receipt",
        "products",
    ):
        if field in changes:
            call[field] = changes.pop(field)
    return call


def claim(call):
    """Only the two lookup keys and a byte fingerprint for the replay illustration."""
    a = call["assignment"]
    return {
        "customer": a["customer"],
        "attempt": [a["coordinator"], a["attempt_id"]],
        "grant": [a["issuer"], call["root"]["jti"]],
        "request_sha256": digest(bytes.fromhex(call["request"])),
    }


def expand():
    manifest = json.loads((V1 / "cases.json").read_text())
    if manifest["version"] != VERSION:
        raise ValueError("unsupported fixture version")
    sources = [
        json.loads((HERE.parent / f).read_text())
        for f in ("context/vectors.json", "mode/vectors.json", "computed.json")
    ]
    seen = set()
    for case_id, name, op, changes, expected, *app in manifest["cases"]:
        if case_id in seen or name not in {"legacy", "execution-only", "paid"}:
            raise ValueError(case_id)
        seen.add(case_id)
        row = {"id": case_id, "version": VERSION, "example": name, "expect": expected}
        for key in ("metadata", "review_at"):
            if key in changes:
                row[key] = changes.pop(key)
        if name == "legacy":
            row["call"] = legacy(sources[2], op, changes)
        else:
            row["call"] = profile(name, op, changes, sources, manifest["profiles"])
            if name == "paid" and changes.pop("funded", True):
                row["funding"] = {
                    "request": sources[1]["paid"]["request"],
                    "latest_ns": 110000000000,
                }
        if "prior" in changes:
            previous = claim(row["call"])
            kind = changes.pop("prior")
            if kind == "other-grant":
                previous["grant"][-1] = "old-grant"
            elif kind == "other-attempt":
                previous["attempt"][-1] = "old-attempt"
            elif kind == "other-customer":
                previous["customer"] = "other"
                previous["grant"][-1] = "old-grant"
            elif kind not in ("same", "other-request"):
                raise ValueError(kind)
            if kind != "same":
                previous["request_sha256"] = digest(b"earlier stored request")
            row["prior"] = previous
            (row["application"],) = app
        elif app:
            raise ValueError("application decision without prior claim")
        if changes:
            raise ValueError(f"unused changes in {case_id}: {changes}")
        yield row


def canonical(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


def inventory(rows):
    # Commit inputs only. Deliberately let verdict-only edits reach both verifiers.
    lines = []
    for row in rows:
        inputs = {k: v for k, v in row.items() if k not in {"expect", "application"}}
        lines.append(digest(canonical(inputs).encode()) + "  " + row["id"] + "\n")
    return "".join(lines)
