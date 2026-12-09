"""Generate importable Grafana dashboards from the Folio event contract."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "observability" / "grafana"
DS = {"type": "loki", "uid": "${DS_LOKI}"}


def base(kind, description):
    return {
        "__inputs": [
            {
                "name": "DS_LOKI",
                "label": "Grafana Cloud Logs",
                "type": "datasource",
                "pluginId": "loki",
                "pluginName": "Loki",
            }
        ],
        "id": None,
        "uid": "folio-" + kind,
        "title": "Folio / " + kind.title(),
        "description": description,
        "tags": ["folio", "observability", kind],
        "schemaVersion": 39,
        "version": 1,
        "editable": True,
        "timezone": "browser",
        "refresh": "30s",
        "time": {"from": "now-1h", "to": "now"},
        "templating": {
            "list": [
                {
                    "name": "deployment",
                    "label": "Deployment",
                    "type": "query",
                    "datasource": DS,
                    "query": 'label_values({service_name="folio"}, deployment)',
                    "refresh": 1,
                    "multi": True,
                    "includeAll": True,
                    "allValue": ".*",
                    "current": {"text": "All", "value": "$__all"},
                },
                {
                    "name": "run_id",
                    "label": "Run ID (regex)",
                    "type": "textbox",
                    "query": ".*",
                    "current": {"text": ".*", "value": ".*"},
                },
            ]
        },
        "links": [
            {
                "title": "Agent workspace",
                "type": "link",
                "url": "/d/folio-agent?var-deployment=$deployment&var-run_id=$run_id",
                "keepTime": True,
            },
            {
                "title": "Application health",
                "type": "link",
                "url": "/d/folio-app?var-deployment=$deployment",
                "keepTime": True,
            },
        ],
        "panels": [],
    }


def selector(component):
    return '{service_name="folio", component="' + component + '", deployment=~"$deployment"} | json'


def panel(board, title, kind, query, x, y, w, h, unit="short", color="green"):
    p = {
        "id": len(board["panels"]) + 1,
        "title": title,
        "type": kind,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [{"refId": "A", "datasource": DS, "expr": query, "queryType": "range", "editorMode": "code"}],
        "fieldConfig": {"defaults": {"unit": unit, "color": {"mode": "fixed", "fixedColor": color}}, "overrides": []},
        "options": {},
    }
    if kind == "stat":
        p["targets"][0]["queryType"] = "instant"
        p["options"] = {
            "reduceOptions": {"calcs": ["lastNotNull"], "values": False},
            "colorMode": "value",
            "graphMode": "none",
            "textMode": "auto",
            "justifyMode": "auto",
        }
        p["fieldConfig"]["defaults"]["noValue"] = "0"
    elif kind == "logs":
        p["options"] = {
            "showTime": True,
            "showLabels": False,
            "showCommonLabels": False,
            "wrapLogMessage": True,
            "prettifyLogMessage": True,
            "enableLogDetails": True,
            "sortOrder": "Ascending",
            "dedupStrategy": "none",
        }
    elif kind == "timeseries":
        p["fieldConfig"]["defaults"]["custom"] = {
            "drawStyle": "line",
            "lineWidth": 2,
            "fillOpacity": 12,
            "gradientMode": "opacity",
            "spanNulls": False,
            "showPoints": "never",
        }
        p["options"] = {
            "legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]},
            "tooltip": {"mode": "multi"},
        }
    board["panels"].append(p)
    return p


def banner(board, title, text):
    board["panels"].append(
        {
            "id": 1,
            "type": "text",
            "title": title,
            "gridPos": {"x": 0, "y": 0, "w": 24, "h": 3},
            "options": {"mode": "markdown", "content": text},
        }
    )


def build():
    ROOT.mkdir(parents=True, exist_ok=True)
    a = base("agent", "Follow a Folio run: messages, model calls, tools, memory compaction and outcomes.")
    banner(
        a,
        "A clearer view of every run",
        "Choose a deployment and paste a Run ID to follow one conversation. Expand an event for its fields. Message content is opt-in; timings and step metadata are always available.",
    )
    q = selector("agent") + ' | run_id=~"$run_id"'
    for i, (title, event, color) in enumerate(
        [
            ("Runs started", 'event="run.started"', "green"),
            ("Completed", 'event="run.finished" | status="completed"', "green"),
            ("Model calls", 'event="model.started"', "blue"),
            ("Tool calls", 'event="tool.started"', "purple"),
        ]
    ):
        condition = " | " + event
        panel(a, title, "stat", "sum(count_over_time(" + q + condition + "[$__range]))", i * 6, 3, 6, 4, color=color)
    panel(
        a,
        "Run duration · p95",
        "timeseries",
        "quantile_over_time(0.95,"
        + q
        + ' | event="run.finished" | unwrap duration_ms | __error__="" [$__auto]) by(deployment)',
        0,
        7,
        12,
        7,
        "ms",
        "green",
    )
    panel(
        a,
        "Model latency · by phase",
        "timeseries",
        "avg_over_time(" + q + ' | event="model.finished" | unwrap duration_ms | __error__="" [$__auto]) by (phase)',
        12,
        7,
        12,
        7,
        "ms",
        "blue",
    )
    panel(
        a,
        "Tool activity · calls per interval",
        "timeseries",
        "sum by(name)(count_over_time(" + q + ' | event="tool.finished" [$__auto]))',
        0,
        14,
        12,
        7,
        color="purple",
    )
    panel(
        a,
        "Working context · estimated input",
        "timeseries",
        "max_over_time(" + q + ' | event="context.usage" | unwrap estimated_input | __error__="" [$__auto]) by(phase)',
        12,
        14,
        12,
        7,
        color="orange",
    )
    panel(a, "Run timeline · expand events for details", "logs", q, 0, 21, 24, 12)
    panel(a, "Messages and acknowledgements", "logs", q + ' | event=~"user.message|assistant.message"', 0, 33, 12, 10)
    panel(
        a,
        "Errors, interruptions and rate-limit waits",
        "logs",
        q + ' | event=~".*failed|.*error|.*exception|.*cancelled|model.waiting"',
        12,
        33,
        12,
        10,
    )
    b = base("app", "Application health, request latency, stream failures and safe exception metadata.")
    banner(
        b,
        "Folio application health",
        "Start with error and disconnect panels, then follow a run in Agent workspace. Request completion measures the full response stream, not just HTTP headers. Empty charts mean no events in the selected range.",
    )
    q = selector("app")
    for i, (title, condition, color) in enumerate(
        [
            ("Requests", 'event="request.finished"', "blue"),
            ("Server exceptions", 'event="request.exception"', "red"),
            ("Interrupted streams", 'event="request.finished" | status="disconnected"', "orange"),
            ("Browser chat errors", 'event=~"chat.connection_failed|chat.stream_incomplete"', "red"),
        ]
    ):
        panel(
            b,
            title,
            "stat",
            "sum(count_over_time(" + q + " | " + condition + " [$__range]))",
            i * 6,
            3,
            6,
            4,
            color=color,
        )
    panel(
        b,
        "Request duration · p95 by route",
        "timeseries",
        "quantile_over_time(0.95,"
        + q
        + ' | event="request.finished" | unwrap duration_ms | __error__="" [$__auto]) by(route)',
        0,
        7,
        12,
        8,
        "ms",
        "blue",
    )
    panel(
        b,
        "Requests · by status",
        "timeseries",
        "sum by(status_code)(count_over_time(" + q + ' | event="request.finished" [$__auto]))',
        12,
        7,
        12,
        8,
        color="green",
    )
    panel(b, "Errors and safe exception frames", "logs", q + ' | level=~"error|warning"', 0, 15, 24, 12)
    panel(
        b,
        "Browser stream failures · correlate request_id and run_id",
        "logs",
        q + ' | event=~"chat.connection_failed|chat.stream_incomplete"',
        0,
        27,
        12,
        10,
    )
    panel(b, "Request timeline", "logs", q + ' | event="request.finished"', 12, 27, 12, 10)
    for name, board in (("agent", a), ("app", b)):
        (ROOT / (name + ".json")).write_text(json.dumps(board, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    build()
