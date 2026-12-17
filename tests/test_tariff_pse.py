"""Testy taryf G12/G12w, świąt i cen z PSE."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from custom_components.pstryk_ems.const import TARIFF_API, TARIFF_G12, TARIFF_G12W
from custom_components.pstryk_ems.pse import build_slots, parse_rce
from custom_components.pstryk_ems.tariff import (
    Tariff,
    apply_tariff,
    easter,
    is_offpeak,
    polish_holidays,
)

from .helpers import slots

WAW = ZoneInfo("Europe/Warsaw")


def test_easter_and_holidays():
    assert easter(2026) == date(2026, 4, 5)
    assert easter(2027) == date(2027, 3, 28)
    h = polish_holidays(2026)
    assert date(2026, 4, 6) in h  # Poniedziałek Wielkanocny
    assert date(2026, 6, 4) in h  # Boże Ciało
    assert date(2026, 5, 24) in h  # Zielone Świątki
    assert date(2026, 12, 24) in h  # Wigilia od 2025
    assert date(2024, 12, 24) not in polish_holidays(2024)


def test_g12w_zones():
    wed = datetime(2026, 12, 16, tzinfo=WAW)  # środa
    assert not is_offpeak(TARIFF_G12W, wed.replace(hour=8))
    assert is_offpeak(TARIFF_G12W, wed.replace(hour=13))
    assert not is_offpeak(TARIFF_G12W, wed.replace(hour=15))
    assert is_offpeak(TARIFF_G12W, wed.replace(hour=22))
    assert is_offpeak(TARIFF_G12W, wed.replace(hour=5))
    # Weekend i święto – cała doba
    assert is_offpeak(TARIFF_G12W, datetime(2026, 12, 19, 18, tzinfo=WAW))
    assert is_offpeak(TARIFF_G12W, datetime(2026, 12, 24, 18, tzinfo=WAW))
    # G12 nie zna weekendów
    assert not is_offpeak(TARIFF_G12, datetime(2026, 12, 19, 18, tzinfo=WAW))


def test_apply_tariff_adds_zone_difference():
    tariff = Tariff(kind=TARIFF_G12W, peak=0.40, off=0.08, base=0.35, vat=23)
    # 1 XII 2026 to wtorek; T0 = 00:00 UTC = 01:00 lokalnie (strefa pozaszczytowa)
    src = slots([1.0] * 24)
    out = apply_tariff(src, tariff, WAW)
    night = out[0].buy  # 01:00
    morning = out[7].buy  # 08:00
    assert round(night, 4) == round(1.0 + (0.08 - 0.35) * 1.23, 4)
    assert round(morning, 4) == round(1.0 + (0.40 - 0.35) * 1.23, 4)
    # Bez zmian dla „z API”
    assert apply_tariff(src, Tariff(kind=TARIFF_API), WAW) is src


def test_apply_tariff_skips_when_api_has_zones():
    from dataclasses import replace

    src = [replace(s, dist=0.08 if s.start.hour < 5 else 0.40) for s in slots([1.0] * 24)]
    out = apply_tariff(src, Tariff(kind=TARIFF_G12W), WAW)
    assert [s.buy for s in out] == [s.buy for s in src]


def test_pse_parse_and_formula():
    base = datetime(2026, 12, 16, 23, 15, tzinfo=timezone.utc)
    records = [
        {"dtime_utc": (base + timedelta(minutes=15 * i)).strftime("%Y-%m-%d %H:%M:%S"),
         "period": f"00:{15 * i:02d} - 00:{15 * i + 15:02d}" if i < 3 else "00:45 - 01:00",
         "rce_pln": 400 + 40 * i}
        for i in range(4)
    ]
    rce = parse_rce(records)
    hour = datetime(2026, 12, 16, 23, tzinfo=timezone.utc)
    assert list(rce) == [hour]
    assert rce[hour] == 460  # średnia z 4 kwadransów
    tariff = Tariff(kind=TARIFF_G12W, peak=0.40, off=0.08, base=0.35, vat=23)
    [slot] = build_slots(rce, tariff, adder=0.1, sell_factor=1.23, tz=WAW)
    # 00:00 w czwartek – strefa pozaszczytowa
    assert slot.buy == round((0.46 + 0.1 + 0.08) * 1.23, 4)
    assert slot.sell == round(0.46 * 1.23, 4)
    assert slot.source == "pse"
    # Ujemna RCE – oddanie nic nie daje
    [neg] = build_slots({hour: -50.0}, tariff, 0.1, 1.23, WAW)
    assert neg.sell == 0
