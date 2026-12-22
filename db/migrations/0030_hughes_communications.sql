-- Hughes Communications Inc. is not EchoStar.
--
-- operator_seed.yml listed GCAT's owner code HCI under EchoStar. HCI is the Hughes Communications
-- Inc. that launched the Galaxy, Leasat, SBS 6 and first UHF Follow-On satellites between 1983
-- and 1996. What EchoStar bought in 2011 was a later company of the same name. The EchoStar page
-- opened with two US Navy satellites it never owned.
--
-- The seed now gives HCI an operator of its own. The build takes a code of the seed's from the
-- operator that had it before (seed_operators in scripts/build_graph.py) and no other alias, and
-- enrichment stops at the (EchoStar, HCI) row it wrote itself, so the rows HCI left on EchoStar
-- are removed here: the seed's 'gcat' code, and the 'gcat_orgs' rows for the code and for the
-- names GCAT gives HCI. A name that another of EchoStar's codes also carries stays. The
-- satellites themselves move at the next graph build.
--
-- One DELETE of a few rows of a small table: no lock a reader would notice, and a second run
-- finds nothing left to remove.
DELETE FROM operator_alias a
USING operator o
WHERE o.operator_id = a.operator_id AND o.canonical_name = 'EchoStar'
  AND (
      (a.source IN ('gcat', 'gcat_orgs') AND a.alias = 'HCI')
      OR (
          a.source = 'gcat_orgs'
          AND a.alias IN (
              SELECT unnest(ARRAY[g.short_name, g.name, g.e_name])
              FROM raw_gcat_orgs g WHERE g.code = 'HCI'
          )
          AND NOT EXISTS (
              SELECT 1
              FROM operator_alias held
              JOIN raw_gcat_orgs g ON g.code = held.alias
              WHERE held.operator_id = a.operator_id AND held.source = 'gcat_orgs'
                AND held.alias <> 'HCI'
                AND a.alias IN (g.short_name, g.name, g.e_name)
          )
      )
  );
