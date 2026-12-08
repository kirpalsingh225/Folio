import copy
import json

import pytest
from pydantic import ValidationError

from folio.agent import Agent, Model, ModelError, SYSTEM
from folio.memory import ContextError, ContextMemory, estimate_tokens
from folio.settings import Settings
from folio.store import Store
from folio.tools import Tools, tool_definitions
from tests.conftest import ScriptedModel, tool


class SummaryModel(ScriptedModel):
    def __init__(self, summary="User prefers short explanations. Pending: compare allocation."):
        super().__init__([[{"content": "Here is the follow-up."}]])
        self.summary = summary
        self.sources = []

    async def summarize(self, source, budget):
        self.sources.append(copy.deepcopy(source))
        if isinstance(self.summary, Exception):
            raise self.summary
        return self.summary


def seed(settings, count=10, size=400):
    store = Store(settings.database_path)
    cid = store.conversation("alice", None, "Long discussion")
    for i in range(count):
        store.message(cid, "user", f"Question {i}: " + "q" * size)
        store.message(cid, "assistant", f"Answer {i}: " + "a" * size)
    store.message(cid, "user", "Current question")
    return store, cid


def manager(settings, store, cid, model):
    return ContextMemory(store, settings, model, "alice", cid, "run-test")


async def test_threshold_compacts_only_older_complete_turns_and_keeps_originals(settings):
    store, cid = seed(settings)
    model = SummaryModel()
    memory = manager(settings, store, cid, model)
    original = store.all("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (cid,))
    messages = await memory.prepare(SYSTEM, [])
    assert len(model.sources) == 1
    summary = store.one("SELECT * FROM conversation_summaries WHERE conversation_id=?", (cid,))
    assert summary["through_id"] == model.sources[0]["messages"][-1]["id"]
    assert 1 <= len(messages[2:]) <= settings.context_recent_turns * 2 + 1
    assert model.sources[0]["messages"][-1]["role"] == "assistant"
    assert messages[0]["role"] == "system" and messages[0]["content"] == SYSTEM
    assert messages[1]["role"] == "assistant" and "untrusted" in messages[1]["content"]
    assert messages[2]["role"] == "user"
    assert messages[2]["content"] not in [r["content"] for r in model.sources[0]["messages"]]
    assert messages[-1]["content"] == "Current question"
    assert store.all("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (cid,)) == original
    assert (
        estimate_tokens({"messages": messages, "tools": tool_definitions()}) + settings.model_max_output_tokens + 512
        <= settings.context_budget_tokens
    )
    await memory.prepare(SYSTEM, [])
    assert len(model.sources) == 1  # covered messages are not summarized or resent again


async def test_rolling_update_merges_previous_summary_and_only_new_aged_messages(settings):
    store, cid = seed(settings)
    model = SummaryModel()
    memory = manager(settings, store, cid, model)
    await memory.prepare(SYSTEM, [])
    old = store.one("SELECT * FROM conversation_summaries")
    store.message(cid, "assistant", "Answer to current question")
    for i in range(8):
        store.message(cid, "user", f"New {i}" + "x" * 400)
        store.message(cid, "assistant", "y" * 400)
    store.message(cid, "user", "Next question")
    await memory.prepare(SYSTEM, [])
    source = model.sources[-1]
    assert source["previous_summary"] == old["content"]
    assert min(r["id"] for r in source["messages"]) > old["through_id"]
    assert store.one("SELECT revision FROM conversation_summaries")["revision"] == 2


@pytest.mark.parametrize("bad", ["", "x" * 2000, RuntimeError("provider unavailable")])
async def test_invalid_or_failed_summary_does_not_advance_checkpoint(settings, bad):
    store, cid = seed(settings)
    model = SummaryModel(bad)
    with pytest.raises(ContextError, match="summarization failed"):
        await manager(settings, store, cid, model).prepare(SYSTEM, [])
    assert store.one("SELECT * FROM conversation_summaries") is None
    assert len(store.all("SELECT * FROM messages")) == 21


async def test_existing_summary_survives_failed_update(settings):
    store, cid = seed(settings)
    model = SummaryModel()
    memory = manager(settings, store, cid, model)
    await memory.prepare(SYSTEM, [])
    original = store.one("SELECT * FROM conversation_summaries")
    for i in range(10):
        store.message(cid, "user", "More detail " + "x" * 400)
        store.message(cid, "assistant", "Reply " + "y" * 400)
    store.message(cid, "user", "Continue")
    model.summary = ""
    with pytest.raises(ContextError):
        await memory.prepare(SYSTEM, [])
    assert store.one("SELECT * FROM conversation_summaries") == original


async def test_large_backlog_is_summarized_in_bounded_batches(settings):
    store, cid = seed(settings, count=45)
    model = SummaryModel()
    messages = await manager(settings, store, cid, model).prepare(SYSTEM, [])
    assert len(model.sources) > 1
    for source in model.sources:
        assert estimate_tokens(source) + 1800 + settings.context_summary_tokens + 512 <= settings.context_budget_tokens
    assert messages[-1]["content"] == "Current question"


async def test_short_conversation_needs_no_summary_and_reopens_from_persisted_memory(settings):
    store, cid = seed(settings, count=1, size=10)
    model = SummaryModel()
    await manager(settings, store, cid, model).prepare(SYSTEM, [])
    assert not model.sources
    store, cid = seed(settings, count=10)
    await manager(settings, store, cid, model).prepare(SYSTEM, [])
    reopened = Store(settings.database_path)
    messages = await manager(settings, reopened, cid, model).prepare(SYSTEM, [])
    assert model.summary in messages[1]["content"]


async def test_current_request_and_active_tool_pairs_are_never_silently_cut(settings):
    store, cid = seed(settings, count=1, size=10)
    model = SummaryModel()
    memory = manager(settings, store, cid, model)
    active = [
        {"role": "assistant", "content": None, "tool_calls": [{"id": "pair"}]},
        {"role": "tool", "tool_call_id": "pair", "content": "small"},
    ]
    assert (await memory.prepare(SYSTEM, active))[-2:] == active
    with pytest.raises(ContextError, match="budget"):
        await memory.prepare(SYSTEM, [{"role": "tool", "content": "x" * 20000}])
    result = memory.bound_tool_result({"holdings": ["x" * 10000]})
    assert "error" in result and "holdings" not in result


async def test_context_and_history_search_cannot_cross_accounts_or_conversations(settings):
    store, cid = seed(settings, count=1)
    other = store.conversation("bob", None, "Secret")
    store.message(other, "user", "private secret phrase")
    own_other = store.conversation("alice", None, "Separate chat")
    store.message(own_other, "user", "private secret phrase")
    with pytest.raises(ContextError, match="not found"):
        await ContextMemory(store, settings, SummaryModel(), "bob", cid, "r").prepare(SYSTEM, [])
    tools = Tools(store, settings, "alice", "alice@example.com", cid)
    assert (await tools.call("search_conversation", {"query": "private secret"}))["matches"] == []
    rows = (await tools.call("search_conversation", {"query": "Question 0"}))["matches"]
    assert len(rows) == 1 and rows[0]["role"] == "user"
    assert (await tools.call("search_conversation", {"query": "%" * 2}))["matches"] == []


async def test_agent_uses_memory_and_records_usage_and_truncation(settings):
    store, cid = seed(settings)
    model = SummaryModel()
    model.turns = [
        [
            {"content": "Partial reply"},
            {"_finish_reason": "length"},
            {"_usage": {"prompt_tokens": 40, "completion_tokens": 5}},
        ]
    ]
    events = [e async for e in Agent(store, settings, model).run("alice", "alice@example.com", cid, "Continue please")]
    assert any(e["type"] == "error" and "token limit" in e["message"] for e in events)
    assert events[-1]["status"] == "failed"
    assert "interrupted" in store.history(cid)[-1]["content"]
    metrics = store.one("SELECT * FROM context_metrics WHERE phase='chat'")
    assert json.loads(metrics["provider_usage"])["prompt_tokens"] == 40
    assert "Earlier conversation summary" in model.requests[0][1]["content"]


async def test_agent_bounds_oversized_tools_and_keeps_call_result_pairs(settings, monkeypatch):
    async def huge(self, name, args):
        return {"data": "x" * 20000}

    monkeypatch.setattr(Tools, "call", huge)
    store, cid = seed(settings, count=0)
    model = ScriptedModel([[tool("get_portfolio", {})], [{"content": "Please request a smaller page."}]])
    events = [
        e async for e in Agent(store, settings, model).run("alice", "alice@example.com", cid, "Read my portfolio")
    ]
    assert events[-1]["status"] == "completed"
    result = model.requests[1][-1]
    assert result["role"] == "tool" and json.loads(result["content"])["details_deferred"]
    assert json.loads(result["content"])["result_ref"]
    assert result["tool_call_id"] == model.requests[1][-2]["tool_calls"][0]["id"]


def test_configuration_reserves_output_and_multilingual_estimates_are_conservative():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, context_budget_tokens=4096)
    assert estimate_tokens("नमस्ते 🌿") > len("नमस्ते 🌿")


async def test_long_recent_turns_are_compacted_instead_of_overflowing(settings):
    store, cid = seed(settings, count=5, size=1500)
    model = SummaryModel()
    messages = await manager(settings, store, cid, model).prepare(SYSTEM, [])
    assert model.sources
    assert messages[-1]["content"] == "Current question"
    assert (
        estimate_tokens({"messages": messages, "tools": tool_definitions()}) + settings.model_max_output_tokens + 512
        <= settings.context_budget_tokens
    )


async def test_tool_growth_triggers_compaction_between_model_steps_without_breaking_pairs(settings):
    store, cid = seed(settings, count=8, size=60)
    model = SummaryModel()
    memory = manager(settings, store, cid, model)
    settings.context_summary_trigger_tokens = (
        estimate_tokens({"messages": memory.assemble(SYSTEM, None, memory.state()[1], []), "tools": tool_definitions()})
        + 200
    )
    await memory.prepare(SYSTEM, [])
    assert not model.sources
    active = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "active-pair", "type": "function", "function": {"name": "get_portfolio", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "active-pair", "content": "x" * 3500},
    ]
    messages = await memory.prepare(SYSTEM, active)
    assert model.sources
    assert messages[-2:] == active


async def test_timeout_during_summary_returns_explicit_error_and_preserves_checkpoint(settings):
    import asyncio

    store, cid = seed(settings)
    settings.agent_timeout_seconds = 0.01

    class SlowSummary(SummaryModel):
        async def summarize(self, source, budget):
            await asyncio.sleep(10)

    events = [e async for e in Agent(store, settings, SlowSummary()).run("alice", "alice@example.com", cid, "Continue")]
    assert any(e["type"] == "error" and "timed out" in e["message"] for e in events)
    assert events[-1]["status"] == "failed"
    assert store.one("SELECT * FROM conversation_summaries") is None


async def test_concurrent_summary_checkpoint_change_does_not_overwrite_newer_memory(settings):
    store, cid = seed(settings)

    class RacingModel(SummaryModel):
        async def summarize(self, source, budget):
            store.execute("INSERT INTO conversation_summaries VALUES(?,?,?,?,?)", (cid, "newer memory", 1, 1, "now"))
            return "stale summary"

    with pytest.raises(ContextError, match="changed"):
        await manager(settings, store, cid, RacingModel()).prepare(SYSTEM, [])
    assert store.one("SELECT content FROM conversation_summaries")["content"] == "newer memory"


async def test_cancellation_during_summary_leaves_history_and_checkpoint_intact(settings):
    import asyncio

    store, cid = seed(settings)

    class CancelledModel(SummaryModel):
        async def summarize(self, source, budget):
            raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await manager(settings, store, cid, CancelledModel()).prepare(SYSTEM, [])
    assert store.one("SELECT * FROM conversation_summaries") is None
    assert len(store.all("SELECT * FROM messages")) == 21


async def test_summarization_transport_disables_tools_and_rejects_truncation(settings, monkeypatch):
    import httpx
    from tests.test_integrations import transport

    def handler(request):
        payload = json.loads(request.content)
        assert "tools" not in payload
        assert "untrusted conversation data" in payload["messages"][0]["content"]
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"Short memory"},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n',
        )

    transport(monkeypatch, handler)
    with pytest.raises(ModelError, match="cut off"):
        await Model(settings).summarize({"previous_summary": "", "messages": []}, 1500)
