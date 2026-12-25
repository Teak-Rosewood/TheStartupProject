"""Software bills of materials (CycloneDX) for a release, read from the two lock files.

Installs nothing. Needs `uv` and `npm` on the path.

Usage:
  python3 scripts/sbom.py <out-dir>     write tsp-<version>-python.cdx.json and -js.cdx.json
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def python_bom(out: Path) -> None:
    subprocess.run(
        ["uv", "export", "--quiet", "--frozen", "--all-packages", "--no-dev"]
        + ["--format", "cyclonedx1.5", "--output-file", str(out)],
        cwd=ROOT / "python",
        check=True,
        stdout=subprocess.DEVNULL,
    )


def js_bom(out: Path, version: str) -> None:
    """npm names the workspace root by its version, which the checkout's does not have, so the
    manifests and the lock are copied out and the version is set on the copy."""
    js = ROOT / "js"
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp)
        root = json.loads((js / "package.json").read_text())
        for name in ["package-lock.json"] + [f"{w}/package.json" for w in root["workspaces"]]:
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(js / name, copy / name)
        (copy / "package.json").write_text(json.dumps(root | {"version": version}))
        bom = subprocess.run(
            ["npm", "sbom", "--package-lock-only", "--omit", "dev", "--sbom-format", "cyclonedx"],
            cwd=copy,
            check=True,
            stdout=subprocess.PIPE,
        ).stdout
    out.write_bytes(bom)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    out = Path(argv[0]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    version = (ROOT / "VERSION").read_text().strip()
    boms = {
        "python": out / f"tsp-{version}-python.cdx.json",
        "js": out / f"tsp-{version}-js.cdx.json",
    }
    python_bom(boms["python"])
    js_bom(boms["js"], version)
    for path in boms.values():
        components = json.loads(path.read_text()).get("components", [])
        if not components:
            print(f"{path.name} lists no components", file=sys.stderr)
            return 1
        print(f"{path} ({len(components)} components)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
