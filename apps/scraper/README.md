# Scraper

Python CLI that crawls the Riigikogu vote archive and writes to Postgres.

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --frozen --extra dev
cp .env.example .env       # set a local DATABASE_URL
```

## Commands

```bash
# Backfill a date range (inclusive). Idempotent — rerunning skips
# votes already in the DB.
uv run parteidistsipliin-scraper backfill --from 2023-04-10 --to 2024-12-31

# Resume through yesterday in Tallinn with a three-day overlap.
uv run parteidistsipliin-scraper daily

# Refresh the verified roster, committees and districts.
uv run parteidistsipliin-scraper members
uv run parteidistsipliin-scraper erakond --refresh
uv run --frozen --extra nlp parteidistsipliin-scraper verbatims
uv run parteidistsipliin-scraper election --election-code RK_2027 --refresh
```

## Layout

- `api_client.py` — polite async httpx client for api.riigikogu.ee (1 req/s throttle, 429/5xx +
  transport-error retries, CC-BY-SA User-Agent). `ariregister_client.py` is the sibling client
  for the äriregister party registry.
- `api_parse.py` / `api_models.py` — pydantic models + helpers that turn API JSON into rows.
- `db.py` — psycopg-based writers (`upsert_member`, `write_voting`, `apply_migrations`, …).
- `cli.py` — Typer commands (`backfill`, `daily`, `members`, `erakond`, `eurovoc`, `rebuild`, …)
  that wire client + parse + db together.

The `parsers/` package is an empty placeholder: the HTML parsers were removed in the v0.2 API
cutover. Reintroduce one only if a concrete API data gap appears.

## Tests and operations

Run `uv run --frozen --extra dev pytest -q`. Database tests require a dedicated
`TEST_DATABASE_URL` ending in a database name with the suffix `_test`. The suite
uses local fixtures and PostgreSQL. It makes no upstream requests.

The [operations guide](../../docs/elections-2027.md) covers the encrypted source
deltas, `verify-archive`, term activation and recovery. Keep private candidate XML and
roster snapshots outside version control. The [storage guide](../../docs/storage.md)
covers the optional verified `compact-speeches` conversion.
