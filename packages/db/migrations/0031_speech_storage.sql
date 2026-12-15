-- New rows store the lemma stream instead of the larger positional vector. Old
-- rows keep their vectors until a verified re-lemma pass. Maintain one FTS index.
ALTER TABLE member_speeches ADD COLUMN lemma_text text;
CREATE INDEX member_speeches_vector_idx ON member_speeches USING gin
 ((coalesce(search, to_tsvector('simple'::regconfig, lemma_text))));
DROP INDEX member_speeches_fts_idx;
-- Combine adjoining roles and keep gaps between mandates. A former MP can
-- still appear as a minister in the same parliament's transcript archive.
CREATE VIEW service_windows AS
 SELECT term_number,member_id,range_agg(daterange(started_on,ended_on,'[)')) AS served
 FROM service_periods GROUP BY term_number,member_id;

CREATE VIEW searchable_speeches AS
 SELECT id,member_id,term_number,speech_key,speaker_uuid,spoken_at,sitting_date,sitting_type,
        agenda_title,steno_link,text,word_count,
        coalesce(search,to_tsvector('simple'::regconfig,lemma_text)) AS search
 FROM member_speeches
 LEFT JOIN service_windows USING(term_number,member_id)
 WHERE served IS NULL OR sitting_date <@ served;
CREATE VIEW web_speeches AS SELECT * FROM searchable_speeches WHERE term_number=selected_term();

-- Match the affiliation on the day of the speech, including for party searches.
CREATE VIEW attributed_speeches AS
 SELECT s.*,p.short_name AS party_short_name,p.id AS party_id
 FROM searchable_speeches s
 LEFT JOIN LATERAL (
     SELECT party_id FROM member_faction_terms
     WHERE member_id=s.member_id AND term_number=s.term_number AND started_on<=s.sitting_date
       AND (ended_on IS NULL OR ended_on>s.sitting_date)
     ORDER BY started_on DESC,id DESC LIMIT 1
 ) f ON true
 LEFT JOIN LATERAL (
     SELECT party_id FROM member_erakond_terms
     WHERE member_id=s.member_id AND term_number=s.term_number
       AND (started_on IS NULL OR started_on<=s.sitting_date)
       AND (ended_on IS NULL OR ended_on>s.sitting_date)
     ORDER BY started_on DESC NULLS LAST,id DESC LIMIT 1
 ) e ON f.party_id IS NULL
 LEFT JOIN parties p ON p.id=coalesce(f.party_id,e.party_id);

CREATE VIEW hundred_day_counts AS
WITH windows AS (
 SELECT number,declared_on FROM riigikogu_terms
 WHERE published AND (now() AT TIME ZONE 'Europe/Tallinn')::date >= declared_on+100
), events AS (
 SELECT v.id, w.number FROM windows w JOIN term_votes v ON v.term_number=w.number
 WHERE (v.voted_at AT TIME ZONE 'Europe/Tallinn')::date >= w.declared_on
   AND (v.voted_at AT TIME ZONE 'Europe/Tallinn')::date < w.declared_on+100
   AND v.vote_type_slug NOT IN (SELECT slug FROM procedural_vote_types)
)
SELECT w.number AS term_number, w.declared_on,
 (SELECT count(*) FROM events e WHERE e.number=w.number) AS vote_count,
 a.ballot_count,a.present_count,d.scored,d.aligned,
 (SELECT count(*) FROM searchable_speeches s WHERE s.term_number=w.number
    AND s.sitting_date>=w.declared_on AND s.sitting_date<w.declared_on+100) AS speech_count
FROM windows w
CROSS JOIN LATERAL (
 SELECT count(*) ballot_count,count(*) FILTER (WHERE choice<>'absent') present_count
 FROM events e JOIN ballots b ON b.vote_id=e.id WHERE e.number=w.number
) a
CROSS JOIN LATERAL (
 SELECT count(*) scored, count(*) FILTER (WHERE member_choice=party_majority_choice) aligned
 FROM events e JOIN ballot_alignment ba ON ba.vote_id=e.id
 WHERE e.number=w.number AND ba.party_majority_choice IS NOT NULL
    AND ba.member_choice IN ('yes','no','abstain') AND NOT ba.is_procedural
) d;
