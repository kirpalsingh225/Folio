import pytest
from fastapi.testclient import TestClient

from folio.api import create_app
from folio.settings import Settings


class ScriptedModel:
    """Test double only. Production never substitutes this for a real model."""

    def __init__(self, turns=None):
        self.turns = list(turns or [[{"content": "Hello. What would you like to explore?"}]])
        self.requests = []

    async def stream(self, messages):
        import copy

        self.requests.append(copy.deepcopy(messages))
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        for chunk in turn:
            yield chunk


def tool(name, arguments, identifier="call-1"):
    import json

    return {
        "tool_calls": [{"index": 0, "id": identifier, "function": {"name": name, "arguments": json.dumps(arguments)}}]
    }


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None, database_path=str(tmp_path / "test.db"), llm_provider="ollama", search_provider="disabled"
    )


@pytest.fixture
def app(settings):
    return create_app(settings, ScriptedModel())


@pytest.fixture
def client(app):
    with TestClient(app, headers={"X-Folio": "1"}) as client:
        yield client


@pytest.fixture
def account(client):
    response = client.post("/api/auth/register", json={"email": "alice@example.com", "password": "test-password-123"})
    assert response.status_code == 200
    return response.json()


def events(response):
    import json

    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
