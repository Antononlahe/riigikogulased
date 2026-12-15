import { currentTerm } from "@/lib/db";
import { getLocale, getTranslations } from "next-intl/server";
import { ThemeToggle } from "@/components/theme-toggle";
import { LayoutToggle } from "@/components/layout-toggle";
import { LocaleToggle } from "@/components/locale-toggle";
import { MemberSearch } from "@/components/member-search";
import { Link } from "@/components/term-link";
import { getMemberIndex, type MemberIndexRow } from "@/lib/queries";

export async function SiteHeader() {
  const site = await getTranslations("site");
  const nav = await getTranslations("nav");
  const { term, published } = await currentTerm();
  const locale = await getLocale();
  let memberIndex: MemberIndexRow[] = [];
  try {
    memberIndex = await getMemberIndex();
  } catch {
    // DB down -> search box simply hidden
  }
  return (
    <header className="border-b-2 border-foreground">
      {/* flex-wrap: on narrow screens the nav drops to a second line instead of overflowing
          (no horizontal scroll). Four headings; the Statistika dropdown absorbs the rest. */}
      <div className="mx-auto flex max-w-5xl flex-wrap items-end justify-between gap-y-2 px-4 py-5">
        <Link href="/" className="font-serif text-2xl font-bold tracking-tight hover:opacity-80">
          {site("title")}
        </Link>
        <nav className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-muted-foreground">
          <Link href="/valimised" className="font-semibold text-foreground hover:underline">{nav("elections")}</Link>
          <Link href="/saadikud" className="hover:text-foreground">{nav("members")}</Link>
          <Link href="/statistika/sonavotud" className="hover:text-foreground">{nav("speeches")}</Link>
          <Link href="/statistika/kulud" className="hover:text-foreground">{nav("expenses")}</Link>
          <Link href="/statistika/varia" className="hover:text-foreground">{nav("varia")}</Link>
          <span className="mx-1 h-4 w-px bg-border" aria-hidden />
          {memberIndex.length > 0 && (
            <MemberSearch
              items={memberIndex}
              placeholder={nav("searchPlaceholder")}
              noResults={nav("searchNoResults")}
              labels={{
                members: nav("searchGroupMembers"),
                speeches: nav("searchGroupSpeeches"),
                allSpeeches: nav("searchAllSpeeches"),
              }}
            />
          )}
          <LocaleToggle />
          <ThemeToggle />
          <LayoutToggle />
        </nav>
        <div className="flex w-full items-center gap-3 text-xs text-muted-foreground">
          <span>{nav("term")}</span>
          {([15, 16] as const).map(n => (
            <a key={n} aria-current={term === n ? "page" : undefined}
              href={(locale === "en" ? "/en" : "") + (n > published ? "/valimised" : `/?term=${n}`)}
              className={term === n ? "font-bold text-foreground" : "underline underline-offset-4"}>
              {n === 15 ? "XV · 2023" : "XVI · 2027"}{n > published ? " · " + nav("pending") : ""}
            </a>
          ))}
        </div>
      </div>
    </header>
  );
}
