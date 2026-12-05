# A five-minute showcase

Use the sample workspace so no personal holdings or contact details appear on screen. Configure a tool-capable free model first.

1. **Open the product.** Choose Explore a sample portfolio. Explain that figures are illustrative snapshots. Show holdings, allocation, source freshness, and concentration.
2. **Ask a compound question.** “Analyze my concentration and show what a 10% drop in INFY would mean.” Show the model choosing multiple tools and the server calculating the scenario.
3. **Follow up naturally.** “Explain that in simpler terms. Which assumptions matter?” This demonstrates conversation continuity rather than another classifier branch.
4. **Propose a change.** “Add INFY to my watchlist and set an alert above 1600.” Open Alerts and confirm each proposal. Explain that the agent cannot approve its own writes.
5. **Inspect Activity.** Show executed tools, timings, and completion status. If a tool is unavailable, show the explicit limitation and how the assistant responds.
6. **Show data ingestion.** Import the template under a named source. Demonstrate that reimport replaces that source and that missing prices stay unknown.
7. **Optional live integrations.** Show OpenAlgo or Zerodha only with your authorized credentials. Connect Telegram through the bot Start flow and send a portfolio question. These steps require external setup and are not prerequisite to the sample demo.

## Points to explain in an interview

- Why the model chooses tools while deterministic code computes financial metrics.
- How user identity stays outside model-provided arguments.
- Why mutations require an application confirmation boundary rather than trusting a prompt alone.
- How streaming, tool failure, interruption, bounded memory, and execution budgets behave.
- Why broker holdings, live market data, and broker authorization are distinct capabilities.
- How Supabase PostgreSQL persists hosted data, why SQLite keeps tests isolated, and what must change for multiple replicas.

## Evidence for a resume

After verification, a factual project description could be:

> Built Folio, a portfolio analysis application with a streaming tool-calling assistant, account-scoped broker adapters, CSV ingestion, human-confirmed actions, and linked Telegram conversations; added automated API, orchestration, security-boundary, and frontend integration tests.

Add measured latency or task-success numbers only after running `python -m scripts.evaluate`, inspecting the resulting answers, and recording the model and sample size. Do not describe mocked test results as real-model performance, or optional unconfigured integrations as live deployments.
