<img src="custom_components/pstryk_ems/brand/logo.png" alt="Pstryk" height="64">

# Pstryk Energy Manager dla Home Assistanta

Nieoficjalna integracja społecznościowa, niepowiązana z firmą Pstryk. Logo Pstryk
służy tylko do oznaczenia usługi, z którą integracja współpracuje.

Integracja pobiera dynamiczne ceny energii z API Pstryk (albo, bez umowy z Pstrykiem,
liczy je z Rynkowej Ceny Energii PSE) i na ich podstawie wyznacza, co ma robić domowy
magazyn energii:

| Tryb (`sensor.pstryk_battery_mode`) | Kiedy | Co robi dom |
|---|---|---|
| `charge` | prąd **tani** i opłaca się go zmagazynować | dom zasilany z sieci **+ ładowanie magazynu z sieci** |
| `battery` | prąd **drogi** | dom zasilany **z magazynu** |
| `hold` | cena pośrednia albo magazyn poniżej minimum | dom z sieci, magazyn czeka na drogie godziny |
| `auto` | cena pośrednia (jeśli wybierzesz strategię „auto”) | normalna praca falownika (autokonsumpcja) |

Do tego dochodzi blueprint automatyzacji, który przy każdej zmianie trybu wykonuje akcje
dla Twojego falownika.

## Instalacja

**Katalog społeczności (Home Assistant 2026.11+, zalecane):** Ustawienia → Katalog
społeczności → *Dodaj z linku* → wklej `https://github.com/MarciinG/Pstryk`, typ
*Integracja*. Następnie *Pobierz* → restart Home Assistanta. Nowe wersje pojawią się
jako aktualizacje.

**Ręcznie:** pobierz ZIP z wydania na GitHubie, skopiuj `custom_components/pstryk_ems`
do `config/custom_components/` i zrestartuj HA.

**Blueprint:** Ustawienia → Automatyzacje i sceny → Blueprinty → *Importuj blueprint* →
wklej `https://github.com/MarciinG/Pstryk/blob/main/blueprints/automation/pstryk_ems/battery_control.yaml`.

Logo integracji wyświetla się w Home Assistancie od wersji 2026.3.

## Konfiguracja

1. W aplikacji Pstryk wygeneruj klucz API (Konto → Urządzenia i integracje → API).
   Klucz jest dostępny dla klientów Pstryka z aktywną umową. Bez umowy API odrzuca zapytania.
2. HA → Ustawienia → Urządzenia i usługi → Dodaj integrację → **Pstryk Energy Manager**
   → wklej klucz. **Bez klucza** (pole puste) integracja liczy ceny z RCE PSE:
   `(RCE + marża sprzedawcy + dystrybucja w danej strefie) × VAT` – działa przed podpisaniem
   umowy i z dowolnym sprzedawcą z ceną dynamiczną.
3. Kliknij **Konfiguruj** przy integracji. Ustawienia są w menu kategorii: *Ceny i progi*,
   *Taryfa, rozliczenie i depozyt*, *Magazyn energii*, *Panele PV i nadwyżka*,
   *Prognozy zużycia i produkcji*, *Przyłącze i licznik*, *Oszczędności*,
   *Awaria sieci i rezerwa*. Każdą kategorię zapisujesz osobno.

Najważniejsze opcje:

| Opcja | Znaczenie |
|---|---|
| Sposób wyznaczania taniej/drogiej energii | **Planer energetyczny** (domyślny od 0.3.0, opis niżej), **flagi Pstryka** (godziny oznaczone przez Pstryka jako tanie/drogie), **stałe progi** w zł/kWh albo **względnie** (X% najtańszych i najdroższych godzin z dziś+jutro) |
| Czujnik SoC | encja z % naładowania magazynu, np. `sensor.battery_soc`. **Bez niego (lub gdy jest niedostępny) magazyn nigdy nie zasila domu** |
| Minimalny SoC (domyślnie 25%) | przy SoC ≤ tej wartości magazyn **nie zasila domu**, nawet przy najdroższej cenie |
| Histereza SoC (domyślnie 5%) | po zejściu do minimum rozładowanie wraca dopiero od min + histereza (np. 30%), żeby falownik nie przełączał się co chwilę przy 25↔26% |
| Docelowy SoC | do ilu % ładować z sieci |
| Pojemność, moc ładowania | jeśli podasz, integracja wybierze tylko tyle **najtańszych** godzin, ile potrzeba do naładowania (zamiast ładować w każdej taniej godzinie) |
| Średni pobór domu | jeśli podasz, przy małym zapasie energii magazyn zostanie zużyty w **najdroższych** godzinach drogiego okresu |
| Sprawność cyklu, minimalny zysk | ładowanie z sieci tylko gdy `cena teraz ≤ średnia cena najbliższego drogiego okresu × sprawność − minimalny zysk` – nie ma sensu ładować za 0,90 zł, żeby oszczędzić 1,00 zł |
| Godziny pośrednie | `smart` (zalecane), `hold` albo `auto`; szczegóły w sekcji niżej |
| Czujnik produkcji PV | bieżąca moc paneli (W lub kW). Gdy panele produkują, magazyn **nie ładuje się z sieci**, tylko z PV |
| Moc PV „produkują” (domyślnie 0,3 kW) | próg produkcji; panele przestają „produkować” dopiero poniżej połowy progu, żeby przy chmurach tryb nie skakał |
| Prognoza PV dziś / jutro | sensory kWh, np. z Forecast.Solar albo Solcast; patrz sekcja *Panele PV* |
| Część prognozy PV do magazynu (domyślnie 50%) | ile z prognozowanej produkcji realnie trafi do magazynu, bo resztę zużyje dom |
| Mogę oddawać nadwyżkę PV do sieci | **wyłącz**, jeśli instalacja nie oddaje energii do sieci (blokada eksportu); patrz niżej |
| Koszt zużycia magazynu (domyślnie 0,15 zł/kWh) | zużycie baterii na każdą kWh przepuszczoną przez magazyn; wliczane do opłacalności ładowania z sieci i rozładowania w godzinach pośrednich |
| Pomiar faz, zabezpieczenie, zapas | prąd/moc L1–L3 z licznika na przyłączu i zabezpieczenie przedlicznikowe – do wyliczenia bezpiecznej mocy ładowania |
| Nadwyżka PV: włącz od / wyłącz poniżej SoC | kiedy sygnalizować nadwyżkę energii z paneli (domyślnie 95% / 90%) |
| Liczniki energii domu i sieci | do liczenia oszczędności |
| Napięcie faz sieci | do wykrywania awarii sieci |
| Encja ostrzeżenia, rezerwa przy ostrzeżeniu | np. ostrzeżenie burzowe – wtedy magazyn trzyma wyższą rezerwę |
| Minimalny czas między zmianami trybu | ochrona falownika: mniej zapisów ustawień i przełączeń przekaźnika (dla falowników wyspowych zalecane 30 min; zmiany wymuszone bezpieczeństwem są natychmiastowe) |
| Minimalna zmiana / odstęp limitu ładowania | prąd ładowania wysyłany do falownika tylko przy zmianie ≥ 250 W; wzrost najwyżej co 5 min, spadek od razu |

### Panele PV

1. **Gdy panele wystarczają, nie ładujemy z sieci – nawet przy tanim prądzie.** Jeśli
   produkcja paneli przekracza zużycie domu o ustawiony zapas (domyślnie 0,5 kW), w tanich
   godzinach tryb to `hold`: dom i magazyn zasilają panele, a sieć tylko uzupełnia chwilowe
   braki. Gdy paneli jest za mało (pochmurno, rano, wieczór), tani prąd z sieci doładowuje
   magazyn. Wymaga czujnika zużycia domu – bez niego wystarczy, że panele produkują
   (próg 0,3 kW).
2. **Prognoza PV zmniejsza ładowanie nocne.** Jeśli przed wieczornym szczytem panele mają
   dostarczyć do magazynu np. 4 kWh, integracja w nocy dokupi z sieci tylko brakującą resztę.
   W słoneczny dzień nie kupi nic.
   - Prognozę bierze pod uwagę tylko dla drogich okresów od 12:00, bo poranny szczyt
     (7–9) jest przed słońcem i na niego magazyn ładuje się w nocy z sieci.
   - Prognoza „dziś” to *pozostała* produkcja do końca dnia, np. Forecast.Solar
     `sensor.energy_production_today_remaining`, Solcast
     `sensor.solcast_pv_forecast_forecast_remaining_today`. Prognoza „jutro” to
     `sensor.energy_production_tomorrow` / `sensor.solcast_pv_forecast_forecast_tomorrow`.
   - Wymaga podania pojemności magazynu, mocy ładowania i czujnika SoC.
3. **Ujemna cena:** wtedy magazyn ładuje się z sieci także przy produkcji PV, bo za
   pobór się zarabia.

4. **Bez oddawania do sieci** (opcja wyłączona): nadwyżka z paneli, która nie zmieści się
   w magazynie, przepada. Dlatego gdy prognoza na dziś przekracza wolne miejsce w magazynie,
   integracja w godzinach pośrednich zasila dom z magazynu (powód: „Robię miejsce w
   magazynie…”), aż zrobi się miejsce na produkcję. Działa tylko poza tanimi godzinami
   ładowania i nigdy przed porannym szczytem. Prognozowany nadmiar widać w atrybucie
   `pv_overflow_kwh`.

### Którą prognozę PV wybrać

| Integracja | Instalacja | Dokładność | Uwagi |
|---|---|---|---|
| **Solcast** (`BJReplay/ha-solcast-solar`, HACS) | konto hobbystyczne na solcast.com, dodanie dachu | zwykle najlepsza | darmowe konto: 10 zapytań dziennie, do 2 dachów |
| **Forecast.Solar** (wbudowana w HA) | podajesz moc, nachylenie, azymut | słabsza | najprostszy start, bez konta |
| **Open-Meteo Solar Forecast** (HACS) | jak Forecast.Solar | często porównywalna z Solcast | darmowa, bez limitów konta |

Zalecenie: zacznij od Solcast. Jeśli nie chcesz zakładać konta, weź Forecast.Solar.
W obu przypadkach skoryguj po kilku tygodniach opcję „część prognozy PV do magazynu”,
porównując prognozę z rzeczywistą produkcją.

W atrybutach `sensor.pstryk_battery_mode` widać `pv_power_kw`, `pv_producing` i
`pv_to_battery_kwh` (ile energii z PV integracja zakłada w planie).

### Godziny z ceną pośrednią

| Strategia | Co robi | Dla kogo |
|---|---|---|
| **smart** (domyślna) | Magazyn zasila dom w godzinach pośrednich **tylko nadwyżką** energii, czyli tym, co zostanie po pokryciu najbliższych drogich godzin. Robi to tylko wtedy, gdy cena jest wyższa niż koszt ponownego naładowania: `cena ≥ cena doładowania / sprawność + minimalny zysk`. Nadwyżkę oddaje najpierw w najdroższych godzinach. | Większość instalacji. Wymaga podania pojemności, średniego poboru i czujnika SoC; bez nich działa jak `hold`. |
| **hold** | W godzinach pośrednich magazyn zawsze czeka, a dom bierze prąd z sieci. | Bez PV albo z małym magazynem, gdy liczy się tylko arbitraż tanio/drogo. |
| **auto** | W godzinach pośrednich falownik pracuje normalnie i magazyn może się rozładować przed drogim wieczorem. | Duży magazyn i dużo PV, gdy rzadko brakuje energii. |

Przykład dla magazynu 10 kWh, poboru domu 1 kW i SoC 60%: o 15:00 (0,75 zł) magazyn czeka,
bo 3,3 kWh zapasu jest potrzebne na wieczór 17–20 (1,10–1,60 zł). Przy SoC 100% oddaje
nadwyżkę już po południu. O 10:00 (0,70 zł) używa magazynu nawet przy 60%, bo o 12:00
i tak doładuje go z sieci za 0,45 zł.

> **Uwaga przy PV:** w trybie `hold` niektóre falowniki blokują też ładowanie z paneli.
> Ustaw akcje w blueprincie tak, żeby blokowały tylko **rozładowanie** (np. min SoC
> rozładowania = 100%), a nie ładowanie z PV.

### Planer energetyczny (zalecany)

Zamiast pytać „czy jest tanio?”, planer liczy **energię**:

1. Dla każdej godziny dziś i jutro prognozuje zużycie domu (profil z historii, osobno dni
   robocze i wolne, z poprawką na mróz dla pompy ciepła) i produkcję PV (godzinowa prognoza
   z panelu Energia – np. dwie płaszczyzny dachu – z miesięczną korektą na zacienienie).
2. Godziny, w których dom pobiera z sieci, rozpatruje **od najdroższej** i dla każdej szuka
   najtańszego źródła: energia już w magazynie, nadwyżka PV wcześniej, zakup z sieci wcześniej.
3. Zakup z sieci jest planowany tylko wtedy, gdy
   `cena w godzinie deficytu − cena zakupu / sprawność − koszt zużycia > minimalny zysk`,
   i tylko **tyle kWh, ile zabraknie** – z zachowaniem pojemności i mocy ładowania.
4. `sensor.pstryk_target_soc` mówi, do ilu % ładować w bieżącej godzinie (do użycia w akcjach
   blueprintu), `sensor.pstryk_plan_gain` – szacowany zysk, a atrybut `hours` – plan godzinowy
   (ceny, zużycie, PV, ładowanie, rozładowanie, SoC).

Wymaga czujnika SoC i pojemności magazynu; bez nich działa planer progowy (względny).
Bez historii zużycia przyjmuje *średni pobór domu* (albo 0,5 kW), bez prognozy PV – zero
produkcji (ostrożnie: kupi z sieci więcej).

### Depozyt prosumencki – kiedy NIE ładować z sieci

Jeśli wartość energii oddanej w ostatnich 12 miesiącach pokrywa rachunki (z zapasem,
domyślnie 10%), „oszczędzanie” na zakupie tylko powiększa nadwyżkę depozytu, której Pstryk
nie wypłaca. Ładowanie magazynu tanim prądem daje wtedy wyłącznie straty sprawności i zużycie
ogniw, więc planer energetyczny go nie robi:

| Rozliczenie | Depozyt pokrywa rachunki → |
|---|---|
| **Pstryk** (depozyt na cały rachunek) | bez ładowania z sieci; magazyn pracuje tylko na energii z paneli (autokonsumpcja, rezerwa na awarię) |
| **Net-billing** (depozyt tylko na energię) | liczy się już tylko różnica stawek dystrybucji – przy G12w ładowanie w nocy/weekend nadal może się opłacać, przy G11 nie |
| **Bez rozliczenia** | nie dotyczy |

Ocena jest automatyczna z danych licznika Pstryka (min. 6 miesięcy), można ją też wymusić
(*Tak* / *Nie*). Stan: `binary_sensor.pstryk_deposit_covers_bills`, `sensor.pstryk_deposit_balance`.

### Taryfa dystrybucyjna G12 / G12w

Jeśli API Pstryka podaje płaską dystrybucję, a masz G12/G12w, integracja dolicza różnicę
stawek strefowych (netto × VAT). G12w (Energa-Operator): tańsza strefa 13–15 i 22–6 w dni
robocze oraz całe soboty, niedziele i święta (z Wielkanocą, Bożym Ciałem i Wigilią).
Domyślne stawki: Energa-Operator 2026 – 0,4017 / 0,0851 zł/kWh netto (G11: 0,3485).
`binary_sensor.pstryk_distribution_offpeak` – czy trwa tańsza strefa.

### Jak to liczy (planer progowy)

1. Bierze ceny na dziś i jutro (jutrzejsze pojawiają się zwykle ok. 13–14).
2. Klasyfikuje każdą godzinę jako tanią, drogą albo pośrednią.
3. **Rozładowanie:** w najbliższym drogim okresie wybiera godziny dla magazynu
   (wszystkie albo najdroższe, gdy energii nie starczy na cały okres).
4. **Ładowanie:** spośród tanich godzin *przed* najbliższym drogim okresem wybiera te
   najtańsze i opłacalne.
5. Plan jest przeliczany co kwadrans i przy każdej zmianie SoC. API jest odpytywane
   oszczędnie (start, po 13:00 do skutku o ceny na jutro, co ~6 h), więc limity Pstryka
   nie są problemem.

## Instalacja wyspowa z magazynem – zalecany układ

Dla falownika wyspowego (off-grid) z wejściem z sieci, magazynem LiFePO4 i panelami:

- **Jeden licznik trójfazowy (np. Eastron SDM630) na przyłączu**, za licznikiem zakładu
  energetycznego. Mierzy cały pobór z sieci (prąd, moc i napięcie każdej fazy, energię).
  Falownik wyspowy nie potrzebuje go do pracy, więc Home Assistant może być jedynym
  urządzeniem odpytującym licznik po RS485 (np. przez bramkę RS485↔Ethernet i integrację
  Modbus). Drugi licznik po stronie falownika zwykle nie jest potrzebny, bo falownik
  sam podaje moc zużycia domu, paneli i magazynu.
- **Z licznika na przyłączu** podłącz w integracji: prądy L1–L3 (*Przyłącze i licznik*),
  napięcia L1–L3 (*Awaria sieci*) i energię pobraną z sieci (*Oszczędności*).
- **Z falownika:** SoC, moc magazynu, moc paneli, moc i energię zużycia domu.

### Ochrona przyłącza

Ładowanie magazynu z sieci razem z obciążeniem domu nie może przekroczyć zabezpieczenia
przedlicznikowego (np. 3×20 A przy mocy przyłączeniowej 12,5 kW). Integracja co chwilę
liczy zapas w najbardziej obciążonej fazie i podaje go w czujniku
`sensor.pstryk_grid_charge_limit` (W, a w atrybucie `charge_current_a` także jako prąd
ładowania magazynu). Blueprint sterowania magazynem może automatycznie ustawiać tę wartość
w falowniku – wskaż w nim encję maks. prądu/mocy ładowania z sieci.

### Nadwyżka PV do konkretnego odbiornika

Bez oddawania do sieci falownik przy pełnym magazynie **ogranicza produkcję paneli** –
tej energii nie widać w pomiarach i po prostu przepada. Integracja rozpoznaje nadwyżkę
po wysokim SoC przy produkcji PV (lub ujemnej cenie): `binary_sensor.pstryk_pv_surplus`.

Blueprint **Pstryk – nadwyżka PV do odbiornika** włącza wtedy wybrany odbiornik:
- **grzałka w buforze CWU / bojler** – przez przekaźnik lub stycznik (np. Shelly Pro);
  z czujnikiem temperatury wyłączy się po osiągnięciu zadanej temperatury;
- **ładowarka auta** – włączanie ładowania i dobór prądu do nadwyżki (encja prądu
  ładowania z integracji ładowarki);
- **kilka odbiorników** – kilka automatyzacji z różnym minimalnym SoC, np. CWU od 95%,
  auto od 97%. Ten z niższym progiem ma pierwszeństwo.

Gdy odbiornik zacznie pobierać więcej, niż dają panele, magazyn zacznie się rozładowywać,
SoC spadnie poniżej progu i odbiornik się wyłączy (z histerezą i minimalnym czasem pracy).

### Rezerwa awaryjna

Minimalny SoC (domyślnie 25%) to energia, której integracja **nie zużywa na oszczędzanie**
przy drogich godzinach. Dzięki temu jest dostępna, gdy zabraknie prądu w sieci. **Podczas
awarii falownik rozładowuje magazyn do własnego, sprzętowego progu** (np. 10%) – integracja
tego nie ogranicza. Gdy aktywne jest ostrzeżenie (np. burzowe), rezerwa rośnie do wartości
z ustawień (domyślnie 50%), żeby przed możliwą awarią było więcej energii.

**Rezerwa zimowa** (listopad–marzec) podnosi minimum, gdy panele nie odbudują zapasu.
Akcja `pstryk_ems.set_reserve` ustawia rezerwę na określony czas (np. z blueprintu
ostrzeżeń IMGW) – z `charge: true` magazyn doładuje się z sieci do rezerwy niezależnie od
cen i depozytu (bezpieczeństwo ważniejsze niż ekonomia); `pstryk_ems.clear_reserve` ją usuwa. `sensor.pstryk_reserve_soc` pokazuje
obowiązującą rezerwę.

Gdy napięcie zniknie we wszystkich fazach, tryb magazynu zmienia się na `outage`
(*Awaria sieci*), a blueprint może wykonać dodatkowe akcje, np. wyłączyć duże odbiorniki.

### Oszczędności

`(energia zużyta przez dom − energia pobrana z sieci) × cena w danej godzinie`, dziennie,
miesięcznie, rocznie i łącznie. Uwzględnia panele i magazyn; ładowanie z sieci obniża
oszczędności w chwili ładowania i podnosi je, gdy magazyn zasila dom w drogich godzinach.

## Encje

### Magazyn energii

| Encja | Opis |
|---|---|
| `sensor.pstryk_battery_mode` | tryb: `charge` / `battery` / `hold` / `auto`; atrybuty: `reason` (dlaczego), `planned_mode` (co wylicza plan), `manual_override`, `schedule` (plan na kolejne godziny), progi, dane PV |
| `select.pstryk_mode_override` | **tryb ręczny**: `plan` (automatycznie) albo wymuszenie `charge` / `battery` / `hold` / `auto`. Ochrona minimalnego SoC działa także w trybie ręcznym |
| `switch.pstryk_automatic_control` | włącza/wyłącza wykonywanie trybu przez blueprint (wskaż go w blueprincie) |
| `sensor.pstryk_next_charge`, `sensor.pstryk_next_discharge` | kiedy najbliższe ładowanie z sieci / zasilanie z magazynu |
| `binary_sensor.pstryk_charge_from_grid`, `binary_sensor.pstryk_use_battery` | wygodne „przełączniki” do własnych automatyzacji |
| `sensor.pstryk_grid_charge_limit` | bezpieczna moc ładowania z sieci (W); atrybuty `charge_current_a`, `headroom_per_phase_w` |
| `binary_sensor.pstryk_pv_surplus`, `sensor.pstryk_pv_surplus_power` | nadwyżka energii z paneli i jej szacowana moc |
| `binary_sensor.pstryk_grid_outage` | awaria sieci (brak napięcia we wszystkich fazach) |
| `binary_sensor.pstryk_storm_reserve` | aktywna podwyższona rezerwa (ostrzeżenie) |
| `sensor.pstryk_savings_today`, `_month`, `_year`, `_total`, `sensor.pstryk_own_energy_today` | oszczędności dzięki panelom i magazynowi; energia z własnych źródeł dziś |
| `sensor.pstryk_target_soc` | do ilu % ładować z sieci w bieżącej godzinie (planer energetyczny) |
| `sensor.pstryk_reserve_soc` | obowiązująca rezerwa (minimum, ostrzeżenie, zima, `set_reserve`) |
| `sensor.pstryk_plan_gain` | szacowany zysk z planu (zł); atrybut `hours` – plan godzinowy |
| `sensor.pstryk_deposit_balance`, `binary_sensor.pstryk_deposit_covers_bills` | nadwyżka depozytu z 12 miesięcy i czy pokrywa rachunki |
| `binary_sensor.pstryk_distribution_offpeak` | tańsza strefa dystrybucji (G12/G12w) |
| `sensor.pstryk_load_profile_days` | (diagnostyka, domyślnie wyłączony) profil zużycia z historii |

### Ceny

| Encja | Opis |
|---|---|
| `sensor.pstryk_buy_price` | bieżąca cena zakupu (zł/kWh brutto); atrybuty: `today`, `tomorrow` (ceny godzinowe), składniki ceny (`price_net`, `tge_price`, `distribution`, `service_fee`, `vat`, `excise`), `hour_rank_today` |
| `sensor.pstryk_sell_price` | bieżąca cena sprzedaży (prosument) |
| `sensor.pstryk_next_buy_price` | cena w następnej godzinie |
| `sensor.pstryk_next_price_change` | kiedy zmieni się cena; atrybuty `new_price`, `delta` |
| `sensor.pstryk_today_min_price`, `_max_`, `_avg_` | statystyki dnia |
| `sensor.pstryk_remaining_avg_price` | średnia cena do końca dnia |
| `sensor.pstryk_tomorrow_avg_price`, `_min_`, `_max_` | statystyki jutra (po publikacji ok. 13–14) |
| `sensor.pstryk_cheapest_window_price`, `sensor.pstryk_cheapest_window_start` | najtańsze okno N godzin (opcja, domyślnie 3 h) – do prania, zmywarki, ładowania auta |
| `binary_sensor.pstryk_cheap_now`, `binary_sensor.pstryk_expensive_now` | czy teraz tanio / drogo |
| `binary_sensor.pstryk_tomorrow_available` | czy są już ceny na jutro (wyzwalacz do powiadomień) |

### Licznik i koszty (z rozliczenia Pstryka, odświeżane co godzinę)

| Encja | Opis |
|---|---|
| `sensor.pstryk_consumption_today` | zużycie z sieci dziś (kWh) – **do panelu Energia** jako „Zużycie z sieci” |
| `sensor.pstryk_consumption_yesterday`, `_month` | zużycie wczoraj / w tym miesiącu |
| `sensor.pstryk_cost_today`, `_yesterday`, `_month` | koszt brutto z dystrybucją i podatkami; `cost_month` ma atrybuty `forecast` (prognoza na miesiąc), `daily` |
| `sensor.pstryk_avg_price_paid_month` | średnia faktycznie zapłacona cena w tym miesiącu (zł/kWh) |
| `sensor.pstryk_export_today`, `_month`, `sensor.pstryk_export_value_month` | energia oddana do sieci – domyślnie wyłączone, włącz, jeśli oddajesz |
| `sensor.pstryk_balance_month`, `sensor.pstryk_balance_year` | **bilans finansowy**: koszt zakupu − wartość energii oddanej (bez eksportu = koszt) |
| `sensor.pstryk_consumption_year`, `sensor.pstryk_cost_year` | zużycie i koszt od początku roku; `cost_year` ma atrybut `monthly` (kWh, koszt, średnia cena, bilans dla każdego miesiąca) |
| `sensor.pstryk_avg_price_paid_year` | średnia faktycznie zapłacona cena od początku roku |
| `sensor.pstryk_avg_sell_price_month`, `_year`, `sensor.pstryk_export_year`, `sensor.pstryk_export_value_year`, `sensor.pstryk_energy_balance_month`, `_year` | sprzedaż i bilans energii (pobrane − oddane, kWh) – domyślnie wyłączone |

**Panel Energia:** Ustawienia → Pulpity → Energia → Zużycie z sieci → `sensor.pstryk_consumption_today`,
koszt: „Użyj encji z aktualną ceną” → `sensor.pstryk_buy_price`.

### Diagnostyka

| Encja | Opis |
|---|---|
| `button.pstryk_refresh_prices` | ręczne pobranie cen (gdy pozwala limit API) |
| `sensor.pstryk_last_price_update` | kiedy ostatnio pobrano ceny |
| `sensor.pstryk_api_requests` | zapytania do API w ostatniej godzinie (limit 3) |

Diagnostykę do zgłoszenia błędu pobierzesz w: Urządzenia → Pstryk → ⋮ → *Pobierz diagnostykę*
(klucz API jest ukryty).

### Limit API

Regulamin API Pstryka pozwala na **3 zapytania na godzinę**. Integracja:
- nigdy nie wysyła więcej niż 3 zapytań w ciągu godziny (licznik przetrwa restart);
- zapamiętuje ceny i dane licznika, więc restart HA nie zużywa zapytań;
- ceny mają pierwszeństwo – dane licznika pobiera tylko, gdy zostaje zapas na ceny;
- ceny na jutro sprawdza od 13:00 co 30 minut, aż się pojawią;
- dane roczne (miesięczne) pobiera raz na 12 godzin – pierwszy raz około godziny po instalacji.

## Wybór falownika pod tę integrację

Integracja działa z każdym falownikiem, którym da się sterować z Home Assistanta
**lokalnie** (Modbus / lokalne API, bez chmury producenta). Falownik musi pozwalać na:

1. **Ładowanie magazynu z sieci na żądanie** (force charge / grid charge) z ustawianą mocą.
2. **Blokadę rozładowania bez blokady ładowania z PV** (np. min SoC rozładowania = 100%).
3. **Minimalny SoC rozładowania** ustawiany z HA (25%).
4. **Blokadę eksportu** (zero export / limit eksportu 0 W), jeśli nie oddajesz energii do sieci.

Najczęściej używane hybrydy z dobrym wsparciem w HA (sprawdź aktualny stan integracji
przed zakupem):
- **Deye / Sunsynk:** integracja Solarman (lokalnie); programy czasowe, ładowanie z sieci, zero export.
- **GoodWe:** integracja wbudowana w HA; tryby eco charge/discharge, limit eksportu.
- **Huawei SUN2000 + LUNA:** integracja Huawei Solar (Modbus); usługi wymuszonego ładowania/rozładowania.
- **FoxESS, Solax, Sofar:** integracje Modbus z HACS.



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
        data: { value: 25 }    # to samo minimum co w integracji
    hold_actions:            # dom z PV/sieci, magazyn się NIE rozładowuje, ale ładuje z PV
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

## Gotowe przykłady dla falowników

| Falownik | Katalog |
|---|---|
| SRNE SPI-8K/10K/12K-H3P (także all-in-one 4nrgy, Anenji, Tewaycell, BetterESS) | [`examples/srne-spi-h3p`](examples/srne-spi-h3p) – konfiguracja ESPHome (RS485), automatyzacja, ustawienia integracji |
| Deye SUN-8/10/12K-SG04LP3 / SG05LP3 (hybrydowy, 48 V) | [`examples/deye-sg04lp3`](examples/deye-sg04lp3) – integracja Solarman, skrypt programów Time of Use, automatyzacja, ustawienia integracji |

## Blueprinty

| Blueprint | Co robi |
|---|---|
| **Pstryk – sterowanie magazynem energii** | akcje falownika dla trybów `charge` / `battery` / `hold` / `auto` / `outage`; opcjonalnie ustawia bezpieczny prąd/moc ładowania z sieci |
| **Pstryk – nadwyżka PV do odbiornika** | grzałka CWU, bojler, ładowarka auta przy nadwyżce z paneli lub ujemnej cenie |
| **Pstryk – powiadomienia** | ceny na jutro, ujemne ceny, niski poziom magazynu, awaria sieci i jej koniec, błąd integracji |
| **Pstryk – ciepła woda (CWU) z nadwyżki i tanich godzin** | zasobnik CWU wyżej przy nadwyżce PV / tanim prądzie, niżej w drogich godzinach |
| **Pstryk – pompa ciepła (SG-Ready / termostaty) według cen** | +1°C tanio, −1°C drogo; opcjonalnie wejścia SG-Ready |
| **Pstryk – rezerwa magazynu przy ostrzeżeniach** | ostrzeżenia IMGW / Meteoalarm → rezerwa 80–100% na czas ostrzeżenia |
| **Pstryk – pralka / zmywarka w najtańszym oknie** | po zgłoszeniu gotowości start w najtańszym oknie przed terminem |
| **Pstryk – wieczorne podsumowanie planu** | codziennie: kiedy ładować z sieci, ile kWh, szacowany zysk |

### Akcje

| Akcja | Co robi |
|---|---|
| `pstryk_ems.get_plan` | zwraca tryb, docelowy SoC i plan godzinowy (odpowiedź do `response_variable`) |
| `pstryk_ems.set_reserve` | rezerwa SoC na czas (`duration`) lub do chwili (`until`); `charge: true` – doładuj z sieci do rezerwy |
| `pstryk_ems.clear_reserve` | usuwa rezerwę ustawioną akcją |
| `pstryk_ems.cheapest_window` | najtańsze okno o długości `hours`, opcjonalnie między `start_after` a `end_before`; zwraca `start`, `end`, `average_price`, `delay_seconds` |

Import: Ustawienia → Automatyzacje i sceny → Blueprinty → *Importuj blueprint* → link do
pliku w katalogu `blueprints/automation/pstryk_ems/` na GitHubie.

## Gotowe karty

W katalogu [`dashboards/`](dashboards/):
- `ceny-i-plan.yaml` – wykres cen na 48 h z zaznaczonymi godzinami ładowania i zasilania z magazynu
  (wymaga karty *apexcharts-card* z katalogu społeczności);
- `panel-magazynu.yaml` – tryb, przyczyna, sterowanie ręczne, ceny, zużycie i koszty (wbudowane karty).

Panel → Edytuj → Dodaj kartę → *Ręcznie* → wklej zawartość pliku.

## Czego integracja świadomie nie robi

- Publikacji cen przez MQTT dla EVCC/Loxone i 7-dniowej prognozy cen – to zakres
  [pstryk-ai](https://github.com/piotr-siedlak/pstryk-ai).
- Sprzedaży energii z magazynu do sieci (arbitraż eksportowy).

## Testy

```bash
pip install pytest-homeassistant-custom-component
pytest
```

## Uwagi

- Przy cenach z API Pstryka i taryfie G12/G12w integracja zakłada, że pole `dist_price`
  to stawka **netto**. Jeśli API już różnicuje dystrybucję w ciągu doby, ceny nie są
  korygowane (wybierz wtedy „Z API”).
- Nazwy pól API (`price_gross`, `price_prosumer_gross`, `is_cheap`, `is_expensive`,
  endpoint `meter-data/unified-metrics`) pochodzą z działających integracji
  społeczności; dokumentacja: https://api.pstryk.pl/integrations/swagger/
- **Zabezpieczenie sprzętowe:** ustaw minimalny SoC rozładowania (25%) także w samym
  falowniku. Integracja pilnuje progu, ale jeśli HA przestanie działać, falownik zostaje
  w ostatnim trybie i tylko jego własne ustawienie ochroni magazyn.
- Integracja tylko **zaleca** tryb. Faktyczne sterowanie robi blueprint/automatyzacja,
  więc zanim zostawisz system bez nadzoru, sprawdź, czy akcje dla falownika robią dokładnie
  to, czego oczekujesz.
