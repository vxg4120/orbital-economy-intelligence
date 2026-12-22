"""Checks on the CSS of the static landing pages (deploy/landing), read from the files.

The pages share one paper colour and one set of hues. A hue that works as a star or a rule can be
too light for a label, so every rule that colours text is held to WCAG AA: 4.5:1, or 3:1 for large
text. /splitstep/ has a palette of its own and is not covered here.
DB-free; it reads only the files."""

import re
from pathlib import Path

import pytest

LANDING = Path(__file__).resolve().parents[1] / "deploy/landing"
SHEETS = ("css/site.css", "lab/index.html", "fun/index.html", "404.html")
# 24 px and up, or an ornament that says nothing: the stars, the full stop after a headline, the
# big numerals. Everything else counts as small text.
LARGE = re.compile(r"\.star|h1 \.dot|\.entry \.idx|\.stat\.(orbit|deep) \.v")


def _luminance(rgb: tuple[float, ...]) -> float:
    linear = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(text: str, ground: str, opacity: float = 1.0) -> float:
    def rgb(colour):
        return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))

    below = rgb(ground)
    shown = tuple(t * opacity + b * (1 - opacity) for t, b in zip(rgb(text), below, strict=True))
    light, dark = sorted((_luminance(shown), _luminance(below)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _rules(source: str) -> list[tuple[str, str]]:
    """(selector, declarations) of every CSS rule, and of every inline style."""
    css = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    inline = [("style=", body) for body in re.findall(r'style="([^"]*)"', source)]
    return [(" ".join(selector.split()), body) for selector, body in rules] + inline


@pytest.mark.parametrize("sheet", SHEETS)
def test_text_is_dark_enough_to_read(sheet):
    source = (LANDING / sheet).read_text(encoding="utf-8")
    palette = dict(re.findall(r"(--[\w-]+):(#[0-9A-Fa-f]{6})\b", source))
    checked, too_light = 0, []
    for selector, body in _rules(source):
        ground = re.search(r"(?<![\w-])background:var\((--[\w-]+)\)", body)
        opacity = re.search(r"(?<![\w-])opacity:([\d.]+)", body)
        # --hue carries a project's colour to the text of its menu row.
        for name in re.findall(r"(?<![\w-])(?:color|--hue):var\((--[\w-]+)\)", body):
            if name == "--hue":
                continue
            # Light text sits on ink: the buttons and the contact band set that ground elsewhere.
            behind = ground[1] if ground else "--ink" if name == "--plate" else "--paper"
            ratio = _contrast(palette[name], palette[behind], float(opacity[1]) if opacity else 1.0)
            checked += 1
            if ratio < (3 if LARGE.search(selector) else 4.5):
                too_light.append(f"{selector} {{{name}}} {ratio:.2f}")
    assert checked > 10
    assert not too_light


def test_case_study_number_tiles_are_one_box():
    # ".stats div" also matched the number and the label inside each tile, so each tile was drawn
    # as three nested boxes.
    selectors = {selector for selector, _ in _rules((LANDING / "css/site.css").read_text())}
    assert ".stats > div" in selectors
    assert ".stats div" not in selectors


def test_the_header_button_can_be_read_under_the_pointer():
    # ".nav a:hover" outranks ".nav .btn", so the label turned to ink on a ground of ink (1.2:1)
    # as soon as the pointer, or a finger on a phone, was on it.
    selectors = {selector for selector, _ in _rules((LANDING / "css/site.css").read_text())}
    assert ".nav a:not(.btn):hover" in selectors
    assert ".nav a:hover" not in selectors


def test_the_labels_of_the_lab_figure_are_dark_enough_to_read():
    # The figure is drawn on a canvas, so the check of the rules above does not see its text. The
    # hue of a star is too light for a label of 10 px: the green one had a contrast of 3.2.
    source = (LANDING / "lab/index.html").read_text(encoding="utf-8")
    palette = dict(re.findall(r"(--[\w-]+):(#[0-9A-Fa-f]{6})\b", source))
    hues = set(re.findall(r"h:'(--[\w-]+)'", source))
    assert len(hues) == 4
    assert "x.fillStyle=css(S.h+'-ink')||hue;" in source
    for hue in hues:
        assert _contrast(palette.get(f"{hue}-ink", palette[hue]), palette["--paper"]) >= 4.5, hue


def test_the_lab_page_keeps_its_first_screen_in_line_and_apart():
    first = {}
    for selector, body in _rules((LANDING / "lab/index.html").read_text(encoding="utf-8")):
        first.setdefault(selector, body)
    # "Projects" is a button between links, and centred it stood 3 px lower than they do
    assert "align-items:baseline" in first[".nav"]
    # the links to the author, and the picture on a phone, touched the rule of the next section
    assert "padding-bottom:56px" in first[".hero"]
