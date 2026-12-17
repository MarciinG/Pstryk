"""Testy planera energetycznego, depozytu i prognoz."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from custom_components.pstryk_ems.const import (
    DEPOSIT_AUTO,
    DEPOSIT_YES,
    SETTLEMENT_NET_BILLING,
    SETTLEMENT_NONE,
    SETTLEMENT_PSTRYK,
    TARIFF_G12W,
    THRESHOLD_ENERGY,
)
from custom_components.pstryk_ems.forecast import (
    build_profile,
    merge_wh_hours,
    parse_correction,
    spread_daily,
    temp_coefficient,
)
from custom_components.pstryk_ems.optimizer import BatteryParams, EnergySlot, optimize
from custom_components.pstryk_ems.planner import (
    EnergyContext,
    Mode,
    PlannerConfig,
    PvState,
    make_plan,
)
from custom_components.pstryk_ems.settlement import cash_prices, deposit_status
from custom_components.pstryk_ems.tariff import Tariff
from custom_components.pstryk_ems.usage import DayUsage

from .helpers import T0, at, slots

DAY = [0.40, 0.35, 0.30, 0.32, 0.38, 0.55, 0.90, 1.20, 1.10, 0.70,
       0.60, 0.50, 0.45, 0.50, 0.60, 0.75, 0.95, 1.40, 1.60, 1.50,
       1.10, 0.80, 0.60, 0.45]

CFG = PlannerConfig(threshold_mode=THRESHOLD_ENERGY, capacity_kwh=10, charge_power_kw=5,
                    avg_load_kw=1.0, min_soc=20, cycle_cost=0.10, min_spread=0.05,
                    efficiency=90)


def _flat_load(kw):
    return EnergyContext(load_kwh={T0 + timedelta(hours=i): kw for i in range(48)})


def test_charges_only_needed_energy_in_cheapest_hours():
    plan = make_plan(slots(DAY * 2), at(2, 5), 30, CFG)
    assert plan.strategy == "energy"
    assert plan.mode == Mode.CHARGE
    assert plan.target_soc is not None and 30 < plan.target_soc <= 100
    charge_hours = {s.start.hour for s in plan.charge_slots if s.start.day == 1}
    # ładuje w najtańszych godzinach nocy (0,30 i 0,32), nie w droższej 00:00/01:00
    assert {2, 3} <= charge_hours
    assert not {0, 1} & charge_hours
    assert "zysk" in plan.reason
    assert plan.expected_gain > 0


def test_no_charging_when_spread_does_not_cover_losses_and_wear():
    # 0,90 → 1,00: po stratach (90%) i zużyciu 0,10 zł nie ma zysku
    prices = [0.90 if i % 2 else 1.00 for i in range(48)]
    plan = make_plan(slots(prices), at(2), 30, CFG)
    assert not plan.charge_slots
    assert plan.mode != Mode.CHARGE


def test_battery_energy_saved_for_most_expensive_hours():
    # 1 kWh ponad rezerwę: magazyn ma czekać na 18:00 (1,60 zł)
    plan = make_plan(slots(DAY * 2), at(17, 5), 31, CFG)
    assert plan.mode == Mode.HOLD
    assert "czeka" in plan.reason
    plan = make_plan(slots(DAY * 2), at(18, 5), 31, CFG)
    assert plan.mode == Mode.BATTERY


def test_pv_forecast_replaces_grid_charging():
    # Wieczorny szczyt pokryje nadwyżka z paneli w południe – w nocy kupujemy tylko
    # na poranny szczyt (przed słońcem)
    load = {T0 + timedelta(hours=i): 0.5 for i in range(48)}

    def grid_kwh(ctx):
        plan = make_plan(slots(DAY), at(2), 30, CFG, energy=ctx)
        return plan, sum(f["grid_charge_kwh"] for f in plan.forecast)

    _, without_pv = grid_kwh(EnergyContext(load_kwh=load))
    pv = {T0 + timedelta(hours=h): 4.0 for h in range(10, 14)}
    plan, with_pv = grid_kwh(EnergyContext(load_kwh=load, pv_kwh=pv))
    assert with_pv < without_pv
    assert plan.pv_to_battery_kwh > 0
    evening = [f for f in plan.forecast if f["start"].hour in (17, 18, 19)]
    assert all(f["mode"] == "battery" for f in evening)


def test_deposit_full_coverage_disables_grid_charging():
    ctx = EnergyContext(deposit_covered=True, full_coverage=True)
    plan = make_plan(slots(DAY * 2), at(2), 30, CFG, energy=ctx)
    assert plan.mode == Mode.AUTO
    assert not plan.charge_slots
    assert "Depozyt" in plan.reason


def test_net_billing_covered_arbitrage_only_on_distribution():
    waw = ZoneInfo("Europe/Warsaw")
    tariff = Tariff(kind=TARIFF_G12W, peak=0.40, off=0.08, vat=23)
    # 2 XII 2026 (środa) – ceny płaskie, różni się tylko dystrybucja
    start = datetime(2026, 12, 1, 23, tzinfo=timezone.utc)
    s = slots([1.0] * 24, start=start)
    buy, sell = cash_prices(s, SETTLEMENT_NET_BILLING, True, True, tariff, waw)
    assert round(buy[0], 4) == round(0.08 * 1.23, 4)  # 00:00 – poza szczytem
    assert round(buy[8], 4) == round(0.40 * 1.23, 4)  # 08:00 – szczyt
    assert sell == [0.0] * 24
    # Pstryk + pokryty depozyt: zakup i sprzedaż bez wartości
    buy, _ = cash_prices(s, SETTLEMENT_PSTRYK, True, True, tariff, waw)
    assert buy == [0.0] * 24
    # Bez rozliczenia: oddanie nic nie daje, zakup po pełnej cenie
    buy, sell = cash_prices(s, SETTLEMENT_NONE, False, True, tariff, waw)
    assert buy == [1.0] * 24 and sell == [0.0] * 24


def test_deposit_status():
    tariff = Tariff()
    today = date(2026, 12, 17)
    months = [DayUsage(date(2026, m, 1), 300.0, 500.0, 250.0, 320.0) for m in range(1, 12)]
    cur = DayUsage(date(2026, 12, 1), 300.0, 50.0, 250.0, 30.0)
    st = deposit_status(months, cur, today, SETTLEMENT_PSTRYK, DEPOSIT_AUTO, 10, tariff)
    assert st.months == 12 and st.source == "auto"
    assert st.deposit == 11 * 320 + 30 and st.cost == 12 * 250
    assert st.covers  # 3550 ≥ 3000 × 1,1
    st = deposit_status(months, cur, today, SETTLEMENT_PSTRYK, DEPOSIT_AUTO, 20, tariff)
    assert not st.covers  # 3550 < 3600
    # Za mało danych
    st = deposit_status(months[:3], None, today, SETTLEMENT_PSTRYK, DEPOSIT_AUTO, 10, tariff)
    assert not st.covers and st.source == "no_data"
    # Ręcznie
    assert deposit_status([], None, today, SETTLEMENT_PSTRYK, DEPOSIT_YES, 10, tariff).covers
    # Brak rozliczenia – nigdy
    assert not deposit_status(months, cur, today, SETTLEMENT_NONE, DEPOSIT_YES, 0, tariff).covers


def test_optimizer_respects_capacity_and_power():
    s = [EnergySlot(T0 + timedelta(hours=i), 1.0, p, 0.0, load, 0.0)
         for i, (p, load) in enumerate([(0.3, 0), (0.3, 0), (1.5, 6), (1.5, 6)])]
    bat = BatteryParams(stored_kwh=0, min_kwh=0, max_kwh=5, charge_kw=3, discharge_kw=4,
                        efficiency=0.9)
    res = optimize(s, bat)
    assert max(res.stored) <= 5 + 1e-6
    assert all(g <= 3 + 1e-6 for g in res.grid_charge)
    assert all(d <= 4 + 1e-6 for d in res.discharge)
    assert sum(res.discharge) > 0


def test_load_profile_and_temperature():
    waw = ZoneInfo("Europe/Warsaw")
    start = datetime(2026, 11, 2, tzinfo=waw)  # poniedziałek
    energy, temps = [], []
    for d in range(14):
        temp = 10 - d  # coraz zimniej
        for h in range(24):
            t = start + timedelta(days=d, hours=h)
            energy.append((t, 0.5 + 0.1 * (10 - temp) + (1.0 if h == 18 else 0)))
            temps.append((t, float(temp)))
    prof = build_profile(energy, temps)
    assert prof is not None and prof.days == 14
    assert prof.workday[18] > prof.workday[3]
    assert abs(prof.kw_per_deg - 0.1) < 0.01
    cold = prof.kwh(datetime(2026, 12, 2, 3, tzinfo=waw), 1, prof.ref_temp - 5)
    warm = prof.kwh(datetime(2026, 12, 2, 3, tzinfo=waw), 1, prof.ref_temp)
    assert abs(cold - warm - 0.5) < 0.05
    assert build_profile(energy[:24]) is None  # za mało dni
    assert temp_coefficient({}, {}) == 0


def test_pv_helpers():
    assert parse_correction("80, 90") == [0.8, 0.9] + [1.0] * 10
    merged = merge_wh_hours([
        {"2026-06-01T10:00:00+00:00": 1000, "2026-06-01T11:00:00+00:00": 2000},
        {"2026-06-01T10:00:00+00:00": 500},
    ])
    assert merged[datetime(2026, 6, 1, 10, tzinfo=timezone.utc)] == 1.5
    day = spread_daily(date(2026, 6, 21), 30.0, 54.4, 18.4)
    assert abs(sum(day.values()) - 30) < 1e-6
    peak = max(day, key=day.get)
    assert 9 <= peak.hour <= 11  # południe słoneczne ok. 10:45 UTC
    winter = spread_daily(date(2026, 12, 21), 5.0, 54.4, 18.4)
    assert len(winter) < len(day)


def test_energy_planner_without_capacity_falls_back():
    cfg = PlannerConfig(threshold_mode=THRESHOLD_ENERGY)
    plan = make_plan(slots(DAY), at(2), 30, cfg, pv=PvState())
    assert plan.strategy == "thresholds"
    assert "planer progowy" in plan.reason
