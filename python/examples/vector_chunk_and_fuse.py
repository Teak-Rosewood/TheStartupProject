"""Chunk a document, then fuse two rankings. Needs no database or API key.

Run:  cd python && uv run python examples/vector_chunk_and_fuse.py
"""

from tsp.vector import chunk, detect_lang, hindi_query_text, rrf

DOC = """# Pricing

Paneer costs 320 rupees a kilo. Delivery is free above 500 rupees.

# Returns

Unopened packs can be returned within seven days.
"""


def main() -> list[str]:
    lines: list[str] = []
    for c in chunk(DOC, target_tokens=20, overlap=0):
        lines.append(f"{c.ordinal} [{c.heading}] {c.content!r}")
    lines.append(
        f"lang={detect_lang('पनीर की कीमत क्या है')} query={hindi_query_text('पनीर की कीमत क्या है')!r}"
    )
    by_vector = [{"id": "a", "score": 0.9}, {"id": "b", "score": 0.8}]
    by_keyword = [{"id": "b", "score": 5.0}, {"id": "c", "score": 4.0}]
    fused = rrf([by_vector, by_keyword])  # type: ignore[list-item]
    lines.append("fused=" + ",".join(h["id"] for h in fused))
    return lines


if __name__ == "__main__":
    print("\n".join(main()))
