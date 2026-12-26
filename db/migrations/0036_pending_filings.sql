-- The list of pending filings and the page of a maker took more than a second. The loader keeps every
-- copy of the FCC's data for a while, and these views read all of them to find the newest, then all
-- filings of that one for the few that are pending, and all its addresses for the names of fifty
-- applicants. Each of these is looked up by an index now. What the views say is the same.

CREATE INDEX IF NOT EXISTS raw_ibfs_filings_pending ON raw_ibfs_filings (ingest_run_id)
WHERE subsystem_code = 'SAT'
  AND date_filed IS NOT NULL
  AND date_grant IS NULL
  AND date_deny IS NULL
  AND date_dismiss IS NULL
  AND date_surrender IS NULL;

-- a station's call sign, which stands in brackets behind its name, or else the name
CREATE INDEX IF NOT EXISTS raw_ibfs_space_stations_call ON raw_ibfs_space_stations (
    COALESCE(substring(upper(us_name) FROM '\(([A-Z]+[0-9][0-9A-Z-]*)\)'), upper(us_name)),
    ingest_run_id
);

CREATE OR REPLACE VIEW v_fcc_pending_applications AS
WITH latest_filings AS (
    SELECT i.ingest_run_id AS run_id FROM ingest_run i
    WHERE i.status = 'ok'
      AND EXISTS (SELECT FROM raw_ibfs_filings r WHERE r.ingest_run_id = i.ingest_run_id)
    ORDER BY i.ingest_run_id DESC
    LIMIT 1
),
latest_stations AS (
    SELECT i.ingest_run_id AS run_id FROM ingest_run i
    WHERE i.status = 'ok'
      AND EXISTS (SELECT FROM raw_ibfs_space_stations r WHERE r.ingest_run_id = i.ingest_run_id)
    ORDER BY i.ingest_run_id DESC
    LIMIT 1
),
latest_addresses AS (
    SELECT i.ingest_run_id AS run_id FROM ingest_run i
    WHERE i.status = 'ok'
      AND EXISTS (SELECT FROM raw_ibfs_addresses r WHERE r.ingest_run_id = i.ingest_run_id)
    ORDER BY i.ingest_run_id DESC
    LIMIT 1
)
SELECT
    f.filing_key,
    f.file_number,
    f.callsign,
    f.app_type_code,
    f.status_code,
    f.status_date,
    f.last_action,
    f.date_filed,
    f.date_last_update,
    s.us_names                 AS satellite_name,
    s.itu_names                AS itu_name,
    s.orbit_locations          AS orbit_location,
    f.description,
    a.name                     AS applicant_name,
    COALESCE(a.frn, f.frn)     AS applicant_frn
FROM raw_ibfs_filings f
JOIN latest_filings lf ON f.ingest_run_id = lf.run_id
LEFT JOIN LATERAL (
    SELECT string_agg(DISTINCT r.us_name, ' / ')        AS us_names,
           string_agg(DISTINCT r.itu_name, ' / ')       AS itu_names,
           string_agg(DISTINCT r.orbit_location, ' / ') AS orbit_locations
    FROM raw_ibfs_space_stations r
    WHERE COALESCE(substring(upper(r.us_name) FROM '\(([A-Z]+[0-9][0-9A-Z-]*)\)'), upper(r.us_name))
          = upper(f.callsign)
      AND r.ingest_run_id = (SELECT run_id FROM latest_stations)
) s ON true
LEFT JOIN LATERAL (
    SELECT r.name, r.frn
    FROM raw_ibfs_addresses r
    WHERE r.address_key = f.applicant_address_key
      AND r.ingest_run_id = (SELECT run_id FROM latest_addresses)
    ORDER BY r.name
    LIMIT 1
) a ON true
WHERE f.subsystem_code = 'SAT'
  AND f.date_filed IS NOT NULL
  AND f.date_grant IS NULL
  AND f.date_deny IS NULL
  AND f.date_dismiss IS NULL
  AND f.date_surrender IS NULL
ORDER BY f.date_filed DESC;

CREATE OR REPLACE VIEW v_fcc_docket_filing AS
WITH latest_filings AS (
    SELECT i.ingest_run_id AS run_id FROM ingest_run i
    WHERE i.status = 'ok'
      AND EXISTS (SELECT FROM raw_ibfs_filings r WHERE r.ingest_run_id = i.ingest_run_id)
    ORDER BY i.ingest_run_id DESC
    LIMIT 1
)
SELECT f.callsign,
       f.file_number,
       f.app_type_code,
       f.date_filed,
       f.status_code,
       f.date_grant,
       f.date_deny,
       f.date_dismiss,
       f.date_surrender,
       (f.date_filed IS NOT NULL AND f.date_grant IS NULL AND f.date_deny IS NULL
        AND f.date_dismiss IS NULL AND f.date_surrender IS NULL) AS is_pending
FROM raw_ibfs_filings f
JOIN latest_filings lf ON f.ingest_run_id = lf.run_id
WHERE f.subsystem_code = 'SAT'
  AND f.callsign IS NOT NULL AND f.callsign <> '';
