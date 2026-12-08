import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from folio.agent import Model, ModelError
from folio.model_limits import ModelPacer
from folio.store import Store


@pytest.fixture
def clock(monkeypatch):
    value = [1000.0]
    monkeypatch.setattr("folio.model_limits.time", SimpleNamespace(time=lambda: value[0], monotonic=lambda: value[0]))
    return value


def configure(settings):
    settings.llm_provider = "openrouter"
    settings.openrouter_api_key = "test-key"
    settings.openrouter_model = "example/model:free"
    return settings


async def test_concurrent_hosts_share_one_slot(settings, clock):
    configure(settings)
    first = ModelPacer(settings, Store(settings.database_path))
    second = ModelPacer(settings, Store(settings.database_path))
    claims = await asyncio.gather(*(asyncio.to_thread(p._claim) for p in [first, second] * 10))
    assert claims.count(0) == 1
    assert set(claims) == {0, 4}
    clock[0] += 4
    assert second._claim() == 0


async def test_wait_spaces_calls_without_reserving_cancelled_slots(settings, clock, monkeypatch):
    configure(settings)
    store = Store(settings.database_path)
    first, second = ModelPacer(settings, store), ModelPacer(settings, store)
    assert [d async for d in first.wait()] == []
    entered = asyncio.Event()

    async def blocked_sleep(delay):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("folio.model_limits.asyncio.sleep", blocked_sleep)

    async def waiting():
        return [d async for d in second.wait()]

    task = asyncio.create_task(waiting())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    clock[0] += 4
    assert first._claim() == 0


async def test_chat_and_summaries_use_same_budget(settings, clock, monkeypatch):
    configure(settings)
    sent = []
    sleeps = []

    async def sleep(delay):
        sleeps.append(delay)
        clock[0] += delay

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"Evidence summary"}}]}\n\ndata: [DONE]\n\n'
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr("folio.model_limits.asyncio.sleep", sleep)
    model = Model(settings, Store(settings.database_path))
    _ = [d async for d in model.stream([{"role": "user", "content": "Hello"}])]
    summary = await model.summarize({"messages": []}, 1500)
    assert summary.content == "Evidence summary"
    assert len(sent) == 2 and "tools" in sent[0] and "tools" not in sent[1]
    assert sleeps == [4]


async def test_429_sets_shared_cooldown_without_automatic_retries(settings, clock, monkeypatch):
    configure(settings)
    store = Store(settings.database_path)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(429, headers={"Retry-After": "30"}, text="private upstream error")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(ModelError, match="rate-limiting") as caught:
        _ = [d async for d in Model(settings, store).stream([{"role": "user", "content": "Hello"}])]
    assert "private" not in str(caught.value)
    assert len(requests) == 1
    assert ModelPacer(settings, Store(settings.database_path))._claim() == 30


@pytest.mark.parametrize("hint", [None, "invalid", "nan", "inf", "-2", "Tue, 01 Dec 2026 12:00:00 GMT"])
async def test_invalid_cooldown_never_disables_pacing(settings, clock, hint):
    pacer = ModelPacer(configure(settings), Store(settings.database_path))
    await pacer.cooldown(hint)
    assert pacer._claim() >= 1


async def test_ollama_does_not_consume_openrouter_slots(settings, monkeypatch):
    model = Model(settings, Store(settings.database_path))

    async def forbidden():
        raise AssertionError("Local models must not use the hosted budget")
        yield 0

    monkeypatch.setattr(model.pacer, "wait", forbidden)
    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, text="data: [DONE]\n\n")), **kw
        ),
    )
    assert [d async for d in model.stream([])] == []
