import { NextResponse } from "next/server";
import { pool } from "@/lib/db";

export const dynamic = "force-dynamic";

export async function GET() {
  const headers = { "Cache-Control": "no-store" };
  try {
    // Use the web role, bypass the shared cache and test both data and permissions.
    const { rows } = await pool.query(
      `SELECT EXISTS (SELECT FROM web_term)
          AND EXISTS (SELECT FROM web_members WHERE active)
          AND EXISTS (SELECT FROM searchable_speeches WHERE term_number=15 AND search IS NOT NULL)
          AND EXISTS (SELECT FROM term_votes WHERE term_number=15)
          AND EXISTS (SELECT FROM candidacies WHERE election_code='RK_2023') AS ready`,
      [],
    );
    if (rows[0]?.ready) {
      return NextResponse.json({ ok: true, release: process.env.RK_WEB_REVISION }, { headers });
    }
  } catch {
    // Keep connection details and database errors private.
  }
  return NextResponse.json({ ok: false }, { status: 503, headers });
}
