// Packs the released packages, installs the tarballs into a new, empty project the way a product
// does, then type-checks and runs it. Run from anywhere:  node js/scripts/check-pack.mjs
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { pack } from "./pack.mjs";

const js = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const pinned = JSON.parse(readFileSync(join(js, "packages/reader/package.json"), "utf8")).devDependencies;

const work = mkdtempSync(join(tmpdir(), "tsp-check-pack-"));
const run = (command, args) => execFileSync(command, args, { cwd: work, stdio: "inherit" });
try {
  const tarballs = pack(join(work, "tarballs"));
  writeFileSync(join(work, "package.json"), JSON.stringify({ name: "a-product", private: true, type: "module" }));
  const tools = ["react", "react-dom", "typescript", "@types/react"].map((name) => `${name}@${pinned[name]}`);
  run("npm", ["install", "--no-audit", "--no-fund", ...tarballs, ...tools]);

  writeFileSync(
    join(work, "product.ts"),
    `import { createApiClient, readWebhookEvent, type Schemas } from "@tsp/api-client";
import { verifyWebhookSignature } from "@tsp/api-client/webhooks";
import { ArticlePage, ReaderApi, type Article } from "@tsp/reader";

const api = new ReaderApi(createApiClient({ baseUrl: "https://app.example.com" }), "org");
const used: unknown[] = [api, ArticlePage, readWebhookEvent, verifyWebhookSignature];
if (used.some((value) => !value)) throw new Error("an export is missing");
export type Both = [Schemas, Article];
console.log("installed packages load");
`,
  );
  // NodeNext is the strictest resolution: every import inside the packages has to resolve as written.
  writeFileSync(
    join(work, "tsconfig.json"),
    JSON.stringify({
      compilerOptions: { target: "ES2022", lib: ["ES2022", "DOM", "DOM.Iterable"], module: "NodeNext", strict: true, outDir: "out" },
      files: ["product.ts"],
    }),
  );
  run(process.execPath, [join(work, "node_modules/typescript/bin/tsc")]);
  run(process.execPath, ["out/product.js"]);
  run(process.execPath, ["--input-type=module", "-e", 'import.meta.resolve("@tsp/reader/styles.css"); import.meta.resolve("@tsp/api-client/openapi.json")']);
} finally {
  rmSync(work, { recursive: true, force: true });
}
