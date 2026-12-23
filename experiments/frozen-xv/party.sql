WITH matches AS (
      SELECT ms.id, ms.member_id, ms.spoken_at, ms.speech_key
      FROM attributed_speeches ms
      WHERE ms.term_number = (SELECT selected_term())
        AND ($6::int IS NULL OR ms.member_id = $6)
        AND ms.party_short_name = $7::text AND NOT $9 AND ms.search @@ websearch_to_tsquery('simple', $1)
      UNION
      SELECT ms.id, ms.member_id, ms.spoken_at, ms.speech_key
      FROM attributed_speeches ms
      WHERE ms.term_number = (SELECT selected_term())
        AND ($6::int IS NULL OR ms.member_id = $6)
        AND ms.party_short_name = $7::text AND ms.text ~* $2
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