# Archive corrections

Keep aggregate changes and public evidence here. Keep identity reviews and source snapshots in the private archive.

| Date | Term | Source | Change | Verification |
| --- | --- | --- | --- | --- |
| 2026-12-15 | XV | [RK 2023](https://opendata.valimised.ee/api/RK_2023/) | Read the independent candidate block in the national result. | 958 → 968 candidates, 604,411 → 610,299 votes, 101 seats unchanged. |
| 2026-12-15 | XV | [Riigikogu API](https://api.riigikogu.ee) | Faction attendance now excludes the same procedural votes as member attendance. | On the original 598-vote sample, pooled attendance changed from 32,770/43,099 to 30,734/34,796. |

For a further correction include the verified date, affected identifiers, reason, public source URL, counts before and after the change, and the archive version. The entries above describe local replay checks. Record live publication separately.

## XV baseline on 15 December 2026

This local replay uses the public archive from 10 April 2023 through the 15 December 2026 API snapshot. The final day can still receive corrections. Preserve the last completed sitting separately when freezing XV.

| Check | Result |
| --- | --- |
| [Riigikogu votes](https://api.riigikogu.ee/api/votings) | 598 → 2,532 unique votes, all 1,934 missing votes recovered. All official IDs and terms matched, with no missing sessions. |
| Ballots | 221,259 stored. Of 185,840 eligible ballots, 163,182 counted as present. |
| [Parliamentary roster](https://api.riigikogu.ee/api/plenary-members) | 101 current MPs. The 130 parliamentary IDs in the votes have 152 official role intervals. Two people had only a same-day start and end. 128 have a positive service interval. |
| [Transcripts](https://api.riigikogu.ee/api/steno/verbatims) | 499 → 552 cached sittings. Of 86,366 name matches of at least 60 characters, 73,451 fell within service dates. All indexed keys, dates and speaker IDs matched the archive. Every indexed entry had search data. |
| Expense rows | 335 of 335 matched, across 114 rows for 2023, 111 for 2024 and 110 for 2025. |
| Candidate links | All 130 parliamentary IDs linked to 2023 candidates. Eight winners lacked a matching parliamentary ID in this archive. Election totals still include every winner. |
| First 100 days from 1 April 2023 | 69 eligible votes, 6,072 of 6,767 eligible ballots present, 4,897 of 4,909 scored ballots aligned and 8,332 transcript entries. The comparison still needs independent sign-off. |

The [service file](../apps/scraper/cache/api/service/15.json) contains dates from each parliamentary profile's membership roles. Intervals end on the first day outside service. Role changes with no break form a continuous period. Entries outside service remain in the compressed source archive. Existing database rows outside service are excluded from the public views and remain recoverable.

The [2023 link file](../apps/scraper/cache/election/RK_2023/verified-members.json) contains only public identifiers and the candidate report digest. We checked 28 missing biography links against a unique full name and birth date. Three additional name variants matched by name history or shortened given names, birth date and electoral district. No additional birth dates or contact details are needed in this file. A changed candidate report invalidates these links. Explicit operator reviews take priority.


## 15 December 2026 follow-up

The [release](https://github.com/Antononlahe/riigikogulased/actions/runs/49529794898) confirmed the live XV backfill from 2,284 to 2,532 votes. The [same-day refresh](https://github.com/Antononlahe/riigikogulased/actions/runs/49531734261) brought the total to 2,534 votes and 221,461 ballots.

The [official transcripts](https://api.riigikogu.ee/api/steno/verbatims) for 2 September through 15 October contained revisions across 21 sittings. Comparing the restored identifiers with the API and archive at `8a7d85f` showed 1,273 earlier versions and 940 edits that kept the same speech key. One further text change appeared on 17 February. A local replay with the earlier identifiers reduced the public count through 14 December from 74,689 to 73,416. A second replay changed zero rows. The final day remains provisional.

The same day's full API comparison found 52 more sitting revisions from 16 March through 18 June. The [official feed](https://api.riigikogu.ee/api/steno/verbatims) corrected both wording and start times. Updated gzip files replace the versions at `1ddb8c2`. Local checks covered all 552 sittings. Within these 52, the number of indexed speeches changed from 7,543 entries to 7,576. The replay retired 2,708 earlier speech keys, included 2,741 new ones and produced no changes when repeated. The archive comparison includes a SHA-256 digest of every indexed speech.
