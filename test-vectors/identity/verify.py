"""Decision examples for SCRAP §§2.7, 5.3 and 10.4, without crypto or transport.

Inputs model authenticated requests for one customer, order, coordinator
and intended effect. Steps are serialized. JSON reload simulates state
recovery, not atomic storage, crash resilience or a production executor.
"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory


def decision(chain, now_ms):
    """Root first. Each row contains iat, exp and optionally window start/end."""
    start = 0
    end = None
    parent_exp = None
    for row in chain:
        if len(row) not in (2, 4) or any(type(x) is not int or x < 0 for x in row):
            return "invalid"
        issued, exp = row[:2]
        if end is not None and (not start <= issued < end or exp > parent_exp):
            return "invalid"
        start = max([start, issued] + row[2:3])
        end = min([exp] + row[3:] + ([] if end is None else [end]))
        parent_exp = exp
        if start >= end:
            return "invalid"
    if end is None:
        return "invalid"
    if now_ms is None or now_ms[0] > now_ms[1]:
        return "hold"
    low, high = now_ms
    if low >= start * 1000 and high < end * 1000:
        return "allow"
    if high < start * 1000 or low >= end * 1000:
        return "deny"
    return "hold"


BASE = {
    "iss": "primary",
    "jti": "g",
    "revision": 1,
    "task_id": "t",
    "attempt_id": "a",
    "deliverable_id": "d",
    "executor": "worker",
    "command": "original",
    "repeatable": False,
}


def grant(request):
    return request["iss"], request["jti"]


def submit(request, journal, dispatches):
    uses = request.get("max_tasks", 1)
    if type(uses) is not int or uses != 1:
        return "invalid"
    attempt = request["attempt_id"]
    for key, (prior, status) in journal.items():
        if key == attempt or grant(prior) == grant(request):
            return status if request == prior else "conflict"

    predecessor = None
    for key, (prior, status) in journal.items():
        if request["revision"] < prior["revision"]:
            return "superseded"
        if prior["task_id"] == request["task_id"]:
            fields = ("revision", "deliverable_id", "command", "repeatable")
            if any(prior[f] != request[f] for f in fields):
                return "conflict"
            predecessor = key
        elif prior["deliverable_id"] == request["deliverable_id"]:
            return "conflict"
        if (
            not (prior["repeatable"] and request["repeatable"])
            and status != "fenced-unexecuted"
        ):
            return "hold"
    if request.get("predecessor") != predecessor:
        return "missing predecessor"
    journal[attempt] = [request, "pending"]
    dispatches.append(attempt)
    return "dispatch"


def check(name, actual, expected):
    if actual != expected:
        raise AssertionError(f"{name}: got {actual!r}, expected {expected!r}")


def run(scenario, snapshot):
    journal, accepted, dispatches = {}, {}, []
    name = scenario["name"]
    for index, (operation, args, expected) in enumerate(scenario["steps"], 1):
        if operation == "submit":
            actual = submit(BASE | args, journal, dispatches)
        elif operation == "tasks_remaining":
            # A still-valid single use, independent of completion status.
            used = {grant(prior) for prior, _ in journal.values()}
            actual = int(grant(BASE | args) not in used)
        elif operation == "restart":
            snapshot.write_text(json.dumps([journal, accepted]))
            journal, accepted = json.loads(snapshot.read_text())
            actual = "restored"
        elif operation == "result":
            journal[args["attempt_id"]][1] = args["result"]
            actual = "recorded"
        elif operation == "accept":
            key = args["attempt_id"]
            request, status = journal[key]
            check(name, status, "success")
            winner = accepted.setdefault(request["deliverable_id"], key)
            actual = "accepted" if winner == key else "already accepted"
        else:
            raise ValueError(operation)
        check(f"{name}, step {index}", actual, expected)
    check(name, dispatches, scenario["dispatches"])
    check(name, accepted, scenario.get("accepted", {}))


def check_delegation():
    """One-link structural controls, assuming authenticated subjects and claims."""
    root = {"typ": "SAT-CAP", "jti": "r", "aud": "device", "max_delegation_depth": 1}
    child = {"typ": "SAT-CAP-DEL", "prf": "r", "aud": "device", "chn": 1}

    def permits(parent, leaf):
        limit = parent.get("max_delegation_depth")
        return (
            parent["typ"] == "SAT-CAP"
            and "prf" not in parent
            and parent.get("chn", 0) == 0
            and type(limit) is int
            and limit >= 1
            and leaf["typ"] == "SAT-CAP-DEL"
            and leaf.get("prf") == parent["jti"]
            and leaf.get("chn") == 1
            and leaf["aud"] == parent["aud"]
        )

    check("delegation permitted", permits(root, child), True)
    for patch in ({"prf": "x"}, {"chn": 1}, {"max_delegation_depth": 0}):
        check(str(patch), permits(root | patch, child), False)
    for patch in ({"prf": "x"}, {"aud": "other"}, {"chn": 2}, {"typ": "SAT-CAP"}):
        check(str(patch), permits(root, child | patch), False)
    del root["max_delegation_depth"]
    check("no permission", permits(root, child), False)


def main():
    check_delegation()
    cases = json.loads(Path(__file__).with_name("cases.json").read_text())
    check("profile", cases["profile"], "scrap-attempt/1")
    for case in cases["time_cases"]:
        if "admit_ms" in case:
            check(case["name"], decision(case["chain"], case["admit_ms"]), "allow")
        check(case["name"], decision(case["chain"], case["now_ms"]), case["expect"])
    with TemporaryDirectory() as directory:
        for scenario in cases["scenarios"]:
            run(scenario, Path(directory) / "snapshot.json")
    print(
        f"Passed {len(cases['time_cases'])} timing cases and {len(cases['scenarios'])} lifecycle scenarios"
    )


if __name__ == "__main__":
    main()
