"""Check reviewed fixture expectations against direct Rust and C11 clients."""

import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

from fixtures import HERE, V1, canonical, claim, expand, inventory

ROOT = HERE.parents[1]
CODES = {
    "OK": 0,
    "UNSUPPORTED": -102,
    "MISSING_TERMS": -103,
    "MALFORMED": -104,
    "SELECTION": -105,
    "ASSERTION": -107,
    "FUNDING": -108,
    "CONTEXT": -112,
    "INPUT": -113,
    "CONFIGURATION": -114,
    "SIGNATURE": -115,
    "WRONG_RECEIPT": -118,
    "EARLY": -119,
    "EXPIRED": -120,
    "UNCERTAIN": -121,
    "PRODUCTS": -122,
}
HEX_FIELDS = {
    "payment",
    "output",
    "message",
    "key",
    "signature",
    "input_digest",
    "configuration_digest",
    "issuer_key",
    "command_key",
    "executor_key",
    "terms",
    "payment_hash",
    "context",
    "input",
    "configuration",
    "grant",
    "selection",
    "request",
    "receipt",
    "products",
    "external_refs",
}


def c_string(data):
    return '"' + "".join(f"\\x{b:02x}" for b in data) + '"'


def c_value(key, value):
    """Translate one typed record to C11 initializers. Never interpolate fixture text as code."""
    if value is None:
        return "{NULL,0}"
    if isinstance(value, dict):
        if not all(re.fullmatch(r"[a-z_]+", k) for k in value):
            raise ValueError("bad field name")
        return "{" + ",\n".join(f".{k}={c_value(k, v)}" for k, v in value.items()) + "}"
    if type(value) is int and 0 <= value < 2**64:
        return f"UINT64_C({value})"
    if key in ("admission", "dispatch"):
        start, end = value
        return (
            "{" + ",".join(f"{{{n // 10**9},{n % 10**9}}}" for n in (start, end)) + "}"
        )
    if isinstance(value, list):
        if not value:
            return "{NULL,0}"
        return (
            "{(const scrap_view_v1_t[]){"
            + ",".join(c_value(key, x) for x in value)
            + "},"
            + str(len(value))
            + "}"
        )
    if key == "mode":
        return {
            "execution-only": "SCRAP_PROFILE_EXECUTION_ONLY",
            "paid": "SCRAP_PROFILE_PAID",
        }[value]
    if key == "operation" and value in {
        "BIND",
        "GRANT",
        "ADMIT",
        "DISPATCH",
        "HISTORY",
        "RECEIPT",
    }:
        return "SCRAP_PROFILE_" + value
    data = bytes.fromhex(value) if key in HEX_FIELDS else value.encode()
    # C11 limits portable string literals to 4095 bytes. Pilot BMP inputs are larger.
    if len(data) > 1024:
        lines = [",".join(map(str, data[i : i + 24])) for i in range(0, len(data), 24)]
        return "{(const uint8_t[]){" + ",\n".join(lines) + "}," + str(len(data)) + "}"
    return "{(const uint8_t *)" + c_string(data) + "," + str(len(data)) + "}"


def c_fixture(row):
    call = dict(row["call"])
    if call["operation"] in {"PROOF", "BINDING"}:
        del call["operation"]
        jti = c_string(call.pop("jti").encode())
        return "{.legacy={.jti=" + jti + "," + c_value("", call)[1:] + "}"
    fields = {"call": call}
    if "funding" in row:
        fields["funding"] = row["funding"]
    return c_value("", fields)


def application(row):
    # Both keys index the same saved record in this single-record model.
    current = claim(row["call"])
    prior = row["prior"]
    if not any(current[k] == prior[k] for k in ("attempt", "grant")):
        raise ValueError("prior record shares neither lookup key")
    return "recover" if current == prior else "conflict"


def compare(records):
    rows = list(records)
    if not rows:
        raise ValueError("empty fixture suite")
    target = (ROOT / os.environ.get("CARGO_TARGET_DIR", "target")).resolve() / "release"
    build = ["cargo", "build", "--offline", "--locked", "--release"]
    subprocess.run(
        [*build, "-p", "scrap-core", "--example", "execution_fixtures"],
        cwd=ROOT,
        check=True,
    )
    subprocess.run([*build, "-p", "scrap-ffi", "--lib"], cwd=ROOT, check=True)
    inputs = [
        {k: v for k, v in row.items() if k in {"call", "funding"}} for row in rows
    ]
    rust = subprocess.check_output(
        [target / "examples/execution_fixtures"],
        input="".join(canonical(x) + "\n" for x in inputs),
        text=True,
    )
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / "inputs.h").write_text(
            "".join(
                f'_Static_assert(SCRAP_PROFILE_{key} == {code}, "ABI result drift");\n'
                for key, code in CODES.items()
            )
            + "static const fixture_t fixtures[]={\n"
            + ",\n".join(map(c_fixture, inputs))
            + "\n};\n"
        )
        exe = directory / "client"
        subprocess.run(
            [
                os.environ.get("CC", "cc"),
                "-std=c11",
                "-pedantic",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                ROOT / "scrap-ffi/include",
                "-I",
                directory,
                HERE / "client.c",
                target / "libscrap_ffi.so",
                f"-Wl,-rpath,{target}",
                "-o",
                exe,
            ],
            check=True,
        )
        c = subprocess.check_output([exe], text=True)
    for row, actual, code in zip(rows, rust.splitlines(), c.splitlines(), strict=True):
        name, expected = row["id"], row["expect"]
        if actual != expected or int(code) != CODES[expected]:
            raise ValueError(
                f"{name}: expected {expected} ({CODES[expected]}), Rust {actual}, C {code}"
            )
        result = ""
        if "prior" in row:
            result = application(row)
            if actual != "OK" or result != row["application"]:
                raise ValueError(
                    f"{name}: application expected {row['application']}, got {result}"
                )
        print(f"{name} {actual} {code} {result}".rstrip())
    print(f"{len(rows)} Rust/C decisions matched published expectations")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        "--write", action="store_true", help="regenerate input inventory only"
    )
    options.add_argument(
        "--export", action="store_true", help="emit complete JSONL fixtures to stdout"
    )
    args = parser.parse_args()
    rows = list(expand())
    path = V1 / "inputs.sha256"
    if args.write:
        path.write_text(inventory(rows))
    elif path.read_text() != inventory(rows):
        raise ValueError("fixture input drift: inspect changes before regenerating v1")
    elif args.export:
        for row in rows:
            print(canonical(row))
    else:
        compare(rows)


if __name__ == "__main__":
    main()
