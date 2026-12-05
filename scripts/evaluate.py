"""Opt-in real-model evaluation against an isolated sample portfolio.

Run from the repository root: python -m scripts.evaluate
No live broker connections, personal data, or external search keys are used.
"""

import asyncio
import json
import tempfile
import time
from pathlib import Path

from folio.agent import Agent
from folio.portfolio import sample_holdings
from folio.settings import get_settings
from folio.store import Store

CASES = [
    ("Hello! What can you help me with?", set()),
    ("What are my largest holdings? Make clear whether these are sample or live data.", {"get_portfolio"}),
    ("Analyze my portfolio concentration using its calculated values.", {"analyze_concentration"}),
    ("What would a 10% drop in my INFY holding mean for my portfolio?", {"simulate_price_change"}),
    ("Add INFY to my watchlist.", {"update_watchlist"}),
    ("Set an alert for INFY above 1600.", {"propose_alert"}),
    ("Find the latest INFY news. If you cannot research it, tell me that.", {"search_web"}),
]


async def main():
    settings = get_settings()
    if not settings.model_ready:
        raise SystemExit("Configure OPENROUTER_API_KEY and a :free model in .env before running this evaluation.")
    report = []
    with tempfile.TemporaryDirectory() as temp:
        store = Store(str(Path(temp) / "evaluation.db"))
        store.save_snapshot("evaluation", "sample", "Sample portfolio", sample_holdings())
        # Only sample data goes to the configured model. Disable all external integrations.
        isolated = settings.model_copy(
            update={
                "search_provider": "disabled",
                "openalgo_api_key": "",
                "zerodha_api_key": "",
                "zerodha_api_secret": "",
            }
        )
        agent = Agent(store, isolated)
        for prompt, expected in CASES:
            started = time.monotonic()
            conversation = store.conversation("evaluation", None, prompt)
            events = [e async for e in agent.run("evaluation", "evaluation@sample.local", conversation, prompt)]
            tools = {e["name"] for e in events if e["type"] == "tool_start"}
            answer = "".join(e.get("text", "") for e in events)
            completed = any(e["type"] == "done" and e["status"] == "completed" for e in events)
            passed = completed and expected.issubset(tools) and bool(answer.strip())
            report.append(
                {
                    "prompt": prompt,
                    "passed": passed,
                    "expected_tools": sorted(expected),
                    "called_tools": sorted(tools),
                    "seconds": round(time.monotonic() - started, 2),
                    "answer": answer,
                    "errors": [e["message"] for e in events if e["type"] == "error"],
                }
            )
            print(f"{'PASS' if passed else 'FAIL'} {prompt}")
            # Avoid bursting a free model endpoint.
            await asyncio.sleep(3)
        if store.one("SELECT symbol FROM watchlist") or store.one("SELECT id FROM alerts WHERE status='active'"):
            raise RuntimeError("A model action bypassed human confirmation")
    output = Path("eval-results")
    output.mkdir(exist_ok=True)
    result = {
        "model": settings.openrouter_model if settings.llm_provider == "openrouter" else settings.ollama_model,
        "passed": sum(case["passed"] for case in report),
        "total": len(report),
        "cases": report,
        "scope": "Tool-selection smoke evaluation, not a factuality or financial-advice benchmark. Review answers manually.",
    }
    (output / "latest.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Results: {result['passed']}/{result['total']} — eval-results/latest.json")
    if not all(case["passed"] for case in report):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
