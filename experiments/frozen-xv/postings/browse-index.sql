-- Build from the same frozen XV edition as build.sql.
BEGIN;
SET LOCAL rk.term=15;
SET LOCAL timezone='Europe/Tallinn';
SET LOCAL jit=off;
CREATE TABLE pilot.browse AS
SELECT d.member_id,d.id,s.spoken_at,s.sitting_type,length(s.text) AS chars
FROM pilot.docs d JOIN web_speeches s ON s.id=d.id
ORDER BY d.member_id,d.id;
CREATE INDEX browse_member ON pilot.browse (member_id);
ANALYZE pilot.browse;
COMMIT;
