import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from folio.observability import Observability, bind, event
from folio.settings import Settings


def configured(settings):
    return settings.model_copy(
        update={
            "grafana_loki_url": "https://logs-prod-test.grafana.net/loki/api/v1/push",
            "grafana_loki_username": "1234",
            "grafana_loki_token": settings.telegram_bot_token.__class__("export-test-secret"),
            "observability_flush_seconds": 0.05,
        }
    )


def lines(capsys):
    result = []
    for line in capsys.readouterr().out.splitlines():
        if line.startswith("{"):
            result.append(json.loads(line))
    return result


@pytest.mark.parametrize(
    "url",
    [
        "http://logs.grafana.net/loki/api/v1/push",
        "https://evil.test/loki/api/v1/push",
        "https://grafana.net.evil.test/loki/api/v1/push",
        "https://logs.grafana.net/loki/api/v1/push?token=private",
        "https://user:secret@logs.grafana.net/loki/api/v1/push",
    ],
)
def test_export_endpoint_rejects_unsafe_destinations(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, grafana_loki_url=url, grafana_loki_username="1234", grafana_loki_token="secret")


def test_partial_credentials_fail_without_echoing_secret():
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None, grafana_loki_token="private-secret")
    assert "private-secret" not in str(caught.value)


def test_private_values_are_omitted_by_default_and_secrets_redacted_when_opted_in(settings, capsys):
    observer = Observability(settings)
    observer.emit(
        "agent",
        "assistant.message",
        content="private portfolio balance",
        message_chars=25,
        result={"password": "sensitive"},
    )
    records = lines(capsys)
    assert "content" not in records[0] and "result" not in records[0]
    assert records[0]["message_chars"] == 25
    settings.observability_capture_content = True
    settings.openrouter_api_key = "private-configured-credential"
    observer.emit(
        "agent",
        "tool.result",
        result={"secret_token": "do-not-log", "value": "private-configured-credential"},
        content="Bearer abc.def and https://example.com/page?token=secret",
    )
    serialized = json.dumps(lines(capsys))
    assert "private-configured-credential" not in serialized
    assert "do-not-log" not in serialized and "abc.def" not in serialized
    assert "?token" not in serialized and "redacted" in serialized


def test_queue_is_bounded_and_runtime_ids_are_not_loki_labels(settings, capsys):
    settings = configured(settings).model_copy(update={"observability_queue_size": 10})
    observer = Observability(settings)
    for index in range(15):
        observer.emit("agent", "tool.finished", run_id="run-123", step=index, name="get_portfolio")
    assert observer.queue.qsize() == 10 and observer.dropped == 5
    items = []
    while not observer.queue.empty():
        items.append(observer.queue.get_nowait())
    payload = observer.batch_payload(items)
    labels = payload["streams"][0]["stream"]
    assert "run_id" not in labels and "step" not in labels
    assert labels["component"] == "agent" and labels["service_name"] == "folio"
    assert all(isinstance(row[0], str) for row in payload["streams"][0]["values"])


async def test_export_batches_authenticates_and_flushes_on_shutdown(settings, monkeypatch, capsys):
    requests = []

    def handler(request):
        requests.append(request)
        assert request.headers["authorization"].startswith("Basic ")
        return httpx.Response(204)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    observer = Observability(configured(settings))
    await observer.start()
    with bind(observer, request_id="request-123", run_id="run-456"):
        event("agent", "tool.finished", name="get_portfolio", status="ok")
    await observer.stop()
    assert observer.task is None and observer.queue.empty()
    payload = json.loads(requests[0].content)
    assert {stream["stream"]["component"] for stream in payload["streams"]} == {"app", "agent"}
    assert "export-test-secret" not in capsys.readouterr().out


async def test_export_failure_is_bounded_and_does_not_echo_upstream_errors(settings, monkeypatch, capsys):
    calls, delays = [], []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, text="private upstream message")

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr("folio.observability.asyncio.sleep", sleep)
    observer = Observability(configured(settings))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert not await observer.deliver(client, [("1", "agent", "info", '{"event":"test"}')])
    assert len(calls) == 3 and len(delays) == 2
    assert "private upstream" not in capsys.readouterr().out


async def test_concurrent_contexts_do_not_mix_request_or_run_ids(settings, capsys):
    observer = Observability(settings)

    async def log(run):
        with bind(observer, run_id=run):
            await asyncio.sleep(0)
            event("agent", "run.finished")

    await asyncio.gather(log("a"), log("b"))
    assert {row["run_id"] for row in lines(capsys)} == {"a", "b"}


def test_http_chat_is_correlated_and_request_body_and_cookies_are_not_logged(client, account, capsys):
    capsys.readouterr()
    response = client.post("/api/chat", json={"message": "private test prompt"})
    assert response.status_code == 200
    request_id = response.headers["x-request-id"]
    logs = lines(capsys)
    started = next(row for row in logs if row["event"] == "run.started")
    finished = next(row for row in logs if row["event"] == "run.finished")
    assert started["request_id"] == request_id == finished["request_id"]
    assert started["run_id"] == finished["run_id"]
    assert finished["status"] == "completed"
    assert any(row["event"] == "assistant.message" for row in logs)
    assert "private test prompt" not in json.dumps(logs)


def test_app_exception_records_safe_frames_not_exception_values(app, capsys):
    @app.get("/test-error")
    async def fail():
        raise RuntimeError("private-password-value")

    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/test-error?token=secret").status_code == 500
    logs = lines(capsys)
    failure = next(row for row in logs if row["event"] == "request.exception")
    assert failure["error_type"] == "RuntimeError" and failure["frames"]
    assert "private-password-value" not in json.dumps(logs)
    assert "?token" not in json.dumps(logs)


def test_client_reports_are_authenticated_and_cannot_reference_another_users_run(client, account):
    body = {"event": "chat.stream_incomplete", "stage": "stream", "error_type": "TypeError", "request_id": "a" * 32}
    assert client.post("/api/telemetry/client", json=body).status_code == 200
    assert client.post("/api/telemetry/client", json={**body, "content": "must-not-be-accepted"}).status_code == 422
    assert client.post("/api/telemetry/client", json={**body, "run_id": "b" * 32}).status_code == 404


def test_content_event_is_bounded_even_when_capture_is_enabled(settings, capsys):
    settings.observability_capture_content = True
    observer = Observability(settings)
    observer.emit("agent", "tool.result", result={str(i): "x" * 10000 for i in range(40)})
    output = capsys.readouterr().out
    assert len(output.encode()) < 16384
    assert "event size limit" in output


async def test_model_events_keep_chat_and_summary_phase(settings, monkeypatch, capsys):
    from folio.agent import Model

    original = httpx.AsyncClient

    def handler(request):
        return httpx.Response(
            200,
            text='data: {"choices": [{"delta": {"role": "assistant", "content": null}}]}\n\ndata: {"choices": [{"delta": {"content": "Short response"}}]}\n\ndata: [DONE]\n\n',
        )

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    with bind(Observability(settings), run_id="test-run"):
        model = Model(settings)
        _ = [delta async for delta in model.stream([{"role": "user", "content": "Hi"}])]
        await model.summarize({"messages": []}, settings.context_summary_tokens)
    finished = [row for row in lines(capsys) if row["event"] == "model.finished"]
    assert {row["phase"] for row in finished} == {"chat", "summary"}
    assert all(row["run_id"] == "test-run" and row["call_id"] for row in finished)
