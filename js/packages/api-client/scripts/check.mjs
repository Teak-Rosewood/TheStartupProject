// Fails when src/schema.ts no longer matches openapi.json. `make api-client-check` also checks that
// openapi.json matches the Python app; this script covers the TypeScript half.
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "tsp-api-client-"));
const out = join(dir, "schema.ts");
try {
  const run = spawnSync("openapi-typescript", ["openapi.json", "--default-non-nullable", "false", "--output", out], { stdio: "inherit", shell: true });
  if (run.status !== 0) process.exit(run.status ?? 1);
  if (readFileSync(out, "utf8") !== readFileSync("src/schema.ts", "utf8")) {
    console.error("src/schema.ts is out of date; run `make api-client` and commit the result");
    process.exit(1);
  }
  console.log("src/schema.ts matches openapi.json");
} finally {
  rmSync(dir, { recursive: true, force: true });
}
