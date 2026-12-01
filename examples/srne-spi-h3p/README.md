# SRNE SPI-8K/10K/12K-H3P – przykład dla Pstryk Energy Manager

Dotyczy trójfazowych falowników wyspowych SRNE SPI-H3P, także w zestawach all-in-one
(4nrgy, Anenji, Tewaycell, BetterESS – 51,2 V LiFePO4, 12 kW).

> **Uwaga:** konfiguracja opiera się na tabeli rejestrów SRNE (protokół Modbus V2.08) i
> projektach społeczności. Nie była sprawdzona na Twoim egzemplarzu. Różne wersje
> oprogramowania falownika mogą mieć inne rejestry – najpierw porównaj odczyty
> z wyświetlaczem, a ustawienia (select/number) zmieniaj ręcznie i obserwuj falownik.

## 1. Sprzęt i podłączenie

- ESP32 (np. ESP32 DevKit) + moduł TTL↔RS485 z automatycznym kierunkiem (np. XY-017,
  HW-519) – ok. 50 zł.
- Gniazdo RJ45 falownika (opisane jako *RS485* albo *WIFI*): **pin 7 = A, pin 8 = B,
  pin 2 = GND**. Pin 1 to 5 V – nie zasilaj z niego ESP.
- Jeśli w tym gnieździe jest moduł Wi-Fi falownika, trzeba go wyjąć (albo użyć innego
  portu RS485, jeśli falownik ma dwa).
- Ustawienia portu: 9600 8N1, adres 1.

## 2. ESPHome

1. Skopiuj `secrets.yaml.example` jako `secrets.yaml` i uzupełnij.
2. Wgraj `srne-spi-h3p.yaml` na ESP32 (ESPHome Builder w HA albo `esphome run`).
3. Urządzenie pojawi się w HA jako **SRNE** z encjami `sensor.srne_…`, `select.srne_…`,
   `number.srne_…`.

| Encja | Rejestr | Do czego |
|---|---|---|
| `sensor.srne_battery_soc` | 0x0100 | SoC magazynu |
| `sensor.srne_battery_power` | 0x0101 × 0x0102 | moc magazynu (> 0 ładowanie) |
| `sensor.srne_pv_power` | 0x0109 + 0x0111 | moc paneli (2 MPPT) |
| `sensor.srne_load_power` | 0x021B + 0x0232 + 0x0233 | zużycie domu (3 fazy) |
| `sensor.srne_grid_voltage_l1…l3` | 0x0213, 0x022A, 0x022B | napięcie sieci na wejściu |
| `sensor.srne_grid_current_l1…l3` | 0x0214, 0x0238, 0x0239 | prąd pobierany z sieci przez falownik |
| `sensor.srne_load_energy_total`, `sensor.srne_pv_energy_total` | 0xF03A, 0xF038 | liczniki energii |
| `select.srne_output_priority` | 0xE204 | SOL / UTI / SBU |
| `select.srne_charge_priority` | 0xE20F | PV / sieć / hybryda / tylko PV |
| `number.srne_ac_charge_current` | 0xE205 | maks. prąd ładowania z sieci (A) |
| `number.srne_sbu_switch_to_grid_soc` | 0xE01F | w SBU przejście na sieć przy SoC ≤ |

## 3. Ustawienia integracji Pstryk (Konfiguruj)

| Kategoria | Opcja | Wartość |
|---|---|---|
| Magazyn | Czujnik SoC | `sensor.srne_battery_soc` |
| Magazyn | Pojemność | 32 (lub 28) kWh |
| Magazyn | Moc ładowania z sieci | np. 6 kW (ok. 115 A) – zgodnie z możliwością przyłącza |
| Magazyn | Minimalny czas między zmianami trybu | **30 min** |
| Panele PV | Czujnik produkcji PV | `sensor.srne_pv_power` |
| Panele PV | Mogę oddawać nadwyżkę | **wyłączone** (falownik wyspowy) |
| Panele PV | Czujnik zużycia domu | `sensor.srne_load_power` |
| Przyłącze | Pomiar faz | `sensor.srne_grid_current_l1`, `_l2`, `_l3` – albo prądy z licznika SDM630, jeśli część obwodów nie idzie przez falownik |
| Przyłącze | Zabezpieczenie | np. 20 A |
| Przyłącze | Czujnik mocy magazynu | `sensor.srne_battery_power` |
| Przyłącze | Napięcie magazynu | 51,2 V |
| Przyłącze | Minimalna zmiana limitu / odstęp | 250 W / 5 min (domyślne) |
| Oszczędności | Energia domu | `sensor.srne_load_energy_total` |
| Oszczędności | Energia z sieci | licznik importu z SDM630 |
| Awaria sieci | Napięcie faz | `sensor.srne_grid_voltage_l1`, `_l2`, `_l3` |

## 4. Automatyzacja

Plik `automation-magazyn.yaml` – automatyzacja z blueprintu *Pstryk – sterowanie
magazynem energii*:

| Tryb | Priorytet wyjścia | Priorytet ładowania | Prąd ładowania z sieci |
|---|---|---|---|
| `charge` (tanio) | Sieć (UTI) | Hybryda (PV + sieć) | bezpieczny prąd z integracji |
| `battery` (drogo) | SBU | Tylko PV | – |
| `hold` (pośrednio, albo tanio, ale panele wystarczają) | Słońce (SOL): dom z paneli, brakująca część z sieci | Tylko PV | – |
| `auto` | SBU | Tylko PV | – |
| `outage` | falownik przełącza się sam | – | – |

W trybie SOL falownik SRNE zasila dom z paneli, a brakującą część bierze z sieci – magazyn
jest używany dopiero przy braku sieci. Sprawdź to zachowanie na swoim egzemplarzu (opis
trybów różni się między wersjami instrukcji).

## 5. Zabezpieczenia w samym falowniku

Integracja pilnuje minimum 25%, ale jeśli Home Assistant przestanie działać, falownik
zostaje w ostatnim trybie. Dlatego ustaw też w falowniku:
- **przejście na sieć w SBU przy SoC ≤ 25%** (`number.srne_sbu_switch_to_grid_soc`
  albo menu falownika) i powrót na baterię np. przy 35%,
- komunikację z BMS (menu falownika), żeby SoC pochodził z baterii, a nie z napięcia,
- próg wyłączenia przy rozładowaniu na awarię (np. 10%) – w menu falownika.
