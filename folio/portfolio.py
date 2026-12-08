import csv
import io
import re
from collections import defaultdict

from folio.models import Holding

SAMPLE = [
    ("INFY", 40, 1420, 1512, "Information technology"),
    ("TCS", 15, 3450, 3610, "Information technology"),
    ("HDFCBANK", 35, 1520, 1640, "Financial services"),
    ("RELIANCE", 25, 1310, 1385, "Diversified"),
    ("ITC", 100, 415, 438, "Consumer staples"),
    ("NIFTYBEES", 120, 241, 253, "Index ETF"),
]


def sample_holdings() -> list[dict]:
    return [
        Holding(symbol=s, quantity=q, average_price=a, last_price=p, sector=sector).model_dump()
        for s, q, a, p, sector in SAMPLE
    ]


def parse_csv(text: str) -> list[dict]:
    def key(value):
        return re.sub(r"[^a-z0-9]", "", (value or "").lower())

    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    aliases = {
        "symbol": ["symbol", "tradingsymbol", "tradingsymbolname", "stocksymbol", "instrument"],
        "quantity": ["quantity", "qty", "qtyavailable", "totalquantity", "holdingquantity"],
        "average_price": ["averageprice", "avgprice", "avgcost", "averagebuyprice", "buyprice"],
        "last_price": ["lastprice", "ltp", "currentprice", "marketprice", "previousclosingprice"],
        "exchange": ["exchange"],
        "sector": ["sector"],
    }
    headers = {key(h): h for h in reader.fieldnames or []}
    columns = {field: next((headers[a] for a in names if a in headers), None) for field, names in aliases.items()}
    if not columns["symbol"] or not columns["quantity"]:
        raise ValueError(
            "CSV needs Symbol (or Trading Symbol) and Quantity columns. Download the template for supported fields."
        )
    rows = []
    seen = set()
    for index, raw in enumerate(reader, 2):
        if index > 2001:
            raise ValueError("Import up to 2,000 holdings at a time")
        if not any(str(v).strip() for v in raw.values() if v is not None):
            continue
        values = {field: (raw.get(column) or "").strip() for field, column in columns.items() if column}
        try:
            for field in ("quantity", "average_price", "last_price"):
                value = values.get(field)
                values[field] = float(value.replace(",", "").replace("₹", "")) if value else None
            values["symbol"] = values["symbol"].upper()
            values["exchange"] = (values.get("exchange") or "NSE").upper()
            values["sector"] = values.get("sector") or "Unclassified"
            holding = Holding.model_validate(values)
            identity = (holding.symbol, holding.exchange)
            if identity in seen:
                raise ValueError("Duplicate symbol and exchange; consolidate the lots before importing")
            seen.add(identity)
            rows.append(holding.model_dump())
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"Invalid holding on row {index}: check symbol, exchange and numeric values. {exc}"
            ) from None
    if not rows:
        raise ValueError("CSV contains no holdings")
    return rows


def overview(snapshots: list[dict]) -> dict:
    holdings = []
    sectors = defaultdict(float)
    invested = current = 0.0
    known_cost = known_value = 0
    for snapshot in snapshots:
        for original in snapshot["holdings"]:
            row = dict(original, source=snapshot["name"], source_id=snapshot["source"], as_of=snapshot["created"])
            row["invested"] = row["quantity"] * row["average_price"] if row["average_price"] is not None else None
            row["value"] = row["quantity"] * row["last_price"] if row["last_price"] is not None else None
            row["pnl"] = (
                row["value"] - row["invested"] if row["value"] is not None and row["invested"] is not None else None
            )
            if row["invested"] is not None:
                invested += row["invested"]
                known_cost += 1
            if row["value"] is not None:
                current += row["value"]
                sectors[row["sector"]] += row["value"]
                known_value += 1
            holdings.append(row)
    complete = bool(holdings) and known_cost == known_value == len(holdings)
    for row in holdings:
        row["weight"] = round(100 * row["value"] / current, 2) if row["value"] is not None and current else None
    holdings.sort(key=lambda row: row["value"] or 0, reverse=True)
    # Aggregate an instrument held at multiple sources before measuring concentration.
    instruments = defaultdict(float)
    for row in holdings:
        instruments[(row["exchange"], row["symbol"])] += row["value"] or 0
    weights = sorted((v / current * 100 for v in instruments.values()), reverse=True) if current else []
    return {
        "holdings": holdings,
        "percentage_unit": "percent (0-100), not a fraction; includes all weights and returns",
        "sources": [{k: v for k, v in s.items() if k != "holdings"} for s in snapshots],
        "invested": round(invested, 2),
        "value": round(current, 2),
        "pnl": round(current - invested, 2) if complete else None,
        "pnl_percent": round((current - invested) / invested * 100, 2) if complete and invested else None,
        "complete_valuation": complete,
        "priced_holdings": known_value,
        "count": len(holdings),
        "largest_weight": round(weights[0], 2) if weights else None,
        "top_three_weight": round(sum(weights[:3]), 2) if weights else None,
        "sectors": [
            {"name": name, "value": round(value, 2), "weight": round(value / current * 100, 2)}
            for name, value in sorted(sectors.items(), key=lambda item: item[1], reverse=True)
        ]
        if current
        else [],
        "sample": bool(snapshots) and all(s["source"] == "sample" for s in snapshots),
        "notice": "Snapshot values, not a live market feed. Missing prices and costs are excluded; P&L needs complete data.",
    }
