"""Exercise API examples and CDDL roots with cddl 0.10.7, cbor2 and secp256k1."""

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import cbor2
from identity.verify import use_error
from verify import verify_signature

ROOT = Path(__file__).resolve().parents[1]
API = (ROOT / "spec/OPERATOR_API.md").read_text()
SCHEMA = (ROOT / "schemas/scrap.cddl").read_text()


def examples(section):
    text = API.split("#### " + section, 1)[1].split("\n###", 1)[0]
    return [
        json.loads(block)
        for block in re.findall(r"```json\n(.*?)\n```", text, re.DOTALL)
    ]


def validate(rule, data, valid=True):
    with TemporaryDirectory() as tmp:
        schema = Path(tmp) / "check.cddl"
        schema.write_text(f"example = {rule}\n" + SCHEMA)
        message = Path(tmp) / "example.cbor"
        message.write_bytes(data)
        result = subprocess.run(
            ["cddl", "--ci", "validate", "--cddl", schema, "--cbor", message],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != (0 if valid else 1) or (
            not valid and "error validating" not in result.stderr + result.stdout
        ):
            raise AssertionError(result.stderr + result.stdout)


def check_issuance():
    req, res = examples("4.6.1")
    policy = req["constraints"]
    grant = res["token_decoded"]["payload"]
    window = grant["cns"]["time_window"]
    assert req["profile"] == res["profile"] == "scrap-attempt/1"
    assert grant["jti"] == res["token_id"]
    # Time fields are checked separately below. Test the API and grant together.
    api_limits = {
        k: v for k, v in policy.items() if k not in {"valid_from", "valid_until"}
    }
    grant_limits = {k: v for k, v in grant["cns"].items() if k != "time_window"}
    assert use_error({"constraints": api_limits, "cns": grant_limits}) is None
    # CDDL permits extensions structurally. The single-use profile is stricter.
    multi = {"rate_limits": {"max_tasks": 10}}
    validate("constraints", cbor2.dumps(multi))
    assert use_error({"constraints": api_limits, "cns": multi}) == "invalid"
    assert grant["iat"] < window["start"] < window["end"] == grant["exp"]
    for key, bound in [("valid_from", "start"), ("valid_until", "end")]:
        date = datetime.fromisoformat(policy[key])
        assert date.tzinfo and date.timestamp() == window[bound]
    validate("time-window", cbor2.dumps(window))
    record = {
        "customer": "buyer",
        "order_id": "o",
        "revision": 2,
        "coordinator": "ops",
        "task_id": "t",
        "attempt_id": "a2",
        "predecessor": "a1",
        "executor": "backup",
        "deliverable_ids": ["d1", "d2"],
        "iss": grant["iss"],
        "jti": grant["jti"],
    }
    validate("attempt-assignment", cbor2.dumps(record))
    for field in record.keys() - {"predecessor"}:
        incomplete = record.copy()
        del incomplete[field]
        validate("attempt-assignment", cbor2.dumps(incomplete), valid=False)


def check_discovery():
    response, live = examples("4.2.1")
    core, ground = response["profiles"]
    assert core == {"id": "scrap-attempt/1"}
    assert ground["id"] == "scrap-ground/1"
    roles = {item["role"]: item for item in ground["roles"]}
    assert set(roles) == {"smurf-output", "spdf-input", "mps-file-consumer"}
    exchange = json.loads((ROOT / "test-vectors/ccsds/exchange.json").read_text())
    assert ground["agreement"] == exchange["agreement"]
    assert ground["mode"] == exchange["environment"]
    assert ground["id"] == exchange["profile"]
    role = roles[exchange["role"]]
    assert role["edition"] == exchange["edition"]
    assert exchange["subset"] in role["subset"]
    assert role["defaultTimeSystem"] == "UTC"
    assert live["role"] == "mps-mal-provider" and live["role"] not in roles
    assert live["capabilitySet"] == "S.2.1"
    assert set(live["subset"]) == {"getPlanSummaries", "getPlan", "getPlanStatus"}


def check_example_ids(protected):
    def read(name):
        return cbor2.loads((ROOT / "schemas/examples" / (name + ".cbor")).read_bytes())

    parent = read("capability_token")["protected"]
    child = read("delegation_token")["protected"]
    bound = read("bound_task_request")
    assert read("isl_tasklib_message")["payload"] == bound
    paid = cbor2.loads(bound["capability_token"])["protected"]
    assert paid == protected
    seen = {}
    for data in (parent, child, paid):
        validate("protected-content", data)
        grant = cbor2.loads(data)["payload"]
        identity = grant["iss"], grant["jti"]
        assert seen.setdefault(identity, data) == data
    root = cbor2.loads(parent)["payload"]
    delegated = cbor2.loads(child)["payload"]
    assert root["sub"] == delegated["iss"]
    assert root["jti"] == delegated["prf"]
    depth = root["cns"]["max_delegation_depth"]
    assert type(depth) is int and depth == 1


def check_existing_grant():
    vector = json.loads((ROOT / "test-vectors/computed.json").read_text())[
        "capability_token"
    ]
    computed = vector["computed"]
    protected = bytes.fromhex(computed["protected_hex"])
    signature = computed["protected_signature_der_hex"]
    key = vector["keys"]["operator"]["public_key_hex"]
    assert verify_signature(key, protected, signature)
    assert not verify_signature(key, protected + b"\x00", signature)
    check_example_ids(protected)
    validate(
        "capability-token",
        cbor2.dumps({"protected": protected, "signature": bytes.fromhex(signature)}),
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O to enable checks")
    check_issuance()
    check_discovery()
    check_existing_grant()
    print("API examples, assignment, protected grant and negative controls passed")
