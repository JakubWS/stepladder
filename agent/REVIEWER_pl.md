# REVIEWER - lista kontrolna do WŁASNEGO przeglądu ukończonego kroku przez nadzorcę

Automatyczny przegląd drugim modelem (`flow review`) to dodatkowa para oczu. NIE jest dowodem: dawał fałszywe LGTM na
testach-wabikach i fałszywe uwagi do poprawnej składni. Diff czytasz sam. Rób to tanio: kilka poleceń, a nie całe pliki.

1. `git diff --stat HEAD` - tylko pliki z listy Files kroku? Nowe pliki spoza listy są podejrzane.
2. `python AGENT/tools/flow.py gates <ID>` - musi wypisać `GATES: PASS`. Przeczytaj wypisane linie `RISK:`.
3. Testy: czy asercje sprawdzają dokładne wartości ze specyfikacji? Czy test powtarza wzór z implementacji po obu stronach?
   Zweryfikuj niezależnie 2-3 liczby (skrypt względem źródła prawdy). Porównaj z `git diff HEAD -- tests/`, że żaden test nie został osłabiony.
4. Kod: przeszukaj grepem ryzykowne wzorce stosu (połykane błędy, losowość bez ziarna, `!!`/unwrap, zaszyte stałe, teksty w złym języku, zabronione importy między warstwami).
5. Zgodność ze specyfikacją: kluczowe wzory/teksty względem wzorca. Każde odstępstwo -> `AGENT/DEVIATIONS.md` (funkcja | powód | konsekwencja).
6. Kroki UI: jeden zrzut ekranu lub zrzut drzewa UI wykonany PO ostatniej zmianie; jeśli nie widzisz obrazów, użyj drzewa dostępności/UI i oznacz jakość wizualną jako "unverified" dla człowieka.
7. Kroki `Kind: fix` (generowane z nieudanego scenariusza GUI): tani sposób na zaliczenie scenariusza klikania to obsłużenie go specjalnym przypadkiem. Szukaj dosłownej oczekiwanej wartości scenariusza zaszytej w kodzie, warunku zależnego od środowiska testowego, testu sprawdzającego nową stałą zamiast zachowania albo zmienionego id/tekstu kontrolki. Test regresji musi przechodzić przez tę samą logikę, której używa obsługa UI.
8. Zdecyduj i zapisz: ACCEPT (commit) / FIX (sam zmieniasz 1-10 linii, napisz o tym w LOG) / REDO (napisz mniejszy krok, nowa sesja).

Uwagom z przeglądu modelu ufa się tylko wtedy, gdy wskazują prawdziwe `file:line`; zweryfikuj każdą uwagę przed zleceniem poprawki, fałszywe odrzuć z uzasadnieniem w LOG.
