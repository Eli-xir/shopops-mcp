# ShopOps

An AI agent that helps run a small online store. It answers questions about orders, stock and customer disputes by calling tools on an MCP server. The website shows every tool call behind each answer.

**Live demo:** https://shopops-mcp.vercel.app ([API docs](https://shopops-mcp.vercel.app/docs), MCP endpoint: `https://shopops-mcp.vercel.app/mcp`)

The store, its customers and its orders are sample data.

## How it works

```
Website ──► FastAPI ──► Agent (MCP client) ──► MCP server ──► SQLite store
              │                                    └────────► Exchange rate and weather APIs
              └──► REST API ──► the same store and external API functions
```

- **MCP server** (`app/mcp_server.py`): nine tools and one resource, served over Streamable HTTP at `/mcp`. Any MCP client can connect.
- **Agent** (`app/agent.py`): an MCP client that discovers the tools and calls them over the protocol. One question can use several tools: "Will weather delay order 1042?" looks up the order, then checks the forecast for its city.
- **FastAPI backend** (`app/main.py`): a REST API, the chat endpoint, the website and the MCP mount. Interactive docs are at `/docs`.
- **External services** (`app/external.py`): [open.er-api.com](https://www.exchangerate-api.com/docs/free) for exchange rates and [Open-Meteo](https://open-meteo.com/) for city lookup and forecasts. Neither needs a key.
- **Data layer** (`app/store.py`): SQLite, with the business rules enforced here so REST and MCP behave the same.

## MCP tools

| Tool | What it does |
| --- | --- |
| `store_summary` | Orders by status, revenue, low stock, open disputes |
| `search_orders` | List orders by status or customer |
| `get_order` | One order by number |
| `check_inventory` | Stock levels, or only what needs reordering |
| `restock_product` | Add units to a product |
| `list_disputes` | Disputes by status |
| `resolve_dispute` | Refund or reject an open dispute |
| `convert_currency` | Convert with current exchange rates |
| `delivery_weather` | Three-day forecast and delay risk for a city |

## How the agent chooses tools

- **Rules (default):** keyword matching, so the demo works without an API key. It understands the kinds of questions shown on the page, not free conversation.
- **Language model:** set `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` for any provider with an OpenAI-compatible chat completions API and tool calling. The model then picks the tools.

Both planners call the same tools over MCP. The page states which one is active.

## Run it locally

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. Run the tests with `python -m pytest`.

`.env.example` lists the optional settings. Set them as environment variables; the app doesn't load `.env` by itself, but `uvicorn app.main:app --env-file .env` does (this needs `pip install python-dotenv`).

## Main REST endpoints

| Method | Path |
| --- | --- |
| GET | `/api/dashboard`, `/api/summary`, `/api/orders`, `/api/orders/{id}`, `/api/products`, `/api/disputes` |
| POST | `/api/products/{sku}/restock`, `/api/disputes/{id}/resolve` |
| GET | `/api/convert`, `/api/weather/{city}`, `/api/tools` |
| POST | `/api/chat`, `/api/reset` |

## Limits

- On Vercel, the database is a temporary file on each server instance. Changes can disappear or differ between instances. A real store would need a hosted database.
- There are no user accounts, so anyone can change the sample data or reset it. Don't put real data in it.
- The delay risk uses simple rain and wind thresholds (20 mm or 50 km/h), not a courier's policy.
