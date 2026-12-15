import { useTranslations } from "next-intl";
import type { MemberElection } from "@/lib/election-queries";

export function ElectionPanel({
  election,
  enteredOn,
}: {
  election: MemberElection;
  enteredOn?: string | null;
}) {
  const t = useTranslations("memberDetail.election");
  // The SQL view requires confirmed parliamentary service for this term.
  const key = election.elected ? election.mandateType?.toLowerCase() : "substitute";
  return (
    <div className="rounded-md border border-border p-4">
      <h3 className="text-xs uppercase tracking-wide text-muted-foreground">{t("title")}</h3>
      <div className="mt-2 font-serif text-2xl font-bold tabular-nums">
        {election.personalVotes.toLocaleString("et")}
      </div>
      <div className="text-xs text-muted-foreground">{t("personalVotes")}</div>
      {election.listName && <p className="mt-1 text-sm">{election.listName}</p>}
      {key && <div className="mt-3">
        <span className="inline-block rounded-sm bg-secondary px-1.5 py-0.5 text-[11px] font-medium">
          {t(`mandate.${key}` as "mandate.personal")}
        </span>
        <p className="mt-1 text-xs text-muted-foreground">
          {t(`mandateNote.${key}` as "mandateNote.personal")}
        </p>
        {key === "substitute" && enteredOn && (
          <p className="mt-1 text-xs text-muted-foreground">
            {/* "2025-12-09" -> "09.12.2025" (no Date(): avoids tz off-by-one) */}
            {t("enteredOn", {
              date: enteredOn.slice(0, 10).split("-").reverse().join("."),
            })}
          </p>
        )}
      </div>}
      {election.districtNumber != null && (
        <p className="mt-2 text-xs text-muted-foreground">
          {t("district", { n: election.districtNumber })}
        </p>
      )}
    </div>
  );
}
