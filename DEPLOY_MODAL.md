# Modal deployment

Modal hosts the same FastAPI application and bundled frontend; Supabase remains the durable store and Google identity provider. Render remains available during verification. No GPU or Modal Model API is used.

## Cost gate

Before deploying or invoking the app, verify the actual allowance and enforced limits in Modal Usage & Billing. Use a Workspace **spend limit of $0** where available. For an account without a payment method, verify that its enforced usage cap does not exceed its free credits. A usage budget measures cost before credits; a spend limit measures out-of-pocket charges after credits. An alert alone does not enforce a limit. If the account cannot enforce zero out-of-pocket spending, do not deploy.

At initial deployment, this workspace had $1 of free credits, an enforced $1 usage cap, and no payment method. The advertised larger allowance was not activated. Recheck these account-specific values before future deployments.

The app requests and caps CPU at one physical core and memory at 1024 MiB, with one container maximum, zero minimum containers, eight concurrent requests, and a 60-second idle window. Running requests, startup and the idle window consume credits. These resource settings limit consumption but do not replace the Workspace spend limit. Modal may stop serving when free credits are exhausted. Cold starts remain possible.

## Live preview

https://kirpalsingh2252002--folio-web.us-east.modal.run

## Deploy

Install the separate CLI requirements and authenticate interactively:

```sh
python -m pip install -r requirements-modal.txt
python -m modal setup
```

Create the `folio-web` Modal Secret privately with the existing `SUPABASE_DATABASE_URL`, original `ENCRYPTION_KEY`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `OPENROUTER_API_KEY`, a `:free` `OPENROUTER_MODEL`, and exact HTTPS `APP_BASE_URL`. Never upload the entire local `.env` or create a fresh encryption key for an existing database. Do not copy Telegram or local broker credentials into the initial preview.

```sh
python -m modal deploy modal_app.py
```

Set APP_BASE_URL to the actual deployed endpoint origin, and add `<origin>/auth/google/callback` to Supabase's redirect allowlist. Redeploy after changing a Secret so new containers receive it. Preserve the Render callback while both hosts remain available. Supabase's own Google OAuth callback stays unchanged.

## Serverless behavior

`folio.hosting.modal_settings` requires the cloud secrets and HTTPS origin, sets production cookies and Google identity, and forbids paid models. Folio has no overall agent timeout or tool-round cap. Outgoing OpenRouter calls are paced using OPENROUTER_REQUESTS_PER_MINUTE (default 15), shared through the existing limits table across hosts using the same key and database. Individual network operations retain their transport timeouts. Modal's HTTP front end has a 150-second request window; long work should be split rather than relying on redirect-based result polling for streamed chat.

Continuous Telegram polling, refresh workers and startup-wide recovery are disabled on Modal. A cold start must not mark Render's live runs interrupted or compete for Telegram updates. Request-driven chat and manual tools remain available. Scheduled alerts, Telegram and daily briefings require a separate tested design before enabling them on this host.

One Modal container prevents horizontal duplication inside this deployment. Running Render and Modal against the same database still does not provide distributed conversation locks across hosts. Treat Modal as a preview until cutover; do not execute the same conversation concurrently on both hosts. Check unfinished work before retiring a deployment. Runtime flags default to the previous behavior for local and Render hosting.

## Verification

Confirm the Workspace spend limit, deployment resources and endpoint; then test health, sample sign-in, holdings totals, streaming chat with a portfolio tool, saved history, browser-model WebSocket transport, and actual Google sign-in. Recheck health and history after scale-to-zero. Do not change the public portfolio link or stop Render until the replacement is verified.
