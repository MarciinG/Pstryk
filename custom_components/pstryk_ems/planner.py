"""Logika decyzyjna: kiedy ładować magazyn z sieci, a kiedy zasilać dom z magazynu.

Moduł nie zależy od Home Assistanta, dzięki czemu można go łatwo testować.

Tryby pracy:
    charge  – tanio: dom zasilany z sieci + ładowanie magazynu z sieci
    battery – drogo: dom zasilany z magazynu (rozładowanie)
    hold    – pośrednio: dom z sieci, magazyn nie jest rozładowywany (czeka na drogie godziny)
    auto    – pośrednio: normalna praca falownika (autokonsumpcja)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import math

from .const import (
    IDLE_AUTO,
    IDLE_HOLD,
    THRESHOLD_ABSOLUTE,
    THRESHOLD_FLAGS,
    THRESHOLD_RELATIVE,
)


class Mode(StrEnum):
    """Tryb pracy magazynu energii."""

    CHARGE = "charge"
    BATTERY = "battery"
    HOLD = "hold"
    AUTO = "auto"


@dataclass(frozen=True)
class PriceSlot:
    """Jeden przedział cenowy (godzina lub kwadrans)."""

    start: datetime
    end: datetime
    buy: float | None
    sell: float | None = None
    is_cheap: bool = False
    is_expensive: bool = False

    @property
    def hours(self) -> float:
        """Długość przedziału w godzinach."""
        return (self.end - self.start).total_seconds() / 3600

    def contains(self, moment: datetime) -> bool:
        """Czy chwila mieści się w przedziale."""
        return self.start <= moment < self.end


@dataclass(frozen=True)
class PlannerConfig:
    """Parametry strategii."""

    threshold_mode: str = THRESHOLD_FLAGS
    cheap_price: float = 0.50
    expensive_price: float = 1.00
    cheap_percent: float = 25
    expensive_percent: float = 25
    min_soc: float = 15
    max_soc: float = 100
    capacity_kwh: float = 0.0  # 0 = nieznana -> ładujemy we wszystkich tanich godzinach
    charge_power_kw: float = 0.0
    avg_load_kw: float = 0.0  # 0 = nieznane -> rozładowujemy we wszystkich drogich godzinach
    efficiency: float = 90  # sprawność cyklu ładowanie+rozładowanie w %
    min_spread: float = 0.10  # minimalny zysk PLN/kWh, żeby opłacało się ładować z sieci
    idle_mode: str = IDLE_HOLD


@dataclass
class Plan:
    """Wynik planowania."""

    mode: Mode
    reason: str
    current: PriceSlot | None = None
    cheap_threshold: float | None = None
    expensive_threshold: float | None = None
    target_price: float | None = None
    charge_slots: list[PriceSlot] = field(default_factory=list)
    discharge_slots: list[PriceSlot] = field(default_factory=list)
    schedule: list[tuple[PriceSlot, Mode]] = field(default_factory=list)

    @property
    def next_charge(self) -> PriceSlot | None:
        """Najbliższy zaplanowany przedział ładowania."""
        return min(self.charge_slots, key=lambda s: s.start, default=None)

    @property
    def next_discharge(self) -> PriceSlot | None:
        """Najbliższy zaplanowany przedział rozładowania."""
        return min(self.discharge_slots, key=lambda s: s.start, default=None)


def _percentile(values: list[float], percent: float) -> float:
    """Percentyl z interpolacją liniową (0–100)."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = max(0.0, min(100.0, percent)) / 100 * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def thresholds(
    slots: list[PriceSlot], cfg: PlannerConfig
) -> tuple[float | None, float | None]:
    """Zwraca (próg taniej, próg drogiej energii) dla trybów absolutnego i względnego."""
    if cfg.threshold_mode == THRESHOLD_ABSOLUTE:
        return cfg.cheap_price, cfg.expensive_price
    if cfg.threshold_mode == THRESHOLD_RELATIVE:
        prices = [s.buy for s in slots if s.buy is not None]
        if not prices:
            return None, None
        return (
            _percentile(prices, cfg.cheap_percent),
            _percentile(prices, 100 - cfg.expensive_percent),
        )
    return None, None


def classify(
    slot: PriceSlot, cfg: PlannerConfig, cheap_th: float | None, exp_th: float | None
) -> tuple[bool, bool]:
    """Zwraca (czy tanio, czy drogo) dla przedziału."""
    if slot.buy is None:
        return False, False
    if cfg.threshold_mode == THRESHOLD_FLAGS:
        return slot.is_cheap, slot.is_expensive
    cheap = cheap_th is not None and slot.buy <= cheap_th
    expensive = exp_th is not None and slot.buy >= exp_th
    if cheap and expensive:  # płaski dzień – progi się pokrywają
        return False, False
    return cheap, expensive


def _pick_by_energy(
    candidates: list[PriceSlot], hours_needed: float | None, cheapest_first: bool
) -> list[PriceSlot]:
    """Wybiera przedziały (najtańsze lub najdroższe) aż do pokrycia potrzebnych godzin."""
    if hours_needed is None:
        return list(candidates)
    picked: list[PriceSlot] = []
    total = 0.0
    for slot in sorted(
        candidates, key=lambda s: (s.buy, s.start), reverse=not cheapest_first
    ):
        if total >= hours_needed - 1e-9:
            break
        picked.append(slot)
        total += slot.hours
    return picked


def make_plan(
    slots: list[PriceSlot],
    now: datetime,
    soc: float | None,
    cfg: PlannerConfig,
) -> Plan:
    """Wyznacza tryb pracy magazynu dla bieżącej chwili oraz harmonogram na przyszłość."""
    idle = Mode.AUTO if cfg.idle_mode == IDLE_AUTO else Mode.HOLD
    known = sorted((s for s in slots if s.buy is not None), key=lambda s: s.start)
    cheap_th, exp_th = thresholds(known, cfg)

    horizon = [s for s in known if s.end > now]
    current = next((s for s in horizon if s.contains(now)), None)
    if current is None:
        return Plan(
            mode=idle,
            reason="Brak ceny dla bieżącej godziny",
            cheap_threshold=cheap_th,
            expensive_threshold=exp_th,
        )

    labels = {s.start: classify(s, cfg, cheap_th, exp_th) for s in horizon}

    def is_cheap(s: PriceSlot) -> bool:
        return labels[s.start][0]

    def is_exp(s: PriceSlot) -> bool:
        return labels[s.start][1]

    # ---------- Rozładowanie: bieżący ciągły blok drogich godzin ----------
    discharge_slots: list[PriceSlot] = []
    first_exp_idx = next((i for i, s in enumerate(horizon) if is_exp(s)), None)
    if first_exp_idx is not None:
        block: list[PriceSlot] = []
        for s in horizon[first_exp_idx:]:
            if is_cheap(s):
                break
            if is_exp(s):
                block.append(s)
        hours_avail = None
        if cfg.capacity_kwh > 0 and cfg.avg_load_kw > 0 and soc is not None:
            usable = max(0.0, soc - cfg.min_soc) / 100 * cfg.capacity_kwh
            hours_avail = usable * (cfg.efficiency / 100) ** 0.5 / cfg.avg_load_kw
        discharge_slots = _pick_by_energy(block, hours_avail, cheapest_first=False)

    # ---------- Ładowanie: tanie godziny przed najbliższym drogim blokiem ----------
    if first_exp_idx is not None:
        window = horizon[:first_exp_idx]
        # Cena, której unikamy dzięki magazynowi – średnia z najbliższego drogiego bloku
        next_block: list[PriceSlot] = []
        for s in horizon[first_exp_idx:]:
            if not is_exp(s):
                break
            next_block.append(s)
        target = sum(s.buy for s in next_block) / len(next_block)
    else:
        window = horizon
        target = None

    candidates = [s for s in window if is_cheap(s)]
    if target is not None:
        eff = cfg.efficiency / 100
        candidates = [
            s for s in candidates if s.buy <= target * eff - cfg.min_spread
        ]
    hours_needed = None
    if cfg.capacity_kwh > 0 and cfg.charge_power_kw > 0 and soc is not None:
        missing = max(0.0, cfg.max_soc - soc) / 100 * cfg.capacity_kwh
        hours_needed = missing / cfg.charge_power_kw
    charge_slots = _pick_by_energy(candidates, hours_needed, cheapest_first=True)

    # ---------- Decyzja dla bieżącej chwili ----------
    soc_txt = f" (SoC {soc:.0f}%)" if soc is not None else ""
    if is_exp(current):
        if soc is not None and soc <= cfg.min_soc:
            mode, reason = Mode.HOLD, f"Drogo, ale magazyn rozładowany{soc_txt}"
        elif current in discharge_slots:
            mode, reason = Mode.BATTERY, f"Drogo: {current.buy:.2f} {_unit()}{soc_txt}"
        else:
            mode, reason = (
                Mode.HOLD,
                "Drogo, ale energię z magazynu lepiej zużyć w droższych godzinach",
            )
    elif current in charge_slots:
        if soc is not None and soc >= cfg.max_soc:
            mode, reason = idle, f"Tanio, ale magazyn pełny{soc_txt}"
        else:
            mode, reason = Mode.CHARGE, f"Tanio: {current.buy:.2f} {_unit()}{soc_txt}"
    elif is_cheap(current):
        if target is not None and current.buy > target * cfg.efficiency / 100 - cfg.min_spread:
            reason = "Tanio, ale różnica cen zbyt mała, by opłacało się ładować"
        elif soc is not None and soc >= cfg.max_soc:
            reason = f"Tanio, ale magazyn pełny{soc_txt}"
        else:
            reason = "Tanio, ale później będą tańsze godziny na ładowanie"
        mode = idle
    else:
        mode, reason = idle, "Cena pośrednia"

    schedule: list[tuple[PriceSlot, Mode]] = []
    charge_set = {s.start for s in charge_slots}
    discharge_set = {s.start for s in discharge_slots}
    for s in horizon:
        if s is current:
            schedule.append((s, mode))
        elif s.start in discharge_set:
            schedule.append((s, Mode.BATTERY))
        elif s.start in charge_set:
            schedule.append((s, Mode.CHARGE))
        else:
            schedule.append((s, idle))

    return Plan(
        mode=mode,
        reason=reason,
        current=current,
        cheap_threshold=cheap_th,
        expensive_threshold=exp_th,
        target_price=target,
        charge_slots=[s for s in charge_slots if s.start > current.start or s is current],
        discharge_slots=[
            s for s in discharge_slots if s.start > current.start or s is current
        ],
        schedule=schedule,
    )


def _unit() -> str:
    return "zł/kWh"
