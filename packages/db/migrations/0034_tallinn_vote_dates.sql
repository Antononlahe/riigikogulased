-- Party membership dates are local civil dates. pg_restore can refresh this
-- materialized view in UTC even though the writer uses Europe/Tallinn.
-- Keep the scoring rules from 0029 and make just the date comparison explicit.
CREATE OR REPLACE VIEW member_vote_alignment AS
WITH party_line AS (
 SELECT vote_id, faction_id AS party_id,
        count(*) FILTER (WHERE choice='yes') yes_n,
        count(*) FILTER (WHERE choice='no') no_n,
        count(*) FILTER (WHERE choice='abstain') abstain_n,
        count(*) FILTER (WHERE choice IN ('yes','no','abstain')) registered_n
 FROM ballots WHERE faction_id IS NOT NULL GROUP BY vote_id, faction_id
), scoring AS (
 SELECT b.vote_id,b.member_id,b.choice,b.faction_id IS NOT NULL AS in_faction,
        v.vote_type_slug IN (SELECT slug FROM procedural_vote_types) AS is_procedural,
        coalesce(b.faction_id, (
          SELECT e.party_id FROM member_erakond_terms e
          WHERE e.member_id=b.member_id AND e.term_number=v.term_number
            AND e.party_id IS NOT NULL
            AND (e.started_on IS NULL OR
                 e.started_on <= (v.voted_at AT TIME ZONE 'Europe/Tallinn')::date)
            AND (e.ended_on IS NULL OR
                 e.ended_on > (v.voted_at AT TIME ZONE 'Europe/Tallinn')::date)
          ORDER BY e.started_on DESC NULLS LAST,e.id DESC LIMIT 1
        )) AS scoring_party_id
 FROM ballots b JOIN term_votes v ON v.id=b.vote_id
)
SELECT
  s.vote_id, s.member_id, s.scoring_party_id AS party_id, s.choice AS member_choice,
  s.is_procedural,
  CASE
    WHEN (pl.yes_n     - CASE WHEN s.in_faction AND s.choice = 'yes'     THEN 1 ELSE 0 END) * 2
       > (pl.registered_n - CASE WHEN s.in_faction AND s.choice IN ('yes','no','abstain') THEN 1 ELSE 0 END)
      THEN 'yes'
    WHEN (pl.no_n      - CASE WHEN s.in_faction AND s.choice = 'no'      THEN 1 ELSE 0 END) * 2
       > (pl.registered_n - CASE WHEN s.in_faction AND s.choice IN ('yes','no','abstain') THEN 1 ELSE 0 END)
      THEN 'no'
    WHEN (pl.abstain_n - CASE WHEN s.in_faction AND s.choice = 'abstain' THEN 1 ELSE 0 END) * 2
       > (pl.registered_n - CASE WHEN s.in_faction AND s.choice IN ('yes','no','abstain') THEN 1 ELSE 0 END)
      THEN 'abstain'
    ELSE NULL
  END AS party_majority_choice
FROM scoring s
JOIN party_line pl ON pl.vote_id = s.vote_id AND pl.party_id = s.scoring_party_id
WHERE s.scoring_party_id IS NOT NULL;

REFRESH MATERIALIZED VIEW ballot_alignment;
