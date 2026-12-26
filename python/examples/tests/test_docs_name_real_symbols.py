"""Every `from tsp.<module> import ...` line in the docs and package READMEs names things that exist."""

import importlib
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PAGES = sorted(
    [*(ROOT / "docs").rglob("*.md"), *ROOT.glob("python/packages/*/README.md"), ROOT / "README.md"]
)
IMPORT = re.compile(r"^\s*from (tsp(?:\.[a-z_0-9]+)*) import (\([^)]*\)|[^\n(]+)", re.M)


def imports() -> list[tuple[str, str, str]]:
    found = []
    for page in PAGES:
        for m in IMPORT.finditer(page.read_text()):
            module = m.group(1)
            if page.name == "first-module.md" and module == "tsp.notes":
                continue  # the tutorial builds this module; it is not part of the kit
            body = m.group(2).strip("() \n")
            for part in body.replace("\n", " ").split(","):
                name = part.split(" as ")[0].split("#")[0].strip()
                if name and name != "...":
                    found.append((str(page.relative_to(ROOT)), module, name))
    return found


@pytest.mark.parametrize("page,module,name", imports())
def test_the_name_exists(page, module, name):
    try:
        mod = importlib.import_module(module)
    except ImportError as e:
        pytest.fail(f"{page}: cannot import {module}: {e}")
    if not hasattr(mod, name):
        try:
            importlib.import_module(f"{module}.{name}")
        except ImportError:
            pytest.fail(f"{page}: {module} has no {name}")


DOTTED = re.compile(r"`(tsp\.[a-z_0-9]+(?:\.[a-z_0-9]+)*\.[A-Za-z_][A-Za-z_0-9]*)(?:\(\))?`")


def dotted() -> list[tuple[str, str]]:
    return sorted(
        {
            (str(page.relative_to(ROOT)), m.group(1))
            for page in PAGES
            for m in DOTTED.finditer(page.read_text())
        }
    )


def resolves(path: str) -> bool:
    try:  # a submodule that needs an extra installed is still a real name
        if importlib.util.find_spec(path):
            return True
    except (ImportError, ValueError):
        pass
    parts = path.split(".")
    for cut in range(len(parts) - 1, 0, -1):  # longest importable prefix, then attributes
        try:
            obj = importlib.import_module(".".join(parts[:cut]))
        except ImportError:
            continue
        for attr in parts[cut:]:
            if not hasattr(obj, attr):
                return False
            obj = getattr(obj, attr)
        return True
    return False


@pytest.mark.parametrize("page,path", dotted())
def test_the_dotted_name_exists(page, path):
    assert resolves(path), f"{page}: `{path}` does not exist"
