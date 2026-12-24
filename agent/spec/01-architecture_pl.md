# 01 Architektura

Uzupełnij każdy <<placeholder>>. Worker czyta ten plik tylko wtedy, gdy krok go wymienia.

## Stos (zamrożony)
- Język/środowisko uruchomieniowe i wersja: <<...>>
- Narzędzie build/test i wersja: <<...>>
- Dozwolone biblioteki (lista zamknięta; zależności dodaje nadzorca, worker nigdy): <<...>>

## Warstwy
- Czysta logika (model/silnik/dane): bez importów platformy/UI/IO; deterministyczna; losowość i czas wyłącznie przez wstrzykiwane interfejsy.
- Magazyn/adaptery: cienkie, testowane na plikach tymczasowych/atrapach.
- UI: cienkie; jeden ekran/okno dialogowe na krok; bez logiki biznesowej.
- Zabronione importy dla każdej warstwy są egzekwowane regułami `forbidden` w AGENT/flow.json (`flow sizes`).

## Układ katalogów
- <<src/..., tests/... - dosłowne drzewo pierwszych poziomów>>

## Pliki wzorcowe (worker je kopiuje; napisz je najpierw)
- <<ścieżka pierwszej klasy + test + loader, które późniejsze kroki wymieniają pod Read>>

## Dane
- Balans/teksty/stałe żyją w plikach danych (<<format, ścieżka>>), generowanych i walidowanych skryptem ze źródła prawdy.

## Strategia testów
- Piramida: czysta logika (dużo, szybka) -> adaptery na plikach tymczasowych -> logika UI/view-modele -> e2e/harness scenariuszy -> urządzenie/emulator (opcjonalnie).
- Każdy błąd dostaje test regresji, który najpierw się nie powodzi. Systemy z losowością dostają deterministycznego bota/harness scenariuszy.

## Konwencje
- Nazewnictwo, obsługa błędów, logowanie, formatowanie: <<...>>
