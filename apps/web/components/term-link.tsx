"use client";

import type { ComponentProps } from "react";
import { useSearchParams } from "next/navigation";
import { Link as LocaleLink } from "@/i18n/routing";
import { withTerm } from "@/lib/term";

export function Link({ href, ...props }: ComponentProps<typeof LocaleLink>) {
  const term = useSearchParams().get("term");
  return <LocaleLink {...props} href={typeof href === "string" ? withTerm(href, term) : href} />;
}
