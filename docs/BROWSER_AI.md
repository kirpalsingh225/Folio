# On-device chat

Folio offers Standard and On-device modes in its chat header. Standard keeps the
existing server model. On-device runs text generation and memory summarization
through WebLLM on the user's GPU, without an automatic hosted-model fallback.

## User experience

Choosing On-device opens a compact setup panel. The user chooses Hermes 3 3B or
Qwen 3 1.7B and explicitly enables it. The UI shows approximate model-weight
download size and baseline GPU memory estimates before loading. Runtime/tokenizer
files add to download size, and context/browser overhead adds to memory usage.

Only then does Folio create its model worker and fetch assets. Progress is shown
throughout loading. Downloads are cached by WebLLM's Cache API backend; browsers
can evict that cache. Models are not silently downloaded on a normal page visit.
Unsupported WebGPU, absent GPU adapters, missing shader-f16, load failures and
context overflow are explicit errors. Users can select Standard themselves.

Only one model is loaded at a time. Unload releases the engine and terminates its
worker. Switching to Standard terminates it while keeping cached assets. Remove
cached model clears only the selected model through WebLLM's cache API. Logout
terminates local inference. Model changes are disabled during an active reply.

Resource safeguards unload the model when the tab is hidden, when the user leaves
chat, or after 60 seconds idle. Stop terminates the worker rather than leaving its
GPU allocation loaded. A local generation exceeding 45 seconds is terminated and
reported explicitly. These controls limit sustained load; they cannot guarantee
that a model will not make a particular computer lag while it is running.

## Architecture and privacy boundary

The existing Python agent remains the orchestrator for both modes. It controls
history, conversation locks, tool schemas, account scope, confirmations, source
registration, citation validation and durable Activity records. In On-device
mode its model implementation is `BrowserModel`, not the hosted provider model.
An authenticated same-origin WebSocket transports inference requests to the
browser worker and returns generated text/tool decisions to the existing loop.

The model worker never receives model-provider API keys, broker secrets or
database credentials. It downloads public model assets from Hugging Face and MLC
and performs inference locally. The summarizer uses the same browser transport
with its separate summary system prompt and no tool definitions.

This is **on-device inference for a connected application**, not an offline or
fully local product. Messages and summaries still pass through Folio and can be
saved to its database. Authenticated broker/research tools still execute on the
backend; searches contact external sources. These boundaries are stated in the
setup panel. Telegram, briefings and other background jobs continue using the
configured server model when the browser is closed.

## Small-model tool protocol

WebLLM 0.2.89's native OpenAI-style function calling supports a limited list of
larger models and installs its own system prompt. Folio's small models instead
use a model-generated JSON tool plan constrained by a schema. The plan contains
only allowed tool names, with each name bound to that tool's full argument schema
(required fields, types, enums, bounds and rejection of extra fields). This prevents
a valid tool name from being paired with another tool's parameters. It is never displayed as chat text.
The backend independently validates every tool and its arguments through the
existing `Tools` implementation. Planning does not confirm proposed actions.

When no tools are needed, a separate generation streams natural prose. There are
no canned conversational answers or intent classifier. Original Folio system
instructions remain present. Tool results are explicitly marked untrusted.

The feature is labelled experimental: transport tests and schema checks cannot
guarantee a small model chooses the right tools or supports every claim. Keep
financial arithmetic in portfolio tools and evaluate real models on representative
multi-step questions before promoting one as a reliable default.

## Limits and security

- Allowed models are pinned by application configuration; the client cannot select
  an arbitrary model URL through the backend transport.
- Each model uses an 8,192-token context. The worker checks tokenizer length plus
  a safety allowance before generation and reserves output space. This is a
  conservative serialized-message check, not an exact chat-template token count.
  Oversized turns fail instead of silently discarding evidence.
- Browser turns allow six tool steps and 1,024 output tokens per generation. Tool
  results are explicitly bounded by the existing memory layer. Older conversations
  use the same durable summary/checkpoint mechanism, with smaller local budgets.
- WebSockets require the exact configured application origin and a valid Folio
  session, and are limited to one browser turn per account. Conversation ownership
  is checked before any history is sent. Browser packets are size/count bounded.
- A stopped/disconnected socket cancels its agent task, preserves interrupted
  output, and releases conversation locks. Unknown tools cannot become confirmation
  endpoints or bypass the existing proposal/approval flow.
- The worker bundle is self-hosted and built from exact npm dependency versions.
  CSP permits WebAssembly compilation and approved model asset hosts, while
  retaining self-hosted scripts, same-origin workers and no unsafe-inline scripts.

## Build and validation

```powershell
npm ci --ignore-scripts
npm run build:device
npm run check
npm test
.\.venv\Scripts\python.exe -m pytest -q
```

The generated worker is included under `folio/static/vendor/`, so Python-only
deployments do not require Node at runtime. Rebuild it after changing worker source
or the pinned WebLLM version. CI rebuilds the worker on Windows and Linux.

Python tests use a simulated browser inference client to check the actual agent,
tool cycle, local summarizer, ownership, origin checks, cancellations, confirmations
and failure without hosted fallback. JavaScript tests check model planning,
streaming, context limits and UI transitions using explicit test doubles. A real
WebGPU model load/generation is a separate hardware acceptance check, not something
these simulated tests prove.

An integrated UI test runs the actual browser adapter and planning protocol over
a real authenticated WebSocket into the Python agent, retrieves a real sample
portfolio page, streams its answer, and verifies persisted history and Activity.
Only the GPU engine is simulated. Runtime tests also cover Stop, cancelled GPU
detection, worker crashes, idle unloading, generation timeout and connection timeout.
No hardware inference is run by the automated suite.
