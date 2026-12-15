-- Save these aggregate-only reports before and after a restoration or switchover.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL timezone='Europe/Tallinn';
SELECT number,election_code,declared_on,started_on AS first_session,ended_on,published,
 count(*) FILTER(WHERE mt.confirmed) AS confirmed,
 count(*) FILTER(WHERE mt.active) AS active_at_close
FROM riigikogu_terms t LEFT JOIN member_terms mt ON mt.term_number=t.number
WHERE t.election_code IS NOT NULL GROUP BY t.id ORDER BY t.number;

SELECT term_number,to_char(voted_at,'YYYY-MM') AS month,count(*) AS divisions,
       md5(string_agg(riigikogu_uuid::text,',' ORDER BY riigikogu_uuid)) AS vote_id_fingerprint
FROM term_votes GROUP BY 1,2 ORDER BY 1,2;

SELECT v.term_number,count(*) AS ballots,
       count(*) FILTER(WHERE v.vote_type_slug NOT IN (SELECT slug FROM procedural_vote_types)) AS eligible,
       count(*) FILTER(WHERE b.choice<>'absent' AND v.vote_type_slug NOT IN
           (SELECT slug FROM procedural_vote_types)) AS present
FROM ballots b JOIN term_votes v ON v.id=b.vote_id GROUP BY 1 ORDER BY 1;

SELECT term_number,sitting_date,count(*) AS speeches,
       count(*) FILTER(WHERE search IS NULL) AS missing_lemmas,
       md5(string_agg(speech_key,',' ORDER BY speech_key)) AS speech_id_fingerprint
FROM searchable_speeches GROUP BY 1,2 ORDER BY 1,2;

SELECT s.term_number,count(*) AS preserved_outside_service FROM member_speeches s
JOIN service_windows w USING (term_number,member_id)
WHERE NOT (s.sitting_date <@ w.served) GROUP BY 1 ORDER BY 1;

SELECT election_code,count(*) candidates,count(personal_votes) counted,
       sum(personal_votes) votes,count(*) FILTER(WHERE elected) elected,
       count(*) FILTER(WHERE elected AND member_id IS NULL) unlinked_winners
FROM candidacies GROUP BY 1 ORDER BY 1;
SELECT year,count(*) records,sum(spent_eur) spent FROM member_expenses GROUP BY 1 ORDER BY 1;
SELECT * FROM hundred_day_counts ORDER BY term_number;
COMMIT;
