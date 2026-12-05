# Folio architecture

```mermaid
flowchart LR
    Web[Web dashboard and streamed chat] --> API[FastAPI and session authorization]
    Telegram[Telegram bot polling] --> Inbox[Durable database inbox]
    Inbox --> Link[One-use account pairing]
    Link --> Agent
    API --> Agent[Model-driven tool loop]
    Agent <--> Model[OpenRouter free model or local Ollama]
    Agent <-->|Authenticated WebSocket| Browser[WebLLM worker: on-device inference]
    Agent --> Tools[Typed account-scoped tools]
    Tools --> Math[Portfolio calculations and scenarios]
    Tools --> Research[Parallel DDGS or SearXNG search + bounded page reading]
    Tools --> Brokers[Zerodha or per-user OpenAlgo]
    Tools --> Pending[Inert proposed changes]
    Pending --> Confirm[User confirmation in web UI]
    Confirm --> DB[(Supabase PostgreSQL or local SQLite)]
    API --> DB
    Math --> DB
```

## Agent execution

1. An authenticated request establishes the account and owns or creates its conversation.
2. A conversation lock prevents overlapping turns within that process. Chat input and recent memory go to the configured model alongside tool schemas.
3. The model streams natural text and/or function calls. The server assembles fragmented tool calls and validates their names and arguments with Pydantic.
4. Tools receive the account identity from the server, never from model-supplied arguments. Unknown tools and invalid parameters return recoverable errors.
5. Results are returned to the model, which decides whether to call another tool or answer. The frontend receives text deltas and tool progress over SSE.
6. Step and wall-clock budgets bound each request. The final answer and tool execution metadata persist; errors and interruptions remain visible.

There is no intent classifier, fixed response template, or synthetic production assistant. Scripted model implementations exist only under tests. `ContextMemory` checks a configurable working budget before every model call. At its threshold it summarizes older complete exchanges, checkpoints the covered message ID, and carries the summary plus recent turns into later requests. Full originals remain in the configured database; a current-chat search tool can retrieve bounded excerpts. Summaries are conversation data, never trusted system instructions or authoritative financial state. Large histories compact in bounded batches; active tool-call/result pairs stay together. Budget estimates conservatively use UTF-8 bytes, with actual provider usage recorded separately in `context_metrics` when available. See [setup](SETUP.md) for defaults, failure handling, and configuration. Tool data is ephemeral within a turn, so subsequent portfolio questions should refresh their evidence.

## Capability and confirmation boundary

The model can read a portfolio, calculate concentration, simulate a holding-price change, search public sources, list saved alerts/watchlists, and refresh an authorized broker connection. It cannot submit orders, execute arbitrary Python, access arbitrary URLs, select another user, or confirm its own proposed writes.

Watchlist changes, alert creation, and model-requested alert cancellations are proposals. The user approves concrete values using authenticated web controls. Confirmation consumes the proposal transactionally; replay and cross-account confirmation are rejected. Direct alert cancellation buttons express a user action without routing through the model.

External news and imported text are untrusted evidence. Prompt instructions help the model interpret it; the server-side tool allowlist, argument validation, account scoping, and confirmation boundary enforce application permissions independently.

Web research keeps two tools: `search_web` and `read_web_pages`. A turn-local `Research` source registry limits reads to discovered sources. After a safe download, `WebDocument` retains the full extracted text (including tables/headings), builds overlapping passages with stable character offsets, and ranks all passages locally for focused retrieval. Literal find, explicit passage IDs, and sequential continuation use the same tool. Only complete passages fitting the serialized response budget are delivered. Cumulative coverage is committed only after a response fits; unread cached text is not evidence supplied to the model. Whole-document summaries must check coverage, and incomplete extraction or execution limits remain explicit. No article bodies or local retrieval indexes persist beyond that turn.

## Data and integrations

- Supabase PostgreSQL or local SQLite holds accounts, hashed sessions, source snapshots, conversations, run metadata, watchlists, alerts, pending changes, broker connections, and the Telegram inbox.
- Passwords use salted scrypt. Sessions are random, stored hashed, and expire after seven days. Production cookies require HTTPS. JSON writes require a custom request header and accepted origin; no permissive CORS is installed.
- Zerodha OAuth state is random, expiring, one-use, and tied to the signed-in user. Tokens are encrypted before storage. Disconnect deletes the local token and source; it does not claim to revoke the broker's upstream session.
- OpenAlgo supports encrypted per-user credentials verified against a public HTTPS instance. An optional server-configured localhost connection is scoped to one explicit owner.
- Portfolio calculations run in application code. Missing prices/costs remain null. Concentration aggregates the same instrument across account sources.
- CSV imports validate the whole file before replacing one source atomically. Live portfolio refresh also replaces only its matching source. Sample data is removed when real data is added.

## Background behavior

One lifespan worker handles Telegram polling, incoming messages, opted-in daily briefings, and optional periodic broker refresh. Polling offsets and encrypted inbox records are persisted together. Incoming provider IDs prevent repeated processing. A crashed in-flight delivery is marked failed because its external outcome may be uncertain; it is not blindly replayed as another agent turn.

Alert checks use newly retrieved broker holdings prices, not a separate live market-data service. Once triggered, the database records the event before optional notification. Notification failures can therefore leave a triggered alert without delivery; the Alerts page remains the authoritative record. This version does not implement an outbound retry queue or guarantee exactly-once delivery.

Run one application process/worker. Multiple replicas need shared durable storage, distributed conversation locks, inbox ownership, and an external task queue before they can safely share this workload.

## Validation boundaries

The deterministic test suite checks orchestration, ownership, calculations, transport shapes, state transitions, pairing, and frontend-to-API behavior. It does not establish real-model answer quality or prove a live broker/Telegram account is authorized. Use the optional real-model evaluator and manually exercise authorized live integrations separately. No live benchmark metrics should be inferred from test doubles.

## Browser inference

Standard chat streams over SSE. On-device chat delegates generation and its separate summarizer call to a WebLLM browser worker over an authenticated WebSocket; the existing Python agent still controls tools, history, confirmations and citations. Model loading is explicit. Tab backgrounding, navigation, Stop, idle and generation limits unload the worker. Connected tool use and database persistence still run on the backend. See [browser AI](BROWSER_AI.md) for resource and validation boundaries.
