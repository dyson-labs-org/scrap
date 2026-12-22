"""Run the two public C examples and compare profile decisions with direct Rust."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

FFI = Path(__file__).resolve().parents[1]
ROOT = FFI.parent
VECTORS = ROOT / "test-vectors"


def compile_client(source, directory, library):
    exe = directory / source
    subprocess.run(
        [
            os.environ.get("CC", "cc"),
            "-std=c11",
            "-pedantic",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            FFI / "include",
            "-I",
            directory,
            FFI / "examples" / f"{source}.c",
            library,
            f"-Wl,-rpath,{library.parent}",
            "-o",
            exe,
        ],
        check=True,
    )
    return exe


def check_vectors(vectors):
    contexts = json.loads((VECTORS / "context/vectors.json").read_text())
    modes = json.loads((VECTORS / "mode/vectors.json").read_text())
    for prefix, mode in [("offline", "execution-only"), ("paid", "paid")]:
        exchange = modes[mode]
        job = contexts["jobs"][exchange["job"]]
        for record, fields in [
            (job, ("context", "grant")),
            (exchange, ("terms", "request", "receipt")),
        ]:
            for field in fields:
                key = f"{prefix}_{field}"
                if vectors[key] != bytes.fromhex(record[field]):
                    raise ValueError(f"Rust example disagrees with published {key}")


def main():
    target = (ROOT / os.environ.get("CARGO_TARGET_DIR", "target")).resolve()
    build = ["cargo", "build", "--release", "--locked", "--offline", "-p", "scrap-ffi"]
    subprocess.run(
        [*build, "--lib", "--example", "profile_reference"], cwd=ROOT, check=True
    )
    release = target / "release"
    library = (release / "libscrap_ffi.so").resolve(strict=True)
    reference = subprocess.check_output(
        [release / "examples/profile_reference"], text=True
    )
    vectors = {}
    decisions = []
    for line in reference.splitlines():
        if line.startswith("case "):
            decisions.append(line)
        else:
            _, name, data = line.split()
            vectors[name] = bytes.fromhex(data)
    check_vectors(vectors)

    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        # The C compiler sees only public bytes. It gets no Rust decisions.
        with (directory / "profile_vectors.h").open("w") as header:
            for name, data in vectors.items():
                print(f"static const uint8_t {name}[] = {{", file=header)
                for offset in range(0, len(data), 16):
                    print(
                        "".join(f"{b}," for b in data[offset : offset + 16]),
                        file=header,
                    )
                print("};", file=header)
        token = compile_client("example", directory, library)
        if "Token is VALID" not in subprocess.check_output([token], text=True):
            raise ValueError("Token example did not validate its signed token")
        client = compile_client("profiles", directory, library)
        actual = subprocess.check_output([client], text=True)
        print(actual, end="")
        if actual.splitlines() != decisions:
            raise ValueError(f"Expected Rust decisions {decisions}")
        print(f"Token example, ABI checks and {len(decisions)} C/Rust decisions passed")


if __name__ == "__main__":
    main()
