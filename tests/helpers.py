"""Pomocnicze funkcje testowe."""

from datetime import datetime, timedelta, timezone

from custom_components.pstryk_ems.planner import PriceSlot

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def slots(prices, start=T0, cheap=(), expensive=()):
    """Lista godzinowych przedziałów z podanych cen."""
    return [
        PriceSlot(
            start=start + timedelta(hours=i),
            end=start + timedelta(hours=i + 1),
            buy=p,
            sell=None if p is None else p * 0.5,
            is_cheap=i in cheap,
            is_expensive=i in expensive,
        )
        for i, p in enumerate(prices)
    ]


def at(hour, minute=0):
    return T0 + timedelta(hours=hour, minutes=minute)


def api_payload(prices, start=T0):
    """Odpowiedź API Pstryk w formacie unified-metrics."""
    frames = []
    for i, p in enumerate(prices):
        s = (start + timedelta(hours=i)).astimezone(timezone.utc)
        frames.append(
            {
                "start": s.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": (s + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "metrics": {
                    "pricing": {
                        "price_gross": p,
                        "price_net": None if p is None else round(p / 1.23, 4),
                        "price_prosumer_gross": None if p is None else round(p * 0.4, 4),
                        "is_cheap": p is not None and p < 0.5,
                        "is_expensive": p is not None and p > 1.0,
                    }
                },
            }
        )
    return {"frames": frames}
