# Deployment and persistence

The supported zero-cost setup is running Folio locally. Use one Uvicorn worker so its conversation locks and background worker have one owner. Supabase PostgreSQL is supported for durable hosted storage; local SQLite remains available for offline development.

The previous hackathon Render deployment used Supabase and ARQ. That architecture has been replaced; deploying this version is not a drop-in migration of its database or environment. Existing production data is not changed by these local edits.

## Optional Docker run

```sh
docker build -t folio .
docker run --rm -p 8000:8000 --env-file .env -v folio-data:/app/.data folio
```

The named volume must be writable by the container user. Open http://127.0.0.1:8000. On a public host, terminate TLS, set APP_ENV=production and APP_BASE_URL to the exact HTTPS origin, and persist .data including its encryption key. Never bake .env into an image.

## Render caveat

For SQLite, a disposable free filesystem cannot safely preserve accounts, broker tokens, or conversation data across service replacement. With Supabase, configure SUPABASE_DATABASE_URL and the original ENCRYPTION_KEY as host secrets so database state and credential decryption survive replacement. Do not present an ephemeral Render instance as durable storage. Persistent hosting may cost money; no deployment or paid resource is created automatically.

render.yaml is a reference for a disposable sample-only deployment. Choose storage before using real holdings. An ephemeral reset also resets session and signing state. Keep optional integrations disabled on public disposable demos.

## Scheduled refresh

Use SYNC_INTERVAL_SECONDS on an always-running local server. For an external scheduler, call POST /jobs/sync-portfolios with an Authorization Bearer header and a JOB_SECRET of 32+ characters. The old query-string secret and hardcoded GitHub alert cron were removed. A scheduler cannot make an offline local computer continuously available.
