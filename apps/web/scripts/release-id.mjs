// Coolify can inject build arguments into the Dockerfile. Limit the digest
// to application inputs that are identical in the checkout and build context.
import { createHash } from "node:crypto";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const hash = createHash("sha256");
function visit(path) {
  if (statSync(path).isDirectory()) {
    for (const name of readdirSync(path).sort()) visit(join(path, name));
  } else {
    hash.update(path).update("\0").update(readFileSync(path)).update("\0");
  }
}
for (const path of [
  "app", "components", "i18n", "lib", "messages", "public", "scripts",
  "middleware.ts", "next.config.ts", "package.json", "pnpm-lock.yaml", "postcss.config.mjs",
  "tsconfig.json",
]) visit(path);
console.log(hash.digest("hex").slice(0, 20));
