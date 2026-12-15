import createMiddleware from "next-intl/middleware";
import { NextResponse, type NextRequest } from "next/server";
import { routing } from "./i18n/config";

const localize = createMiddleware(routing);

export default function middleware(request: NextRequest) {
  const term = request.nextUrl.searchParams.get("term");
  request.headers.set("x-rk-term", term === "15" || term === "16" ? term : "");
  if (request.nextUrl.pathname === "/api/speeches") {
    return NextResponse.next({ request: { headers: request.headers } });
  }
  return localize(request);
}

export const config = {
  matcher: ["/api/speeches", "/((?!api|_next|_vercel|.*\\..*).*)"],
};
