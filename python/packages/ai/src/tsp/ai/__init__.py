"""tsp.ai: multi-provider LLM client with routing, fallback and verified model catalogs."""

__version__ = "0.3.0"  # kept equal to VERSION by scripts/version.py

from .batches import BATCH_DISCOUNT, BatchRequest, BatchResult, BatchStatus
from .breaker import CircuitBreakers
from .catalog import ModelCatalog, Status
from .client import LLMClient, SyncLLMClient, parse_embedding_models
from .models import (
    ChatCompletionChunk,
    ChatCompletionResponse,
    ChatMessage,
    Choice,
    Citation,
    DeltaFunction,
    DeltaMessage,
    DeltaToolCall,
    Doc,
    EmbeddingDimensionError,
    EmbeddingItem,
    EmbeddingResponse,
    ModelInfo,
    Usage,
)
from .moderation import DEFAULT_RULES, ModerationUnavailable, llm_moderator
from .providers.base import BaseProvider, ProviderHttpError
from .providers.openai_compat import OpenAICompatProvider
from .router import LLMRouter, ModelCandidate, RouteResult, pick_model
from .structured import StructuredOutputError, structured
from .translate import Translation, translate

__all__ = [
    "__version__",
    "LLMClient",
    "CircuitBreakers",
    "parse_embedding_models",
    "SyncLLMClient",
    "ModelCatalog",
    "Status",
    "ChatMessage",
    "ChatCompletionResponse",
    "ChatCompletionChunk",
    "Choice",
    "Citation",
    "Doc",
    "BATCH_DISCOUNT",
    "BatchRequest",
    "BatchResult",
    "BatchStatus",
    "StructuredOutputError",
    "ModerationUnavailable",
    "llm_moderator",
    "DEFAULT_RULES",
    "Translation",
    "structured",
    "translate",
    "DeltaFunction",
    "DeltaMessage",
    "DeltaToolCall",
    "EmbeddingDimensionError",
    "EmbeddingItem",
    "EmbeddingResponse",
    "Usage",
    "ModelInfo",
    "LLMRouter",
    "ModelCandidate",
    "RouteResult",
    "pick_model",
    "BaseProvider",
    "ProviderHttpError",
    "OpenAICompatProvider",
]
