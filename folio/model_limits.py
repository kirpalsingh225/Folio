"""Pace OpenRouter starts across hosts without holding a DB lock while waiting."""

import asyncio
import hashlib
import time
from email.utils import parsedate_to_datetime


class ModelPacer:
    def __init__(self, settings, store=None):
        self.settings, self.store = settings, store
        identity = settings.openrouter_base_url.rstrip("/") + "\n" + settings.openrouter_api_key
        self.key = "model:openrouter:" + hashlib.sha256(identity.encode()).hexdigest()
        self.next_start = 0.0
        self.lock = asyncio.Lock()

    def _claim(self, cooldown=None):
        with self.store.db() as db:
            db.begin_write()
            current = (
                float(db.execute("SELECT EXTRACT(EPOCH FROM clock_timestamp()) AS ts").fetchone()["ts"])
                if self.store.postgres
                else time.time()
            )
            row = db.execute("SELECT reset FROM limits WHERE key=?", (self.key,)).fetchone()
            next_start = float(row["reset"]) if row else 0.0
            if cooldown is None and next_start > current:
                return next_start - current
            next_start = (
                max(next_start, current + cooldown)
                if cooldown is not None
                else current + 60 / self.settings.openrouter_requests_per_minute
            )
            db.execute(
                "INSERT INTO limits VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET count=excluded.count,reset=excluded.reset",
                (self.key, 1, next_start),
            )
            return 0.0

    async def wait(self):
        while True:
            if self.store is not None:
                delay = await asyncio.to_thread(self._claim)
            else:
                async with self.lock:
                    current = time.monotonic()
                    delay = max(0, self.next_start - current)
                    if not delay:
                        self.next_start = current + 60 / self.settings.openrouter_requests_per_minute
            if delay <= 0:
                return
            yield delay
            await asyncio.sleep(min(delay, 60))

    async def cooldown(self, retry_after):
        delay = 60.0
        try:
            delay = float(retry_after)
        except (TypeError, ValueError):
            try:
                delay = parsedate_to_datetime(retry_after).timestamp() - time.time()
            except (TypeError, ValueError, OverflowError):
                pass
        # Non-finite or malformed upstream hints must not bypass pacing.
        import math

        delay = min(86400, max(1, delay)) if math.isfinite(delay) else 60.0
        if self.store is not None:
            await asyncio.to_thread(self._claim, delay)
        else:
            async with self.lock:
                self.next_start = max(self.next_start, time.monotonic() + delay)
