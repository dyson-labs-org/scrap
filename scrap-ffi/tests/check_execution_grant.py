"""Run the public execution-grant vectors against a compiled C client (Linux)."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main(library):
    ffi = Path(__file__).resolve().parents[1]
    fixture = json.loads((ffi.parent / "test-vectors/execution-grant.json").read_text())
    with tempfile.TemporaryDirectory() as directory:
        exe = Path(directory) / "grant-client"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", ffi / "include",
                        ffi / "tests/grant_client.c", library, f"-Wl,-rpath,{library.parent}",
                        "-o", exe], check=True)
        for case in fixture["decisions"]:
            ctx = fixture | case
            token = fixture["other_grants_hex"][case["grant"]] if "grant" in case else fixture["grant_hex"]
            run = subprocess.run([exe, ctx["issuer"], ctx["audience"], ctx["operation"], str(ctx["now"])],
                                 input=bytes.fromhex(ctx["issuer_key_hex"] + token),
                                 stdout=subprocess.PIPE, check=True)
            c = fixture["verified"]
            expected = ([ctx["issuer"], ctx["audience"], c["subject"], ctx["operation"], c["jti"],
                         c["commander_key_hex"], str(c["valid_from"]), str(c["deadline"])]
                        if case["allow"] else ["denied"])
            if run.stdout.decode().splitlines() != expected:
                raise ValueError(f"C decision or claims differ from fixture: {case['case']}")
        print(f"Compiled C client passed all {len(fixture['decisions'])} decisions")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
