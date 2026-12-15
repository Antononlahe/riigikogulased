import { getTranslations, setRequestLocale } from "next-intl/server";
import { SiteHeader } from "@/components/site-header";
import { SiteFooter } from "@/components/site-footer";
import { LiveRefresh } from "@/components/election/live-refresh";
import { Directory } from "@/components/election/directory";
import { Link } from "@/components/term-link";
import { getElection } from "@/lib/election-queries";

type Props = {
  params: Promise<{ locale: string }>;
  searchParams: Promise<{ year?: string }>;
};

export default async function ElectionPage({ params, searchParams }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("election");
  const year = (await searchParams).year === "2023" ? 2023 : 2027;
  const data = await getElection(year);
  const stamp = data.resultsAt ?? data.candidatesAt;
  const status = data.published ? "declared" : data.resultsAt ? "preliminary" :
    data.candidates.length ? "nominated" : "waiting";
  const lists = new Map<string,{ total: number; seats: number }>();
  for (const row of data.candidates) {
    const name = row.list ?? t("independent");
    const entry = lists.get(name) ?? { total: 0, seats: 0 };
    entry.total += row.votes ?? 0;
    entry.seats += Number(row.elected);
    lists.set(name,entry);
  }
  const timestamp = (date: string) => new Date(date).toLocaleString(locale === "et" ? "et-EE" : "en-GB", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Tallinn",
  });

  return (
    <>
      <SiteHeader />
      {year === 2027 && !data.published && Date.now() >= Date.parse("2027-03-07T17:00:00Z") && (
        <LiveRefresh />
      )}
      <main className="mx-auto max-w-5xl px-4 py-10">
        <nav className="mb-5 flex gap-2" aria-label={t("year")}>
          {([2027,2023] as const).map(y =>
            <Link key={y} href={`/valimised?year=${y}`} aria-current={year === y ? "page" : undefined}
              className={`rounded px-3 py-1 text-sm font-semibold ${year === y ? "bg-foreground text-background" : "bg-secondary"}`}>
              {y}
            </Link>)}
        </nav>
        <h1 className="font-serif text-3xl font-bold tracking-tight sm:text-4xl">{t("title", { year: String(year) })}</h1>
        <div className="mt-5 border-l-4 border-foreground bg-secondary px-5 py-4">
          <h2 className="font-semibold">{t(status)} {data.declaredOn?.split("-").reverse().join(".")}</h2>
          {year === 2027 && !data.published && <p className="mt-1 text-sm">{t("transition")}</p>}
          {data.resultsAt && (
            <p className="mt-2 text-sm tabular-nums">
              {t("stations")} {data.confirmed}/{data.stations} · {t(data.electronic ? "counted" : "uncounted")}
            </p>
          )}
          {data.stale && <p role="status" className="mt-2 font-semibold text-destructive">{t("stale")}</p>}
          <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <a className="underline underline-offset-2" href={`https://opendata.valimised.ee/api/RK_${year}/`}>{t("source")} ↗</a>
            {stamp && <span>{t("generated")} {timestamp(stamp)} · Tallinn</span>}
          </div>
        </div>

        {year === 2027 && !data.resultsAt && (
          <section className="mt-8">
            <h2 className="font-serif text-xl font-bold">{t("calendar")}</h2>
            <ol className="my-4 grid gap-5 sm:grid-cols-3">
              {(["registration","advance","poll"] as const).map(k => (
                <li className="border-t pt-3" key={k}>
                  <strong className="text-sm">{t(k)}</strong>
                  <p className="mt-1 text-sm text-muted-foreground">{t(`${k}Note`)}</p>
                </li>
              ))}
            </ol>
            <a className="text-sm underline underline-offset-4" href="https://www.valimised.ee/et/riigikogu-2027/valimistoimingud-ja-tahtajad-riigikogu-valimine-2027">
              {t("calendarSource")} ↗
            </a>
          </section>
        )}

        {data.resultsAt && (
          <section className="mt-8">
            <h2 className="font-serif text-xl font-bold">{t("votes", { n: data.total ?? 0 })} · {t("seats", { n: data.candidates.filter(c => c.elected).length })}</h2>
            <table className="mt-3 w-full text-sm tabular-nums">
              <thead><tr className="text-right text-muted-foreground">
                <th scope="col" className="text-left">{t("list")}</th>
                <th scope="col">{t("voteLabel")}</th><th scope="col">{t("seatLabel")}</th>
              </tr></thead>
              <tbody>
                {[...lists].sort((a,b) => b[1].total-a[1].total).map(([name,result]) => (
                  <tr className="border-t text-right" key={name}>
                    <th scope="row" className="py-2 text-left font-medium">{name}</th>
                    <td>{result.total.toLocaleString("et")}</td>
                    <td className="pl-4 font-bold">{result.seats}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}
        {year === 2027 && data.published && (
          <section className="mt-8">
            <h2 className="font-serif text-xl font-bold">{t("hundred")}</h2>
            <p className="mt-1 text-sm text-muted-foreground">{t(data.comparison ? "method" : "coverage")}</p>
            <div className="mt-3 grid gap-4 sm:grid-cols-2">
              {data.comparison?.map(row => (
                <div className="rounded border p-4 text-sm tabular-nums" key={row.term_number}>
                  <h3 className="font-semibold">{row.term_number === 15 ? "XV" : "XVI"} Riigikogu · {row.declared_on}</h3>
                  <p>{t("divisions")} {row.vote_count} · {t("speeches")} {row.speech_count}</p>
                  <p>{t("attendance")} {row.present_count}/{row.ballot_count}</p>
                  <p>{t("alignment")} {row.aligned}/{row.scored}</p>
                </div>
              ))}
            </div>
          </section>
        )}
        {data.candidates.length > 0 && (
          <Directory key={year} rows={data.candidates} year={year} published={data.published} hasCount={!!data.resultsAt} />
        )}
        <SiteFooter />
      </main>
    </>
  );
}
