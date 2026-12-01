# Pstryk Energy Manager dla Home Assistanta

Integracja pobiera dynamiczne ceny energii z API Pstryk i na ich podstawie wyznacza,
co ma robić domowy magazyn energii:

| Tryb (`sensor.pstryk_battery_mode`) | Kiedy | Co robi dom |
|---|---|---|
| `charge` | prąd **tani** i opłaca się go zmagazynować | dom zasilany z sieci **+ ładowanie magazynu z sieci** |
| `battery` | prąd **drogi** | dom zasilany **z magazynu** |
| `hold` | cena pośrednia (domyślnie) | dom z sieci, magazyn czeka na drogie godziny |
| `auto` | cena pośrednia (jeśli tak ustawisz) | normalna praca falownika (autokonsumpcja) |

Do tego dochodzi blueprint automatyzacji, który przy każdej zmianie trybu wykonuje akcje
dla Twojego falownika.

## Instalacja

**HACS:** HACS → menu ⋮ → *Niestandardowe repozytoria* → wklej adres repozytorium z tym
kodem, kategoria *Integracja* → zainstaluj *Pstryk Energy Manager* → restart HA.

**Ręcznie:** skopiuj katalog `custom_components/pstryk_ems` do `config/custom_components/`,
a `blueprints/automation/pstryk_ems` do `config/blueprints/automation/`. Zrestartuj HA.

## Konfiguracja

1. W aplikacji Pstryk wygeneruj klucz API (Konto → Urządzenia i integracje → API).
2. HA → Ustawienia → Urządzenia i usługi → Dodaj integrację → **Pstryk Energy Manager**
   → wklej klucz.
3. Kliknij **Konfiguruj** przy integracji i ustaw strategię:

| Opcja | Znaczenie |
|---|---|
| Sposób wyznaczania taniej/drogiej energii | **Flagi Pstryka** (godziny oznaczone przez Pstryka jako tanie/drogie), **stałe progi** w zł/kWh albo **względnie** (X% najtańszych i najdroższych godzin z dziś+jutro) |
| Czujnik SoC | encja z % naładowania magazynu, np. `sensor.battery_soc`; zalecane |
| Minimalny SoC | poniżej tej wartości magazyn nie zasila domu |
| Docelowy SoC | do ilu % ładować z sieci |
| Pojemność, moc ładowania | jeśli podasz, integracja wybierze tylko tyle **najtańszych** godzin, ile potrzeba do naładowania (zamiast ładować w każdej taniej godzinie) |
| Średni pobór domu | jeśli podasz, przy małym zapasie energii magazyn zostanie zużyty w **najdroższych** godzinach drogiego okresu |
| Sprawność cyklu, minimalny zysk | ładowanie z sieci tylko gdy `cena teraz ≤ średnia cena najbliższego drogiego okresu × sprawność − minimalny zysk` – nie ma sensu ładować za 0,90 zł, żeby oszczędzić 1,00 zł |
| Godziny pośrednie | `hold` (dom z sieci, magazyn czeka) albo `auto` (normalna praca falownika) |

### Jak to liczy

1. Bierze ceny na dziś i jutro (jutrzejsze pojawiają się zwykle ok. 13–14).
2. Klasyfikuje każdą godzinę jako tanią, drogą albo pośrednią.
3. **Rozładowanie:** w najbliższym drogim okresie wybiera godziny dla magazynu
   (wszystkie albo najdroższe, gdy energii nie starczy na cały okres).
4. **Ładowanie:** spośród tanich godzin *przed* najbliższym drogim okresem wybiera te
   najtańsze i opłacalne.
5. Plan jest przeliczany co kwadrans i przy każdej zmianie SoC. API jest odpytywane
   oszczędnie (start, po 13:00 do skutku o ceny na jutro, co ~6 h), więc limity Pstryka
   nie są problemem.

## Encje

| Encja | Opis |
|---|---|
| `sensor.pstryk_battery_mode` | tryb: `charge` / `battery` / `hold` / `auto`; atrybuty: `reason` (dlaczego), `schedule` (plan na kolejne godziny), progi, `next_charge_start`, `next_discharge_start` |
| `sensor.pstryk_buy_price` | bieżąca cena zakupu (zł/kWh brutto); atrybuty `today`, `tomorrow` (listy cen godzinowych), `today_min/max/avg` |
| `sensor.pstryk_sell_price` | bieżąca cena sprzedaży (prosument) |
| `sensor.pstryk_next_buy_price` | cena w następnej godzinie |
| `sensor.pstryk_today_min_price`, `_max_`, `_avg_` | statystyki dnia |
| `sensor.pstryk_next_charge`, `sensor.pstryk_next_discharge` | kiedy najbliższe ładowanie / rozładowanie |
| `binary_sensor.pstryk_cheap_now`, `binary_sensor.pstryk_expensive_now` | czy teraz tanio / drogo |
| `binary_sensor.pstryk_charge_from_grid`, `binary_sensor.pstryk_use_battery` | wygodne „przełączniki” do własnych automatyzacji |
| `binary_sensor.pstryk_tomorrow_available` | czy są już ceny na jutro |

## Automatyzacja (blueprint)

Ustawienia → Automatyzacje → Blueprinty → **Pstryk – sterowanie magazynem energii**.
Wskaż `sensor.pstryk_battery_mode`, opcjonalnie `input_boolean` do wyłączania automatyki
na czas ręcznego sterowania, a następnie dla każdego trybu dodaj akcje swojego falownika.

Przykład (encje są przykładowe – nazwy zależą od integracji Twojego falownika):

```yaml
use_blueprint:
  path: pstryk_ems/battery_control.yaml
  input:
    mode_sensor: sensor.pstryk_battery_mode
    enable_entity: input_boolean.magazyn_automatyka
    charge_actions:          # TANIO: dom z sieci + ładowanie z sieci
      - action: select.select_option
        target: { entity_id: select.inverter_work_mode }
        data: { option: "Force charge" }
      - action: number.set_value
        target: { entity_id: number.inverter_grid_charge_power }
        data: { value: 5000 }
    battery_actions:         # DROGO: dom z magazynu
      - action: select.select_option
        target: { entity_id: select.inverter_work_mode }
        data: { option: "Self use" }
      - action: number.set_value
        target: { entity_id: number.inverter_discharge_min_soc }
        data: { value: 15 }
    hold_actions:            # POŚREDNIO: dom z sieci, magazyn czeka
      - action: select.select_option
        target: { entity_id: select.inverter_work_mode }
        data: { option: "Self use" }
      - action: number.set_value
        target: { entity_id: number.inverter_discharge_min_soc }
        data: { value: 100 }   # blokada rozładowania
    auto_actions: []
```

Jeśli wolisz pisać automatyzacje samodzielnie, wystarczy wyzwalacz na zmianę stanu
`sensor.pstryk_battery_mode` albo na `binary_sensor.pstryk_charge_from_grid` /
`binary_sensor.pstryk_use_battery`.

## Wykres cen (ApexCharts card)

```yaml
type: custom:apexcharts-card
graph_span: 48h
span: { start: day }
now: { show: true, label: Teraz }
header: { show: true, title: Ceny Pstryk, show_states: true }
series:
  - entity: sensor.pstryk_buy_price
    name: Zakup
    type: column
    data_generator: |
      return [...entity.attributes.today, ...entity.attributes.tomorrow]
        .map(p => [new Date(p.start).getTime(), p.price]);
```

## Testy

```bash
pip install pytest-homeassistant-custom-component
pytest
```

## Uwagi

- Nazwy pól API (`price_gross`, `price_prosumer_gross`, `is_cheap`, `is_expensive`,
  endpoint `meter-data/unified-metrics`) pochodzą z działających integracji
  społeczności; dokumentacja: https://api.pstryk.pl/integrations/swagger/
- Integracja tylko **zaleca** tryb. Faktyczne sterowanie robi blueprint/automatyzacja,
  więc zanim zostawisz system bez nadzoru, sprawdź, czy akcje dla falownika robią dokładnie
  to, czego oczekujesz.
