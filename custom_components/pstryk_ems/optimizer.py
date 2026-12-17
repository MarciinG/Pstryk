"""Planer energetyczny magazynu – bez zależności od HA.

Zamiast progów „tanio/drogo” liczy energię: ile kWh dom pobierze w każdej godzinie
(prognoza zużycia − prognoza PV) i skąd najtaniej ją wziąć:

    1. godziny z deficytem rozpatrujemy od najdroższej,
    2. dla każdej szukamy najtańszego źródła energii w magazynie:
         – zapas już zgromadzony w magazynie (koszt 0),
         – nadwyżka PV w godzinie wcześniejszej (koszt = utracona wartość oddania / sprawność),
         – zakup z sieci w godzinie wcześniejszej (koszt = cena / sprawność),
    3. przepływ jest realizowany tylko, gdy cena w godzinie deficytu − koszt źródła
       − koszt zużycia ogniw > 0 (dla sieci: > minimalny zysk),
    4. przestrzegamy pojemności (SoC min–max w każdej godzinie) i mocy ładowania
       oraz rozładowania.

Dzięki temu magazyn ładuje się z sieci tylko tyle, ile naprawdę zabraknie, tylko
w najtańszych godzinach przed deficytem i tylko gdy różnica cen pokrywa straty
i zużycie. Plan jest przeliczany co kwadrans, więc błędy prognozy są na bieżąco korygowane.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

EPS = 1e-6


@dataclass(frozen=True)
class EnergySlot:
    """Przedział do optymalizacji (energia w kWh w całym przedziale)."""

    start: datetime
    hours: float
    buy: float  # realna cena zakupu (PLN/kWh) – po uwzględnieniu depozytu
    sell: float  # realna wartość oddania 1 kWh (0 = nadwyżka przepada)
    load_kwh: float
    pv_kwh: float

    @property
    def deficit(self) -> float:
        return max(0.0, self.load_kwh - self.pv_kwh)

    @property
    def surplus(self) -> float:
        return max(0.0, self.pv_kwh - self.load_kwh)


@dataclass
class EnergyResult:
    """Wynik optymalizacji."""

    grid_charge: list[float]  # kWh pobrane z sieci do magazynu
    pv_charge: list[float]  # kWh nadwyżki PV zaplanowane do magazynu
    discharge: list[float]  # kWh dostarczone z magazynu do domu
    stored: list[float]  # energia w magazynie na początku przedziału (n + 1 wartości)
    gain: float = 0.0  # szacowany zysk (PLN) względem pracy bez magazynu
    flows: list[tuple[int, int, float, float]] = field(default_factory=list)
    # (źródło: -1 = zapas, odbiorca, kWh dostarczone, zysk PLN/kWh)


@dataclass(frozen=True)
class BatteryParams:
    """Parametry magazynu (kWh, kW, sprawność cyklu 0–1, koszt zużycia PLN/kWh)."""

    stored_kwh: float
    min_kwh: float
    max_kwh: float
    charge_kw: float
    discharge_kw: float
    efficiency: float
    wear: float = 0.0
    min_spread: float = 0.0


def optimize(slots: list[EnergySlot], bat: BatteryParams) -> EnergyResult:
    """Zachłanny plan przepływów energii (opis w nagłówku modułu)."""
    n = len(slots)
    eff = min(1.0, max(0.01, bat.efficiency))
    eta = math.sqrt(eff)  # sprawność jednej strony (ładowanie lub rozładowanie)
    stored = [bat.stored_kwh] * (n + 1)
    grid = [0.0] * n
    pv = [0.0] * n
    dis = [0.0] * n
    inflow = [0.0] * n  # energia wejściowa (po stronie AC) w przedziale
    surplus_left = [s.surplus for s in slots]
    need = [s.deficit for s in slots]
    result = EnergyResult(grid, pv, dis, stored)

    def room(k: int, t: int) -> float:
        """Wolne miejsce w magazynie między końcem przedziału k a początkiem t (włącznie)."""
        return min((bat.max_kwh - stored[j] for j in range(k + 1, t + 1)), default=0.0)

    def reserve_left(t: int) -> float:
        """Energia ponad minimum dostępna po przedziale t do końca horyzontu."""
        return min((stored[j] - bat.min_kwh for j in range(t + 1, n + 1)), default=0.0)

    for t in sorted(range(n), key=lambda i: (-slots[i].buy, i)):
        price = slots[t].buy
        dis_cap = bat.discharge_kw * slots[t].hours
        while need[t] > EPS and dis_cap - dis[t] > EPS:
            # Kandydaci: (koszt za kWh dostarczoną, priorytet, źródło, rodzaj)
            cands: list[tuple[float, int, int, str]] = [(0.0, 0, -1, "stock")]
            for k in range(t):
                cap_in = bat.charge_kw * slots[k].hours - inflow[k]
                if cap_in <= EPS:
                    continue
                if surplus_left[k] > EPS:
                    cands.append((slots[k].sell / eff, 1 + k, k, "pv"))
                cands.append((slots[k].buy / eff, 1 + k, k, "grid"))
            # Najtańsze źródło; przy remisie najpóźniejsze (krócej trzyma energię),
            # a zapas magazynu na końcu – zostaje na godziny, których nie pokryje nic innego
            cands.sort(key=lambda c: (round(c[0], 6), -c[1]))
            done = False
            for cost, _, k, kind in cands:
                gain = price - cost - bat.wear
                if gain <= EPS:
                    break  # kolejne źródła są jeszcze droższe
                if kind == "grid" and gain <= bat.min_spread:
                    continue  # zakup z sieci wymaga minimalnego zysku
                want = min(need[t], dis_cap - dis[t])
                if kind == "stock":
                    amount = min(want, max(0.0, reserve_left(t)) * eta)
                else:
                    cap_in = bat.charge_kw * slots[k].hours - inflow[k]
                    amount = min(want, max(0.0, room(k, t)) * eta, cap_in * eff)
                    if kind == "pv":
                        amount = min(amount, surplus_left[k] * eff)
                if amount <= EPS:
                    continue
                if kind == "stock":
                    for j in range(t + 1, n + 1):
                        stored[j] -= amount / eta
                else:
                    src = amount / eff
                    inflow[k] += src
                    if kind == "pv":
                        pv[k] += src
                        surplus_left[k] -= src
                    else:
                        grid[k] += src
                    for j in range(k + 1, t + 1):
                        stored[j] += amount / eta
                dis[t] += amount
                need[t] -= amount
                result.gain += gain * amount
                result.flows.append((k, t, amount, gain))
                done = True
                break
            if not done:
                break
    return result
