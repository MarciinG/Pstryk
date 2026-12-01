"""Ochrona przyłącza, nadwyżka PV, awaria sieci i oszczędności (bez zależności od HA)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any


# ---------------------------------------------------------------- przyłącze
@dataclass(frozen=True)
class GridLimit:
    """Bezpieczna moc ładowania magazynu z sieci."""

    limit_w: float  # dozwolona moc ładowania z sieci (W)
    headroom_w: list[float]  # zapas mocy w każdej fazie (W)
    measured: bool  # False = brak pomiarów faz, zwracamy maksimum z ustawień


def grid_charge_limit(
    phase_amps: list[float | None],
    fuse_amps: float,
    voltage: float,
    margin_pct: float,
    charging_w: float,
    max_charge_w: float,
) -> GridLimit:
    """Ile mocy można przeznaczyć na ładowanie, żeby nie przekroczyć zabezpieczenia.

    Licznik na przyłączu mierzy cały pobór, także bieżące ładowanie magazynu, więc
    odejmujemy je (zakładając ładowarkę trójfazową, równo na fazy), a potem liczymy
    zapas w najbardziej obciążonej fazie.
    """
    known = [a for a in phase_amps if a is not None]
    if not known:
        return GridLimit(limit_w=max_charge_w, headroom_w=[], measured=False)
    per_phase_limit = fuse_amps * voltage * (1 - margin_pct / 100)
    charge_share = max(0.0, charging_w) / 3
    headroom = [
        max(0.0, per_phase_limit - max(0.0, a * voltage - charge_share)) for a in known
    ]
    limit = 3 * min(headroom)
    if max_charge_w > 0:
        limit = min(limit, max_charge_w)
    return GridLimit(limit_w=limit, headroom_w=headroom, measured=True)


def throttle_limit(
    published: float | None,
    published_at: datetime | None,
    raw: float,
    now: datetime,
    step_w: float,
    interval_min: float,
) -> float:
    """Ogranicza liczbę zmian limitu ładowania (każda zmiana = zapis w falowniku).

    Spadek o co najmniej `step_w` – natychmiast (bezpieczeństwo przyłącza).
    Wzrost o co najmniej `step_w` – nie częściej niż co `interval_min` minut.
    Mniejsze zmiany są pomijane (zapas bezpieczeństwa pokrywa różnicę).
    """
    if published is None or published_at is None:
        return raw
    diff = raw - published
    if diff <= -step_w or (step_w <= 0 and diff < 0):
        return raw
    if diff >= max(step_w, 1e-9) and now - published_at >= timedelta(minutes=interval_min):
        return raw
    return published


def to_amps(value: float | None, unit: str | None, voltage: float) -> float | None:
    """Prąd fazy z czujnika prądu (A) lub mocy (W / kW)."""
    if value is None:
        return None
    if unit == "A":
        return abs(value)
    if unit == "kW":
        return abs(value) * 1000 / voltage
    if unit == "W":
        return abs(value) / voltage
    return abs(value)


# ---------------------------------------------------------------- nadwyżka PV
def update_surplus(
    active: bool,
    soc: float | None,
    pv_producing: bool,
    price: float | None,
    on_soc: float,
    off_soc: float,
) -> bool:
    """Czy jest nadwyżka energii z paneli (lub ujemna cena) do zagospodarowania.

    Falownik bez oddawania do sieci ogranicza produkcję, gdy magazyn jest pełny, więc
    nadwyżki nie widać w pomiarze mocy – rozpoznajemy ją po wysokim SoC przy produkcji.
    """
    if price is not None and price < 0:
        return True
    if soc is None or not pv_producing:
        return False
    if soc >= on_soc:
        return True
    if soc < off_soc:
        return False
    return active


def surplus_power(pv_kw: float | None, load_kw: float | None) -> float | None:
    """Szacowana moc nadwyżki (kW) = produkcja PV − zużycie domu."""
    if pv_kw is None or load_kw is None:
        return None
    return max(0.0, pv_kw - load_kw)


# ---------------------------------------------------------------- awaria sieci
def grid_outage(voltages: list[float | None], threshold: float) -> bool | None:
    """True = brak sieci we wszystkich fazach, None = brak pomiarów."""
    known = [v for v in voltages if v is not None]
    if not known:
        return None
    return all(v < threshold for v in known)


# ---------------------------------------------------------------- oszczędności
@dataclass
class Savings:
    """Oszczędności: (zużycie domu − pobór z sieci) × cena w danej chwili."""

    today: float = 0.0
    month: float = 0.0
    year: float = 0.0
    total: float = 0.0
    day: date | None = None
    last_load_kwh: float | None = None
    last_grid_kwh: float | None = None
    energy_today_kwh: float = field(default=0.0)  # energia z własnych źródeł dziś

    def add(
        self,
        load_kwh: float | None,
        grid_kwh: float | None,
        price: float | None,
        today: date,
    ) -> None:
        """Dolicza przyrost liczników energii od ostatniego odczytu."""
        if self.day is None:
            self.day = today
        if today != self.day:
            if (today.year, today.month) != (self.day.year, self.day.month):
                self.month = 0.0
            if today.year != self.day.year:
                self.year = 0.0
            self.today = 0.0
            self.energy_today_kwh = 0.0
            self.day = today
        if load_kwh is None or grid_kwh is None:
            return
        if self.last_load_kwh is None or self.last_grid_kwh is None:
            self.last_load_kwh, self.last_grid_kwh = load_kwh, grid_kwh
            return
        d_load = load_kwh - self.last_load_kwh
        d_grid = grid_kwh - self.last_grid_kwh
        self.last_load_kwh, self.last_grid_kwh = load_kwh, grid_kwh
        # Reset licznika (np. dobowy licznik falownika) – pomijamy ten krok
        if d_load < 0 or d_grid < 0 or d_load > 50 or d_grid > 50:
            return
        own = d_load - d_grid
        self.energy_today_kwh += own
        if price is None:
            return
        value = own * price
        self.today += value
        self.month += value
        self.year += value
        self.total += value

    def as_dict(self) -> dict[str, Any]:
        return {
            "today": self.today,
            "month": self.month,
            "year": self.year,
            "total": self.total,
            "day": self.day.isoformat() if self.day else None,
            "last_load_kwh": self.last_load_kwh,
            "last_grid_kwh": self.last_grid_kwh,
            "energy_today_kwh": self.energy_today_kwh,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Savings:
        return cls(
            today=float(d.get("today", 0)),
            month=float(d.get("month", 0)),
            year=float(d.get("year", 0)),
            total=float(d.get("total", 0)),
            day=date.fromisoformat(d["day"]) if d.get("day") else None,
            last_load_kwh=d.get("last_load_kwh"),
            last_grid_kwh=d.get("last_grid_kwh"),
            energy_today_kwh=float(d.get("energy_today_kwh", 0)),
        )
