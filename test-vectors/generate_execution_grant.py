"""Regenerate execution-grant.json with the dependencies used by generate.py."""
import json
from pathlib import Path

import cbor2
from generate import TestKeys, sign_message


def vector():
    # Public fixture keys. Never provision them on a device.
    operator = TestKeys.generate("01" * 32)
    customer = TestKeys.generate("02" * 32)
    issuer, audience, subject = "EXAMPLE-OPERATOR", "EXAMPLE-SAT-A", "EXAMPLE-CUSTOMER"
    operation, jti = "cmd:compute:sha_digest", "example-order-001"
    start, end = 1_800_000_000, 1_800_000_060
    payload = {
        "iss": issuer, "sub": subject, "aud": audience, "iat": start - 10,
        "exp": end + 10, "jti": jti, "cap": [operation],
        "cmd_pub": bytes.fromhex(customer.public_key_hex[2:]),
        "cns": {"time_window": {"start": start, "end": end}},
    }
    protected = cbor2.dumps({"header": {"alg": "ES256K", "typ": "SAT-CAP"},
                             "payload": payload}, canonical=True)
    grant = cbor2.dumps({"protected": protected, "signature": sign_message(operator.private_key_hex, protected)})

    # Same application signing message as the operator/executor reference.
    # The zero payment fields represent its free test service.
    payment_hash = bytes(32)
    request = cbor2.dumps({
        "capability_token": grant, "payment_hash": payment_hash, "payment_amount_msat": 0,
        "htlc_timeout_blocks": 0, "binding_sig": sign_message(customer.private_key_hex, jti.encode() + payment_hash),
    })
    data = b"hello"
    message = cbor2.dumps(["SCRAP-reference/task/v1", list(request), operation, list(data)])
    return {
        "issuer": issuer, "issuer_key_hex": operator.public_key_hex[2:], "audience": audience,
        "operation": operation, "now": start + 1, "grant_hex": grant.hex(),
        "verified": {"subject": subject, "jti": jti, "commander_key_hex": customer.public_key_hex[2:],
                     "valid_from": start, "deadline": end},
        "command": {"bound_request_hex": request.hex(), "input_hex": data.hex(),
                    "signature_der_hex": sign_message(customer.private_key_hex, message).hex()},
    }


if __name__ == "__main__":
    Path(__file__).with_name("execution-grant.json").write_bytes((json.dumps(vector(), indent=2) + "\n").encode())
