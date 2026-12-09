"""Send a harmless connection-check event; never print Grafana credentials."""

import asyncio
import json
import time

import httpx

from folio.observability import Observability
from folio.settings import Settings


async def main():
    settings = Settings()
    if not settings.grafana_loki_url:
        raise SystemExit("Add all three GRAFANA_LOKI settings to .env first.")
    observer = Observability(settings)
    items = [
        (
            str(time.time_ns()),
            "app",
            "info",
            json.dumps({"event": "telemetry.connection_check", "component": "app", "level": "info"}),
        )
    ]
    async with httpx.AsyncClient(
        auth=(settings.grafana_loki_username, settings.grafana_loki_token.get_secret_value()),
        timeout=5,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        if not await observer.deliver(client, items):
            raise SystemExit("Grafana rejected the test. Check the URL, instance ID, and logs:write scope.")
    print('Grafana accepted the test event. Open Explore and search {service_name="folio"}.')


if __name__ == "__main__":
    asyncio.run(main())
