"""Testy: ochrona przyłącza, nadwyżka PV, awaria sieci, oszczędności, koszt cykli."""

from datetime import date

import pytest

from custom_components.pstryk_ems.const import IDLE_HOLD, THRESHOLD_ABSOLUTE
from custom_components.pstryk_ems.energy import (
    Savings,
    grid_charge_limit,
    grid_outage,
    surplus_power,
    to_amps,
    update_surplus,
)
from custom_components.pstryk_ems.planner import Mode, PlannerConfig, make_plan

from .helpers import at, slots


def test_grid_limit_uses_most_loaded_phase():
    # 20 A, 230 V, zapas 10% -> 4140 W na fazę; L1 obciążona 3000 W (13.04 A)
    g = grid_charge_limit([3000 / 230, 1000 / 230, 500 / 230], 20, 230, 10, 0, 10000)
    assert g.measured
    assert g.limit_w == pytest.approx(3 * (4140 - 3000))
    # Bieżące ładowanie 3 kW (1 kW na fazę) jest odejmowane od pomiaru
    g = grid_charge_limit([4000 / 230] * 3, 20, 230, 10, 3000, 10000)
    assert g.limit_w == pytest.approx(3 * (4140 - 3000))
    # Ograniczenie do mocy ładowania z ustawień
    assert grid_charge_limit([0, 0, 0], 20, 230, 10, 0, 6000).limit_w == 6000
    # Przeciążona faza -> 0
    assert grid_charge_limit([25, 1, 1], 20, 230, 10, 0, 6000).limit_w == 0
    # Brak pomiarów -> maksimum z ustawień
    g = grid_charge_limit([None, None], 20, 230, 10, 0, 5000)
    assert not g.measured and g.limit_w == 5000


def test_to_amps():
    assert to_amps(10, "A", 230) == 10
    assert to_amps(2300, "W", 230) == 10
    assert to_amps(-2.3, "kW", 230) == 10
    assert to_amps(None, "A", 230) is None


def test_surplus_hysteresis_and_negative_price():
    a = False
    for soc, pv, expected in [(80, True, False), (95, True, True), (92, True, True),
                              (89, True, False), (96, False, False)]:
        a = update_surplus(a, soc, pv, 0.5, 95, 90)
        assert a is expected, (soc, pv)
    assert update_surplus(False, 30, False, -0.1, 95, 90) is True
    assert surplus_power(5.0, 2.0) == 3.0 and surplus_power(1.0, 2.0) == 0
    assert surplus_power(None, 1) is None


def test_grid_outage():
    assert grid_outage([231, 229, 230], 150) is False
    assert grid_outage([0, 2, 0], 150) is True
    assert grid_outage([0, None, 0], 150) is True
    assert grid_outage([None, None], 150) is None
    assert grid_outage([0, 230, 0], 150) is False  # jedna faza jest – to nie awaria całej sieci


def test_savings_accumulate_and_reset():
    s = Savings()
    d = date(2026, 12, 30)
    s.add(100, 50, 1.0, d)  # pierwszy odczyt – tylko zapamiętanie
    s.add(110, 52, 1.0, d)  # dom 10 kWh, sieć 2 kWh -> 8 kWh własnych × 1 zł
    assert s.today == pytest.approx(8) and s.energy_today_kwh == pytest.approx(8)
    s.add(112, 56, 0.5, d)  # ładowanie z sieci: dom 2, sieć 4 -> −2 kWh × 0.5
    assert s.today == pytest.approx(7)
    s.add(5, 57, 1.0, d)  # reset licznika domu – krok pominięty
    assert s.today == pytest.approx(7)
    s.add(6, 57, 1.0, date(2026, 12, 31))  # nowy dzień
    assert s.today == pytest.approx(1) and s.month == pytest.approx(8)
    s.add(7, 57, 1.0, date(2027, 1, 1))  # nowy rok
    assert s.today == pytest.approx(1) and s.month == pytest.approx(1)
    assert s.year == pytest.approx(1) and s.total == pytest.approx(9)  # 8 − 1 + 1 + 1
    restored = Savings.from_dict(s.as_dict())
    assert restored.total == s.total and restored.day == s.day


DAY = [0.40, 0.35, 0.30, 0.32, 0.38, 0.55, 0.90, 1.20, 1.10, 0.70,
       0.60, 0.50, 0.45, 0.50, 0.60, 0.75, 0.95, 1.40, 1.60, 1.50,
       1.10, 0.80, 0.60, 0.45]


def test_cycle_cost_blocks_unprofitable_charging():
    # Cena teraz 0.30, drogi blok śr. ~1.0; 1.0*0.9 − 0.1 = 0.80 -> opłaca się...
    base = dict(threshold_mode=THRESHOLD_ABSOLUTE, cheap_price=0.5, expensive_price=1.0,
                min_spread=0.1, efficiency=90, idle_mode=IDLE_HOLD)
    prices = [0.30] * 6 + [0.70] * 4 + [0.75] * 3 + [0.70] * 11
    prices[17:19] = [1.0, 1.0]
    assert make_plan(slots(prices), at(2), 50, PlannerConfig(**base)).mode == Mode.CHARGE
    # ...ale nie przy koszcie zużycia magazynu 0.55 zł/kWh (0.80 − 0.55 = 0.25 < 0.30)
    plan = make_plan(slots(prices), at(2), 50, PlannerConfig(**base, cycle_cost=0.55))
    assert plan.mode == Mode.HOLD and "różnica" in plan.reason


def test_throttle_limit():
    from datetime import datetime, timedelta, timezone

    from custom_components.pstryk_ems.energy import throttle_limit

    t0 = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    assert throttle_limit(None, None, 3000, t0, 250, 5) == 3000
    # Mała zmiana – bez zapisu do falownika
    assert throttle_limit(3000, t0, 3100, t0 + timedelta(minutes=10), 250, 5) == 3000
    assert throttle_limit(3000, t0, 2900, t0, 250, 5) == 3000
    # Spadek o ≥ krok – natychmiast
    assert throttle_limit(3000, t0, 2500, t0 + timedelta(seconds=5), 250, 5) == 2500
    # Wzrost o ≥ krok – dopiero po odstępie
    assert throttle_limit(3000, t0, 4000, t0 + timedelta(minutes=2), 250, 5) == 3000
    assert throttle_limit(3000, t0, 4000, t0 + timedelta(minutes=5), 250, 5) == 4000


def test_mode_dwell():
    from custom_components.pstryk_ems.planner import apply_dwell

    cfg = PlannerConfig(min_soc=25, max_soc=100, threshold_mode=THRESHOLD_ABSOLUTE,
                        cheap_price=0.5, expensive_price=1.0)
    plan = make_plan(slots(DAY), at(18), 60, cfg)  # drogo -> battery
    assert plan.mode == Mode.BATTERY
    # 10 min temu przełączono na hold -> czekamy (30 min)
    held = apply_dwell(plan, Mode.HOLD, at(17, 50), at(18), 30, 60, cfg)
    assert held.mode == Mode.HOLD and "za 20 min" in held.reason
    # Po czasie – zmiana
    assert apply_dwell(plan, Mode.HOLD, at(17, 20), at(18), 30, 60, cfg).mode == Mode.BATTERY
    # Bezpieczeństwo: rozładowany magazyn kończy tryb battery od razu
    hold_plan = make_plan(slots(DAY), at(18), 20, cfg)
    assert apply_dwell(hold_plan, Mode.BATTERY, at(17, 55), at(18), 30, 20, cfg).mode == Mode.HOLD
    # Tryb ręczny / pilne – od razu
    assert apply_dwell(plan, Mode.HOLD, at(17, 55), at(18), 30, 60, cfg, urgent=True).mode == Mode.BATTERY
    # Wyłączone (0 min)
    assert apply_dwell(plan, Mode.HOLD, at(17, 59), at(18), 0, 60, cfg).mode == Mode.BATTERY
