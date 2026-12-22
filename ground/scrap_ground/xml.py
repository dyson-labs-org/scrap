"""Pinned, offline, structural validation for one negotiated file role."""

import re
from hashlib import sha256
from pathlib import Path

from lxml import etree

from .model import (
    Agreement,
    AuthenticatedSource,
    Code,
    Environment,
    Family,
    GroundError,
    Mapping,
    Role,
    Scope,
    Selection,
    Validated,
)
from .time import require_utc

PINS = Path(__file__).resolve().parents[2] / "schemas/ccsds/SHA256SUMS"
CSSM = "urn:ccsds:schema:cssm"
MPS = "urn:ccsds:schema:mo:mps"
# Pinned CSSM schemas include qualified FRM and NDM elements. MPS and
# its imported MAL types use unqualified local elements.
ELEMENT_NAMESPACES = {
    CSSM: {CSSM, "urn:ccsds:schema:frm", "urn:ccsds:schema:ndmxml"},
    MPS: {MPS, None},
}
XSI_ATTRIBUTES = {
    f"{{http://www.w3.org/2001/XMLSchema-instance}}{name}"
    for name in ("type", "nil", "schemaLocation", "noNamespaceSchemaLocation")
}
CSSM_DIR = "cssm/902SANA/902SchemasAndExamples/"
CSSM_RELEASE = "SANA_Release-20260526"
MPS_RELEASE = "MPSFileFormats-1.0"
BASE = "scrap://pins/"
MAX_BYTES = 2 * 1024 * 1024


def _entry(selection: Selection) -> tuple[str, str]:
    if (
        selection.profile != "scrap-ground/1"
        or not isinstance(selection.role, Role)
        or not isinstance(selection.family, Family)
    ):
        raise GroundError(Code.PROFILE, "unknown profile, role or family")
    match selection.family:
        case Family.SMURF:
            roles, edition, release = (Role.OUTPUT,), "902.9-B-1", CSSM_RELEASE
            entry = CSSM_DIR + "902x09b01-SMURF.xsd"
        case Family.SPDF:
            roles, edition, release = (Role.INPUT,), "902.4-B-1", CSSM_RELEASE
            entry = CSSM_DIR + "902x04b01-SPDF.xsd"
        case _:
            roles = (Role.PRODUCER, Role.CONSUMER)
            edition, release = "529.1-B-1", MPS_RELEASE
            entry = f"mps/{selection.family.value}.xsd"
    if (
        selection.role not in roles
        or selection.edition != edition
        or selection.release != release
    ):
        raise GroundError(Code.PROFILE, "incompatible role, edition or release")
    return entry, MPS if release == MPS_RELEASE else CSSM


class _Resolver(etree.Resolver):
    """Only known synthetic URLs. Never defer a lookup to libxml2."""

    def __init__(self, files: dict[str, bytes]):
        self.files = files

    def resolve(self, url, public_id, context):
        if url not in self.files:
            raise GroundError(Code.SCHEMA, "unapproved import or external reference")
        return self.resolve_string(self.files[url], context, base_url=url)


def _parser(files: dict[str, bytes]) -> etree.XMLParser:
    parser = etree.XMLParser(
        encoding="UTF-8",
        no_network=True,
        resolve_entities=False,
        load_dtd=False,
        dtd_validation=False,
        attribute_defaults=False,
        huge_tree=False,
        recover=False,
        remove_comments=True,
        remove_pis=True,
    )
    parser.resolvers.add(_Resolver(files))
    return parser


def _schema(directory: Path, entry: str) -> etree.XMLSchema:
    # The repository manifest is trusted. The release directory is not a catalog.
    prefix = entry.split("/")[0] + "/"
    files = {}
    try:
        base = directory.resolve(strict=True)
        for line in PINS.read_text(encoding="ascii").splitlines():
            digest, name = line.split("  ")
            if not name.startswith(prefix) or not name.endswith(".xsd"):
                continue
            path = base / name
            if path.resolve(strict=True) != path or not path.is_file():
                raise GroundError(Code.SCHEMA, f"unsafe dependency {name}")
            with path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or sha256(data).hexdigest() != digest:
                raise GroundError(Code.SCHEMA, f"bad digest for {name}")
            files[BASE + name] = data
        root = etree.fromstring(
            files[BASE + entry], _parser(files), base_url=BASE + entry
        )
        return etree.XMLSchema(root)
    except (OSError, KeyError, etree.LxmlError) as exc:
        raise GroundError(Code.SCHEMA, f"cannot load pinned {entry}") from exc


def _parse(data: bytes) -> etree._Element:
    if not isinstance(data, bytes):
        raise GroundError(Code.XML, "expected immutable XML bytes")
    if len(data) > MAX_BYTES:
        raise GroundError(Code.LIMIT, "document exceeds byte limit")
    # Narrow transfer encoding lets us exclude even internal DTDs before parsing.
    if b"<!DOCTYPE" in data or b"\x00" in data:
        raise GroundError(Code.UNSAFE, "DTD or unsupported encoding")
    # A forced parser encoding must not silently override a conflicting declaration.
    document = data.removeprefix(b"\xef\xbb\xbf")
    if re.match(rb"<\?xml\s", document):
        declaration = document.partition(b"?>")[0]
        encoding = re.search(rb"""\bencoding\s*=\s*["']([^"']+)["']""", declaration)
        if encoding and encoding[1].lower() != b"utf-8":
            raise GroundError(Code.UNSAFE, "expected UTF-8 declaration")
    try:
        root = etree.fromstring(data, _parser({}))
    except etree.XMLSyntaxError as exc:
        raise GroundError(Code.XML, f"malformed XML at line {exc.lineno}") from exc
    if root.getroottree().docinfo.doctype:
        raise GroundError(Code.UNSAFE, "unexpected DTD")
    depth = nodes = 0
    for event, node in etree.iterwalk(root, events=("start", "end")):
        if event == "end":
            depth -= 1
            continue
        depth += 1
        nodes += 1
        if depth > 64 or nodes > 20_000 or len(node.attrib) > 128:
            raise GroundError(Code.LIMIT, "document exceeds structural limits")
        if etree.QName(node).namespace == "http://www.w3.org/2001/XInclude":
            raise GroundError(Code.UNSAFE, "XInclude is disabled")
    return root


def _check_namespaces(root: etree._Element, namespace: str) -> None:
    # XSD open content (including xs:anyType) can admit arbitrary names.
    # Inspect expanded names only. Prefix declarations and type values are
    # not element or attribute names. XSD still checks placement and types.
    allowed = ELEMENT_NAMESPACES[namespace]
    for node in root.iter():
        if etree.QName(node).namespace not in allowed:
            raise GroundError(Code.NAMESPACE, "unexpected element namespace")
        for attribute in node.attrib:
            if (
                etree.QName(attribute).namespace is not None
                and attribute not in XSI_ATTRIBUTES
            ):
                raise GroundError(Code.NAMESPACE, "unexpected attribute namespace")


def _check_context(root: etree._Element, agreement: Agreement) -> None:
    scope = agreement.scope
    test = scope.environment is Environment.TEST
    match agreement.selection.family:
        case Family.SMURF:
            header = root.find(f"{{{CSSM}}}srvMgtUtilReqHeader")
            if header.get("utilizationReqStatus") != (
                "TEST" if test else "OPERATIONAL"
            ):
                raise GroundError(Code.ENVIRONMENT, "request usage")
            requests = root.findall(f"{{{CSSM}}}newOnlineSrvPkgReq")
            if not requests or len(requests) != len(root) - 1:
                raise GroundError(Code.PROFILE, "only new online requests supported")
            for row in requests:
                ref = row.get("serviceAgreementRef")
                if ref is None and agreement.omit_smurf_agreement_ref is True:
                    continue
                if ref != scope.agreement:
                    raise GroundError(Code.SOURCE, "agreement mismatch")
        case Family.SPDF:
            header = root.find(f"{{{CSSM}}}servicePkgHeader")
            if header.get("servicePkgUsage") != (
                "INTERFACE-TEST" if test else "OPERATIONAL"
            ):
                raise GroundError(Code.ENVIRONMENT, "package usage")
        case _:
            for field in root.iter("timeSystem"):
                require_utc(agreement.default_time_system, field.text or "")
            for field in root.findall("./*/mission"):
                if field.text != scope.mission:
                    raise GroundError(Code.SOURCE, "mission mismatch")
            # These two topics are reserved markings in this ICD subset only.
            for topic in root.findall("./*/topic"):
                if (
                    topic.text in {"TEST", "OPERATIONAL"}
                    and topic.text != scope.environment.name
                ):
                    raise GroundError(Code.ENVIRONMENT, "conflicting MPS marking")
            return
    if any(
        row.find(f"{{{CSSM}}}onlineSrvPkgType1") is None
        for row in root.iter(f"{{{CSSM}}}newOnlineSrvPkgReq", f"{{{CSSM}}}servicePkg")
    ):
        raise GroundError(Code.PROFILE, "only online Type 1 supported")
    for item in root.iter():
        if (
            "spaceUserNode" in item.attrib
            and item.get("spaceUserNode") != agreement.mapping.spacecraft_alias
        ):
            raise GroundError(Code.SOURCE, "unmapped spacecraft")


class Validator:
    """Validate one selected family. No XML-driven schema discovery or dispatch."""

    def __init__(self, directory: Path, agreement: Agreement):
        if (
            not isinstance(agreement, Agreement)
            or not isinstance(agreement.scope, Scope)
            or not isinstance(agreement.selection, Selection)
        ):
            raise GroundError(Code.SOURCE, "invalid agreement")
        entry, self._namespace = _entry(agreement.selection)
        if (
            not isinstance(agreement.retention_policy, str)
            or not agreement.retention_policy.strip()
        ):
            raise GroundError(Code.SOURCE, "missing retention policy")
        if agreement.mapping is not None and not isinstance(agreement.mapping, Mapping):
            raise GroundError(Code.SOURCE, "invalid identity mapping")
        if self._namespace == MPS:
            require_utc(agreement.default_time_system)
        elif agreement.mapping is None:
            raise GroundError(Code.SOURCE, "missing provider or spacecraft mapping")
        self._agreement = agreement
        self._xsd = _schema(directory, entry)

    def validate(self, data: bytes, source: AuthenticatedSource) -> Validated:
        agreement = self._agreement
        if not isinstance(source, AuthenticatedSource):
            raise GroundError(Code.SOURCE, "expected authenticated source")
        if source.scope.environment != agreement.scope.environment:
            raise GroundError(Code.ENVIRONMENT, "wrong transfer environment")
        if source.scope != agreement.scope:
            raise GroundError(Code.SOURCE, "wrong peer scope")
        root = _parse(data)
        name = etree.QName(root)
        if name.namespace != self._namespace:
            raise GroundError(
                Code.NAMESPACE, "root namespace differs from selected release"
            )
        if name.localname != agreement.selection.family.value:
            raise GroundError(Code.ROOT, "unexpected document family")
        _check_namespaces(root, self._namespace)
        try:
            self._xsd.assertValid(root)
        except etree.DocumentInvalid as exc:
            raise GroundError(Code.XSD, "instance violates selected schema") from exc
        _check_context(root, agreement)
        return Validated(agreement, source, data, sha256(data).digest())
