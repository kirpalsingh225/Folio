import json

import pytest

from folio.memory import ContextMemory, estimate_tokens
from folio.results import ResultPages, size
from folio.store import Store
from folio.tools import Tools


def all_pages(pages, first):
    rows = list(first[first["collection"]])
    while first["has_more"]:
        first = pages.read(first["result_ref"], cursor=first["next_cursor"])
        assert size(first) <= pages.budget
        rows.extend(first[first["collection"]])
    return rows


def test_size_aware_snapshot_continuation_is_complete_and_immutable(settings):
    pages = ResultPages(settings)
    original = {"items": [{"id": i, "text": 'नमस्ते\n"' * 30} for i in range(157)]}
    first = pages.save(original)
    original["items"].reverse()
    assert first["has_more"] and first["returned"] < settings.tool_page_size
    assert [r["id"] for r in all_pages(pages, first)] == list(range(157))


def test_cursor_is_bound_to_snapshot_and_run_and_replay_is_stable(settings):
    pages = ResultPages(settings)
    first = pages.save({"items": list(range(80))})
    other = pages.save({"items": list(range(80))})
    cursor = first["next_cursor"]
    assert pages.read(first["result_ref"], cursor=cursor) == pages.read(first["result_ref"], cursor=cursor)
    assert "error" in pages.read(other["result_ref"], cursor=cursor)
    assert "error" in ResultPages(settings).read(first["result_ref"], cursor=cursor)


def test_projection_auxiliary_collections_and_aggregate_scope(settings):
    pages = ResultPages(settings)
    first = pages.save(
        {
            "value": 12345,
            "metrics_scope": "entire_portfolio",
            "holdings": [{"symbol": f"S{i}", "details": "x" * 900} for i in range(200)],
            "sectors": [{"name": f"sector{i}"} for i in range(300)],
        },
        fields=["symbol"],
    )
    assert first["value"] == 12345 and first["total"] == 200
    assert "sectors" not in first and first["collections"]["sectors"] == 300
    assert all(set(r) == {"symbol"} for r in all_pages(pages, first))
    sectors = pages.read(first["result_ref"], collection="sectors")
    assert len(all_pages(pages, sectors)) == 300


def test_large_text_is_recoverable_in_unicode_safe_chunks(settings):
    pages = ResultPages(settings)
    original = 'hello नमस्ते 🌱 "\\\n' * 2000
    first = pages.save({"data": original})
    assert first["details_deferred"] and "data" not in first
    part = pages.read(first["result_ref"], path="/data")
    text = part["text"]
    while part["has_more"]:
        part = pages.read(part["result_ref"], cursor=part["next_cursor"])
        assert size(part) <= pages.budget
        text += part["text"]
    assert text == original


def test_single_oversized_item_is_recoverable_by_path(settings):
    pages = ResultPages(settings)
    first = pages.save({"items": [{"text": "z" * 9000}]})
    assert "error" in first and first["result_ref"]
    assert pages.read(first["result_ref"], path="/items/0/text")["text"]


def test_cache_eviction_is_explicit_and_bounded(settings):
    settings.tool_cache_entries = 1
    pages = ResultPages(settings)
    first = pages.save({"items": list(range(100))})
    pages.save({"items": [1]})
    assert "expired" in pages.read(first["result_ref"])["error"]
    assert not pages.cursors
    assert pages.bytes <= settings.tool_cache_bytes


def test_large_metadata_cannot_bypass_response_guard(settings):
    pages = ResultPages(settings)
    pages.budget = 512
    result = pages.save({**{f"metadata{i}": "x" for i in range(300)}, "items": [], "status": "synced"})
    assert size(result) <= pages.budget and result["status"] == "synced"
    assert result["details_deferred"] and result["result_ref"]


def test_offloading_error_details_never_turns_failure_into_success(settings):
    pages = ResultPages(settings)
    original = "provider error " * 2000
    result = pages.save({"error": original})
    assert "error" in result and size(result) <= pages.budget
    assert pages.read(result["result_ref"], path="/error")["text"]


def test_oversized_cache_entry_preserves_success_receipt(settings):
    settings.tool_cache_bytes = 4096
    pages = ResultPages(settings)
    result = pages.save({"status": "synced", "holdings": 1500, "triggered_alerts": ["a" * 9000]})
    assert result["status"] == "synced" and result["holdings"] == 1500
    assert result["details_unavailable"]
    assert pages.bytes <= settings.tool_cache_bytes


def test_active_context_compacts_only_old_payloads_and_keeps_pairing(settings):
    settings.context_active_recent_results = 1
    pages = ResultPages(settings)
    active = []
    refs = []
    for i in range(8):
        result = pages.save({"status": "synced", "items": ["x" * 1800]})
        refs.append(result["result_ref"])
        active.extend(
            [
                {
                    "role": "assistant",
                    "tool_calls": [
                        {"id": str(i), "type": "function", "function": {"name": "refresh_portfolio", "arguments": "{}"}}
                    ],
                },
                {"role": "tool", "tool_call_id": str(i), "content": json.dumps(result)},
            ]
        )
    memory = ContextMemory(None, settings, None, "a", "c", "r")
    compact = memory.compact_active(active, 7000)
    assert estimate_tokens(compact) < estimate_tokens(active)
    assert compact[-2:] == active[-2:]
    for i in range(8):
        assert compact[i * 2] == active[i * 2]
        receipt = json.loads(compact[i * 2 + 1]["content"])
        assert receipt["status"] == "synced"
        assert pages.read(receipt["result_ref"])["items"] == ["x" * 1800]
    assert "details_deferred" not in json.loads(active[1]["content"])


async def test_watchlists_alerts_and_filters_have_complete_continuation(settings):
    store = Store(settings.database_path)
    for i in range(125):
        store.execute("INSERT INTO watchlist VALUES(?,?,?)", ("alice", f"S{i:04}", "NSE"))
        store.execute(
            "INSERT INTO alerts VALUES(?,?,?,?,?,?,?,?,?)",
            (str(i), "alice", f"S{i:04}", "NSE", "above", 100, "active" if i % 2 else "pending", "now", None),
        )
    tools = Tools(store, settings, "alice", "alice@example.com")
    first = await tools.call("get_watchlist", {})
    store.execute("DELETE FROM watchlist WHERE user_id=?", ("alice",))
    assert len(all_pages(tools.results, first)) == 125
    assert first["collection_bounds"]["first"]["symbol"] == "S0000"
    final_page = tools.results.read(first["result_ref"], offset=120)
    assert final_page["items"][0]["symbol"] == "S0120"
    assert final_page["collection_bounds"]["first"]["symbol"] == "S0000"
    assert final_page["collection_bounds"]["last"]["symbol"] == "S0124"
    alerts = await tools.call("list_alerts", {"status": "active"})
    assert len(all_pages(tools.results, alerts)) == 62
    assert (await tools.call("list_alerts", {"symbol": "S0001"}))["total"] == 1
    assert (await Tools(store, settings, "bob", "bob@example.com").call("get_watchlist", {}))["total"] == 0


async def test_filtered_holdings_keep_full_portfolio_metrics(settings):
    store = Store(settings.database_path)
    store.save_snapshot(
        "alice",
        "csv:a",
        "a",
        [
            {"symbol": f"S{i}", "exchange": "NSE", "quantity": 1, "average_price": 10, "last_price": 20, "sector": "IT"}
            for i in range(101)
        ],
    )
    tools = Tools(store, settings, "alice", "a@example.com")
    result = await tools.call("get_portfolio", {"symbol": "s100"})
    assert result["total"] == 1 and result["count"] == 101
    assert result["value"] == 2020 and result["metrics_scope"] == "entire_portfolio"


async def test_retrieving_refresh_output_does_not_repeat_sync(settings, monkeypatch):
    calls = []

    async def sync(self, provider):
        calls.append(provider)
        return {"status": "synced", "triggered_alerts": [f"alert {i}" for i in range(200)]}

    monkeypatch.setattr(Tools, "sync", sync)
    tools = Tools(None, settings, "alice", "alice@example.com")
    result = await tools.call("refresh_portfolio", {"provider": "zerodha"})
    assert len(all_pages(tools.results, result)) == 200
    assert calls == ["zerodha"]


@pytest.mark.parametrize("budget", [512, 1024, 2000, 4000])
def test_dynamic_budget_and_page_count_caps(settings, budget):
    pages = ResultPages(settings)
    pages.budget = budget
    result = pages.save({"items": [{"id": i} for i in range(200)]}, limit=10000)
    assert size(result) <= budget
    assert result["returned"] <= settings.tool_page_max_size
    assert len(all_pages(pages, result)) == 200


async def test_agent_follows_pages_and_compacts_active_evidence(settings):
    from folio.agent import Agent
    from tests.conftest import tool

    settings.agent_max_steps = 16
    settings.tool_page_size = 50
    store = Store(settings.database_path)
    symbols = [f"STOCK{i:04}" + "X" * 20 for i in range(120)]
    for symbol in symbols:
        store.execute("INSERT INTO watchlist VALUES(?,?,?)", ("alice", symbol, "NSE"))
    conversation = store.conversation("alice", None, "Audit")

    class PagingModel:
        def __init__(self):
            self.requests = []
            self.seen = []

        async def stream(self, messages):
            import copy

            self.requests.append(copy.deepcopy(messages))
            results = [m for m in messages if m["role"] == "tool"]
            if not results:
                yield tool("get_watchlist", {})
                return
            result = json.loads(results[-1]["content"])
            self.seen.extend(row["symbol"] for row in result["items"])
            if result["has_more"]:
                yield tool("read_tool_result", {"result_ref": result["result_ref"], "cursor": result["next_cursor"]})
            else:
                yield {"content": "I finished reading the watchlist."}

    model = PagingModel()
    events = [
        event
        async for event in Agent(store, settings, model).run(
            "alice", "alice@example.com", conversation, "Read my watchlist"
        )
    ]
    assert events[-1]["status"] == "completed", {
        "errors": [e for e in events if e["type"] == "error"],
        "seen": len(model.seen),
        "last_result": next((m["content"] for m in reversed(model.requests[-1]) if m["role"] == "tool"), None),
    }
    assert model.seen == symbols
    assert any(
        "details_deferred" in m.get("content", "") for request in model.requests for m in request if m["role"] == "tool"
    )
    for request in model.requests:
        from folio.tools import tool_definitions

        assert (
            estimate_tokens({"messages": request, "tools": tool_definitions()})
            <= settings.context_budget_tokens - settings.model_max_output_tokens - 512
        )


async def test_long_history_search_keeps_original_text_retrievable(settings):
    store = Store(settings.database_path)
    conversation = store.conversation("alice", None, "Audit")
    original = "needle " + "long history " * 2000 + "important ending"
    store.message(conversation, "user", original)
    tools = Tools(store, settings, "alice", "alice@example.com", conversation)
    result = await tools.call("search_conversation", {"query": "needle"})
    assert result["matches"][0]["excerpt"]
    assert "full_messages" not in result and result["collections"]["full_messages"] == 1
    part = await tools.call(
        "read_tool_result", {"result_ref": result["result_ref"], "path": "/full_messages/0/content"}
    )
    text = part["text"]
    while part["has_more"]:
        part = await tools.call("read_tool_result", {"result_ref": part["result_ref"], "cursor": part["next_cursor"]})
        text += part["text"]
    assert text == original


async def test_web_passages_fit_shared_page_envelope(settings, monkeypatch):
    from folio.web_document import WebDocument

    tools = Tools(None, settings, "alice", "alice@example.com")
    tools.results.budget = 2000
    tools.research.sources["1"] = {"id": "1", "url": "https://example.com", "evidence": "search_snippet"}
    document = WebDocument("Evidence across a long extracted document. " * 500)

    async def load(identifier):
        return {"id": identifier, "url": "https://example.com", "document": document}

    monkeypatch.setattr(tools.research, "_load_document", load)
    result = await tools.call("read_web_pages", {"source_ids": ["1"]})
    assert size(result) <= tools.results.budget
    assert result["pages"][0]["text"]
    assert result["pages"][0]["next_start_passage"]
    assert not result["pages"][0]["coverage"]["complete"]
