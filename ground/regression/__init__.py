"""Offline regression checks. Emit one JSON record per completed check."""

import json
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from ground.scrap_ground.model import GroundError

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


class Failure(Exception):
    """A mismatch already reported at its originating stage."""


def report(fixture, stage, expected, observed, outcome="pass"):
    if observed != expected:
        outcome = "unexpected failure"
    print(
        json.dumps(
            {
                "fixture": fixture,
                "stage": stage,
                "expected": expected,
                "observed": observed,
                "outcome": outcome,
            }
        )
    )
    if outcome == "unexpected failure":
        raise Failure


@contextmanager
def check(fixture, stage, rejection=None, *, unsupported=False):
    """An expected negative must reach exactly the specified adapter decision."""
    try:
        yield
    except Failure:
        raise
    except GroundError as exc:
        observed = str(exc)
    except OSError as exc:
        # Paths vary by checkout and temporary staging directory.
        observed = f"{type(exc).__name__}: {exc.strerror}"
    except Exception as exc:  # noqa: BLE001 - fail closed with fixture and stage
        observed = f"{type(exc).__name__}: {exc}"
    else:
        observed = "accepted"
    outcome = "pass"
    if rejection:
        outcome = "unsupported feature" if unsupported else "expected rejection"
    report(fixture, stage, rejection or "accepted", observed, outcome)


def read_pin(base, name, digest):
    from ground.scrap_ground.xml import MAX_BYTES

    path = base / name
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("symlink in pinned file path")
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("expected a regular file without symlinks")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("input too large")
    actual = sha256(data).hexdigest()
    if actual != digest:
        raise ValueError(f"expected SHA256 {digest}, observed {actual}")
    return data


def stage(source, target):
    """Only release bytes from the two checked-in manifests enter discovery."""
    from ground.scrap_ground.xml import PINS

    seen = set()
    for manifest in (PINS, HERE / "SHA256SUMS"):
        with check(manifest.relative_to(ROOT).as_posix(), "inventory"):
            rows = manifest.read_text(encoding="ascii").splitlines()
            for line in rows:
                digest, name = line.split("  ")
                if name in seen or Path(name).is_absolute() or ".." in Path(name).parts:
                    raise ValueError(f"unsafe or duplicate pin: {name}")
                seen.add(name)
                with check(name, "sha256"):
                    local = name.startswith(("ground/", "test-vectors/"))
                    data = read_pin(ROOT if local else source, name, digest)
                    out = target / name
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(data)
    report(
        "pinned dependencies", "inventory", 75, sum(n.endswith(".xsd") for n in seen)
    )
    examples = sorted(n for n in seen if n.endswith(".xml"))
    report("XML examples", "inventory", 20, len(examples))
    report(
        "test-vectors/ccsds/cases.json",
        "inventory",
        True,
        "test-vectors/ccsds/cases.json" in seen,
    )
    return examples
