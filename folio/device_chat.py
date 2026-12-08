"""Authenticated inference transport. All model work is delegated to the browser."""

import asyncio
import json
from pathlib import Path

from fastapi import WebSocketDisconnect

from folio.agent import Model, ModelError
from folio.tools import tool_definitions

MODELS = json.loads((Path(__file__).parent / "static/device-models.json").read_text(encoding="utf-8"))
MODEL_IDS = {model["id"] for model in MODELS}


async def receive_packet(socket):
    raw = await socket.receive_text()
    if len(raw.encode("utf-8")) > 65536:
        raise ModelError("The browser sent an oversized inference packet.")
    packet = json.loads(raw)
    if not isinstance(packet, dict):
        raise ModelError("Invalid browser inference packet.")
    return packet


class BrowserModel(Model):
    def __init__(self, settings, socket, model_id):
        super().__init__(settings)
        self.socket, self.model_id = socket, model_id
        self.incoming = asyncio.Queue(maxsize=32)
        self.request_id = 0

    async def _stream(self, messages, include_tools, max_tokens):
        self.check_context(messages, include_tools, min(max_tokens, 1024))
        self.request_id += 1
        request_id = str(self.request_id)
        await self.socket.send_json(
            {
                "type": "inference_request",
                "request_id": request_id,
                "messages": messages,
                "tools": tool_definitions() if include_tools else [],
                "max_tokens": min(max_tokens, 1024),
            }
        )
        count, total = 0, 0
        while True:
            packet = await self.incoming.get()
            if packet.get("request_id") != request_id:
                raise ModelError("The browser response does not match the current generation.")
            if packet.get("type") == "inference_error":
                raise ModelError(str(packet.get("message") or "On-device generation failed.")[:500])
            if packet.get("type") == "inference_done":
                return
            if packet.get("type") != "inference_delta" or not isinstance(packet.get("delta"), dict):
                raise ModelError("Invalid browser inference response.")
            delta = packet["delta"]
            count += 1
            total += len(json.dumps(delta, ensure_ascii=False).encode("utf-8"))
            if count > 4096 or total > 131072:
                raise ModelError("On-device generation exceeded its response limit.")
            if set(delta) - {"content", "tool_calls", "_usage", "_finish_reason"}:
                raise ModelError("Invalid browser inference fields.")
            if "content" in delta and not isinstance(delta["content"], str):
                raise ModelError("Invalid browser text response.")
            if "_usage" in delta:
                if not isinstance(delta["_usage"], dict):
                    raise ModelError("Invalid browser usage response.")
                delta["_usage"] = {**delta["_usage"], "inference": "on_device", "model": self.model_id}
            if "tool_calls" in delta:
                calls = delta["tool_calls"]
                if not isinstance(calls, list) or len(calls) > 4:
                    raise ModelError("Invalid browser tool request.")
                for call in calls:
                    if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                        raise ModelError("Invalid browser tool request.")
                    function = call["function"]
                    if not isinstance(function.get("name"), str) or not isinstance(function.get("arguments"), str):
                        raise ModelError("Invalid browser tool arguments.")
                    index = call.get("index", 0)
                    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < 4:
                        raise ModelError("Invalid browser tool index.")
                    if not isinstance(call.get("id", ""), str) or len(call.get("id", "")) > 128:
                        raise ModelError("Invalid browser tool identifier.")
                    if len(function["name"]) > 64 or len(function["arguments"]) > 16384:
                        raise ModelError("Browser tool arguments exceeded their limit.")
            yield delta

    async def receive(self):
        while True:
            packet = await receive_packet(self.socket)
            if packet.get("type") == "cancel":
                return
            await self.incoming.put(packet)


async def drive_browser_agent(socket, agent, account, conversation, text, model):
    async def drive():
        async for event in agent.run(account["id"], account["email"], conversation, text):
            await socket.send_json({"type": "event", "event": event})

    running = asyncio.create_task(drive())
    receiver = asyncio.create_task(model.receive())
    try:
        done, _ = await asyncio.wait({running, receiver}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            try:
                task.result()
            except (WebSocketDisconnect, ModelError, ValueError, RuntimeError):
                pass
    finally:
        for task in (running, receiver):
            if not task.done():
                task.cancel()
        await asyncio.gather(running, receiver, return_exceptions=True)
