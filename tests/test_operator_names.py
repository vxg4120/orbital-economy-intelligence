"""The English names of operators (api/operator_names.py), shared with the pages.

web/src/lib/stories.ts reads the same file, so a page's tab title and the head the server writes
for it cannot name an operator differently.
"""

import json
from pathlib import Path

import yaml

from api import operator_names

_PUBLIC = Path(__file__).resolve().parent.parent / "web" / "public" / "operator-names.json"


def test_the_table_is_the_one_the_pages_read():
    # the source, never the built copy under web/dist, which can lag an edit to public/
    assert operator_names._FILES[-1] == _PUBLIC
    table = json.loads(_PUBLIC.read_text(encoding="utf-8"))
    assert table["Zhongguo Weixing Wangluo Jituan YG"] == "China Satellite Network Group"
    for catalog, english in table.items():
        assert catalog.strip() == catalog and english.strip() == english and catalog != english
    # one English name for two operators would make them look like one
    assert len(set(table.values())) == len(table)


def test_an_operator_the_table_does_not_know_keeps_its_name():
    assert operator_names.display_name("SpaceX") == "SpaceX"
    assert operator_names.display_name("Shanghai Yuanxin Weixing Keji YG") == "Shanghai Spacecom"


def test_a_slip_of_celestraks_list_is_not_shown():
    codes = yaml.safe_load((_PUBLIC.parents[2] / "identity" / "satcat_owner_codes.yml")
                           .read_text(encoding="utf-8"))["codes"]
    assert operator_names.display_name(codes["MA"]) == "Morocco"
    assert operator_names.display_name(codes["EUME"]) == (
        "European Organization for the Exploitation of Meteorological Satellites (EUMETSAT)")


def test_a_missing_table_leaves_the_catalog_names(monkeypatch, tmp_path):
    """The API can run without a web build beside it."""
    monkeypatch.setattr(operator_names, "_FILES", (tmp_path / "operator-names.json",))
    assert operator_names._load() == {}


def test_the_built_copy_is_read_first(monkeypatch, tmp_path):
    built, source = tmp_path / "dist.json", tmp_path / "public.json"
    source.write_text('{"A": "source"}', encoding="utf-8")
    monkeypatch.setattr(operator_names, "_FILES", (built, source))
    assert operator_names._load() == {"A": "source"}
    built.write_text('{"A": "built"}', encoding="utf-8")
    assert operator_names._load() == {"A": "built"}
