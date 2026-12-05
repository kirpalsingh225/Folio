import math

import pytest

from folio.portfolio import overview, parse_csv, sample_holdings
from folio.store import Store


def test_csv_broker_aliases_and_optional_fields():
    rows = parse_csv("Trading Symbol,Qty.,Avg. cost,LTP\nINFY,10,100,120\n")
    assert rows[0]["quantity"] == 10
    assert rows[0]["average_price"] == 100
    assert rows[0]["last_price"] == 120
    assert rows[0]["sector"] == "Unclassified"


def test_bom_and_quoted_indian_currency():
    row = parse_csv('\ufeffSymbol,Quantity,Average Price,Last Price\nINFY,10,"₹1,200.50",1300\n')[0]
    assert row["average_price"] == 1200.5


@pytest.mark.parametrize(
    "csv",
    [
        "Symbol,Quantity\nINFY,-1",
        "Symbol,Quantity\nINFY,0",
        "Symbol,Quantity\nINFY,nan",
        "Symbol,Quantity,Last Price\nINFY,1,inf",
        "Symbol,Quantity\n<script>,10",
        "Symbol,Quantity,Exchange\nINFY,1,NYSE",
        "Symbol,Quantity\nINFY,1\nINFY,2",
        "Name,Price\nINFY,100",
        "Symbol,Quantity\n",
        "Symbol,Quantity,Average Price\nINFY,1,-10",
    ],
)
def test_bad_import_is_rejected(csv):
    with pytest.raises(ValueError):
        parse_csv(csv)


def test_missing_prices_are_not_zero():
    row = parse_csv("Symbol,Quantity\nINFY,10")[0]
    assert row["last_price"] is None
    data = overview([{"id": "1", "source": "csv:a", "name": "a", "created": "now", "holdings": [row]}])
    assert data["pnl"] is None
    assert not data["complete_valuation"]
    assert data["holdings"][0]["value"] is None


def test_calculated_totals_allocation_and_duplicate_source_instruments():
    rows = parse_csv("Symbol,Quantity,Average Price,Last Price,Sector\nINFY,10,100,120,IT\nTCS,5,200,180,IT")
    snapshots = [
        {"source": "csv:a", "name": "a", "created": "now", "holdings": rows},
        {"source": "csv:b", "name": "b", "created": "now", "holdings": [rows[0]]},
    ]
    data = overview(snapshots)
    assert data["invested"] == 3000
    assert data["value"] == 3300
    assert data["pnl"] == 300
    assert data["largest_weight"] == 72.73  # INFY combined across both accounts.
    assert data["sectors"][0]["weight"] == 100
    assert math.isclose(data["pnl_percent"], 10)


def test_reimport_replaces_and_removes_sample(settings):
    store = Store(settings.database_path)
    store.save_snapshot("alice", "sample", "Sample", sample_holdings())
    store.save_snapshot("alice", "csv:a", "a", parse_csv("Symbol,Quantity\nINFY,1"))
    store.save_snapshot("alice", "csv:a", "a", parse_csv("Symbol,Quantity\nINFY,2"))
    snapshots = store.snapshots("alice")
    assert len(snapshots) == 1
    assert snapshots[0]["holdings"][0]["quantity"] == 2
    assert store.snapshots("bob") == []


def test_import_failure_is_atomic(client, account):
    client.post("/api/portfolio/import", json={"name": "Groww", "csv": "Symbol,Quantity\nINFY,10"})
    response = client.post("/api/portfolio/import", json={"name": "Groww", "csv": "Symbol,Quantity\nTCS,20\nBAD,-1"})
    assert response.status_code == 422
    assert client.get("/api/portfolio").json()["holdings"][0]["symbol"] == "INFY"
