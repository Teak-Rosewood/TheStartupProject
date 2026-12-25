import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from .base import BaseProvider, ProviderHttpError, build_error, stream_error


def _finish_reason(reason: str | None) -> str:
    return "length" if (reason or "").upper() == "MAX_TOKENS" else "stop"


def _usage(usage: dict[str, Any] | None) -> dict[str, int]:
    usage = usage or {}
    counts = usage.get("tokens") or usage.get("billed_units") or {}
    prompt, completion = int(counts.get("input_tokens", 0)), int(counts.get("output_tokens", 0))
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }


class CohereProvider(BaseProvider):
    """Cohere API adapter (Command models). Chat uses the v2 API; embeddings and the model list v1."""

    PLATFORM = "cohere"
    API_VERSION = "2023-03-24"
    CHAT_URL = "https://api.cohere.com/v2/chat"

    def __init__(self):
        self._http = httpx.AsyncClient(
            base_url="https://api.cohere.com/v1",
            headers={"Cohere-Version": self.API_VERSION},
            timeout=60.0,
        )

    @property
    def platform(self) -> str:
        return self.PLATFORM

    @property
    def name(self) -> str:
        return "Cohere"

    def _build_payload(
        self, messages: list[dict[str, Any]], model_id: str, options: dict[str, Any]
    ) -> dict[str, Any]:
        turns = []
        for msg in messages:
            content = msg.get("content") or ""
            if isinstance(content, list):  # text parts only
                content = "".join(p.get("text", "") for p in content if p.get("type") == "text")
            turns.append({"role": msg.get("role", "user"), "content": content})
        payload: dict[str, Any] = {"model": model_id, "messages": turns}
        for key in ("temperature", "max_tokens"):
            if options.get(key) is not None:
                payload[key] = options[key]
        top_p = options.get("top_p", options.get("p"))
        if top_p is not None:
            payload["p"] = top_p
        stop = options.get("stop")
        if stop:
            payload["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)
        return payload

    async def chat_completion(
        self,
        api_key: str,
        messages: list[dict[str, Any]],
        model_id: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = self._build_payload(messages, model_id, options or {})
        try:
            resp = await self._http.post(
                self.CHAT_URL, json=payload, headers={"Authorization": f"Bearer {api_key}"}
            )
        except httpx.RequestError as e:
            raise ProviderHttpError(f"Request failed: {e}")

        if resp.status_code >= 400:
            raise build_error(resp.status_code, resp.text[:300])

        return self._to_openai_format(resp.json(), model_id)

    def _to_openai_format(self, data: dict[str, Any], model_id: str) -> dict[str, Any]:
        parts = (data.get("message") or {}).get("content") or []
        text = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
        return {
            "id": f"chatcmpl-{model_id}",
            "object": "chat.completion",
            "model": model_id,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": _finish_reason(data.get("finish_reason")),
                }
            ],
            "usage": _usage(data.get("usage")),
        }

    async def stream_chat_completion(
        self,
        api_key: str,
        messages: list[dict[str, Any]],
        model_id: str,
        options: dict[str, Any] | None = None,
    ) -> AsyncGenerator[dict[str, Any]]:
        payload = self._build_payload(messages, model_id, options or {})
        payload["stream"] = True
        try:
            async with self._http.stream(
                "POST",
                self.CHAT_URL,
                json=payload,
                headers={"Authorization": f"Bearer {api_key}"},
            ) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise build_error(resp.status_code, body.decode()[:300])
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:])
                    except json.JSONDecodeError:
                        continue
                    chunk = self._to_chunk(event, model_id)
                    if chunk:
                        yield chunk
        except httpx.RequestError as e:
            raise ProviderHttpError(f"Request failed: {e}")

    def _to_chunk(self, event: dict[str, Any], model_id: str) -> dict[str, Any] | None:
        """``content-delta`` carries text, ``message-end`` the finish reason and token counts."""
        delta = event.get("delta") or {}
        if (
            event.get("type") == "message-end"
            and str(delta.get("finish_reason")).upper() == "ERROR"
        ):
            raise stream_error({"message": delta.get("error") or "the model reported an error"})
        if event.get("type") == "content-delta":
            text = ((delta.get("message") or {}).get("content") or {}).get("text", "")
            finish = None
        elif event.get("type") == "message-end":
            text, finish = "", _finish_reason(delta.get("finish_reason"))
        else:
            return None
        chunk: dict[str, Any] = {
            "id": f"chatcmpl-{model_id}",
            "object": "chat.completion.chunk",
            "model": model_id,
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": finish}],
        }
        if finish:
            chunk["usage"] = _usage(delta.get("usage"))
        return chunk

    async def embedding(
        self,
        api_key: str,
        input: str | list[str],
        model_id: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``POST /embed``. Options: ``input_type`` ("document" or "query")."""
        options = options or {}
        texts = [input] if isinstance(input, str) else input
        payload = {
            "model": model_id,
            "texts": texts,
            "input_type": "search_query"
            if options.get("input_type") == "query"
            else "search_document",
            "embedding_types": ["float"],
        }
        try:
            resp = await self._http.post(
                "/embed", json=payload, headers={"Authorization": f"Bearer {api_key}"}
            )
        except httpx.RequestError as e:
            raise ProviderHttpError(f"Request failed: {e}", status=500)
        if resp.status_code >= 400:
            raise build_error(resp.status_code, resp.text[:300])
        data = resp.json()
        vectors = data.get("embeddings", [])
        if isinstance(vectors, dict):  # shape when embedding_types is requested
            vectors = vectors.get("float", [])
        tokens = (data.get("meta") or {}).get("billed_units", {}).get("input_tokens", 0)
        return {
            "data": [{"index": i, "embedding": v} for i, v in enumerate(vectors)],
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }

    async def validate_key(self, api_key: str) -> bool | dict[str, Any]:
        try:
            await self.list_models(api_key)
            return True
        except ProviderHttpError as e:
            return {"valid": False, "error": str(e)}

    async def list_models(self, api_key: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for endpoint in ("chat", "embed"):
            resp = await self._http.get(
                "/models",
                headers={"Authorization": f"Bearer {api_key}"},
                params={"endpoint": endpoint, "page_size": 100},
                timeout=15.0,
            )
            if resp.status_code != 200:
                raise build_error(resp.status_code, resp.text[:300])
            found += [{"id": m["name"], **m} for m in resp.json().get("models", [])]
        return found

    async def close(self):
        await self._http.aclose()
