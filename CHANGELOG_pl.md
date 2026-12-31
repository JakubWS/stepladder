# Changelog

Wersje są w `tools/flowlib/__init__.py`. `python install.py <project> --update-tools` odświeża narzędzia istniejącego projektu;
instrukcje (`AGENT/*.md`) są zachowywane, chyba że podasz `--force` (najpierw zrób kopię własnych zmian). `flow doctor` ostrzega, gdy instrukcje są starsze niż narzędzia.

## Niewydane

- `supervisor.py` w głównym folderze projektu (kopiuje go `install.py`, także z `--update-tools`): deterministyczny strażnik, `python supervisor.py MINUTY`. Wznawia martwy lub zawieszony autopilot, dla zablokowanego kroku uruchamia `flow advise Sxx --hard`, a jeśli to nie pomoże, stosuje blok PLAN od doradcy (`amend` + `plan-approve`) i idzie dalej. Uruchomienie go oznacza zgodę na takie zmiany planu.
- `supervisor.py` naprawia też zatwierdzony plan, który nie przechodzi lint: prosi CLI doradcy o bloki PLAN, stosuje wszystkie albo żaden (cały plan musi przejść lint), nie pozwala, by test stracił przypadki lub asercje, zatwierdza i startuje. Nieaktualny stop, którego żaden model nie naprawi, jest po prostu wznawiany.
- `supervisor.py` działa autonomicznie: zatwierdza czekające plany (`--no-auto-approve` wyłącza), uruchamia `flow final`, a każdą sytuację, której nie rozwiązuje żadna reguła, oddaje edytującemu CLI (sesja ratunkowa, sprawdzana maszynowo, `--max-rescues` na 24 h).
- Doradca: opcjonalny, ścisły blok `PLAN-BEGIN ... PLAN-END` (REPLACE zablokowanego kroku albo SPEC dla jednego z jego zamrożonych testów).

## 1.0.2

- **Presety `strata` i `one-card`: doradcą i eskalacją jest teraz Claude CLI** (`claude`, Sonnet 5.6, effort medium) zamiast Gemini CLI. Doradca działa z `--permission-mode plan`, eskalacja z `--permission-mode acceptEdits` (tylko edycje; dodaj `--allowedTools` w `escalation.cmd` projektu, aby mogła budować i testować). Prompt idzie na stdin. Domyślnie bez łańcucha modeli.
- Komunikaty Claude o limicie planu („You've hit your session limit”, „usage limit reached”) to wyczerpany limit dostawcy, a nie nieudana próba. ZWERYFIKOWANE tylko na przykładowych tekstach.
- Istniejący projekt zachowuje swój `AGENT/flow.json`; przełącz przez `flow preset strata --apply` (albo `one-card`).

## 1.0.1 - pierwsze wydanie publiczne

Stepladder to publiczna forma narzędzia na licencji MIT, które wyewoluowało z prywatnego projektu o nazwie `project_flow_template`. Projekt był rozwijany i sprawdzany w terenie na dwóch prawdziwych budowach (narzędzie PowerShell/.NET i aplikacja .NET 10 WPF) przed tym wydaniem; jego historia, numerowana 2.x, zostaje poniżej bez zmian co do treści, z nazwami projektów zastąpionymi neutralnymi opisami.

- Zmiana nazwy na **Stepladder**; dokument referencyjny `project_flow_template.md` nazywa się teraz `STEPLADDER.md`.
- Dodano `LICENSE` (MIT) i `LICENSE_pl.md` (niewiążące tłumaczenie). Numeracja wersji startuje od 1.0.1 dla publicznego repozytorium.
- Każdy dokument Markdown istnieje po angielsku i po polsku (`*_pl.md`); polskie kopie nie są instalowane do projektów.
- Usunięto prywatne raporty z terenu (próbki `flow-issues.md`) oraz stare narzędzia v1 w PowerShellu.

## Historia sprzed wydania (prywatny projekt `project_flow_template`, wersje 2.x)

## 2.12.0

**`flow advise [Sxx] --hard` (aliasy `--advise-hard`, `--autofix`): cała procedura blokady jednym poleceniem** (z terenu: po zatrzymaniu człowiek musiał ręcznie łączyć advise, run --role escalation, gates, commit i start, a raz uruchomił eskalację dla złego kroku). Polecenie działa na pierwszym planie dla następnego oczekującego kroku (inny `Sxx` jest odrzucany) i kończy się, gdy ten krok jest zacommitowany; potem człowiek robi tylko `flow start`.
- Praca zostawiona w drzewie (ręczna eskalacja, zabita próba) jest oceniana tymi samymi bramkami co próba: PASS -> commit jako krok (w `LOG.md` `autopilot-hard`), FAIL -> odrzucona (kopia w `tmp/flow/discarded-hard-Sxx-*`).
- Potem drabinka biegnie TYLKO dla tego kroku (`--once`): rada od razu, próby wykonawcy, ostatnia rada, eskalacje, bramki, review, commit. W tym przebiegu każdy bezpiecznik jest advisory, `advisor.on_blocked` i `advisor.final_advice` są włączone, `advisor.required` wyłączone (brak doradcy nie zatrzymuje drabinki), a `escalation.attempts` wynosi co najmniej 5. `flow.json` się nie zmienia.
- `flow start --hard` / `flow autopilot --hard` stosują ten sam profil do całego przebiegu. `flow status` / `flow resume` w bloku UNBLOCK pokazują `ALL AT ONCE: flow advise Sxx --hard`. `selftest/test_hard.py` (20).
- **Poprawka: `breakers.advisory` obejmuje teraz wszystkie cztery bezpieczniki.** `escalation_streak` i `avg_attempts` zwracały powód wprost i ignorowały listę, więc projekt, który je wpisał jako advisory (jak projekt z terenu), nadal zatrzymywał się między krokami („2.3 attempts per step ..., limit 2.0”). Oba przechodzą teraz tą samą ścieżką „tylko notatka” co `same_fp_steps` i `time_factor`.
- Pozostałości w drzewie są oceniane dokładnie jak próba: kontrola zatwierdzenia i zależności, najpierw instalacja zamrożonych testów planisty, te same bramki, e2e w punkcie kontrolnym, to samo review, kontrole po commicie. Nieudana ocena zachowuje PEŁNĄ kopię (patch i pliki, także nieśledzone) i odmawia wycofania, gdy kopii nie da się zrobić; żywy ręczny `flow run` zatrzymuje polecenie bez ruszania drzewa. - Po zakończonym kroku `--hard` bezpieczniki są potwierdzane (zwykły `flow start` nie potknie się znów o ten sam trend). „Zacommitowane” jest czytane z gita (`HEAD:AGENT/STEPS.md`), a nie z ptaszka w drzewie roboczym: odrzucony commit (hook) jest zgłaszany jako `HARD FAILED ... NOT committed`. Zmiany w ścieżkach chronionych (`AGENT/`: ręczna edycja flow.json lub STEPS.md, niedokończony commit) nie są ani oceniane, ani odrzucane: komenda zatrzymuje się i je wymienia. Ocena działa jak próba (bez „carried over”), domyślnie jako ręczna eskalacja (więc `reviewer.when: risk` ją recenzuje), z respektowaniem `step_requires` i `AGENT/STOP`. `apply_hard` toleruje sekcje `null` i dodaje szczebel `escalation` do planu, który go nie ma. Notatka dziennika bezpiecznika trendu jest kluczowana krokiem, który ją wywołał, a nie bieżącą średnią.
- `HARD PARTIAL` (commit jest, ale przebieg zatrzymał się potem) i `HARD SPLIT` (krok zastąpiono mniejszymi) są zgłaszane osobno.

## 2.11.0

**Porada przychodzi, gdy koder się poddaje, a eskalacja zaczyna się od świeżej porady** (teren: projekt terenowy .NET WPF - użytkownik chciał "blokada -> porada -> Qwen; kolejna porażka -> porada + eskalacja" bez robienia tego ręcznie).
- `advisor.on_blocked` (domyślnie true): próba workera zakończona BLOKADĄ (koder wywołał `blocked`) od razu pyta doradcę; pozostałe lokalne próby tej fazy są pomijane (wcześniej porada przychodziła dopiero po wszystkich).
- `advisor.final_advice` (domyślnie false): jedna dodatkowa runda porady tuż przed pierwszą edytującą eskalacją; prowadzi ona tę próbę (podpowiedź pokazuje "round N/N"). Nie jest pytana ponownie, gdy diagnoza SPEC_DEFECT/ENV już skierowała krok do eskalacji.
- Przykład (projekt z terenu): `advisor.rounds: 1`, `advisor.final_advice: true`, `escalation.attempts: 3` -> worker (BLOKADA) -> porada -> worker -> porada -> 3 eskalacje -> stop.
- Gdy porada przed eskalacją jest niedostępna (limit, kredyty, CLI nie działa), eskalacja i tak rusza z notatkami (WARN w logu); tylko zwykła runda porady zatrzymuje przebieg w sposób wznawialny. Doradca dostaje informację "lokalny koder się poddał" przy BLOKADZIE oraz to, co jest podejrzewane po SPEC SUSPECT. Nowe klucze w `STEPLADDER.md`, sekcja 23.4.
- **`autopilot.vacuous_red_check`** (domyślnie `"stop"`): w terenie S11 zatrzymał się na red-checku preflight, bo wcześniejszy krok już zapisał to zachowanie, więc zamrożone testy specyfikacji przechodziły przed krokiem. Z `"run"` (dowolna wielkość liter) i co najmniej jednym ukończonym krokiem red-check, który mówi WYŁĄCZNIE "already PASS before implementation" (dopasowanie po dokładnych prefiksach problemów), zapisuje WARN (+ notatkę w dzienniku) i krok mimo to się wykonuje - decydują jego własne testy i wszystkie bramki; po przejściu linia `RISK:` i wpis w dzienniku proszą o `flow digest Sxx`. `flow ready` (a więc `init.ps1`) zgłasza to jako WARN zamiast FAIL. Przed pierwszym ukończonym krokiem pozostaje FAIL (wtedy może to być tylko błąd planisty), a zepsuty lub błędnie padający test zawsze zatrzymuje. `flow red-check` i piaskownica `flow change` pozostają ścisłe. `selftest/test_vacuous_run.py` (6).
- `selftest/test_escalation_ladder.py` +5 (sprawdzone mutacjami); `fake_runner_advice.py` ma `FAKE_BLOCKED=1`.

## 2.10.2

**`flow status` / `flow resume` mówią, jak wyjść z blokady.** W PHASE BLOCKED wypisują blok `UNBLOCK (Sxx):` z prawdziwym identyfikatorem kroku: dlaczego (`triage`, `brief`, sekcja Advisor raportu zatrzymania), jak poprosić o podpowiedź (`advise Sxx --note "..."`, co robić dla danej klasy), jak pozwolić agentowi CLI ją zastosować (`run Sxx --role escalation --note <latest tmp/flow/Sxx-advice-N.md>`, potem `gates` -> `commit` + `start`, albo `discard --yes`), albo po prostu `start` (świeża drabinka). Zatrzymanie na żądanie mówi, by usunąć AGENT/STOP; brudne drzewo odsyła najpierw do `recover` / `discard`; bez agenta CLI (lub skutecznego doradcy) linia zastosowania (podpowiedź) mówi, że jest niedostępna; zatrzymanie niezwiązane z krokiem (lub z ukończonym) mówi tylko, by naprawić przyczynę i zrobić `start`; blok nigdy nie psuje `flow status` (błąd, np. brak git w PATH, zamienia się w jedną linię). `selftest/test_unblock_status.py` (7, sprawdzone mutacjami).

## 2.10.1

**`flow ready` (a więc `init.ps1`) psuł projekt w toku** (teren: projekt terenowy .NET WPF, po 7 ukończonych krokach): red-checkował także UKOŃCZONE kroki, zgłaszał ich testy specyfikacji jako próżne (oczywiście przechodzą: krok jest zaimplementowany), a potem usuwał zatwierdzone pliki testów specyfikacji, bo check kasował wszystko, co "zainstalował". Teraz `flow ready` pomija ukończone kroki, a red-check najpierw robi zrzut ścieżek testów specyfikacji i przywraca je dokładnie (plik, który istniał, odzyskuje swoje bajty, usuwany jest tylko plik utworzony przez check). `selftest/test_red_check_done.py` (2, sprawdzone mutacjami).

## 2.10.0

**Teren: projekt terenowy .NET WPF (.NET 10 WPF na workerze z Windows, koder `qwen4-35b-a3b-compact` na Strata, blokady obsługiwane przez Abacus.AI CLI z Claude Sonnet 5.5 zamiast Gemini).** Co pokazał przebieg i co się zmieniło:
- **Blokada zatrzymała przebieg, choć agent chmurowy mógł ją naprawić.** S01 padł na ogólnorepozytoryjnej bramce rozmiaru (dwa pliki szkieletu powyżej 200 linii, poza krokiem); doradca powiedział `ENV` i autopilot zatrzymał się od razu, edytująca eskalacja nigdy nie ruszyła. Teraz diagnoza `SPEC_DEFECT`/`ENV` pomija pozostałe lokalne próby i przechodzi do edytującej eskalacji; `escalation.attempts` (nowe, domyślnie 1, 1..10, zła wartość liczy się jako 1) określa, ile prób eskalacji kończy drabinkę - także na płaskiej drabince (doradca wyłączony: ostatni wpis `escalation` z planu jest powtarzany). Przebieg zatrzymuje się dopiero, gdy i one zawiodą; powód zatrzymania podaje, ile z nich było eskalacjami. Bez eskalacji w planie zostaje stare zachowanie (zatrzymanie na diagnozie).
- **Szeroki zakres po `ENV`:** ta eskalacja może zmieniać kod poza `Files` kroku (bez limitu liczby plików); ścisła ochrona/chronione ścieżki, Touch-not, testy specyfikacji i skan sekretów nadal obowiązują, a każdy plik testowy poza krokiem (zmieniony lub usunięty) jest porażką bramki. Niezmiennik po commicie akceptuje ten sam zbiór. Plik zadania agenta o tym mówi (`FLOW_WIDE_SCOPE=1`, ustawiane przez autopilota tylko dla tej próby, nigdy nie dziedziczone z powłoki). Po `SPEC_DEFECT` zakres pozostaje ścisły, a podpowiedź mówi agentowi, że zamrożony test jest tylko do odczytu i że ma szybko przerwać, gdy żadna zmiana kodu go nie spełni.
- **Brak automatycznego podziału po diagnozie:** gdy eskalacje po diagnozie `SPEC_DEFECT`/`ENV` zawiodą, krok nie jest dzielony (mniejsze kroki trafiłyby na tę samą blokadę i znów zużyły eskalacje); powód zatrzymania wskazuje diagnozę.
- **Zmiany nazw są oceniane jako usunięcie + dodanie** (`git diff --no-renames` w `gitx.changed_files` i w niezmienniku po commicie): zastage'owane `git mv` testu innego kroku do ścieżki nietestowej nie może już ukryć usunięcia.
- **Zatwierdzenie planu wyglądało na nieaktualne po checkoutcie na Windows:** `plan_hash`, skrót skryptów Accept/testów specyfikacji i skrót scenariuszy GUI normalizują teraz CRLF do LF. Projekt zatwierdzony w 2.9.1 na checkoutcie CRLF może po aktualizacji wymagać jednego `flow plan-approve`.
- **Żądania do Strata trafiały w sufit 32K** (prompt 19-21K + rozumowanie 9-12K): budżet historii workera jest ograniczony do `context - (max_tokens + 1024)`; odpowiedź ucięta na limicie wyjścia (`finish_reason` `length`/`max_tokens`) jest odrzucana - jej wywołania narzędzi nigdy się nie wykonują - historia jest mocniej przycinana przez 2 tury, a koder dostaje polecenie, by wywołać jedno narzędzie i pisać duże pliki po kawałku. `worker.reasoning_effort` (np. `medium`) jest wysyłane do silników zgodnych z OpenAI; silnik odpowiadający na to HTTP 400 jest pytany ponownie bez tego parametru i zapamiętywany (tylko gdy ponowna próba się powiedzie).
- **Abacus.AI CLI** (`abacusai --model CLAUDE_V5_5_SONNET --permission-mode plan|accept-edits --print`, prompt na stdin): "insufficient/out of credits" to wyczerpany limit dostawcy, a nie porażka kodera. `flow doctor` nie ostrzega już "escalation.models is not set", gdy model jest ustalony w `escalation.cmd` (`-m`/`--model`).
- `selftest/test_escalation_ladder.py` (15) i `selftest/test_field_crlf_effort.py` (12); każdy nowy test sprawdzono mutacjami. `mock_llm.py` zwraca `finish_reason`; `fake_agent.py` ma `wide` / `wide_test` / `wide_move`. NIE zmieniono: przegląd modelowy (`review.py`) nie jest informowany o szerokim zakresie (znalezisko MUST w legalnie rozszerzonym pliku mogłoby zablokować poprawkę ENV, gdy działa przegląd); `escalation.attempts` domyślnie wynosi 1 (presety tego nie zmieniają). NIEZWERYFIKOWANE: prawdziwy Abacus CLI w roli eskalacji na workerze, Python 3.12 na Windows.

## 2.9.1

**Przewodnik architekta i start jednym promptem** (pytanie: czy kroki są za duże, czy koder jest za słaby, czy kontekst 32K jest za mały, dlaczego kończy się limit chmury?). Dowodem jest jedyny raport z terenu (`flow-issues.md`): z 6 blokad 3 to niemożliwa zamrożona specyfikacja, 1 przegląd modelowy bez wywołujących, 1 pętla workera na błędzie składni w kroku UI/wątków, 1 limit; koder przechodził większość kroków w próbie 1-3, największy krok (5 plików, 9 przypadków) trwał 587 s. Pierwszą dźwignią jest więc plan, a nie model. NIE zmierzono tutaj: odsetka przejść w pierwszej próbie ani udziału eskalacji w prawdziwym przebiegu (powiedzą to `flow stats` / dziennik na workerze).
- **`agent/ARCHITECT_GUIDE.md`** (kopiowany do każdego projektu jako `AGENT/ARCHITECT_GUIDE.md`): procedura jednego promptu, liczby workera (okno 32K, ~3.4K stałego promptu, 23K historii, 90 tur, MoE z ~3B aktywnych), cele rozmiaru kroków (1 plik produkcyjny + 1 testowy, <= 3 pliki przy modyfikacji, pliki <= 200 linii, 4-6 przypadków, jedno zachowanie na krok, "trudna klasa" dzielona dalej szkieletem), jak zamrożone testy specyfikacji zawodziły w terenie, co kosztuje limit chmury i dźwignie konfiguracji, wymagania -> plan, 7-punktowa autokontrola. SUPERVISOR.md (Planning) i PLANNER.md na niego wskazują.
- **`REQUIREMENTS_TEMPLATE.md`** (katalog główny repozytorium): co wypełnia użytkownik (cel, platforma, numerowane wymagania funkcjonalne z przykładami, interfejs, dane, ograniczenia, poza zakresem, nazwa wydania, akceptacja).
- **`flow lint` ostrzega o koszcie kontekstu:** istniejące pliki, które krok czyta lub edytuje, powyżej `limits.max_step_read_tokens` (domyślnie 9000 tokenów, znaki/3) -> "split the step". Ostrzeżenie, nie błąd.

## 2.9.0

**Raport z terenu `flow-issues.md` (projekt terenowy PowerShell/.NET, jedna noc na workerze: 6 blokad i 2 zatrzymania bezpiecznika, każde zakończone interwencją nadzorcy).** Analiza raportu i co się zmieniło:
- **Jeden dziennik na cały przebieg: `tmp/flow/flow-issues.md`** (nowy `flowlib/journal.py`, `flow issue "text" [--kind --step --cause --fix]`, `flow issues [--path|--export FILE|--tail N]`). Tylko dopisywanie, pisany przez sam flow, ignorowany przez git (nigdy nie brudzi drzewa, rollback go nie rusza): każda nieudana i udana próba (rola, klasa, tury, sekundy, odcisk), każdy STOP z jego automatycznie zbudowanym briefem (AUTOPILOT_STOP.md jest nadpisywany przy każdym zatrzymaniu, dziennik zachowuje wszystkie), wstrzymania modeli, każde zmieniające polecenie nadzorcy z kodem wyjścia (recover, amend, commit, plan-approve, preset --apply, start, stop, final, publish...), porażki init.ps1 i własne notatki nadzorcy (przyczyna / poprawka / wniosek). Poświadczenia w URL-ach są zamazywane. Instrukcja czyni notatkę po każdej interwencji obowiązkiem. Oddaj ten plik razem z projektem; jest podstawą kolejnej wersji szablonu.
- **Blokady 1, 2 i 4 (S30, S31, S33): zamrożony test specyfikacji, który nie może przejść bramki runnera.** Bramka wymaga >= `gates.min_asserts_per_test` (2) asercji na test, braku wabika assert-true i braku pominiętego testu; testy specyfikacji (pisane przez planistę, tylko do odczytu dla workera) miały w niektórych testach jedną asercję, więc worker był blokowany przy poprawnej implementacji. `flow lint` stosuje teraz tę samą regułę do każdego zamrożonego testu specyfikacji (ERROR z liczbami); PLANNER.md o tym mówi.
- **Zatrzymania bezpiecznika 5 i 7 były fałszywymi alarmami po przeszłym, zatwierdzonym kroku** (`same error fingerprint failed attempts in 3 steps`, które w końcu wszystkie przeszły; `S40 took 4.2x the median` dla największego kroku). `breakers.advisory` (domyślnie `same_fp_steps`, `time_factor`): te dwa tylko zapisują NOTE w dzienniku (raz dla każdego odrębnego powodu), a przebieg trwa dalej; `escalation_streak` i `avg_attempts` nadal zatrzymują. `"advisory": []` przywraca stare zachowanie.
- **Blokada 3 (S32): przegląd modelowy zablokował zielony krok pięcioma MUST-ami, które wywołujący już obsługiwali** (widzi jeden plik). Prompt przeglądu mówi teraz, że twierdzenie zależne od kodu, którego mu nie pokazano, to co najwyżej ADVICE. NIE zmieniono: `reviewer.blocking` pozostaje takie, jak ustawi projekt (nadzorca tego przebiegu ustawił false i audytował asynchronicznie własnym `Review-Pending.ps1`; warto wcielić do szablonu, gdy się sprawdzi, zob. todo).
- **Łańcuch modeli Gemini** presetów `strata` i `one-card` wzięty z terenu: `gemini-3.1-pro-preview`, `gemini-3.8-flash`, `gemini-2.5-pro`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite` (stary łańcuch 2.5 wciąż zwracał "quota exhausted until 22:59", a przebieg zatrzymywał się, odpytując modele, których konto już nie miało). NIEZWERYFIKOWANE tutaj: nazwy pochodzą z raportu; sprawdź je przez `gemini` na maszynie i edytuj `escalation.models`.
- Nie zmieniono, odnotowano: worker S38 spalił 90 tur na brakującym nawiasie i pętli nieudanych `replace_in_file` (kandydatem jest mniejszy fallback zapisu całego pliku po N nieudanych zamianach); bramka trybu auto w CLI nadzorcy odmówiła `flow amend --spec` bez wyraźnej zgody użytkownika (oczekiwane, opisane w SUPERVISOR.md).
- **Binaria są ZAWSZE publikowane do `./RELEASE/<name>-<version>/`** (`flow publish [--dry-run]`, `flowlib/publish.py`; `flow final` uruchamia to po przejściu bramki, nigdy po nieudanej; `release.publish_dir/publish_cmd/publish_project/publish_on_final/publish_timeout_sec`). Katalog główny musi być `RELEASE` (wzorzec, który go opuszcza, jest odrzucany), druga publikacja tej samej wersji zastępuje katalog, stos bez polecenia publish jest POMIJANY, nie jest błędem; dotnet publikuje jedyny projekt `WinExe/Exe` poza `tests/` (`dotnet publish <project> -c Release -o <dir>`). `RELEASE/` i `flow-issues.md` są dodawane do `.gitignore` przez `install.py`. NIEZWERYFIKOWANE: prawdziwy `dotnet publish` (brak .NET na maszynie budującej; polecenie sprawdzono tylko z `--dry-run`).
- `selftest/test_journal.py` (32 testy; sprawdzone mutacjami: bezpieczniki advisory, zabezpieczenie "brak publish po nieudanym final"; publish nigdy nie rzuca wyjątku, zachowuje poprzednie wydanie, gdy nowe zawiedzie, odrzuca dowiązany RELEASE). Zestaw liczy 519.

## 2.8.0

**`init.ps1`: jedno polecenie, które weryfikuje wszystko przed zatwierdzeniem planu i przed `flow start`.** Raport z terenu (projekt terenowy PowerShell/.NET na workerze): start padał trzy razy z rzędu z powodów, którym żaden krok nie mógł zapobiec (nieczyste drzewo, 24 śledzone pliki testowe brakujące w kopii, świeżo opublikowane ostrzeżenie NuGet zamienione w błąd przez `TreatWarningsAsErrors`, test wymagający SQL Servera autora), a każdy z nich znajdowano metodą prób i błędów po `start`.
- **`tools/templates/init.ps1`** (PowerShell 5.1/7, tylko ASCII): układ, python, git (repozytorium, tożsamość, remote, commit bazowy), śledzone pliki brakujące w drzewie roboczym, czyste drzewo (WARN podczas planowania, FAIL z `-Start`), `flow doctor --probe`, `flow ready` (lint + bazowy build/testy + red-checki), blok PROJECT CHECKS, który wypełnia architekt, `flow status`. `INIT: PASS|FAIL`, kod wyjścia 1 przy FAIL; `-Start` uruchamia `flow start` po sukcesie; `-SkipProbe` (odrzucane razem z `-Start`). Zapytania git czytają tylko stdout i sprawdzają kody wyjścia; flaga czystości w znaczniku jest brana po `ready` (baza może ruszyć drzewo). Nigdy nie zatwierdza planu, nigdy nie pushuje, nie obsługuje sekretów. Po sukcesie zapisuje `tmp/flow/init-ok.json` (HEAD + flaga czystości).
- **Architekt zawsze go dodaje** (SUPERVISOR.md faza architektury krok 3, faza przeglądu planu; PLANNER.md): `install.py` kopiuje go do katalogu głównego projektu (zachowywany, chyba że `--force`, tworzony także przez `--update-tools`), `flow ready` KOŃCZY SIĘ FAIL bez niego, `flow lint` i `flow doctor` dają WARN (`flow doctor` mówi też, czy przeszedł dla bieżącego commita), `flow plan-approve` ostrzega, gdy nie przeszedł. Przekazanie (`START_SUPERVISOR.md`) wymienia go jako krok 2.
- `flowlib/initcheck.py`; `selftest/test_init.py`. NIEZWERYFIKOWANE: skrypt nigdy nie był uruchomiony w PowerShell (brak pwsh na maszynie budującej); strona Pythona jest przetestowana, skrypt sprawdzono tylko pod kątem ASCII i struktury.

## 2.7.1

**`strata` po pierwszym przebiegu na żywo** (silnik mierzony z maszyny, na której działa flow: `flow doctor --probe`, `flow bench` 8/8 przy 0/4 fałszywych alarmów, jeden prawdziwy krok w 1:30). Cztery poprawki, jedna decyzja:
- **Hojne, jawne limity wyjścia** (`strata.json`): `worker.max_tokens` 12288 (ciało żądania OpenAI wracało po cichu do 4096, mniej niż 6000, które ten sam koder miał na Ollama) i `supervisor.max_tokens` 16384 (było 8192; jeden
  przegląd 4-liniowego pliku zużył 6260 tokenów rozumowania). Priorytetem użytkownika jest jakość przed budżetem w przebiegach bez nadzoru: zbyt mały limit ucina długą odpowiedź i tura jest stracona. Silnik musi SKRÓCIĆ
  `max_tokens`, który nie mieści się w oknie (Strata to robi: zmierzono z 40000; serwer w stylu llama.cpp odpowiada HTTP 400: obniż tam obie wartości). `leave` ponownie usuwa `worker.max_tokens`.
- **Rozumowanie zostaje przy domyślnej wartości silnika**, zmierzone: brak `reasoning_effort` równa się `high` (najwyższy poziom tej rodziny modeli); `low` skrócił czas przeglądu o połowę kosztem ~1 chybionego ziarna na 24, `none` chybiał 2 z 8 za każdym razem.
  Nic nie jest wysyłane, więc nie ma nowego klucza. Zob. `STEPLADDER.md` sekcja 26.2a.
- **`detect` już nie nazywa adresu.** `strata` jest rozpoznawana po "obie role na `openai`, nadzorca na TYM SAMYM base_url i modelu co koder, `gpu.swap: off`" (nowy warunek `same_as`). Wcześniej silnik
  osiągany przez tunel na innym porcie lub pod adresem LAN był zgłaszany przez `flow doctor` jako `remote`, a przekazanie i późniejszy `flow preset` działały na złej konfiguracji. Dwa różne modele lub dwa różne silniki
  nadal nie są `strata`; dwa PUSTE adresy nie oznaczają "tego samego silnika". `leave` oddaje kodera, jakikolwiek był adres.
- **"Brak klucza" to `""`, nie `null`** (`strata` i `one-card`): `null` USUWA klucz i przywracał wbudowany `FLOW_SUPERVISOR_API_KEY`, więc każdy `flow doctor` ostrzegał o zmiennej, której nikt nie potrzebuje.
- `flow preset --help` wymienia `strata`.
- `selftest/test_presets.py` 36 testów (było 31; zestaw liczy 476): limity, pusty klucz i milczący doctor, rozpoznanie pod trzema adresami, dwa przypadki "nie strata", oddanie kodera z innego adresu. Każda
  poprawka sprawdzona mutacjami (8 mutacji, wszystkie wykryte).
- Zmierzone i NIE zmienione (zob. `todo.md` B9): silnik nie ponownie nie używa promptu przez `/v1/chat/completions` (`cache_n` 0 w 57 żądaniach, 1 slot); prefill to ~0.74 ms na token do 31K, więc każda tura kodera czyta historię od nowa.
  To kosztuje czas, nie jakość. Strata dokumentuje `--conversation-cache-mib` dla "agentów działających na zmianę"; to opcja konfiguracji uruchomieniowej silnika, a nie coś, co flow może ustawić.

## 2.7.0

**Trzecia konfiguracja: `strata` - jeden lokalny silnik zgodny z OpenAI, jeden model, obie role.** Użytkownik przełączył prawdziwą maszynę z Ollama (koder + drugi model jako nadzorca, wymieniane na karcie) na silnik Strata
(`http://127.0.0.1:8080/v1`, `qwen4-35b-a3b-compact`, preset 32K, ~9 z 10 GB VRAM, ~56-61 tok/s) z JEDNYM rezydentnym modelem. `flow preset strata --apply` / `install.py --preset strata` (`tools/presets/strata.json`):
- **Dwie warstwy zostają** (koder -> nadzorca -> Gemini): `worker` i `supervisor` pozostają osobnymi rolami z własnymi blokami i świeżymi kontekstami, `reviewer.mode = supervisor` przegląda każdy krok, `advisor.required`,
  eskalacja Gemini i plan prób są takie same jak w one-card, klucz w klucz (test pilnuje ich równości). Współdzielone są tylko WAGI, więc `gpu.swap` to `off` i nic nie jest wymieniane ani przeładowywane. Uczciwy koszt: przegląd
  robi własny model kodera, słabszy niż niezależny - niezależną warstwą jest Gemini. Później wystarczy wskazać `supervisor.model` na inny model i nic więcej się nie zmienia.
- **Preset może teraz być właścicielem punktu końcowego kodera** (`worker.backend/base_url/model`, nic więcej z `worker`) i mówić, jak go oddać: nakładka `"leave"`, stosowana przez `flow preset <other>`, gdy projekt pasuje
  do presetu, który opuszcza (podgląd pokazuje `worker.base_url: ...:8080/v1 -> ...:11434`). Przełączanie strata -> remote / one-card jest bezstratne (sprawdzone w teście względem instalacji celu wprost).
- `presets.detect` wybiera NAJBARDZIEJ SZCZEGÓŁOWE dopasowanie (projekt strata spełnia też dwa luźne warunki `remote`); klucz `max_tokens` jest resetowany przez pozostałe presety.
- **Żądanie OpenAI zachowuje budżet kodera:** `max_tokens` wraca do `num_predict` (blok workera mówi `num_predict: 6000`; ciało OpenAI chciało `max_tokens` i po cichu ograniczało kodera do 4096).
- Przekazanie (`START_SUPERVISOR.md`), `flow doctor` (linia presetu wymienia dostępne presety) i `install.py` znają trzecią konfigurację. `selftest/test_presets.py` 31 testów (było 21; zestaw liczy 471): niezmienniki dla trzech presetów,
  warstwy, bezstratne przełączanie w obie strony, szczegółowość, `flow doctor --probe` jednego silnika obsługującego obie role, `max_tokens`.
- NIE ma w szablonie, do sprawdzenia na maszynie: jak silnik traktuje na zmianę dwa rodzaje żądań (zob. `STEPLADDER.md` sekcja 26: sesje i cache), rzeczywiste okno kontekstu (szablon nie może go odczytać
  z punktu końcowego OpenAI; `worker.hist_tokens` zakłada 32K). Projekt mający WŁASNY `AGENT/tools/presets/strata.json` zachowuje go, dopóki `install.py --update-tools` nie nadpisze go tym; najpierw porównaj je różnicą.

## 2.6.1

**Poprawki z zewnętrznego statycznego przeglądu 2.6.0** (`review_hydrogen.md`). Każde twierdzenie najpierw sprawdzono względem kodu; potwierdzone naprawiono z testem regresji, który pada na starym kodzie
(każdy test sprawdzono mutacjami: zepsuj poprawkę, test robi się czerwony). `selftest/test_review.py`, 48 testów; zestaw liczy 461.

Potwierdzone i naprawione:
- **2.1 Wznowiony przebieg nie nadpisuje już dowodów wcześniejszego.** Numery prób są kontynuowane (`state.last_attempt`: najwyższy numer w `tmp/flow/Sxx-attemptN.*` i `attempts.jsonl`), więc `Sxx-attempt1..N`
  pierwszego przebiegu zostają, "najnowsza próba" doradcy naprawdę jest najnowsza, a `flow advise` (który już liczył z wierszy) zgadza się z plikami. `gitx.save_work` czyści najpierw `files/` w miejscu docelowym.
  Porada z `flow advise` jest oznaczana jako wypróbowana dopiero PO tym, jak próba naprawdę z nią przebiegła: martwy punkt końcowy workera (próba się zatrzymuje) już jej nie zużywa. **Zmiana zachowania:** po restarcie pierwsza
  próba to próba N+1, więc `FLOW_ATTEMPT` (zmiana temperatury / ziarna workera) i nazwy plików też są kontynuowane.
- **2.2 Ręczne `flow run` na kroku ze Spec-tests kończyło się `GATE: no test file was created or changed`:** punkt odniesienia sesji był brany po skopiowaniu zamrożonych testów, więc liczyły się jako "już zmodyfikowane przed
  sesją". Sesja startuje teraz pierwsza (`worker.py`).
- **2.3 `flow amend --add` / `flow change` zapisywały `S100` przed `S99`** (sortowanie tekstowe): plan wtedy padał na własnym lincie. Kolejność numeryczna (`amend.id_order`).
- **2.4 Krok naprawy GUI generowany dla `contains` / `matches` nie przechodził linta** (brak słowa, które lint akceptuje jako oczekiwany wynik): `contains '...'` / `matches '...'` teraz się liczą (samo "contains a loop" nadal nie).
- **2.5 Kilka poleceń `flow check` w jednym kroku:** bramka liczyła wykonane testy tylko OSTATNIEGO polecenia ("only 2 tests were executed, need at least 5"); są teraz sumowane na odrębne polecenie. Bramka
  mutacji sprawdzała mutanty tylko względem PIERWSZEGO `--filter`; teraz uruchamia wszystkie (mutant jest zabity przez dowolny).
- **2.6 CLI czytające stdin:** `llm._cli_stdin` przechodzi teraz przez `proc.run(input_text=...)`: `gemini` rozwiązuje się do `gemini.cmd` na Windows, przy przekroczeniu czasu ubijane jest całe DRZEWO procesów (kod wyjścia 124), działa w katalogu
  projektu (`_cwd`), sesja agenta przekazuje środowisko projektu. `{prompt}` pozostawiony w poleceniu presetu z `prompt_via: arg` jest usuwany (razem z flagą `-p`) zamiast wysyłany jako tekst. Na Windows prompt w
  ARGUMENTACH opakowania `.cmd` / `.bat` (cmd.exe: 8191 znaków, reaguje na `& | < > ^ %` i cudzysłowy) jest odrzucany z podaniem środka zaradczego (`prompt_via: "stdin"`) zamiast ucinany lub interpretowany - tekst kodu mógłby inaczej zostać wykonany.
- **2.7 Ścieżki Windows w logach:** `C:\Users\jan\proj\src\Foo.cs(12,5)` (MSBuild), `D:/work/app/src/index.ts:7` są znajdowane w całości (spacje dozwolone po dysku); ścieżka jest czyniona względną wobec projektu bez rozróżniania wielkości liter
  dla korzenia Windows i musi leżeć WEWNĄTRZ niego (bez `..`, bez sąsiedniego katalogu, bez dowiązania symbolicznego poza projekt: okno obcego pliku nigdy nie trafia do promptu). Wyszukiwanie typu w informacji zwrotnej `check` workera widzi też
  nowe, jeszcze nieśledzone pliki.
- **2.8 `py` / `py -3` i ścieżki interpretera / skryptu w cudzysłowach** (`"C:\Program Files\...\python.exe"`, projekt pod `C:\Users\First Last`) są rozpoznawane jako wywołanie flow przez bramki, `red-check`, `green-check` i
  lint (jeden wspólny `util.FLOW_RX`); `py -3 -m pytest` jest łapane jako bezpośrednie wywołanie narzędzia.
- **2.9 `flow bench --model qwen3:14b` z presetem one-card:** `think: "medium"` to poziom gpt-oss, inne modele odpowiadają HTTP 400. Bench pomija to dla modelu innego niż gpt-oss, a `llm.chat` ponawia żądanie
  odrzucone z powodu `think` bez tego parametru (ostrzega raz).
- **2.10 (słuszna połowa):** `flow wait` mógł uznać długą sesję agenta za ZAWIESZONĄ: `stall_sec` obejmuje teraz `escalation.timeout_sec` i `advisor.timeout_sec`, a każde uruchomienie sesji agenta zapisuje
  `tmp/flow/agent-activity.json`.
- **2.11 `flow change`:** żądanie w NOWYM nieśledzonym katalogu było zgłaszane jako brud (`?? changes/`; teraz `-uall`); dwa pliki scenariuszy o tym samym id z różnych rund były stosowane oba (wygrywa najnowszy, drugi jest
  zgłaszany).
- **Windows (zrobione bez Windows, testowane z udawaną platformą):** każdy proces potomny dostaje `CREATE_NO_WINDOW` (konsolowy potomek odłączonego autopilota otwierał widoczne okno nad testowanym GUI; także `git`);
  `proc.cmdline` jest pamiętane przez 30 s na Windows (PowerShell na każde odpytanie `flow wait` przez godziny) i natychmiast zapominane dla martwego pid; `flow start` mówi, gdy odmówiono oderwania od obiektu zadania hosta (autopilot
  ginie wtedy razem z sesją hosta); `git -c core.longpaths=true`; piaskownica `flow change` / `green-check` ustawia siebie (i swoje `src/`) na początku `PYTHONPATH` (importowano `pip install -e` oryginalnego projektu zamiast kopii).
- **DX:** auto-split działa z nadzorcą CLI (wymagał `base_url`); martwy punkt końcowy zamyka `attempt_start` dziennika zdarzeń (`attempt_end`, status `LLM_DOWN`; bez wiersza próby, więc bezpieczniki nie liczą tego); `flow doctor` mówi `OK ... not configured (optional)` dla `change planner`, gdy w ogóle nie skonfigurowano agenta CLI (preset `remote`), WARN tylko gdy skonfigurowanego CLI brakuje; nieaktualne liczby testów w dokumentacji;
  `install.py` wymienia `php|ruby|bats`.

Sprawdzone i NIE jest to defekt (przegląd się mylił lub miał rację tylko częściowo):
- 2.10 "przekroczenie czasu (kod wyjścia 124) pomija sprawdzenie limitu dostawcy": przekroczenie czasu BEZ wyniku jest oceniane jak każda porażka (`bad = ... or not produced(...)`); prawdziwy był tylko brak oznaki życia / `stall_sec`.
- Opakowanie `.cmd` z `prompt_via: arg` i KRÓTKĄ instrukcją (zadania agenta / doradcy / planisty, które wskazują plik) działa jak dawniej; odrzucane są tylko długie lub wrogie dla cmd.exe argumenty.

Niezrobione (uznane za niemożliwe do bezpiecznego wykonania lub sprawdzenia bez Windows; zostają na liście dla maszyny docelowej, `todo.md`): Win32 Job Object z `KILL_ON_JOB_CLOSE` (sierota po ubiciu z menedżera zadań), `pid_alive` przez
`WaitForSingleObject` zamiast kodu wyjścia 259, świadomość DPI / `$script:Win` po oknie powitalnym / `Console.OutputEncoding` / wybór wersji DLL w `flaui_driver.ps1`, `autocrlf` i sprawdzanie SHA przy przywracaniu drzewa,
`node_modules` / `obj` w piaskownicy, filtry nazw klas `dotnet`, `php` `.bat`, izolacja `run_command` na Windows, wpływ `trim` na KV-cache, `Spec-tests` podzielonego kroku, `python` zaszyty w wypisywanych podpowiedziach
(`state.py`, `ready.py`, `waiter.py`).

## 2.6.0

**Zmiany po zakończeniu projektu: `flow change FILE`.** Poprawki po "zakończeniu" są normą, a drogą wejścia był człowiek piszący kroki ręcznie. Teraz punktem wejścia jest PLIK mówiący, co ma się zmienić.
`flow change CHANGES.md` (lub przełącznik `flow start --change CHANGES.md` / `flow autopilot --change CHANGES.md`, który TYLKO planuje i nigdy nie uruchamia pętli) wysyła go do silniejszego modelu - tego samego agenta CLI i łańcucha modeli co
doradca, `escalation.cmd` (planista musi umieć zapisywać pliki; `advisor.cmd` może być tylko do odczytu, więc nie jest używany) - który szkicuje NOWE kroki, ich ZAMROŻONE testy i rozwiązanie WZORCOWE. Niczemu, co wytworzy, nie ufa się
(`change.py`, `selftest/test_change.py`, 50 testów, sprawdzone mutacjami):

- **Zanim cokolwiek zostanie zapytane** (i opłacone): plik żądania istnieje i coś mówi, autopilot nie działa, agent CLI jest skonfigurowany i w PATH, projekt jest repozytorium git z CZYSTYM drzewem (plik żądania może być
  nieśledzony), istniejący plan przechodzi lint i NIE ma otwartych kroków (piaskownica odtwarza tylko nowe kroki, więc nie może zawierać kodu nieukończonych: dokończ je lub `flow amend`), bazowy build/testy są ZIELONE (`--no-baseline` to pomija). Odmowy kończą się kodem 2 i nikogo nie wołają.
- **Rundy** (`change.rounds`, 3): planista zapisuje `tmp/flow/change/out/` (`STEPS.new.md`, `spec-tests/Sxx/...`, `solution/Sxx/...`, `acceptance/`, `dod.add.md`, `NOTES.md`; CLI, które nie umie zapisywać plików, może zamiast tego wypisać bloki
  `=== FILE: path ===`). Maszyna sprawdza i odsyła uwagi (pakiet następnej rundy je niesie; planista poprawia na miejscu):
  1. **struktura**: tylko NOWE kroki z dokładnie kolejnymi id; każdy zadeklarowany Spec-test obecny, każdy wpis Files ma wersję wzorcową, brak niebezpiecznych ścieżek, krok kodu ma niezależne testy, id Definition-of-done są kontynuowane i nie kolidują;
  2. **`flow lint`** całego planu (rozmiary, przypadki z wartościami, śledzenie Covers / DoD);
  3. **kopia projektu w piaskownicy z własnym repozytorium git** odtwarza kroki tak, jak uruchomi je autopilot: dla każdego kroku **red-check** (zamrożone testy / skrypty Accept muszą PAŚĆ przed nim), potem pliki wzorcowe i
     zamrożone testy są nakładane na kopię i uruchamiane jest **`flow gates Sxx`** - KAŻDA bramka autopilota (lista Files, rozmiary, analiza statyczna, linie Command, gęstość asercji i tokeny ochronne, akceptacja, mutacje jeśli włączone oraz
     PEŁNA regresja: stary zestaw plus wcześniejsze nowe testy) - a krok jest commitowany dla następnego. Zmiana psująca stare zachowanie, o którym nikt nie planował, test, który nie może przejść, test, który nie może paść, test, który
     własne bramki autopilota by odrzuciły: wszystko to znajdowane TUTAJ, a nie w środku przebiegu bez nadzoru. Pierwsza wersja tego sprawdzenia uruchamiała tylko linie `Command:` i przepuściła plan, który autopilot potem odrzucił (znalezione przez
     test end-to-end); teraz uruchamia prawdziwe bramki.
  Pozostałości wcześniejszej rundy w `out/` (id kroku, który już nie istnieje, test, którego krok przestał wymieniać, plik wzorcowy, którego krok nie może zapisywać, skrypt Accept, którego nikt nie uruchamia) są IGNOROWANE i jest to zgłaszane: nigdy nie są stosowane ani
  nakładane na piaskownicę. Planista, który w odpowiedzi na uwagi nic nie zmienia, jest o tym informowany. Planista edytujący PROJEKT jest cofany (jego praca jest zachowana w `tmp/flow/change/planner-wrote/`); dowiązanie symboliczne w `out/` wskazujące gdzie indziej jest uwagą (skopiowałoby obcą zawartość - klucz, konfigurację - do projektu).
- **Stosowane tylko, gdy wszystko się zgadza**: kroki są dopisywane do `AGENT/STEPS.md`, zamrożone testy trafiają do `AGENT/spec-tests/Sxx/`, `AGENT/CHANGES/NNN-slug.md` zapisuje żądanie, kroki, co maszyna sprawdziła oraz
  założenia / ryzyka / pytania planisty, `AGENT/DEVIATIONS.md` dostaje linię, `AGENT/DONE` jest usuwany (projekt jest znów otwarty) i wszystko jest commitowane razem z plikiem żądania. Każda porażka podczas stosowania przywraca
  drzewo DOKŁADNIE do poprzedniego stanu (włącznie z nieśledzonym plikiem żądania). Rozwiązanie wzorcowe jest DOWODEM i nigdy nie trafia do projektu (zostaje w `tmp/flow/change/out/solution/`).
- **Zatwierdzenie zostaje przy człowieku**: plan NIE jest zatwierdzony (`flow status` -> `PLAN_REVIEW`, autopilot odmawia z "plan not approved"). Czytasz kroki i NOTES, potem `flow plan-approve`, potem `flow start`.
- Wszystkie sesje planisty przechodzą przez łańcuch modeli: model, któremu skończył się limit, jest pomijany, a przejmuje następny; wszystkie modele wyczerpane -> `CHANGE: STOPPED` (kod 3), nic nie zmienione.
- Nowe: polecenie `flow change FILE [--rounds N] [--dry-run] [--keep] [--no-baseline]` (kod 0 zaplanowano, 1 nie zwalidowano / nie zastosowano, 2 odmowa, 3 limit dostawcy), przełączniki `start --change` / `autopilot --change`, konfiguracja
  `change.{rounds,timeout_sec,max_new_steps,max_request_chars,require_independent_tests,cmd}`. Rozwiązanie wzorcowe działa na tej maszynie jak każdy wygenerowany kod, w KOPII z poświadczeniami usuniętymi ze środowiska -
  to NIE jest piaskownica systemu operacyjnego. Żądanie i fragmenty kodu trafiają do chmurowego dostawcy CLI.
- NIEZWERYFIKOWANE (todo.md B7): prawdziwy Gemini CLI ZAPISUJĄCY pliki w trybie zatwierdzania, jakość prawdziwych planów, ciężkie stosy (.NET, npm: piaskownica to pełna kopia i pełny build), Windows.

## 2.5.0

**Blokada nie kończy już przebiegu bez drugiej opinii.** Raport z prawdziwego przebiegu: "pojawiła się blokada i wszystko umarło - w ogóle nie było eskalacji do Gemini". Lektura kodu pokazała dlaczego:
próba `escalation` była po cichu zamieniana na próbę LOKALNĄ, gdy `escalation.enabled` było false (domyślnie i w presecie `remote`) lub agenta CLI nie było w PATH (jedna linia logu, bez stanu), a
blokady zatrzymujące większość przebiegów - red-check / czerwona baza w preflight, SPEC SUSPECT, ostatnia nieudana próba - rzucały `Halt`, nikogo nie pytając. Naprawione, z testami
(`selftest/test_advisor.py`, 58 testów, sprawdzone mutacjami):

- **Doradca blokad** (`advisor.py`, `ladder.py`): przy blokadzie pytany o poradę jest SILNIEJSZY model (agent CLI eskalacji: Gemini) - automatycznie pod `flow start`, ręcznie przez `flow advise Sxx [--note ...]`.
  Runner buduje ograniczony, deterministyczny **pakiet blokady** (`tmp/flow/Sxx-blocker.md`: krok, pliki kontraktu do przeczytania, brief zbudowany maszynowo, pierwsze błędy każdej próby, gdzie leżą zapisane pliki kodera,
  do czego doprowadziły WCZEŚNIEJSZE porady); doradca odpowiada jednym blokiem `ADVICE-BEGIN ... ADVICE-END` (`CLASS` HINT | SPEC_DEFECT | ENV, `CAUSE` z file:line, `FIX`, `DO-NOT`, `AMEND`). Jest tylko do odczytu z kontraktu i ze strażnika
  (zmienione drzewo jest cofane i zachowane w `tmp/flow/Sxx-advisor-wrote-N/`). **HINT**: porada prowadzi następny prompt kodera (`tmp/flow/Sxx-hint.md`, nigdy stałe `AGENT/HINTS.md`), a mały model stosuje ją
  sam; bramki oceniają jak zawsze. **SPEC_DEFECT** (zamrożony test jest błędny) i **ENV**: żaden koder tego nie naprawi, więc przebieg zatrzymuje się Z diagnozą i dokładnym następnym poleceniem (proponowane `flow amend --spec`), zamiast
  spalać próby. Każda blokada jest zapisywana: `tmp/flow/blockers.jsonl`, zdarzenia przebiegu (`advice_request`, `advice`, `blocker_resolved`), stan przebiegu (`blocker`) i sekcja `## Advisor` w `AGENT/AUTOPILOT_STOP.md`.
- **Drabinka** (`autopilot.attempt_plan` + `advisor.*`): próby planu przed jego pierwszym wpisem `escalation`, potem `advisor.rounds` (3) x [porada + `advisor.worker_attempts` (1) prób], każda runda widzi, do czego doprowadziła
  poprzednia porada, potem edytująca eskalacja jako ostatni szczebel. SPEC SUSPECT od razu prosi o poradę zamiast się zatrzymywać (doradca decyduje: zły test -> zatrzymanie SPEC_DEFECT; dobry test -> koder idzie dalej, a
  heurystyka jest czyszczona). Blokady red-check / bazy / statyczne w preflight są DIAGNOZOWANE (ta sama blokada po restarcie nie jest pytana ponownie: porada jest pokazywana jeszcze raz) i nadal zatrzymują przebieg - zmieniają
  kontrakt lub środowisko, to decyzja człowieka.
- **Koniec z cichą degradacją**: pierwsze linie każdego przebiegu mówią `ADVISOR: ON|OFF - <why>` (także `flow start`, `flow doctor`); wpis planu `escalation`, który nie może działać jako taki, jest ogłaszany (log + zdarzenie `escalation_downgraded`
  ); każdy raport zatrzymania mówi, czy doradca był pytany, a jeśli nie, DLACZEGO. `advisor.required: true` (ustawiane przez preset `one-card`) sprawia, że `flow start` / autopilot ODMAWIA startu, gdy doradca nie jest skuteczny,
  więc przebieg nie może po cichu stracić drugiej opinii.
- **Łańcuch modeli** (`escalation.models`, najsilniejszy pierwszy; współdzielony przez doradcę i edytującą eskalację): model, któremu skończył się dzienny limit, jest WSTRZYMYWANY do resetu ogłoszonego przez CLI (`reset after 13h 2m`; inaczej
  `escalation.exhausted_hold_sec`, 1 h), a sesja sama przechodzi na następny model; trwałe 503/429 i nieznana nazwa modelu też przekazują dalej. Wstrzymania żyją w `tmp/flow/agent-models.json`, więc późniejsze sesje od razu pomijają martwy
  model i używają silnego ponownie, gdy jego wstrzymanie wygaśnie. Dopiero gdy WSZYSTKIE modele są niedostępne, sesja kończy się jako `LLM_DOWN` (wznawialne zatrzymanie, które je wymienia). `{model}` w `escalation.cmd` jest podstawiane, inaczej
  wstawiane jest `-m <model>` (`escalation.model_flag`). Nazwy modeli w presecie `one-card` to PRZYKŁAD: wypisz modele swojego planu.
- Nowa konfiguracja: `advisor.{mode,required,rounds,worker_attempts,cmd,timeout_sec,max_chars,preflight}`, `escalation.{models,model_flag,exhausted_hold_sec,transient_hold_sec}`; nowe polecenie `flow advise`; `flow doctor` sprawdza
  (`advisor`, `agent models`, wpis `escalation` w planie, który działałby lokalnie). `selftest/test_fieldreport.py::ProviderLimits` nie zależy już od prawdziwej Ollamy.
- NIEZWERYFIKOWANE (todo.md B6): prawdziwy Gemini CLI - `-m`, `--approval-mode`, czy istnieje tryb tylko do odczytu, sformułowania o limicie / "model not found", nazwy modeli - oraz prawdziwe przebiegi. Pakiety blokad zawierają kod projektu: trafiają do chmurowego dostawcy CLI.

## 2.4.0

**Lekcje z prawdziwego przebiegu** (`worflow_issues.md`: projekt .NET/WPF, ~70 kroków, lokalny worker Qwen3-coder, Gemini CLI jako eskalacja, starszy flow). Każdy błąd narzędzi z tego raportu
sprawdzono ponownie względem tego kodu; niemal wszystkie nadal występowały. Mają pięć wspólnych przyczyn źródłowych, naprawionych tutaj. Każda poprawka ma test regresji (`selftest/test_fieldreport.py`, sprawdzone mutacjami).

Dowody próby były stratne -> **kompletna praca jest zapisywana przed każdym rollbackiem**
- Każda nieudana próba jest zapisywana w całości w `tmp/flow/Sxx-attemptN-work/`: `work.patch` (PRAWDZIWA łatka nadająca się do `git apply`: nowe pliki, usunięcia, bezpieczna dla binariów), `files/<rel>` (kopie dosłowne) i `MANIFEST.txt`.
  Stary `Sxx-attemptN.diff` zostaje jako przycięte podsumowanie dla człowieka (nowe pliki ucięte na 200 liniach, `... (N more lines)`) - NIE jest już źródłem odzyskiwania (w terenie odzyskiwano z niego pliki i trzykrotnie
  dostawano puste lub ucięte źródła). Plik zadania eskalacji i `flow brief` wskazują zapisane pliki.
- `flow recover Sxx [--attempt N] [--only PATH ...] [--apply] [--force]` je przywraca (domyślnie podgląd; nigdy nie nadpisuje innej niezatwierdzonej pracy bez `--force`; nigdy nie rusza AGENT/ ani .git/).
  `flow discard [--yes]` wyrzuca przerwane / niechciane brudne drzewo (kopia jest zachowana w `tmp/flow/discarded-*`) - polecenie "adoptuj lub odrzuć", o które prosił raport. Przebieg, który ginie
  z powodu awarii punktu końcowego / limitu, też zapisuje to, co worker napisał.

Błędne sygnały -> **odcisk bezpiecznika, tokeny ochronne, filtry**
- Odcisk bezpiecznika pomija własny szablonowy tekst runnera (`verification failed repeatedly`, `RUNNER: STUCK ...`); bez tego KAŻDY utknięty krok miał jeden odcisk, a niepowiązane
  porażki uruchamiały "the same error fingerprint failed in N steps". Brak konkretnej linii błędu = brak odcisku.
- Token ochronny (Guard) to TEKST, który kod musi wytworzyć, np. `"sensors":`; C# potrafi zapisać cudzysłowy tylko jako `\"` (lub `""` w literale dosłownym), więc token nie mógł być nigdy znaleziony, a poprawny krok padał
  w każdej próbie wyłącznie na ochronie. Bramka patrzy teraz także na nieescapowane literalne widoki źródła (`testgate.literal_views`). Prompt workera mówi "guard tokens must appear literally (quote escapes are fine)".
- `gates.flaky_retries` to prawdziwa liczba (pętla ponowień była ograniczona do jednego ponowienia w dwóch miejscach). Red-check, który znajduje zero testów dla filtra nazywającego plik, który krok dopiero utworzy (ścieżka, nazwa bez rozszerzenia,
  w pełni kwalifikowana nazwa klasy lub `FullyQualifiedName~X`), jest poprawnym stanem czerwonym. `lint` ocenia rozmiar tylko istniejącego ŚLEDZONEGO kodu źródłowego (na wpół napisane wyjście przerwanej próby blokowało restart);
  niezmiennik ignorowanego kodu pomija wygenerowane wyjście (`obj`, `bin`, `node_modules`, `target`, ... + `invariants.generated_dirs`).

Testy specyfikacji, które nie mogą przejść -> **`flow amend --spec`, `flow green-check`**
- `flow amend --spec Sxx PATH [--from FILE] --reason "..."` poprawia OBIE kopie zamrożonego testu specyfikacji (porównywane bajtowo `AGENT/spec-tests/Sxx/...` i kopię w drzewie), zapisuje powód w
  `AGENT/DEVIATIONS.md`, commituje i unieważnia zatwierdzenie planu (testy specyfikacji są częścią skrótu zatwierdzenia). Powód (zdanie) jest obowiązkowy.
- `flow green-check Sxx --solution DIR` dowodzi z góry, że testy specyfikacji MOGĄ zostać spełnione: projekt jest kopiowany do piaskownicy, pliki wzorcowe z DIR są nakładane, ZAMROŻONE testy specyfikacji są instalowane,
  uruchamiane są tam polecenia `flow check` kroku. Nic w prawdziwym drzewie nie jest ruszane. (Prawdziwe przypadki: biblioteka normalizująca znaki nowej linii, `Assert.IsType<T>` na interfejsie, ochrona, której nie da się zapisać.)

Halucynowane API dominowały wśród porażek workera -> **fakty zamiast prozy**
- `context.inject` (mechaniczne "przeczytaj definicję", które nadzorca robił ręcznie) umie teraz: brakujący typ (CS0246/CS0234, Java `cannot find symbol`, Kotlin, Python `NameError`) -> gdzie jest zadeklarowany
  i jakie `using` / `import` / `from ... import` dodać; źle użyty typ (zły konstruktor CS7036/CS1729/CS1501, wymyślony członek CS1061/CS0117, `AttributeError`) -> prawdziwa publiczna powierzchnia typu;
  oraz `output_hints` profilu stosu (sygnatura błędu -> środek zaradczy; dotnet dostarcza sześć: względne ścieżki repozytorium z folderu `bin/` testu, CS8618, CS0111, xUnit2013/2000, przestrzenie nazw testów w kodzie produktu).
- Te same fakty docierają do workera W TURZE, w której pojawia się błąd (dopisywane do nieudanego wyniku `check`, niepowtarzane w obrębie trzech checków; `worker.inject_context`, `worker.inject_chars`) oraz do notatki następnej
  próby (limit notatki wzrósł z 1750 do 2100 znaków, żeby fakty nie były ucinane).
- Deterministyczna linia `DELIVERABLE MISSING:` otwiera następną notatkę, gdy plik wymieniony w Files nigdy nie został utworzony (przyczyna "zero tests executed", gdy worker napisał tylko kopie specyfikacji i src).
- `RISK:` dla przyznań stubów w komentarzach (`simplified ... we'll assume`, `for now`, `placeholder`, `not implemented`): worker, który trudną część wypełnia wiarygodnym stubem, mówi o tym w komentarzu.
- Prompt workera, `agent/START.md` (reguły 11-13) i reguły profilu dotnet: przeczytaj definicję typu, zanim go użyjesz (nigdy nie zgaduj sygnatur, przestrzeni nazw, using-ów), operacje na plikach poza Files są
  blokowane (`rm`, `del`, `mv`, `git rm` ... - worker raz spędził dziesięć tur na usuwaniu dokumentu nadzorcy, by `git status` wyglądał na czysty), kończ, gdy tylko check i rozmiary przechodzą.
- `autopilot.retry_from: "previous"` (opt-in; domyślnie `"clean"` = zachowanie bez zmian): między dwiema LOKALNYMI próbami workera pliki nieudanej zostają w drzewie, a notatka o tym mówi, więc następna próba naprawia
  je na miejscu zamiast generować wszystko od nowa (cofnięty worker dostający "zmień tylko tę linię" przepisywał cały plik i wymyślał nowe API). Nigdy przed eskalacją i nigdy po ostatniej próbie.
  **Niezmierzone**: włącz to jako eksperyment i porównaj `flow stats` (todo.md B4).

Nadzorowanie -> **ręczne uruchomienia są widoczne, brud należący do nadzorcy nie jest obwiniany**
- Ręczne `flow run` zapisuje `tmp/flow/worker-session.json`; `flow wait` zgłasza jego koniec jako `WAIT: WORKER_DONE` (kod 8; wciąż działające to zdrowy TIMEOUT, zniknięte to DIED) zamiast nieaktualnego werdyktu
  poprzedniego przebiegu autopilota.
- Sesja zapisuje, które ścieżki były już brudne przy starcie; `flow gates Sxx` (i własne `finish` workera) nie oceniają takich ścieżek, dopóki są niezmienione ("not judged (already modified before the
  worker session started)"), więc niezatwierdzona dokumentacja / HINTS.md nadzorcy nie uruchamia już bramki zmienionych plików. Ścieżka, której worker dotknął, lub taka, której nikt wcześniej nie wymienił, nadal jest oceniana.
- Start autopilota (`proc.spawn_detached`) najpierw próbuje `CREATE_BREAKAWAY_FROM_JOB` na Windows (wracając do starych flag, gdy zadanie tego odmawia): restart sesji zamykający obiekt zadania hosta jest
  podejrzewaną przyczyną `RUN: DIED`. **Hipoteza, niezweryfikowana** (tutaj tylko Linux).

Eskalacja chmurowa (Gemini CLI) -> **limity dostawcy to nie porażki pracy**
- `agentcli.run` rozpoznaje 503 "high demand" / minutowe 429 (ponowienie po własnym "retry in Ns" dostawcy, `escalation.quota_retries` 2, `escalation.quota_wait_sec` 75) i wyczerpany dzienny limit
  (bez ponowienia). Limit, który nie ustępuje, kończy sesję jako `LLM_DOWN`: autopilot zapisuje częściową pracę, cofa i zatrzymuje się z diagnozą jako ostatnią linią, zamiast spalać ostatnią próbę.
- Preset `one-card` zauważa, że limit darmowego planu może być malutki. Flagi zainstalowanego Gemini CLI pozostają do zweryfikowania przez użytkownika (przebieg w terenie używał `--approval-mode yolo --skip-trust` na v0.72.0; preset zachowuje bezpieczniejsze `auto_edit`).

Inne
- `worker_rules` profilu dotnet zostały rozszerzone (jak konstruować rekord, kultura, przestrzenie nazw testów w kodzie produktu).
- Testy: `selftest/test_fieldreport.py` (59 testów: zapisana praca + recover/discard, odciski i bezpiecznik, literały ochronne, liczba flaky, filtry nowych plików, ryzyko stubów, lint/ignorowany kod, `amend --spec`, `green-check`,
  sesje workera i `flow wait`, wcześniej istniejący brud, operacje na plikach, `retry_from`, wstrzykiwanie kontekstu i podpowiedzi profilu w turze, produkty, limity dostawcy, oderwanie od zadania na udawanym Windows) oraz fałszywe workery/agenci
  (`fake_runner_keep.py`, nowe tryby `fake_agent.py`). `test_onecard`: plik zadania wskazuje `-work/files/`.
- **NIEZWERYFIKOWANE (wymaga maszyny docelowej)**: prawdziwy Gemini CLI (flagi, sformułowania komunikatów o limicie), prawdziwe wyjście kompilatora przez nowe wstrzykiwanie kontekstu, Windows (oderwanie od zadania), wpływ `retry_from` na
  odsetek sukcesów, `green-check` na prawdziwym projekcie dotnet.

## 2.3.0

**Presety: jeden przełącznik między konfiguracją ze zdalnym nadzorcą (`remote`, domyślna = zachowanie 2.2) a lokalnym nadzorcą na tej samej karcie (`one-card`).**
- `install.py --preset remote|one-card` (domyślnie `remote`, ogłaszane w wyjściu; istniejący `AGENT/flow.json` nigdy nie jest przepisywany bez `--force`), `flow preset` (lista + bieżąca konfiguracja),
  `flow preset <name>` (PODGLĄD każdego zmienionego klucza; niczego nie zapisuje), `flow preset <name> --apply` (odmowa, gdy działa autopilot; potem zrób commit), `OK preset: ...` w `flow doctor`,
  linia `Supervisor setup:` w przekazaniu (`START_SUPERVISOR.md`; wyjaśnia lokalnego nadzorcę w `one-card`). Presety żyją w `tools/presets/*.json` (podróżują z narzędziami):
  nakładka na `flow.json` (słowniki są scalane, `null` usuwa klucz, reszta jest zastępowana) ograniczona do `supervisor`, `gpu`, `escalation`, `reviewer` i sześciu kluczy `autopilot`; oba presety obejmują te same klucze,
  więc przełączenie w którąkolwiek stronę niczego nie zostawia i nigdy nie rusza kluczy projektu (stack, worker, writable, checkpoints, `runner_cmd`, `on_stop_cmd`, ...). `custom` = nie pasuje do żadnego (np. nadzorca na CPU, celowo).
- Architekt (`builder/`) dostaje wybór jako pole: `REQUIREMENTS.md` sekcja 10, pole "Tryb nadzorcy"; `PROMPT.md` instaluje z odpowiednim `--preset` i dostosowuje konfigurację oraz listę przygotowania maszyny.
- Wartości domyślne w kodzie pozostają neutralne (`gpu.swap` off, brak eskalacji agentem): projekt bez presetu `one-card` zachowuje się dokładnie jak w 2.2. Dostarczany `agent/flow.json` to konfiguracja `remote`.

`one-card`: jedna karta, dwa lokalne modele, nadzorca na lokalnym modelu (projekt i kompromisy: sekcje 4.0 i 21 `STEPLADDER.md`)
- **Menedżer rezydencji** (`tools/flowlib/gpu.py`, `gpu.swap: on`): worker i nadzorca to różne modele JEDNEGO serwera Ollama i nie mogą jednocześnie zmieścić się w 10 GB VRAM, więc
  autopilot (dyrygent) stawia właściwy model na karcie dla każdej fazy zamiast zostawiać to niejawnemu wypieraniu Ollamy w środku żądania. `ensure` = zwolnij nasze pozostałe
  modele (`keep_alive: 0`), poczekaj, aż znikną, wstępnie załaduj model roli z DOKŁADNIE takimi opcjami, jak jego późniejsze żądania (inaczej Ollama przeładowuje przy innym `num_ctx`);
  `prefetch` = to samo w wątku, uruchamiane gdy zaczyna się faza związana z CPU (sprawdzenie bazy następnego kroku, bramki kroku, który będzie recenzowany, praca agenta chmurowego), więc czas ładowania
  chowa się za pracą, która karty nie potrzebuje. Modele, które nie są nasze, są zostawiane w spokoju; nieudana wymiana jest logowana i nigdy nie zatrzymuje przebiegu. Log: `tmp/flow/gpu-swaps.jsonl`;
  `flow doctor` mierzy wymianę dla każdej roli (`probe swap`) i ostrzega o dwóch modelach na jednym serwerze przy wyłączonej wymianie. Dwa serwery Ollama (lub `supervisor.num_gpu: 0`, nadzorca rezydujący na CPU)
  oznaczają brak jakiejkolwiek wymiany.
- **Podpowiedzi**: dla każdego kroku skumulowany `tmp/flow/Sxx-hint.md` jest przekazywany każdej ponownej próbie (najnowsza porażka w całości, każda wcześniejsza próba jako jedna linia; ograniczony); surowe notatki
  poszczególnych prób `Sxx-attemptN.note.md` zostają dla `flow brief`. `AGENT/HINTS.md` pozostaje stałym plikiem całego projektu.
- **Eskalacja do zewnętrznego agenta CLI** (`escalation.backend: "agent_cli"`, `cmd` z `{prompt}` / `{task_file}`; preset: `gemini --approval-mode auto_edit -p`): CLI samo edytuje drzewo
  na podstawie pliku zadania (`tmp/flow/Sxx-escalation-task.md`: reguły, krok, podpowiedzi, ścieżki dowodów). Autopilot cofa commit zrobiony przez agenta (strażnik HEAD), `PASS` oznacza tylko "CLI
  skończyło" - decydują niezależne bramki i przegląd. Brakujący plik wykonywalny wraca do lokalnego workera z WARN; `flow doctor` sprawdza plik wykonywalny i ostrzega o flagach
  yolo/bypass. Model nadzorcy ładuje się, gdy agent chmurowy pracuje.
- **Przegląd wzmocniony pod słabszego lokalnego recenzenta**: `[MUST]` wymaga konkretnego wejścia lub warunku; jedna ponowna próba z ostrzejszym promptem; nowy werdykt `UNCLEAR` (odpowiedź ani w LGTM, ani
  w formacie uwagi; nieblokujący, widoczny jako `REVIEW: UNCLEAR`), nigdy ciche LGTM.
- **`flow bench [--model M ...]`**: prawdziwy prompt przeglądu na 8 plikach z podłożoną wadą i 4 poprawnych wabikach; wypisuje `BENCH: model=... caught=a/8 false_alarms=c/4 unclear=n avg_sec=... load_sec=...`
  oraz tabelę porównawczą. Test dolnej granicy i sposób porównania kandydatów na twojej karcie, nie dowód jakości przeglądu w prawdziwym świecie.
- **`autopilot.push`** `never|step|checkpoint|done` (+ `push_remote`): push wykonywany przez autopilota na życzenie (nigdy wymuszony, bez pytań terminala, limit 120 s, poświadczenia zamazane w logach,
  porażka to WARN i przebieg trwa dalej). Domyślnie `never`; `flow release --i-understand` bez zmian.
- **Preset `one-card`** (`tools/presets/one-card.json`): koder `qwen3-coder-32k`; nadzorca `gpt-oss:20b` (inny dostawca/rodzina niż koder, więc błędy są mniej skorelowane; `qwen3:14b` jako zapas - ta sama
  rodzina co koder); próby `worker, worker, worker, escalation`; `auto_split` wyłączony; `spec_suspect_attempts` 4 (agent chmurowy dostaje swoją próbę); przegląd przed każdym commitem.
  `DEFAULTS` pozostają neutralne (`gpu.swap` off), więc projekty bez presetu zachowują się jak w 2.2 (`remote`).
- Konsekwencja, o której trzeba wiedzieć: na GPU nie ma długo żyjącego agentowego nadzorcy. Zatrzymanie trafia do człowieka / agenta chmurowego przez `flow brief` i `AUTOPILOT_STOP.md`; commit pozostaje mechaniczny
  (`Sxx: title`), lokalny model służy tylko do podpowiedzi, przeglądu, triage i wywołań planowania.
- Poprawka: `util.clip(text, n, 0)` zwracało początek, znacznik ORAZ cały tekst (dotyczyło też `proofix.py`); teraz tylko początek + znacznik.
- Testy: `selftest/test_presets.py` (21: te same klucze w obu presetach, bezstratne przełączanie w obie strony, klucze projektu przetrwają, domyślna instalacja = konfiguracja 2.2, podgląd niczego nie zapisuje, odmowa, gdy
  autopilot działa, doctor/przekazanie nazywają konfigurację) i `selftest/test_onecard.py` (34) na stanowym mocku Ollamy (`mock_ollama.py`: wie, co jest rezydentne, loguje ładowania / zwolnienia / wyparcia / niejawne ładowania), fałszywym agencie CLI
  (`fake_agent.py`) i workerze najpierw padającym, potem przechodzącym (`fake_runner_seq.py`).
- **NIEZWERYFIKOWANE (wymaga maszyny docelowej)**: prawdziwe czasy ładowania Ollamy i udział GPU po wymianie, pole `think` dla `gpt-oss`, prawdziwa jakość przeglądu `gpt-oss:20b` (uruchom `flow bench`),
  prawdziwy Gemini CLI (nazwy flag `--approval-mode auto_edit -p` z pamięci; zachowanie bezgłowe), Windows, współistnienie `num_gpu: 0`, push do prawdziwego zdalnego repozytorium z poświadczeniami.

## 2.2.0

Dowód ukończenia przez GUI (aplikacje desktopowe Windows; FlaUI)
- Nowa ostatnia faza `flow proof`: planista pisze scenariusze testów klikanych (`AGENT/scenarios/Pxx-*.json`: zamknięty zbiór czasowników, cele AutomationId, oczekiwania, `steps:` = kroki planu,
  które zbudowały to zachowanie); po ostatnim kroku autopilot buduje (`proof.prepare`), uruchamia aplikację przez sterownik automatyzacji UI i wykonuje każdy scenariusz.
- Trzy wyniki z różnymi konsekwencjami: PASS; FAIL (aplikacja działa źle) -> **krok naprawczy** (`Kind: fix`, generowany z faktów, lintowany, automatycznie zatwierdzany, commitowany)
  dla odpowiedzialnych kroków planu -> worker -> bramki -> proof uruchamia ponownie WSZYSTKIE scenariusze, aż przejdzie; ERROR (brak sesji pulpitu, brak sterownika/FlaUI, brak wyjścia buildu)
  zatrzymuje przebieg i nigdy nie tworzy kroków naprawczych.
- Limity pętli z diagnozą zamiast nieskończonego kręcenia się: `proof.max_fix_steps`, **PROOF SUSPECT** (ta sama porażka po `proof.suspect_after` krokach naprawczych: scenariusz lub zakres naprawy jest zły).
- `flow final` wymaga świeżego PASS wszystkich scenariuszy dla bieżącego commita; pozycje Definition-of-done `(ui)` muszą być pokryte scenariuszem; pliki scenariuszy są częścią skrótu zatwierdzenia planu;
  lint sprawdza scenariusze (oczekiwanie, prawdziwe kroki, każdy AutomationId wspomniany w jakimś kroku planu).
- Sterownik: `tools/proof/flaui_driver.ps1` (FlaUI UIA3, wzorce UIA zamiast ruchów myszy, oczekiwania z odpytywaniem, zrzut drzewa UI jako tekstowy dowód, ubija drzewo aplikacji) + aplikacja demo i
  `flow proof --selfcheck`; sterownikiem może być dowolny program (`proof.driver`). **Sterownik PowerShell jest nieprzetestowany: wymaga weryfikacji na Windows według `tools/proof/README.md`.**
- Utwardzenie sterownika po niezależnym przeglądzie (wciąż nieuruchomiony na Windows): tylko okna z drzewa procesów samej aplikacji spełniają `expect_window` / `in` / start (obce okno o tym samym tytule nie może dać fałszywego PASS); aplikacja, która ginie w trakcie scenariusza, to `app_exited`, nie `not_found`; sterownik ma własny termin przed terminem orkiestratora (`timeout` + dowód w postaci drzewa UI; orkiestrator przekazuje efektywne `timeout_sec`); scenariusz, którego sterownik nie umie wykonać (nieznany klucz, regex odrzucany przez .NET, nieznany typ kontrolki), to ERROR `driver`, nigdy krok naprawczy; `probe` zgłasza FAIL, gdy FlaUI nie może się załadować (doctor nie pokazuje już fałszywej zieleni); DLL-e są wyszukiwane osobno (działa cache NuGet); regex `matches` rozróżnia wielkość liter jak Python; przejściowe błędy UIA w odpytywaniach `expect` są ponawiane; osierocone procesy potomne są ubijane przez PID sprawdzany czasem utworzenia; cytowanie argumentów MSVCRT.
- `flow doctor` sprawdza sterownik; `flow status` pokazuje `PROOF:`; `flow wait --on proof`; zdarzenia `proof_start` / `proof_end`; ubity autopilot zabiera ze sobą sterownik i aplikację.

## 2.1.0

Oszczędność tokenów nadzorcy
- `flow brief` / `digest` / `resume` / `manual`: ograniczone pakiety zamiast czytania logów, różnic i całej instrukcji. AUTOPILOT_STOP.md osadza brief.
- Polityka przeglądu `reviewer.when = risk|always|never` (sygnały ryzyka z diffa: rozmiar, usunięte linie, wiele plików, eskalacja, linie RISK, ponowienia).
- Selektywny triage LLM (`autopilot.llm_triage = auto|always|never`): klasy deterministyczne dostają gotową notatkę, bez wywołania modelu.
- Licznik tokenów (`tmp/flow/llm-usage.jsonl`, `flow stats`), `supervisor.budget_tokens`. Stałe prompty systemowe (planowanie przyjazne dla cache).
- Ścisły lint przypadków testowych (`limits.strict_cases`): każdy przypadek potrzebuje konkretnego wejścia i oczekiwanej wartości.

Odporność
- Blokada pojedynczej instancji autopilota + odzyskiwanie po awarii (`tmp/flow/attempt-state.json`); `flow run` odmawia działania obok żywego autopilota.
- Strażnik przepełnienia kontekstu używający prawdziwego `prompt_eval_count`; raport Ollama `/api/ps` w `doctor` (udział GPU, załadowany kontekst); tok/s w `doctor --probe`.
- Ponowienie testu flaky (`gates.flaky_retries`, `RISK: flaky`, `tmp/flow/flaky.log`). Bloki `<think>` są usuwane z wyjścia modelu.

Bramki jakości
- Bramka analizy statycznej (`static_cmd` w profilach stosów, `flow static`), bramka mutacji (`mutation.*`, `flow mutate`, domyślna dla stosu).
- Śledzenie wymagań: pozycje DoD `- D1: ...` (`(human)` dla akceptowanych przez użytkownika), `Covers:` w krokach, błąd lint dla niepokrytych pozycji, pokrycie w `flow final`.
- Testy specyfikacji: testy pisane przez planistę w `AGENT/spec-tests/<Sxx>/` (pole `Spec-tests:`), tylko do odczytu dla workera, sprawdzane skrótem, red-checkowane.

Nadzór mechaniczny
- Niezmienniki po commicie (commit dotyka tylko plików kroku; STEPS.md tylko odhaczony; zatwierdzenie planu nadal ważne; gałąź bez zmian; brak ignorowanych plików źródłowych).
- Bezpieczniki (`breakers.*`), wykrywanie SPEC SUSPECT (ta sama padająca asercja z tymi samymi wartościami w kolejnych próbach), wstrzykiwanie kontekstu do notatek ponowień
  (definicje nieznanych symboli, podpowiedzi o literówkach, kod w zgłoszonych liniach).
- `flow plan-approve --through Sxx` (zatwierdzanie wsadowe; skrót zatwierdzenia obejmuje tekst kroków, testy specyfikacji i skrypty Accept).
- **Obserwator dla nadzorcy**: `flow start` (odłączony, potwierdzony start), `flow wait` (blokuje; jeden werdykt `DONE|STOPPED|CRASHED|DIED|STALLED|TIMEOUT|EVENT|NONE|ERROR` z odrębnymi kodami wyjścia), `flow stop [--kill]`. Stan przebiegu `tmp/flow/run-state.json` + dziennik zdarzeń `events.jsonl`; stan końcowy na każdej ścieżce wyjścia (done, raport STOP, nieprzechwycony wyjątek -> kod 3, SIGTERM/SIGHUP/Ctrl-C); `DIED` wnioskowane z tablicy procesów dla SIGKILL/OOM/restartu; `STALLED` z monotonicznym potwierdzeniem; każda odpowiedź start/wait/stop (i linia `RUN:` w status/resume/watch) niesie lokalne znaczniki czasu `HH:MM:SS` (`at=`, `started=`, `ended=`, `last_activity=`, `event_at=`); worker ginie wraz z ubitym autopilotem (Linux) lub jest sprzątany przy następnym starcie po weryfikacji tożsamości; zombie liczą się jako martwe; ponownie użyty pid nie jest właścicielem blokady.
- Powiadomienia `autopilot.on_stop_cmd` / `on_done_cmd` (także dla crashed/died/stalled); `flow watch`; `flow report`; `flow amend`.
- Powtarzalność: skrót modelu / wersja szablonu / skrót konfiguracji na próbę, zmiana ziarna + temperatury przy ponowieniach, `flow --version`, `AGENT/.flow-version`.
- Opcjonalne `worker.sandbox = bwrap|docker` dla `run_command` workera.
- `flow ready` (+ `--handoff`): lista kontrolna budowniczego i generowany `AGENT/START_SUPERVISOR.md`.
- `builder/` (PROMPT.md, REQUIREMENTS.md, README.md): prompt dla silnego modelu, który zamienia wymagania + ten szablon w gotowy do uruchomienia projekt; nadzorca startuje wtedy od "read AGENT/START_SUPERVISOR.md and start executing".

Instrukcje do odświeżenia w istniejących projektach (`install.py --force` po zrobieniu kopii lokalnych zmian): SUPERVISOR.md, PLANNER.md, START.md, ROOT_AGENTS.md, spec/00-assumptions.md.

## 2.0.0

Czysto-pythonowe CLI `flow` oparte na bibliotece standardowej, profile stosów jako JSON, role nadzorcy / lokalnego workera / recenzenta, bramki maszynowe, autopilot.
