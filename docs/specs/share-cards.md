# Spec: a share card per satellite, operator, maker and bus model

**Status:** built 2026-12-22
**Owner:** Vib
**Repos touched:** orbital-economy-intelligence

## Goal
A link to a satellite previews with that satellite. Until now every page previewed one screenshot of
the Overview taken on 2026-11-13, which still says 1,130 objects await attribution.

## What it does
- `GET /og/{page}.png` draws a 1200 by 630 PNG for the page at `/{page}`:
  - **a satellite:** name, status, kind and owner, NORAD and COSPAR ids, launch date, perigee and
    apogee, what the catalogs disagree on, and its orbit and Earth drawn to one scale. A satellite
    that has reentered shows for how long it was up, and its last tracked orbit dashed.
  - **an operator:** its fleet as numbers and as squares: one per object up to 100 objects, one per
    percent above that.
  - **a maker of satellites or a bus model:** its fleet as numbers and as squares, like an operator's.
    For one that only the monthly archive still holds, the figures of its last month.
  - **/starlink:** the live count, large, with the curve of its history.
- The page's head names the card in `og:image` and `twitter:image`, with alt text that says what the
  card shows.
- Every other page previews `web/public/og.png`, drawn by the same code (`scripts/make_og.py`). It
  has no count on it, so it does not go out of date.

## Decisions
- **Drawn on request, from the row the page's head is made of.** No files to keep, nothing to refresh
  in the nightly, and no extra query: the head's one statement reads the latest element set too. A
  card takes about 0.1 s; two are drawn at a time, and the last 64 are kept in memory.
- **The address carries the card's version** (a hash of what it says), so a preview is fetched again
  when a value changes. Copies may be kept for a day.
- **An old orbit is not shown as the current one.** Element sets older than 30 days, and those of
  reentered satellites, are drawn dashed with the day they were last tracked, and their perigee and
  apogee are left out of the numbers.
- **A card follows its page.** A satellite merged into another redirects to the survivor's card, an
  id that names nothing is a 404, and a page without a card, or a database that cannot be asked,
  redirects to the site's own card, which is then not cached.
- **Pillow, not a browser.** One new dependency, which brings its own FreeType, so the image needs no
  system library. The typefaces are cut to the weights used (`api/fonts/`, 108 KB, SIL Open Font
  License).

## Tests
`tests/test_share_card.py`: the wording, the squares, that no text leaves the card or covers another
for awkward names and numbers, the endpoint, and that the head and the endpoint agree.
