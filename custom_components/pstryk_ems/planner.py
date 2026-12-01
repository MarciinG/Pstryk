"""Logika decyzyjna: kiedy ładować magazyn z sieci, a kiedy zasilać dom z magazynu.

Moduł nie zależy od Home Assistanta, dzięki czemu można go łatwo testować.

Tryby pracy:
    charge  – tanio: dom zasilany z sieci + ładowanie magazynu z sieci
    battery – drogo: dom zasilany z magazynu (rozładowanie)
    hold    – pośrednio: dom z sieci, magazyn nie jest rozładowywany (czeka na drogie godziny)
    auto    – pośrednio: normalna praca falownika (autokonsumpcja)

Strategia dla godzin pośrednich (idle_mode):
    hold  – magazyn w godzinach pośrednich zawsze czeka
    auto  – w godzinach pośrednich falownik pracuje normalnie
    smart – magazyn zasila dom także w godzinach pośrednich, ale tylko nadwyżką energii,
            która nie będzie potrzebna w drogich godzinach przed kolejnym tanim ładowaniem,
            i tylko gdy cena jest wyższa niż koszt ponownego naładowania (z uwzględnieniem strat)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from enum import StrEnum

from .const import (
    IDLE_AUTO,
    IDLE_SMART,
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
    OUTAGE = "outage"


@dataclass(frozen=True)
class PriceSlot:
    """Jeden przedział cenowy (godzina lub kwadrans)."""

    start: datetime
    end: datetime
    buy: float | None
    sell: float | None = None
    is_cheap: bool = False
    is_expensive: bool = False
    # Składniki ceny (informacyjnie, PLN/kWh)
    net: float | None = field(default=None, compare=False)
    tge: float | None = field(default=None, compare=False)
    dist: float | None = field(default=None, compare=False)
    service: float | None = field(default=None, compare=False)
    vat: float | None = field(default=None, compare=False)
    excise: float | None = field(default=None, compare=False)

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
    min_soc: float = 25  # poniżej tego poziomu magazyn NIGDY nie zasila domu
    soc_hysteresis: float = 5  # po zejściu do min_soc wznawiamy dopiero od min_soc + histereza
    max_soc: float = 100
    capacity_kwh: float = 0.0  # 0 = nieznana -> ładujemy we wszystkich tanich godzinach
    charge_power_kw: float = 0.0
    avg_load_kw: float = 0.0  # 0 = nieznane -> rozładowujemy we wszystkich drogich godzinach
    efficiency: float = 90  # sprawność cyklu ładowanie+rozładowanie w %
    min_spread: float = 0.10  # minimalny zysk PLN/kWh, żeby opłacało się ładować z sieci
    idle_mode: str = IDLE_SMART
    pv_min_power_kw: float = 0.3  # powyżej tej mocy uznajemy, że panele produkują
    pv_battery_share: float = 50  # jaka część prognozy PV trafi do magazynu (%)
    pv_sufficient_margin_kw: float = 0.5  # nadwyżka PV ponad zużycie, by nie ładować z sieci
    export_allowed: bool = True  # False = nadwyżki PV nie można oddać do sieci
    cycle_cost: float = 0.0  # koszt zużycia magazynu na 1 kWh przepuszczoną przez magazyn


@dataclass(frozen=True)
class PvState:
    """Stan i prognoza instalacji fotowoltaicznej."""

    power_kw: float | None = None
    producing: bool = False
    # Panele pokrywają zużycie domu z zapasem na ładowanie magazynu.
    # None = brak pomiaru zużycia – wtedy decyduje samo `producing`.
    sufficient: bool | None = None
    surplus_kw: float | None = None  # produkcja − zużycie
    forecast_today_kwh: float | None = None  # pozostała produkcja do końca dnia
    forecast_tomorrow_kwh: float | None = None
    tz: tzinfo = timezone.utc  # strefa czasowa do ustalenia "dziś"/"jutro"


@dataclass
class Plan:
    """Wynik planowania."""

    mode: Mode
    reason: str
    current: PriceSlot | None = None
    cheap_threshold: float | None = None
    expensive_threshold: float | None = None
    target_price: float | None = None
    pv_to_battery_kwh: float = 0.0
    pv_overflow_kwh: float = 0.0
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


def update_discharge_lock(locked: bool, soc: float | None, cfg: PlannerConfig) -> bool:
    """Histereza minimalnego SoC.

    Po zejściu do min_soc blokujemy rozładowanie, dopóki SoC nie wzrośnie
    do min_soc + soc_hysteresis (np. z PV), żeby falownik nie przełączał się co chwilę.
    """
    if soc is None:
        return locked
    if soc <= cfg.min_soc:
        return True
    if soc >= cfg.min_soc + cfg.soc_hysteresis:
        return False
    return locked


def update_pv_flag(producing: bool, power_kw: float | None, cfg: PlannerConfig) -> bool:
    """Histereza produkcji PV: start od progu, koniec poniżej połowy progu."""
    if power_kw is None:
        return False
    if power_kw >= cfg.pv_min_power_kw:
        return True
    if power_kw < cfg.pv_min_power_kw / 2:
        return False
    return producing


def expected_pv_to_battery(
    block_start: datetime, now: datetime, pv: PvState, cfg: PlannerConfig
) -> float:
    """Energia z PV (kWh), która zdąży trafić do magazynu przed drogim blokiem.

    Poranne szczyty (przed 12:00) pokrywa magazyn naładowany z sieci – słońce jest później.
    """
    local_block = block_start.astimezone(pv.tz)
    if local_block.hour < 12:
        return 0.0
    days = (local_block.date() - now.astimezone(pv.tz).date()).days
    forecast = {0: pv.forecast_today_kwh, 1: pv.forecast_tomorrow_kwh}.get(days)
    if not forecast or forecast <= 0:
        return 0.0
    return forecast * cfg.pv_battery_share / 100


def make_plan(
    slots: list[PriceSlot],
    now: datetime,
    soc: float | None,
    cfg: PlannerConfig,
    discharge_locked: bool = False,
    pv: PvState | None = None,
) -> Plan:
    """Wyznacza tryb pracy magazynu dla bieżącej chwili oraz harmonogram na przyszłość."""
    smart = cfg.idle_mode == IDLE_SMART
    pv = pv or PvState()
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

    eff = cfg.efficiency / 100
    sized = cfg.capacity_kwh > 0 and soc is not None

    # ---------- Ładowanie: tanie godziny przed najbliższym drogim blokiem ----------
    first_exp_idx = next((i for i, s in enumerate(horizon) if is_exp(s)), None)
    target: float | None = None
    window = horizon
    next_block: list[PriceSlot] = []
    if first_exp_idx is not None:
        window = horizon[:first_exp_idx]
        # Cena, której unikamy dzięki magazynowi – średnia z najbliższego drogiego bloku
        for s in horizon[first_exp_idx:]:
            if not is_exp(s):
                break
            next_block.append(s)
        target = sum(s.buy for s in next_block) / len(next_block)

    candidates = [s for s in window if is_cheap(s)]
    if target is not None:
        candidates = [
            s
            for s in candidates
            if s.buy <= target * eff - cfg.min_spread - cfg.cycle_cost
        ]
    hours_needed = None
    pv_kwh = 0.0
    pv_covers = False
    if sized and cfg.charge_power_kw > 0:
        missing = max(0.0, cfg.max_soc - soc) / 100 * cfg.capacity_kwh
        if next_block:
            # Część magazynu napełnią panele – nie kupujemy tej energii z sieci
            pv_kwh = expected_pv_to_battery(next_block[0].start, now, pv, cfg)
            pv_covers = missing > 0 and pv_kwh >= missing
            missing = max(0.0, missing - pv_kwh)
        hours_needed = missing / cfg.charge_power_kw
    charge_slots = _pick_by_energy(candidates, hours_needed, cheapest_first=True)

    # ---------- Rozładowanie ----------
    can_discharge = soc is not None and soc > cfg.min_soc and not discharge_locked
    hours_avail: float | None = None
    if soc is None:
        hours_avail = 0.0  # bez odczytu SoC nie planujemy rozładowania
    elif sized and cfg.avg_load_kw > 0:
        usable = max(0.0, soc - cfg.min_soc) / 100 * cfg.capacity_kwh
        hours_avail = usable * eff**0.5 / cfg.avg_load_kw

    future_charges = sorted(
        (s for s in charge_slots if s.start > current.start), key=lambda s: s.start
    )
    if smart:
        # Okno do najbliższego ładowania z sieci – w nim rozdysponowujemy energię
        end = future_charges[0].start if future_charges else None
        window_d = [s for s in horizon if end is None or s.start < end]
        if future_charges:
            recharge = future_charges[0].buy
        else:
            later = [s.buy for s in horizon if s.start > current.start]
            recharge = min(later) if later else None
        min_worth = (
            None
            if recharge is None
            else recharge / eff + cfg.min_spread + cfg.cycle_cost
        )
        d_candidates = [
            s
            for s in window_d
            if is_exp(s)
            or (
                hours_avail is not None  # bez znajomości zapasu nie ruszamy go w pośrednich
                and min_worth is not None
                and not is_cheap(s)
                and s.buy >= min_worth
            )
        ]
    else:
        d_candidates = []
        if first_exp_idx is not None:
            for s in horizon[first_exp_idx:]:
                if is_cheap(s):
                    break
                if is_exp(s):
                    d_candidates.append(s)
    discharge_slots = _pick_by_energy(d_candidates, hours_avail, cheapest_first=False)

    # ---------- Bez oddawania do sieci: miejsce w magazynie na nadwyżkę PV ----------
    pv_overflow = 0.0
    if not cfg.export_allowed and sized and pv.forecast_today_kwh:
        room = max(0.0, cfg.max_soc - soc) / 100 * cfg.capacity_kwh
        pv_overflow = max(
            0.0, pv.forecast_today_kwh * cfg.pv_battery_share / 100 - room
        )
        # Nie opróżniamy magazynu przed porannym szczytem – słońce przyjdzie później
        if first_exp_idx is not None:
            nxt = horizon[first_exp_idx].start.astimezone(pv.tz)
            if nxt.date() == now.astimezone(pv.tz).date() and nxt.hour < 12:
                pv_overflow = 0.0
    make_room = (
        pv_overflow >= 0.5
        and can_discharge
        and not is_exp(current)
        and current not in charge_slots
        and current.buy > 0
    )

    # ---------- Decyzja dla bieżącej chwili ----------
    soc_txt = f" (SoC {soc:.0f}%)" if soc is not None else ""
    if make_room:
        mode = Mode.BATTERY
        reason = (
            f"Robię miejsce w magazynie na {pv_overflow:.1f} kWh z paneli, "
            f"których nie można oddać do sieci{soc_txt}"
        )
    elif current in discharge_slots and can_discharge:
        mode = Mode.BATTERY
        if is_exp(current):
            reason = f"Drogo: {current.buy:.2f} {_unit()}{soc_txt}"
        else:
            reason = (
                f"Cena pośrednia {current.buy:.2f} {_unit()}, nadwyżka energii "
                f"w magazynie nie będzie potrzebna przed kolejnym ładowaniem{soc_txt}"
            )
    elif is_exp(current):
        mode = Mode.HOLD
        if soc is None:
            reason = "Drogo, ale brak odczytu SoC – magazyn nie jest używany"
        elif soc <= cfg.min_soc or discharge_locked:
            limit = cfg.min_soc + (cfg.soc_hysteresis if soc > cfg.min_soc else 0)
            reason = f"Drogo, ale magazyn poniżej {limit:.0f}%{soc_txt}"
        else:
            reason = "Drogo, ale energię z magazynu lepiej zużyć w droższych godzinach"
    elif current.buy <= 0 and (soc is None or soc < cfg.max_soc):
        # Ujemna cena: pobór z sieci jest opłacalny nawet przy produkcji PV
        mode, reason = Mode.CHARGE, f"Ujemna cena: {current.buy:.2f} {_unit()}{soc_txt}"
    elif current in charge_slots and (
        pv.sufficient if pv.sufficient is not None else pv.producing
    ):
        mode = Mode.HOLD
        if pv.surplus_kw is not None:
            reason = (
                f"Tanio, ale panele pokrywają zużycie (nadwyżka {pv.surplus_kw:.1f} kW) "
                f"i ładują magazyn – bez ładowania z sieci{soc_txt}"
            )
        else:
            reason = f"Tanio, ale panele produkują – magazyn ładuje się z PV{soc_txt}"
    elif current in charge_slots:
        if soc is not None and soc >= cfg.max_soc:
            mode, reason = idle, f"Tanio, ale magazyn pełny{soc_txt}"
        else:
            mode, reason = Mode.CHARGE, f"Tanio: {current.buy:.2f} {_unit()}{soc_txt}"
    elif is_cheap(current):
        if (
            target is not None
            and current.buy > target * eff - cfg.min_spread - cfg.cycle_cost
        ):
            reason = "Tanio, ale różnica cen zbyt mała, by opłacało się ładować"
        elif pv_covers:
            reason = (
                f"Tanio, ale magazyn naładują panele (prognoza {pv_kwh:.1f} kWh "
                f"do magazynu){soc_txt}"
            )
        elif soc is not None and soc >= cfg.max_soc:
            reason = f"Tanio, ale magazyn pełny{soc_txt}"
        else:
            reason = "Tanio, ale później będą tańsze godziny na ładowanie"
        mode = idle
    elif smart:
        mode, reason = idle, "Cena pośrednia – energia zostaje na droższe godziny"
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
        pv_to_battery_kwh=pv_kwh,
        pv_overflow_kwh=pv_overflow,
        charge_slots=charge_slots,
        discharge_slots=[
            s for s in discharge_slots if s is not current or mode == Mode.BATTERY
        ],
        schedule=schedule,
    )


def _unit() -> str:
    return "zł/kWh"


_OVERRIDE_NAMES = {
    Mode.OUTAGE: "awaria sieci",
    Mode.CHARGE: "ładowanie z sieci",
    Mode.BATTERY: "zasilanie z magazynu",
    Mode.HOLD: "magazyn czeka",
    Mode.AUTO: "praca automatyczna",
}


def apply_override(
    plan: Plan,
    override: str | None,
    soc: float | None,
    cfg: PlannerConfig,
    discharge_locked: bool = False,
) -> Plan:
    """Nakłada ręcznie wybrany tryb na plan, zachowując zabezpieczenia SoC."""
    if not override or override == "plan":
        return plan
    try:
        mode = Mode(override)
    except ValueError:
        return plan
    soc_txt = f" (SoC {soc:.0f}%)" if soc is not None else ""
    reason = f"Tryb ręczny: {_OVERRIDE_NAMES[mode]}{soc_txt}"
    if mode == Mode.BATTERY and (
        soc is None or soc <= cfg.min_soc or discharge_locked
    ):
        mode = Mode.HOLD
        reason = (
            "Tryb ręczny: zasilanie z magazynu zablokowane – "
            f"SoC poniżej minimum lub brak odczytu{soc_txt}"
        )
    elif mode == Mode.CHARGE and soc is not None and soc >= cfg.max_soc:
        mode = Mode.HOLD
        reason = f"Tryb ręczny: magazyn pełny{soc_txt}"
    return Plan(
        mode=mode,
        reason=reason,
        current=plan.current,
        cheap_threshold=plan.cheap_threshold,
        expensive_threshold=plan.expensive_threshold,
        target_price=plan.target_price,
        pv_to_battery_kwh=plan.pv_to_battery_kwh,
        pv_overflow_kwh=plan.pv_overflow_kwh,
        charge_slots=plan.charge_slots,
        discharge_slots=plan.discharge_slots,
        schedule=plan.schedule,
    )


def cheapest_window(
    slots: list[PriceSlot], now: datetime, hours: int
) -> tuple[list[PriceSlot], float] | None:
    """Najtańsze ciągłe okno `hours` godzin z przyszłych, opublikowanych cen."""
    future = [s for s in sorted(slots, key=lambda s: s.start) if s.buy is not None and s.end > now]
    best: tuple[list[PriceSlot], float] | None = None
    for i in range(len(future)):
        window = [future[i]]
        for s in future[i + 1 :]:
            if sum(w.hours for w in window) >= hours - 1e-9:
                break
            if s.start != window[-1].end:
                break
            window.append(s)
        if sum(w.hours for w in window) < hours - 1e-9:
            continue
        total = sum(w.buy * w.hours for w in window) / sum(w.hours for w in window)
        if best is None or total < best[1]:
            best = (window, total)
    return best


def outage_plan(plan: Plan, soc: float | None) -> Plan:
    """Brak napięcia w sieci: falownik sam zasila dom z magazynu i paneli."""
    soc_txt = f" (SoC {soc:.0f}%)" if soc is not None else ""
    return Plan(
        mode=Mode.OUTAGE,
        reason=f"Brak napięcia w sieci – dom zasilany z magazynu i paneli{soc_txt}",
        current=plan.current,
        cheap_threshold=plan.cheap_threshold,
        expensive_threshold=plan.expensive_threshold,
        target_price=plan.target_price,
        pv_to_battery_kwh=plan.pv_to_battery_kwh,
        pv_overflow_kwh=plan.pv_overflow_kwh,
        charge_slots=[],
        discharge_slots=[],
        schedule=plan.schedule,
    )


def apply_dwell(
    plan: Plan,
    last_mode: Mode | None,
    last_change: datetime | None,
    now: datetime,
    min_minutes: float,
    soc: float | None,
    cfg: PlannerConfig,
    urgent: bool = False,
) -> Plan:
    """Minimalny czas między zmianami trybu (ochrona pamięci falownika i przekaźnika).

    Zmiany wymuszone bezpieczeństwem są natychmiastowe: awaria sieci, tryb ręczny,
    zejście magazynu do minimum podczas rozładowania, pełny magazyn podczas ładowania.
    """
    if (
        min_minutes <= 0
        or last_mode is None
        or last_change is None
        or plan.mode == last_mode
        or urgent
        or Mode.OUTAGE in (plan.mode, last_mode)
        or (last_mode == Mode.BATTERY and (soc is None or soc <= cfg.min_soc))
        or (last_mode == Mode.CHARGE and soc is not None and soc >= cfg.max_soc)
    ):
        return plan
    elapsed = now - last_change
    if elapsed >= timedelta(minutes=min_minutes):
        return plan
    left = max(1, round((timedelta(minutes=min_minutes) - elapsed).total_seconds() / 60))
    return Plan(
        mode=last_mode,
        reason=f"{plan.reason} – zmiana na „{plan.mode.value}” za {left} min (ochrona falownika)",
        current=plan.current,
        cheap_threshold=plan.cheap_threshold,
        expensive_threshold=plan.expensive_threshold,
        target_price=plan.target_price,
        pv_to_battery_kwh=plan.pv_to_battery_kwh,
        pv_overflow_kwh=plan.pv_overflow_kwh,
        charge_slots=plan.charge_slots,
        discharge_slots=plan.discharge_slots,
        schedule=plan.schedule,
    )


def update_pv_sufficient(
    sufficient: bool, surplus_kw: float | None, cfg: PlannerConfig
) -> bool | None:
    """Czy panele pokrywają zużycie domu z zapasem (z histerezą).

    Włącza się przy nadwyżce ≥ marginesu, wyłącza poniżej połowy marginesu.
    """
    if surplus_kw is None:
        return None
    if surplus_kw >= cfg.pv_sufficient_margin_kw:
        return True
    if surplus_kw < cfg.pv_sufficient_margin_kw / 2:
        return False
    return sufficient
