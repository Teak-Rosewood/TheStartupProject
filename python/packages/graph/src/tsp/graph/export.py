"""Export the subgraph around a node as JSON-LD or GraphML, with size caps."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from sqlalchemy import select
from tsp.db import rescope_org

from .models import Claim, Document, Entity
from .service import GraphService
from .types import Edge, Node, as_node

DEFAULT_MAX_NODES = 500
DEFAULT_MAX_EDGES = 2000
_MODELS: dict[str, Any] = {"entity": Entity, "document": Document, "claim": Claim}


@dataclass
class SubNode:
    kind: str
    id: str
    label: str
    type: str | None = None


@dataclass
class Subgraph:
    root: Node
    nodes: list[SubNode] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    truncated: bool = False


def _key(n: Node) -> str:
    return f"{n[0]}:{n[1]}"


def _label(kind: str, row: Any) -> tuple[str, str | None]:
    if kind == "entity":
        return row.name, row.kind
    if kind == "document":
        return row.title or str(row.id), row.kind
    return (row.text or "")[:200], row.predicate


async def export_subgraph(
    g: GraphService,
    org_id: str,
    node: Any,
    depth: int = 1,
    at: date | None = None,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_edges: int = DEFAULT_MAX_EDGES,
) -> Subgraph:
    """Nodes and edges within ``depth`` hops. Stops at the caps and sets ``truncated``.

    Edges nearest the start are kept first. An edge is kept only when both ends are kept, so the
    export never has a dangling reference.
    """
    if max_nodes < 1 or max_edges < 0:
        raise ValueError("caps must be positive")
    root = as_node(node)
    found = await g.neighbours(org_id, root, depth=depth, at=at)
    # fetch one more than the cap so truncation is known
    kept_nodes: dict[str, Node] = {_key(root): root}
    kept: list[Edge] = []
    truncated = False
    for e in sorted(found, key=lambda x: (x.depth, str(x.id))):
        new = [n for n in (e.src, e.dst) if _key(n) not in kept_nodes]
        if len(kept) >= max_edges or len(kept_nodes) + len(set(map(_key, new))) > max_nodes:
            truncated = True
            continue
        for n in new:
            kept_nodes[_key(n)] = n
        kept.append(e)
    await rescope_org(g.s, org_id)
    by_kind: dict[str, list[Any]] = {}
    for kind, id_ in kept_nodes.values():
        by_kind.setdefault(kind, []).append(id_)
    nodes: list[SubNode] = []
    for kind, ids in by_kind.items():
        rows = (await g.s.execute(select(_MODELS[kind]).where(_MODELS[kind].id.in_(ids)))).scalars()
        for row in rows:
            label, typ = _label(kind, row)
            nodes.append(SubNode(kind, str(row.id), label, typ))
    nodes.sort(key=lambda n: (n.kind, n.id))
    return Subgraph(root=root, nodes=nodes, edges=kept, truncated=truncated)


def to_jsonld(sub: Subgraph, base: str = "urn:tsp:") -> str:
    """JSON-LD: each node is an object, each edge a property link with its dates."""
    ctx = {
        "@vocab": f"{base}rel/",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "type": "@type",
    }
    out: dict[str, dict[str, Any]] = {}
    for n in sub.nodes:
        out[f"{n.kind}:{n.id}"] = {
            "@id": f"{base}{n.kind}:{n.id}",
            "type": n.type or n.kind,
            "label": n.label,
        }
    for e in sub.edges:
        src = out.get(_key(e.src))
        if src is None:
            continue
        link: dict[str, Any] = {"@id": f"{base}{_key(e.dst)}"}
        if e.valid_from:
            link["validFrom"] = e.valid_from.isoformat()
        if e.valid_to:
            link["validTo"] = e.valid_to.isoformat()
        src.setdefault(e.rel, []).append(link)
    doc = {
        "@context": ctx,
        "@graph": list(out.values()),
        "truncated": sub.truncated,
    }
    return json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True)


def to_graphml(sub: Subgraph) -> str:
    """GraphML with ``label``, ``kind`` and ``type`` on nodes; ``rel`` and dates on edges."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
        '  <key id="label" for="node" attr.name="label" attr.type="string"/>',
        '  <key id="kind" for="node" attr.name="kind" attr.type="string"/>',
        '  <key id="type" for="node" attr.name="type" attr.type="string"/>',
        '  <key id="rel" for="edge" attr.name="rel" attr.type="string"/>',
        '  <key id="valid_from" for="edge" attr.name="valid_from" attr.type="string"/>',
        '  <key id="valid_to" for="edge" attr.name="valid_to" attr.type="string"/>',
        f'  <graph id="G" edgedefault="directed" truncated="{str(sub.truncated).lower()}">',
    ]
    for n in sub.nodes:
        lines.append(f"    <node id={quoteattr(n.kind + ':' + n.id)}>")
        lines.append(f'      <data key="label">{escape(n.label)}</data>')
        lines.append(f'      <data key="kind">{escape(n.kind)}</data>')
        if n.type:
            lines.append(f'      <data key="type">{escape(n.type)}</data>')
        lines.append("    </node>")
    for e in sub.edges:
        lines.append(
            f"    <edge id={quoteattr(str(e.id))} source={quoteattr(_key(e.src))} target={quoteattr(_key(e.dst))}>"
        )
        lines.append(f'      <data key="rel">{escape(e.rel)}</data>')
        if e.valid_from:
            lines.append(f'      <data key="valid_from">{e.valid_from.isoformat()}</data>')
        if e.valid_to:
            lines.append(f'      <data key="valid_to">{e.valid_to.isoformat()}</data>')
        lines.append("    </edge>")
    lines += ["  </graph>", "</graphml>"]
    return "\n".join(lines) + "\n"
