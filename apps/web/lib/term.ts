export function withTerm(href: string, term: string | null) {
  if ((term !== "15" && term !== "16") || !href.startsWith("/") || href.startsWith("//")) return href;
  const [path, fragment] = href.split("#", 2);
  if (/[?&]term=/.test(path)) return href;
  return path + (path.includes("?") ? "&" : "?") + "term=" + term +
    (fragment == null ? "" : "#" + fragment);
}

export function browserTerm(href: string) {
  return withTerm(href, new URLSearchParams(window.location.search).get("term"));
}
