"""Private Telegram chats, durable polling and one-use account pairing."""

import asyncio
import re
import secrets
import time

import httpx

from folio.store import now, token_hash, uid


SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_links(chat_id TEXT PRIMARY KEY,user_id TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,briefing INTEGER NOT NULL DEFAULT 0,
    next_briefing DOUBLE PRECISION NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS telegram_pairings(id TEXT PRIMARY KEY,user_id TEXT UNIQUE NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,expires DOUBLE PRECISION NOT NULL,status TEXT NOT NULL,chat_id TEXT);
CREATE TABLE IF NOT EXISTS telegram_inbox(id BIGINT PRIMARY KEY,chat_id TEXT NOT NULL,user_id TEXT,
    text TEXT NOT NULL,status TEXT NOT NULL,created TEXT NOT NULL,display_name TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS telegram_inbox_pending ON telegram_inbox(status,id);
CREATE TABLE IF NOT EXISTS telegram_deliveries(id TEXT PRIMARY KEY,user_id TEXT,chat_id TEXT NOT NULL,
    message_id TEXT,status TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS telegram_deliveries_user ON telegram_deliveries(user_id,created);
CREATE TABLE IF NOT EXISTS telegram_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
"""


class TelegramError(Exception):
    def __init__(
        self, message="Telegram is temporarily unavailable. Please try again later.", *, code=0, retry_after=0
    ):
        super().__init__(message)
        self.code, self.retry_after = code, retry_after


def split_message(text, limit=3500):
    """Telegram uses UTF-16 entity offsets; keep astral characters safely in bounds."""
    chunks, current, units = [], [], 0
    for character in text:
        size = 2 if ord(character) > 0xFFFF else 1
        if units + size > limit:
            chunks.append("".join(current))
            current, units = [], 0
        current.append(character)
        units += size
    if current:
        chunks.append("".join(current))
    return chunks or ["No response was produced."]


class Telegram:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self.bot = None
        self.last_error = None
        self.identity_checked = 0
        self.send_lock = asyncio.Lock()
        self.last_send = 0

    @property
    def configured(self):
        return bool(self.settings.telegram_bot_token.get_secret_value())

    async def call(self, method, data=None):
        if not self.configured:
            raise TelegramError("Telegram is not available yet. You can continue chatting in Folio.")
        token = self.settings.telegram_bot_token.get_secret_value()
        try:
            async with httpx.AsyncClient(timeout=35, trust_env=False, follow_redirects=False) as client:
                response = await client.post(f"https://api.telegram.org/bot{token}/{method}", json=data or {})
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ValueError()
                if response.status_code >= 400 or payload.get("ok") is not True:
                    code = int(payload.get("error_code") or response.status_code)
                    delay = int(payload.get("parameters", {}).get("retry_after") or 0)
                    raise TelegramError(code=code, retry_after=max(0, min(delay, 86400)))
                return payload["result"]
        except TelegramError:
            raise
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            # HTTP exceptions include the bot token in their URL. Never propagate them.
            raise TelegramError() from None

    async def identity(self):
        if not self.configured:
            return None
        if self.bot and time.monotonic() - self.identity_checked < 300:
            return self.bot
        result = await self.call("getMe")
        if (
            not isinstance(result, dict)
            or result.get("is_bot") is not True
            or not isinstance(result.get("id"), int)
            or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", result.get("username", ""))
        ):
            raise TelegramError()
        # Separate checkpoints when an operator changes the configured bot.
        bot_id = str(result["id"])
        saved = self.store.one("SELECT value FROM telegram_state WHERE key='bot_id'")
        if saved and saved["value"] != bot_id:
            raise TelegramError(
                "Telegram bot configuration changed. The operator must migrate the existing links first."
            )
        self.store.execute("INSERT INTO telegram_state VALUES('bot_id',?) ON CONFLICT(key) DO NOTHING", (bot_id,))
        self.bot, self.identity_checked = result, time.monotonic()
        return result

    async def start_pairing(self, user):
        bot = await self.identity()
        if not bot:
            raise TelegramError("Telegram is not available yet. You can continue chatting in Folio.")
        identifier, token = uid(), secrets.token_urlsafe(32)
        with self.store.db() as db:
            db.begin_write()
            db.execute("DELETE FROM telegram_pairings WHERE user_id=?", (user,))
            db.execute(
                "INSERT INTO telegram_pairings VALUES(?,?,?,?,?,NULL)",
                (identifier, user, token_hash(token), time.time() + 300, "pending"),
            )
        return {"pairing_id": identifier, "expires_in": 300, "url": f"https://t.me/{bot['username']}?start={token}"}

    def pairing_status(self, user, identifier):
        pairing = self.store.one("SELECT * FROM telegram_pairings WHERE id=? AND user_id=?", (identifier, user))
        if not pairing:
            return {"status": "cancelled"}
        if pairing["status"] == "connected":
            link = self.store.one(
                "SELECT display_name FROM telegram_links WHERE user_id=? AND chat_id=? AND enabled=1",
                (user, pairing["chat_id"]),
            )
            return {"status": "connected", "account": link["display_name"]} if link else {"status": "cancelled"}
        return {"status": "pending" if pairing["expires"] > time.time() else "expired"}

    def cancel_pairing(self, user, identifier):
        with self.store.db() as db:
            db.begin_write()
            db.execute(
                "DELETE FROM telegram_pairings WHERE user_id=? AND id=? AND status='pending'", (user, identifier)
            )

    def disconnect(self, user):
        with self.store.db() as db:
            db.begin_write()
            db.execute("DELETE FROM telegram_links WHERE user_id=?", (user,))
            db.execute("DELETE FROM telegram_pairings WHERE user_id=?", (user,))
            db.execute("DELETE FROM connections WHERE user_id=? AND provider='telegram_conversation'", (user,))
            db.execute("UPDATE telegram_inbox SET status='cancelled' WHERE user_id=? AND status='pending'", (user,))

    def accept_updates(self, updates):
        if not isinstance(updates, list):
            raise TelegramError()
        with self.store.db() as db:
            db.begin_write()
            saved = db.execute("SELECT value FROM telegram_state WHERE key='offset'").fetchone()
            offset = int(saved["value"]) if saved else 0
            for update in updates:
                identifier = update.get("update_id")
                if not isinstance(identifier, int) or isinstance(identifier, bool) or identifier < 0:
                    raise TelegramError()
                offset = max(offset, identifier + 1)
                message = update.get("message") or {}
                if not isinstance(message, dict):
                    continue
                chat, sender = message.get("chat", {}), message.get("from", {})
                if not isinstance(chat, dict) or not isinstance(sender, dict):
                    continue
                chat_id = chat.get("id")
                # Group chats and forwarded/channel identities must never receive portfolios.
                if (
                    chat.get("type") != "private"
                    or not isinstance(chat_id, int)
                    or chat_id <= 0
                    or sender.get("id") != chat_id
                    or sender.get("is_bot")
                ):
                    continue
                text = message.get("text")
                if not isinstance(text, str) or not text.strip() or len(text) > 6000:
                    continue
                link = db.execute(
                    "SELECT user_id FROM telegram_links WHERE chat_id=? AND enabled=1", (str(chat_id),)
                ).fetchone()
                username = sender.get("username", "")
                display_name = (
                    "@" + username
                    if re.fullmatch(r"[A-Za-z0-9_]{5,32}", username)
                    else str(sender.get("first_name") or "Your Telegram account")[:80]
                )
                encrypted = self.store.cipher.encrypt(text.encode()).decode()
                db.execute(
                    "INSERT INTO telegram_inbox VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                    (
                        identifier,
                        str(chat_id),
                        link["user_id"] if link else None,
                        encrypted,
                        "pending",
                        now(),
                        display_name,
                    ),
                )
            db.execute(
                "INSERT INTO telegram_state VALUES('offset',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(offset),),
            )

    async def poll_once(self):
        await self.identity()
        saved = self.store.one("SELECT value FROM telegram_state WHERE key='offset'")
        updates = await self.call(
            "getUpdates",
            {"offset": int(saved["value"]) if saved else 0, "timeout": 20, "limit": 50, "allowed_updates": ["message"]},
        )
        self.accept_updates(updates)
        self.last_error = None

    async def poll_loop(self):
        if not self.configured:
            return
        backoff = 1
        while True:
            try:
                await self.poll_once()
                backoff = 1
                await asyncio.sleep(0.1)
            except TelegramError as exc:
                self.last_error = "Telegram is temporarily unavailable. Please try again later."
                await asyncio.sleep(max(backoff, exc.retry_after))
                backoff = min(backoff * 2, 30)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.last_error = "Telegram is temporarily unavailable. Please try again later."
                await asyncio.sleep(5)

    def recover(self):
        self.store.execute("UPDATE telegram_inbox SET status='interrupted' WHERE status='processing'")
        self.store.execute("UPDATE telegram_deliveries SET status='uncertain' WHERE status='sending'")
        self.store.execute("UPDATE telegram_deliveries SET status='not_sent' WHERE status='reserved'")

    async def deliver(self, chat_id, text, user=None):
        chunks = split_message(text)
        if len(chunks) > 12:
            raise TelegramError("The reply is too long for Telegram. Read the full conversation in Folio.")
        identifiers = [uid() for _ in chunks]
        with self.store.db() as db:
            for identifier in identifiers:
                db.execute(
                    "INSERT INTO telegram_deliveries VALUES(?,?,?,?,?,?,?)",
                    (identifier, user, str(chat_id), None, "reserved", now(), now()),
                )
        try:
            for identifier, chunk in zip(identifiers, chunks):
                async with self.send_lock:
                    if user and not self.store.one(
                        "SELECT user_id FROM telegram_links WHERE chat_id=? AND user_id=? AND enabled=1",
                        (str(chat_id), user),
                    ):
                        raise TelegramError("Telegram was disconnected before the reply could be sent.")
                    await asyncio.sleep(max(0, 1.05 - (time.monotonic() - self.last_send)))
                    self.store.execute(
                        "UPDATE telegram_deliveries SET status='sending',updated=? WHERE id=?", (now(), identifier)
                    )
                    for attempt in range(2):
                        if user and not self.store.one(
                            "SELECT user_id FROM telegram_links WHERE chat_id=? AND user_id=? AND enabled=1",
                            (str(chat_id), user),
                        ):
                            self.store.execute(
                                "UPDATE telegram_deliveries SET status='not_sent',updated=? WHERE id=?",
                                (now(), identifier),
                            )
                            raise TelegramError("Telegram was disconnected before the reply could be sent.")
                        try:
                            result = await self.call(
                                "sendMessage",
                                {
                                    "chat_id": str(chat_id),
                                    "text": chunk,
                                    "protect_content": True,
                                    "link_preview_options": {"is_disabled": True},
                                    "allow_paid_broadcast": False,
                                },
                            )
                            if not isinstance(result, dict) or not isinstance(result.get("message_id"), int):
                                raise TelegramError()
                            break
                        except TelegramError as exc:
                            if exc.code == 429 and attempt == 0 and 0 < exc.retry_after <= 30:
                                await asyncio.sleep(exc.retry_after)
                                continue
                            self.store.execute(
                                "UPDATE telegram_deliveries SET status=?,updated=? WHERE id=?",
                                ("failed" if exc.code else "uncertain", now(), identifier),
                            )
                            if exc.code == 403 and user:
                                self.store.execute(
                                    "UPDATE telegram_links SET enabled=0,briefing=0 WHERE user_id=? AND chat_id=?",
                                    (user, str(chat_id)),
                                )
                            raise
                    self.last_send = time.monotonic()
                    self.store.execute(
                        "UPDATE telegram_deliveries SET message_id=?,status='sent',updated=? WHERE id=?",
                        (str(result["message_id"]), now(), identifier),
                    )
        finally:
            self.store.execute(
                "UPDATE telegram_deliveries SET status='not_sent',updated=? WHERE id IN ("
                + ",".join("?" for _ in identifiers)
                + ") AND status='reserved'",
                (now(), *identifiers),
            )

    async def process(self, collect_answer, rate):
        row = self.store.one("SELECT * FROM telegram_inbox WHERE status='pending' ORDER BY id LIMIT 1")
        if not row:
            return
        with self.store.db() as db:
            db.begin_write()
            claimed = db.execute(
                "UPDATE telegram_inbox SET status='processing' WHERE id=? AND status='pending' RETURNING id",
                (row["id"],),
            ).fetchone()
        if not claimed:
            return
        try:
            await self.respond(row, collect_answer, rate)
            self.store.execute("UPDATE telegram_inbox SET status='processed' WHERE id=?", (row["id"],))
        except asyncio.CancelledError:
            raise
        except Exception:
            self.store.execute("UPDATE telegram_inbox SET status='failed' WHERE id=?", (row["id"],))

    async def respond(self, row, collect_answer, rate):
        chat_id, text = row["chat_id"], self.store.cipher.decrypt(row["text"].encode()).decode().strip()
        link = self.store.one("SELECT * FROM telegram_links WHERE chat_id=?", (chat_id,))
        if row["user_id"] and link and row["user_id"] != link["user_id"]:
            return
        command = text.split(maxsplit=1)[0].split("@")[0].lower()
        if command == "/start" and len(text.split()) == 2:
            token = text.split()[1]
            with self.store.db() as db:
                db.begin_write()
                pairing = db.execute(
                    "SELECT * FROM telegram_pairings WHERE token_hash=? AND status='pending' AND expires>?",
                    (token_hash(token), time.time()),
                ).fetchone()
                if pairing:
                    # One Telegram identity cannot silently take over another Folio account.
                    if link and link["user_id"] != pairing["user_id"]:
                        pairing = None
                    else:
                        db.execute("DELETE FROM telegram_links WHERE user_id=?", (pairing["user_id"],))
                        db.execute(
                            "INSERT INTO telegram_links VALUES(?,?,?,1,0,0)",
                            (chat_id, pairing["user_id"], row["display_name"]),
                        )
                        db.execute(
                            "UPDATE telegram_pairings SET status='connected',chat_id=? WHERE id=?",
                            (chat_id, pairing["id"]),
                        )
            reply = (
                "Telegram is connected to Folio. Ask about your portfolio here. Send /stop to pause updates or /disconnect to unlink your account."
                if pairing
                else "This connection link is invalid, expired, or already used. Open Folio Connections and get a new link. If this Telegram account is already linked elsewhere, send /disconnect first."
            )
            await self.deliver(chat_id, reply, pairing["user_id"] if pairing else None)
            return
        if command == "/disconnect":
            if link:
                self.disconnect(link["user_id"])
            await self.deliver(
                chat_id, "Your Telegram account is disconnected from Folio. You can reconnect from Folio Connections."
            )
            return
        if command == "/stop":
            self.store.execute("UPDATE telegram_links SET enabled=0,briefing=0 WHERE chat_id=?", (chat_id,))
            await self.deliver(chat_id, "Folio messages are paused. Reconnect from Folio Connections to resume.")
            return
        if command in {"/start", "/help"} or not link or not link["enabled"]:
            await self.deliver(
                chat_id,
                "Open Folio → Connections → Connect Telegram, then tap Start here. Once linked, ask about your portfolio, research or alerts. Use /stop to pause and /disconnect to unlink.",
            )
            return
        try:
            rate("telegram:" + chat_id, 20, 60)
        except Exception:
            await self.deliver(chat_id, "Too many requests. Please wait a minute before trying again.", link["user_id"])
            return
        account = self.store.one("SELECT id,email FROM users WHERE id=?", (link["user_id"],))
        if not account:
            return
        conversation = self.store.secret(account["id"], "telegram_conversation")
        if conversation and not self.store.one(
            "SELECT id FROM conversations WHERE id=? AND user_id=?", (conversation, account["id"])
        ):
            conversation = None
        conversation = self.store.conversation(account["id"], conversation, "Telegram conversation")
        self.store.save_secret(account["id"], "telegram_conversation", conversation)
        reply = await collect_answer(account, conversation, text)
        await self.deliver(
            chat_id, reply or "The assistant could not complete this reply. Please try again.", account["id"]
        )
