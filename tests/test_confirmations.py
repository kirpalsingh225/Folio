from fastapi.testclient import TestClient

from folio.tools import Tools


async def test_model_watchlist_change_needs_human_confirmation(client, app, account):
    tools = Tools(app.state.store, app.state.settings, account["id"], account["email"])
    proposal = await tools.call("update_watchlist", {"symbol": "INFY", "operation": "add"})
    identifier = proposal["action_id"]
    assert client.get("/api/watchlist").json() == []
    assert client.get("/api/actions").json()[0]["id"] == identifier
    assert client.post(f"/api/actions/{identifier}/confirm").status_code == 200
    assert client.get("/api/watchlist").json() == [{"symbol": "INFY", "exchange": "NSE"}]
    assert client.post(f"/api/actions/{identifier}/confirm").status_code == 409


async def test_model_cannot_cancel_alert_without_confirmation(client, app, account):
    tools = Tools(app.state.store, app.state.settings, account["id"], account["email"])
    alert = await tools.call("propose_alert", {"symbol": "INFY", "condition": "above", "target_price": 1600})
    client.post(f"/api/alerts/{alert['alert_id']}/confirm")
    change = await tools.call("cancel_alert", {"alert_id": alert["alert_id"]})
    assert client.get("/api/alerts").json()[0]["status"] == "active"
    client.post(f"/api/actions/{change['action_id']}/confirm")
    assert client.get("/api/alerts").json()[0]["status"] == "cancelled"


async def test_cross_account_confirmation_rejected(client, app, account):
    tools = Tools(app.state.store, app.state.settings, account["id"], account["email"])
    proposal = await tools.call("update_watchlist", {"symbol": "INFY", "operation": "add"})
    with TestClient(app, headers={"X-Folio": "1"}) as bob:
        bob.post("/api/auth/register", json={"email": "bob@example.com", "password": "another-test-password"})
        assert bob.post(f"/api/actions/{proposal['action_id']}/confirm").status_code == 404
        assert bob.get("/api/actions").json() == []


async def test_rejected_change_cannot_be_confirmed(client, app, account):
    tools = Tools(app.state.store, app.state.settings, account["id"], account["email"])
    proposal = await tools.call("update_watchlist", {"symbol": "INFY", "operation": "add"})
    identifier = proposal["action_id"]
    client.delete("/api/actions/" + identifier)
    assert client.post(f"/api/actions/{identifier}/confirm").status_code == 409
    assert client.get("/api/watchlist").json() == []


async def test_portfolio_tools_paginate_large_import(settings):
    from folio.store import Store

    store = Store(settings.database_path)
    rows = [
        {
            "symbol": f"STOCK{i}",
            "exchange": "NSE",
            "quantity": 1,
            "average_price": 100,
            "last_price": 120,
            "sector": "Other",
        }
        for i in range(60)
    ]
    store.save_snapshot("alice", "csv:a", "a", rows)
    tools = Tools(store, settings, "alice", "alice@example.com")
    first = await tools.call("get_portfolio", {})
    collected = list(first["holdings"])
    page = first
    while page["has_more"]:
        page = await tools.call("read_tool_result", {"result_ref": page["result_ref"], "cursor": page["next_cursor"]})
        collected.extend(page["holdings"])
    assert len(collected) == 60
    assert len({r["symbol"] for r in collected}) == 60
    assert first["has_more"] and first["returned"] <= settings.tool_page_size
    assert first["value"] == 7200
