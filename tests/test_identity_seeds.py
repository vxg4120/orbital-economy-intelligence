"""Schema validation for the curated YAML seeds (no DB)."""

from collections import Counter
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
OPERATOR_SEED = REPO_ROOT / "identity" / "operator_seed.yml"
STATUS_MAP = REPO_ROOT / "identity" / "status_map.yml"

CANONICAL_STATUS = {"ACTIVE", "PARTIAL", "SPARE", "INACTIVE", "GRAVEYARD", "DECAYED", "UNKNOWN"}
VALID_RELATIONSHIPS = {"subsidiary_of", "brand_of", "acquired_by", "merged_into"}


def _load(path):
    with open(path) as fh:
        return yaml.safe_load(fh)


def test_operator_seed_loads_and_has_required_shape():
    doc = _load(OPERATOR_SEED)
    operators = doc["operators"]
    assert len(operators) >= 15, "spec requires >= 15 canonical operators"
    names = set()
    for op in operators:
        assert op["name"], "operator missing name"
        assert op["name"] not in names, f"duplicate operator name: {op['name']}"
        names.add(op["name"])
        assert op["class"] in {"commercial", "civil", "defense", "academic", "mixed"}
        for key in ("aliases", "satcat_codes", "gcat_codes"):
            assert isinstance(op.get(key, []), list)


def test_every_relationship_endpoint_exists_in_operators():
    doc = _load(OPERATOR_SEED)
    names = {op["name"] for op in doc["operators"]}
    for rel in doc["relationships"]:
        assert rel["child"] in names, f"relationship child not an operator: {rel['child']}"
        assert rel["parent"] in names, f"relationship parent not an operator: {rel['parent']}"
        assert rel["relationship"] in VALID_RELATIONSHIPS
        assert rel["valid_from"], "relationship needs a valid_from date"


def test_ma_chains_present_with_verified_dates():
    doc = _load(OPERATOR_SEED)
    chains = {(r["child"], r["parent"]): str(r["valid_from"]) for r in doc["relationships"]}
    assert chains[("OneWeb", "Eutelsat")] == "2023-09-28"
    assert chains[("Inmarsat", "Viasat")] == "2023-05-30"
    assert chains[("Intelsat", "SES")] == "2025-07-17"


def test_hughes_communications_is_not_echostar():
    """HCI is the Hughes Communications Inc. of the Galaxy, Leasat and first UHF Follow-On
    satellites (1983 to 1996). EchoStar bought a later company of the same name in 2011, and
    listing the code under it put US Navy satellites at the top of EchoStar's page."""
    operators = {op["name"]: op for op in _load(OPERATOR_SEED)["operators"]}
    assert "HCI" not in operators["EchoStar"]["gcat_codes"]
    assert operators["Hughes Communications Inc."]["gcat_codes"] == ["HCI"]


def test_a_catalog_code_stands_under_one_operator():
    """The build takes a code from every operator but the one the seed names (seed_operators in
    scripts/build_graph.py), so under two of them it would go back and forth every night."""
    codes = Counter(
        (catalog, code)
        for op in _load(OPERATOR_SEED)["operators"]
        for catalog in ("satcat_codes", "gcat_codes")
        for code in op.get(catalog, [])
    )
    assert [code for code, n in codes.items() if n > 1] == []


def test_status_map_loads_and_uses_only_canonical_statuses():
    doc = _load(STATUS_MAP)
    assert set(doc) >= {"satcat", "gcat", "ucs"}
    for source, codes in doc.items():
        for code, spec in codes.items():
            assert spec["canonical"] in CANONICAL_STATUS, (
                f"{source}:{code} maps to non-canonical status {spec['canonical']!r}"
            )
            assert spec.get("notes"), f"{source}:{code} missing a source-doc note"


# Every phase code in GCAT's phases documentation as read on 2026-11-13
# (https://planet4589.org/space/gcat/web/intro/phases.html). An unmapped code is skipped by the
# resolver, logged as "unmapped status values" every night, and shown on the resolver card as a
# raw value that conflicts with SATCAT; 'TFR' and 'EVA DP' did that for 79 objects.
GCAT_DOCUMENTED_PHASES = {
    "O", "AO", "AO IN", "UDK", "REL", "DEP", "TO", "TOA", "OX",
    "E", "N", "NA", "LEASE",
    "S", "R", "D", "L", "LF", "AS", "AR", "AR IN", "AL", "AL IN", "TX", "F", "AF",
    "DSO", "DSA", "DSA IN", "LO", "LOA",
    "DK", "GRP", "ATT", "TFR", "TFR E", "TFR IN", "C", "EVA DP", "EVA RP", "REFLT",
    "EO", "EAO", "EN", "OI", "OE",
    "ERR",
}
# Phases after which the object no longer exists as itself in orbit (destroyed, reentered,
# landed, crashed, or ended on a surface). Every other documented phase leaves it physically
# present somewhere, so it is no claim about operations and maps to UNKNOWN.
GCAT_END_OF_LIFE_PHASES = {
    "E", "C", "S", "R", "D", "L", "LF", "AS", "AR", "AR IN", "AL", "AL IN", "TX", "F", "AF",
}


def test_every_documented_gcat_phase_is_mapped():
    gcat = _load(STATUS_MAP)["gcat"]
    missing = sorted(GCAT_DOCUMENTED_PHASES - set(gcat))
    assert not missing, f"GCAT phases with no mapping: {missing}"
    # And nothing beyond the doc: the map holds only codes GCAT defines.
    undocumented = sorted(set(gcat) - GCAT_DOCUMENTED_PHASES)
    assert not undocumented, f"mapped codes GCAT does not document: {undocumented}"


def test_the_review_grid_copy_of_the_status_map_matches_the_yml():
    """web/src/lib/reviewStrata.ts carries a hand-written copy of the map to annotate the Review
    claims grid. It still held the old 32 GCAT codes after the yml gained 15 on 2026-11-13."""
    import re

    ts = (REPO_ROOT / "web" / "src" / "lib" / "reviewStrata.ts").read_text()
    block = re.search(r"const STATUS_MAP[^=]*= \{(.*?)\n\};", ts, re.S).group(1)
    copy = {}
    for source, body in re.findall(r"(\w+): \{(.*?)\}", block, re.S):
        pairs = re.findall(r'(?:"([^"]+)"|([A-Za-z0-9+?-]+)): "([A-Z]+)"', body)
        copy[source] = {quoted or bare: canonical for quoted, bare, canonical in pairs}
    yml = {
        source: {str(code): spec["canonical"] for code, spec in codes.items()}
        for source, codes in _load(STATUS_MAP).items()
    }
    assert copy["gcat"] == yml["gcat"]
    assert copy["satcat"] == yml["satcat"]


def test_only_end_of_life_gcat_phases_map_to_decayed():
    gcat = _load(STATUS_MAP)["gcat"]
    decayed = {code for code, spec in gcat.items() if spec["canonical"] == "DECAYED"}
    assert decayed == GCAT_END_OF_LIFE_PHASES
    for code in GCAT_DOCUMENTED_PHASES - GCAT_END_OF_LIFE_PHASES:
        assert gcat[code]["canonical"] == "UNKNOWN", code
