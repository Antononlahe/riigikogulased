import { createNavigation } from "next-intl/navigation";
import { routing } from "./config";

export { routing, type Locale } from "./config";

export const { Link, redirect, usePathname, useRouter } = createNavigation(routing);
