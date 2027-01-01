# ARCHITECT GUIDE - jak zaplanować projekt, aby mały lokalny koder go ukończył, a model chmurowy był rzadko potrzebny

Przeczytaj to RAZ, zanim napiszesz jakąkolwiek specyfikację lub krok. Jest krótkie celowo. Mechanika każdego pola jest w `AGENT/PLANNER.md`
(kroki) i `AGENT/SUPERVISOR.md` (fazy); nie czytaj `STEPLADDER.md` (100 KB), chyba że odeśle Cię tam sekcja poniżej.

## 0. Użycie jednym promptem

Użytkownik daje Ci JEDEN prompt i plik wymagań (szablon: `REQUIREMENTS_TEMPLATE.md` w repozytorium szablonu). Wykonujesz całą fazę planowania
bez drugiej rozmowy:

1. `python <template>/install.py <project dir> --stack <stack> --project <Name> --preset strata` (stos z wymagań).
2. Przeczytaj wymagania. Zapisz założenia w `AGENT/spec/00-assumptions.md` (wszystko, czego użytkownik nie powiedział, jest założeniem, które TY ustalasz i zapisujesz).
   Zadaj użytkownikowi JEDNĄ rundę pytań tylko o to, co blokuje pracę (platforma, źródło prawdy, nieokreślony ekran). Jeśli wymagania są kompletne, nie pytaj o nic.
3. Faza "architecture" z SUPERVISOR.md: szkielet, JEDEN prawdziwy test, `flow check` zielony, `init.ps1` wypełniony (jego blok PROJECT CHECKS) i przechodzący, commit.
4. Napisz `AGENT/STEPS.md` według reguł poniżej, testy specyfikacji, skrypty akceptacyjne, scenariusze GUI (projekty UI).
5. Pętla aż do czystości: `flow lint` -> `flow ready` (baseline + red-checki) -> `flow green-check` dla każdego ryzykownego kroku (sekcja 4) -> `.\init.ps1` -> `INIT: PASS`.
6. ZATRZYMAJ SIĘ i pokaż użytkownikowi podsumowanie planu (`flow report`). Tylko wyraźne "tak" użytkownika prowadzi do `flow plan-approve`. Nigdy nie zatwierdzaj i nigdy nie uruchamiaj `flow start` na własną rękę.

Binaria publikuje `flow final` do `./RELEASE/<name>-<version>/` (nie ma czego planować). Każda interwencja jest odnotowywana przez `flow issue` (zob. SUPERVISOR.md).

## 1. Worker, dla którego planujesz (liczby, nie przymiotniki)

| Fact | Value | Consequence for you |
|---|---|---|
| Okno kontekstu | 32 768 tokenów | jeden krok musi się zmieścić razem ze swoimi plikami, testami i wyjściem narzędzi |
| Stały prompt (reguły, start, podpowiedzi, krok) | ~3.4K tokenów | utrzymuj RULES/HINTS krótkie; `flow doctor` wypisuje budżet na krok |
| Zachowywana historia | `worker.hist_tokens` = 23 000 | 400-liniowy plik źródłowy kosztuje ~6K tokenów przy każdym odczycie: dwa takie to jedna trzecia okna |
| Wyjście | do 12 288 tokenów, skracane przez silnik do tego, co się mieści | długi `write_file` dużego pliku może zostać ucięty: edytuj przez `replace_in_file` |
| Tury / czas na próbę | 90 tur, 90 min; 3 próby, potem model chmurowy | krok potrzebujący 40+ tur jest za duży |
| Model | jeden lokalny koder MoE (~3B aktywnych parametrów) | silny w kopiowaniu nazwanego wzorca i w dokładnych specyfikacjach; słaby w wymyślaniu nazw API, prowadzeniu bilansu nawiasów w wielu edycjach, async/wątkach, regułach escapowania, regexach, "sprytnych" refaktoryzacjach |

`flow lint` ostrzega, gdy istniejące pliki czytane lub edytowane przez krok przekraczają ~9 000 tokenów (`limits.max_step_read_tokens`).

## 2. Wymiarowanie kroków (cele; `flow lint` egzekwuje twarde limity)

- **Files**: 1 plik produkcyjny + jego plik testowy. Do 3, gdy MODYFIKUJESZ istniejący kod; 5 to twardy limit i zapach.
- **Plik, który edytujesz**: <= 200 linii (lint). Większy: najpierw krok `refactor`, który go dzieli. Nigdy nie umieszczaj 400-liniowego pliku jednocześnie w `Read` i `Files` tego samego kroku.
- **Tests**: 4-6 ponumerowanych przypadków (lint: 3-8), każdy z dokładną oczekiwaną wartością, którą TY obliczyłeś, i co najmniej DWIEMA asercjami na test (bramka runnera odmawia mniejszej liczby, a zamrożony test specyfikacji z jedną asercją blokuje krok na zawsze: `flow lint` teraz to wychwytuje).
- **Jedno zachowanie na krok.** Jeśli Goal wymaga "i", to są dwa kroki. Krok, który zmienia sygnaturę czegoś i aktualizuje jej wywołujących, to dwa kroki (zmiana, potem wywołujący).
- **Istniejące testy**: krok, który musi zmodyfikować wcześniej napisane testy, mówi `Allow-test-change: yes` i jest mały; nigdy nie mieszaj tego z nowym zachowaniem.
- **Czas**: mediana kroku to ~2-3 minuty czasu workera. Krok zaplanowany na więcej niż ~5 minut jest za duży (największy w terenie, 587 s, miał 5 plików i 9 przypadków).
- **Kolejność**: najpierw czysta logika (testowalna bez UI i I/O), potem I/O, potem połączenia, potem UI. Każdy krok zostawia cały zestaw zielony.

### Trudna klasa: dziel ją dalej, daj szkielet
Async/wątki, podpinanie zdarzeń UI, escapowanie/cytowanie, regexy, parsery zewnętrznych formatów, API procesów/systemu, wszystko z dziwactwem platformy.
W terenie jeden taki krok (zakładka uruchamiania UI z zadaniem w tle) zużył wszystkie 90 tur na brakujący nawias i pętlę nieudanych `replace_in_file`.
Dla każdego: (a) <= 2 pliki; (b) nazwij plik wzorcowy do skopiowania w `Read`; (c) 5-10 podchwytliwych linii napisz SAM w specyfikacji architektury lub pliku wzorcowym i niech krok je wywołuje; (d) wpisz do Tests dokładne wejścia powodujące awarię (`o'brien`, `a\b`, nazwa ze spacją, pusty napis, kod wyjścia powyżej int.MaxValue).

## 3. Testy specyfikacji: tu plany naprawdę zawodziły

Połowa blokad w terenie wynikała z PLANU, nie z modelu. Zamrożone testy specyfikacji to kod, który TY napisałeś, zwykle bez kompilatora, a worker nie może ich edytować.

- Co najmniej 2 asercje na test; bez assert-true; bez skip (lint sprawdza).
- Nigdy nie ufaj pamięci o bibliotece: `TimeSpan.Minutes` to składnik (0 dla 12 h), `Path.GetFileName`, formatowanie zależne od kultury, normalizacja nowych linii, `Assert.IsType` na interfejsie. Zbadaj platformę jednorazowym skryptem, zanim zamrozisz oczekiwaną wartość.
- Oczekiwana wartość jest obliczana ze źródła prawdy, nigdy kopiowana z tego, co zrobiłby kod.
- Test, który nie może się nie powieść, jest bezwartościowy: `flow red-check Sxx` musi pokazać, że SIĘ NIE POWODZI na drzewie przed krokiem.
- Dla każdego ryzykownego kroku napisz rozwiązanie wzorcowe i uruchom `flow green-check Sxx --solution DIR`: dowodzi, że zamrożone testy MOGĄ zostać spełnione (to jedyna ochrona przed niemożliwą specyfikacją).

## 4. Co zużywa limit modelu chmurowego i co z tym zrobić

Model chmurowy (agentowe CLI; w dostarczanych presetach Claude) jest używany do: 4. próby kroku (edytuje pliki i dużo czyta), doradcy blokerów (`advisor.rounds`, do 3 na bloker) oraz każdego przeglądu, który skonfigurujesz. Wszystko jest limitowane na model na dzień; gdy mocne modele się wyczerpią, zablokowany krok po prostu czeka.
Dowody z terenu (jedna noc, 41 kroków): z 6 blokad 3 to niemożliwa specyfikacja (gęstość asercji), 1 to przegląd modelem, który nie widział wywołujących, 1 to pętla workera na błędzie składni, 1 to limit. Koder zaliczył większość kroków w próbach 1-3. Zatem lekarstwo leży głównie w PLANIE:

1. Spraw, by próba 1 się udała: dokładne wartości, wzorzec do skopiowania, małe pliki, `Read` ograniczone do tego, co potrzebne.
2. Usuń blokery mechaniczne przed startem: `flow lint`, `flow ready`, `flow green-check`, `.\init.ps1`.
3. Umieść wiedzę, której worker nie ma, w `AGENT/HINTS.md` (po jednej linii: "xUnit tests run from bin/: read repo files through RepoPaths", "escape a quote as \\'").
4. Oznacz trudną klasę (sekcja 2) i zmniejsz ją.
5. Mierz, nie zgaduj: po 10+ ukończonych krokach spójrz na `flow stats` i `flow issues`. Jeśli odsetek zaliczeń w pierwszej próbie jest poniżej ~60% lub więcej niż ~15% kroków potrzebuje modelu chmurowego, najpierw zmniejsz kroki. Dopiero gdy kroki są już małe, a nadal zawodzi, rozważ mocniejszy model lokalny lub większy kontekst (decyduje VRAM; `worker.hist_tokens` podąża za rzeczywistym oknem silnika).
6. Dźwignie konfiguracji (decyduje nadzorca/użytkownik, Ty możesz proponować): `advisor.rounds` (3 -> 1), kolejność `escalation.models` (tańszy model najpierw do porad), `reviewer.when: risk`, `autopilot.attempt_plan`, `escalation.attempts` (edytujące eskalacje, zanim bloker zatrzyma przebieg; każda to pełna sesja agenta chmurowego).

## 5. Zamiana wymagań w plan

- Ponumeruj wymagania R1...; każdemu daj pozycję Definition-of-done `Dn` ze sprawdzalnym maszynowo stwierdzeniem. Zachowanie widoczne dla użytkownika to `(ui)` i wymaga scenariusza GUI; gust pozostaje `(human)`.
- Opis interfejsu od użytkownika staje się: listą ekranów/kontrolek ze stałymi AutomationIds w specyfikacji architektury, jednym scenariuszem na ścieżkę użytkownika oraz tekstami (wszystkie języki) w jednym pliku zasobów generowanym lub pisanym przez Ciebie, nigdy wpisywanym przez workera.
- Dane ze źródła prawdy (tabele, stałe, formaty): generuj pliki skryptem i waliduj je; worker nigdy nie wpisuje stałych.
- Wybory zależności (lista bibliotek, wersje) umieść w specyfikacji i w plikach build, których właścicielem jesteś TY; worker nie może dodawać pakietów (`*.csproj`, `package.json` są chronione).
- Testy wymagające działającej usługi (baza danych, udział, licencja) muszą się pomijać lub mieć obejście, gdy jej brak, albo nazywać zmienną wskazującą na nią: maszyna workera nie jest Twoją. Kontrolę usługi umieść w `init.ps1`.

## 6. Samokontrola, zanim przestaniesz (odpowiedz na każdy punkt dowodem z narzędzia)

1. `flow lint` PASS, brak ostrzeżenia, którego nie potrafisz uzasadnić (przeczytaj te o "reads ~N tokens" i "Goal should be ONE sentence").
2. Każdy krok: Files <= 3 (lub uzasadnione), jedno zachowanie, 4-6 przypadków z dokładnymi wartościami, >= 2 asercje na test specyfikacji.
3. Kroki trudnej klasy mają <= 2 pliki, wzorzec do skopiowania i wypisane paskudne wejścia.
4. `flow ready` PASS (baseline zielony na TEJ maszynie, red-checki), `flow green-check` wykonane dla ryzykownych kroków.
5. `init.ps1` ma wypełniony PROJECT CHECKS i mówi `INIT: PASS` na workerze; jest zacommitowany (czyste drzewo).
6. HINTS.md ma fakty o platformie, których się nauczyłeś; RULES.md + START.md + HINTS.md pozostają krótkie.
7. Podsumowanie planu wymienia, co jest NIEZWERYFIKOWANE (brak kompilatora po Twojej stronie, gust UI, sklep/licencja). Potem ZATRZYMAJ SIĘ i czekaj na zatwierdzenie użytkownika.
