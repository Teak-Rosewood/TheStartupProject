"""Vector and hybrid search: pgvector store, chunking, ingestion jobs, per-organization isolation."""

from pathlib import Path

from .api import build_router
from .chunker import Chunk, chunk, estimate_tokens
from .compliance import register_with_compliance
from .config import VectorConfig
from .dedupe import LshIndex, signature, similarity


from .config import VectorConfig, Weights
from .extract import UnsupportedDocument, extract
from .filters import FilterError, matches
from .filters import validate as validate_filter
from .hinglish import HINGLISH_WORDS, QueryRewrite, RewriteQuery, hinglish_rewriter, looks_hinglish
from .jobs import register_jobs
from .lang import HINDI_STOPWORDS, detect_lang, hindi_query_text, normalize_devanagari
from .legal_chunker import LegalChunk, chunk_legal
from .metrics import SearchMetrics, ingest_stats, register_metrics_job
from .models import Collection, Document
from .multiquery import ExpandQuery, Expansion, fake_expander, llm_expander
from .pg import PgVectorStore
from .rerank import (
    CrossEncoder,
    CrossEncoderReranker,
    HttpCrossEncoder,
    OverlapCrossEncoder,
    RerankError,
)
from .retention import Deletion, apply_retention, delete_matching
from .s3 import S3VectorStore
from .search import cap_per_document, hybrid_search, lexical_reranker, rrf
from .service import (
    BadRequest,
    Embedded,
    LimitExceeded,
    NotFound,
    VectorError,
    VectorService,
    ai_embedder,
    chunk_id,
)
from .store import Hit, VectorItem, VectorStore

__all__ = [
    "Deletion",
    "apply_retention",
    "delete_matching",
    "SearchMetrics",
    "ingest_stats",
    "register_metrics_job",
    "BadRequest",
    "Chunk",
    "Collection",
    "Document",
    "Embedded",
    "Hit",
    "LimitExceeded",
    "NotFound",
    "PgVectorStore",
    "S3VectorStore",
    "UnsupportedDocument",
    "VectorConfig",
    "Weights",
    "VectorError",
    "VectorItem",
    "VectorService",
    "VectorStore",
    "ai_embedder",
    "build_router",
    "chunk",
    "chunk_id",
    "estimate_tokens",
    "extract",
    "detect_lang",
    "HINDI_STOPWORDS",
    "hindi_query_text",
    "HINGLISH_WORDS",
    "ExpandQuery",
    "Expansion",
    "QueryRewrite",
    "fake_expander",
    "llm_expander",
    "RewriteQuery",
    "hinglish_rewriter",
    "looks_hinglish",
    "cap_per_document",
    "CrossEncoder",
    "CrossEncoderReranker",
    "HttpCrossEncoder",
    "OverlapCrossEncoder",
    "RerankError",
    "LegalChunk",
    "chunk_legal",
    "LshIndex",
    "signature",
    "similarity",
    "hybrid_search",
    "lexical_reranker",
    "FilterError",
    "matches",
    "validate_filter",
    "normalize_devanagari",
    "migrations_path",
    "register_jobs",
    "register_with_compliance",
    "rrf",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.vector"])``."""
    return Path(__file__).parent / "migrations" / "versions"
