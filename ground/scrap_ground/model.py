"""Immutable ICD, transfer and validation records. Transport supplies identity."""

import json
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256


class Code(StrEnum):
    PROFILE = "unsupported-profile"
    SOURCE = "source-mismatch"
    ENVIRONMENT = "environment-mismatch"
    SCHEMA = "schema-unavailable"
    LIMIT = "resource-limit"
    XML = "invalid-xml"
    UNSAFE = "forbidden-xml"
    NAMESPACE = "unexpected-namespace"
    ROOT = "unexpected-root"
    XSD = "invalid-instance"
    TIME = "invalid"
    SYSTEM = "system"
    PRECISION = "precision"
    HOLD = "hold"


class GroundError(ValueError):
    def __init__(self, code: Code, detail: str):
        self.code = code
        super().__init__(f"{code}: {detail}")


class Family(StrEnum):
    SMURF = "srvMgtUtilReq"
    SPDF = "servicePkgEntity"
    REQUEST = "MPSPlanningRequestFile"
    RESPONSE = "MPSPlanningResponseFile"
    PLAN = "MPSPlanFile"


class Role(StrEnum):
    OUTPUT = "smurf-output"
    INPUT = "spdf-input"
    PRODUCER = "mps-file-producer"
    CONSUMER = "mps-file-consumer"


class Environment(StrEnum):
    TEST = "test"
    OPERATIONAL = "operational"


@dataclass(frozen=True)
class Selection:
    profile: str
    role: Role
    family: Family
    edition: str
    release: str


@dataclass(frozen=True)
class Scope:
    peer: str
    agreement: str
    mission: str
    environment: Environment

    def __post_init__(self):
        if not isinstance(self.environment, Environment) or not all(
            isinstance(x, str) and x.strip()
            for x in (self.peer, self.agreement, self.mission)
        ):
            raise GroundError(Code.SOURCE, "incomplete peer scope")


@dataclass(frozen=True)
class Mapping:
    provider: str
    spacecraft_alias: str
    spacecraft_id: str

    def __post_init__(self):
        if not all(
            isinstance(x, str) and x.strip()
            for x in (self.provider, self.spacecraft_alias, self.spacecraft_id)
        ):
            raise GroundError(Code.SOURCE, "incomplete provider mapping")


@dataclass(frozen=True)
class Agreement:
    scope: Scope
    selection: Selection
    retention_policy: str
    mapping: Mapping | None = None
    default_time_system: str | None = None
    omit_smurf_agreement_ref: bool = False


@dataclass(frozen=True)
class AuthenticatedSource:
    """Created only by the trusted transfer layer, never from XML fields."""

    scope: Scope
    exchange_id: str
    markings: tuple[str, ...] = ()

    def __post_init__(self):
        if (
            not isinstance(self.scope, Scope)
            or not isinstance(self.exchange_id, str)
            or not self.exchange_id.strip()
        ):
            raise GroundError(Code.SOURCE, "incomplete source")
        if not isinstance(self.markings, tuple) or not all(
            isinstance(mark, str) and mark.strip() for mark in self.markings
        ):
            raise GroundError(Code.SOURCE, "invalid markings")


@dataclass(frozen=True)
class Validated:
    agreement: Agreement
    source: AuthenticatedSource
    original: bytes
    digest: bytes

    def reference(self, kind: str, identifier: str, version: str) -> bytes:
        """Opaque handle scoped to this immutable source record. Preserve the lookup."""
        if not all(
            isinstance(x, str) and x.strip() for x in (kind, identifier, version)
        ):
            raise GroundError(Code.SOURCE, "missing external reference")
        family = self.agreement.selection.family
        mps_object = family in (Family.REQUEST, Family.RESPONSE, Family.PLAN)
        # ObjectRef version zero denotes "latest" (529.1 §7.3.2.4).
        # Export only resolved, canonical unsigned decimal versions.
        if mps_object and (
            not version.isascii()
            or not version.isdecimal()
            or version.startswith("0")
            or len(version) > 10
            or int(version) > 0xFFFFFFFF
        ):
            raise GroundError(Code.HOLD, "resolve a concrete MPS object version")
        scope = self.source.scope
        mapping = self.agreement.mapping
        fields = [
            "scrap-ground/1",
            scope.environment,
            scope.peer,
            scope.agreement,
            scope.mission,
            family,
            [mapping.provider, mapping.spacecraft_alias, mapping.spacecraft_id]
            if mapping
            else None,
            self.source.exchange_id,
            self.digest.hex(),
            kind,
            identifier,
            version,
        ]
        return sha256(
            json.dumps(fields, separators=(",", ":")).encode("ascii")
        ).digest()
