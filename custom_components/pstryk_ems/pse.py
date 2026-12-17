"""Ceny z publicznego API PSE (Rynkowa Cena Energii, RCE) – bez klucza i limitów Pstryka.

Cena zakupu liczona jest wzorem:
    (RCE + marża sprzedawcy + dystrybucja w danej strefie) × (1 + VAT)
a wartość energii oddanej (depozyt net-billingu):
    max(RCE, 0) × współczynnik (1,23 dla prosumentów net-billingu)

RCE jest publikowana w kwadransach (od X 2025) – uśredniamy ją do pełnych godzin.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any

import aiohttp

from .const import API_TIMEOUT, PSE_API_URL
from .planner import PriceSlot
from .tariff import Tariff

_LOGGER = logging.getLogger(__name__)


class PseError(Exception):
    """Błąd pobierania cen z PSE."""


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00").replace(" ", "T"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _period_minutes(period: Any) -> int:
    """Długość okresu z opisu „00:00 - 00:15” (domyślnie kwadrans)."""
    try:
        a, b = (x.strip() for x in str(period).split("-"))
        ha, ma = (int(x) for x in a.split(":"))
        hb, mb = (int(x) for x in b.split(":"))
    except (TypeError, ValueError):
        return 15
    return (hb * 60 + mb - ha * 60 - ma) % 1440 or 15


def parse_rce(records: list[dict[str, Any]]) -> dict[datetime, float]:
    """RCE (PLN/MWh) uśredniona do pełnych godzin UTC.

    `dtime_utc` oznacza koniec kwadransa (np. 00:15 = okres 00:00–00:15).
    """
    acc: dict[datetime, list[float]] = {}
    for rec in records:
        try:
            end = _parse_utc(rec["dtime_utc"])
            price = float(rec["rce_pln"])
        except (KeyError, TypeError, ValueError):
            continue
        start = end - timedelta(minutes=_period_minutes(rec.get("period")))
        hour = start.replace(minute=0, second=0, microsecond=0)
        acc.setdefault(hour, []).append(price)
    return {h: sum(v) / len(v) for h, v in acc.items() if v}


def build_slots(
    rce: dict[datetime, float],
    tariff: Tariff,
    adder: float,
    sell_factor: float,
    tz: tzinfo,
) -> list[PriceSlot]:
    """Przedziały godzinowe z ceną zakupu i sprzedaży wyliczoną z RCE."""
    slots: list[PriceSlot] = []
    for start in sorted(rce):
        mwh = rce[start]
        energy = mwh / 1000
        dist = tariff.dist_net(start.astimezone(tz))
        net = energy + adder + dist
        slots.append(
            PriceSlot(
                start=start,
                end=start + timedelta(hours=1),
                buy=round(net * tariff.vat_factor, 4),
                sell=round(max(energy, 0.0) * sell_factor, 4),
                net=round(net, 4),
                tge=round(energy, 4),
                dist=dist,
                service=adder,
                vat=round(net * tariff.vat / 100, 4),
                source="pse",
            )
        )
    return slots


async def async_fetch_rce(
    session: aiohttp.ClientSession, days: list[date]
) -> dict[datetime, float]:
    """Pobiera RCE dla podanych dób handlowych (brak danych na jutro to nie błąd)."""
    if not days:
        return {}
    first, last = min(days), max(days)
    params = {
        "$filter": f"business_date ge '{first.isoformat()}' and business_date le '{last.isoformat()}'",
        "$select": "dtime_utc,period,rce_pln,business_date",
        "$first": "500",
    }
    records: list[dict[str, Any]] = []
    url: str | None = PSE_API_URL
    try:
        while url:
            async with session.get(
                url,
                params=params if url == PSE_API_URL else None,
                headers={"Accept": "application/json"},
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                if resp.status != 200:
                    raise PseError(f"PSE: HTTP {resp.status}")
                payload = await resp.json(content_type=None)
            records.extend(payload.get("value") or [])
            url = payload.get("nextLink")
            if len(records) > 2000:  # zabezpieczenie przed zapętleniem stronicowania
                break
    except (aiohttp.ClientError, asyncio.TimeoutError) as err:
        raise PseError(f"Błąd połączenia z API PSE: {err}") from err
    return parse_rce(records)
