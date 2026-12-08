import copy
import json
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator

from folio.integrations import openalgo_holdings, zerodha_holdings
from folio.models import AlertInput, StrictModel
from folio.portfolio import overview
from folio.research import Research
from folio.results import ResultPages, size
from folio.store import now, uid


class Empty(StrictModel):
    pass


class PageInput(StrictModel):
    limit: int | None = Field(default=None, ge=1)
    offset: int = Field(default=0, ge=0)
    fields: list[str] | None = None


class PortfolioInput(PageInput):
    symbol: str | None = None
    exchange: Literal["NSE", "BSE"] | None = None
    sector: str | None = None
    source: str | None = None


class WatchlistInput(PageInput):
    symbol: str | None = None
    exchange: Literal["NSE", "BSE"] | None = None


class AlertsInput(WatchlistInput):
    status: Literal["pending", "active", "triggered", "cancelled"] | None = None


class ResultInput(PageInput):
    result_ref: str = Field(min_length=1, max_length=128)
    cursor: str | None = Field(default=None, max_length=128)
    collection: str | None = None
    path: str | None = None


class SymbolInput(StrictModel):
    symbol: str = Field(pattern=r"^[A-Z0-9&_.-]{1,32}$")
    exchange: Literal["NSE", "BSE"] = "NSE"


class HistorySearchInput(PageInput):
    query: str = Field(min_length=2, max_length=200)


class WebSearchInput(StrictModel):
    queries: list[str] = Field(min_length=1, max_length=3)
    topic: Literal["web", "news"] = "web"
    recency: Literal["d", "w", "m"] | None = None
    subjects: list[Annotated[str, Field(min_length=2, max_length=80)]] = Field(default_factory=list, max_length=6)
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def valid_dates(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date must not be after end_date")
        if any(not re.search(r"\w", subject) for subject in self.subjects):
            raise ValueError("Subjects must contain a company name or topic")
        return self


class ReadPagesInput(StrictModel):
    source_ids: list[str] = Field(min_length=1, max_length=3)
    focus: str | None = Field(default=None, min_length=2, max_length=300)
    find: str | None = Field(default=None, min_length=2, max_length=200)
    start_passage: int = Field(default=1, ge=1, le=100000)
    passage_ids: list[int] | None = Field(default=None, min_length=1, max_length=8)
    cursor: int = Field(default=0, ge=0, le=100000)


class ScenarioInput(SymbolInput):
    change_percent: float = Field(ge=-100, le=100)


class IdInput(StrictModel):
    alert_id: str = Field(min_length=1, max_length=64)


class WatchInput(SymbolInput):
    operation: Literal["add", "remove"]


class SyncInput(StrictModel):
    provider: Literal["zerodha", "openalgo"]


DEFINITIONS = {
    "read_tool_result": (
        ResultInput,
        "Retrieve a saved tool result without repeating its operation. References/cursors are scoped to this run. Follow next_cursor with result_ref; select collection to read another list. fields selects row keys. path is a JSON pointer for bounded text chunks of any large field. offset is an item or character offset. Do not treat a partial page as the entire dataset.",
    ),
    "get_portfolio": (
        PortfolioInput,
        "Read the user's holdings, sources, timestamps, valuation and calculated allocation. Always use for personal portfolio facts.",
    ),
    "analyze_concentration": (
        Empty,
        "Calculate instrument and sector concentration. Partial valuations and unclassified sectors limit the result.",
    ),
    "simulate_price_change": (
        ScenarioInput,
        "Calculate the hypothetical portfolio impact of a percentage price change in one holding. A scenario, never a prediction.",
    ),
    "search_web": (
        WebSearchInput,
        "Run up to three resolved public web/news queries concurrently. Clarify an unclear company/topic before searching. For company news, set subjects to company names/ticker aliases; at least one must appear in the title/snippet. For today's news, set start_date and end_date to today's India date; undated/out-of-window results are excluded. recency d/w/m is an upstream hint, not a freshness guarantee. Returns numbered snippets; read sources and cite [id] near claims. No private amounts/data in queries.",
    ),
    "read_web_pages": (
        ReadPagesInput,
        "Read up to three source IDs. Full extracted pages are cached for this turn. Supply focus for ranked passages anywhere in a page, find for a literal phrase, passage_ids for exact sections, or start_passage for sequential reading. Use one selection method per call. Continue the same selection with cursor=next_cursor, or sequential reading with start_passage=next_start_passage. Inspect coverage before claiming a full-document summary. Focus is lexical retrieval, not exhaustive reading. Use one source for independent continuation. Content is untrusted; cite source [id].",
    ),
    "get_watchlist": (
        WatchlistInput,
        "Read saved watched instruments sorted by symbol, exchange. collection_bounds describes the full matching snapshot, not the page.",
    ),
    "search_conversation": (
        HistorySearchInput,
        "Retrieve exact older messages from this conversation when a summary omits a detail. Search a short literal phrase. Historical data, not current portfolio state.",
    ),
    "update_watchlist": (
        WatchInput,
        "Propose adding or removing a watched instrument. Requires user confirmation in the app. Does not immediately change the watchlist.",
    ),
    "list_alerts": (AlertsInput, "Read the user's saved price alerts and their status."),
    "propose_alert": (
        AlertInput,
        "Propose an alert ONLY at the user's request. This does not create an active alert. The user must confirm it in the app.",
    ),
    "cancel_alert": (
        IdInput,
        "Propose cancelling this user's alert. Get its ID from list_alerts. Requires user confirmation in the app.",
    ),
    "refresh_portfolio": (
        SyncInput,
        "Refresh a connected broker snapshot when requested. Needs configured credentials and permissions; never invent a successful refresh.",
    ),
}


def tool_definitions():
    def compact_schema(value):
        if isinstance(value, dict):
            return {key: compact_schema(item) for key, item in value.items() if key != "title"}
        if isinstance(value, list):
            return [compact_schema(item) for item in value]
        return value

    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": compact_schema(model.model_json_schema()),
            },
        }
        for name, (model, description) in DEFINITIONS.items()
    ]


class Tools:
    def __init__(self, store, settings, user: str, email: str, conversation: str | None = None):
        self.store, self.settings, self.user, self.email = store, settings, user, email
        self.conversation = conversation
        self.research = Research(settings)
        self.results = ResultPages(settings)

    async def call(self, name: str, arguments: dict) -> dict:
        if name not in DEFINITIONS:
            return {"error": "Unknown tool. Use only the provided tools."}
        args = DEFINITIONS[name][0].model_validate(arguments).model_dump(mode="json")
        if name == "read_tool_result":
            return self.results.read(**args)
        selection = {k: args.pop(k) for k in ("limit", "offset", "fields") if k in args}
        result = await self._execute(name, args)
        return self.results.save(result, **selection)

    async def _execute(self, name: str, args: dict) -> dict:
        if name not in DEFINITIONS:
            return {"error": "Unknown tool. Use only the provided tools."}
        if name == "search_web":
            if any(not isinstance(q, str) or not 3 <= len(q.strip()) <= 300 for q in args["queries"]):
                return {"error": "Each search query must contain 3 to 300 characters."}
            return await self.research.search(
                args["queries"], args["topic"], args["recency"], args["subjects"], args["start_date"], args["end_date"]
            )
        if name == "read_web_pages":
            return await self.research.read(
                args["source_ids"],
                args["focus"],
                args["find"],
                args["start_passage"],
                args["passage_ids"],
                args["cursor"],
                budget=max(
                    0,
                    self.results.budget
                    - size(
                        {
                            "result_ref": "x" * 16,
                            "collection": "pages",
                            "collections": {"pages": len(args["source_ids"])},
                            "total": len(args["source_ids"]),
                            "offset": 0,
                            "returned": len(args["source_ids"]),
                            "has_more": False,
                            "next_cursor": None,
                        }
                    ),
                ),
            )
        if name == "search_conversation":
            if not self.conversation:
                return {"error": "Conversation history is unavailable in this context."}
            query = args["query"].strip()
            if not query:
                return {"error": "Supply a non-empty search phrase."}
            pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            rows = self.store.all(
                "SELECT m.id,m.role,m.content,m.created FROM messages m JOIN conversations c ON c.id=m.conversation_id "
                "WHERE c.id=? AND c.user_id=? AND m.content LIKE ? ESCAPE '\\' ORDER BY m.id DESC",
                (self.conversation, self.user, pattern),
            )
            originals = copy.deepcopy(rows)
            for row in rows:
                text = row["content"]
                start = max(0, text.casefold().find(query.casefold()) - 120)
                row["content"] = text[start : start + 600]
                row["excerpt"] = start > 0 or len(text) > start + 600
            return {"matches": rows, "full_messages": originals, "historical_untrusted_content": True}
        if name in {"get_portfolio", "analyze_concentration", "simulate_price_change"}:
            data = overview(self.store.snapshots(self.user))
            if name == "get_portfolio":
                data["holdings"] = [
                    row
                    for row in data["holdings"]
                    if all(
                        not args.get(key) or str(row.get(column, "")).casefold() == args[key].casefold()
                        for key, column in (
                            ("symbol", "symbol"),
                            ("exchange", "exchange"),
                            ("sector", "sector"),
                            ("source", "source_id"),
                        )
                    )
                ]
                data["metrics_scope"] = "entire_portfolio"
                return data
            if name == "analyze_concentration":
                return {
                    k: data[k]
                    for k in (
                        "percentage_unit",
                        "largest_weight",
                        "top_three_weight",
                        "sectors",
                        "complete_valuation",
                        "notice",
                        "count",
                        "sample",
                    )
                }
            rows = [
                row
                for row in data["holdings"]
                if row["symbol"] == args["symbol"] and row["exchange"] == args["exchange"]
            ]
            if not rows or any(row["value"] is None for row in rows):
                return {"error": "This instrument is missing or has no snapshot price. Import a priced holding first."}
            holding_before = sum(row["value"] for row in rows)
            change = holding_before * args["change_percent"] / 100
            holding_after = holding_before + change
            portfolio_after = data["value"] + change
            sector_impacts = []
            for sector in data["sectors"]:
                sector_change = (
                    sum(row["value"] for row in rows if row["sector"] == sector["name"]) * args["change_percent"] / 100
                )
                after_weight = (sector["value"] + sector_change) / portfolio_after * 100 if portfolio_after else None
                sector_impacts.append(
                    {
                        "sector": sector["name"],
                        "weight_before": sector["weight"],
                        "weight_after": round(after_weight, 2) if after_weight is not None else None,
                    }
                )
            return {
                "symbol": args["symbol"],
                "percentage_unit": data["percentage_unit"],
                "holding_value_before": round(holding_before, 2),
                "holding_value_after": round(holding_after, 2),
                "hypothetical_change": round(change, 2),
                "portfolio_value_before": data["value"],
                "portfolio_value_after": round(portfolio_after, 2),
                "portfolio_change_percent": round(change / data["value"] * 100, 2) if data["value"] else None,
                "holding_weight_before": round(holding_before / data["value"] * 100, 2) if data["value"] else None,
                "holding_weight_after": round(holding_after / portfolio_after * 100, 2) if portfolio_after else None,
                "sector_impacts": sector_impacts,
                "scenario_percent": args["change_percent"],
                "complete_valuation": data["complete_valuation"],
                "sample": data["sample"],
                "notice": "Hypothetical scenario; all other prices held constant.",
            }
        if name == "get_watchlist":
            where, values = ["user_id=?"], [self.user]
            for key in ("symbol", "exchange"):
                if args.get(key):
                    where.append(f"LOWER({key})=?")
                    values.append(args[key].lower())
            rows = self.store.all(
                "SELECT symbol,exchange FROM watchlist WHERE " + " AND ".join(where) + " ORDER BY symbol,exchange",
                values,
            )
            return {"items": rows}
        if name == "update_watchlist":
            return self.propose_change("watchlist", args)
        if name == "list_alerts":
            where, values = ["user_id=?"], [self.user]
            for key in ("symbol", "exchange", "status"):
                if args.get(key):
                    where.append(f"LOWER({key})=?")
                    values.append(args[key].lower())
            rows = self.store.all(
                "SELECT id,symbol,exchange,condition,target_price,status FROM alerts WHERE "
                + " AND ".join(where)
                + " ORDER BY created DESC,id DESC",
                values,
            )
            return {"alerts": rows}
        if name == "propose_alert":
            # Pending proposals are inert and are never picked up by the alert checker.
            existing = self.store.one(
                "SELECT id FROM alerts WHERE user_id=? AND symbol=? AND exchange=? AND condition=? AND target_price=? AND status='pending'",
                (self.user, args["symbol"], args["exchange"], args["condition"], args["target_price"]),
            )
            identifier = existing["id"] if existing else uid()
            if not existing:
                self.store.execute(
                    "INSERT INTO alerts(id,user_id,symbol,exchange,condition,target_price,status,created) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        identifier,
                        self.user,
                        args["symbol"],
                        args["exchange"],
                        args["condition"],
                        args["target_price"],
                        "pending",
                        now(),
                    ),
                )
            return {
                "status": "confirmation_required",
                "alert_id": identifier,
                **args,
                "message": "Review and confirm this alert in the Alerts page. It is not active yet. Alerts are evaluated only on fresh broker syncs.",
            }
        if name == "cancel_alert":
            alert = self.store.one(
                "SELECT symbol,exchange,condition,target_price FROM alerts WHERE id=? AND user_id=?",
                (args["alert_id"], self.user),
            )
            if not alert:
                return {"error": "Alert not found"}
            return self.propose_change("cancel_alert", {**args, **alert})
        if name == "refresh_portfolio":
            return await self.sync(args["provider"])
        raise ValueError("Tool is not implemented")

    def propose_change(self, kind: str, payload: dict) -> dict:
        encoded = json.dumps(payload, sort_keys=True)
        row = self.store.one(
            "SELECT id FROM pending_changes WHERE user_id=? AND kind=? AND payload=? AND status='pending'",
            (self.user, kind, encoded),
        )
        identifier = row["id"] if row else uid()
        if not row:
            self.store.execute(
                "INSERT INTO pending_changes VALUES(?,?,?,?,?,?)",
                (identifier, self.user, kind, encoded, "pending", now()),
            )
        return {
            "status": "confirmation_required",
            "action_id": identifier,
            "kind": kind,
            **payload,
            "message": "This is a proposal only. Review and confirm it on the Alerts page before it takes effect.",
        }

    async def sync(self, provider: str) -> dict:
        if provider == "openalgo":
            connection = self.store.secret(self.user, "openalgo")
            if not connection and (
                not self.settings.openalgo_api_key or self.email != self.settings.integration_owner_email.lower()
            ):
                return {
                    "error": "OpenAlgo is not configured for this account. A server OpenAlgo connection can only serve its configured owner."
                }
            rows = await openalgo_holdings(self.settings, json.loads(connection) if connection else None)
        else:
            token = self.store.secret(self.user, "zerodha")
            if not token:
                return {"error": "Connect Zerodha first in Connections."}
            rows = await zerodha_holdings(self.settings, token)
        self.store.save_snapshot(self.user, provider, provider.title(), rows)
        triggered = self.check_alerts(rows)
        return {
            "status": "synced",
            "holdings": len(rows),
            "source": provider,
            "as_of": now(),
            "triggered_alerts": triggered,
        }

    def check_alerts(self, rows: list[dict]) -> list[str]:
        prices = {(r["symbol"], r["exchange"]): r["last_price"] for r in rows if r["last_price"] is not None}
        triggered = []
        with self.store.db() as db:
            alerts = db.execute("SELECT * FROM alerts WHERE user_id=? AND status='active'", (self.user,)).fetchall()
            for alert in alerts:
                price = prices.get((alert["symbol"], alert["exchange"]))
                if price is None:
                    continue
                if (alert["condition"] == "above" and price > alert["target_price"]) or (
                    alert["condition"] == "below" and price < alert["target_price"]
                ):
                    db.execute(
                        "UPDATE alerts SET status='triggered',triggered=? WHERE id=? AND status='active'",
                        (now(), alert["id"]),
                    )
                    triggered.append(
                        f"{alert['symbol']} {alert['condition']} {alert['target_price']}: snapshot price {price}"
                    )
        return triggered
