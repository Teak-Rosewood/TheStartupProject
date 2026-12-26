from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Weights:
    """How much each ranking counts in hybrid search. 1 and 1 is plain reciprocal-rank fusion;
    ``Weights(vector=2)`` favours meaning, ``Weights(text=2)`` favours exact words."""

    vector: float = 1.0
    text: float = 1.0

    def __post_init__(self) -> None:
        if self.vector < 0 or self.text < 0 or self.vector + self.text == 0:
            raise ValueError("weights must not be negative and not both zero")


@dataclass(frozen=True)
class VectorConfig:
    """``dims`` must equal the ``VECTOR_DIMS`` the database was migrated with."""

    dims: int = 1024
    embed_model: str = "text-embedding-3-small"
    chunk_tokens: int = 400
    chunk_overlap: int = 60
    embed_batch: int = 96
    candidates: int = 4  # each ranking contributes k * candidates hits to the fusion
    max_document_bytes: int = 20 * 1024 * 1024
    near_duplicate: float | None = (
        None  # similarity (0-1) at or above which a new document is skipped
    )

    retention_days: Mapping[str, int] = field(
        default_factory=dict
    )  # collection name -> days to keep


    embedding_cache: bool = True  # reuse the vector of a passage this organization already stored


    search_weights: Mapping[str, Weights] = field(
        default_factory=dict
    )  # collection name -> weights
