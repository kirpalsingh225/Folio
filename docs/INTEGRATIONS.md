# Broker and Telegram connections

Folio exposes holdings imports only. No broker order endpoint is available to the
assistant. Provider credentials stay on the backend; OpenAlgo keys and broker
access tokens are encrypted using Folio's existing encryption key.

## Zerodha

The operator creates a Kite developer application and enables the Personal plan
for holdings access. Put its app key and secret in the backend configuration;
register `<APP_BASE_URL>/auth/zerodha/callback` as its redirect URL. Users only
see **Connect Zerodha** and authorize their own account at Zerodha.

The callback consumes a ten-minute, account-bound, one-use state, exchanges the
request token on the server, and immediately imports holdings. A failed import
keeps the connected session and offers a manual refresh. Expired or revoked
sessions require signing in with Zerodha again; tokens are not silently renewed.
Disconnect attempts provider-session revocation and always removes Folio's local
token, outstanding connection states and Zerodha snapshot. If provider revocation
is unavailable, revoke the session in Zerodha as well.

## OpenAlgo, including Groww

Sign into your broker in your own OpenAlgo instance, then choose **Connect
OpenAlgo** in Folio. Enter that instance's public HTTPS origin and OpenAlgo API
key. Folio verifies a holdings request before replacing the saved connection.
Refresh and disconnect are scoped to the signed-in Folio account.

User-supplied instances must use public HTTPS on port 443. DNS answers are checked
and the validated address is pinned for the request while preserving TLS hostname
verification. Private-network addresses and redirects are rejected. This prevents
using the connection form to probe the server's private network or redirect a key.
The existing optional server-managed localhost instance still works only for its
configured owner. Its operator-controlled credentials remain in backend settings.

An OpenAlgo instance has one active broker. This integration does not create or
pay for broker API access. Groww's current offering includes a free trial and paid
plans; verify eligibility and duration in your account before using it. CSV import
remains available if no free API access is available. Folio never subscribes to a
plan. Prices missing from a broker response remain unknown, not guessed from P&L.

## Telegram operator setup

1. Open the verified [@BotFather](https://t.me/BotFather) chat in Telegram and send
   `/newbot`. Choose Folio as the name and an available username ending in `bot`.
2. Store the returned token as `TELEGRAM_BOT_TOKEN` in the backend `.env`. Never
   show it in the product UI, paste it in chat, or commit it.
3. Apply the versioned Telegram SQL migration before using the updated app with
   PostgreSQL, then restart Folio. Runtime initialization never runs PostgreSQL DDL.
4. Open Folio Connections → Connect Telegram → Open Telegram, then tap Start.
   Folio verifies and confirms that specific connection attempt automatically.

No public HTTPS callback or tunnel is needed: the backend uses long polling.
Only one Folio application worker and one polling process may use this bot token.
If an existing bot already has a webhook or another poller, stop that integration
first. Folio does not silently delete webhooks or take over another deployment.
If a different bot token is configured later, existing links are not automatically
reused; migrate them deliberately to avoid sending portfolios through the wrong bot.

## User flow and privacy

- Users do not visit BotFather, configure a server or provide a token. Their
  five-minute Start link contains a random 256-bit token. Only its hash is stored
  in the pairing table. The pending attempt is replaced when a new one starts.
- Pairing is single-use and specific to the signed-in Folio account. Cancelled,
  expired and replaced links cannot connect a user. Cancelling a change-account
  attempt leaves the existing link in place.
- Only private chats where the message sender matches the chat identity can
  access portfolio tools. Groups, channels and bot senders are ignored. An already
  linked Telegram account cannot silently switch to another Folio account; use
  `/disconnect` first. Queued replies recheck ownership before sending.
- Telegram has its own persistent conversation, separate from whichever web chat
  was opened most recently. It uses Folio's existing tools, context memory,
  citations and confirmation requirements. Research source URLs accompany replies.
- `/stop` pauses the link and briefings. `/disconnect` removes the link, pending
  pairings and conversation mapping. Reconnect from Folio to resume.
- Daily briefings are opt-in, respect India-time quiet hours, and require an
  enabled link. Price alerts still trigger only from actual broker refreshes with
  known prices. CSV/sample data do not trigger live alerts.

## Reliability and costs

- Incoming updates and the next polling offset commit in one database transaction.
  Duplicate update IDs are ignored, including after a restart. Inbox text is
  encrypted with Folio's existing key.
- An incoming update is claimed once before model processing. In-flight processing
  interrupted by a crash is marked interrupted for review, not automatically
  replayed as another agent action.
- Replies are split within Telegram's message limits without silent truncation.
  The sender is serialized and throttled. Explicit provider rate limits are
  respected. Transport failures with uncertain delivery are not blindly retried.
- Outgoing message IDs and submission states are persisted. A successful response
  is labelled sent, not read or delivered; Telegram bots have no read receipts.
  Blocking the bot pauses its link. Delivery history is scoped to the Folio user.
- Paid broadcasts are explicitly false. Normal bot messaging uses Telegram's free
  rate-limited API. Hosting and model usage have their own limits; the existing
  free-only model configuration stays in force.
- Historical WhatsApp tables and applied SQL files are retained for migration
  history; the application no longer exposes or processes WhatsApp connections.
  Existing WhatsApp preferences do not opt anyone into Telegram briefings.

## Live acceptance checks

Automated tests simulate Telegram's HTTP API; they do not validate a real token.
After configuring the bot:

1. Confirm the bot identity, connect with Start, and check that Folio displays the
   expected Telegram account. Verify expiry, cancellation and a replaced link.
2. Ask a portfolio question and a follow-up. Verify context, holdings and citations
   against the web app. Confirm another Folio account cannot read delivery history.
3. Send `/stop`, reconnect, then `/disconnect`. Confirm paused/disconnected accounts
   cannot receive portfolio replies or scheduled notifications.
4. Restart Folio while updates are queued; verify polling resumes from its durable
   offset and does not duplicate completed replies. Test provider failure and rate
   limiting with simulated responses rather than deliberately flooding Telegram.

References: [Telegram Bot API](https://core.telegram.org/bots/api),
[Telegram deep links](https://core.telegram.org/bots/features#deep-linking),
[Kite authentication](https://kite.trade/docs/connect/v3/user/),
[OpenAlgo holdings](https://docs.openalgo.in/api-documentation/v1/accounts-api/holdings),
[Groww API access](https://groww.in/trade-api).
