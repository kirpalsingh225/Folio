import asyncio
import hashlib
import hmac
import json
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from folio.agent import Agent, ModelError
from folio.observability import Observability, RequestLoggingMiddleware
from folio import observability as obs
from folio.auth import GoogleAuth
from folio.database import INTEGRITY_ERRORS
from folio.device_chat import MODELS, MODEL_IDS, BrowserModel, drive_browser_agent, receive_packet
from folio.integrations import IntegrationError, openalgo_holdings, openalgo_url
from folio.telegram import Telegram, TelegramError
from folio.models import (
    ClientTelemetry,
    AlertInput,
    ChatRequest,
    Credentials,
    ImportRequest,
    MessageFeedback,
    OpenAlgoConnection,
)
from folio.portfolio import overview, parse_csv, sample_holdings
from folio.settings import Settings, get_settings
from folio.store import Store, now, token_hash, uid
from folio.tools import Tools

STATIC = Path(__file__).parent / "static"
# Accept existing sessions and cached clients across the product rename.
LEGACY_SESSION_COOKIE = "ping_session"
LEGACY_REQUEST_HEADER = "x-portfolioping"


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return f"{salt}:{digest}"


def create_app(settings: Settings | None = None, model=None) -> FastAPI:
    settings = settings or get_settings()
    store = Store(
        settings.database_path,
        settings.supabase_database_url.get_secret_value(),
        settings.encryption_key.get_secret_value(),
        settings.database_schema,
    )
    telemetry = Observability(settings)
    agent = Agent(store, settings, model, observability=telemetry)
    google_auth = GoogleAuth(store, settings)
    telegram = Telegram(store, settings)
    if not store.postgres:
        with store.db() as db:
            db.executescript("""
        CREATE TABLE IF NOT EXISTS limits(key TEXT PRIMARY KEY,count INTEGER,reset REAL);
        """)

    def rate(key: str, count=30, window=60):
        with store.db() as db:
            db.begin_write()
            row = db.execute("SELECT * FROM limits WHERE key=?", (key,)).fetchone()
            if row and row["reset"] > time.time() and row["count"] >= count:
                raise HTTPException(429, "Too many requests. Please wait and try again.")
            if not row or row["reset"] <= time.time():
                db.execute(
                    "INSERT INTO limits VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET count=excluded.count,reset=excluded.reset",
                    (key, 1, time.time() + window),
                )
            else:
                db.execute("UPDATE limits SET count=count+1 WHERE key=?", (key,))
            db.execute("DELETE FROM limits WHERE reset<?", (time.time() - 3600,))

    async def collect_answer(user, conversation, text):
        parts = []
        sources = []
        async for event in agent.run(user["id"], user["email"], conversation, text):
            if event["type"] == "delta":
                parts.append(event["text"])
            if event["type"] == "error":
                parts.append("\n" + event["message"])
            if event["type"] == "sources":
                sources = event.get("sources", [])
        answer = "".join(parts)
        if sources:
            answer += "\n\nSources\n" + "\n".join(f"[{s['id']}] {s['url']}" for s in sources)
        return answer

    async def tick():
        await telegram.process(collect_answer, rate)
        pref = store.one(
            "SELECT l.*,u.email FROM telegram_links l JOIN users u ON u.id=l.user_id WHERE l.briefing=1 AND l.enabled=1 AND l.next_briefing<? LIMIT 1",
            (time.time(),),
        )
        local_hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
        if pref and 8 <= local_hour < 22:
            store.execute(
                "UPDATE telegram_links SET next_briefing=? WHERE user_id=?", (time.time() + 86400, pref["user_id"])
            )
            conversation = store.conversation(pref["user_id"], None, "Daily portfolio briefing")
            reply = await collect_answer(
                {"id": pref["user_id"], "email": pref["email"]},
                conversation,
                "Give me a short portfolio briefing using my snapshot. State its freshness and main concentrations. Do not change anything. Research news only if search is available.",
            )
            await telegram.deliver(pref["chat_id"], reply, pref["user_id"])

    async def worker():
        last_sync = time.monotonic()
        while True:
            try:
                await tick()
                interval = settings.sync_interval_seconds
                if interval and time.monotonic() - last_sync >= max(interval, 60):
                    last_sync = time.monotonic()
                    accounts = store.all(
                        "SELECT DISTINCT u.id,u.email FROM users u JOIN connections c ON c.user_id=u.id WHERE c.provider IN ('zerodha','openalgo')"
                    )
                    owner = store.one(
                        "SELECT id,email FROM users WHERE email=?", (settings.integration_owner_email.lower(),)
                    )
                    if owner and settings.openalgo_api_key and owner not in accounts:
                        accounts.append(owner)
                    for account in accounts:
                        tools = Tools(store, settings, account["id"], account["email"])
                        providers = ["zerodha"] if store.secret(account["id"], "zerodha") else []
                        if store.secret(account["id"], "openalgo") or (
                            account["email"] == settings.integration_owner_email.lower() and settings.openalgo_api_key
                        ):
                            providers.append("openalgo")
                        for provider in providers:
                            try:
                                result = await tools.sync(provider)
                                link = store.one(
                                    "SELECT chat_id FROM telegram_links WHERE user_id=? AND enabled=1", (account["id"],)
                                )
                                if link and result.get("triggered_alerts"):
                                    await telegram.deliver(
                                        link["chat_id"],
                                        "Folio price alerts\n" + "\n".join(result["triggered_alerts"]),
                                        account["id"],
                                    )
                            except Exception as exc:
                                with obs.bind(telemetry):
                                    obs.exception("app", "broker.refresh_failed", exc, name=provider)
                                store.execute(
                                    "INSERT INTO runs VALUES(?,?,?,?,?,?)",
                                    (
                                        uid(),
                                        account["id"],
                                        None,
                                        "failed",
                                        json.dumps([{"name": f"sync_{provider}", "status": "error"}]),
                                        now(),
                                    ),
                                )
            except Exception as exc:
                # One failed delivery must not kill the worker.
                with obs.bind(telemetry):
                    obs.exception("app", "background.failed", exc)
            await asyncio.sleep(2)

    @asynccontextmanager
    async def lifespan(app):
        # Only a persistent, exclusive host may repair abandoned background work.
        # A serverless cold start can overlap another deployment using the same DB.
        if settings.startup_recovery_enabled:
            telegram.recover()
            store.execute("UPDATE runs SET status='interrupted' WHERE status='running'")
        tasks = []
        if settings.background_jobs_enabled:
            tasks = [asyncio.create_task(worker()), asyncio.create_task(telegram.poll_loop())]
        await telemetry.start()
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await telemetry.stop()
            store.close()

    app = FastAPI(title="Folio", version="1.0.0", lifespan=lifespan)
    app.state.store, app.state.agent, app.state.settings = store, agent, settings
    app.state.telemetry = telemetry
    app.state.tick = tick
    app.state.telegram = telegram
    device_sessions = set()

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Pydantic includes raw input by default, which may contain credentials.
        return JSONResponse(
            status_code=422,
            content={
                "detail": [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]} for error in exc.errors()]
            },
        )

    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        if request.method in {"POST", "PUT", "DELETE", "PATCH"} and request.url.path.startswith("/api/"):
            if request.headers.get("x-folio") != "1" and request.headers.get(LEGACY_REQUEST_HEADER) != "1":
                return Response("Missing request protection header", status_code=403)
            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") != settings.app_base_url.rstrip("/"):
                return Response("Origin not allowed", status_code=403)
        try:
            declared_length = int(request.headers.get("content-length", "0"))
        except ValueError:
            return Response("Invalid content length", status_code=400)
        if declared_length > 1_100_000:
            return Response("Request is too large", status_code=413)
        if request.method in {"POST", "PUT", "PATCH"}:
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 1_100_000:
                    return Response("Request is too large", status_code=413)
            request._body = bytes(body)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self' https://huggingface.co https://*.huggingface.co https://*.hf.co https://raw.githubusercontent.com "
            + settings.app_base_url.replace("https://", "wss://").replace("http://", "ws://")
            + "; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def user(request: Request):
        token = request.cookies.get("folio_session") or request.cookies.get(LEGACY_SESSION_COOKIE, "")
        account = store.one(
            "SELECT u.id,u.email FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?",
            (token_hash(token), time.time()),
        )
        if not account:
            raise HTTPException(401, "Sign in to continue")
        google_auth.validate_session(token_hash(token))
        return account

    def session(response: Response, account: dict):
        token = secrets.token_urlsafe(32)
        store.execute("INSERT INTO sessions VALUES(?,?,?)", (token_hash(token), account["id"], time.time() + 7 * 86400))
        response.set_cookie(
            "folio_session",
            token,
            httponly=True,
            secure=settings.app_env == "production",
            samesite="lax",
            max_age=7 * 86400,
        )
        return account

    @app.get("/health")
    def health():
        return {"status": "ok", "version": "1.0.0"}

    @app.post("/jobs/sync-portfolios")
    async def scheduled_sync(request: Request):
        if len(settings.job_secret) < 32 or not hmac.compare_digest(
            request.headers.get("authorization", ""), "Bearer " + settings.job_secret
        ):
            raise HTTPException(403, "Invalid job authorization")
        accounts = store.all(
            "SELECT DISTINCT u.id,u.email FROM users u JOIN connections c ON c.user_id=u.id WHERE c.provider IN ('zerodha','openalgo')"
        )
        owner = store.one("SELECT id,email FROM users WHERE email=?", (settings.integration_owner_email.lower(),))
        if owner and settings.openalgo_api_key and owner not in accounts:
            accounts.append(owner)
        results = []
        for account in accounts:
            tools = Tools(store, settings, account["id"], account["email"])
            providers = ["zerodha"] if store.secret(account["id"], "zerodha") else []
            if store.secret(account["id"], "openalgo") or (
                account["email"] == settings.integration_owner_email.lower() and settings.openalgo_api_key
            ):
                providers.append("openalgo")
            for provider in providers:
                try:
                    result = await tools.sync(provider)
                    results.append({"provider": provider, "status": result.get("status", "failed")})
                    link = store.one(
                        "SELECT chat_id FROM telegram_links WHERE user_id=? AND enabled=1", (account["id"],)
                    )
                    if link and result.get("triggered_alerts"):
                        await telegram.deliver(
                            link["chat_id"],
                            "Folio price alerts\n" + "\n".join(result["triggered_alerts"]),
                            account["id"],
                        )
                except Exception:
                    results.append({"provider": provider, "status": "failed"})
        return {"results": results}

    @app.get("/api/auth/config")
    def auth_config():
        return google_auth.config()

    @app.post("/api/auth/google")
    def google_start(request: Request, response: Response):
        rate("google:" + request.client.host, 12, 600)
        flow, url = google_auth.start()
        response.set_cookie(
            "folio_login", flow, httponly=True, secure=settings.app_env == "production", samesite="lax", max_age=600
        )
        return {"url": url}

    @app.get("/auth/google/callback")
    def google_callback(request: Request, code: str = "", error: str = ""):
        response = RedirectResponse("/#overview", status_code=303)
        try:
            if error:
                raise HTTPException(400, "Google sign-in was cancelled.")
            token = google_auth.complete(request.cookies.get("folio_login", ""), code)
            response.set_cookie(
                "folio_session",
                token,
                httponly=True,
                secure=settings.app_env == "production",
                samesite="lax",
                max_age=7 * 86400,
            )
        except HTTPException:
            response = RedirectResponse("/?auth_error=google_signin_failed", status_code=303)
        response.delete_cookie("folio_login")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.post("/api/auth/register")
    def register(body: Credentials, request: Request, response: Response):
        if google_auth.enabled:
            raise HTTPException(400, "Use Continue with Google to create your account.")
        rate("auth:" + request.client.host, 12, 600)
        identifier = uid()
        try:
            store.execute(
                "INSERT INTO users VALUES(?,?,?,?)", (identifier, body.email, password_hash(body.password), now())
            )
        except INTEGRITY_ERRORS:
            raise HTTPException(409, "An account with this email already exists") from None
        return session(response, {"id": identifier, "email": body.email})

    @app.post("/api/auth/login")
    def login(body: Credentials, request: Request, response: Response):
        if google_auth.enabled:
            raise HTTPException(400, "Use Continue with Google to sign in.")
        rate("auth:" + request.client.host, 12, 600)
        account = store.one("SELECT * FROM users WHERE email=?", (body.email,))
        stored = account["password"] if account and account["password"] else password_hash("unused-password")
        candidate = password_hash(body.password, stored.split(":")[0])
        if not account or not account["password"] or not hmac.compare_digest(candidate, stored):
            raise HTTPException(401, "Email or password is incorrect")
        return session(response, {"id": account["id"], "email": account["email"]})

    @app.post("/api/auth/demo")
    def demo(request: Request, response: Response):
        rate("demo:" + request.client.host, 10, 600)
        identifier = uid()
        email = f"demo-{identifier[:8]}@sample.local"
        store.execute("INSERT INTO users VALUES(?,?,?,?)", (identifier, email, "", now()))
        store.save_snapshot(identifier, "sample", "Sample portfolio", sample_holdings())
        return session(response, {"id": identifier, "email": email})

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        for cookie in ("folio_session", LEGACY_SESSION_COOKIE):
            token = request.cookies.get(cookie)
            if token:
                try:
                    google_auth.logout(token_hash(token))
                except HTTPException:
                    pass  # The local session is always removed, even if provider revocation fails.
            response.delete_cookie(cookie)
        return {"status": "signed_out"}

    @app.get("/api/me")
    def me(account=Depends(user)):
        return account

    @app.get("/api/portfolio")
    def portfolio(account=Depends(user)):
        return overview(store.snapshots(account["id"]))

    @app.post("/api/portfolio/sample")
    def sample(account=Depends(user)):
        if any(s["source"] != "sample" for s in store.snapshots(account["id"])):
            raise HTTPException(409, "Remove your imported or connected sources before loading sample data")
        store.save_snapshot(account["id"], "sample", "Sample portfolio", sample_holdings())
        return {"status": "loaded"}

    @app.post("/api/portfolio/import")
    def import_csv(body: ImportRequest, account=Depends(user)):
        try:
            rows = parse_csv(body.csv)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        source = "csv:" + body.name.strip().lower()
        store.save_snapshot(account["id"], source, body.name.strip(), rows)
        return {"status": "imported", "count": len(rows), "source": source}

    @app.delete("/api/portfolio/sources/{identifier}")
    def remove_source(identifier: str, account=Depends(user)):
        store.execute("DELETE FROM snapshots WHERE id=? AND user_id=?", (identifier, account["id"]))
        return {"status": "removed"}

    @app.get("/api/conversations")
    def conversations(account=Depends(user)):
        return store.all(
            "SELECT id,title,created FROM conversations WHERE user_id=? ORDER BY created DESC LIMIT 100",
            (account["id"],),
        )

    @app.get("/api/conversations/{identifier}")
    def history(identifier: str, account=Depends(user)):
        if not store.one("SELECT id FROM conversations WHERE id=? AND user_id=?", (identifier, account["id"])):
            raise HTTPException(404, "Conversation not found")
        rows = store.all(
            "SELECT id,role,content,created,sources,feedback FROM messages WHERE conversation_id=? ORDER BY id",
            (identifier,),
        )
        for row in rows:
            row["sources"] = json.loads(row["sources"])
        return rows

    @app.post("/api/messages/{identifier}/feedback")
    def message_feedback(identifier: int, body: MessageFeedback, account=Depends(user)):
        with store.db() as db:
            changed = db.execute(
                "UPDATE messages SET feedback=? WHERE id=? AND role='assistant' "
                "AND conversation_id IN (SELECT id FROM conversations WHERE user_id=?)",
                (body.rating, identifier, account["id"]),
            ).rowcount
            if not changed:
                raise HTTPException(404, "Response not found")
        return {"rating": body.rating}

    @app.post("/api/chat")
    async def chat(body: ChatRequest, account=Depends(user)):
        rate("chat:" + account["id"], 20, 60)
        if not body.message.strip():
            raise HTTPException(422, "Enter a message")
        try:
            conversation = store.conversation(account["id"], body.conversation_id, body.message)
        except ValueError:
            raise HTTPException(404, "Conversation not found") from None

        async def stream():
            async for event in agent.run(account["id"], account["email"], conversation, body.message):
                yield "data: " + json.dumps(event) + "\n\n"

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"}
        )

    @app.post("/api/telemetry/client")
    def client_telemetry(body: ClientTelemetry, account=Depends(user)):
        rate("client-telemetry:" + account["id"], 20, 60)
        if body.run_id and not store.one("SELECT id FROM runs WHERE id=? AND user_id=?", (body.run_id, account["id"])):
            raise HTTPException(404, "Run not found")
        telemetry.emit(
            "app",
            body.event,
            "warning",
            error_type=body.error_type,
            phase=body.stage,
            request_id=body.request_id,
            run_id=body.run_id,
        )
        return {"status": "recorded"}

    @app.get("/api/activity")
    def activity(account=Depends(user)):
        rows = store.all(
            "SELECT id,conversation_id,status,events,created FROM runs WHERE user_id=? ORDER BY created DESC LIMIT 50",
            (account["id"],),
        )
        for row in rows:
            row["events"] = json.loads(row["events"])
        return rows

    @app.get("/api/chat/device/config")
    def device_config(account=Depends(user)):
        return {
            "models": MODELS,
            "privacy": "Model generation and summaries run on your device. Folio still receives chat history and tool requests. No hosted AI fallback is used.",
        }

    @app.websocket("/api/chat/device")
    async def device_chat(socket: WebSocket):
        if socket.headers.get("origin", "").rstrip("/") != settings.app_base_url.rstrip("/"):
            await socket.close(code=4403)
            return
        try:
            account = await asyncio.to_thread(user, socket)
            rate("device-chat:" + account["id"], 20, 60)
        except HTTPException:
            await socket.close(code=4401)
            return
        if account["id"] in device_sessions:
            await socket.close(code=4409)
            return
        device_sessions.add(account["id"])
        try:
            await socket.accept()
            first = await asyncio.wait_for(receive_packet(socket), timeout=10)
            model_id = first.pop("model_id", "")
            if model_id not in MODEL_IDS:
                raise ValueError("Unsupported on-device model.")
            body = ChatRequest.model_validate(first)
            if not body.message.strip():
                raise ValueError("Enter a message.")
            conversation = store.conversation(account["id"], body.conversation_id, body.message)
            local_settings = settings.model_copy(
                update={
                    "model_max_output_tokens": 1024,
                    "context_tool_result_tokens": 3000,
                    "context_budget_tokens": 20000,
                    "context_summary_trigger_tokens": 14000,
                    "context_summary_tokens": 768,
                    "context_recent_turns": 1,
                }
            )
            browser_model = BrowserModel(local_settings, socket, model_id)
            local_agent = Agent(store, local_settings, browser_model, observability=telemetry)
            local_agent.locks = agent.locks
            await drive_browser_agent(socket, local_agent, account, conversation, body.message, browser_model)
        except (ValueError, TimeoutError, ModelError):
            await socket.send_json(
                {
                    "type": "event",
                    "event": {
                        "type": "error",
                        "message": "On-device chat could not start or timed out. Check your model and conversation, then retry.",
                    },
                }
            )
            await socket.send_json({"type": "event", "event": {"type": "done", "status": "failed"}})
        except WebSocketDisconnect:
            pass
        finally:
            device_sessions.discard(account["id"])
            try:
                await socket.close()
            except (RuntimeError, WebSocketDisconnect):
                pass

    @app.get("/api/alerts")
    def alerts(account=Depends(user)):
        return store.all(
            "SELECT id,symbol,exchange,condition,target_price,status,created,triggered FROM alerts WHERE user_id=? ORDER BY created DESC",
            (account["id"],),
        )

    @app.post("/api/alerts")
    async def propose(body: AlertInput, account=Depends(user)):
        return await Tools(store, settings, account["id"], account["email"]).call("propose_alert", body.model_dump())

    @app.post("/api/alerts/{identifier}/confirm")
    def confirm(identifier: str, account=Depends(user)):
        with store.db() as db:
            db.begin_write()
            row = db.execute("SELECT * FROM alerts WHERE id=? AND user_id=?", (identifier, account["id"])).fetchone()
            if not row:
                raise HTTPException(404, "Alert not found")
            if row["status"] != "pending":
                raise HTTPException(409, "This alert is no longer pending")
            db.execute("UPDATE alerts SET status='active' WHERE id=? AND user_id=?", (identifier, account["id"]))
        return {"status": "active"}

    @app.delete("/api/alerts/{identifier}")
    async def cancel(identifier: str, account=Depends(user)):
        if not store.one("SELECT id FROM alerts WHERE id=? AND user_id=?", (identifier, account["id"])):
            raise HTTPException(404, "Alert not found")
        store.execute("UPDATE alerts SET status='cancelled' WHERE id=? AND user_id=?", (identifier, account["id"]))
        return {"status": "cancelled"}

    @app.get("/api/actions")
    def actions(account=Depends(user)):
        rows = store.all(
            "SELECT id,kind,payload,created FROM pending_changes WHERE user_id=? AND status='pending' ORDER BY created DESC",
            (account["id"],),
        )
        for row in rows:
            row["payload"] = json.loads(row["payload"])
        return rows

    @app.post("/api/actions/{identifier}/confirm")
    def confirm_change(identifier: str, account=Depends(user)):
        with store.db() as db:
            db.begin_write()
            row = db.execute(
                "SELECT * FROM pending_changes WHERE id=? AND user_id=?", (identifier, account["id"])
            ).fetchone()
            if not row:
                raise HTTPException(404, "Change not found")
            if row["status"] != "pending":
                raise HTTPException(409, "This change is no longer pending")
            payload = json.loads(row["payload"])
            if row["kind"] == "watchlist":
                if payload["operation"] == "add":
                    db.execute(
                        "INSERT INTO watchlist VALUES(?,?,?) ON CONFLICT(user_id,symbol,exchange) DO NOTHING",
                        (account["id"], payload["symbol"], payload["exchange"]),
                    )
                else:
                    db.execute(
                        "DELETE FROM watchlist WHERE user_id=? AND symbol=? AND exchange=?",
                        (account["id"], payload["symbol"], payload["exchange"]),
                    )
            elif row["kind"] == "cancel_alert":
                db.execute(
                    "UPDATE alerts SET status='cancelled' WHERE user_id=? AND id=?",
                    (account["id"], payload["alert_id"]),
                )
            else:
                raise HTTPException(409, "Unsupported pending change")
            db.execute("UPDATE pending_changes SET status='confirmed' WHERE id=?", (identifier,))
        return {"status": "confirmed"}

    @app.delete("/api/actions/{identifier}")
    def reject_change(identifier: str, account=Depends(user)):
        store.execute(
            "UPDATE pending_changes SET status='rejected' WHERE id=? AND user_id=? AND status='pending'",
            (identifier, account["id"]),
        )
        return {"status": "rejected"}

    @app.get("/api/watchlist")
    def watchlist(account=Depends(user)):
        return store.all("SELECT symbol,exchange FROM watchlist WHERE user_id=? ORDER BY symbol", (account["id"],))

    @app.get("/api/connections")
    async def connections(account=Depends(user)):
        owner = settings.integration_owner_email.lower() == account["email"]
        snapshots = store.snapshots(account["id"])
        last_sync = {row["source"]: row["created"] for row in snapshots}
        link = store.one("SELECT display_name,enabled,briefing FROM telegram_links WHERE user_id=?", (account["id"],))
        ready = False
        if telegram.configured:
            try:
                ready = bool(await telegram.identity()) and not telegram.last_error
            except TelegramError:
                pass
        return {
            "model": {
                "provider": settings.llm_provider,
                "model": settings.ollama_model if settings.llm_provider == "ollama" else settings.openrouter_model,
                "configured": settings.model_ready,
                "notice": "Configuration detected; model availability is verified when you send a message.",
            },
            "zerodha": {
                "configured": bool(settings.zerodha_api_key and settings.zerodha_api_secret)
                and not settings.zerodha_api_key.startswith("dummy-"),
                "connected": bool(store.secret(account["id"], "zerodha")),
                "last_sync": last_sync.get("zerodha"),
            },
            "openalgo": {
                "configured": bool(store.secret(account["id"], "openalgo"))
                or (bool(settings.openalgo_api_key) and owner),
                "connected": bool(store.secret(account["id"], "openalgo")),
                "managed": bool(settings.openalgo_api_key) and owner,
                "last_sync": last_sync.get("openalgo"),
                "notice": "One active broker per OpenAlgo instance; API access is subject to your broker.",
            },
            "telegram": {
                "configured": ready,
                "connected": bool(link and link["enabled"]),
                "account": link["display_name"] if link else None,
                "briefing": bool(link and link["briefing"]),
            },
            "search": {
                "configured": settings.search_provider != "disabled",
                "provider": settings.search_provider,
                "notice": "No-key web research. Availability depends on search engines and publisher access.",
            },
            "sync_interval_seconds": settings.sync_interval_seconds,
        }

    @app.post("/api/connections/{provider}/sync")
    async def sync(provider: str, account=Depends(user)):
        if provider not in {"zerodha", "openalgo"}:
            raise HTTPException(404, "Unknown provider")
        rate("sync:" + account["id"], 6, 60)
        try:
            result = await Tools(store, settings, account["id"], account["email"]).sync(provider)
        except IntegrationError as exc:
            raise HTTPException(502, str(exc)) from None
        if "error" in result:
            raise HTTPException(409, result["error"])
        return result

    @app.post("/api/connections/openalgo")
    async def connect_openalgo(data: OpenAlgoConnection, account=Depends(user)):
        rate("connect-openalgo:" + account["id"], 5, 300)
        try:
            connection = {"base_url": openalgo_url(data.base_url), "api_key": data.api_key}
            rows = await openalgo_holdings(settings, connection)
        except IntegrationError as exc:
            raise HTTPException(422, str(exc)) from None
        # Validate before replacing a working connection or its last good snapshot.
        store.save_secret(account["id"], "openalgo", json.dumps(connection))
        store.save_snapshot(account["id"], "openalgo", "OpenAlgo", rows)
        return {"status": "connected", "holdings": len(rows)}

    @app.delete("/api/connections/openalgo")
    def disconnect_openalgo(account=Depends(user)):
        with store.db() as db:
            db.execute("DELETE FROM connections WHERE user_id=? AND provider='openalgo'", (account["id"],))
            db.execute("DELETE FROM snapshots WHERE user_id=? AND source='openalgo'", (account["id"],))
        return {"status": "disconnected"}

    @app.delete("/api/connections/zerodha")
    async def disconnect(account=Depends(user)):
        token = store.secret(account["id"], "zerodha")
        revoked = False
        if token:
            try:
                async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
                    response = await client.delete(
                        "https://api.kite.trade/session/token",
                        headers={"X-Kite-Version": "3"},
                        params={"api_key": settings.zerodha_api_key, "access_token": token},
                    )
                    response.raise_for_status()
                    revoked = response.json().get("status") == "success"
            except (httpx.HTTPError, ValueError, AttributeError):
                pass
        with store.db() as db:
            db.execute("DELETE FROM connections WHERE user_id=? AND provider='zerodha'", (account["id"],))
            db.execute("DELETE FROM snapshots WHERE user_id=? AND source='zerodha'", (account["id"],))
            db.execute("DELETE FROM oauth_states WHERE user_id=?", (account["id"],))
        return {"status": "disconnected", "broker_session_revoked": revoked}

    @app.post("/api/connections/zerodha/connect")
    def connect(account=Depends(user)):
        if (
            not settings.zerodha_api_key
            or not settings.zerodha_api_secret
            or settings.zerodha_api_key.startswith("dummy-")
        ):
            raise HTTPException(409, "Zerodha sign-in has not been enabled for this Folio installation.")
        state = secrets.token_urlsafe(32)
        store.execute("INSERT INTO oauth_states VALUES(?,?,?)", (token_hash(state), account["id"], time.time() + 600))
        params = {"api_key": settings.zerodha_api_key, "v": "3", "redirect_params": urlencode({"state": state})}
        return {"url": "https://kite.zerodha.com/connect/login?" + urlencode(params)}

    @app.get("/auth/zerodha/callback")
    async def callback(request_token: str, state: str, account=Depends(user)):
        with store.db() as db:
            db.begin_write()
            row = db.execute(
                "SELECT * FROM oauth_states WHERE token=? AND user_id=? AND expires>?",
                (token_hash(state), account["id"], time.time()),
            ).fetchone()
            if not row:
                raise HTTPException(403, "This broker connection has expired or is invalid")
            db.execute("DELETE FROM oauth_states WHERE token=?", (token_hash(state),))
        checksum = hashlib.sha256(
            f"{settings.zerodha_api_key}{request_token}{settings.zerodha_api_secret}".encode()
        ).hexdigest()
        try:
            async with httpx.AsyncClient(timeout=25) as client:
                response = await client.post(
                    "https://api.kite.trade/session/token",
                    headers={"X-Kite-Version": "3"},
                    data={"api_key": settings.zerodha_api_key, "request_token": request_token, "checksum": checksum},
                )
                response.raise_for_status()
                token = response.json()["data"]["access_token"]
                if not isinstance(token, str) or not token:
                    raise ValueError("Missing token")
            store.save_secret(account["id"], "zerodha", token)
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise HTTPException(502, "Broker login failed. Start a new connection from the app.") from None
        status = "connected"
        try:
            await Tools(store, settings, account["id"], account["email"]).sync("zerodha")
        except IntegrationError:
            status = "sync_needed"
        return RedirectResponse(f"/?broker={status}#connections", status_code=303)

    @app.post("/api/connections/telegram/pair")
    async def pair(account=Depends(user)):
        rate("pair:" + account["id"], 5, 300)
        try:
            return await telegram.start_pairing(account["id"])
        except TelegramError:
            raise HTTPException(409, "Telegram is temporarily unavailable. Please try again later.") from None

    @app.get("/api/connections/telegram/pairing/{pairing_id}")
    def pairing_status(pairing_id: str, account=Depends(user)):
        return telegram.pairing_status(account["id"], pairing_id)

    @app.delete("/api/connections/telegram/pairing/{pairing_id}")
    def cancel_pairing(pairing_id: str, account=Depends(user)):
        telegram.cancel_pairing(account["id"], pairing_id)
        return {"status": "cancelled"}

    @app.delete("/api/connections/telegram")
    def unlink(account=Depends(user)):
        telegram.disconnect(account["id"])
        return {"status": "disconnected"}

    @app.post("/api/connections/telegram/briefing")
    def briefing(enabled: bool, account=Depends(user)):
        with store.db() as db:
            db.begin_write()
            link = db.execute(
                "SELECT chat_id FROM telegram_links WHERE user_id=? AND enabled=1", (account["id"],)
            ).fetchone()
            if not link:
                raise HTTPException(409, "Connect Telegram before enabling briefings.")
            db.execute(
                "UPDATE telegram_links SET briefing=?,next_briefing=? WHERE user_id=?",
                (int(enabled), time.time() + 60, account["id"]),
            )
        return {"enabled": enabled}

    @app.get("/api/deliveries")
    def deliveries(account=Depends(user)):
        return store.all(
            "SELECT id,status,created FROM telegram_deliveries WHERE user_id=? ORDER BY created DESC LIMIT 20",
            (account["id"],),
        )

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.add_middleware(RequestLoggingMiddleware, observer=telemetry)
    return app
