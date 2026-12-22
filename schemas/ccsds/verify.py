"""Offline regression check on pinned published examples, never partner input."""

import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import etree as xml

CSSM = "urn:ccsds:schema:cssm"
EXAMPLES = Path("cssm/902SANA/902SchemasAndExamples")
LOCK = Path(__file__).with_name("SHA256SUMS")


def stage(source, target):
    # Compile only the exact release bytes. No unlisted local dependencies.
    for line in LOCK.read_text().splitlines():
        digest, name = line.split("  ")
        data = (source / name).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"pin mismatch: {name}")
        out = target / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)


def parse(path):
    parser = xml.XMLParser(no_network=True, load_dtd=False, resolve_entities=False)
    doc = xml.parse(str(path), parser)
    if doc.docinfo.doctype:
        raise ValueError("unexpected DTD")
    return doc


def check(root):
    base = root / EXAMPLES
    request = parse(base / "Example-902x09b01-SrvPkgReq-DDOR.xml")
    package = parse(
        base / "Example-902x04b01-SPDF_for_Example-902x09b01-SrvPkgReq-DDOR.xml"
    )
    smurf = xml.XMLSchema(parse(base / "902x09b01-SMURF.xsd"))
    spdf = xml.XMLSchema(parse(base / "902x04b01-SPDF.xsd"))
    smurf.assertValid(request)
    spdf.assertValid(package)
    origin = request.find(f"{{{CSSM}}}newOnlineSrvPkgReq")
    req_id = origin.attrib["serviceReqID"]
    usage = package.find(f"{{{CSSM}}}servicePkgHeader")
    header = request.find(f"{{{CSSM}}}srvMgtUtilReqHeader")
    body = package.find(f"{{{CSSM}}}servicePkgBody")

    def correlates(station_switch=False):
        # This fixture covers only the no-handover request in one test agreement.
        if station_switch and origin.find(f".//{{{CSSM}}}handover") is None:
            return False
        return (
            header.attrib["utilizationReqStatus"] == "TEST"
            and usage.attrib["servicePkgUsage"] == "INTERFACE-TEST"
            and origin.attrib["serviceAgreementRef"] == "Service_Agreement_for_MEX"
            and body.attrib["spaceUserNode"] == origin.attrib["spaceUserNode"]
            and body.attrib["serviceReqRef"] == req_id
        )

    if correlates():
        raise ValueError("expected published DDOR mismatch")
    print("Both XSDs pass. Reject pair:", req_id, "!=", body.attrib["serviceReqRef"])
    body.set("serviceReqRef", req_id)
    spdf.assertValid(package)
    if not correlates():
        raise ValueError("matching control failed")
    if correlates(station_switch=True):
        raise ValueError("omitted handover cannot permit station switch")
    for element, key, conflict in (
        (body, "spaceUserNode", "other"),
        (usage, "servicePkgUsage", "OPERATIONAL"),
    ):
        original = element.attrib[key]
        element.set(key, conflict)
        spdf.assertValid(package)
        if correlates():
            raise ValueError(f"mismatched {key} accepted")
        element.set(key, original)
    request.getroot().tag = f"{{{CSSM}:1.0.0}}srvMgtUtilReq"
    if smurf.validate(request):
        raise ValueError("unexpected namespace accepted")
    print("Matching reference passes correlation. Unexpected namespace rejected.")
    for kind in ("Plan", "PlanningRequest", "PlanningResponse"):
        schema = xml.XMLSchema(parse(root / "mps" / f"MPS{kind}File.xsd"))
        if kind == "Plan":
            schema.assertValid(parse(LOCK.parents[2] / "test-vectors/ccsds/plan.xml"))
    print("All three MPS entry schemas compiled.")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        stage(Path(sys.argv[1]), Path(tmp))
        check(Path(tmp))
