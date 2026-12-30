"""The MCP server. Any MCP client can connect to it at /mcp (Streamable HTTP)."""

import functools
import inspect
from typing import Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from . import external, store

mcp = MCPServer(
    "ShopOps",
    instructions="Tools for running a small online store: orders, stock, disputes, "
    "currency conversion and delivery weather. Amounts are in PKR unless stated.",
)


def tool(fn):
    """Register a tool and pass expected errors to the client.

    The SDK hides the text of unexpected exceptions, so errors meant for the user become ToolError.
    """
    expected = (store.StoreError, external.ExternalServiceError)
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except expected as exc:
                raise ToolError(str(exc)) from exc

    else:

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except expected as exc:
                raise ToolError(str(exc)) from exc

    return mcp.tool()(wrapper)


@tool
def store_summary() -> dict[str, Any]:
    """Totals for the store: orders by status, revenue excluding cancelled orders, low stock, open disputes."""
    return store.summary()


@tool
def search_orders(
    status: Literal["processing", "shipped", "delivered", "cancelled"] | None = None,
    customer: str | None = None,
) -> dict[str, Any]:
    """List orders, optionally filtered by status or by part of the customer's name."""
    return {"orders": store.list_orders(status, customer)}


@tool
def get_order(order_id: int) -> dict[str, Any]:
    """Get one order by its number, including the destination city."""
    return store.get_order(order_id)


@tool
def check_inventory(low_stock_only: bool = False) -> dict[str, Any]:
    """List products with stock levels. Set low_stock_only to see only what needs reordering."""
    return {"products": store.list_products(low_stock_only)}


@tool
def restock_product(sku: str, quantity: int) -> dict[str, Any]:
    """Add units to a product's stock. This changes data, so use it only when the user asks for it."""
    return store.restock(sku, quantity)


@tool
def list_disputes(
    status: Literal["open", "refunded", "rejected"] | None = None,
) -> dict[str, Any]:
    """List customer disputes, optionally filtered by status."""
    return {"disputes": store.list_disputes(status)}


@tool
def resolve_dispute(
    dispute_id: int, decision: Literal["refund", "reject"], refund_pkr: int = 0, note: str = ""
) -> dict[str, Any]:
    """Close an open dispute. refund_pkr 0 refunds the full order total. Use only when the user states the decision."""
    return store.resolve_dispute(dispute_id, decision, refund_pkr, note)


@tool
async def convert_currency(amount: float, source: str, target: str) -> dict[str, Any]:
    """Convert an amount between currencies with current rates. Codes are three letters, such as PKR or USD."""
    return await external.convert(amount, source, target)


@tool
async def delivery_weather(city: str) -> dict[str, Any]:
    """Three-day forecast for a city, with a delay risk based on rain and wind."""
    return await external.delivery_weather(city)


@mcp.resource("shopops://policy/disputes")
def dispute_policy() -> str:
    """The rules that the server enforces for disputes."""
    return (
        "A dispute can be settled once. A refund cannot exceed the order total. "
        "A refund amount of 0 means the full order total."
    )


# Stateless with JSON responses, so any serverless instance can answer any request.
# Host checking is off because the deployment's hostname isn't known in advance.
mcp_app = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
