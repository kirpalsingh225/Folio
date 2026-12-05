import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from folio.api import create_app
from folio.store import Store, token_hash
from folio.telegram import Telegram, TelegramError, split_message
from tests.conftest import ScriptedModel
from tests.test_connection_lifecycle import register
from tests.test_integrations import transport


def update(identifier, text, chat_id=101, **sender_fields):
    return {
        "update_id": identifier,
        "message": {
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": chat_id, "is_bot": False, "username": "folio_user", **sender_fields},
            "text": text,
        },
    }


def provider(monkeypatch, settings, *, updates=None, fail_send=0):
    settings.telegram_bot_token = SecretStr("123456:test-secret-token")
    calls, sent = [], []

    def handler(request):
        method = request.url.path.rsplit("/", 1)[-1]
        data = json.loads(request.content)
        calls.append((method, data))
        if method == "getMe":
            result = {"id": 123456, "is_bot": True, "username": "folio_test_bot"}
        elif method == "getUpdates":
            result = list(updates or [])
        elif method == "sendMessage":
            sent.append(data)
            assert data["allow_paid_broadcast"] is False
            if fail_send:
                return httpx.Response(fail_send, json={"ok": False, "error_code": fail_send})
            result = {"message_id": len(sent)}
        else:
            raise AssertionError(method)
        return httpx.Response(200, json={"ok": True, "result": result})

    transport(monkeypatch, handler)
    return calls, sent


def token(pairing):
    return parse_qs(urlsplit(pairing["url"]).query)["start"][0]


async def test_complete_pair_chat_followup_stop_and_disconnect(settings, monkeypatch):
    calls, sent = provider(monkeypatch, settings)
    model = ScriptedModel([[{"content": "Here is your portfolio."}], [{"content": "Here is its concentration."}]])
    app = create_app(settings, model)
    store, telegram = app.state.store, app.state.telegram
    client = TestClient(app, headers={"X-Folio": "1"})
    alice = register(client)
    assert client.get("/api/connections").json()["telegram"] == {
        "configured": True,
        "connected": False,
        "account": None,
        "briefing": False,
    }
    pairing = client.post("/api/connections/telegram/pair").json()
    assert pairing["url"].startswith("https://t.me/folio_test_bot?start=")
    assert len(token(pairing)) == 43
    assert store.one("SELECT token_hash FROM telegram_pairings")["token_hash"] == token_hash(token(pairing))
    path = "/api/connections/telegram/pairing/" + pairing["pairing_id"]
    assert client.get(path).json()["status"] == "pending"

    async def incoming(identifier, text):
        telegram.accept_updates([update(identifier, text)])
        telegram.accept_updates([update(identifier, text)])
        telegram.last_send = 0
        await app.state.tick()

    await incoming(1, "/start " + token(pairing))
    assert client.get(path).json() == {"status": "connected", "account": "@folio_user"}
    assert token(pairing) not in store.one("SELECT text FROM telegram_inbox")["text"]
    store.conversation(alice["id"], None, "Separate web conversation")
    await incoming(2, "Show my portfolio")
    await incoming(3, "And concentration?")
    assert len(model.requests) == 2
    assert any(message.get("content") == "Show my portfolio" for message in model.requests[1])
    assert len(store.all("SELECT id FROM conversations WHERE title='Telegram conversation'")) == 1
    assert all(row["status"] == "processed" for row in store.all("SELECT status FROM telegram_inbox"))
    assert len(sent) == 3
    assert all(row["status"] == "sent" for row in client.get("/api/deliveries").json())
    assert client.post("/api/connections/telegram/briefing?enabled=true").json()["enabled"]
    await incoming(4, "/stop")
    assert not client.get("/api/connections").json()["telegram"]["connected"]
    assert store.one("SELECT briefing FROM telegram_links")["briefing"] == 0
    await incoming(5, "Show portfolio again")
    assert len(model.requests) == 2
    await incoming(6, "/disconnect")
    assert not store.all("SELECT * FROM telegram_links")
    assert store.secret(alice["id"], "telegram_conversation") is None
    assert client.get(path).json()["status"] == "cancelled"
    assert len([method for method, _ in calls if method == "getMe"]) == 1


async def test_pairing_is_one_use_expiring_owned_and_cancellable(settings, monkeypatch):
    provider(monkeypatch, settings)
    app = create_app(settings, ScriptedModel())
    store, tg = app.state.store, app.state.telegram
    alice = TestClient(app, headers={"X-Folio": "1"})
    account = register(alice)
    bob = TestClient(app, headers={"X-Folio": "1"})
    register(bob, "bob@example.com")
    first = alice.post("/api/connections/telegram/pair").json()
    path = "/api/connections/telegram/pairing/" + first["pairing_id"]
    assert bob.get(path).json()["status"] == "cancelled"
    bob.delete(path)
    assert alice.get(path).json()["status"] == "pending"
    newer = alice.post("/api/connections/telegram/pair").json()
    newer_path = "/api/connections/telegram/pairing/" + newer["pairing_id"]
    alice.delete(path)
    assert alice.get(newer_path).json()["status"] == "pending"
    tg.accept_updates([update(1, "/start " + token(first))])
    await app.state.tick()
    assert not store.all("SELECT * FROM telegram_links")
    store.execute("UPDATE telegram_pairings SET expires=0 WHERE user_id=?", (account["id"],))
    assert alice.get(newer_path).json()["status"] == "expired"
    tg.accept_updates([update(2, "/start " + token(newer))])
    tg.last_send = 0
    await app.state.tick()
    assert not store.all("SELECT * FROM telegram_links")
    third = alice.post("/api/connections/telegram/pair").json()
    third_path = "/api/connections/telegram/pairing/" + third["pairing_id"]
    alice.delete(third_path)
    assert alice.get(third_path).json()["status"] == "cancelled"
    tg.accept_updates([update(3, "/start " + token(third))])
    tg.last_send = 0
    await app.state.tick()
    assert not store.all("SELECT * FROM telegram_links")


async def test_another_folio_account_cannot_take_over_linked_telegram(settings, monkeypatch):
    provider(monkeypatch, settings)
    store = Store(settings.database_path)
    tg = Telegram(store, settings)
    first = await tg.start_pairing("alice")
    tg.accept_updates([update(1, "/start " + token(first))])
    await tg.process(None, None)
    bob = await tg.start_pairing("bob")
    tg.accept_updates([update(2, "/start " + token(bob))])
    tg.last_send = 0
    await tg.process(None, None)
    assert store.one("SELECT user_id FROM telegram_links")["user_id"] == "alice"
    assert tg.pairing_status("bob", bob["pairing_id"])["status"] == "pending"
    tg.accept_updates([update(3, "/start " + token(first), chat_id=202)])
    tg.last_send = 0
    await tg.process(None, None)
    assert not store.one("SELECT chat_id FROM telegram_links WHERE chat_id='202'")


async def test_polling_offset_commits_with_inbox_deduplicates_and_survives_restart(settings, monkeypatch):
    updates = [update(100, "/help"), update(101, "hello")]
    calls, _ = provider(monkeypatch, settings, updates=updates)
    store = Store(settings.database_path)
    tg = Telegram(store, settings)
    await tg.poll_once()
    assert store.one("SELECT value FROM telegram_state WHERE key='offset'")["value"] == "102"
    await tg.poll_once()
    assert len(store.all("SELECT id FROM telegram_inbox")) == 2
    restarted = Telegram(Store(settings.database_path), settings)
    await restarted.poll_once()
    offsets = [data["offset"] for method, data in calls if method == "getUpdates"]
    assert offsets == [0, 102, 102]
    for method, data in calls:
        if method == "getUpdates":
            assert data["timeout"] == 20
            assert data["allowed_updates"] == ["message"]
    with pytest.raises(TelegramError):
        tg.accept_updates([update(102, "must roll back"), {"update_id": "bad"}])
    assert store.one("SELECT value FROM telegram_state WHERE key='offset'")["value"] == "102"
    assert not store.one("SELECT id FROM telegram_inbox WHERE id=102")


@pytest.mark.parametrize("mutation", ["group", "channel", "wrong_sender", "bot_sender", "empty", "oversized"])
def test_only_private_human_messages_are_accepted(settings, mutation):
    tg = Telegram(Store(settings.database_path), settings)
    message = update(1, "hello")
    if mutation in {"group", "channel"}:
        message["message"]["chat"]["type"] = mutation
    elif mutation == "wrong_sender":
        message["message"]["from"]["id"] = 202
    elif mutation == "bot_sender":
        message["message"]["from"]["is_bot"] = True
    elif mutation == "empty":
        message["message"]["text"] = ""
    else:
        message["message"]["text"] = "x" * 6001
    tg.accept_updates([message])
    assert not tg.store.all("SELECT * FROM telegram_inbox")
    assert tg.store.one("SELECT value FROM telegram_state WHERE key='offset'")["value"] == "2"


async def test_delivery_splits_without_truncation_and_marks_uncertainty_without_replay(settings, monkeypatch):
    _, sent = provider(monkeypatch, settings)
    store = Store(settings.database_path)
    tg = Telegram(store, settings)
    text = "A" * 7001
    await tg.deliver("101", text)
    assert "".join(row["text"] for row in sent) == text
    assert max(len(row["text"]) for row in sent) <= 3500
    assert len(store.all("SELECT * FROM telegram_deliveries WHERE status='sent'")) == 3

    async def failing_call(*args):
        raise TelegramError()

    tg.call = failing_call
    tg.last_send = 0
    with pytest.raises(TelegramError):
        await tg.deliver("101", "B" * 4000)
    assert len(store.all("SELECT * FROM telegram_deliveries WHERE status='uncertain'")) == 1
    assert len(store.all("SELECT * FROM telegram_deliveries WHERE status='not_sent'")) == 1
    tg.recover()
    assert len(sent) == 3


async def test_blocked_bot_pauses_link_and_forbidden_send_is_not_retried(settings, monkeypatch):
    _, sent = provider(monkeypatch, settings, fail_send=403)
    store = Store(settings.database_path)
    tg = Telegram(store, settings)
    store.execute("INSERT INTO telegram_links VALUES('101','alice','Alice',1,1,0)")
    with pytest.raises(TelegramError):
        await tg.deliver("101", "hello", "alice")
    assert len(sent) == 1
    assert store.one("SELECT enabled,briefing FROM telegram_links") == {"enabled": 0, "briefing": 0}
    assert store.one("SELECT status FROM telegram_deliveries")["status"] == "failed"


async def test_restart_marks_inflight_work_uncertain_and_does_not_repeat_agent(settings, monkeypatch):
    provider(monkeypatch, settings)
    store = Store(settings.database_path)
    tg = Telegram(store, settings)
    tg.accept_updates([update(1, "hello")])
    store.execute("UPDATE telegram_inbox SET status='processing'")
    store.execute("INSERT INTO telegram_deliveries VALUES('a',NULL,'101',NULL,'sending','now','now')")
    store.execute("INSERT INTO telegram_deliveries VALUES('b',NULL,'101',NULL,'reserved','now','now')")
    tg.recover()
    assert store.one("SELECT status FROM telegram_inbox")["status"] == "interrupted"
    assert store.one("SELECT status FROM telegram_deliveries WHERE id='a'")["status"] == "uncertain"
    assert store.one("SELECT status FROM telegram_deliveries WHERE id='b'")["status"] == "not_sent"
    await tg.process(None, None)


async def test_disconnected_account_cannot_receive_a_late_portfolio_reply(settings, monkeypatch):
    _, sent = provider(monkeypatch, settings)
    store = Store(settings.database_path)
    tg = Telegram(store, settings)
    store.execute("INSERT INTO users VALUES('alice','alice@example.com','','now')")
    store.execute("INSERT INTO telegram_links VALUES('101','alice','Alice',1,0,0)")
    tg.accept_updates([update(1, "Show portfolio")])

    async def collect(*args):
        tg.disconnect("alice")
        return "Sensitive portfolio"

    await tg.process(collect, lambda *args: None)
    assert not sent
    assert store.one("SELECT status FROM telegram_inbox")["status"] == "failed"


async def test_provider_errors_never_expose_bot_token(settings, monkeypatch):
    settings.telegram_bot_token = SecretStr("123456:test-secret-token")
    tg = Telegram(Store(settings.database_path), settings)

    async def broken(self, *args, **kwargs):
        raise httpx.ConnectError("private-token-in-url")

    monkeypatch.setattr(httpx.AsyncClient, "post", broken)
    with pytest.raises(TelegramError) as caught:
        await tg.call("getMe")
    assert "token" not in str(caught.value)
    assert "123456" not in str(caught.value)


async def test_different_bot_cannot_reuse_existing_links(settings, monkeypatch):
    provider(monkeypatch, settings)
    store = Store(settings.database_path)
    store.execute("INSERT INTO telegram_state VALUES('bot_id','different-bot')")
    with pytest.raises(TelegramError, match="configuration changed"):
        await Telegram(store, settings).identity()


async def test_disconnect_during_rate_limit_wait_prevents_second_send(settings, monkeypatch):
    store = Store(settings.database_path)
    tg = Telegram(store, settings)
    store.execute("INSERT INTO telegram_links VALUES('101','alice','Alice',1,0,0)")
    calls = []

    async def rate_limited(*args):
        calls.append(args)
        raise TelegramError(code=429, retry_after=1)

    async def wait(delay):
        if delay == 1:
            tg.disconnect("alice")

    tg.call = rate_limited
    monkeypatch.setattr("folio.telegram.asyncio.sleep", wait)
    with pytest.raises(TelegramError, match="disconnected"):
        await tg.deliver("101", "Sensitive portfolio", "alice")
    assert len(calls) == 1
    assert store.one("SELECT status FROM telegram_deliveries")["status"] == "not_sent"


def test_telegram_integration_requires_auth_and_has_no_whatsapp_webhook(client):
    assert client.post("/api/connections/telegram/pair").status_code == 401
    assert client.get("/api/connections/telegram/pairing/unknown").status_code == 401
    assert client.post("/webhooks/whatsapp").status_code == 404


def test_telegram_chunks_preserve_unicode_and_stay_inside_utf16_limits():
    text = "😀" * 4000 + " portfolio ₹100"
    chunks = split_message(text)
    assert "".join(chunks) == text
    assert all(len(chunk.encode("utf-16-le")) // 2 <= 3500 for chunk in chunks)


async def test_explicit_rate_limit_is_retried_once_and_never_enables_paid_sends(settings, monkeypatch):
    settings.telegram_bot_token = SecretStr("123:test")
    responses = []

    def upstream(request):
        responses.append(json.loads(request.content))
        if len(responses) == 1:
            return httpx.Response(429, json={"ok": False, "error_code": 429, "parameters": {"retry_after": 1}})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 9}})

    transport(monkeypatch, upstream)
    tg = Telegram(Store(settings.database_path), settings)
    await tg.deliver("101", "hello")
    assert len(responses) == 2
    assert all(row["allow_paid_broadcast"] is False for row in responses)
    assert tg.store.one("SELECT status,message_id FROM telegram_deliveries") == {"status": "sent", "message_id": "9"}


async def test_briefings_and_broker_alerts_use_opted_in_telegram_link(settings, monkeypatch):
    from datetime import datetime, timezone

    _, sent = provider(monkeypatch, settings)
    model = ScriptedModel([[{"content": "Your portfolio briefing."}]])
    app = create_app(settings, model)
    store = app.state.store
    client = TestClient(app, headers={"X-Folio": "1"})
    alice = register(client)
    store.execute("INSERT INTO telegram_links VALUES('101',?,'Alice',1,0,0)", (alice["id"],))
    await app.state.tick()
    assert not sent
    assert client.post("/api/connections/telegram/briefing?enabled=true").status_code == 200
    store.execute("UPDATE telegram_links SET next_briefing=0")

    class Morning(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 5, 10, tzinfo=timezone.utc)

    monkeypatch.setattr("folio.api.datetime", Morning)
    await app.state.tick()
    assert sent[-1]["chat_id"] == "101"
    assert sent[-1]["text"] == "Your portfolio briefing."
    assert store.one("SELECT next_briefing FROM telegram_links")["next_briefing"] > 0
    store.save_secret(alice["id"], "zerodha", "test-broker-token")
    settings.job_secret = "a" * 32

    async def sync(self, provider):
        return {"status": "synced", "triggered_alerts": ["INFY crossed the configured price."]}

    monkeypatch.setattr("folio.api.Tools.sync", sync)
    app.state.telegram.last_send = 0
    result = client.post("/jobs/sync-portfolios", headers={"Authorization": "Bearer " + settings.job_secret})
    assert result.status_code == 200
    assert sent[-1]["chat_id"] == "101"
    assert "INFY crossed" in sent[-1]["text"]
    bob = TestClient(app, headers={"X-Folio": "1"})
    register(bob, "bob@example.com")
    assert bob.get("/api/deliveries").json() == []
