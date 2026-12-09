"""Structured app/agent events and bounded, nonblocking Grafana Loki delivery."""

import asyncio
import contextvars
import json
import math
import re
import sys
import time
import traceback
from collections import defaultdict
from contextlib import contextmanager
from uuid import uuid4

import httpx

_current = contextvars.ContextVar("folio_observability", default=(None, {}))
_FIELDS = {
    "request_id",
    "run_id",
    "call_id",
    "step",
    "name",
    "phase",
    "provider",
    "model",
    "status",
    "status_code",
    "duration_ms",
    "input_chars",
    "output_chars",
    "message_chars",
    "estimated_input",
    "estimated_output",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "source_count",
    "argument_fields",
    "result_fields",
    "result_bytes",
    "method",
    "route",
    "response_bytes",
    "error_type",
    "frames",
    "message",
    "finish_reason",
    "wait_seconds",
    "dropped_total",
    "batch_count",
    "attempt",
    "content",
    "arguments",
    "result",
}
_SENSITIVE = re.compile(r"password|secret|token|authorization|cookie|api.?key|verifier|database.?url", re.I)


def redact(value, depth=0):
    if depth > 5:
        return "[nested data omitted]"
    if isinstance(value, dict):
        return {
            str(k)[:80]: "[redacted]" if _SENSITIVE.search(str(k)) else redact(v, depth + 1)
            for k, v in list(value.items())[:40]
        }
    if isinstance(value, list):
        return [redact(v, depth + 1) for v in value[:30]]
    if isinstance(value, str):
        value = re.sub(r"(?i)(bearer\s+|sk-or-v1-|sk-)[\w.-]+", "[redacted credential]", value)
        value = re.sub(r"(?i)(password|token|secret|api[_-]?key)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", value)
        value = re.sub(r"https?://[^\s\"<>]+", lambda m: m[0].split("?", 1)[0].split("#", 1)[0], value)
        return value[:4096]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return type(value).__name__


@contextmanager
def bind(observer=None, **fields):
    existing, context = _current.get()
    token = _current.set((observer or existing, {**context, **fields}))
    try:
        yield
    finally:
        _current.reset(token)


def context():
    return _current.get()[1]


def event(component, event_name, level="info", **fields):
    observer, linked = _current.get()
    if observer is not None:
        observer.emit(component, event_name, level, **{**linked, **fields})


def exception(component, event_name, exc, **fields):
    event(
        component,
        event_name,
        "error",
        error_type=type(exc).__name__,
        frames=[
            {"file": frame.filename.replace("\\", "/").rsplit("/", 1)[-1], "line": frame.lineno, "function": frame.name}
            for frame in traceback.extract_tb(exc.__traceback__)[-12:]
        ],
        **fields,
    )


class Observability:
    def __init__(self, settings):
        self.settings = settings
        self.deployment = settings.observability_deployment
        if self.deployment == "local" and settings.app_env == "production":
            from urllib.parse import urlsplit

            host = urlsplit(settings.app_base_url).hostname or ""
            self.deployment = (
                "modal" if host.endswith(".modal.run") else "render" if host.endswith(".onrender.com") else "production"
            )
        self.queue = asyncio.Queue(maxsize=settings.observability_queue_size)
        self.task = None
        self.dropped = 0

    def emit(self, component, event_name, level="info", **fields):
        if not self.settings.observability_enabled:
            return
        payload = {"timestamp": time.time(), "component": component, "event": event_name, "level": level}
        for key, value in fields.items():
            if key not in _FIELDS:
                continue
            if key in {"content", "arguments", "result"} and not self.settings.observability_capture_content:
                continue
            payload[key] = redact(value)
        line = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(line.encode("utf-8")) > 16384:
            for key in ("content", "arguments", "result"):
                if key in payload:
                    payload[key] = "[omitted: event size limit]"
            line = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        for key in type(self.settings).model_fields:
            if _SENSITIVE.search(key):
                secret = getattr(self.settings, key)
                if hasattr(secret, "get_secret_value"):
                    secret = secret.get_secret_value()
                if isinstance(secret, str) and len(secret) >= 6:
                    line = line.replace(json.dumps(secret, ensure_ascii=False)[1:-1], "[redacted configured secret]")
        self.stdout(line)
        if self.settings.grafana_loki_url:
            try:
                self.queue.put_nowait((str(time.time_ns()), component, level, line))
            except asyncio.QueueFull:
                self.dropped += 1
                if self.dropped & (self.dropped - 1) == 0:
                    self.stdout(
                        json.dumps(
                            {
                                "component": "app",
                                "event": "telemetry.queue_full",
                                "level": "warning",
                                "dropped_total": self.dropped,
                            }
                        )
                    )

    @staticmethod
    def stdout(line):
        try:
            print(line, file=sys.stdout, flush=True)
        except (OSError, UnicodeError):
            pass

    async def start(self):
        if self.settings.observability_enabled and self.settings.grafana_loki_url:
            self.task = asyncio.create_task(self.worker())
        self.emit("app", "app.started")

    async def stop(self):
        self.emit("app", "app.stopping")
        if self.task:
            try:
                await asyncio.wait_for(self.queue.join(), timeout=5)
            except TimeoutError:
                self.stdout(
                    json.dumps(
                        {
                            "component": "app",
                            "event": "telemetry.shutdown_pending",
                            "level": "warning",
                            "batch_count": self.queue.qsize(),
                        }
                    )
                )
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    def batch_payload(self, items):
        groups = defaultdict(list)
        for timestamp, component, level, line in items:
            groups[(component, level)].append([timestamp, line])
        return {
            "streams": [
                {
                    "stream": {
                        "service_name": "folio",
                        "component": component,
                        "level": level,
                        "environment": self.settings.app_env,
                        "deployment": self.deployment,
                    },
                    "values": sorted(values, key=lambda v: int(v[0])),
                }
                for (component, level), values in groups.items()
            ]
        }

    async def deliver(self, client, items):
        payload = self.batch_payload(items)
        for attempt in range(3):
            try:
                response = await client.post(self.settings.grafana_loki_url, json=payload)
                if response.status_code < 300:
                    return True
                retry = response.status_code == 429 or response.status_code >= 500
                status = response.status_code
            except httpx.HTTPError:
                retry, status = True, 0
            if not retry or attempt == 2:
                self.stdout(
                    json.dumps(
                        {
                            "component": "app",
                            "event": "telemetry.export_failed",
                            "level": "warning",
                            "status_code": status,
                            "batch_count": len(items),
                        }
                    )
                )
                return False
            await asyncio.sleep(0.5 * 2**attempt)
        return False

    async def worker(self):
        async with httpx.AsyncClient(
            auth=(self.settings.grafana_loki_username, self.settings.grafana_loki_token.get_secret_value()),
            timeout=5,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            while True:
                items = [await self.queue.get()]
                try:
                    await asyncio.sleep(self.settings.observability_flush_seconds)
                    while len(items) < self.settings.observability_batch_size:
                        try:
                            items.append(self.queue.get_nowait())
                        except asyncio.QueueEmpty:
                            break
                    if not await self.deliver(client, items):
                        self.dropped += len(items)
                        await asyncio.sleep(10)
                finally:
                    for _ in items:
                        self.queue.task_done()


class RequestLoggingMiddleware:
    def __init__(self, app, observer):
        self.app, self.observer = app, observer

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)
        request_id = uuid4().hex
        started = time.monotonic()
        status, total, completed, disconnected = 500, 0, False, False

        async def receive_logged():
            nonlocal disconnected
            packet = await receive()
            if packet["type"] in {"http.disconnect", "websocket.disconnect"}:
                disconnected = True
            return packet

        async def send_logged(packet):
            nonlocal status, total, completed
            if packet["type"] == "http.response.start":
                status = packet["status"]
                packet = {**packet, "headers": [*packet.get("headers", []), (b"x-request-id", request_id.encode())]}
            if packet["type"] == "http.response.body":
                total += len(packet.get("body", b""))
            await send(packet)
            if packet["type"] == "http.response.body" and not packet.get("more_body", False):
                completed = True
            if packet["type"] == "websocket.close":
                status, completed = packet.get("code", 1000), True

        with bind(self.observer, request_id=request_id):
            event("app", "request.started", method=scope.get("method", "WEBSOCKET"))
            try:
                await self.app(scope, receive_logged, send_logged)
            except asyncio.CancelledError:
                event("app", "request.cancelled", "warning")
                raise
            except Exception as exc:
                exception("app", "request.exception", exc)
                raise
            finally:
                route = getattr(scope.get("route"), "path", "<unmatched>")
                event(
                    "app",
                    "request.finished",
                    "error"
                    if status >= 500 and scope["type"] == "http"
                    else "warning"
                    if disconnected or not completed or (scope["type"] == "http" and status >= 400)
                    else "info",
                    method=scope.get("method", "WEBSOCKET"),
                    route=route,
                    status_code=status,
                    status="disconnected" if disconnected or not completed else "completed",
                    response_bytes=total,
                    duration_ms=round((time.monotonic() - started) * 1000),
                )
