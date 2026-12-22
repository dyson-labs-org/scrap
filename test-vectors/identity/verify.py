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
    if not isinstance(chain, list):
        return "invalid"
    for row in chain:
        if (
            not isinstance(row, list)
            or len(row) not in (2, 4)
            or any(type(x) is not int or x < 0 for x in row)
        ):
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
    if (
        not isinstance(now_ms, list)
        or len(now_ms) != 2
        or any(type(x) is not int for x in now_ms)
        or now_ms[0] > now_ms[1]
    ):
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


def use_error(request):
    """Check only the fixture's use projections, never search arbitrary metadata."""
    api = request.get("constraints", {})
    grant_limits = request.get("cns", {})
    if not isinstance(api, dict) or not isinstance(grant_limits, dict):
        return "invalid"
    rates = grant_limits.get("rate_limits", {})
    if not isinstance(rates, dict):
        return "invalid"

    # No precedence. Omission is one, including on the protected grant.
    for source in (request, api, grant_limits, rates):
        uses = source.get("max_tasks", 1)
        if type(uses) is not int or uses != 1:
            return "invalid"
    if (
        api.keys() - {"max_tasks"}
        or grant_limits.keys() - {"max_tasks", "rate_limits"}
        or rates.keys() - {"max_tasks"}
    ):
        return "unsupported"
    return None


def submit(request, journal, dispatches):
    if not isinstance(request, dict) or not BASE.keys() <= request.keys():
        return "invalid"
    optional = {"predecessor", "max_tasks", "constraints", "cns"}
    if request.keys() - BASE.keys() - optional:
        return "unsupported"
    error = use_error(request)
    if error:
        return error
    if (
        type(request["repeatable"]) is not bool
        or type(request["revision"]) is not int
        or request["revision"] < 0
        or ("predecessor" in request and not isinstance(request["predecessor"], str))
        or any(
            not isinstance(request[key], str)
            for key in BASE.keys() - {"revision", "repeatable"}
        )
    ):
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
            # Authority state is supplied by the separate validity checks.
            used = {grant(prior) for prior, _ in journal.values()}
            actual = int(
                args.get("authority", "active") == "active"
                and grant(BASE | args) not in used
            )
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
            and type(parent.get("chn", 0)) is int
            and parent.get("chn", 0) == 0
            and type(limit) is int
            and limit >= 1
            and leaf["typ"] == "SAT-CAP-DEL"
            and leaf.get("prf") == parent["jti"]
            and type(leaf.get("chn")) is int
            and leaf.get("chn") == 1
            and leaf["aud"] == parent["aud"]
        )

    check("delegation permitted", permits(root, child), True)
    for patch in (
        {"prf": "x"},
        {"chn": 1},
        {"chn": False},
        {"max_delegation_depth": 0},
    ):
        check(str(patch), permits(root | patch, child), False)
    for patch in (
        {"prf": "x"},
        {"aud": "other"},
        {"chn": 2},
        {"chn": True},
        {"typ": "SAT-CAP"},
    ):
        check(str(patch), permits(root, child | patch), False)
    del root["max_delegation_depth"]
    check("no permission", permits(root, child), False)


def main():
    check_delegation()
    cases = json.loads(Path(__file__).with_name("cases.json").read_text())
    check("profile", cases["profile"], "scrap-attempt/1")
    for name, fields, expected in cases["use_cases"]:
        journal, dispatches = {}, []
        check(name, submit(BASE | fields, journal, dispatches), expected)
        claimed = ["a"] if expected == "dispatch" else []
        check(name, list(journal), claimed)
        check(name, dispatches, claimed)
    for case in cases["time_cases"]:
        if "admit_ms" in case:
            check(case["name"], decision(case["chain"], case["admit_ms"]), "allow")
        check(case["name"], decision(case["chain"], case["now_ms"]), case["expect"])
    with TemporaryDirectory() as directory:
        for scenario in cases["scenarios"]:
            run(scenario, Path(directory) / "snapshot.json")
    print(
        f"Passed {len(cases['use_cases'])} use cases, "
        f"{len(cases['time_cases'])} timing cases and {len(cases['scenarios'])} lifecycle scenarios"
    )


if __name__ == "__main__":
    main()
