# 00 Założenia i definicja ukończenia

Uzupełnij każdy <<placeholder>>. Po jednej rundzie blokujących pytań do użytkownika ZAKŁADAJ resztę i zapisz założenie tutaj.

## Produkt
- Co jest budowane: <<jeden akapit>>
- Dla kogo / użycie: <<użytkownicy, scenariusz>>
- Platforma / urządzenie docelowe: <<system, środowisko uruchomieniowe, urządzenie>>
- Język interfejsu / ustawienia regionalne: <<np. pl-PL>>

## Źródło prawdy
- <<oryginalny kod / specyfikacja / API / standard - ścieżka lub URL; albo "none: the supervisor writes the spec and reference data">>
- Reguła: worker nigdy nie wymyśla stałych, wzorów ani tekstów. Pochodzą stąd lub z AGENT/spec/*.

## Ograniczenia
- <<ograniczenia prawne/sklepu/licencji/bezpieczeństwa/wydajności/offline/rozmiaru>>

## Poza zakresem
- <<co jest wyraźnie NIE budowane>>

## Definicja ukończenia (poziom produktu)
Każda pozycja ma ID (D1, D2, ...). Każda pozycja poza oznaczonymi `(human)` musi być pokryta przez co najmniej jeden krok (`Covers: D1` w
tym kroku); pozycje `(ui)` przez scenariusz GUI (`"covers": ["D4"]` w AGENT/scenarios/*.json); w przeciwnym razie `flow lint` kończy się błędem, a `flow final` wypisuje macierz. Pisz pozycje tak, aby maszyna mogła o nich rozstrzygnąć.
- D1: <<sprawdzalne maszynowo: np. `flow check` PASS ze wszystkimi testami; artefakt builda istnieje; CLI wypisuje X dla wejścia Y>>
- D2: <<sprawdzalne maszynowo: przechodzi scenariusz e2e / akceptacyjny (podaj skrypt Accept lub polecenie e2e)>>
- D3 (human): <<sprawdzane przez człowieka: akceptacja wizualna/UX przez użytkownika przy kamieniu milowym X>>
- D4 (ui): <<tylko GUI desktopowe: zachowanie widoczne dla użytkownika udowodnione scenariuszem klikania w AGENT/scenarios/, np. "kliknięcie Start sprawia, że etykieta statusu pokazuje Running"; usuń, jeśli projekt nie ma GUI desktopowego>>

## Przyjęte założenia (użytkownik może zawetować)
- <<założenie 1>>
