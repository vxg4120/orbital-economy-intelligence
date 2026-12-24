"""Checks on the app's stylesheet (web/src/theme.css), read from the file.

The sheet keeps most of its phone rules in one place, before the parts of the page that come later.
A media query adds no weight of its own, so a plain rule further down with the same selector wins on
a phone too, and nothing says so: the page just keeps its desktop columns.
DB-free; it reads only the file."""

import re
from pathlib import Path

SHEET = Path(__file__).resolve().parents[1] / "web/src/theme.css"


def _rules(css: str, line: int = 1, at: str = "") -> list[tuple[int, str, str, dict[str, str]]]:
    """(line, enclosing at-rules, selector, declarations) of every rule, in the sheet's order."""
    found, start = [], 0
    while (brace := css.find("{", start)) >= 0:
        depth, end = 1, brace + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        head, body = css[start:brace], css[brace + 1:end - 1]
        here = line + css.count("\n", 0, start + len(head) - len(head.lstrip()))
        if head.strip().startswith("@"):
            inside = f"{at} {head.strip()}".strip()
            found += _rules(body, line + css.count("\n", 0, brace + 1), inside)
        else:
            pairs = (part.split(":", 1) for part in body.split(";") if ":" in part)
            declared = {name.strip(): value.strip() for name, value in pairs}
            found += [(here, at, " ".join(s.split()), declared) for s in head.split(",")]
        start = end
    return found


def _sheet() -> list[tuple[int, str, str, dict[str, str]]]:
    return _rules(re.sub(r"/\*.*?\*/", "", SHEET.read_text("utf-8"), flags=re.S))


def _undoes(later: str, earlier: str) -> bool:
    """Whether setting `later` also resets `earlier`: itself, or a shorthand of it."""
    gap = later == "gap" and earlier in ("row-gap", "column-gap")
    return later == earlier or gap or earlier.startswith(f"{later}-")


def test_no_phone_rule_is_undone_by_a_plain_rule_further_down():
    css = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m[0]), SHEET.read_text("utf-8"),
                 flags=re.S)
    rules = _rules(css)
    assert sum(at.startswith("@media") for _, at, _, _ in rules) > 100
    lost = [
        f"line {line} [{at}] {selector} {{{name}: {value}}} loses to line {below}"
        for n, (line, at, selector, declared) in enumerate(rules)
        if at.startswith("@media") and "print" not in at
        for below, outside, same, again in rules[n + 1:]
        if not outside and same == selector
        for name, value in declared.items()
        for other in again
        if _undoes(other, name) and again[other] != value and "!important" not in value
    ]
    assert not lost, "\n".join(lost)


def test_a_phone_shows_two_lines_of_a_review_question():
    # On one line every case of a kind reads the same: "COSPAR 2023-046AH is currently mapped to ..."
    phone = [declared for _, at, selector, declared in _sheet()
             if at == "@media (max-width: 560px)" and selector == ".case-row__q"]
    assert [(d["white-space"], d["-webkit-line-clamp"]) for d in phone] == [("normal", "2")]


def test_the_bars_of_the_lingering_payloads_share_one_grid():
    # With a grid for each row, a longer number beside the bar left a shorter track under it, and
    # the bars could not be compared.
    rules = {selector: declared for _, at, selector, declared in _sheet() if not at}
    assert rules[".lingerbars"]["display"] == "grid"
    assert rules[".lingerbar"]["display"] == "contents"


def test_the_two_rows_that_do_not_wrap_give_way_on_the_narrowest_screen():
    # The end of the congestion map's scale and the elevations of Reachability stay on their line.
    # On a screen of 320 px both rows were wider than the page, which then scrolled sideways.
    rules = {selector: declared for _, at, selector, declared in _sheet() if not at}
    for row in (".hm-legend", ".hm-legend__ramp", ".reach-floor"):
        assert rules[row].get("min-width") == "0", row
    # the swatches are empty boxes: without a width of their own the scale is not there at all
    assert rules[".hm-legend__swatch"]["width"] == "24px"
