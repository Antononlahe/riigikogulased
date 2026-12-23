-- Only two simple words separated by one ordinary space. In this case
-- websearch combines both lemmas. A raw match requires adjacent positions.
WITH matches AS (
    (SELECT unnest(docs) AS ord FROM pilot.lemmas
      WHERE NOT $9 AND token=lower(split_part($1,' ',1))
     INTERSECT
     SELECT unnest(docs) AS ord FROM pilot.lemmas
      WHERE NOT $9 AND token=lower(split_part($1,' ',2)))
    UNION
    SELECT (positions.loc >> 32)::int AS ord
    FROM (
      SELECT unnest(occurrences) AS loc FROM pilot.positions
       WHERE token=lower(split_part($1,' ',1))
      INTERSECT
      SELECT unnest(occurrences)-1 AS loc FROM pilot.positions
       WHERE token >= lower(split_part($1,' ',2)) AND token < lower(split_part($1,' ',2)) || chr(1114111)
         AND (NOT $9 OR token=lower(split_part($1,' ',2)))
    ) positions
    ),
    page_ids AS MATERIALIZED (
      SELECT d.id, count(*) OVER ()::int AS total
        FROM matches h JOIN pilot.docs d USING(ord)
       WHERE ($6::int IS NULL OR d.member_id=$6)
         AND ($7::text IS NULL OR d.party_short_name=$7)
         AND (SELECT selected_term())=15
         AND $2::text IS NOT NULL
       ORDER BY h.ord LIMIT $3 OFFSET $8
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