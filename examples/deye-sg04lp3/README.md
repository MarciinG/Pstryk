# Deye SUN-xxK-SG04LP3 / SG05LP3 – przykład dla Pstryk Energy Manager

Trójfazowy falownik hybrydowy Deye na baterie 48 V (LiFePO4 51,2 V), sterowany lokalnie
przez integrację **Solarman** ([davidrapan/ha-solarman](https://github.com/davidrapan/ha-solarman)).

> **Uwaga:** nazwy encji pochodzą z profilu `deye_p3.yaml` integracji ha-solarman.
> Przykład nie był sprawdzony na prawdziwym falowniku – najpierw przetestuj skrypt ręcznie
> i obserwuj falownik.

## 1. Sprzęt

- **Falownik:** Deye SUN-8/10/12K-SG04LP3-EU lub SG05LP3.
- **Magazyn:** 51,2 V LiFePO4 z komunikacją **CAN** do falownika (np. Deye SE-G5.1 Pro,
  Pylontech US5000, szafy rack 16 kWh) – SoC pochodzi wtedy z BMS.
- **Licznik na przyłączu:** Eastron SDM630 (Modbus) podłączony do portu licznika Deye
  (sprawdź na liście zgodnych liczników w instrukcji). Falownik sam go odczytuje i na jego
  podstawie blokuje oddawanie do sieci; HA dostaje dane licznika przez integrację falownika.
- **Komunikacja z HA:** rejestrator Solarman (najlepiej Ethernet, np. LSE-3) w sieci
  lokalnej, port 8899.

## 2. Integracja Solarman

1. Katalog społeczności → *Solarman* (davidrapan/ha-solarman) → Pobierz → restart HA.
2. Dodaj integrację, podaj IP rejestratora, profil **deye_p3.yaml**,
   **nazwa urządzenia: `deye`** (od niej zależą nazwy encji w przykładach).

## 3. Jednorazowe ustawienia falownika

Ustaw raz (z HA albo z wyświetlacza):

| Encja / menu | Wartość | Po co |
|---|---|---|
| `select.deye_work_mode` | **Zero Export To CT** | brak oddawania do sieci, licznik na przyłączu |
| `switch.deye_export_surplus` | wyłączony | nie oddawać nadwyżki |
| `select.deye_energy_pattern` | Load First | panele najpierw zasilają dom |
| `select.deye_time_of_use` | **Week** (wszystkie dni) | programy czasowe aktywne codziennie |
| `time.deye_program_1_time` … `_6_time` | 00:00, 04:00, 08:00, 12:00, 16:00, 20:00 | 6 programów pokrywa dobę; godziny się nie zmieniają |
| `number.deye_program_N_power` | maks. moc falownika (np. 12000 W) | bez ograniczania mocy z baterii |
| `switch.deye_battery_grid_charging` | **włączony** | ogólna zgoda na ładowanie z sieci (o tym, kiedy, decydują programy) |
| `number.deye_battery_shutdown_soc` | np. 10% | próg wyłączenia przy awarii sieci |

## 4. Skrypt i automatyzacja

1. **Skrypt** `script-deye-tou.yaml` – Ustawienia → Skrypty → Nowy → ⋮ → *Edytuj w YAML*,
   wklej, zapisz z identyfikatorem `deye_ustaw_programy_time_of_use`. Ustawia wszystkie
   6 programów, zapisując tylko wartości, które się zmieniły.
2. **Automatyzacja** `automation-magazyn.yaml` – Ustawienia → Automatyzacje → Nowa → ⋮ →
   *Edytuj w YAML*, wklej, zapisz.

| Tryb integracji | Ładowanie w programach | SoC w programach | Efekt |
|---|---|---|---|
| `charge` (tanio) | Grid | 100% | ładowanie z sieci i paneli do 100% |
| `battery` (drogo) | Disabled | 25% | dom z paneli i magazynu, rozładowanie do 25% |
| `hold` (pośrednio, albo tanio, ale panele wystarczają) | Disabled | 100% | dom z paneli (Load First), brakująca część z sieci; magazyn się nie rozładowuje, panele go ładują |
| `auto` | Disabled | 25% | zwykła autokonsumpcja |
| `outage` | – | – | Deye sam przełącza wyjście awaryjne |

Prąd ładowania z sieci (`number.deye_battery_grid_charging_current`) ustawia automatycznie
blueprint – na bezpieczną wartość liczoną przez integrację z obciążenia faz.

SoC 25% w trybie `battery` to minimum z integracji. Jeśli zmienisz minimum w integracji,
zmień też tę wartość w automatyzacji.

## 5. Ustawienia integracji Pstryk (Konfiguruj)

| Kategoria | Opcja | Wartość |
|---|---|---|
| Magazyn | Czujnik SoC | `sensor.deye_battery` |
| Magazyn | Pojemność | np. 30 kWh |
| Magazyn | Moc ładowania z sieci | np. 6 kW |
| Magazyn | Minimalny czas między zmianami trybu | 15–30 min (mniej zapisów do pamięci falownika) |
| Panele PV | Czujnik produkcji PV | `sensor.deye_pv_power` |
| Panele PV | Mogę oddawać nadwyżkę | **wyłączone** |
| Panele PV | Czujnik zużycia domu | `sensor.deye_load_power` |
| Przyłącze | Pomiar faz | `sensor.deye_grid_l1_power`, `_l2_power`, `_l3_power` (z licznika SDM630) |
| Przyłącze | Zabezpieczenie | np. 20 A |
| Przyłącze | Czujnik mocy magazynu | `sensor.deye_battery_power` |
| Przyłącze | Napięcie magazynu | 51,2 V |
| Oszczędności | Energia domu | `sensor.deye_total_load_consumption` |
| Oszczędności | Energia z sieci | `sensor.deye_total_energy_import` |
| Awaria sieci | Napięcie faz | `sensor.deye_grid_l1_voltage`, `_l2_voltage`, `_l3_voltage` |

## 6. Dlaczego programy Time of Use

Deye nie ma prostego przełącznika „ładuj teraz / rozładowuj teraz”. Programy czasowe
decydują, czy w danym czasie wolno ładować z sieci i do jakiego SoC wolno rozładować
magazyn. Ustawienie wszystkich 6 programów tak samo daje tryb obowiązujący przez całą
dobę – a integracja zmienia go, gdy zmieniają się ceny. Ustawienie SoC programu powyżej
bieżącego SoC (100%) blokuje rozładowanie, ale nie ładowanie z paneli.
