"""FastAPI app: the REST API, the agent endpoint, the MCP server at /mcp and the website."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx2
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import agent, external, store
from .mcp_server import mcp, mcp_app

log = logging.getLogger("shopops")
INDEX = Path(__file__).parent.parent / "static" / "index.html"


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.ensure()
    async with mcp.session_manager.run():
        yield


app = FastAPI(
    title="ShopOps API",
    description="Store operations over REST, and the same operations as MCP tools at /mcp.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(store.StoreError)
async def store_error(_: Request, exc: store.StoreError):
    status = 404 if "does not exist" in str(exc) else 400
    return JSONResponse({"detail": str(exc)}, status_code=status)


@app.exception_handler(external.ExternalServiceError)
async def external_error(_: Request, exc: external.ExternalServiceError):
    return JSONResponse({"detail": str(exc)}, status_code=502)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)


class RestockRequest(BaseModel):
    quantity: int = Field(ge=1, le=1000)


class ResolveRequest(BaseModel):
    decision: Literal["refund", "reject"]
    refund_pkr: int = Field(default=0, ge=0)
    note: str = Field(default="", max_length=300)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(INDEX)


@app.get("/api/health")
def health():
    return {"status": "ok", "agent_mode": "llm" if agent.llm_enabled() else "rules"}


def snapshot() -> dict:
    return {
        "summary": store.summary(),
        "orders": store.list_orders(),
        "products": store.list_products(),
        "disputes": store.list_disputes(),
    }


@app.get("/api/dashboard")
async def dashboard():
    """Everything the website shows, in one response.

    Serverless instances don't share the SQLite file, so parallel requests could disagree.
    """
    return {
        **snapshot(),
        "agent_mode": "llm" if agent.llm_enabled() else "rules",
        "tools": await agent.list_tools(),
    }


@app.get("/api/summary")
def get_summary():
    return store.summary()


@app.get("/api/orders")
def get_orders(status: str | None = None, customer: str | None = None):
    return store.list_orders(status, customer)


@app.get("/api/orders/{order_id}")
def get_order(order_id: int):
    return store.get_order(order_id)


@app.get("/api/products")
def get_products(low_stock_only: bool = False):
    return store.list_products(low_stock_only)


@app.post("/api/products/{sku}/restock")
def post_restock(sku: str, body: RestockRequest):
    return store.restock(sku, body.quantity)


@app.get("/api/disputes")
def get_disputes(status: str | None = None):
    return store.list_disputes(status)


@app.post("/api/disputes/{dispute_id}/resolve")
def post_resolve(dispute_id: int, body: ResolveRequest):
    return store.resolve_dispute(dispute_id, body.decision, body.refund_pkr, body.note)


@app.get("/api/convert")
async def get_convert(amount: float, source: str, target: str):
    return await external.convert(amount, source, target)


@app.get("/api/weather/{city}")
async def get_weather(city: str):
    return await external.delivery_weather(city)


@app.get("/api/tools")
async def get_tools():
    """The tools the agent discovers by connecting to the MCP server."""
    return await agent.list_tools()


@app.post("/api/chat")
async def chat(body: ChatRequest):
    try:
        result = await agent.run(body.message)
        return {**result, "store": snapshot()}
    except* httpx2.HTTPError as group:
        log.error("Agent request failed: %r", group.exceptions)
    # Reached only after an error, because success returns above.
    raise HTTPException(502, "The language model or MCP server could not be reached")


@app.post("/api/reset")
def reset():
    """Restore the sample data."""
    store.reset()
    return {"status": "reset", "store": snapshot()}


# Mounted last so it only receives what the routes above don't match. It serves /mcp.
app.mount("/", mcp_app)
