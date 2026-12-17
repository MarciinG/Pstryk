"""Taryfy dystrybucyjne (G11 / G12 / G12w) i polskie dni wolne – bez zależności od HA.

Energa-Operator (i większość OSD) – strefy pozaszczytowe:
    G12  – codziennie 13–15 i 22–6
    G12w – w dni robocze 13–15 i 22–6, w soboty, niedziele i święta przez całą dobę
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from functools import lru_cache

from .const import TARIFF_API, TARIFF_G11, TARIFF_G12, TARIFF_G12W
from .planner import PriceSlot


def easter(year: int) -> date:
    """Niedziela Wielkanocna (algorytm Meeusa/Jonesa/Butchera)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=8)
def polish_holidays(year: int) -> frozenset[date]:
    """Ustawowe dni wolne od pracy w Polsce."""
    e = easter(year)
    days = {
        date(year, 1, 1),  # Nowy Rok
        date(year, 1, 6),  # Trzech Króli
        e,  # Wielkanoc
        e + timedelta(days=1),  # Poniedziałek Wielkanocny
        date(year, 5, 1),
        date(year, 5, 3),
        e + timedelta(days=49),  # Zielone Świątki
        e + timedelta(days=60),  # Boże Ciało
        date(year, 8, 15),
        date(year, 11, 1),
        date(year, 11, 11),
        date(year, 12, 25),
        date(year, 12, 26),
    }
    if year >= 2025:
        days.add(date(year, 12, 24))  # Wigilia – dzień wolny od 2025 r.
    return frozenset(days)


def is_free_day(day: date) -> bool:
    """Sobota, niedziela albo święto."""
    return day.weekday() >= 5 or day in polish_holidays(day.year)


def is_offpeak(kind: str, local: datetime) -> bool:
    """Czy chwila (czas lokalny) wypada w tańszej strefie dystrybucji."""
    if kind not in (TARIFF_G12, TARIFF_G12W):
        return False
    if kind == TARIFF_G12W and is_free_day(local.date()):
        return True
    hour = local.hour
    return hour >= 22 or hour < 6 or 13 <= hour < 15


@dataclass(frozen=True)
class Tariff:
    """Stawki dystrybucji (netto, PLN/kWh) i VAT."""

    kind: str = TARIFF_API
    peak: float = 0.4017
    off: float = 0.0851
    base: float = 0.3485  # G11 – oraz stawka, którą zakładamy w cenie z API
    vat: float = 23

    @property
    def vat_factor(self) -> float:
        return 1 + self.vat / 100

    def dist_net(self, local: datetime) -> float:
        """Stawka dystrybucji netto w danej chwili."""
        if self.kind in (TARIFF_G12, TARIFF_G12W):
            return self.off if is_offpeak(self.kind, local) else self.peak
        return self.base

    def dist_gross(self, local: datetime) -> float:
        return self.dist_net(local) * self.vat_factor


def api_dist_varies(slots: list[PriceSlot], tz: tzinfo) -> bool:
    """Czy składnik dystrybucji z API zmienia się w ciągu doby (API zna już taryfę strefową)."""
    by_day: dict[date, list[float]] = {}
    for s in slots:
        if s.dist is not None and s.source != "pse":
            by_day.setdefault(s.start.astimezone(tz).date(), []).append(s.dist)
    return any(max(v) - min(v) > 0.02 for v in by_day.values() if len(v) > 1)


def apply_tariff(slots: list[PriceSlot], tariff: Tariff, tz: tzinfo) -> list[PriceSlot]:
    """Koryguje ceny zakupu o strefową stawkę dystrybucji.

    Stosowane, gdy API podaje płaską dystrybucję (jak w G11), a odbiorca ma G12/G12w.
    Różnica między stawką strefową a stawką zawartą w cenie (pole `dist`, netto,
    a gdy go brak – stawka bazowa G11) jest doliczana z VAT. Gdy API już różnicuje
    dystrybucję w ciągu doby, ceny zostają bez zmian.
    """
    if tariff.kind in (TARIFF_API, TARIFF_G11) or api_dist_varies(slots, tz):
        return slots
    out: list[PriceSlot] = []
    for s in slots:
        if s.buy is None or s.source == "pse":  # ceny z PSE liczone są już ze strefami
            out.append(s)
            continue
        included = s.dist if s.dist is not None else tariff.base
        rate = tariff.dist_net(s.start.astimezone(tz))
        out.append(
            replace(
                s,
                buy=round(s.buy + (rate - included) * tariff.vat_factor, 4),
                dist=rate,
            )
        )
    return out


def dist_gross_of(slot: PriceSlot, tariff: Tariff, tz: tzinfo) -> float:
    """Część ceny brutto, która jest opłatą dystrybucyjną (płaconą zawsze gotówką w net-billingu)."""
    if tariff.kind == TARIFF_API:
        if slot.dist is not None:
            return slot.dist * tariff.vat_factor
        return tariff.base * tariff.vat_factor
    return tariff.dist_gross(slot.start.astimezone(tz))
