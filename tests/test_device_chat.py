import json

import pytest
from starlette.websockets import WebSocketDisconnect

from folio.summary_prompt import SUMMARY_SYSTEM
from folio.device_chat import MODELS


def open_socket(client, app):
    return client.websocket_connect("/api/chat/device", headers={"Origin": app.state.settings.app_base_url})


def respond(socket, packet, delta):
    socket.send_json({"type": "inference_delta", "request_id": packet["request_id"], "delta": delta})
    socket.send_json({"type": "inference_done", "request_id": packet["request_id"]})


def test_local_generation_uses_existing_tools_history_feedback_and_no_hosted_model(client, account, app):
    client.post("/api/portfolio/sample")
    config = client.get("/api/chat/device/config").json()
    assert len(config["models"]) == 2
    assert "No hosted AI fallback" in config["privacy"]
    events, requests = [], []
    with open_socket(client, app) as socket:
        socket.send_json({"message": "Explain my portfolio", "model_id": MODELS[0]["id"]})
        while True:
            packet = socket.receive_json()
            if packet["type"] == "inference_request":
                requests.append(packet)
                if len(requests) == 1:
                    respond(
                        socket,
                        packet,
                        {
                            "tool_calls": [
                                {"index": 0, "id": "local-1", "function": {"name": "get_portfolio", "arguments": "{}"}}
                            ]
                        },
                    )
                else:
                    assert any(message["role"] == "tool" for message in packet["messages"])
                    respond(socket, packet, {"content": "Your sample snapshot contains six holdings."})
            else:
                events.append(packet["event"])
                if packet["event"]["type"] == "done":
                    break
    assert not app.state.agent.model.requests
    assert any(event["type"] == "tool_end" and event["status"] == "ok" for event in events)
    done = events[-1]
    assert done["status"] == "completed", events
    start = next(event for event in events if event["type"] == "start")
    history = client.get("/api/conversations/" + start["conversation_id"]).json()
    assert history[-1]["content"] == "Your sample snapshot contains six holdings."
    assert client.post(f"/api/messages/{done['message_id']}/feedback", json={"rating": "up"}).status_code == 200
    assert client.get("/api/activity").json()[0]["status"] == "completed"


def test_local_summary_is_an_independent_browser_request(client, account, app):
    store = app.state.store
    conversation = store.conversation(account["id"], None, "Long local conversation")
    for i in range(3):
        store.message(conversation, "user", f"Question {i}: " + "historical detail " * 70)
        store.message(conversation, "assistant", "Prior response " * 70)
    summary_seen = False
    with open_socket(client, app) as socket:
        socket.send_json({"message": "Continue", "conversation_id": conversation, "model_id": MODELS[0]["id"]})
        while True:
            packet = socket.receive_json()
            if packet["type"] == "inference_request":
                if not packet["tools"]:
                    summary_seen = True
                    assert SUMMARY_SYSTEM in packet["messages"][0]["content"]
                    respond(socket, packet, {"content": "Earlier discussion covered historical portfolio questions."})
                else:
                    respond(socket, packet, {"content": "What would you like to explore next?"})
            elif packet["event"]["type"] == "done":
                assert packet["event"]["status"] == "completed"
                break
    assert summary_seen
    assert store.one("SELECT content FROM conversation_summaries WHERE conversation_id=?", (conversation,))
    assert not app.state.agent.model.requests


def test_browser_generated_actions_still_require_confirmation(client, account, app):
    with open_socket(client, app) as socket:
        socket.send_json({"message": "Alert me when INFY exceeds 2000", "model_id": MODELS[0]["id"]})
        requested = False
        while True:
            packet = socket.receive_json()
            if packet["type"] == "inference_request":
                if not requested:
                    requested = True
                    respond(
                        socket,
                        packet,
                        {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {
                                        "name": "propose_alert",
                                        "arguments": json.dumps(
                                            {
                                                "symbol": "INFY",
                                                "exchange": "NSE",
                                                "condition": "above",
                                                "target_price": 2000,
                                            }
                                        ),
                                    },
                                }
                            ]
                        },
                    )
                else:
                    respond(socket, packet, {"content": "I've prepared a proposal. Confirm it in Alerts."})
            elif packet["event"]["type"] == "done":
                break
    assert client.get("/api/alerts").json()[0]["status"] == "pending"


def test_local_socket_enforces_auth_origin_model_and_conversation_ownership(client, account, app):
    with pytest.raises(WebSocketDisconnect) as denied:
        with client.websocket_connect("/api/chat/device", headers={"Origin": "https://evil.example"}):
            pass
    assert denied.value.code == 4403
    foreign = app.state.store.conversation("another-user", None, "private title")
    for body in [
        {"message": "hi", "model_id": "untrusted-model"},
        {"message": "hi", "model_id": MODELS[0]["id"], "conversation_id": foreign},
    ]:
        with open_socket(client, app) as socket:
            socket.send_json(body)
            packet = socket.receive_json()
            assert packet["type"] == "event"
            assert packet["event"]["type"] == "error"
    assert not app.state.store.all("SELECT * FROM messages WHERE conversation_id=?", (foreign,))
    assert not app.state.agent.model.requests


def test_local_socket_requires_signin(client, app):
    assert client.get("/api/chat/device/config").status_code == 401
    with pytest.raises(WebSocketDisconnect) as denied:
        with open_socket(client, app):
            pass
    assert denied.value.code == 4401


def test_browser_model_failure_never_calls_cloud(client, account, app):
    with open_socket(client, app) as socket:
        socket.send_json({"message": "hi", "model_id": MODELS[0]["id"]})
        errors = []
        while True:
            packet = socket.receive_json()
            if packet["type"] == "inference_request":
                socket.send_json(
                    {
                        "type": "inference_error",
                        "request_id": packet["request_id"],
                        "message": "GPU memory exhausted. Choose a smaller model.",
                    }
                )
            else:
                if packet["event"]["type"] == "error":
                    errors.append(packet["event"]["message"])
                if packet["event"]["type"] == "done":
                    assert packet["event"]["status"] == "failed"
                    break
    assert errors == ["GPU memory exhausted. Choose a smaller model."]
    assert not app.state.agent.model.requests


def test_local_stop_persists_partial_output_and_releases_conversation_lock(client, account, app):
    with open_socket(client, app) as socket:
        socket.send_json({"message": "hi", "model_id": MODELS[0]["id"]})
        while True:
            packet = socket.receive_json()
            if packet["type"] == "inference_request":
                socket.send_json(
                    {
                        "type": "inference_delta",
                        "request_id": packet["request_id"],
                        "delta": {"content": "Partial local reply"},
                    }
                )
            elif packet["event"]["type"] == "delta":
                socket.send_json({"type": "cancel"})
                break
    activity = client.get("/api/activity").json()[0]
    assert activity["status"] == "cancelled"
    history = client.get("/api/conversations/" + activity["conversation_id"]).json()
    assert "[Response interrupted before completion.]" in history[-1]["content"]
    assert not app.state.agent.locks[activity["conversation_id"]].locked()


def test_one_browser_turn_per_account(client, account, app):
    with open_socket(client, app) as socket:
        socket.send_json({"message": "hi", "model_id": MODELS[0]["id"]})
        while socket.receive_json()["type"] != "inference_request":
            pass
        with pytest.raises(WebSocketDisconnect) as denied:
            with open_socket(client, app):
                pass
        assert denied.value.code == 4409
        socket.send_json({"type": "cancel"})


def test_invalid_browser_tool_packet_does_not_execute_a_tool(client, account, app):
    with open_socket(client, app) as socket:
        socket.send_json({"message": "hi", "model_id": MODELS[0]["id"]})
        errors = []
        while True:
            packet = socket.receive_json()
            if packet["type"] == "inference_request":
                respond(
                    socket,
                    packet,
                    {"tool_calls": [{"index": -1, "function": {"name": "get_portfolio", "arguments": "{}"}}]},
                )
            else:
                if packet["event"]["type"] == "error":
                    errors.append(packet["event"]["message"])
                assert packet["event"]["type"] != "tool_start"
                if packet["event"]["type"] == "done":
                    assert packet["event"]["status"] == "failed"
                    break
    assert errors == ["Invalid browser tool index."]
    assert not app.state.agent.model.requests


def test_device_worker_is_vendored_and_csp_does_not_allow_remote_scripts(client):
    response = client.get("/")
    policy = response.headers["content-security-policy"]
    assert "script-src 'self' 'wasm-unsafe-eval'" in policy
    assert "worker-src 'self'" in policy
    assert "unsafe-inline" not in policy
    assert client.get("/static/vendor/device-worker.mjs").status_code == 200
    assert client.get("/static/device-chat.js").status_code == 200
