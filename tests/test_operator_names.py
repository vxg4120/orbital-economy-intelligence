"""The English names of operators (api/operator_names.py), shared with the pages.

web/src/lib/stories.ts reads the same file, so a page's tab title and the head the server writes
for it cannot name an operator differently.
"""

import json
import re
from pathlib import Path

import yaml

from api import operator_names

_PUBLIC = Path(__file__).resolve().parent.parent / "web" / "public" / "operator-names.json"


def test_the_table_is_the_one_the_pages_read():
    # the source, never the built copy under web/dist, which can lag an edit to public/
    assert operator_names._FILES[-1] == _PUBLIC
    table = json.loads(_PUBLIC.read_text(encoding="utf-8"))
    assert table["Zhongguo Weixing Wangluo Jituan YG"] == "China Satellite Network Group"


def test_the_table_is_in_order():
    """Several hundred names, kept by hand: by the catalog's name, each once."""
    pairs = json.loads(_PUBLIC.read_text(encoding="utf-8"), object_pairs_hook=list)
    catalog = [name for name, _ in pairs]
    assert catalog == sorted(set(catalog), key=str.casefold)
    for name, english in pairs:
        assert name != english and english == " ".join(english.split()), name
        # a dash or an apostrophe of another kind would not be found by a reader who types it
        assert not re.search("[\u2010-\u201f]", english), english
        assert english.count("(") == english.count(")"), english
    # one English name for two operators would make them look like one, and so would the English name
    # of one that is the catalog's for another
    shown = [english.casefold() for _, english in pairs]
    assert len(set(shown)) == len(pairs)
    assert not set(shown) & {name.casefold() for name in catalog}


def test_an_operator_the_table_does_not_know_keeps_its_name():
    assert operator_names.display_name("SpaceX") == "SpaceX"
    assert operator_names.display_name("Shanghai Yuanxin Weixing Keji YG") == (
        "Shanghai Spacesail Technologies")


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
