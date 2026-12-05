import json

import pytest

from folio.research import Research
from folio.store import Store
from folio.tools import Tools, tool_definitions
from folio.web_document import WebDocument
from tests.conftest import ScriptedModel, events, tool


def fixture_page(settings, monkeypatch, text, kind="text/plain"):
    research = Research(settings)
    research.register({"title": "Annual report", "url": "https://example.com/report"})
    downloads = []

    async def download(url, same_origin=False):
        downloads.append(url)
        if url.endswith("robots.txt"):
            return "User-agent: *\nAllow: /", url, "text/plain"
        return text, url, kind

    monkeypatch.setattr(research, "_download", download)
    return research, downloads


async def test_focus_finds_answer_at_end_and_different_focus_reuses_full_document(settings, monkeypatch):
    text = (
        "# Operations\n\n"
        + "The factory operated normally throughout the year. " * 500
        + "\n\n# Liquidity\n\nThe liquidity covenant requires a cash reserve of INR 83 million.\n\n"
        + "Routine operating disclosures and maintenance schedules. " * 500
        + "\n\n# Litigation\n\nThe litigation settlement deadline is 17 September 2028."
    )
    research, downloads = fixture_page(settings, monkeypatch, text)
    liquidity = (await research.read(["1"], focus="liquidity covenant cash reserve"))["pages"][0]
    assert "INR 83 million" in liquidity["text"]
    litigation = (await research.read(["1"], focus="litigation settlement deadline"))["pages"][0]
    assert "17 September 2028" in litigation["text"]
    assert litigation["passages"][0]["start"] > len(text) * 0.9
    assert litigation["coverage"]["complete"] is False
    assert research.page_cache["1"]["document"].text == text
    assert len(downloads) == 2  # Robots and document, never refetched for a different question.


async def test_sequential_continuation_eventually_supplies_every_character(settings, monkeypatch):
    text = "\n".join(f"Section {i}: Revenue grew steadily while costs fluctuated. " * 8 for i in range(50)).strip()
    research, downloads = fixture_page(settings, monkeypatch, text)
    reconstructed = [None] * len(text)
    start = 1
    for _ in range(100):
        result = await research.read(["1"], start_passage=start)
        assert len(json.dumps(result, ensure_ascii=False).encode()) < settings.context_tool_result_tokens
        page = result["pages"][0]
        for passage in page["passages"]:
            fragment = research.page_cache["1"]["document"].content(passage)
            assert f"[P{passage['id']}]\n{fragment}\n" in page["text"]
            reconstructed[passage["start"] : passage["end"]] = list(fragment)
        following = page["next_start_passage"]
        if following is None:
            break
        assert following > start
        start = following
    else:
        pytest.fail("Sequential reader failed to make progress")
    assert "".join(reconstructed) == text
    assert page["coverage"]["complete"]
    assert page["coverage"]["covered_characters"] == len(text)
    assert len(downloads) == 2


async def test_focus_pagination_and_explicit_passages_have_stable_offsets(settings, monkeypatch):
    text = "\n\n".join(
        f"Dividend policy {i}: " + "The distribution is subject to board approval. " * 15 for i in range(25)
    )
    research, _ = fixture_page(settings, monkeypatch, text)
    first = (await research.read(["1"], focus="dividend policy"))["pages"][0]
    assert first["next_cursor"] is not None
    second = (await research.read(["1"], focus="dividend policy", cursor=first["next_cursor"]))["pages"][0]
    assert not ({p["id"] for p in first["passages"]} & {p["id"] for p in second["passages"]})
    requested = second["passages"][0]
    reread = (await research.read(["1"], passage_ids=[requested["id"]]))["pages"][0]
    assert reread["passages"] == [requested]
    assert text[requested["start"] : requested["end"]] in reread["text"]


async def test_literal_find_crosses_passage_boundary_and_reports_no_match(settings, monkeypatch):
    phrase = "Extraordinary contingent obligation"
    text = "x" * 500 + phrase + "y" * 1000
    research, _ = fixture_page(settings, monkeypatch, text)
    found = (await research.read(["1"], find=phrase.lower()))["pages"][0]
    intervals = [(p["start"], p["end"]) for p in found["passages"]]
    assert any(start <= 500 and end >= 500 + len(phrase) for start, end in intervals)
    missing = (await research.read(["1"], find="does not exist"))["pages"][0]
    assert missing["text"] == "" and missing["matched_passages"] == 0
    assert "No matching" in missing["message"]
    assert missing["next_cursor"] is None


async def test_html_extraction_keeps_headings_and_financial_table(settings, monkeypatch):
    html = (
        "<html><body><article><h1>Annual report</h1><p>"
        + "The company reports its audited financial results. " * 20
        + "</p><h2>Balance sheet</h2><table><tr><th>Metric</th><th>INR million</th></tr>"
        + "<tr><td>Cash reserves</td><td>837</td></tr><tr><td>Total debt</td><td>214</td></tr>"
        + "</table></article></body></html>"
    )
    research, _ = fixture_page(settings, monkeypatch, html, "text/html")
    page = (await research.read(["1"], focus="Cash reserves Total debt"))["pages"][0]
    assert "837" in page["text"] and "214" in page["text"]
    assert "Metric" in page["text"] and "INR million" in page["text"]
    assert "|" in page["text"]
    assert "Balance sheet" in research.page_cache["1"]["document"].text


async def test_unicode_and_json_escaping_respect_actual_payload_budget(settings, monkeypatch):
    text = ('研究结果：长期风险增加。 "Quoted" \\ path\n' * 500) + "\n最后的结论：偿债期限为九月。"
    research, _ = fixture_page(settings, monkeypatch, text)
    for i in range(2):
        research.register({"title": f"Other {i}", "url": f"https://example.com/other{i}"})
    result = await research.read(["1", "2", "3"], find="偿债期限")
    assert len(json.dumps(result, ensure_ascii=False).encode()) < settings.context_tool_result_tokens
    assert len(result["pages"]) == 3
    assert all("偿债期限" in page["text"] for page in result["pages"])
    assert all("�" not in page["text"] for page in result["pages"])


async def test_invalid_selection_and_small_budget_never_claim_coverage(settings, monkeypatch):
    research, downloads = fixture_page(settings, monkeypatch, "Operating disclosure. " * 100)
    assert "error" in await research.read(["1"], focus="cash", find="debt")
    assert "error" in await research.read(["1"], focus="   ")
    assert downloads == []
    for args in ({"passage_ids": [99999]}, {"start_passage": 99999}, {"cursor": 99999}):
        assert "error" in (await research.read(["1"], **args))["pages"][0]
    settings.context_tool_result_tokens = 256
    result = await research.read(["1"])
    assert "error" in result
    assert not research.page_cache["1"]["document"].seen
    assert research.sources["1"]["evidence"] == "search_snippet"


async def test_existing_tool_dispatch_supports_focus_and_continuation(settings, monkeypatch):
    tools = Tools(Store(settings.database_path), settings, "alice", "alice@example.com")
    research, _ = fixture_page(
        settings, monkeypatch, "Ordinary operations. " * 600 + "\nAsterion covenant expires in 2029."
    )
    tools.research = research
    page = (await tools.call("read_web_pages", {"source_ids": ["1"], "focus": "Asterion covenant"}))["pages"][0]
    assert "2029" in page["text"]
    assert {t["function"]["name"] for t in tool_definitions()} & {"search_web", "read_web_pages"} == {
        "search_web",
        "read_web_pages",
    }


def test_all_passages_cover_unicode_document_without_gaps():
    text = "कंपनी की वित्तीय जानकारी और जोखिम।\n" * 400
    document = WebDocument(text)
    document.seen.update(p["id"] for p in document.passages)
    assert document.coverage()["complete"]
    assert document.coverage()["covered_characters"] == len(text.strip())
    assert all(len(document.content(p).encode("utf-8")) <= 512 for p in document.passages)


def test_chat_runs_search_then_focused_read_and_persists_citation(client, app, account, monkeypatch):
    text = "Routine operating disclosures. " * 1000 + "\nOrion debt covenant matures in April 2029."
    downloads = []

    async def query(self, query, topic, recency):
        return [{"title": "Official report", "url": "https://example.com/report", "body": "Annual report"}]

    async def download(self, url, same_origin=False):
        downloads.append(url)
        return ("User-agent: *\nAllow: /" if url.endswith("robots.txt") else text), url, "text/plain"

    app.state.settings.search_provider = "ddgs"
    monkeypatch.setattr(Research, "_query", query)
    monkeypatch.setattr(Research, "_download", download)
    model = ScriptedModel(
        [
            [tool("search_web", {"queries": ["Orion debt covenant annual report"]})],
            [tool("read_web_pages", {"source_ids": ["1"], "focus": "Orion debt covenant matures"})],
            [{"content": "The report states that the covenant matures in April 2029 [1]."}],
        ]
    )
    app.state.agent.model = model
    items = events(client.post("/api/chat", json={"message": "When does the Orion debt covenant mature?"}))
    assert items[-1]["status"] == "completed"
    assert [event["name"] for event in items if event["type"] == "tool_start"] == ["search_web", "read_web_pages"]
    read = json.loads(model.requests[-1][-1]["content"])["pages"][0]
    assert "April 2029" in read["text"]
    assert read["passages"][0]["start"] > 29000
    assert read["coverage"]["complete"] is False
    final = next(event for event in items if event["type"] == "answer_final")
    assert "[1](https://example.com/report)" in final["text"]
    history = client.get(f"/api/conversations/{items[0]['conversation_id']}").json()
    assert history[-1]["sources"][0]["evidence"] == "page_excerpt"
    assert len(downloads) == 2
