from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from folio.research import Research, finalize_citations, publication_day
from folio.store import Store
from folio.tools import Tools


async def test_company_and_date_filters_exclude_stale_unrelated_and_unknown_news(settings, monkeypatch):
    settings.search_provider = "ddgs"
    research = Research(settings)

    async def query(*args):
        return [
            {"title": "Infosys results", "url": "https://example.com/good", "date": "2026-12-04T09:00:00Z"},
            {"title": "Infosys old results", "url": "https://example.com/old", "date": "2026-10-08T09:00:00Z"},
            {"title": "Infosys update without date", "url": "https://example.com/undated"},
            {"title": "Restaurant shooting", "url": "https://example.com/unrelated", "date": "2026-12-04T09:00:00Z"},
        ]

    monkeypatch.setattr(research, "_query", query)
    result = await research.search(["Infosys news"], "news", "d", ["Infosys", "INFY"], "2026-12-04", "2026-12-04")
    assert [s["url"] for s in result["sources"]] == ["https://example.com/good"]
    assert result["excluded_results"] == {"off_topic": 1, "outside_dates": 1, "undated": 1, "source_capacity": 0}
    assert len(research.public_sources()) == 1
    assert result["sources"][0]["id"] == "1"


async def test_empty_filtered_results_do_not_fall_back_to_stale_sources(settings, monkeypatch):
    settings.search_provider = "ddgs"
    research = Research(settings)

    async def query(*args):
        return [{"title": "TCS results", "url": "https://example.com/stale", "date": "2025-01-01"}]

    monkeypatch.setattr(research, "_query", query)
    result = await research.search(["TCS news"], "news", "d", ["TCS"], "2026-12-04", "2026-12-04")
    assert result["status"] == "unavailable" and result["sources"] == []
    assert research.public_sources() == []
    assert "does not prove" in result["notice"]


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-12-04", date(2026, 12, 4)),
        ("2026-12-03T20:00:00Z", date(2026, 12, 4)),
        ("2026-12-04T23:59:00-05:00", date(2026, 12, 5)),
        ("2026-12-04T10:00:00", None),
        ("2 hours ago", None),
        ("2026-99-99", None),
        (None, None),
    ],
)
def test_publication_dates_are_explicit_and_use_india_time(value, expected):
    assert publication_day(value) == expected


async def test_existing_search_tool_dispatches_subjects_and_iso_date_window(settings, monkeypatch):
    settings.search_provider = "ddgs"
    tools = Tools(Store(settings.database_path), settings, "alice", "alice@example.com")
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()

    async def query(*args):
        return [{"title": "Tata Consultancy Services report", "url": "https://example.com/report", "date": today}]

    monkeypatch.setattr(tools.research, "_query", query)
    result = await tools.call(
        "search_web",
        {
            "queries": ["TCS results"],
            "topic": "news",
            "subjects": ["TCS", "Tata Consultancy Services"],
            "start_date": today,
            "end_date": today,
        },
    )
    assert len(result["sources"]) == 1
    with pytest.raises(ValidationError):
        await tools.call(
            "search_web", {"queries": ["TCS results"], "start_date": "2026-12-05", "end_date": "2026-12-04"}
        )
    with pytest.raises(ValidationError):
        await tools.call("search_web", {"queries": ["TCS results"], "subjects": ["   "]})


def test_clarification_keeps_natural_answer_while_invalid_citations_are_still_blocked():
    sources = [{"id": "1", "url": "https://example.com/report"}]
    question = "Did you mean stock market news, or a particular company?"
    assert finalize_citations(question, sources, strict=True) == question
    assert "source unavailable" in finalize_citations("Claim [99]", sources, strict=True)
