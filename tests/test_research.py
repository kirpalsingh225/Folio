import asyncio
import json

import httpx
import pytest

from folio.research import Research, ResearchError, finalize_citations, public_addresses, public_url
from tests.conftest import ScriptedModel, events, tool
from tests.test_integrations import transport


async def test_parallel_search_deduplicates_and_keeps_partial_success(settings, monkeypatch):
    settings.search_provider = "ddgs"
    running, maximum = 0, 0

    async def query(self, text, topic, recency):
        nonlocal running, maximum
        running += 1
        maximum = max(maximum, running)
        await asyncio.sleep(0.02)
        running -= 1
        if text == "failed":
            raise TimeoutError()
        return [{"title": text, "href": "https://example.com/report?utm_source=test#top", "body": "Evidence"}]

    monkeypatch.setattr(Research, "_query", query)
    research = Research(settings)
    result = await research.search(["first", "second", "failed"])
    assert maximum == 3
    assert result["status"] == "ok" and len(result["sources"]) == 1
    assert result["sources"][0]["url"] == "https://example.com/report"
    assert result["sources"][0]["evidence"] == "search_snippet"
    assert len(result["failures"]) == 1
    assert result["untrusted_external_content"]


async def test_no_results_and_disabled_search_do_not_invent_sources(settings, monkeypatch):
    research = Research(settings)
    assert (await research.search(["anything"]))["status"] == "unavailable"
    settings.search_provider = "ddgs"

    async def unavailable(*args):
        raise RuntimeError("upstream failure")

    monkeypatch.setattr(research, "_query", unavailable)
    result = await research.search(["anything"])
    assert result["status"] == "unavailable" and result["sources"] == []
    assert research.sources == {}


async def test_searxng_adapter_requests_json_and_caches_queries(settings, monkeypatch):
    settings.search_provider = "searxng"
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.params["format"] == "json"
        assert request.url.params["categories"] == "news"
        return httpx.Response(200, json={"results": [{"title": "Report", "url": "https://example.com/article"}]})

    transport(monkeypatch, handler)
    research = Research(settings)
    first = await research.search(["company news"], "news", "w")
    second = await research.search(["company news"], "news", "w")
    assert first["sources"] == second["sources"] and len(calls) == 1


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://10.0.0.1/",
        "http://169.254.169.254/",
        "http://224.0.0.1/",
        "https://example.com:8000/",
        "https://user:password@example.com/",
        "javascript:alert(1)",
    ],
)
def test_private_and_non_web_urls_rejected(url):
    with pytest.raises(ResearchError):
        public_url(url)


async def test_dns_rebinding_mixed_private_addresses_is_rejected(monkeypatch):
    async def resolve(*args, **kwargs):
        return [(2, 1, 6, "", ("93.184.216.34", 0)), (2, 1, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    with pytest.raises(ResearchError):
        await public_addresses("example.com")


async def test_fetch_pins_public_ip_and_preserves_tls_hostname(settings, monkeypatch):
    async def addresses(host):
        return ["93.184.216.34"]

    monkeypatch.setattr("folio.research.public_addresses", addresses)

    def handler(request):
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == "example.com"
        assert request.extensions["sni_hostname"] == "example.com"
        return httpx.Response(200, text="Readable content", headers={"content-type": "text/plain"})

    transport(monkeypatch, handler)
    body, final, kind = await Research(settings)._download("https://example.com/article")
    assert body == "Readable content" and final == "https://example.com/article"


@pytest.mark.parametrize("location", ["http://127.0.0.1/private", "http://169.254.169.254/latest/meta-data/"])
async def test_redirects_cannot_access_private_targets(settings, monkeypatch, location):
    async def addresses(host):
        return ["93.184.216.34"]

    monkeypatch.setattr("folio.research.public_addresses", addresses)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(302, headers={"location": location})

    transport(monkeypatch, handler)
    with pytest.raises(ResearchError):
        await Research(settings)._download("https://example.com/article")
    assert len(calls) == 1


async def test_page_size_and_content_type_are_bounded(settings, monkeypatch):
    async def addresses(host):
        return ["93.184.216.34"]

    monkeypatch.setattr("folio.research.public_addresses", addresses)
    transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            content=b"PDF" if request.url.path.endswith("report") else b"x" * 11000,
            headers={"content-type": "application/pdf" if request.url.path.endswith("report") else "text/plain"},
        ),
    )
    settings.research_max_download_bytes = 10000
    with pytest.raises(ResearchError, match="size"):
        await Research(settings)._download("https://example.com/article")
    with pytest.raises(ResearchError, match="supported"):
        await Research(settings)._download("https://example.com/report")


async def test_pages_read_in_parallel_and_robot_denials_remain_snippets(settings, monkeypatch):
    research = Research(settings)
    for i in range(3):
        research.register({"title": f"Source {i}", "url": f"https://example.com/{i}"})
    active, peak = 0, 0

    async def download(url, same_origin=False):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        if url.endswith("robots.txt"):
            return "User-agent: *\nAllow: /", url, "text/plain"
        return "Public article evidence. " * 100, url, "text/plain"

    monkeypatch.setattr(research, "_download", download)
    result = await research.read(["1", "2", "3"])
    assert peak == 3 and all(p["text"] for p in result["pages"])
    assert all(s["evidence"] == "page_excerpt" for s in research.public_sources())
    assert len(json.dumps(result).encode()) < settings.context_tool_result_tokens
    unknown = await research.read(["99"])
    assert "Unknown source" in unknown["pages"][0]["error"]
    denied = Research(settings)
    denied.register({"url": "https://example.com/blocked", "title": "Blocked"})

    async def disallow(url, same_origin=False):
        assert url.endswith("robots.txt")
        return "User-agent: *\nDisallow: /", url, "text/plain"

    monkeypatch.setattr(denied, "_download", disallow)
    assert "disallows" in (await denied.read(["1"]))["pages"][0]["error"]
    assert denied.public_sources()[0]["evidence"] == "search_snippet"


def test_citations_resolve_only_registered_sources_and_ignore_code_examples():
    sources = [{"id": "1", "url": "https://example.com/report", "title": "Report"}]
    answer = finalize_citations("A claim [1]. Unknown [99]. [Fake](https://evil.example/x). Code `[1]`.", sources)
    assert "[1](https://example.com/report)" in answer
    assert "[source unavailable]" in answer and "evil.example" not in answer
    assert "`[1]`" in answer
    clarification = "Which company did you mean?"
    assert finalize_citations(clarification, sources) == clarification
    assert "https://fake.example/" not in finalize_citations("[1](https://fake.example/)", [], strict=True)


def test_agent_citations_stream_and_persist_with_history(client, app, account, monkeypatch):
    app.state.settings.search_provider = "ddgs"

    async def query(self, q, topic, recency):
        return [
            {
                "title": "Official report",
                "url": "https://example.com/report",
                "body": "Revenue rose in the published report.",
            }
        ]

    monkeypatch.setattr(Research, "_query", query)
    app.state.agent.model = ScriptedModel(
        [
            [tool("search_web", {"queries": ["company report"]})],
            [{"content": "The report describes revenue growth [1]. Fake [99]."}],
        ]
    )
    response = client.post("/api/chat", json={"message": "Research the report"})
    items = events(response)
    final = next(e for e in items if e["type"] == "answer_final")
    assert "[1](https://example.com/report)" in final["text"]
    assert "[source unavailable]" in final["text"]
    assert next(e for e in items if e["type"] == "sources")["sources"][0]["evidence"] == "search_snippet"
    cid = items[0]["conversation_id"]
    history = client.get(f"/api/conversations/{cid}").json()
    assert history[-1]["sources"][0]["url"] == "https://example.com/report"
    assert history[-1]["content"] == final["text"]
