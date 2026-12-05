"""Narrow, read-only broker adapters. No order placement endpoints are exposed."""

import json
from urllib.parse import urlsplit, urlunsplit

import httpx

from folio.models import Holding
from folio.research import ResearchError, public_addresses, public_url


class IntegrationError(Exception):
    pass


def openalgo_url(value: str) -> str:
    try:
        url = public_url(value.strip())
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.path != "/" or parts.query or parts.fragment:
            raise ValueError()
        return url.rstrip("/")
    except (ResearchError, ValueError):
        raise IntegrationError("Use your OpenAlgo instance's public HTTPS address, without a path or query.") from None


async def openalgo_holdings(settings, connection=None) -> list[dict]:
    try:
        base_url = settings.openalgo_base_url.rstrip("/")
        key = settings.openalgo_api_key
        headers, extensions = {}, {}
        if connection:
            base_url = openalgo_url(connection["base_url"])
            key = connection["api_key"]
            parts = urlsplit(base_url)
            address = (await public_addresses(parts.hostname))[0]
            authority = f"[{address}]" if ":" in address else address
            base_url = urlunsplit(("https", authority, "", "", ""))
            headers = {"Host": parts.netloc}
            extensions = {"sni_hostname": parts.hostname}
        async with httpx.AsyncClient(timeout=25, follow_redirects=False, trust_env=False) as client:
            async with client.stream(
                "POST", base_url + "/api/v1/holdings", json={"apikey": key}, headers=headers, extensions=extensions
            ) as response:
                response.raise_for_status()
                if response.is_redirect:
                    raise ValueError("Redirect rejected")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 1_000_000:
                        raise ValueError("Holdings response too large")
                payload = json.loads(body)
        if payload.get("status") != "success":
            raise IntegrationError("OpenAlgo rejected the request. Check its broker session and API key.")
        data = payload["data"]["holdings"]
        if not isinstance(data, list):
            raise ValueError("Invalid holdings payload")
        rows = []
        for row in data:
            if float(row.get("quantity") or 0) <= 0:
                continue
            # OpenAlgo's documented response may omit prices. Never derive prices from P&L.
            rows.append(
                Holding(
                    symbol=row["symbol"],
                    exchange=row.get("exchange", "NSE"),
                    quantity=row["quantity"],
                    average_price=row.get("average_price"),
                    last_price=row.get("ltp", row.get("last_price")),
                ).model_dump()
            )
        return rows
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, ResearchError):
        raise IntegrationError(
            "OpenAlgo holdings are unavailable. Check the service, broker login and API permissions."
        ) from None


async def zerodha_holdings(settings, token: str) -> list[dict]:
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            response = await client.get(
                "https://api.kite.trade/portfolio/holdings",
                headers={"X-Kite-Version": "3", "Authorization": f"token {settings.zerodha_api_key}:{token}"},
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("status", "success") != "success" or not isinstance(payload.get("data"), list):
                raise ValueError("Invalid holdings payload")
            data = payload["data"]
        return [
            Holding(
                symbol=row["tradingsymbol"],
                exchange=row.get("exchange", "NSE"),
                quantity=float(row.get("quantity", 0)) + float(row.get("t1_quantity", 0)),
                average_price=row.get("average_price"),
                last_price=row.get("last_price"),
            ).model_dump()
            for row in data
            if float(row.get("quantity", 0)) + float(row.get("t1_quantity", 0)) > 0
        ]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise IntegrationError("Zerodha holdings are unavailable. Reconnect if the session expired.") from None
