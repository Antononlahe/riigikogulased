-- Keep earlier texts for audit. All public queries, including signatures and
-- the 100-day review, use only the latest accepted version of a sitting.
ALTER TABLE member_speeches ADD COLUMN superseded boolean NOT NULL DEFAULT false;

CREATE OR REPLACE VIEW searchable_speeches AS
 SELECT id,member_id,term_number,speech_key,speaker_uuid,spoken_at,sitting_date,sitting_type,
        agenda_title,steno_link,text,word_count,
        coalesce(search,to_tsvector('simple'::regconfig,lemma_text)) AS search
 FROM member_speeches
 LEFT JOIN service_windows USING(term_number,member_id)
 WHERE NOT superseded AND (served IS NULL OR sitting_date <@ served);
