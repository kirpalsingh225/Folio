# Free Render deployment

Folio runs as one free Python web service. Existing Supabase stores accounts, holdings, chats, and encrypted integration credentials. No Render database, disk, cron service, or paid worker is created.

## Source and service

Deploy `feature/kirpal` from `https://github.com/kirpalsingh225/Folio`. The root `render.yaml` declares the service, free plan, health endpoint, build/start commands, and automatic deployment after CI checks pass. `.python-version` selects Python 3.12, matching CI. The checked-in browser worker is served directly; no GPU or server model download is required for Standard mode.

Start command binds to Render's port and uses `RENDER_EXTERNAL_URL` as the public app origin for sign-in callbacks. Use one application worker and one instance: conversation and background ownership remain process-local.

## Required environment

Supply these values privately in Render's Environment settings or Blueprint setup:

- `SUPABASE_DATABASE_URL`: the existing restricted backend role's SSL connection string (session pooler if required).
- `ENCRYPTION_KEY`: the SAME key used by the existing database. Do not generate a replacement: existing tokens and encrypted Telegram data would become unreadable.
- `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`: existing Google Auth project settings.
- `OPENROUTER_API_KEY`: your free-model provider key. `ALLOW_PAID_MODELS=false` prevents automatic paid model use.

Do not import the entire local `.env`: localhost URLs and local-only integration credentials do not belong in the public deployment. No secret belongs in Git, build logs, or chat. Apply any required versioned SQL migrations from `supabase/migrations` separately; the runtime role intentionally cannot run schema changes.

Once Render assigns the HTTPS URL, add `<public-origin>/auth/google/callback` to Supabase Authentication's allowed redirect URLs. The Google OAuth application's Supabase callback stays the same. If enabling Zerodha, register `<public-origin>/auth/zerodha/callback` with that provider and add its application credentials privately.

## Free-tier limitations

Free Render web services sleep after 15 minutes without incoming requests. The first visitor after idle waits for startup. The filesystem is disposable; Supabase and the original encryption key provide persistence. Do not enable SQLite for this deployment.

Telegram currently uses polling. Leave `TELEGRAM_BOT_TOKEN` unset for the initial free web demo: polling cannot receive messages while the host sleeps, and running the same bot locally and on Render creates competing consumers. Telegram needs a separately tested webhook deployment before it can wake a sleeping host. Automatic background refresh and daily briefings also stop while asleep; `SYNC_INTERVAL_SECONDS=0` disables automatic broker refresh here. Manual refresh works while the app is awake and its provider is configured. No always-on or scheduled-delivery guarantee is made.

## Acceptance checks

Wait for the exact deployed commit to become Live, then verify `/health`, the login page, Google sign-in, sample holdings, chat streaming, history persistence across a restart, and phone layout. Check deployment/runtime logs without exposing secrets. Run CI before enabling automatic redeployment. Broad research can still exhaust the agent step limit, and model-generated output can expose internal alert identifiers; these are known live-QA findings, not resolved by hosting.

## Local Docker alternative

```sh
docker build -t folio .
docker run --rm -p 8000:8000 --env-file .env -v folio-data:/app/.data folio
```

The volume must be writable by the container user. Public hosting requires HTTPS and the exact public app origin. For SQLite development, preserve the volume including its encryption key.
