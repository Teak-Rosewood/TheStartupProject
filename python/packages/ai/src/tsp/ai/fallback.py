"""
Fallback loop: Transparent retry and failover across providers.

This module implements the shared retry/fallback loop that handles:
- Automatic failover when a provider fails
- Classification of errors (rate limit, auth, timeout, etc.)
- Cooldown management for failed keys/models
- Client abort detection
- Request tracing for debugging
"""

import asyncio
import time
from collections import Counter
from collections.abc import AsyncGenerator
from typing import Any

from .models import ChatCompletionChunk, ChatCompletionResponse, Choice, ChoiceMessage
from .providers.base import ProviderHttpError
from .router import LLMRouter, RouteResult

# Maximum fallback hops
FALLBACK_MAX_RETRIES = 20

# Failures of one model within a request before it is benched
MODEL_FAILURE_LIMIT = 5

# Time budget per request (30 seconds total)
REQUEST_TIMEOUT_SECONDS = 30


class FallbackState:
    """Per-request state for tracking skipped keys/models/platforms."""

    def __init__(self):
        self.skip_keys: set[str] = set()  # key ids
        self.failed_keys: set[str] = set()  # used again only when no other route is left
        self.skip_models: set[tuple[str, str]] = set()  # (platform, model id)
        self.failures: Counter[tuple[str, str]] = Counter()
        self.attempts: list[dict[str, Any]] = []


def _build_exhaustion_response(
    error: ProviderHttpError, state: FallbackState, router: LLMRouter
) -> ChatCompletionResponse:
    """Construct a fallback exhaustion response.

    Returns a ChatCompletionResponse with a clear error message and
    `routed_via="exhausted"`.
    """
    message = str(error)
    return ChatCompletionResponse(
        id="fallback-exhausted",
        object="chat.completion",
        created=int(time.time()),
        model="none",
        choices=[
            Choice(
                message=ChoiceMessage(content=f"All routes exhausted: {message}"),
                finish_reason="stop",
            )
        ],
        usage=None,
        routed_via="exhausted",
    )


def classify_error(error: ProviderHttpError) -> str:
    """Classify an error into a category for fallback decisions."""
    if error.status in (401, 403):
        return "auth"
    elif error.status == 402:
        return "payment_required"
    elif error.status == 429:
        return "rate_limit"
    elif error.status in (400, 413, 422):
        return "bad_request"
    elif error.status is not None and error.status >= 500:
        return "server_error"
    elif "timeout" in str(error).lower():
        return "timeout"
    else:
        return "unknown"


def should_retry(error: ProviderHttpError) -> bool:
    """Determine if a request should be retried."""
    categories = ("rate_limit", "server_error", "timeout", "unknown")
    return classify_error(error) in categories


def _note_failure(
    router: LLMRouter, state: FallbackState, route: RouteResult, error: ProviderHttpError
) -> str:
    """Record a failed attempt and decide what this request should not try again."""
    category = classify_error(error)
    target = (route.platform, route.model_id)
    state.attempts.append(
        {
            "model": route.model_id,
            "platform": route.platform,
            "key": route.key.label or route.key.key_id,
            "error": str(error),
            "category": category,
            "success": False,
        }
    )
    if category == "bad_request":
        # The request was refused, not the route: another key will not help, and other callers'
        # requests may be fine, so nothing is held against the model.
        state.skip_models.add(target)
        return category
    router.record_failure(route.platform, route.model_id, route.key.key_id, error)
    if category in ("auth", "payment_required"):
        state.skip_keys.add(route.key.key_id)
        return category
    state.failed_keys.add(route.key.key_id)
    state.failures[target] += 1
    if state.failures[target] >= MODEL_FAILURE_LIMIT:
        state.skip_models.add(target)
        router.bench_model(route.platform, route.model_id)
    return category


def _note_success(router: LLMRouter, route: RouteResult, usage: Any, seconds: float) -> None:
    """Count the request and its tokens towards the key's limits and the model's score."""
    if isinstance(usage, dict):
        tokens = int(usage.get("total_tokens") or 0)
    else:
        tokens = int(getattr(usage, "total_tokens", 0) or 0)
    router.record_success(
        route.platform,
        route.model_id,
        route.key.key_id,
        tokens,
        int(seconds * 1000),
        tokens / max(0.1, seconds),
    )
    router.rate_limiter.prune_expired()


def _route(
    router: LLMRouter,
    state: FallbackState,
    model: str,
    messages: list[dict[str, Any]],
    options: dict[str, Any],
    capability: str,
) -> RouteResult | None:
    for exclude in (state.skip_keys | state.failed_keys, state.skip_keys):
        route = router.route_request(
            model,
            messages,
            options,
            capability=capability,
            exclude_keys=exclude,
            exclude_models=state.skip_models,
        )
        if route:
            return route
    return None


async def run_fallback_loop(
    router: LLMRouter,
    dispatch_fn,  # Callable that takes RouteResult and returns response
    model: str,
    messages: list[dict[str, Any]],
    options: dict[str, Any],
    stream: bool = False,
    abort_signal: asyncio.Event | None = None,
    capability: str = "chat",
) -> Any:
    """
    Run the fallback loop for a chat completion request.

    Args:
        router: The LLMRouter instance
        dispatch_fn: Function to call for each attempt: (route_result) -> response
        model: The requested model or routing strategy
        messages: Chat messages
        options: Additional options
        stream: Whether this is a streaming request
        abort_signal: Optional abort signal for client disconnect

    Returns:
        The final response (non-streaming) or async generator (streaming)

    A request the provider refuses as invalid (400, 413, 422) raises that error once no other model
    takes it. A stream that fails after its first chunk raises rather than starting again.
    """
    state = FallbackState()
    if stream:
        return _stream_dispatch(
            router, state, dispatch_fn, model, messages, options, abort_signal, capability
        )

    start_time = time.time()
    last_error: ProviderHttpError | None = None

    for _attempt in range(FALLBACK_MAX_RETRIES):
        # Check abort signal
        if abort_signal and abort_signal.is_set():
            return None

        # Check time budget
        if time.time() - start_time > REQUEST_TIMEOUT_SECONDS:
            break

        route = _route(router, state, model, messages, options, capability)
        if not route:
            break

        sent_at = time.time()
        try:
            response = await dispatch_fn(route, messages, options)
        except Exception as e:
            last_error = (
                e if isinstance(e, ProviderHttpError) else ProviderHttpError(str(e), status=500)
            )
            if _note_failure(router, state, route, last_error) == "rate_limit":
                await asyncio.sleep(0.1)  # small backoff
            continue

        routed_via = f"{route.platform}/{route.model_id}"
        if isinstance(response, dict):
            usage = response.get("usage")
            response["routed_via"] = routed_via
        else:
            usage = response.usage
            response.routed_via = routed_via
        _note_success(router, route, usage, time.time() - sent_at)
        return response

    if last_error and classify_error(last_error) == "bad_request":
        raise last_error
    # All attempts exhausted
    return _build_exhaustion_response(
        last_error or ProviderHttpError(router.format_exhaustion([]), status=503), state, router
    )


async def _stream_dispatch(
    router: LLMRouter,
    state: FallbackState,
    dispatch_fn,
    model: str,
    messages: list[dict[str, Any]],
    options: dict[str, Any],
    abort_signal: asyncio.Event | None,
    capability: str,
) -> AsyncGenerator[ChatCompletionChunk]:
    """Stream from the first route that answers. Another route is tried only while nothing has
    been sent to the caller."""
    start_time = time.time()
    last_error: ProviderHttpError | None = None

    for _attempt in range(FALLBACK_MAX_RETRIES):
        if abort_signal and abort_signal.is_set():
            return
        if time.time() - start_time > REQUEST_TIMEOUT_SECONDS:
            break
        route = _route(router, state, model, messages, options, capability)
        if not route:
            break

        sent_at = time.time()
        sent, usage = False, None
        try:
            async for chunk in dispatch_fn(route):
                if abort_signal and abort_signal.is_set():
                    break
                sent = True
                usage = chunk.usage or usage
                chunk.routed_via = f"{route.platform}/{route.model_id}"
                yield chunk
        except Exception as e:
            last_error = (
                e if isinstance(e, ProviderHttpError) else ProviderHttpError(str(e), status=500)
            )
            category = _note_failure(router, state, route, last_error)
            if sent:
                raise last_error from e
            if category == "rate_limit":
                await asyncio.sleep(0.1)
            continue
        _note_success(router, route, usage, time.time() - sent_at)
        return

    if last_error and classify_error(last_error) == "bad_request":
        raise last_error
    reason = str(last_error) if last_error else router.format_exhaustion([])
    raise ProviderHttpError(f"All routes exhausted: {reason}", status=503)
