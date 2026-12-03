"""Exercise the documented customer journey over real HTTP, including restarts.

Run after building with cargo. Uses the Python standard library and temporary
identities, journals, ports and input. Both services are stopped on every exit.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    args = parser.parse_args()
    binary = str(args.binary.resolve(strict=True))
    processes = []
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with tempfile.TemporaryDirectory(prefix="scrap-reference-") as temporary:
        root = Path(temporary)
        identities = root / "identities"
        input_file = root / "input.bin"
        input_file.write_bytes(b"A customer's first SCRAP task.\n")

        def run(*arguments, expected=0):
            result = subprocess.run([binary, *map(str, arguments)], capture_output=True,
                                    text=True, timeout=30, creationflags=flags)
            if result.returncode != expected:
                raise AssertionError(result.stdout + result.stderr)
            return result

        with (root / "servers.log").open("w+") as log:
            def start(role, port):
                process = subprocess.Popen(
                    [binary, role, "--config", str(identities / f"{role}.json"),
                     "--bind", f"127.0.0.1:{port}"], stdout=log, stderr=log,
                    creationflags=flags)
                processes.append(process)
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        log.seek(0)
                        raise AssertionError(log.read())
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            return process
                    except OSError:
                        time.sleep(0.05)
                raise AssertionError(f"{role} did not start")

            try:
                run("init", identities)
                operator_port, executor_port = free_port(), free_port()
                operator_url = f"http://127.0.0.1:{operator_port}"
                executor_url = f"http://127.0.0.1:{executor_port}"
                operator = start("operator", operator_port)
                executor = start("executor", executor_port)
                customer = identities / "client.json"
                task_dir = root / "first-task"
                run("prepare", "--config", customer, "--input", input_file, "--directory", task_dir)
                submit = ("run", "--config", customer, "--directory", task_dir,
                          "--operator-url", operator_url, "--executor-url", executor_url)
                print(run(*submit).stdout.strip())
                original = (task_dir / "receipt.json").read_bytes()
                stop(operator)
                stop(executor)
                executor = start("executor", executor_port)
                run(*submit)
                assert (task_dir / "receipt.json").read_bytes() == original

                task = json.loads((task_dir / "task.json").read_text())
                task["input"] = "dGFtcGVyZWQ="
                request = urllib.request.Request(executor_url + "/tasks",
                    data=json.dumps(task).encode(), headers={"Content-Type": "application/json"})
                try:
                    urllib.request.urlopen(request, timeout=5)
                    raise AssertionError("altered task was accepted")
                except urllib.error.HTTPError as error:
                    assert error.code == 400
                    assert json.load(error)["error"]["code"] == "invalid_task_signature"

                stop(executor)
                run("verify", "--config", customer, "--directory", task_dir)
                with sqlite3.connect(identities / "executor.db") as conn:
                    assert conn.execute("SELECT state,COUNT(*) FROM tasks GROUP BY state").fetchall() == [("DONE", 1)]

                # Exercise an existing operator workflow through its local approval command.
                config_path = identities / "operator.json"
                config = json.loads(config_path.read_text())
                config["require_approval_record"] = True
                config_path.write_text(json.dumps(config))
                operator = start("operator", operator_port)
                executor = start("executor", executor_port)
                review_dir = root / "reviewed-task"
                run("prepare", "--config", customer, "--input", input_file, "--directory", review_dir)
                reviewed_submit = ("run", "--config", customer, "--directory", review_dir,
                                   "--operator-url", operator_url, "--executor-url", executor_url)
                refused = run(*reviewed_submit, expected=1)
                assert "operator_review_required" in refused.stderr
                assert not (review_dir / "task.json").exists()
                run("approve", "--config", config_path, "--request", review_dir / "request.json")
                run(*reviewed_submit)
                run("verify", "--config", customer, "--directory", review_dir)
                print("PASS: discovery, authorization, execution, restart replay, offline verification, tamper rejection, operator approval")
            finally:
                for process in processes:
                    stop(process)


if __name__ == "__main__":
    main()
