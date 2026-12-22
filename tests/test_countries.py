"""The country names of identity/countries.py (no DB)."""

import re
from pathlib import Path

import yaml

from identity import bus
from identity.countries import COUNTRY_NAMES, country_name
from ingest import gcat_loader

ORGS_FIXTURE = Path(__file__).parent / "fixtures" / "gcat_orgs_sample.tsv"
OPERATOR_SEED = Path(__file__).resolve().parent.parent / "identity" / "operator_seed.yml"
WEB_SRC = Path(__file__).resolve().parent.parent / "web" / "src"


def test_a_code_gets_its_name_and_an_unlisted_one_stays():
    assert country_name("J") == "Japan"
    assert country_name(" BGN ") == "Bulgaria"
    assert country_name("I-NATO") == "NATO"
    assert country_name("XQZ") == "XQZ"
    assert country_name("Japan") == "Japan"
    assert [country_name(blank) for blank in (None, "", "-")] == [None, None, None]


def test_no_name_is_itself_a_code():
    """The build replaces stored codes by value, so a name that was a code as well would be
    replaced again the next night."""
    assert not set(COUNTRY_NAMES) & set(COUNTRY_NAMES.values())


def test_every_state_in_the_orgs_fixture_has_a_name():
    rows = gcat_loader.process_orgs_rows(gcat_loader.parse_tsv(ORGS_FIXTURE.read_text()))
    codes = {org["state_code"] for org, _extra in rows if org["state_code"]}
    assert codes and codes <= set(COUNTRY_NAMES)


def test_the_curated_files_use_the_same_names():
    """The operator seed and the manufacturer names are written by hand, and their countries stand
    in the same columns as GCAT's. The seed said US and UK beside France and Japan."""
    operators = yaml.safe_load(OPERATOR_SEED.read_text())["operators"]
    curated = [(op["name"], op.get("country")) for op in operators]
    curated += bus.load_curated_aliases().display.values()
    names = set(COUNTRY_NAMES.values())
    assert [(name, country) for name, country in curated if country and country not in names] == []


def test_the_bus_board_puts_the_country_under_the_name_on_a_phone():
    """A phone pins the board's first column at 44% of its width: "SpaceX" and "US" fit there side
    by side, "SpaceX" and "United States" do not, and the country was cut to "United S…" on 34 rows
    of 50. No test here lays a page out, so this one keeps the two halves of the rule together: the
    class around the country and what the phone's styles do with it."""
    view = (WEB_SRC / "views" / "Buses.tsx").read_text()
    note = r'<span className="name-note muted">\s*<span className="name-note__dot"> · </span>\s*'
    assert re.search(note + re.escape("{r.manufacturer_country}"), view)

    phone_blocks = re.findall(
        r"^@media \(max-width: 560px\) \{\n(.*?)^\}", (WEB_SRC / "theme.css").read_text(), re.M | re.S
    )
    [pinned] = [block for block in phone_blocks if "position: sticky" in block]
    assert re.search(r"\.name-note \{[^}]*display: block;", pinned)
    assert re.search(r"\.name-note__dot \{[^}]*display: none;", pinned)
