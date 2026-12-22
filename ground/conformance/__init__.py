"""Offline SCRAP assessment. The frozen v1 record is specific to one tested profile."""

import csv
import hashlib
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "v1"
ROOT = HERE.parents[1]

# Separate inventory from the printed General / Parameters tables, in class order.
# Zero denotes an empty Parameters table. Do not infer coverage from the CSVs.
PARAMETERS = {
    "smurf": (
        0,
        9,
        3,
        4,  # A2.1.5.1
        6,
        1,
        0,  # .2
        6,
        7,
        0,
        2,
        5,  # .3
        11,  # .4
        5,
        5,
        5,
        2,
        1,
        0,
        1,
        1,
        1,
        0,  # .5
        6,
        6,
        6,
        2,
        1,
        0,
        1,
        1,
        1,  # .6
        4,
        0,
        1,
        1,
        1,
        1,
        1,
        1,
        3,
        3,
        1,
        1,
        1,
        1,
        3,  # .7
        0,
        6,
        1,
        0,  # .8
        2,
        5,  # .9
        0,
        4,
        4,
        2,
        2,
        2,
        2,
        5,  # .10
    ),
    "spdf": (0, 9, 2, 4, 0, 2, 5, 1, 1, 0, 1, 1, 1, 0, 1, 0, 1, 1, 1),
}
# Only these rows have local affirmative evidence. No service, full file
# implementation, certification or peer result is expressible here.
SUPPORTED = {
    "smurf": """1 2 2.1 2.2 2.3 2.6 2.7 2.8 2.9 3 3.1 3.2 4 4.1 4.2 4.4
        14 14.1 14.2 14.4 14.5 15.1 15.2 15.4 15.5 17 17.1 17.2 18 20 20.1
        49 49.1 49.2 49.3 49.4 49.5 49.6 50 50.1 52 52.1 52.2 56 56.1 56.3""",
    "spdf": """1 2 2.1 2.2 2.4 2.5 2.8 3 3.1 3.2 4 4.1 4.2 4.3 4.4 6 6.1 6.2
        8 8.1 9 11 11.1 12 12.1""",
    "mps": "C.2",
}


def expected(family):
    if family == "mps":
        for group, size in (("C", 12), ("S", 5), ("F", 3), ("I", 8)):
            if group == "F":
                yield "F"
            for index in range(1, size + 1):
                yield f"{group}.{index}"
                if group == "S":
                    for cap in range(1, (5, 5, 8, 4, 6)[index - 1] + 1):
                        yield f"S.{index}.{cap}"
    else:
        for index, size in enumerate(PARAMETERS[family], 1):
            yield str(index)
            for field in range(1, size + 1):
                yield f"{index}.{field}"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_pins(paths, manifest):
    actual = {name: digest(data) for name, data in paths.items()}
    rows = [line.split("  ", 1) for line in manifest.splitlines()]
    if len(rows) != len(actual) or {name: sha for sha, name in rows} != actual:
        raise ValueError(f"stale or incomplete assessment pins for {sorted(actual)}")


def validate(family, rows):
    if [r["item"] for r in rows] != list(expected(family)):
        raise ValueError(f"{family}: missing, duplicate or unexpected Annex row")
    methods = set()
    for row in rows:
        item = row["item"]
        evidence = row["evidence"]
        support = row["support"]
        if support not in {"Y", "N", "N/A"} or (support == "Y") != (
            item in SUPPORTED[family].split()
        ):
            raise ValueError(f"{family} {item}: unreviewed claim")
        if evidence == family.upper() + ".md" and support != "Y":
            if not (ROOT / "ground" / evidence).is_file():
                raise ValueError(f"missing {evidence}")
        elif evidence == "batch.xml" and family == "smurf":
            continue
        elif re.fullmatch("[a-z0-9_]+", evidence):
            methods.add(f"test_{family}.test_{evidence}")
        else:
            raise ValueError(f"invalid evidence reference {evidence}")
    return methods


def assessment():
    methods = set()
    files = {}
    for family in SUPPORTED:
        path = DATA / f"{family}.csv"
        files["v1/" + path.name] = path.read_bytes()
        methods.update(
            validate(
                family,
                list(csv.DictReader(files["v1/" + path.name].decode().splitlines())),
            )
        )
    for name in (
        "README.md",
        "capture.md",
        "../regression/SHA256SUMS",
        "../regression/required-tests.txt",
        "../../schemas/ccsds/SHA256SUMS",
    ):
        files[name] = (HERE / name).read_bytes()
    verify_pins(files, (DATA / "assessment.sha256").read_text())
    return methods
