SELECT speech_key AS "speechKey", spoken_at AS "spokenAt",
            sitting_date::text AS "sittingDate", sitting_type AS "sittingType",
            agenda_title AS "agendaTitle", steno_link AS link,
            btrim(left(text, 240)) AS opening,
            word_count AS "wordCount"
       FROM web_speeches
      WHERE member_id = $1
        AND ($2::int IS NULL OR extract(year FROM spoken_at) = $2)
        AND ($3::text IS NULL OR sitting_type = $3)
      ORDER BY __ORDER__
      LIMIT 30 OFFSET $4