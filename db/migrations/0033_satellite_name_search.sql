-- Trigram indexes for the Resolver's name search (api/routers/satellites.py, _NAME_SEARCH_SQL).
--
-- The search looks for the typed letters anywhere in every current name of every satellite:
-- the one the page shows and the ones SATCAT and GCAT file it under, about 215,000 names. Reading
-- them all took 0.4 s of one core per search on a planted catalog of the live size (71,237
-- satellites, 2026-12-22); with these two indexes "Voyager 1" takes 2 ms and "starlink", which is
-- in 33,000 names, 0.15 s.
--
-- The indexed expression has to be the one in the query, letter for letter, or the planner does
-- not read the index: tests/test_api_name_search.py checks that it does. The C collation makes the
-- order of an entry independent of the system's locale, so an upgrade of the image cannot leave
-- the index wrong.
--
-- pg_trgm comes with the image and is a trusted extension: the database's owner may create it. A
-- plain build holds off writes to the two tables while it runs, which took 1.6 s on that catalog.
-- Reads go on. CONCURRENTLY would hold off nothing, but it cannot run in a file with another
-- statement, and an interrupted one leaves an index that looks built and is never used.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS satellite_name_trgm ON satellite
    USING gin ((regexp_replace(lower(canonical_name COLLATE "C"), '[^a-z0-9]+', '', 'g'))
               gin_trgm_ops);

CREATE INDEX IF NOT EXISTS satellite_identifier_name_trgm ON satellite_identifier
    USING gin ((regexp_replace(lower(id_value COLLATE "C"), '[^a-z0-9]+', '', 'g'))
               gin_trgm_ops)
    WHERE id_type IN ('name_satcat', 'name_gcat') AND valid_to IS NULL;
