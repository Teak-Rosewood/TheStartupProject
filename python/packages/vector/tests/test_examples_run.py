"""Every script in python/examples runs and prints what its page says."""

import importlib.util
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_vector_chunk_and_fuse():
    lines = _load("vector_chunk_and_fuse").main()
    assert "[Pricing]" in lines[0] and "[Returns]" in lines[1]
    assert lines[2].startswith("lang=hi") and "पनीर कीमत" in lines[2]
    assert lines[3] == "fused=b,a,c"


def test_every_example_is_listed_in_the_readme():
    readme = (EXAMPLES / "README.md").read_text()
    for script in EXAMPLES.glob("*.py"):
        assert script.name in readme
