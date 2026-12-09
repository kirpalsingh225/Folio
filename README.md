<div align="center">

# Folio

### Your portfolio, in perspective.

A portfolio workspace with a tool-using AI assistant, connected accounts, and conversations that continue on Telegram.

[![Tests](https://github.com/kirpalsingh225/Folio/actions/workflows/tests.yml/badge.svg?branch=feature%2Fkirpal)](https://github.com/kirpalsingh225/Folio/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![WebLLM](https://img.shields.io/badge/WebLLM-On--device_AI-365F50)

[Quick start](#quick-start) · [Architecture](docs/ARCHITECTURE.md) · [Integrations](docs/INTEGRATIONS.md) · [Demo walkthrough](docs/DEMO.md)

</div>

---

## What is Folio?

Folio brings holdings, allocation, research, and portfolio questions into one workspace. Import a CSV or connect a supported broker, then ask questions in plain language. The assistant chooses tools, works with their results, and streams a conversational answer.

Financial calculations run in application code. Changes proposed by the assistant require your confirmation. Research answers link to retrieved sources, and saved conversations retain their history as older exchanges are summarized.

> **Try it without connecting a broker:** open a sample workspace with illustrative holdings. Real AI responses require a configured server model or an explicitly enabled browser model.

## Inside the product

| Capability              | What it does                                                                                                                       |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| **Portfolio workspace** | Combined holdings, source timestamps, allocation, concentration, and returns with explicit handling of missing prices or costs.    |
| **Agentic chat**        | Natural streamed replies, multi-step tool use, saved conversations, feedback, and execution history.                               |
| **Web research**        | Parallel searches, page reading, passage retrieval, and numbered source links. No search API key required for the default adapter. |
| **Connected holdings**  | CSV imports, Zerodha authorization, and per-user OpenAlgo connections.                                                             |
| **Telegram companion**  | Link through the bot's Start flow, chat about your portfolio, and opt into briefings and alert notifications.                      |
| **Confirmed actions**   | Review alert and watchlist proposals before applying them in the app.                                                              |
| **Two inference modes** | Standard server inference or opt-in WebLLM inference on the user's GPU. Browser agent support is experimental.                     |
| **Persistent accounts** | Supabase PostgreSQL and Google sign-in support, with SQLite and local authentication for isolated development.                     |

### Ask questions that need more than a text response

- “Analyze my portfolio concentration.”
- “What would a 10% drop in INFY mean for my portfolio?”
- “Research the latest news about this holding and cite your sources.”
- “Prepare an alert for INFY above ₹1,600.”
- “What did we decide earlier about my watchlist?”

The model selects the tools; these examples are not fixed response paths.

## How it works

```mermaid
flowchart TD
    Web[Web workspace] --> API[FastAPI · authenticated sessions]
    Telegram[Telegram bot] --> Inbox[Durable inbox · account pairing]
    Inbox --> Agent
    API --> Agent[Agent loop · bounded conversation memory]
    Agent <--> Server[Standard · OpenRouter or Ollama]
    Agent <-->|Authenticated WebSocket| Browser[On-device · WebLLM worker]
    Agent --> Tools[Pydantic-validated · account-scoped tools]
    Tools --> Portfolio[Portfolio calculations and scenarios]
    Tools --> Research[Parallel search and page reading]
    Tools --> Brokers[Zerodha and OpenAlgo]
    Tools --> Proposals[Pending changes]
    Proposals --> Approval[User confirmation]
    API --> DB[(Supabase PostgreSQL or local SQLite)]
    Portfolio --> DB
    Approval --> DB
```

### Engineering choices

- **A model-driven agent loop:** no fixed tool-round or overall duration cap; output and working context stay bounded. OpenRouter calls, including summaries, share configurable request pacing across hosts. Failures and interrupted responses remain visible.
- **Conversation memory:** separate summarizer calls compact older exchanges and growing research work before model requests exceed their context budget. Original chat messages remain available for conversation search.
- **Permissions outside the prompt:** authenticated account identity comes from the server. Tool arguments cannot select another user or confirm a proposed action.
- **Research with provenance:** the page reader retains extracted documents within a turn and supports focused passages, literal search, and sequential continuation. Citation IDs resolve only to registered sources.
- **Explicit inference boundaries:** Standard uses the configured server provider. On-device runs generation and summarization in a browser worker, with no automatic cloud fallback.

Folio exposes **13 tools** across portfolio analysis, research, conversation retrieval, watchlists, alerts, broker refresh, and saved-result retrieval. Growing collections return size-aware pages and opaque continuation cursors; the assistant can retrieve more without repeating an operation. See [context and pagination](docs/AGENT_CONTEXT.md), the [tool definitions](folio/tools.py), and [agent implementation](folio/agent.py).

## Quick start

**Requirements:** Python 3.12+. Node 22+ is needed for JavaScript tests and rebuilding the bundled WebLLM worker, not for normal Python-only startup.

### Windows

```powershell
git clone --branch feature/kirpal https://github.com/kirpalsingh225/Folio.git
cd Folio
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

The execution-policy override applies to that PowerShell process. The launcher creates a virtual environment, installs dependencies, and creates `.env` from the example if needed.

### macOS / Linux

```bash
git clone --branch feature/kirpal https://github.com/kirpalsingh225/Folio.git
cd Folio
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open **[localhost:8000](http://127.0.0.1:8000)** and choose **Explore a sample portfolio**, or create a local account. These commands start an isolated SQLite workspace unless hosted storage is configured.

### Enable chat

For Standard mode, configure your ignored `.env`:

```dotenv
LLM_PROVIDER=openrouter
OPENROUTER_API_KEY=your-own-key
OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free
ALLOW_PAID_MODELS=false
```

Restart after configuration changes. The default policy permits only free OpenRouter models and requests zero-price routing; availability and quotas still depend on the provider. A local tool-capable Ollama model is also supported.

For browser inference, select **On-device → Enable on this device** in chat. This explicitly downloads model files and loads the model on a compatible WebGPU GPU. Stop, backgrounding the tab, leaving chat, and idle limits release the worker. Active inference can still cause lag on some hardware.

**On-device does not mean fully local:** chat history and connected tools still pass through Folio's backend. See [browser AI setup and privacy boundaries](docs/BROWSER_AI.md).

## Development workflow

Current development lives on `feature/kirpal`. Push changes there and review them before merging into `main` through a pull request.

## Development and validation

From the repository root, with your Python environment activated:

```bash
python -m pip install -r requirements-dev.txt
npm ci --ignore-scripts
npm run build:device
npm run check
npm test
python -m pytest -q
python -m ruff check folio tests scripts app.py
python -m ruff format --check folio tests scripts app.py
```

The current local suite passes **236 Python tests** with **2 optional PostgreSQL checks skipped**, plus **32 JavaScript tests**. Checks cover portfolio calculations, account isolation, confirmations, conversation memory, research, streaming, Telegram behavior, and browser inference transport/resource cleanup. CI runs on Windows and Linux.

Tests use isolated data and simulated model responses. They verify application behavior, not real-model accuracy or live broker access. The [demo guide](docs/DEMO.md) explains live acceptance checks; optional evaluation scripts record real-model results separately.

## Explore the repository

```text
folio/                 API, agent, tools, persistence, integrations, and web UI
  browser/             WebLLM worker source and small-model tool protocol
  static/              Frontend and bundled browser-model worker
supabase/migrations/   Versioned PostgreSQL schema changes
tests/                 Python, JavaScript, and frontend/API integration checks
scripts/               Evaluators, migration helpers, and worker build
docs/                  Architecture, setup, integrations, and demo guides
```

| Guide                                     | Contents                                                                    |
| ----------------------------------------- | --------------------------------------------------------------------------- |
| [Setup and operations](docs/SETUP.md)     | Environment settings, imports, inference, Google login, and hosted storage. |
| [Architecture](docs/ARCHITECTURE.md)      | Agent execution, permission boundaries, persistence, and background work.   |
| [Integrations](docs/INTEGRATIONS.md)      | Broker and Telegram setup, disconnect behavior, and acceptance checks.      |
| [Browser AI](docs/BROWSER_AI.md)          | Models, downloads, GPU safeguards, transport, and known limits.             |
| [Database migrations](supabase/README.md) | Versioned SQL workflow and existing database baseline.                      |
| [Demo walkthrough](docs/DEMO.md)          | A short product demonstration and evidence to discuss in interviews.        |
| [Modal deployment](DEPLOY_MODAL.md) | Scale-to-zero hosting, zero-spend gate, secrets, and verification. |
| [Grafana observability](observability/README.md) | Separate app/agent dashboards, private log export, and troubleshooting. |
| [Deployment notes](DEPLOY_RENDER.md)      | Hosting configuration and durability constraints.                           |

## Current boundaries

Folio is a personal showcase project. Holdings prices are snapshots, not a licensed live market-data feed. The assistant cannot place trades. Broker and Telegram integrations require operator/provider setup and authorized accounts. Search engines and model endpoints can be unavailable or rate-limited.

Run **one application worker**: conversation locks and background ownership are process-local. Multiple replicas need distributed coordination. Browser-model tool quality remains experimental; hardware inference is not part of the automated suite.

Keep `.env`, encryption keys, tokens, database exports, and personal portfolio data out of Git. Use sample holdings for public demonstrations.

---

<div align="center">
Built to turn portfolio questions into traceable tool use and clear answers.
</div>
