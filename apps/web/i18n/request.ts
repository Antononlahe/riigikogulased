import { getRequestConfig } from "next-intl/server";
import { currentTerm } from "@/lib/db";
import { routing } from "./config";

export default getRequestConfig(async ({ requestLocale }) => {
  const requested = await requestLocale;
  const locale = routing.locales.includes(requested as "et" | "en")
    ? (requested as "et" | "en")
    : routing.defaultLocale;

  const { term, published } = await currentTerm();
  const messages = structuredClone((await import(`../messages/${locale}.json`)).default);
  const cycle = term === 16 ? "XVI Riigikogu · 2027" :
    published === 16 ? "XV Riigikogu · 2023–2027" : "XV Riigikogu · 2023";
  messages.members.cycle = messages.memberDetail.cycle = cycle;
  messages.memberDetail.election.title = messages.memberDetail.election.title.replace(
    "%year%", term === 16 ? "2027" : "2023",
  );
  return { locale, messages };
});
