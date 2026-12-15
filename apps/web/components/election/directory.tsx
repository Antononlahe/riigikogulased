"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { Candidate } from "@/lib/election-queries";

type Props = { rows: Candidate[]; year: 2023 | 2027; published: boolean; hasCount: boolean };
const pageSize = 40;

export function Directory({ rows, year, published, hasCount }: Props) {
  const t = useTranslations("election");
  const label = useTranslations("memberDetail.election.mandate");
  const locale = useLocale();
  const [query, setQuery] = useState("");
  const [district, setDistrict] = useState("");
  const [party, setParty] = useState("");
  const [group, setGroup] = useState("");
  const [limit, setLimit] = useState(pageSize);
  const parties = [...new Set(rows.map(r => r.list ?? t("independent")))].sort((a,b) => a.localeCompare(b,"et"));
  const districts = [...new Map(rows.map(r => [r.district,r.districtName])).entries()].sort(([a],[b]) => a-b);
  const filtered = rows.filter(r =>
    (!query || r.name.toLocaleLowerCase("et").includes(query.trim().toLocaleLowerCase("et")) ||
      String(r.registration) === query.trim()) &&
    (!party || (r.list ?? t("independent")) === party) &&
    (!district || String(r.district) === district) &&
    (!group || (group === "incumbent" && r.record) || (group === "elected" && r.elected) ||
      (group === "changed" && r.previousList) || (group === "returning" && r.record && r.servingSlug) ||
      (group === "new" && !r.record && r.servingSlug) ||
      (group === "substitute" && r.elected === false && r.servingSlug) ||
      (group === "unsuccessful" && r.record && r.elected === false))
  );
  const prefix = locale === "en" ? "/en" : "";
  const field = "w-full truncate rounded-md border bg-background px-3 py-2 text-sm";
  return (
    <section className="mt-10">
      <h2 className="font-serif text-2xl font-bold">{t("directory")}</h2>
      <div className="my-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4" onChange={() => setLimit(pageSize)}>
        <input aria-label={t("search")} className={field} type="search" placeholder={t("search")}
          value={query} onChange={e => setQuery(e.target.value)} />
        <select aria-label={t("districts")} className={field} value={district} onChange={e => setDistrict(e.target.value)}>
          <option value="">{t("districts")}</option>
          {districts.map(([n, name]) => <option key={n} value={n}>{n} · {name}</option>)}
        </select>
        <select aria-label={t("lists")} className={field} value={party} onChange={e => setParty(e.target.value)}>
          <option value="">{t("lists")}</option>
          {parties.map(name => <option key={name}>{name}</option>)}
        </select>
        <select aria-label={t("all")} className={field} value={group} onChange={e => setGroup(e.target.value)}>
          <option value="">{t("all")}</option>
          {hasCount && <option value="elected">{t("elected")}</option>}
          {year === 2027 && <>
            <option value="incumbent">{t("incumbent")}</option>
            <option value="changed">{t("changed")}</option>
            {published && <>
              <option value="returning">{t("returning")}</option>
              <option value="new">{t("new")}</option>
              <option value="unsuccessful">{t("unsuccessful")}</option>
            </>}
          </>}
          {published && <option value="substitute">{label("substitute")}</option>}
        </select>
      </div>
      <p className="text-sm text-muted-foreground" aria-live="polite">
        {t("matches", { shown: filtered.length, total: rows.length })}
      </p>
      <ul className="mt-3 divide-y border-y">
        {filtered.slice(0,limit).map(r => (
          <li key={r.registration} className="grid items-start gap-2 py-4 sm:grid-cols-[1fr_auto]">
            <div>
              <h3 className="font-semibold">
                <span className="mr-2 font-mono text-xs font-normal text-muted-foreground">{r.registration}</span>
                {r.servingSlug ? (
                  <a className="underline underline-offset-4" href={`${prefix}/saadik/${r.servingSlug}?term=${year === 2027 ? 16 : 15}`}>{r.name}</a>
                ) : r.name}
              </h3>
              <p className="text-sm">{r.list ?? t("independent")} · {r.districtName}</p>
              {r.previousList && <p className="text-xs text-muted-foreground">2023 · {r.previousList}</p>}
              {year === 2027 && (
                <p className="mt-2 text-sm text-muted-foreground">
                  {r.record ? <>
                    <a className="font-semibold underline underline-offset-4" href={`${prefix}/saadik/${r.record.slug}?term=15`}>
                      XV Riigikogu{r.record.faction && ` · ${r.record.faction}`}
                    </a>
                    {r.record.counted >= 20 && <> · {t("alignment")} {r.record.aligned}/{r.record.counted}</>}
                    {!!r.record.ballots && <> · {t("attendance")} {r.record.present}/{r.record.ballots}</>}
                    {r.record.speeches !== null && <> · {t("speeches")} {r.record.speeches}</>}
                  </> : t("noRecord")}
                </p>
              )}
            </div>
            <div className="text-sm sm:text-right">
              <strong className="tabular-nums">{r.votes === null ? t("pending") : t("votes", { n: r.votes })}</strong>
              {r.elected && <p>{r.mandate ? label(r.mandate.toLowerCase()) : t("elected")}</p>}
              {r.servingSlug && r.elected === false && <p>{label("substitute")}</p>}
              {year === 2027 && r.servingSlug && <p>{t(r.record ? "returning" : "new")}</p>}
            </div>
          </li>
        ))}
      </ul>
      {limit < filtered.length && (
        <button type="button" className="mt-5 rounded border px-4 py-2 text-sm" onClick={() => setLimit(limit + pageSize)}>
          {t("more")}
        </button>
      )}
    </section>
  );
}
