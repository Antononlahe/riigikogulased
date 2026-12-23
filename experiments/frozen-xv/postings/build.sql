-- Build on an isolated copy of the exact published XV data. This is a frozen
-- search index. Never point it at a live writer or use it for an unpublished term.
BEGIN ISOLATION LEVEL REPEATABLE READ;
SET LOCAL rk.term = 15;
SET LOCAL TimeZone = 'Europe/Tallinn';
SET LOCAL work_mem='96MB';
SET LOCAL maintenance_work_mem='96MB';
SET LOCAL max_parallel_workers_per_gather=0;
SET LOCAL jit=off;
CREATE SCHEMA pilot;
CREATE TABLE pilot.docs AS
SELECT row_number() OVER (ORDER BY s.spoken_at DESC NULLS LAST, s.speech_key)::integer AS ord,
       s.id, s.member_id, s.party_short_name
  FROM attributed_speeches s JOIN web_members m ON m.id=s.member_id
 WHERE s.term_number=selected_term() AND selected_term()=15
 ORDER BY ord;
ALTER TABLE pilot.docs ADD PRIMARY KEY(ord);
CREATE UNIQUE INDEX docs_source ON pilot.docs (id);
ANALYZE pilot.docs;
CREATE TABLE pilot.lemmas AS
SELECT w.token COLLATE "C" AS token, array_agg(d.ord ORDER BY d.ord) AS docs
  FROM pilot.docs d JOIN searchable_speeches s ON s.id=d.id
  CROSS JOIN LATERAL unnest(tsvector_to_array(s.search)) w(token)
 WHERE length(w.token) BETWEEN 2 AND 48
 GROUP BY 1 ORDER BY 1;
ALTER TABLE pilot.lemmas ADD PRIMARY KEY (token);
ANALYZE pilot.lemmas;
COMMIT;
