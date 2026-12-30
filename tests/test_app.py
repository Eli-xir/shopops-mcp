import json
import os
import tempfile

os.environ["SHOPOPS_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
for key in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "MCP_SERVER_URL"):
    os.environ.pop(key, None)

import pytest
from fastapi.testclient import TestClient

from app import agent, external, store
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    store.reset()

    async def fake_get(url, params=None):
        if "er-api" in url:
            return {"rates": {"USD": 0.0036, "PKR": 280.0}, "time_last_update_utc": "test"}
        if "geocoding" in url:
            return {"results": [{"name": params["name"], "country": "Pakistan", "latitude": 1, "longitude": 2}]}
        return {
            "daily": {
                "time": ["d1", "d2", "d3"],
                "precipitation_sum": [0, 25, 1],
                "wind_speed_10m_max": [10, 20, 15],
                "temperature_2m_max": [20, 21, 22],
            }
        }

    monkeypatch.setattr(external, "_get", fake_get)


def chat(client, message):
    r = client.post("/api/chat", json={"message": message})
    assert r.status_code == 200, r.text
    return r.json()


def tools_used(body):
    return [c["tool"] for c in body["tool_calls"]]


def test_site_and_rest(client):
    assert "ShopOps" in client.get("/").text
    s = client.get("/api/summary").json()
    assert s["orders"] == 7 and s["revenue_pkr"] == 73150
    assert client.get("/api/orders/9999").status_code == 404
    assert client.get("/api/orders", params={"status": "lost"}).status_code == 400
    assert [p["sku"] for p in client.get("/api/products?low_stock_only=true").json()] == ["MS-02", "WC-05"]


def test_agent_discovers_tools_over_mcp(client):
    names = {t["name"] for t in client.get("/api/tools").json()}
    assert names == {
        "store_summary", "search_orders", "get_order", "check_inventory", "restock_product",
        "list_disputes", "resolve_dispute", "convert_currency", "delivery_weather",
    }


def test_agent_chains_tools(client):
    body = chat(client, "Will weather delay order 1042?")
    assert tools_used(body) == ["get_order", "delivery_weather"]
    assert body["tool_calls"][1]["arguments"] == {"city": "Karachi"}
    assert "high" in body["reply"]
    body = chat(client, "How much is order 1045 in USD?")
    assert tools_used(body) == ["get_order", "convert_currency"] and "60.48 USD" in body["reply"]


def test_agent_changes_data(client):
    assert "23 in stock" in chat(client, "Restock WC-05 with 20")["reply"]
    assert "PKR 9,800" in chat(client, "Refund dispute 502")["reply"]
    assert "already closed" in chat(client, "Refund dispute 502")["reply"]
    assert client.get("/api/summary").json()["open_disputes"] == 1


def test_chat_returns_the_updated_store(client):
    disputes = chat(client, "Refund dispute 502")["store"]["disputes"]
    assert [d["status"] for d in disputes] == ["open", "refunded"]
    page = client.get("/api/dashboard").json()
    assert page["disputes"] == disputes and len(page["tools"]) == 9


def test_questions_do_not_change_data(client):
    chat(client, "Should I refund dispute 502?")
    chat(client, "What needs restocking?")
    assert client.get("/api/summary").json()["open_disputes"] == 2


def test_refund_limit(client):
    r = client.post("/api/disputes/501/resolve", json={"decision": "refund", "refund_pkr": 99999})
    assert r.status_code == 400
    assert "Refund must be" in chat(client, "Refund dispute 501 with 99999")["reply"]


def test_external_failure_is_reported(client, monkeypatch):
    async def down(url, params=None):
        raise external.ExternalServiceError("open.er-api.com is unavailable right now")

    monkeypatch.setattr(external, "_get", down)
    assert client.get("/api/convert?amount=1&source=USD&target=PKR").status_code == 502
    assert "unavailable" in chat(client, "100 USD to PKR")["reply"]


def test_llm_planner(client, monkeypatch):
    """Runs the LLM loop against a fake OpenAI-compatible API."""
    import httpx2

    monkeypatch.setenv("LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setenv("LLM_MODEL", "test")
    seen = []

    async def fake_post(self, url, json=None, **kw):
        seen.append(json)
        if len(seen) == 1:
            message = {"content": None, "tool_calls": [{"id": "1", "type": "function",
                       "function": {"name": "get_order", "arguments": '{"order_id": 1043}'}}]}
        else:
            message = {"content": "It is processing."}
        return httpx2.Response(200, json={"choices": [{"message": message}]}, request=httpx2.Request("POST", url))

    real_post = httpx2.AsyncClient.post

    async def route(self, url, **kw):
        return await (fake_post if "llm.test" in str(url) else real_post)(self, url, **kw)

    monkeypatch.setattr(httpx2.AsyncClient, "post", route)
    body = chat(client, "status of 1043?")
    assert body["mode"] == "llm" and tools_used(body) == ["get_order"] and body["reply"] == "It is processing."
    assert len(seen[0]["tools"]) == 9
    assert json.loads(seen[1]["messages"][-1]["content"])["customer"] == "Sana Malik"
