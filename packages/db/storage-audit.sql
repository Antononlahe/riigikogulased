-- PostgreSQL 18, psql. Read-only inventory for the public schema at migration 0027 or later.
-- Output contains sizes, index definitions and aggregate counts, no names or speech text.
-- Run with a read-only role, e.g. psql -X -v ON_ERROR_STOP=1 -f storage-audit.sql
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';

SELECT current_timestamp AS observed_at, current_setting('server_version') AS pg_version,
       pg_database_size(current_database()) AS database_bytes,
       pg_size_pretty(pg_database_size(current_database())) AS database_size,
       d.stats_reset
FROM pg_stat_database d WHERE d.datname = current_database();

-- pg_table_size includes TOAST. Adding it to indexes gives total, subject to rounding.
SELECT relname, round(pg_table_size(relid)/1048576.0,2) AS table_mib,
       round(pg_indexes_size(relid)/1048576.0,2) AS indexes_mib,
       round(pg_total_relation_size(relid)/1048576.0,2) AS total_mib,
       n_live_tup AS est_live, n_dead_tup AS est_dead, last_autovacuum
FROM pg_stat_user_tables WHERE schemaname = 'public'
ORDER BY pg_total_relation_size(relid) DESC LIMIT 20;

SELECT relname, indexrelname, pg_relation_size(indexrelid) AS index_bytes,
       round(pg_relation_size(indexrelid)/1048576.0,2) AS index_mib,
       idx_scan, last_idx_scan
FROM pg_stat_user_indexes WHERE schemaname = 'public'
ORDER BY pg_relation_size(indexrelid) DESC LIMIT 20;

-- Confirm the actual definitions. A zero scan count alone never proves redundancy.
SELECT i.indexrelid::regclass AS index_name, i.indisvalid, i.indisready, i.indislive,
       i.indisunique, i.indisreplident, c.reloptions, pg_get_indexdef(i.indexrelid) AS definition
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indrelid = 'public.member_speeches'::regclass ORDER BY 1;

-- This only reports potential savings if both valid, standalone, simple-column GINs
-- exist with the same keys, opclasses, collation, options and no predicates.
SELECT a.indexrelid::regclass AS keep_index, b.indexrelid::regclass AS extra_index,
       pg_relation_size(b.indexrelid) AS extra_bytes,
       round(pg_relation_size(b.indexrelid)/1048576.0,2) AS extra_mib
FROM pg_index a JOIN pg_index b ON a.indrelid = b.indrelid
JOIN pg_class ca ON ca.oid = a.indexrelid JOIN pg_class cb ON cb.oid = b.indexrelid
JOIN pg_am am ON am.oid = ca.relam AND am.oid = cb.relam
JOIN pg_opclass op ON op.oid = a.indclass[0]
JOIN pg_attribute att ON att.attrelid = a.indrelid AND att.attnum = a.indkey[0]
WHERE a.indrelid = 'public.member_speeches'::regclass
  AND a.indexrelid = to_regclass('public.member_speeches_trgm_idx')
  AND b.indexrelid = to_regclass('public.member_speeches_text_trgm_idx')
  AND am.amname = 'gin' AND op.opcname = 'gin_trgm_ops' AND att.attname = 'text'
  AND a.indnatts = 1 AND b.indnatts = 1 AND a.indkey = b.indkey
  AND a.indclass = b.indclass AND a.indcollation = b.indcollation AND a.indoption = b.indoption
  AND ca.reloptions IS NOT DISTINCT FROM cb.reloptions
  AND a.indexprs IS NULL AND b.indexprs IS NULL AND a.indpred IS NULL AND b.indpred IS NULL
  AND a.indisvalid AND b.indisvalid AND a.indisready AND b.indisready
  AND a.indislive AND b.indislive AND NOT a.indisunique AND NOT b.indisunique
  AND NOT a.indisreplident AND NOT b.indisreplident
  AND NOT EXISTS (SELECT FROM pg_constraint WHERE conindid IN (a.indexrelid,b.indexrelid));

-- Calendar range is a coverage check, not a guarantee of completeness inside the range.
SELECT count(*) AS votes, min(v.voted_at) AS first_vote, max(v.voted_at) AS last_vote,
       count(*) FILTER (WHERE st.term_id IS NULL) AS missing_term,
       count(*) FILTER (WHERE se.id IS NULL) AS missing_session,
       count(*) FILTER (WHERE se.id IS NOT NULL AND st.term_id IS DISTINCT FROM se.term_id) AS term_conflicts
FROM public.votes v LEFT JOIN public.sittings st ON st.id = v.sitting_id
LEFT JOIN public.sessions se ON se.id = st.session_id;
SELECT to_regclass('public.searchable_speeches') IS NOT NULL AS compact_schema \gset
\if :compact_schema
SELECT term_number, count(*) AS speeches, min(sitting_date) AS first_day,
       max(sitting_date) AS last_day,
       count(*) FILTER (WHERE search IS NULL AND lemma_text IS NULL) AS missing_search,
       count(search) AS legacy_vectors, count(lemma_text) AS compact_rows,
       sum(pg_column_size(text)) AS text_bytes, sum(pg_column_size(search)) AS vector_bytes,
       sum(pg_column_size(lemma_text)) AS lemma_bytes
FROM public.member_speeches GROUP BY term_number;
\else
SELECT count(*) AS speeches, min(sitting_date) AS first_day, max(sitting_date) AS last_day,
       count(*) FILTER (WHERE search IS NULL) AS missing_search,
       sum(pg_column_size(text)) AS text_bytes, sum(pg_column_size(search)) AS vector_bytes
FROM public.member_speeches;
\endif

COMMIT;
