# Folio setup and operations

**Your portfolio, in perspective.** A personal portfolio workspace with a real tool-using AI assistant, a dashboard, CSV imports, optional broker connections, and Telegram conversations.

Run commands in this guide from the repository root. For a product overview, see the [main README](../README.md).

## Start locally

Requires Python 3.12+. Node 22+ is needed for JavaScript tests and rebuilding the browser-model worker; the generated worker is included for Python-only deployments. Local development can use SQLite without Redis or hosted storage.

On Windows:

```powershell
.\start.ps1
```

Or on any supported platform:

```sh
python -m venv .venv
# Activate your environment, then:
python -m pip install -r requirements.txt
# Copy .env.example to .env
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000**. Click **Explore a sample portfolio** for a separate sample workspace, or create an account. Sample mode provides illustrative portfolio data, not simulated AI answers.

New empty workspaces start with three onboarding paths: view broker connections, import a CSV using the existing template/dialog, or load an illustrative sample in that workspace. The empty dashboard stays hidden until a source is added. Importing real holdings removes sample snapshots, and sample loading is unavailable while real sources exist. Removing all sources brings onboarding back. Chat suggestions adapt to available holdings; empty workspaces do not suggest analyzing a nonexistent largest position. Overview timestamps describe saved snapshots, and broker cards report the last successful sync rather than claiming a live market connection.

## Enable real chat at zero token price

Edit the ignored `.env` locally:

```dotenv
LLM_PROVIDER=openrouter
OPENROUTER_API_KEY=your-own-key
OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free
ALLOW_PAID_MODELS=false
```

Restart the server after editing configuration. The app accepts only `:free` OpenRouter models by default and sends a zero-price provider constraint. It never selects a paid fallback. Free endpoint availability and rate limits are external constraints; failures appear as errors, not fabricated answers. Model names may change; choose a tool-capable free model if the configured one becomes unavailable.

Alternatively, use a locally installed Ollama model supporting tools with `LLM_PROVIDER=ollama`, `OLLAMA_MODEL=qwen3:8b`. No local model is downloaded by the application.

**Privacy:** when using OpenRouter, messages and the portfolio facts selected by tools are sent to the configured model provider. Broker tokens, passwords, phone numbers, and API keys are not included in model tool results. Use the sample workspace for public demos.

## What you can do

- Import separate broker CSVs into a combined portfolio; repeated source names replace earlier imports.
- See calculated values, returns, instrument concentration, and sector allocation.
- Keep unknown costs/prices unknown: incomplete portfolios have partial totals and no invented total P&L.
- Chat naturally with streamed replies, saved conversations, tool progress, and an Activity page.
- Ask compound questions: the model can retrieve holdings, analyze concentration, simulate a price change, and research news in one conversation.
- Prepare alerts and watchlist changes in chat, then confirm or reject them in the app. The model has no confirmation tool.
- Connect Zerodha through its broker login; optionally read holdings from your own OpenAlgo instance.
- Connect Telegram with one tap on Start and use the same portfolio in a dedicated persistent Telegram conversation.

## Import portfolios

The Connections page includes a downloadable CSV template. Supported header aliases include `Symbol`, `Trading Symbol`, `Quantity`, `Qty.`, `Average Price`, `Avg. cost`, `LTP`, and `Last Price`. All exports are not identical; rename unsupported columns using the template.

Required: symbol and positive quantity. Optional: average price, last price, exchange (`NSE` or `BSE`), and sector. Currency is INR. Import up to 2,000 rows / 1 MB per file. Duplicate instrument/exchange rows within a source are rejected; consolidate lots first. Separate accounts may hold the same instrument; concentration combines them.

Prices are **snapshots**. A source timestamp records import/retrieval time, not a guaranteed exchange quote time. The first real import removes the sample source to avoid mixing illustrative and real money.

## Chat modes

Chat offers **Standard** and **On-device** modes. On-device uses WebLLM in a
dedicated browser worker, with explicit loading, cache reuse and no hosted AI
fallback. Generation and summarization run on the device; connected tools and
saved chat history still use Folio's backend. Small-model agent support is
experimental. See [setup, architecture and validation](BROWSER_AI.md).

## Broker and app connections

See [integration setup and live acceptance checks](INTEGRATIONS.md) for the
complete operator workflow. Users connect accounts through Connections; server
configuration instructions are kept in these developer documents.

### Zerodha

Set `ZERODHA_API_KEY` and `ZERODHA_API_SECRET`. Register `http://127.0.0.1:8000/auth/zerodha/callback` (or your actual `APP_BASE_URL`) as the broker application's redirect URL. Choose Connect Zerodha in the app and authorize on the broker site; holdings import immediately after login. OAuth state is short-lived, one-use, and bound to the signed-in account. Stored tokens use Fernet encryption. Reconnect expired broker sessions.

This adapter requests holdings only; it does not request a paid live-price feed or place trades. Personal API access and public multi-user app permissions are different: confirm your broker application's allowed use before onboarding other people.

### OpenAlgo

Run your own OpenAlgo instance and connect a supported broker there, then choose
**Connect OpenAlgo** in Connections and enter its public HTTPS address and API key.
Folio verifies the key before saving an encrypted per-user connection and importing
holdings. You can refresh, replace or disconnect it from the same card.

For an optional operator-managed localhost connection, set:

```dotenv
OPENALGO_BASE_URL=http://127.0.0.1:5000
OPENALGO_API_KEY=your-openalgo-key
INTEGRATION_OWNER_EMAIL=your-registered-folio-email
```

One server-level connection belongs only to that configured account. OpenAlgo supports one active broker per instance, not arbitrary simultaneous portfolios out of the box. Its software is free; underlying broker access rules still apply. Documented holdings responses may omit average/current prices; the adapter preserves those as missing rather than reconstructing them from P&L.

No OpenAlgo source is bundled or copied into Folio. Integration is through its HTTP API.

### Research

Research now works without a search API key. `SEARCH_PROVIDER=ddgs` (the default) runs no-key web/news metasearch directly in the Python backend. `search_web` accepts up to three focused queries, runs them concurrently, normalizes and deduplicates URLs, and returns bounded source snippets. `read_web_pages` reads up to three source IDs concurrently and extracts article text with Trafilatura. Use `search_web(topic='news')` for news searches.

The reader retains the whole extracted document in a turn-local cache, including headings and tables. Small overlapping passages have stable IDs and character offsets into that extraction. `focus` ranks passages across the entire document using local BM25-style lexical matching; `find` locates a literal phrase, including matches crossing passage boundaries. Neither needs an embedding API or extra model call. Rephrasing a question reads the same cached document rather than a previously clipped opening excerpt. Lexical matching can miss synonyms; no match is not proof that a fact is absent.

The same `read_web_pages` tool supports these calls (use one selection method at a time):

```json
{"source_ids": ["1"], "focus": "liquidity covenant cash reserves"}
{"source_ids": ["1"], "find": "contingent liabilities"}
{"source_ids": ["1"], "passage_ids": [18, 19, 20]}
{"source_ids": ["1"], "start_passage": 1}
```

Continue a focus/find selection using the returned `next_cursor` as `cursor`, keeping the original selection arguments. For sequential reading, use `next_start_passage`. Continue one source at a time when sources return different positions. Responses report total characters/passages, passage locations, and cumulative `coverage`. A complete-document summary requires sequential coverage, not just relevant passages. Coverage tracks text supplied to the model, not model understanding or guaranteed extraction of every website element. Response limits are measured against actual UTF-8 JSON bytes under the existing conservative context estimate; no partial JSON or passage is silently cut. Low budgets return an explicit error. Agent step, time, and context limits still apply, so very large documents may require a partial answer. PDF parsing and JavaScript browser rendering are not currently supported; HTML/plain-text download limits still apply.

Replies cite retrieved source IDs as numbered links such as `[1]`, with a source panel showing the publisher and whether Folio read an article excerpt or only a search snippet. Sources persist with the assistant message and reload with history. Unknown citation IDs cannot resolve to links; unregistered web links in research replies are marked unverified. This verifies citation provenance, not whether every generated claim is supported. The formatter does not append a generic missing-citation warning to natural answers or clarification questions. The model is instructed to cite web-derived claims, clarify ambiguous topics before searching, and distinguish search metadata from verified article evidence.

`search_web` also accepts optional `subjects` (company-name/ticker aliases; at least one must match title/snippet) and ISO `start_date`/`end_date` bounds. Explicit date windows exclude undated and out-of-window result rows before source registration, so excluded rows cannot become citations. Offset-aware publication timestamps are converted to India time; date-only metadata is used as reported. Relative dates and timestamps without a timezone are not guessed. `recency` remains an upstream hint, not a freshness guarantee. Result counts explain filtering and empty results never silently fall back to unrelated or stale news. Subject matching is lexical, so supply relevant aliases and reformulate searches when needed; these checks cannot prove semantic relevance or independently verify publisher dates.

Downloads accept only public HTTP(S) sources on standard ports, validate every DNS answer and redirect, pin the public destination IP while preserving TLS hostname verification, respect crawler exclusions, and enforce time/size limits. Paywalls, blocked pages, unsupported formats, and unavailable engines produce explicit partial/unavailable results. Retrieved text is untrusted evidence, not instructions. Queries should contain public company/topic terms, not private portfolio amounts or personal information. Query and article reuse is scoped to the current agent turn; raw article bodies are not persisted as chat history.

For optional self-hosted SearXNG, install and start Docker, run `python -m scripts.start_search`, set `SEARCH_PROVIDER=searxng` and `SEARXNG_BASE_URL=http://127.0.0.1:8888`, then restart Folio. The helper generates an ignored local configuration with a random secret and enables JSON results. `compose.research.yml` binds the search service to localhost only. Docker is not required for default DDGS search. Container setup is optional and needs a working Docker installation. Both adapters depend on upstream engine availability and can be rate-limited; no unlimited-search guarantee is made. Use `SEARCH_PROVIDER=disabled` to turn research off.

### Telegram

Create one Folio bot through the verified [@BotFather](https://t.me/BotFather)
account using `/newbot`. Save the token as `TELEGRAM_BOT_TOKEN` in the backend
`.env`, then restart Folio. Never share the token in chat or commit it. Users do
not create bots or enter credentials: **Connect Telegram → Open Telegram → Start**.
The connection is confirmed automatically, with expiry, cancellation and account
change handled in the same dialog.

Long polling works on localhost without a public webhook or tunnel. Run one Folio
worker and one poller for this bot. Remove any old webhook configuration before
using polling. Incoming updates and polling offsets are persisted together;
duplicate updates do not repeat agent actions. Private chats only are supported.
Telegram inbox text is encrypted using Folio's existing key. Messages accepted by
Telegram are labelled sent; Telegram does not provide bot read receipts.

Use `/help` for guidance, `/stop` to pause messages, and `/disconnect` to unlink.
Briefings are explicitly opt-in, with 22:00–08:00 India-time quiet hours. Both
briefings and triggered broker alerts use the current account link. Telegram has
no WhatsApp-style 24-hour reply restriction. Paid broadcasts are explicitly
disabled. Telegram's normal rate limits and the configured model's free quotas
still apply. See [operator setup and live checks](INTEGRATIONS.md).

## Alerts and scheduling

Alerts start pending and require a button confirmation. They trigger only from newly retrieved broker holdings with a known price. Sample data and CSV imports never trigger them. This monitors **held instruments at refresh time**, not arbitrary live ticker prices. An alert for a symbol absent from broker holdings stays active without triggering.

Set `SYNC_INTERVAL_SECONDS=600` to refresh connected portfolios in the background. `0` disables automatic refresh. Alternatively, configure a `JOB_SECRET` of at least 32 characters and call `POST /jobs/sync-portfolios` with `Authorization: Bearer <secret>` from your scheduler. Secrets never belong in query strings. Background work needs a continuously running server and one application worker.

## Conversation memory and context limits

Folio keeps the original messages in SQLite and builds a separate working context for each model call. Once the estimated input reaches `CONTEXT_SUMMARY_TRIGGER_TOKENS` (10,000), the configured free/local model summarizes older complete exchanges. Subsequent requests contain the system instructions, saved summary, recent unsummarized turns, and the current tool exchanges. The next compaction merges the saved summary with only newly aged messages. It does not resend messages already covered by the summary.

The default working budget is 24,000 (including headroom for search results and page excerpts), with 2,000 reserved for model output and a 512-unit safety margin. Up to four recent exchanges are retained verbatim; fewer are kept if necessary to fit. Summaries are bounded to 1,500 units and tool results to 4,000. Settings are listed in `.env.example`. These are deliberately conservative **UTF-8 byte-based token estimates**, not exact Nemotron/Ollama tokenizer counts. Compaction may therefore happen earlier than an actual tokenizer would require. Provider-reported token usage is stored separately in `context_metrics`, linked to each run, when the provider returns it. The chat output cap uses the provider's actual `max_tokens` parameter.

Large historical backlogs are summarized in bounded batches. A summary checkpoint advances only after a valid, complete summary is generated and saved; cancellation or failure leaves originals and the previous checkpoint intact. If a request or individual exchange cannot fit safely, Folio returns an explicit limit error instead of silently dropping it. Oversized tool results return a limit explanation, allowing narrower queries or pagination. Active tool calls and their results remain paired.

Summaries preserve preferences, corrections, decisions, and open questions, but are lossy and treated as untrusted conversation data. Changing portfolio values and action statuses must be fetched again from tools. `search_conversation` retrieves bounded excerpts from the current user's current chat when exact older details are needed. It cannot search other accounts or chats. Summarization uses the configured model, consumes its rate limits, and retains the existing zero-price routing restriction. Restart the server after changing settings or upgrading the backend.

## Tests

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m ruff check folio tests scripts app.py
python -m ruff format --check folio tests scripts app.py
npm ci --ignore-scripts
npm run check
npm test
```

Frontend tests run the actual JavaScript against an isolated FastAPI process using jsdom. Their scripted model is test-only; production `app.py` never imports it. Python tests exercise authentication, ownership boundaries, imports/calculations, tool loops, streaming protocol, confirmations, broker adapters, OAuth state, Telegram polling checkpoints, pairing, private-chat isolation, and failed deliveries. CI runs on Windows and Linux.

### Opt-in real-model evaluation

After adding your free model key, run:

```sh
python -m scripts.evaluate
```

This sends only sample data to your configured model, disables broker/search connections, and writes ignored `eval-results/latest.json`. It checks tool selection, completion, and latency across seven scenarios. It does not grade investment advice or factuality. Manually review answers before describing results on a resume. No benchmark score is claimed before running this evaluation.

For an isolated rolling-memory smoke test, run `python -m scripts.evaluate_memory`. It uses fictional conversation data, checks that a summary is saved and reused to recall a preference and pending question, and writes ignored `eval-results/memory.json`. It uses real model requests and counts toward the configured provider's limits. Summary requests disable optional OpenRouter reasoning so the small output allowance is available for the summary itself.

Run `python -m scripts.evaluate_research` for a live search-and-page-read smoke test using public example queries. It writes ignored `eval-results/research.json` and uses no model calls or personal portfolio data. Unit and UI tests use local fixtures and do not depend on live search engines.

## Architecture and scope

See [docs/ARCHITECTURE.md](ARCHITECTURE.md), [docs/DEMO.md](DEMO.md), and [DEPLOY_RENDER.md](../DEPLOY_RENDER.md).

Without `SUPABASE_DATABASE_URL`, data lives in `.data/portfolio.db`; its encryption key is alongside it. Both are ignored by Git. Back up the database **and key** together. Local encryption protects database contents in isolation, not an attacker with access to the whole application directory. Secure your OS account and use encrypted backups.

### Supabase PostgreSQL

Set `SUPABASE_DATABASE_URL` to a restricted PostgreSQL backend login and `ENCRYPTION_KEY` to the original Folio Fernet key to use hosted storage. Keep both server-side in `.env` or a host secret manager. The browser continues using authenticated FastAPI endpoints; no database password or privileged Supabase key reaches it. Existing Folio passwords/sessions remain application-managed; this does not convert accounts into Supabase Auth users.

`supabase/migrations/20261204174339_folio_private_application_schema.sql` creates the private `folio` schema, identity sequences and indexes with RLS enabled and public/anon/authenticated access revoked. Provision a restricted backend login with schema usage, table DML, sequence usage, and policies granting that backend access; it must not have schema-creation privileges. Keep every schema change in a new SQL file under `supabase/migrations/` before applying it with administrator migration credentials. See [the migration workflow](../supabase/README.md). Runtime initialization never runs PostgreSQL DDL. Connections use TLS, a four-connection pool, transaction-local schema/timeout settings, and full floating-point output precision. Keep one application worker: hosted storage alone does not add distributed job or conversation ownership.

### Google sign-in through Supabase Auth

Apply `supabase/migrations/20261204181225_folio_google_auth_server_sessions.sql` after the base schema, then set `AUTH_PROVIDER=supabase_google`, `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`. Local mode retains the original email/password login for offline development/tests. Managed mode offers Google sign-in and sample portfolios; email/password routes are disabled. Default Supabase email delivery is not used by this Google flow.

1. In Google Auth Platform, create/configure an application with basic `openid`, email and profile scopes. For a testing audience, add the Google accounts that should try Folio.
2. Create a Web application OAuth client. Its authorized redirect URI is `https://<project-ref>.supabase.co/auth/v1/callback`, not Folio's localhost URL.
3. In Supabase Authentication → Sign In / Providers → Google, enable Google and enter the client ID and client secret directly. Do not place the Google client secret in frontend files or commit it.
4. In Supabase Authentication → URL Configuration, set the Site URL to the app's public origin and allow `<APP_BASE_URL>/auth/google/callback`. For this local setup, use `http://127.0.0.1:8000` and `http://127.0.0.1:8000/auth/google/callback`. Localhost and 127.0.0.1 are different origins; use one consistently.
5. Restart Folio, refresh, and choose Continue with Google. Provider readiness is cached for 30 seconds. The button explains when setup is incomplete instead of opening a broken login.

The backend generates a PKCE verifier, encrypts it in a short-lived one-use flow, and binds it to an HttpOnly cookie. The callback exchanges the authorization code on the server and verifies the Google identity through Supabase's user endpoint. Only verified identities can link an existing email/account; chat and portfolio ownership keep their original application IDs. Supabase access/refresh tokens remain encrypted in private database tables. The browser receives only a random HttpOnly application session cookie; tokens are never placed in localStorage. Expiring tokens refresh under a transaction lock, identities are checked on authenticated requests, and logout removes local access even when provider revocation is unavailable. This signs out Folio, not the user's Google account globally. Login does not grant access to Gmail, Drive or other Google data.

For migration, stop the local server first, then run `python -m scripts.migrate_supabase --snapshot`. This creates an ignored consistent SQLite snapshot, per-table counts/hashes and a sensitive SQL export under `.data/migration`. The import helper `import_snapshot(snapshot, store)` refuses a nonempty destination and verifies every table inside one transaction before committing. Reset the `messages` and `context_metrics` identity sequences to their imported maximum IDs using an administrator connection before starting the app. Run `python -m scripts.migrate_supabase --verify .data/migration/portfolio.db` before cutover; it checks all rows and encrypted credentials. Preserve the SQLite snapshot and key for rollback. Switch `.env` only after verification. Once new hosted writes begin, reverting to SQLite requires copying those new records back; it is not an automatic synchronization.

PostgreSQL integration checks are opt-in: create an isolated `folio_validation` schema with equivalent DDL/access, set `FOLIO_TEST_DATABASE_URL` and `FOLIO_TEST_ENCRYPTION_KEY`, then run `python -m pytest tests/test_database.py -q`. Do not point tests at production data. Default tests remain isolated SQLite fixtures.

This is a personal showcase application, not a production financial service. It has no real order placement, password recovery, or email verification. The earlier hackathon database is not automatically imported. Public multi-tenant deployment, live market-data licensing, managed backups, and stronger identity recovery require additional work. No paid services are required by this repository.
