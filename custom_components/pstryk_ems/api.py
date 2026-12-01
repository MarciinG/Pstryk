"""Klient API Pstryk (https://api.pstryk.pl/integrations/swagger/)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any

import aiohttp

from .const import API_BASE_URL, API_TIMEOUT
from .planner import PriceSlot

_LOGGER = logging.getLogger(__name__)


class PstrykError(Exception):
    """Ogólny błąd API."""


class PstrykAuthError(PstrykError):
    """Nieprawidłowy lub unieważniony klucz API."""


class PstrykRateLimitError(PstrykError):
    """Przekroczony limit zapytań."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"Przekroczony limit zapytań, ponów za {retry_after:.0f} s")
        self.retry_after = retry_after


def _iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ".").strip())
    except ValueError:
        return None


def _parse_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_pricing(payload: dict[str, Any]) -> list[PriceSlot]:
    """Zamienia odpowiedź unified-metrics (metrics=pricing) na listę przedziałów."""
    slots: list[PriceSlot] = []
    for frame in payload.get("frames") or []:
        if not isinstance(frame, dict) or "start" not in frame or "end" not in frame:
            continue
        pricing = (frame.get("metrics") or {}).get("pricing") or {}
        buy = _to_float(pricing.get("price_gross", frame.get("price_gross")))
        sell = _to_float(
            pricing.get("price_prosumer_gross", frame.get("price_prosumer_gross"))
        )
        slots.append(
            PriceSlot(
                start=_parse_dt(frame["start"]),
                end=_parse_dt(frame["end"]),
                buy=buy,
                sell=sell,
                is_cheap=bool(pricing.get("is_cheap", False)),
                is_expensive=bool(pricing.get("is_expensive", False)),
            )
        )
    slots.sort(key=lambda s: s.start)
    return slots


class PstrykApi:
    """Minimalny, asynchroniczny klient API Pstryk."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self._session = session
        self._api_key = api_key.strip()

    async def _get(self, params: dict[str, str]) -> dict[str, Any]:
        headers = {"Authorization": self._api_key, "Accept": "application/json"}
        last_err: Exception | None = None
        for attempt, delay in enumerate((0, 2, 5)):
            if delay:
                await asyncio.sleep(delay)
            try:
                async with self._session.get(
                    API_BASE_URL,
                    params=params,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                ) as resp:
                    if resp.status in (401, 403):
                        raise PstrykAuthError("Nieprawidłowy klucz API")
                    if resp.status == 429:
                        retry_after = 3600.0
                        if raw := resp.headers.get("Retry-After"):
                            try:
                                retry_after = float(raw)
                            except ValueError:
                                pass
                        raise PstrykRateLimitError(retry_after)
                    if resp.status >= 500:
                        last_err = PstrykError(f"Błąd serwera Pstryk: HTTP {resp.status}")
                        _LOGGER.debug("Próba %s: %s", attempt + 1, last_err)
                        continue
                    if resp.status != 200:
                        text = await resp.text()
                        raise PstrykError(f"HTTP {resp.status}: {text[:200]}")
                    return await resp.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                last_err = PstrykError(f"Błąd połączenia z API Pstryk: {err}")
                _LOGGER.debug("Próba %s: %s", attempt + 1, err)
        raise last_err or PstrykError("Nieznany błąd API")

    async def async_get_prices(
        self, window_start: datetime, window_end: datetime
    ) -> list[PriceSlot]:
        """Pobiera ceny zakupu i sprzedaży w zadanym oknie czasowym."""
        payload = await self._get(
            {
                "metrics": "pricing",
                "resolution": "hour",
                "window_start": _iso_utc(window_start),
                "window_end": _iso_utc(window_end),
            }
        )
        return parse_pricing(payload)
