# Agent context and paginated results

The model chooses tools and writes natural responses. Code enforces account ownership, argument schemas, calculations, result sizes, and confirmation boundaries. There are no fixed question-to-tool sequences or canned financial answers.

## Retrieve only what is needed

`get_portfolio` filters by symbol, exchange, sector, or source ID. `get_watchlist` filters by symbol and exchange; `list_alerts` also filters by status. Filters use case-insensitive exact matching. `fields` projects row keys. Aggregate portfolio values are calculated over the complete portfolio before filtering and declare `metrics_scope=entire_portfolio`; `total` counts matching rows, while `count` counts all holdings.

Collections return their existing named array plus `returned`, `total`, `offset`, `has_more`, `next_cursor`, `result_ref`, and `collections`. Requested page sizes are upper bounds: serialized UTF-8 size and remaining context can reduce the actual number returned. Continue with `read_tool_result(result_ref, cursor=next_cursor)`. Never infer the next position from the requested page size. Select `collection` to retrieve other arrays such as sectors or source metadata.

When present, `collection_bounds` retains the first and last matching rows of the entire selected snapshot, not just the returned page. Compacted receipts preserve these boundaries and coverage metadata, with repeated receipts for the same reference deduplicated. Portfolio tools declare `percentage_unit`; weights and returns are already percentages, not fractions.

Every reference identifies an immutable, account/run-scoped snapshot. Cursors are opaque and bound to the snapshot and selection. Replaying a cursor is stable. Database changes do not reorder an existing snapshot. Starting a fresh original tool call obtains current data. Legacy offset input remains supported, but cursors are preferred for continuation.

`read_tool_result` retrieves saved output without running the original operation. Oversized fields can be read as bounded text with a JSON pointer such as `path=/full_messages/0/content`, then continued with the returned cursor. History search excerpts retain their full originals in the saved result. Proposals remain subject to app confirmation.

## Keep large results outside the prompt

The cache is in process memory and exists only for the current agent run. It is bounded by `TOOL_CACHE_ENTRIES` and `TOOL_CACHE_BYTES`. Evicted references return an explicit expiry error. An individual result exceeding cache capacity retains small scalar receipts and reports unavailable details; it does not claim complete coverage. Never repeat a state-changing operation to recover output.

Old active tool payloads can be replaced with small receipts containing the original result reference. Tool call/result pairing and the most recent configured number of results are preserved. Older conversation exchanges are separately summarized with their originals retained in the database. If compaction cannot fit the request, it fails explicitly rather than dropping the current user request or inventing evidence.

Before each tool call, the response budget is reduced according to remaining request capacity. Tool schemas omit nonfunctional JSON Schema titles. Existing `CONTEXT_*_TOKENS` settings remain conservative UTF-8 byte-based estimates, **not exact model-token counts**; actual provider usage is recorded separately. Output capacity and a safety margin remain reserved. Browser inference also checks its actual local tokenizer before generation.

## Configuration

`.env.example` documents `TOOL_PAGE_SIZE`, `TOOL_PAGE_MAX_SIZE`, `TOOL_CACHE_ENTRIES`, `TOOL_CACHE_BYTES`, and `CONTEXT_ACTIVE_RECENT_RESULTS`. `CONTEXT_TOOL_RESULT_TOKENS` sets the maximum individual response allowance; `CONTEXT_BUDGET_TOKENS` bounds the working request. `RESEARCH_RESULTS_PER_QUERY` and `RESEARCH_MAX_SOURCES` bound provider retrieval and the per-run source registry. Source-capacity exclusions are reported, and original provider search caps do not imply exhaustive web coverage.

The same tools and controls serve hosted-model chat, browser-model chat, and Telegram. No new table, migration, paid service, or runtime dependency is needed.
