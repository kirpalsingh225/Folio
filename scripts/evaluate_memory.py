"""Opt-in live-model memory smoke test using fictional conversation data only."""

import asyncio
import json
import tempfile
from pathlib import Path

from folio.agent import Agent
from folio.settings import get_settings
from folio.store import Store


async def main():
    with tempfile.TemporaryDirectory(prefix="folio-memory-eval-") as directory:
        settings = get_settings().model_copy(update={"database_path": str(Path(directory) / "test.db")})
        store = Store(settings.database_path)
        cid = store.conversation("synthetic-user", None, "Fictional memory evaluation")
        for i in range(9):
            store.message(
                cid,
                "user",
                (
                    "I prefer short explanations. My pending question is to compare sector allocation. "
                    if i == 0
                    else f"Fictional follow-up {i}. "
                )
                + "This is fictional conversation data used to test memory. " * 7,
            )
            store.message(
                cid,
                "assistant",
                "We discussed illustrative diversification and kept the sector comparison pending. "
                + "No real portfolio data or actions are involved. " * 5,
            )
        output, errors = [], []
        async for event in Agent(store, settings).run(
            "synthetic-user",
            "synthetic@example.invalid",
            cid,
            "What explanation style do I prefer, and which question is pending? Be brief.",
        ):
            if event["type"] == "delta":
                output.append(event["text"])
            if event["type"] == "error":
                errors.append(event["message"])
        answer = "".join(output)
        summary = store.one(
            "SELECT revision,through_id,content FROM conversation_summaries WHERE conversation_id=?", (cid,)
        )
        metrics = store.all("SELECT phase,estimated_input,provider_usage FROM context_metrics")
        passed = bool(
            summary
            and not errors
            and "sector" in answer.lower()
            and any(word in answer.lower() for word in ("short", "brief", "concise"))
        )
        result = {"passed": passed, "summary": summary, "answer": answer, "errors": errors, "metrics": metrics}
        target = Path("eval-results/memory.json")
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            json.dumps(
                {
                    "passed": passed,
                    "summary_saved": bool(summary),
                    "calls_recorded": len(metrics),
                    "errors": errors,
                    "result": str(target),
                },
                ensure_ascii=True,
            )
        )
        return passed


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(main()) else 1)
