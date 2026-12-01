"""Klient API Pstryk (https://api.pstryk.pl/integrations/swagger/)."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

import aiohttp

from .const import API_BASE_URL, API_MAX_REQUESTS_PER_HOUR, API_TIMEOUT
from .planner import PriceSlot
from .usage import DayUsage, parse_daily_usage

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
                net=_to_float(pricing.get("price_net")),
                tge=_to_float(pricing.get("tge_price")),
                dist=_to_float(pricing.get("dist_price")),
                service=_to_float(pricing.get("service_price")),
                vat=_to_float(pricing.get("vat_component")),
                excise=_to_float(pricing.get("excise_component")),
            )
        )
    slots.sort(key=lambda s: s.start)
    return slots


class PstrykApi:
    """Minimalny, asynchroniczny klient API Pstryk."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self._session = session
        self._api_key = api_key.strip()
        # Znaczniki czasu wysłanych zapytań – regulamin API: max 3 na godzinę
        self.request_log: deque[datetime] = deque()

    def _prune(self, now: datetime) -> None:
        while self.request_log and now - self.request_log[0] >= timedelta(hours=1):
            self.request_log.popleft()

    def requests_last_hour(self) -> int:
        """Liczba zapytań wysłanych w ostatniej godzinie."""
        self._prune(datetime.now(timezone.utc))
        return len(self.request_log)

    def budget_left(self, reserve: int = 0) -> bool:
        """Czy można wysłać zapytanie, zostawiając `reserve` wolnych miejsc."""
        return self.requests_last_hour() < API_MAX_REQUESTS_PER_HOUR - reserve

    def _take_slot(self) -> None:
        now = datetime.now(timezone.utc)
        self._prune(now)
        if len(self.request_log) >= API_MAX_REQUESTS_PER_HOUR:
            wait = (self.request_log[0] + timedelta(hours=1) - now).total_seconds()
            raise PstrykRateLimitError(max(wait, 1.0))
        self.request_log.append(now)

    async def _get(self, params: dict[str, str]) -> dict[str, Any]:
        headers = {"Authorization": self._api_key, "Accept": "application/json"}
        last_err: Exception | None = None
        # Każda próba (także ponowienie) liczy się do limitu zapytań
        for attempt, delay in enumerate((0, 5)):
            if delay:
                await asyncio.sleep(delay)
            self._take_slot()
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

    async def async_get_daily_usage(
        self, window_start: datetime, window_end: datetime, tz: tzinfo
    ) -> list[DayUsage]:
        """Dobowe zużycie, oddanie i koszty z licznika."""
        payload = await self._get(
            {
                "metrics": "meter_values,cost",
                "resolution": "day",
                "for_tz": "Europe/Warsaw",
                "window_start": _iso_utc(window_start),
                "window_end": _iso_utc(window_end),
            }
        )
        return parse_daily_usage(payload, tz)

    async def async_get_monthly_usage(
        self, window_start: datetime, window_end: datetime, tz: tzinfo
    ) -> list[DayUsage]:
        """Miesięczne zużycie, oddanie i koszty (do podsumowań rocznych)."""
        payload = await self._get(
            {
                "metrics": "meter_values,cost",
                "resolution": "month",
                "for_tz": "Europe/Warsaw",
                "window_start": _iso_utc(window_start),
                "window_end": _iso_utc(window_end),
            }
        )
        return parse_daily_usage(payload, tz)
