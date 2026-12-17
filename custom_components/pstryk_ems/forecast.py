"""Prognozy zużycia domu i produkcji PV na kolejne godziny – bez zależności od HA.

Zużycie: profil godzinowy z historii (osobno dni robocze i wolne) plus poprawka
na temperaturę dla pompy ciepła – ile kW więcej dom pobiera na każdy °C chłodniej
niż średnio w okresie, z którego zbudowano profil. Współczynnik można podać ręcznie
albo wyznaczyć z historii (regresja dobowego zużycia względem średniej temperatury).

Produkcja PV: godzinowa prognoza z integracji prognoz (Forecast.Solar, Solcast –
te same, które ustawia się w panelu Energia, np. dwie płaszczyzny dachu), a gdy jej
brak – dzienna suma rozłożona na godziny między wschodem a zachodem słońca.
Obie można skorygować miesięcznym współczynnikiem (np. zacienienie zimą).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo

from .tariff import is_free_day


@dataclass(frozen=True)
class LoadProfile:
    """Godzinowy profil zużycia (kWh w każdej godzinie doby)."""

    workday: tuple[float, ...]
    freeday: tuple[float, ...]
    days: int
    ref_temp: float | None = None
    kw_per_deg: float = 0.0  # dodatkowa moc na każdy °C poniżej ref_temp

    def kwh(self, local: datetime, hours: float = 1.0, temp: float | None = None) -> float:
        """Prognozowane zużycie w przedziale zaczynającym się o `local`."""
        table = self.freeday if is_free_day(local.date()) else self.workday
        base = table[local.hour] * hours
        if temp is not None and self.ref_temp is not None and self.kw_per_deg > 0:
            base += self.kw_per_deg * (self.ref_temp - temp) * hours
        return max(0.05 * hours, base)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def temp_coefficient(
    daily_kwh: dict[date, float], daily_temp: dict[date, float]
) -> float:
    """kW na °C z regresji liniowej dobowego zużycia względem średniej temperatury.

    Zwraca 0, gdy danych jest za mało (mniej niż 7 dni albo rozrzut temperatur < 3°C)
    lub gdy zużycie nie rośnie wraz ze spadkiem temperatury.
    """
    days = [d for d in daily_kwh if d in daily_temp]
    if len(days) < 7:
        return 0.0
    xs = [daily_temp[d] for d in days]
    ys = [daily_kwh[d] for d in days]
    if max(xs) - min(xs) < 3:
        return 0.0
    mx, my = _mean(xs), _mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    return max(0.0, -slope / 24)


def build_profile(
    energy: list[tuple[datetime, float]],
    temps: list[tuple[datetime, float]] | None = None,
    kw_per_deg: float = 0.0,
    min_days: int = 3,
) -> LoadProfile | None:
    """Profil z godzinowych próbek (czas lokalny początku godziny, kWh).

    `temps` – godzinowe średnie temperatury zewnętrzne (czas lokalny), opcjonalnie.
    `kw_per_deg` > 0 wymusza współczynnik; 0 = wyznacz z historii.
    """
    samples = [(t, v) for t, v in energy if v is not None and 0 <= v < 50]
    day_set = {t.date() for t, _ in samples}
    if len(day_set) < min_days:
        return None
    buckets: dict[tuple[bool, int], list[float]] = {}
    daily: dict[date, list[float]] = {}
    for t, v in samples:
        buckets.setdefault((is_free_day(t.date()), t.hour), []).append(v)
        daily.setdefault(t.date(), []).append(v)
    every = {h: [v for (_, hh), vals in buckets.items() if hh == h for v in vals] for h in range(24)}
    overall = _mean([v for _, v in samples])

    def table(free: bool) -> tuple[float, ...]:
        out = []
        for h in range(24):
            vals = buckets.get((free, h)) or every[h]
            out.append(round(_mean(vals) if vals else overall, 4))
        return tuple(out)

    ref_temp = None
    coef = max(0.0, kw_per_deg)
    if temps:
        tvals = [v for _, v in temps if v is not None]
        if tvals:
            ref_temp = _mean(tvals)
        if coef == 0:
            full_days = {d: sum(v) for d, v in daily.items() if len(v) >= 20}
            by_day: dict[date, list[float]] = {}
            for t, v in temps:
                if v is not None:
                    by_day.setdefault(t.date(), []).append(v)
            coef = temp_coefficient(
                full_days, {d: _mean(v) for d, v in by_day.items() if len(v) >= 12}
            )
    return LoadProfile(
        workday=table(False),
        freeday=table(True),
        days=len(day_set),
        ref_temp=ref_temp,
        kw_per_deg=round(coef, 4),
    )


def parse_correction(text: str | None) -> list[float]:
    """12 współczynników miesięcznych z tekstu „100,100,90,...” (procenty)."""
    out = [1.0] * 12
    if not text:
        return out
    parts = [p.strip() for p in str(text).replace(";", ",").split(",") if p.strip()]
    for i, part in enumerate(parts[:12]):
        try:
            value = float(part.replace("%", ""))
        except ValueError:
            continue
        out[i] = max(0.0, value / 100)
    return out


def merge_wh_hours(forecasts: list[dict[str, float]]) -> dict[datetime, float]:
    """Sumuje godzinowe prognozy (Wh) kilku płaszczyzn do kWh na godzinę UTC."""
    total: dict[datetime, float] = {}
    for fc in forecasts:
        for key, wh in (fc or {}).items():
            try:
                moment = datetime.fromisoformat(str(key).replace("Z", "+00:00"))
                value = float(wh)
            except (TypeError, ValueError):
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            hour = moment.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
            total[hour] = total.get(hour, 0.0) + value / 1000
    return total


def _daylight_utc(day: date, lat: float, lon: float) -> tuple[float, float]:
    """Wschód i zachód słońca (godziny UTC, ułamkowe) – przybliżenie NOAA."""
    n = day.timetuple().tm_yday
    gamma = 2 * math.pi / 365 * (n - 1)
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
    )
    eot = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    phi = math.radians(lat)
    cos_ha = (math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl))) - math.tan(
        phi
    ) * math.tan(decl)
    cos_ha = max(-1.0, min(1.0, cos_ha))
    ha = math.degrees(math.acos(cos_ha))
    noon = 720 - 4 * lon - eot  # minuty UTC
    return (noon - 4 * ha) / 60, (noon + 4 * ha) / 60


def spread_daily(
    day: date, total_kwh: float, lat: float, lon: float
) -> dict[datetime, float]:
    """Rozkłada dzienną prognozę PV na godziny UTC (krzywa sinusoidalna)."""
    if total_kwh <= 0:
        return {}
    rise, sset = _daylight_utc(day, lat, lon)
    length = sset - rise
    if length <= 0:
        return {}
    base = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    weights: dict[datetime, float] = {}
    for h in range(-2, 26):
        # Całka z sin na przedziale [h, h+1] przyciętym do dnia
        a, b = max(h, rise), min(h + 1, sset)
        if b <= a:
            continue
        w = (math.cos(math.pi * (a - rise) / length) - math.cos(math.pi * (b - rise) / length))
        weights[base + timedelta(hours=h)] = w
    norm = sum(weights.values())
    return {t: total_kwh * w / norm for t, w in weights.items()} if norm > 0 else {}


def local_day(moment: datetime, tz: tzinfo) -> date:
    return moment.astimezone(tz).date()
