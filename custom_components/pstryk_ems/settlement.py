"""Depozyt prosumencki: czy oszczędzanie na zakupie energii ma jeszcze wartość gotówkową.

Bez zależności od HA.

Jeśli wartość energii oddanej (depozyt) w ostatnich 12 miesiącach pokrywa rachunki
z zapasem, każda złotówka „zaoszczędzona” na zakupie tylko powiększa nadwyżkę depozytu,
której Pstryk nie wypłaca (a w net-billingu po 12 miesiącach zwracane jest tylko 20%).
Ładowanie magazynu z sieci daje wtedy wyłącznie straty sprawności i zużycie ogniw.

Rozliczenia:
    none        – brak rozliczania nadwyżek: oszczędność = pełna cena zakupu
    pstryk      – depozyt pokrywa cały rachunek (energia + dystrybucja);
                  pokryty → oszczędność na zakupie = 0
    net_billing – depozyt pokrywa tylko część energetyczną;
                  pokryty → realnie płacimy tylko dystrybucję, więc liczy się
                  jedynie różnica stawek dystrybucji (np. G12w szczyt/poza szczytem)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, tzinfo

from .const import (
    DEPOSIT_MIN_MONTHS,
    DEPOSIT_MONTHS,
    DEPOSIT_NO,
    DEPOSIT_YES,
    SETTLEMENT_NET_BILLING,
    SETTLEMENT_NONE,
    SETTLEMENT_PSTRYK,
)
from .planner import PriceSlot
from .tariff import Tariff, dist_gross_of
from .usage import DayUsage


@dataclass(frozen=True)
class DepositStatus:
    """Bilans depozytu z ostatnich miesięcy."""

    covers: bool
    source: str  # auto / manual / no_data / no_settlement
    months: int = 0
    cost: float = 0.0  # koszt zakupu brutto (PLN)
    billable: float = 0.0  # część rachunku, którą depozyt może pokryć (PLN)
    deposit: float = 0.0  # wartość energii oddanej (PLN)

    @property
    def balance(self) -> float:
        """Depozyt − pokrywalna część rachunku (PLN); > 0 = nadwyżka."""
        return self.deposit - self.billable


def _month_key(day: date) -> tuple[int, int]:
    return day.year, day.month


def deposit_status(
    months: list[DayUsage],
    current_month: DayUsage | None,
    today: date,
    settlement: str,
    mode: str,
    margin_percent: float,
    tariff: Tariff,
) -> DepositStatus:
    """Czy depozyt pokrywa rachunki (z zapasem `margin_percent`)."""
    if settlement == SETTLEMENT_NONE:
        return DepositStatus(covers=False, source="no_settlement")
    if mode == DEPOSIT_YES:
        return DepositStatus(covers=True, source="manual")
    if mode == DEPOSIT_NO:
        return DepositStatus(covers=False, source="manual")
    by_month = {_month_key(m.day): m for m in months}
    if current_month is not None:
        by_month[_month_key(current_month.day)] = current_month
    # Ostatnie 12 miesięcy kalendarzowych łącznie z bieżącym
    keys = []
    y, m = today.year, today.month
    for _ in range(DEPOSIT_MONTHS):
        keys.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    window = [by_month[k] for k in keys if k in by_month]
    cost = sum(d.cost for d in window)
    deposit = sum(d.export_value for d in window)
    imported = sum(d.import_kwh for d in window)
    if settlement == SETTLEMENT_NET_BILLING:
        billable = max(0.0, cost - imported * tariff.base * tariff.vat_factor)
    else:
        billable = cost
    if len(window) < DEPOSIT_MIN_MONTHS:
        return DepositStatus(
            covers=False,
            source="no_data",
            months=len(window),
            cost=cost,
            billable=billable,
            deposit=deposit,
        )
    return DepositStatus(
        covers=deposit >= billable * (1 + margin_percent / 100) and deposit > 0,
        source="auto",
        months=len(window),
        cost=cost,
        billable=billable,
        deposit=deposit,
    )


def cash_prices(
    slots: list[PriceSlot],
    settlement: str,
    covered: bool,
    export_allowed: bool,
    tariff: Tariff,
    tz: tzinfo,
) -> tuple[list[float], list[float]]:
    """Ceny (zakup, sprzedaż) o realnej wartości gotówkowej – do optymalizacji magazynu."""
    buy: list[float] = []
    sell: list[float] = []
    for s in slots:
        price = s.buy or 0.0
        value = (s.sell or 0.0) if export_allowed and settlement != SETTLEMENT_NONE else 0.0
        if covered and settlement == SETTLEMENT_PSTRYK:
            price, value = 0.0, 0.0
        elif covered and settlement == SETTLEMENT_NET_BILLING:
            price, value = dist_gross_of(s, tariff, tz), 0.0
        buy.append(price)
        sell.append(max(0.0, value))
    return buy, sell
