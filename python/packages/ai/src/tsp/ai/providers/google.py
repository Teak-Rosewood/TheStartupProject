import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from .base import BaseProvider, ProviderHttpError, build_error, stream_error


def _finish_reason(reason: str | None) -> str:
    if reason == "MAX_TOKENS":
        return "length"
    if reason in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"):
        return "content_filter"
    return "stop"


def _usage(data: dict[str, Any]) -> dict[str, int]:
    usage = data.get("usageMetadata", {})
    return {
        "prompt_tokens": usage.get("promptTokenCount", 0),
        "completion_tokens": usage.get("candidatesTokenCount", 0),
        "total_tokens": usage.get("totalTokenCount", 0),
    }


class GoogleProvider(BaseProvider):
    """Google Gemini API adapter."""

    PLATFORM = "google"

    def __init__(self):
        self._http = httpx.AsyncClient(
            base_url="https://generativelanguage.googleapis.com/v1beta",
            timeout=60.0,
        )

    @staticmethod
    def _auth(api_key: str) -> dict[str, str]:
        # A header, never ``?key=``: URLs get logged and traced.
        return {"x-goog-api-key": api_key}

    @property
    def platform(self) -> str:
        return self.PLATFORM

    @property
    def name(self) -> str:
        return "Google (Gemini)"

    def _build_payload(
        self, messages: list[dict[str, Any]], model_id: str, options: dict[str, Any]
    ) -> dict[str, Any]:
        """Convert to Gemini API format."""
        contents = []
        system: list[dict[str, str]] = []
        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            if isinstance(content, list):
                # Handle multimodal - simplify for now
                parts = []
                for part in content:
                    if part.get("type") == "text":
                        parts.append({"text": part.get("text", "")})
                content = parts
            else:
                content = [{"text": content}]
            if role == "system":  # Gemini takes these apart from the conversation
                system.extend(content)
                continue
            role = "model" if role == "assistant" else "user"
            contents.append({"role": role, "parts": content})

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {},
        }
        if system:
            payload["systemInstruction"] = {"parts": system}
        if "temperature" in options:
            payload["generationConfig"]["temperature"] = options["temperature"]
        if "top_p" in options:
            payload["generationConfig"]["top_p"] = options["top_p"]
        if "max_tokens" in options:
            payload["generationConfig"]["maxOutputTokens"] = options["max_tokens"]
        if options.get("stop"):
            payload["generationConfig"]["stopSequences"] = options["stop"]

        return payload

    async def chat_completion(
        self,
        api_key: str,
        messages: list[dict[str, Any]],
        model_id: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        options = options or {}
        payload = self._build_payload(messages, model_id, options)
        url = f"/models/{model_id}:generateContent"

        try:
            resp = await self._http.post(url, json=payload, headers=self._auth(api_key))
        except httpx.RequestError as e:
            raise ProviderHttpError(f"Request failed: {e}")

        if resp.status_code >= 400:
            raise build_error(
                resp.status_code,
                resp.text,
                resp.json() if "application/json" in resp.headers.get("content-type", "") else None,
            )

        data = resp.json()
        return self._to_openai_format(data, model_id)

    async def stream_chat_completion(
        self,
        api_key: str,
        messages: list[dict[str, Any]],
        model_id: str,
        options: dict[str, Any] | None = None,
    ) -> AsyncGenerator[dict[str, Any]]:
        options = options or {}
        payload = self._build_payload(messages, model_id, options)
        url = f"/models/{model_id}:streamGenerateContent"

        try:
            async with self._http.stream(
                "POST",
                url,
                params={"alt": "sse"},  # without it the reply is one JSON array
                json=payload,
                headers=self._auth(api_key),
            ) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise build_error(resp.status_code, body.decode())
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        data = json.loads(line[5:])
                    except json.JSONDecodeError:
                        continue
                    if data.get("error"):
                        raise stream_error(data["error"])
                    chunk = self._to_chunk(data, model_id)
                    if chunk:
                        yield chunk
        except httpx.RequestError as e:
            raise ProviderHttpError(f"Request failed: {e}")

    def _to_chunk(self, data: dict[str, Any], model_id: str) -> dict[str, Any] | None:
        """One streamed reply as an OpenAI chunk; None when it has neither text nor an end."""
        candidate = (data.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in candidate.get("content", {}).get("parts", []))
        finish = candidate.get("finishReason")
        if not text and not finish:
            return None
        chunk: dict[str, Any] = {
            "id": f"chatcmpl-{model_id}",
            "object": "chat.completion.chunk",
            "model": model_id,
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": text},
                    "finish_reason": _finish_reason(finish) if finish else None,
                }
            ],
        }
        if finish:  # the token counts are running totals, complete on the last reply
            chunk["usage"] = _usage(data)
        return chunk

    def _to_openai_format(self, data: dict[str, Any], model_id: str) -> dict[str, Any]:
        content = ""
        for candidate in data.get("candidates", []):
            for part in candidate.get("content", {}).get("parts", []):
                content += part.get("text", "")

        candidates = data.get("candidates") or [{}]
        return {
            "id": f"chatcmpl-{model_id}",
            "object": "chat.completion",
            "model": model_id,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": _finish_reason(candidates[0].get("finishReason")),
                }
            ],
            "usage": _usage(data),
        }

    async def embedding(
        self,
        api_key: str,
        input: str | list[str],
        model_id: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``batchEmbedContents``. Options: ``input_type``, ``dims`` (``outputDimensionality``)."""
        options = options or {}
        texts = [input] if isinstance(input, str) else input
        task = "RETRIEVAL_QUERY" if options.get("input_type") == "query" else "RETRIEVAL_DOCUMENT"
        requests = []
        for text in texts:
            req: dict[str, Any] = {
                "model": f"models/{model_id}",
                "content": {"parts": [{"text": text}]},
                "taskType": task,
            }
            if options.get("dims"):
                req["outputDimensionality"] = options["dims"]
            requests.append(req)
        try:
            resp = await self._http.post(
                f"/models/{model_id}:batchEmbedContents",
                json={"requests": requests},
                headers=self._auth(api_key),
            )
        except httpx.RequestError as e:
            raise ProviderHttpError(f"Request failed: {e}", status=500)
        if resp.status_code >= 400:
            raise build_error(resp.status_code, resp.text[:300])
        vectors = [e.get("values", []) for e in resp.json().get("embeddings", [])]
        # The API reports no token usage; callers fall back to their own estimate.
        return {"data": [{"index": i, "embedding": v} for i, v in enumerate(vectors)], "usage": {}}

    async def validate_key(self, api_key: str) -> bool | dict[str, Any]:
        try:
            resp = await self._http.get(
                "/models",
                headers=self._auth(api_key),
                timeout=10.0,
            )
            return resp.status_code == 200
        except Exception as e:
            return {"valid": False, "error": f"Validation error: {e}"}

    async def list_models(self, api_key: str) -> list[dict[str, Any]]:
        resp = await self._http.get(
            "/models", params={"pageSize": 200}, headers=self._auth(api_key)
        )
        if resp.status_code != 200:
            raise build_error(resp.status_code, resp.text[:300])
        return [
            {"id": m["name"].removeprefix("models/"), **m}
            for m in resp.json().get("models", [])
            if {"generateContent", "embedContent"} & set(m.get("supportedGenerationMethods", []))
        ]

    async def close(self):
        await self._http.aclose()
