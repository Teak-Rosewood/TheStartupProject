"""A minimal product API in one file: roles (tsp-accounts), plans and GST (tsp-payments) and an
AI answer (tsp-ai) behind a stand-in model. No database, no API key, no network.

Run:  cd python && uv run uvicorn --app-dir examples/quickstart app:app   (the test is in examples/tests)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, Header, HTTPException
from tsp.accounts import has_role
from tsp.ai import ChatCompletionResponse, LLMClient, ModelCandidate
from tsp.ai.providers.base import BaseProvider
from tsp.payments import load_plans
from tsp.payments.gst import INTER, INTRA, split_inclusive, supply_type

PLANS = load_plans(Path(__file__).with_name("plans.toml"))
SELLER_STATE = "29"  # Karnataka


class EchoProvider(BaseProvider):
    """Stands in for a real model: answers with the question it was asked."""

    platform, name = "echo", "Echo"

    async def chat_completion(self, api_key, messages, model_id, options=None) -> dict[str, Any]:
        text = f"You asked: {messages[-1]['content']}"
        return {
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
        }

    async def stream_chat_completion(self, api_key, messages, model_id, options=None):
        raise NotImplementedError
        yield {}

    async def validate_key(self, api_key: str) -> bool:
        return True

    async def close(self) -> None:
        pass


def make_llm() -> LLMClient:
    llm = LLMClient()
    llm._router.add_provider("echo", EchoProvider(), [ModelCandidate("echo", "echo-1", "echo-1")])
    llm._router.add_key("echo", "k")
    return llm


def build_app(llm: LLMClient | None = None) -> FastAPI:
    llm = llm or make_llm()
    app = FastAPI(title="Quickstart")

    @app.get("/plans")
    def plans() -> list[dict[str, Any]]:
        return [{"code": p.code, "name": p.name, "amount": p.amount} for p in PLANS]

    @app.get("/quote/{code}")
    def quote(code: str, buyer_state: str = SELLER_STATE) -> dict[str, Any]:
        plan = next((p for p in PLANS if p.code == code), None)
        if plan is None:
            raise HTTPException(404, "unknown plan")
        supply = supply_type(SELLER_STATE, "IN", buyer_state)
        tax = split_inclusive(plan.amount, 18, supply)
        return {
            "supply": tax.supply,
            "taxable": tax.taxable,
            "cgst": tax.cgst,
            "sgst": tax.sgst,
            "igst": tax.igst,
            "total": tax.total,
        }

    @app.post("/ask")
    async def ask(question: str, x_role: str = Header("member")) -> dict[str, str]:
        if x_role not in ("member", "admin", "owner") or not has_role(x_role, "member"):
            raise HTTPException(403, "sign in first")
        resp = cast(
            ChatCompletionResponse,
            await cast(Any, llm.chat.create)(
                model="echo-1", messages=[{"role": "user", "content": question}]
            ),
        )
        return {"answer": resp.choices[0].message.content or ""}

    return app


app = build_app()
__all__ = ["app", "build_app", "INTRA", "INTER"]
