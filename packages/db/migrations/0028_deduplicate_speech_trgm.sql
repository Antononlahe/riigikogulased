-- 0012 and 0026 both build a trigram GIN on the full speech text.
-- apply_migrations runs in a transaction. This short DDL needs an exclusive
-- table lock. For a live site, remove the verified duplicate CONCURRENTLY
-- in a separate autocommit session beforehand. This then becomes a no-op.
SET LOCAL lock_timeout = '2s';

DO $dedup$
DECLARE
    original regclass := to_regclass('public.member_speeches_trgm_idx');
    added regclass := to_regclass('public.member_speeches_text_trgm_idx');
BEGIN
    IF original IS NULL OR added IS NULL THEN
        RETURN;
    END IF;

    -- Refuse drift, partial or failed builds, and nonstandard index settings.
    IF NOT EXISTS (
        SELECT 1
        FROM pg_index a JOIN pg_index b ON a.indrelid = b.indrelid
        JOIN pg_class ca ON ca.oid = a.indexrelid
        JOIN pg_class cb ON cb.oid = b.indexrelid
        JOIN pg_am am ON am.oid = ca.relam AND am.oid = cb.relam
        JOIN pg_opclass op ON op.oid = a.indclass[0]
        JOIN pg_attribute att ON att.attrelid = a.indrelid AND att.attnum = a.indkey[0]
        WHERE a.indexrelid = original AND b.indexrelid = added
          AND a.indrelid = 'public.member_speeches'::regclass
          AND am.amname = 'gin' AND op.opcname = 'gin_trgm_ops' AND att.attname = 'text'
          AND a.indnatts = 1 AND b.indnatts = 1 AND a.indkey = b.indkey
          AND a.indclass = b.indclass AND a.indcollation = b.indcollation
          AND a.indoption = b.indoption
          AND ca.reloptions IS NULL AND cb.reloptions IS NULL
          AND a.indexprs IS NULL AND b.indexprs IS NULL
          AND a.indpred IS NULL AND b.indpred IS NULL
          AND a.indisvalid AND b.indisvalid AND a.indisready AND b.indisready
          AND a.indislive AND b.indislive AND NOT a.indisunique AND NOT b.indisunique
          AND NOT a.indisreplident AND NOT b.indisreplident
          AND NOT EXISTS (SELECT FROM pg_constraint WHERE conindid IN (original, added))
    ) THEN
        RAISE EXCEPTION 'Speech trigram indexes differ or are invalid. Inspect before cleanup.';
    END IF;
    DROP INDEX public.member_speeches_text_trgm_idx;
END
$dedup$;
