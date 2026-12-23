// Builds the packages a product installs from a release (@tsp/api-client and @tsp/reader) into
// npm tarballs, at the kit's version:  node js/scripts/pack.mjs <out-dir>
//
// Inside the repository both packages export their TypeScript sources. What is packed here is the
// compiled JavaScript with its type declarations.
import { execFileSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const js = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const root = resolve(js, "..");
const tsc = createRequire(import.meta.url).resolve("typescript/bin/tsc");
const version = readFileSync(join(root, "VERSION"), "utf8").trim();

const entry = (name) => ({ types: `./dist/${name}.d.ts`, default: `./dist/${name}.js` });

// api-client first: reader is compiled against its declarations.
const packages = {
  "api-client": (source) => ({
    exports: { ".": entry("index"), "./webhooks": entry("webhooks"), "./openapi.json": "./openapi.json" },
    files: ["openapi.json"],
    dependencies: source.dependencies,
  }),
  reader: (source) => ({
    exports: { ".": entry("index"), "./styles.css": "./styles.css" },
    files: ["styles.css"],
    // Optional, so that npm never fetches @tsp/api-client from a registry: neither package is
    // published to one, and whoever owns the name there is not this kit. Install both tarballs.
    peerDependencies: { ...source.peerDependencies, "@tsp/api-client": version },
    peerDependenciesMeta: { "@tsp/api-client": { optional: true } },
  }),
};

export function pack(outDir) {
  const out = resolve(outDir);
  mkdirSync(out, { recursive: true });
  const tarballs = [];
  for (const [folder, shape] of Object.entries(packages)) {
    const source = join(js, "packages", folder);
    const manifest = JSON.parse(readFileSync(join(source, "package.json"), "utf8"));
    rmSync(join(source, "dist"), { recursive: true, force: true });
    execFileSync(process.execPath, [tsc, "-p", join(source, "tsconfig.build.json")], { stdio: "inherit" });

    const stage = mkdtempSync(join(tmpdir(), "tsp-pack-"));
    const { files, ...rest } = shape(manifest);
    cpSync(join(source, "dist"), join(stage, "dist"), { recursive: true });
    for (const file of files) {
      cpSync(join(source, file === "styles.css" ? "src/styles.css" : file), join(stage, file));
    }
    cpSync(join(root, "LICENSE"), join(stage, "LICENSE"));
    const published = {
      name: manifest.name,
      version,
      description: manifest.description,
      license: "MIT",
      type: "module",
      engines: manifest.engines,
      files: ["dist", ...files],
      ...rest,
    };
    writeFileSync(join(stage, "package.json"), JSON.stringify(published, null, 2) + "\n");
    const report = execFileSync("npm", ["pack", "--json", "--pack-destination", out], { cwd: stage, encoding: "utf8" });
    tarballs.push(join(out, JSON.parse(report)[0].filename));
    rmSync(stage, { recursive: true, force: true });
  }
  return tarballs;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (!process.argv[2]) {
    console.error("usage: node js/scripts/pack.mjs <out-dir>");
    process.exit(2);
  }
  for (const tarball of pack(process.argv[2])) console.log(tarball);
}
