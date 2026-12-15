-- New rows store the lemma stream instead of the larger positional vector. Old
-- rows keep their vectors until a verified re-lemma pass. Maintain one FTS index.
ALTER TABLE member_speeches ADD COLUMN lemma_text text;
CREATE INDEX member_speeches_vector_idx ON member_speeches USING gin
 ((coalesce(search, to_tsvector('simple'::regconfig, lemma_text))));
DROP INDEX member_speeches_fts_idx;
CREATE VIEW searchable_speeches AS
 SELECT id,member_id,term_number,speech_key,speaker_uuid,spoken_at,sitting_date,sitting_type,
        agenda_title,steno_link,text,word_count,
        coalesce(search,to_tsvector('simple'::regconfig,lemma_text)) AS search
 FROM member_speeches;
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
