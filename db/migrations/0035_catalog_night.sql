-- What each night's reads of the catalogs changed on the site, kept by the graph build that brought
-- it (api/nights.py, docs/specs/nightly-changes.md): the form of GET /api/changes, with all its rows
-- and with every read told once. The claims say when a catalog gave a value and not what the site
-- showed before, so a night cannot be told once another has followed it. A year takes some 2 MB.

CREATE TABLE IF NOT EXISTS catalog_night (
    as_of   date PRIMARY KEY,
    changes jsonb NOT NULL,
    told_at timestamptz NOT NULL DEFAULT now()  -- when it last changed: a day can have two reads
);
