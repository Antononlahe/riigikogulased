import { createHash } from "node:crypto";
import { Pool } from "pg";
import { headers } from "next/headers";
import { unstable_cache } from "next/cache";
import { cache } from "react";

type Term = 15 | 16;

declare global {
  var __termPools: Map<Term, Pool> | undefined;
}

// Separate preview, restore and live data, even when they share a build cache.
const namespace = createHash("sha256").update(process.env.DATABASE_URL ?? "").digest("hex");

const pools = (global.__termPools ??= new Map<Term, Pool>());

// Fixed startup options avoid leaking a visitor's selection through a reused
// connection. Only these two values ever reach PostgreSQL.
function forTerm(term: Term) {
  let pool = pools.get(term);
  if (!pool) {
    const connectionString = process.env.DATABASE_URL;
    if (!connectionString) throw new Error("DATABASE_URL is not set");
    pool = new Pool({ connectionString, max: 5, options: `-c rk.term=${term} -c timezone=Europe/Tallinn` });
    pools.set(term, pool);
  }
  return pool;
}

const latest = unstable_cache(async (): Promise<Term> => {
  const { rows } = await forTerm(15).query(
    "SELECT published FROM riigikogu_terms WHERE number=16",
  );
  return rows[0]?.published ? 16 : 15;
}, ["published-term", namespace], { revalidate: 60 });

export const currentTerm = cache(async () => {
  const requested = (await headers()).get("x-rk-term");
  const published = await latest().catch(() => 15 as const);
  return { term: requested === "15" ? 15 as const : published, published };
});

// Next's data cache includes the term and SQL in its key. Never persist free
// text searches, personal details or arbitrary request parameters in it.
const sharedRows = unstable_cache(async (term: Term, sql: string) =>
  (await forTerm(term).query(sql)).rows, ["term-query-v1", namespace], { revalidate: 300 });

export const pool = {
  async query(sql: string, values?: unknown[]) {
    const { term } = await currentTerm();
    if (!values) return { rows: await sharedRows(term, sql) };
    return forTerm(term).query(sql, values);
  },
};

export const electionRows = unstable_cache(async (year: 2023 | 2027, sql: string) =>
  (await forTerm(15).query(sql, [`RK_${year}`])).rows, ["election-v1", namespace], { revalidate: 30 });
