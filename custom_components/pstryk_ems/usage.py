"""Dane z licznika: zużycie, oddanie do sieci i koszty (bez zależności od HA)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone, tzinfo
from typing import Any


@dataclass(frozen=True)
class DayUsage:
    """Dobowe dane rozliczeniowe Pstryka."""

    day: date
    import_kwh: float
    export_kwh: float
    cost: float  # koszt zakupu brutto (PLN), z dystrybucją i podatkami
    export_value: float  # wartość energii oddanej (PLN)

    def as_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "import_kwh": self.import_kwh,
            "export_kwh": self.export_kwh,
            "cost": self.cost,
            "export_value": self.export_value,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DayUsage:
        return cls(
            day=date.fromisoformat(d["day"]),
            import_kwh=float(d["import_kwh"]),
            export_kwh=float(d["export_kwh"]),
            cost=float(d["cost"]),
            export_value=float(d["export_value"]),
        )


def _num(*values: Any) -> float:
    for value in values:
        if value is None or value == "":
            continue
        try:
            return float(str(value).replace(",", "."))
        except ValueError:
            continue
    return 0.0


def parse_daily_usage(payload: dict[str, Any], tz: tzinfo) -> list[DayUsage]:
    """Parsuje odpowiedź unified-metrics (metrics=meter_values,cost, resolution=day)."""
    days: list[DayUsage] = []
    frames = payload.get("frames") or []
    if not isinstance(frames, list):
        return days
    for frame in frames:
        if not isinstance(frame, dict) or "start" not in frame:
            continue
        metrics = frame.get("metrics") or {}
        meter = metrics.get("meter_values") or {}
        cost = metrics.get("cost") or {}
        start = datetime.fromisoformat(str(frame["start"]).replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        days.append(
            DayUsage(
                day=start.astimezone(tz).date(),
                import_kwh=_num(
                    meter.get("energy_active_import_register"), frame.get("fae_usage")
                ),
                export_kwh=_num(
                    meter.get("energy_active_export_register"), frame.get("rae")
                ),
                cost=abs(
                    _num(
                        cost.get("energy_import_cost"),
                        cost.get("energy_active_import_register_cost"),
                        frame.get("fae_cost"),
                    )
                ),
                export_value=_num(
                    cost.get("energy_sold_value"),
                    cost.get("energy_active_export_register_value"),
                    frame.get("energy_sold_value"),
                ),
            )
        )
    days.sort(key=lambda d: d.day)
    return days


@dataclass(frozen=True)
class UsageSummary:
    """Podsumowanie dla czujników."""

    today: DayUsage | None
    yesterday: DayUsage | None
    month_import_kwh: float
    month_export_kwh: float
    month_cost: float
    month_export_value: float
    month_days: list[DayUsage]
    month_cost_forecast: float | None

    @property
    def month_balance(self) -> float:
        """Bilans finansowy miesiąca: koszt zakupu − wartość energii oddanej (PLN)."""
        return self.month_cost - self.month_export_value

    @property
    def month_avg_price(self) -> float | None:
        """Średnia cena zapłacona w tym miesiącu (PLN/kWh, z dystrybucją)."""
        if self.month_import_kwh <= 0:
            return None
        return self.month_cost / self.month_import_kwh


def summarize(days: list[DayUsage], today: date, days_in_month: int) -> UsageSummary:
    """Liczy dziś / wczoraj / bieżący miesiąc."""
    by_day = {d.day: d for d in days}
    month = [d for d in days if d.day.year == today.year and d.day.month == today.month]
    yesterday = date.fromordinal(today.toordinal() - 1)
    cost = sum(d.cost for d in month)
    # Prognoza: średnia z pełnych dni × liczba dni w miesiącu
    full = [d for d in month if d.day < today]
    forecast = (
        sum(d.cost for d in full) / len(full) * days_in_month if full else None
    )
    return UsageSummary(
        today=by_day.get(today),
        yesterday=by_day.get(yesterday),
        month_import_kwh=sum(d.import_kwh for d in month),
        month_export_kwh=sum(d.export_kwh for d in month),
        month_cost=cost,
        month_export_value=sum(d.export_value for d in month),
        month_days=month,
        month_cost_forecast=forecast,
    )


@dataclass(frozen=True)
class YearSummary:
    """Podsumowanie roku kalendarzowego (miesiące z API + bieżący miesiąc z danych dobowych)."""

    year: int
    months: list[DayUsage]
    import_kwh: float
    export_kwh: float
    cost: float
    export_value: float

    @property
    def balance(self) -> float:
        """Bilans finansowy: koszt zakupu − wartość energii oddanej (PLN)."""
        return self.cost - self.export_value

    @property
    def energy_balance(self) -> float:
        """Bilans energii: pobrane − oddane (kWh)."""
        return self.import_kwh - self.export_kwh

    @property
    def avg_buy_price(self) -> float | None:
        return self.cost / self.import_kwh if self.import_kwh > 0 else None

    @property
    def avg_sell_price(self) -> float | None:
        return self.export_value / self.export_kwh if self.export_kwh > 0 else None


def summarize_year(
    months: list[DayUsage], today: date, current_month: UsageSummary | None
) -> YearSummary:
    """Łączy zamknięte miesiące roku z bieżącym miesiącem.

    Bieżący miesiąc bierzemy z danych dobowych (odświeżanych co godzinę), a jeśli ich
    brak – z danych miesięcznych.
    """
    by_month = {
        m.day.month: m for m in months if m.day.year == today.year and m.day.month <= today.month
    }
    if current_month is not None:
        by_month[today.month] = DayUsage(
            day=today.replace(day=1),
            import_kwh=current_month.month_import_kwh,
            export_kwh=current_month.month_export_kwh,
            cost=current_month.month_cost,
            export_value=current_month.month_export_value,
        )
    ordered = [by_month[k] for k in sorted(by_month)]
    return YearSummary(
        year=today.year,
        months=ordered,
        import_kwh=sum(m.import_kwh for m in ordered),
        export_kwh=sum(m.export_kwh for m in ordered),
        cost=sum(m.cost for m in ordered),
        export_value=sum(m.export_value for m in ordered),
    )
