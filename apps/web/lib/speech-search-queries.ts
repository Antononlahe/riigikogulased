import { pool } from "./db";
import { HL_START, HL_END, prefixHighlightQuery, type SpeechHit } from "./speech-search";

// Match strategy: the `search` tsvector indexes Vabamorf base-form LEMMAS, so a base-form
// query ("kool") matches every inflection in the corpus. The web app can't lemmatise the
// query itself (no Estonian lemmatiser in Node), so an inflected query ("koolis") won't hit
// the lemma index — a `pg_trgm` word-start regex (`~* '\mkoolis'`) over the raw text is the
// fallback that still finds it (trigram GIN since migration 0026 supports regex, so the
// corpus-wide scan is indexable). Word-start, not substring: ILIKE '%ema%' used to match
// mid-word ("teema", "probleemat"), flooding results with hits ts_headline can't highlight.
// `exact` mode drops the lemma index and requires the typed phrase as whole words (`\m…\M`).
// Highlighting uses ts_headline with non-HTML sentinel markers; the client wraps them in
// <mark> as React text nodes (XSS-safe). ts_headline only highlights exact forms in the raw
// text; lemma-only matches fall back to the opening fragment, which is acceptable.

export type SpeechSearchResult = { hits: SpeechHit[]; total: number };

/** Full-text search over stenogram speeches: the whole corpus by default, optionally
 *  narrowed to one member (member-page box) or one party (signature-word drill-down).
 *  Newest first, paged by `offset`; `total` is the full match count so the client can
 *  show "N found" and a load-more button. ts_headline runs only on the returned page
 *  (the inner query sorts/limits first — headline over every match of a common word
 *  would dominate the query). */
export async function searchSpeeches(
  q: string,
  opts: { memberId?: number; party?: string; limit?: number; offset?: number; exact?: boolean } = {},
): Promise<SpeechSearchResult> {
  const query = q.trim();
  if (query.length < 2) return { hits: [], total: 0 };
  const exact = opts.exact ?? false;
  const rx = `\\m${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}${exact ? "\\M" : ""}`;
  const headlineOpts =
    `StartSel=${HL_START}, StopSel=${HL_END}, ` +
    "MaxFragments=2, FragmentDelimiter= … , MinWords=5, MaxWords=20, ShortWord=2";
  // Prefix query so inflections/compounds highlight; empty falls back to plain lexeme
  // highlight — which is exactly what exact mode wants.
  const hq = exact ? "" : prefixHighlightQuery(query);
  // Keep the two GIN scans separate. A BitmapOr can rebuild the expensive
  // lemma vector for every regex candidate. UNION counts a double match once.
  // The unfiltered path only needs the dated party for the final page.
  // Limit attribution to the matches in each branch for party searches.
  // SQL fragments are fixed strings. All user input stays in parameters.
  const source = opts.party == null ? "searchable_speeches" : "attributed_speeches";
  const partyFilter = opts.party == null ? "$7::text IS NULL" : "ms.party_short_name = $7::text";
  const candidates = `
      SELECT ms.id, ms.member_id, ms.spoken_at, ms.speech_key
      FROM ${source} ms
      WHERE ms.term_number = (SELECT selected_term())
        AND ($6::int IS NULL OR ms.member_id = $6)
        AND ${partyFilter}`;
  const { rows } = await pool.query(
    `
    WITH matches AS (
      ${candidates} AND NOT $9 AND ms.search @@ websearch_to_tsquery('simple', $1)
      UNION
      ${candidates} AND ms.text ~* $2
    ),
    page_ids AS MATERIALIZED (
      SELECT h.id, count(*) OVER ()::int AS total
      FROM matches h
      JOIN web_members m ON m.id = h.member_id
      ORDER BY h.spoken_at DESC NULLS LAST, h.speech_key
      LIMIT $3 OFFSET $8
    ),
    page AS (
      SELECT ms.speech_key, ms.spoken_at, ms.sitting_date, ms.sitting_type,
             ms.agenda_title, ms.steno_link, ms.text, m.full_name, m.slug,
             ms.party_short_name, p.total
      FROM page_ids p
      JOIN attributed_speeches ms ON ms.id = p.id
      JOIN web_members m ON m.id = ms.member_id
    )
    SELECT page.speech_key AS "speechKey",
           page.spoken_at AS "spokenAt",
           page.sitting_date::text AS "sittingDate",
           page.sitting_type AS "sittingType",
           page.agenda_title AS "agendaTitle",
           page.steno_link AS link,
           page.full_name AS "fullName", page.slug,
           page.party_short_name AS "partyShortName",
           page.total,
           ts_headline('simple', page.text,
             CASE WHEN $5 = '' THEN plainto_tsquery('simple', $1) ELSE to_tsquery('simple', $5) END,
             $4) AS snippet
    FROM page
    ORDER BY page.spoken_at DESC NULLS LAST, page.speech_key
    `,
    [
      query,
      rx,
      opts.limit ?? 20,
      headlineOpts,
      hq,
      opts.memberId ?? null,
      opts.party ?? null,
      Math.max(opts.offset ?? 0, 0),
      exact,
    ],
  );
  const total = (rows[0]?.total as number | undefined) ?? 0;
  const hits = rows.map(({ total: _t, ...r }) => ({
    ...r,
    spokenAt: r.spokenAt ? new Date(r.spokenAt).toISOString() : null,
  })) as SpeechHit[];
  return { hits, total };
}
