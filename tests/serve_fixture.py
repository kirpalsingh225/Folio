"""Isolated deterministic server for UI tests only. Never used by app.py."""

import os
import asyncio
import json

from fastapi import HTTPException, Request

from folio.api import create_app
from folio.settings import Settings


class FixtureModel:
    async def stream(self, messages):
        if messages[-1]["role"] == "tool":
            if json.loads(messages[-1]["content"]).get("untrusted_external_content"):
                yield {"content": "The published report describes revenue growth [1]."}
            else:
                yield {"content": "I checked your snapshot. Here is a sourced, calculated view of your holdings."}
        else:
            yield {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "test-call",
                        "function": {
                            "name": "search_web"
                            if messages[-1]["content"] == "Research citation fixture"
                            else "get_portfolio",
                            "arguments": json.dumps({"queries": ["official report"]})
                            if messages[-1]["content"] == "Research citation fixture"
                            else "{}",
                        },
                    }
                ]
            }


app = create_app(
    Settings(
        _env_file=None,
        database_path=os.environ["TEST_DATABASE"],
        app_base_url=os.environ["TEST_BASE_URL"],
        search_provider="searxng",
        searxng_base_url=os.environ["TEST_BASE_URL"],
    ),
    FixtureModel(),
)


@app.get("/search")
async def search_fixture():
    return {
        "results": [
            {"title": "Official report", "url": "https://example.com/report", "content": "Revenue growth was reported."}
        ]
    }


@app.post("/__test_shutdown")
async def stop_fixture(request: Request):
    if request.headers.get("authorization") != "Bearer " + os.environ["TEST_STOP_TOKEN"]:
        raise HTTPException(403)
    asyncio.get_running_loop().call_later(0.1, os._exit, 0)
    return {"status": "stopping"}
