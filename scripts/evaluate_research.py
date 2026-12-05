"""Opt-in real search/page-read smoke test. No model calls or personal data."""

import asyncio
import json
from pathlib import Path

from folio.research import Research, finalize_citations
from folio.settings import get_settings


async def main():
    research = Research(get_settings())
    result = await research.search(
        ["Python asyncio official documentation", "Infosys official newsroom press releases"]
    )
    identifiers = [source["id"] for source in result.get("sources", [])[:3]]
    pages = await research.read(identifiers) if identifiers else {"pages": []}
    sources = research.public_sources()
    passed = bool(sources and any(page.get("text") for page in pages["pages"]))
    target = Path("eval-results/research.json")
    target.parent.mkdir(exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "passed": passed,
                "search": result,
                "pages": pages,
                "sources": sources,
                "citation_resolution": finalize_citations("Citation-link smoke test [1].", sources),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "passed": passed,
                "sources": len(sources),
                "pages_read": sum(bool(page.get("text")) for page in pages["pages"]),
                "result": str(target),
            }
        )
    )
    return passed


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(main()) else 1)
