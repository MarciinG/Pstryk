# Historia zmian

Nowe wydanie tworzy się automatycznie po zmianie wersji w
`custom_components/pstryk_ems/manifest.json`. Opis wydania pochodzi z sekcji poniżej.

## [0.3.0]

### Nowości
- **Planer energetyczny** (nowy domyślny sposób planowania): liczy, ile kWh dom pobierze w każdej godzinie (zużycie − PV), i bierze energię z najtańszego źródła – zapasu w magazynie, nadwyżki PV albo zakupu w najtańszych godzinach wcześniej. Ładuje z sieci tylko tyle, ile zabraknie, i tylko gdy różnica cen pokrywa straty sprawności i zużycie ogniw. Nowe czujniki: docelowy SoC ładowania, szacowany zysk z planem godzinowym, obowiązująca rezerwa
- **Depozyt prosumencki:** gdy depozyt z ostatnich 12 miesięcy pokrywa rachunki, ładowanie z sieci nie daje żadnej oszczędności, tylko zużywa magazyn – planer go nie robi (Pstryk: tylko autokonsumpcja PV; net-billing: liczy się już tylko różnica stawek dystrybucji). Ocena automatyczna z danych licznika albo ręczna
- **Taryfy G12 / G12w** z polskimi świętami (także ruchomymi i Wigilią): korekta cen o stawki strefowe, gdy API podaje płaską dystrybucję; czujnik tańszej strefy
- **Ceny bez Pstryka:** konfiguracja bez klucza liczy ceny z RCE PSE (marża, dystrybucja, VAT z ustawień); przy awarii API Pstryka ceny z PSE służą jako zapasowe
- **Prognoza zużycia** z historii (dni robocze / wolne) z poprawką na temperaturę dla pompy ciepła (współczynnik ręczny albo wyznaczany z historii)
- **Godzinowa prognoza PV** z integracji prognoz z panelu Energia (np. dwie płaszczyzny dachu) z miesięczną korektą na zacienienie
- **Rezerwa zimowa** (XI–III) i akcje `set_reserve` / `clear_reserve`; z `charge: true` magazyn doładowuje się z sieci do rezerwy (np. przed burzą) niezależnie od cen
- Akcje `get_plan` i `cheapest_window` (z odpowiedzią)
- Blueprinty: CWU z nadwyżki i tanich godzin, pompa ciepła (SG-Ready / termostaty), rezerwa przy ostrzeżeniach, pralka/zmywarka w najtańszym oknie, wieczorne podsumowanie planu

### Uwaga przy aktualizacji
- Istniejące wpisy zachowują dotychczasowy sposób planowania. Aby włączyć planer energetyczny: *Konfiguruj → Ceny i progi → Planer energetyczny* oraz uzupełnij pojemność magazynu i czujnik SoC.
- Domyślne rozliczenie to *Pstryk* z automatyczną oceną depozytu; dla net-billingu zmień je w *Taryfa, rozliczenie i depozyt*.

## [0.2.2]

### Zmiany
- Tani prąd nie oznacza już automatycznie ładowania z sieci: jeśli produkcja paneli przekracza zużycie domu o ustawiony zapas (domyślnie 0,5 kW), dom i magazyn zasilają panele (tryb `hold`). Gdy paneli jest za mało, tani prąd z sieci doładowuje magazyn. Wymaga czujnika zużycia domu; bez niego działa jak wcześniej (sama produkcja PV)
- Nowa opcja *Nadwyżka PV, przy której nie ładować z sieci* (kategoria *Panele PV*), atrybut `pv_sufficient`
- Przykład SRNE: w trybie `hold` priorytet wyjścia **SOL** (dom najpierw z paneli) zamiast UTI

## [0.2.1]

### Nowości
- Przykład dla Deye SG04LP3 / SG05LP3: sterowanie przez programy Time of Use (integracja Solarman), skrypt zapisujący tylko zmienione ustawienia, gotowa automatyzacja i tabela ustawień

## [0.2.0]

### Nowości
- Ochrona falownika: minimalny czas między zmianami trybu (zmiany wymuszone bezpieczeństwem – awaria sieci, tryb ręczny, rozładowany lub pełny magazyn – są natychmiastowe)
- Ograniczenie zmian prądu ładowania wysyłanych do falownika: minimalny krok i odstęp dla wzrostu, spadek natychmiast
- Atrybut `mode_since` w trybie magazynu
- Przykład dla SRNE SPI-H3P (all-in-one 4nrgy / Anenji / Tewaycell / BetterESS): konfiguracja ESPHome po RS485, gotowa automatyzacja, ustawienia integracji

## [0.1.0]

### Nowości
- Ochrona przyłącza: bezpieczna moc ładowania z sieci liczona z pomiaru faz (np. SDM630) i zabezpieczenia przedlicznikowego; blueprint może ustawiać ją w falowniku
- Nadwyżka PV: czujnik nadwyżki i jej mocy oraz nowy blueprint włączający grzałkę CWU, bojler lub ładowarkę auta (z doborem prądu)
- Koszt zużycia magazynu wliczany do opłacalności ładowania z sieci
- Wykrywanie awarii sieci (tryb `outage`) i podwyższona rezerwa przy ostrzeżeniu (np. burzowym)
- Oszczędności dzięki panelom i magazynowi: dziś / miesiąc / rok / łącznie
- Blueprint powiadomień: ceny na jutro, ujemne ceny, niski SoC, awaria sieci, błąd integracji
- Ustawienia podzielone na kategorie (menu)

### Uwaga przy aktualizacji
- Nowe ustawienia mają wartości domyślne – uzupełnij je w *Konfiguruj*, gdy będziesz mieć licznik i falownik.

## [0.0.3]

### Nowości
- Bilans finansowy miesięczny i roczny (koszt zakupu − wartość energii oddanej)
- Zużycie, koszt i średnia zapłacona cena od początku roku, z rozbiciem na miesiące (atrybut `monthly`)
- Średnia cena sprzedaży, energia oddana i bilans energii (kWh) – miesięcznie i rocznie, domyślnie wyłączone
- Dane roczne pobierane raz na 12 h, z zachowaniem limitu 3 zapytań/h

## [0.0.2]

### Nowości
- Zużycie, koszty i średnia zapłacona cena z licznika Pstryk (dziś / wczoraj / miesiąc, prognoza kosztu, panel Energia)
- Ceny na jutro (średnia, min, max), średnia do końca dnia, najtańsze okno N godzin, następna zmiana ceny, składniki ceny
- Tryb ręczny magazynu (z ochroną minimalnego SoC), przełącznik automatyki, przycisk odświeżania cen
- Twardy limit 3 zapytań/h do API, zapamiętywanie danych między restartami
- Diagnostyka (bez klucza API), gotowe karty pulpitu w katalogu `dashboards/`
- Automatyczne tworzenie wydań na GitHubie

## [0.0.1]

Pierwsze wydanie.
- Dynamiczne ceny zakupu i sprzedaży energii z API Pstryk (dziś i jutro)
- Tryb pracy magazynu: `charge`, `battery`, `hold`, `auto`
- Progi taniej/drogiej energii: flagi Pstryka, stałe progi albo X% najtańszych/najdroższych godzin
- Minimalny SoC (domyślnie 25%) z histerezą; bez odczytu SoC magazyn nie jest rozładowywany
- Strategia `smart` dla cen pośrednich
- Panele PV: brak ładowania z sieci podczas produkcji, prognoza PV zmniejsza ładowanie nocne
- Tryb bez oddawania energii do sieci, ujemne ceny
- Blueprint automatyzacji, logo Pstryk jako ikona integracji
