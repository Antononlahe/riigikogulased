-- Build from the same frozen XV edition as build.sql. The high 32 bits of
-- each occurrence give the document number. Adjacent low bits mean two
-- words separated by a single ordinary space. Punctuation consumes two
-- separators and repeated spaces produce empty fields. Prefix lookup is
-- limited to 48 letters. Exact matching cannot confuse truncated forms.
BEGIN;
SET LOCAL work_mem='96MB';
SET LOCAL maintenance_work_mem='96MB';
SET LOCAL max_parallel_workers_per_gather=0;
SET LOCAL jit=off;
CREATE TABLE pilot.positions AS
SELECT left(f.token,64) COLLATE "C" AS token,
       array_agg((d.ord::bigint << 32) + f.pos ORDER BY d.ord,f.pos) AS occurrences
  FROM pilot.docs d JOIN member_speeches s ON s.id=d.id
 CROSS JOIN LATERAL string_to_table(
   regexp_replace(lower(s.text),'[^[:alnum:]_ ]','  ','g'),' '
 ) WITH ORDINALITY AS f(token,pos)
 WHERE length(f.token)>=2
 GROUP BY 1 ORDER BY 1;
ALTER TABLE pilot.positions ADD PRIMARY KEY (token);
ANALYZE pilot.positions;
COMMIT;
