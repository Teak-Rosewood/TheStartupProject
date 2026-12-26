"""Knowledge graph on Postgres: entities, claims with provenance, dated links, stances, time series."""

from pathlib import Path

from .api import build_router
from .duplicates import DuplicateCandidate, duplicate_candidates
from .enrich import EnrichContext, Enricher, enrich_on_demand
from .export import Subgraph, export_subgraph, to_graphml, to_jsonld
from .models import (
    Alias,
    Claim,
    Document,
    Enrichment,
    Entity,
    Link,
    Observation,
    Series,
    Stance,
)
from .provenance import Provenance, low_confidence_links
from .resolve import normalise
from .series import Bucket, Comparison, SeriesService, downsample
from .service import SUPERSEDES, GraphService
from .types import Candidate, Edge, Node, as_node
from .types import Path as GraphPath

__all__ = [
    "Alias",
    "Candidate",
    "Claim",
    "Bucket",
    "Comparison",
    "Document",
    "DuplicateCandidate",
    "Edge",
    "EnrichContext",
    "Enricher",
    "Enrichment",
    "Entity",
    "GraphPath",
    "GraphService",
    "SUPERSEDES",
    "Link",
    "Node",
    "Observation",
    "Series",
    "SeriesService",
    "downsample",
    "Stance",
    "Subgraph",
    "export_subgraph",
    "to_graphml",
    "to_jsonld",
    "duplicate_candidates",


    "Provenance",
    "Stance",
    "low_confidence_links",
    "as_node",
    "build_router",
    "enrich_on_demand",
    "migrations_path",
    "normalise",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.graph"])``."""
    return Path(__file__).parent / "migrations" / "versions"
