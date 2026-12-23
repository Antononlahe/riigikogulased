SELECT EXISTS (SELECT FROM web_term)
          AND EXISTS (SELECT FROM web_members WHERE active)
          AND EXISTS (SELECT FROM searchable_speeches WHERE term_number=15 AND search IS NOT NULL)
          AND EXISTS (SELECT FROM term_votes WHERE term_number=15)
          AND EXISTS (SELECT FROM candidacies WHERE election_code='RK_2023') AS ready