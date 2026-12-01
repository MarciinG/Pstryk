"""Testy logiki planowania."""

from custom_components.pstryk_ems.const import (
    IDLE_AUTO,
    IDLE_HOLD,
    THRESHOLD_ABSOLUTE,
    THRESHOLD_RELATIVE,
)
from custom_components.pstryk_ems.planner import (
    Mode,
    PlannerConfig,
    make_plan,
    update_discharge_lock,
)

from .helpers import at, slots

# Typowa doba: tania noc, droga poranna i wieczorna szczytówka
DAY = [0.40, 0.35, 0.30, 0.32, 0.38, 0.55, 0.90, 1.20, 1.10, 0.70,
       0.60, 0.50, 0.45, 0.50, 0.60, 0.75, 0.95, 1.40, 1.60, 1.50,
       1.10, 0.80, 0.60, 0.45]

ABS = PlannerConfig(threshold_mode=THRESHOLD_ABSOLUTE, cheap_price=0.5,
                    expensive_price=1.0, min_spread=0.1, efficiency=90,
                    idle_mode=IDLE_HOLD)


def test_cheap_hour_charges():
    plan = make_plan(slots(DAY), at(2, 10), soc=40, cfg=ABS)
    assert plan.mode == Mode.CHARGE
    assert plan.target_price is not None


def test_expensive_hour_uses_battery():
    plan = make_plan(slots(DAY), at(18, 30), soc=80, cfg=ABS)
    assert plan.mode == Mode.BATTERY


def test_expensive_but_battery_empty_holds():
    plan = make_plan(slots(DAY), at(18), soc=10, cfg=ABS)
    assert plan.mode == Mode.HOLD
    assert "poniżej 25%" in plan.reason


def test_mid_price_follows_idle_mode():
    assert make_plan(slots(DAY), at(10), 50, ABS).mode == Mode.HOLD
    cfg = PlannerConfig(**{**ABS.__dict__, "idle_mode": IDLE_AUTO})
    assert make_plan(slots(DAY), at(10), 50, cfg).mode == Mode.AUTO


def test_full_battery_does_not_charge():
    plan = make_plan(slots(DAY), at(2), soc=100, cfg=ABS)
    assert plan.mode == Mode.HOLD
    assert "pełny" in plan.reason


def test_charges_only_cheapest_hours_needed():
    # 10 kWh, brakuje 50% = 5 kWh, moc 5 kW -> 1 godzina: najtańsza z 0..4 to 02:00
    cfg = PlannerConfig(**{**ABS.__dict__, "capacity_kwh": 10, "charge_power_kw": 5})
    plan = make_plan(slots(DAY), at(0), soc=50, cfg=cfg)
    assert [s.start.hour for s in plan.charge_slots] == [2]
    assert plan.mode == Mode.HOLD
    assert make_plan(slots(DAY), at(2), soc=50, cfg=cfg).mode == Mode.CHARGE


def test_small_spread_blocks_charging():
    flat = [0.45] * 6 + [0.52] * 6 + [0.45] * 12
    cfg = PlannerConfig(threshold_mode=THRESHOLD_ABSOLUTE, cheap_price=0.46,
                        expensive_price=0.50, min_spread=0.1, efficiency=90)
    plan = make_plan(slots(flat), at(1), soc=30, cfg=cfg)
    assert plan.mode != Mode.CHARGE
    assert "różnica" in plan.reason


def test_discharge_saved_for_most_expensive_hours():
    # 10 kWh, SoC 35%, min 25% -> 1 kWh netto ~0.95 kWh, dom 2 kW -> < 1 h:
    # magazyn powinien poczekać na 18:00 (1.60 zł)
    cfg = PlannerConfig(**{**ABS.__dict__, "capacity_kwh": 10, "avg_load_kw": 2})
    plan = make_plan(slots(DAY), at(17), soc=35, cfg=cfg)
    assert plan.mode == Mode.HOLD
    assert [s.start.hour for s in plan.discharge_slots] == [18]
    assert make_plan(slots(DAY), at(18), soc=35, cfg=cfg).mode == Mode.BATTERY


def test_flags_mode_uses_pstryk_flags():
    s = slots([0.6] * 24, cheap={3}, expensive={19})
    cfg = PlannerConfig()  # flagi
    assert make_plan(s, at(3), 50, cfg).mode == Mode.HOLD  # 0.6 vs 0.6*0.9-0.1 -> nieopłacalne
    cfg = PlannerConfig(min_spread=0, efficiency=100)
    s = slots([0.3] * 10 + [1.0] * 14, cheap={3}, expensive={19})
    assert make_plan(s, at(3), 50, cfg).mode == Mode.CHARGE
    assert make_plan(s, at(19), 50, cfg).mode == Mode.BATTERY


def test_relative_mode():
    cfg = PlannerConfig(threshold_mode=THRESHOLD_RELATIVE, cheap_percent=20,
                        expensive_percent=20, min_spread=0.1)
    plan = make_plan(slots(DAY), at(2), 50, cfg)
    assert plan.cheap_threshold < plan.expensive_threshold
    assert plan.mode == Mode.CHARGE
    assert make_plan(slots(DAY), at(18), 50, cfg).mode == Mode.BATTERY


def test_no_price_for_now():
    plan = make_plan(slots([None] * 24), at(5), 50, ABS)
    assert plan.mode == Mode.HOLD
    assert plan.current is None


def test_unknown_soc_never_uses_battery():
    assert make_plan(slots(DAY), at(2), None, ABS).mode == Mode.CHARGE
    plan = make_plan(slots(DAY), at(18), None, ABS)
    assert plan.mode == Mode.HOLD
    assert "brak odczytu SoC" in plan.reason


def test_min_soc_25_blocks_discharge():
    cfg = PlannerConfig(**{**ABS.__dict__, "min_soc": 25})
    assert make_plan(slots(DAY), at(18), 26, cfg).mode == Mode.BATTERY
    plan = make_plan(slots(DAY), at(18), 25, cfg)
    assert plan.mode == Mode.HOLD and "poniżej 25%" in plan.reason
    assert make_plan(slots(DAY), at(18), 12, cfg).mode == Mode.HOLD


def test_soc_hysteresis():
    cfg = PlannerConfig(min_soc=25, soc_hysteresis=5)
    locked = False
    seq = [(40, False), (25, True), (27, True), (29, True), (30, False), (28, False)]
    for soc, expected in seq:
        locked = update_discharge_lock(locked, soc, cfg)
        assert locked is expected, soc
    acfg = PlannerConfig(**{**ABS.__dict__, "min_soc": 25, "soc_hysteresis": 5})
    plan = make_plan(slots(DAY), at(18), 27, acfg, discharge_locked=True)
    assert plan.mode == Mode.HOLD and "poniżej 30%" in plan.reason


SMART = PlannerConfig(**{**ABS.__dict__, "idle_mode": "smart", "capacity_kwh": 10,
                         "charge_power_kw": 5, "min_soc": 25})


def test_smart_mid_price_uses_only_surplus():
    full = PlannerConfig(**{**SMART.__dict__, "avg_load_kw": 0.5})
    plan = make_plan(slots(DAY), at(10), 100, full)
    assert plan.mode == Mode.BATTERY and "nadwyżka" in plan.reason
    # Mniej energii -> zostaje wyłącznie na drogi wieczór
    small = PlannerConfig(**{**SMART.__dict__, "avg_load_kw": 1})
    plan = make_plan(slots(DAY), at(15), 60, small)
    assert plan.mode == Mode.HOLD
    assert sorted(s.start.hour for s in plan.discharge_slots) == [17, 18, 19, 20]


def test_smart_not_worth_below_recharge_cost():
    # Pośrednia cena 0.55 < 0.45/0.9 + 0.1 = 0.60 -> nie opłaca się rozładowywać
    prices = [0.45] * 6 + [0.55] * 6 + [1.5] * 4 + [0.45] * 8
    cfg = PlannerConfig(**{**SMART.__dict__, "avg_load_kw": 0.2})
    plan = make_plan(slots(prices), at(8), 100, cfg)
    assert plan.mode == Mode.HOLD


def test_smart_without_sizing_falls_back_to_hold():
    cfg = PlannerConfig(**{**ABS.__dict__, "idle_mode": "smart"})
    assert make_plan(slots(DAY), at(10), 100, cfg).mode == Mode.HOLD
    assert make_plan(slots(DAY), at(18), 100, cfg).mode == Mode.BATTERY


def test_schedule_covers_horizon():
    plan = make_plan(slots(DAY), at(12), 50, ABS)
    assert len(plan.schedule) == 12
    assert {m for _, m in plan.schedule} >= {Mode.BATTERY}


def test_smart_uses_battery_when_cheap_recharge_follows():
    # 10:00 za 0.70 zł, a o 12:00 tanie doładowanie za 0.45 zł -> opłaca się
    small = PlannerConfig(**{**SMART.__dict__, "avg_load_kw": 1})
    plan = make_plan(slots(DAY), at(10), 60, small)
    assert plan.mode == Mode.BATTERY
    assert [s.start.hour for s in plan.charge_slots] == [12]


# ------------------------------------------------------------------ PV
from datetime import timedelta  # noqa: E402
from datetime import timezone as _tz

from custom_components.pstryk_ems.planner import (  # noqa: E402
    PvState,
    expected_pv_to_battery,
    update_pv_flag,
)


def test_no_grid_charging_while_pv_produces():
    pv = PvState(power_kw=2.5, producing=True)
    plan = make_plan(slots(DAY), at(12), 40, ABS, pv=pv)
    assert plan.mode == Mode.HOLD
    assert "panele produkują" in plan.reason
    # Panele nie produkują -> normalne ładowanie z sieci
    assert make_plan(slots(DAY), at(12), 40, ABS, pv=PvState(power_kw=0.0)).mode == Mode.CHARGE


def test_negative_price_charges_even_with_pv():
    prices = list(DAY)
    prices[12] = -0.20
    plan = make_plan(slots(prices), at(12), 40, ABS, pv=PvState(power_kw=4, producing=True))
    assert plan.mode == Mode.CHARGE and "Ujemna" in plan.reason


def test_pv_flag_hysteresis():
    cfg = PlannerConfig(pv_min_power_kw=0.3)
    f = False
    for power, expected in [(0.1, False), (0.3, True), (0.2, True), (0.14, False), (None, False)]:
        f = update_pv_flag(f, power, cfg)
        assert f is expected, power


def test_pv_forecast_reduces_night_grid_charging():
    # Doba z wieczornym szczytem (17-20). Noc 0-4 tania.
    prices = [0.30] * 5 + [0.70] * 12 + [1.50] * 4 + [0.70] * 3
    cfg = PlannerConfig(**{**ABS.__dict__, "capacity_kwh": 10, "charge_power_kw": 2.5,
                           "pv_battery_share": 50})
    # Bez prognozy: brakuje 6 kWh (SoC 40%) -> 2.4 h -> ładujemy 3 tanie godziny
    base = make_plan(slots(prices), at(0), 40, cfg)
    assert len(base.charge_slots) == 3
    # Prognoza 8 kWh na dziś, 50% do magazynu = 4 kWh -> z sieci tylko 2 kWh -> 1 godzina
    pv = PvState(forecast_today_kwh=8)
    plan = make_plan(slots(prices), at(0), 40, cfg, pv=pv)
    assert len(plan.charge_slots) == 1 and plan.pv_to_battery_kwh == 4
    # Słoneczny dzień: panele naładują całość -> zero ładowania z sieci
    plan = make_plan(slots(prices), at(0), 40, cfg, pv=PvState(forecast_today_kwh=20))
    assert plan.charge_slots == [] and plan.mode == Mode.HOLD
    assert "naładują panele" in plan.reason


def test_pv_forecast_ignored_for_morning_peak():
    pv = PvState(forecast_today_kwh=30, forecast_tomorrow_kwh=30, tz=_tz(timedelta(hours=1)))
    cfg = PlannerConfig(pv_battery_share=100)
    assert expected_pv_to_battery(at(6), at(0), pv, cfg) == 0  # 07:00 lokalnie
    assert expected_pv_to_battery(at(17), at(0), pv, cfg) == 30
    assert expected_pv_to_battery(at(24 + 17), at(20), pv, cfg) == 30  # jutro
    assert expected_pv_to_battery(at(48 + 17), at(0), pv, cfg) == 0  # pojutrze – brak prognozy


def test_no_export_makes_room_for_pv():
    # Wieczorny szczyt, 10:00 cena pośrednia, magazyn pełny, słoneczna prognoza
    prices = [0.30] * 6 + [0.70] * 11 + [1.50] * 4 + [0.70] * 3
    tz = _tz(timedelta(hours=1))
    cfg = PlannerConfig(**{**ABS.__dict__, "capacity_kwh": 10, "charge_power_kw": 5,
                           "avg_load_kw": 1, "export_allowed": False})
    pv = PvState(forecast_today_kwh=16, tz=tz)  # 50% -> 8 kWh do magazynu
    plan = make_plan(slots(prices), at(9), 90, cfg, pv=pv)  # 10:00 lokalnie
    assert plan.mode == Mode.BATTERY and "miejsce" in plan.reason
    assert plan.pv_overflow_kwh == 7
    # Gdy wolno oddawać do sieci – nic nie robimy
    exp_cfg = PlannerConfig(**{**cfg.__dict__, "export_allowed": True})
    assert make_plan(slots(prices), at(9), 90, exp_cfg, pv=pv).mode == Mode.HOLD
    # Wystarczająco miejsca -> czekamy
    small_pv = PvState(forecast_today_kwh=12, tz=tz)  # 6 kWh, miejsca 6.5 kWh
    assert make_plan(slots(prices), at(9), 35, cfg, pv=small_pv).mode == Mode.HOLD


def test_no_export_keeps_energy_for_morning_peak():
    prices = [0.30] * 6 + [1.50] * 3 + [0.70] * 15  # szczyt 07-10 lokalnie
    tz = _tz(timedelta(hours=1))
    cfg = PlannerConfig(**{**ABS.__dict__, "capacity_kwh": 10, "charge_power_kw": 5,
                           "avg_load_kw": 1, "export_allowed": False})
    pv = PvState(forecast_today_kwh=30, tz=tz)
    plan = make_plan(slots(prices), at(4, 30), 90, cfg, pv=pv)  # 05:30 lokalnie, przed szczytem
    assert plan.mode != Mode.BATTERY
    assert plan.pv_overflow_kwh == 0


def test_pv_sufficient_blocks_grid_charging_only_when_enough():
    from custom_components.pstryk_ems.planner import update_pv_sufficient

    # Panele 3 kW, dom 1 kW -> nadwyżka 2 kW -> bez ładowania z sieci
    pv = PvState(power_kw=3.0, producing=True, sufficient=True, surplus_kw=2.0)
    plan = make_plan(slots(DAY), at(12), 40, ABS, pv=pv)
    assert plan.mode == Mode.HOLD and "pokrywają zużycie" in plan.reason
    # Panele 1 kW, dom 2 kW -> za mało -> tani prąd z sieci ładuje magazyn
    pv = PvState(power_kw=1.0, producing=True, sufficient=False, surplus_kw=-1.0)
    assert make_plan(slots(DAY), at(12), 40, ABS, pv=pv).mode == Mode.CHARGE
    # Histereza: włącz od 0.5 kW nadwyżki, wyłącz poniżej 0.25 kW
    cfg = PlannerConfig(pv_sufficient_margin_kw=0.5)
    s = False
    for surplus, expected in [(0.3, False), (0.6, True), (0.3, True), (0.2, False), (None, None)]:
        s = update_pv_sufficient(bool(s), surplus, cfg)
        assert s is expected, surplus
