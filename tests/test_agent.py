import pytest

from folio.agent import Agent, ModelError
from folio.store import Store
from folio.tools import Tools
from tests.conftest import ScriptedModel, tool


async def run_agent(settings, turns, message="Help me understand my portfolio"):
    store = Store(settings.database_path)
    model = ScriptedModel(turns)
    agent = Agent(store, settings, model)
    conversation = store.conversation("alice", None, message)
    events = [e async for e in agent.run("alice", "alice@example.com", conversation, message)]
    return events, store, model, conversation


async def test_multistep_tools_natural_answer_and_memory(settings):
    chunks = [
        [tool("get_portfolio", {})],
        [tool("analyze_concentration", {})],
        [
            {"content": "Your portfolio is currently empty. "},
            {"content": "Import your holdings and we can explore them together."},
        ],
    ]
    events, store, model, conversation = await run_agent(settings, chunks)
    assert [e["name"] for e in events if e["type"] == "tool_start"] == ["get_portfolio", "analyze_concentration"]
    assert "Import your holdings" in "".join(e.get("text", "") for e in events)
    assert events[-1]["status"] == "completed"
    assert any(m["role"] == "tool" for m in model.requests[-1])
    assert store.history(conversation)[-1]["role"] == "assistant"
    model.turns = [[{"content": "Yes, I remember our previous question."}]]
    agent = Agent(store, settings, model)
    _ = [e async for e in agent.run("alice", "alice@example.com", conversation, "What did we just discuss?")]
    assert any("Import your holdings" in (m.get("content") or "") for m in model.requests[-1])


async def test_greeting_does_not_require_tool(settings):
    events, _, model, _ = await run_agent(settings, [[{"content": "Hi! What would you like to explore?"}]], "Hi")
    assert not any(e["type"] == "tool_start" for e in events)
    assert len(model.requests) == 1


async def test_fragmented_tool_call_arguments(settings):
    turns = [
        [
            {"tool_calls": [{"index": 0, "id": "call1", "function": {"name": "get_", "arguments": "{"}}]},
            {"tool_calls": [{"index": 0, "function": {"name": "portfolio", "arguments": "}"}}]},
        ],
        [{"content": "There are no imported holdings yet."}],
    ]
    events, _, _, _ = await run_agent(settings, turns)
    assert any(e["type"] == "tool_end" and e["name"] == "get_portfolio" and e["status"] == "ok" for e in events)


async def test_invalid_tool_is_reported_and_model_can_recover(settings):
    events, _, model, _ = await run_agent(
        settings, [[tool("get_portfolio", {"user_id": "bob"})], [{"content": "I couldn’t complete that lookup."}]]
    )
    assert next(e for e in events if e["type"] == "tool_end")["status"] == "error"
    assert "Invalid tool arguments" in model.requests[-1][-1]["content"]
    assert events[-1]["status"] == "completed"


async def test_unknown_tool_cannot_execute(settings):
    events, _, _, _ = await run_agent(
        settings, [[tool("place_order", {"symbol": "INFY"})], [{"content": "I cannot place trades."}]]
    )
    assert next(e for e in events if e["type"] == "tool_end")["status"] == "error"


async def test_research_can_continue_past_previous_step_limit(settings):
    settings.context_budget_tokens = 100000
    turns = [[tool("get_portfolio", {}, identifier=f"call-{i}")] for i in range(20)]
    turns.append([{"content": "Finished checking the available portfolio evidence."}])
    events, store, model, _ = await run_agent(settings, turns)
    assert len(model.requests) == 21
    assert len([e for e in events if e["type"] == "tool_end"]) == 20
    assert not any(e["type"] == "error" for e in events)
    assert events[-1]["status"] == "completed"
    assert store.one("SELECT status FROM runs")["status"] == "completed"


async def test_provider_failure_is_explicit(settings):
    events, store, _, _ = await run_agent(settings, [ModelError("Model unavailable")])
    assert any(e["type"] == "error" and e["message"] == "Model unavailable" for e in events)
    assert store.one("SELECT status FROM runs")["status"] == "failed"


async def test_alert_proposal_is_inert_and_idempotent(settings):
    store = Store(settings.database_path)
    tools = Tools(store, settings, "alice", "alice@example.com")
    args = {"symbol": "INFY", "condition": "above", "target_price": 100}
    a = await tools.call("propose_alert", args)
    b = await tools.call("propose_alert", args)
    assert a["alert_id"] == b["alert_id"]
    assert tools.check_alerts([{"symbol": "INFY", "exchange": "NSE", "last_price": 200}]) == []
    store.execute("UPDATE alerts SET status='active'")
    assert len(tools.check_alerts([{"symbol": "INFY", "exchange": "NSE", "last_price": 200}])) == 1
    assert tools.check_alerts([{"symbol": "INFY", "exchange": "NSE", "last_price": 200}]) == []


async def test_cross_user_alert_cancel_and_watchlist(settings):
    store = Store(settings.database_path)
    alice = Tools(store, settings, "alice", "alice@example.com")
    bob = Tools(store, settings, "bob", "bob@example.com")
    alert = await alice.call("propose_alert", {"symbol": "INFY", "condition": "above", "target_price": 100})
    assert "error" in await bob.call("cancel_alert", {"alert_id": alert["alert_id"]})
    proposed = await alice.call("update_watchlist", {"symbol": "INFY", "operation": "add"})
    assert proposed["status"] == "confirmation_required"
    assert (await bob.call("get_watchlist", {}))["items"] == []
    assert (await alice.call("get_watchlist", {}))["items"] == []


async def test_unconfigured_search_returns_no_fake_news(settings):
    settings.search_provider = "disabled"
    tools = Tools(Store(settings.database_path), settings, "alice", "alice@example.com")
    result = await tools.call("search_web", {"queries": ["Latest INFY news"], "topic": "news", "recency": "w"})
    assert result["status"] == "unavailable"
    assert "results" not in result


async def test_scenario_uses_calculated_values_and_flags_partial(settings):
    store = Store(settings.database_path)
    store.save_snapshot(
        "alice",
        "csv:a",
        "a",
        [
            {
                "symbol": "INFY",
                "exchange": "NSE",
                "quantity": 10,
                "average_price": 100,
                "last_price": 120,
                "sector": "IT",
            }
        ],
    )
    tools = Tools(store, settings, "alice", "alice@example.com")
    result = await tools.call("simulate_price_change", {"symbol": "INFY", "change_percent": -10})
    assert result["hypothetical_change"] == -120
    assert result["portfolio_value_after"] == 1080
    assert result["portfolio_change_percent"] == -10
    assert result["holding_weight_after"] == 100
    assert result["sector_impacts"] == [{"sector": "IT", "weight_before": 100, "weight_after": 100}]


async def test_proposal_ids_are_kept_out_of_model_context(settings):
    events, _, model, _ = await run_agent(
        settings,
        [
            [tool("propose_alert", {"symbol": "INFY", "condition": "above", "target_price": 1600})],
            [{"content": "I've prepared a proposal. Confirm it in Alerts."}],
        ],
    )
    proposal = next(e["proposal"] for e in events if e.get("proposal"))
    assert proposal["alert_id"]
    tool_message = model.requests[-1][-1]["content"]
    assert proposal["alert_id"] not in tool_message
    assert "confirmation_required" in tool_message


async def test_tool_schema_prevents_user_id_injection(settings):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        await Tools(Store(settings.database_path), settings, "alice", "a").call("list_alerts", {"user_id": "bob"})


async def test_sub_one_percent_weights_keep_explicit_units(settings):
    store = Store(settings.database_path)
    store.save_snapshot(
        "alice",
        "csv:units",
        "Units",
        [
            {
                "symbol": "SMALL",
                "exchange": "NSE",
                "quantity": 10,
                "last_price": 105,
                "average_price": 100,
                "sector": "IT",
            },
            {
                "symbol": "LARGE",
                "exchange": "NSE",
                "quantity": 1,
                "last_price": 190350,
                "average_price": 190350,
                "sector": "Finance",
            },
        ],
    )
    tools = Tools(store, settings, "alice", "alice@example.com")
    scenario = await tools.call("simulate_price_change", {"symbol": "SMALL", "change_percent": -10})
    assert scenario["holding_weight_before"] == 0.55
    assert scenario["holding_weight_after"] == 0.49
    assert scenario["portfolio_value_after"] == 191295
    assert scenario["percentage_unit"].startswith("percent (0-100)")
    portfolio = await tools.call("get_portfolio", {"symbol": "SMALL"})
    concentration = await tools.call("analyze_concentration", {})
    assert portfolio["percentage_unit"] == concentration["percentage_unit"] == scenario["percentage_unit"]


async def test_unbounded_agent_still_honors_cancellation(settings):
    import asyncio

    started = asyncio.Event()

    class WaitingModel:
        async def stream(self, messages):
            started.set()
            await asyncio.Event().wait()
            yield {"content": "unreachable"}

    store = Store(settings.database_path)
    conversation = store.conversation("alice", None, "Cancel")
    agent = Agent(store, settings, WaitingModel())

    async def collect():
        return [e async for e in agent.run("alice", "alice@example.com", conversation, "Continue")]

    task = asyncio.create_task(collect())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.one("SELECT status FROM runs")["status"] == "cancelled"
    assert not agent.locks[conversation].locked()
