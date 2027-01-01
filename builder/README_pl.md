# builder/ — z wymagań do gotowego projektu, który nadzorca uruchamia jednym poleceniem

Ten katalog to „fabryka planu”. Silny model (Sonnet, Fable albo inny z dostępem do powłoki i plików) bierze **ten szablon** i **Twoje wymagania** i buduje z nich kompletny projekt: zainstalowany `flow`, wypełnione specyfikacje, szkielet z zielonym testem, plan kroków z testami wzorcowymi i skryptami akceptacji, konfigurację i plik startowy dla nadzorcy. Potem Ty mówisz nadzorcy jedno zdanie i praca rusza.

Pliki:

| Plik | Co to |
|---|---|
| `REQUIREMENTS.md` | formularz wymagań — wypełniasz Ty |
| `PROMPT.md` | prompt dla modelu budującego (nie edytujesz; zmienne podajesz w wiadomości) |
| `README.md` | ten plik |

## Jak to działa (całość)

```
 TY                    MODEL BUDUJĄCY (subskrypcja, raz)           NADZORCA (remote: Qwen4 Max;   WYKONAWCA (lokalny)
 ──                    ────────────────────────────────            one-card: model lokalny        ───────────────────
                                                                    w autopilocie + operator)
 REQUIREMENTS.md ───►  A. rozumie, decyduje o stosie, DoD
                       B. install.py, flow.json, specyfikacje,
                          szkielet + wzorzec (zielony test)
                       C. plan: kroki, testy z policzonymi
                          wartościami, Spec-tests, Accept, Covers
                       D. pętla: lint, budget, red-check, doctor,
                          adwersaryjny przegląd planu
                       E. flow ready --handoff  → READY: PASS
                          START_SUPERVISOR.md + commit
 ◄── raport końcowy
 TY: ollama create, klucz, doctor --probe
 TY: „Przeczytaj AGENT/START_SUPERVISOR.md i zacznij wykonywać” ─►  resume, doctor, ready
                                                                    pokazuje plan, PYTA CIEBIE
 TY: „tak” / „zatwierdź do S05” ──────────────────────────────────► flow plan-approve [--through]
                                                                    flow autopilot ─────────────────────► krok po kroku, bramki,
                                                                    (zatrzymuje się z diagnozą)             commit na krok
 TY: flow watch / flow report / powiadomienia ◄──────────────────── brief/digest tylko gdy trzeba
```

Podział pracy: model budujący (drogi, ale jednorazowy) robi całe myślenie — plan, wartości oczekiwane, testy wzorcowe. Nadzorca pilnuje i reaguje na zatrzymania. Wykonawca tylko pisze kod małymi krokami, a bramki maszynowe decydują, czy krok jest zrobiony.

## Krok 1. Wypełnij wymagania

1. `cp builder/REQUIREMENTS.md ~/moj-projekt-wymagania.md` (kopia poza szablonem).
2. Wypełnij pola `<<...>>`. Najważniejsze są dwie sekcje:
   - **3. Kryteria odbioru** — każde wymaganie z przykładem „wejście → dokładny wynik”.
   - **4. Przykłady i dane wzorcowe** — z nich model liczy wartości w testach. Im więcej poprawnych par wejście/wynik i przypadków brzegowych, tym mniej zgadywania. Jeśli masz istniejący program lub specyfikację dającą wzorcowe wyniki, wpisz ją w sekcji 5 (źródło prawdy).
3. Sekcja 10 opisuje maszynę docelową: **tryb nadzorcy** (`remote` — zdalny model, np. Qwen4 Max, albo `one-card` — drugi model lokalny na tej samej karcie z eskalacją do agentowego CLI, domyślnie Claude; `strata` — jeden lokalny silnik zgodny z OpenAI dla obu ról; puste = `remote`), nazwa modelu w Ollamie, endpoint nadzorcy i **nazwa** zmiennej z kluczem (tylko `remote`), model nadzorcy/eskalacja/polityka pushu (tylko `one-card`), plik kontekstu Twojego CLI, interpreter `python`/`python3`/`py`. Nie wpisuj kluczy. Tryb możesz zmienić po zbudowaniu projektu: `flow preset <tryb>` (podgląd) i `--apply`.
4. Nie wiesz? Zostaw puste albo napisz „domyślnie”. Model zapisze założenie w `AGENT/spec/00-assumptions.md` (sekcja „Assumptions made”) i w raporcie — sprawdź je.

Wskazówki: jedno wymaganie = jedna sprawdzalna rzecz; „ładnie i szybko” nic nie znaczy dla maszyny — podaj liczbę lub przykład. To, co ocenisz tylko okiem (wygląd, odczucia), wpisz w sekcji 8 — trafi do Definition of done jako `(human)`, czyli zostanie dla Ciebie.

## Krok 2. Uruchom model budujący

Wymagania wobec modelu: dostęp do powłoki i systemu plików (np. Claude Code z Sonnet/Fable; inny agent z podobnymi uprawnieniami też się nadaje), `git`, najlepiej toolchain stosu (bez niego pominie część kontroli i uczciwie to zgłosi). Poziom rozumowania: najwyższy, jaki masz — to jedyny moment, w którym jakość planu kosztuje tokeny subskrypcji, a potem się zwraca w mniejszej liczbie zatrzymań.

Wyślij modelowi **jedną wiadomość** (podstaw ścieżki bezwzględne):

```
Przeczytaj w całości /ścieżka/do/stepladder/builder/PROMPT.md i wykonaj je.
TEMPLATE_DIR=/ścieżka/do/stepladder
PROJECT_DIR=/ścieżka/do/nowego-projektu
REQUIREMENTS_FILE=/ścieżka/do/moj-projekt-wymagania.md
```

Model pracuje samodzielnie; może zadać jedną rundę pytań blokujących — odpowiedz, jeśli zapyta.

Czego model **nie zrobi** (zakazane w prompcie): nie wypchnie niczego do gita (commituje tylko w `PROJECT_DIR`), nie użyje ani nie wypisze kluczy, nie uruchomi wykonawcy ani autopilota, **nie zatwierdzi planu** (to Twoja decyzja), nie zainstaluje narzędzi w systemie, nie zmieni szablonu.

## Krok 3. Odbierz wynik

Model kończy raportem (po polsku, jeśli pisałeś po polsku): werdykt `READY: PASS`, co zbudowano, tabela Definition of done (D-id → kroki), założenia do weta, rzeczy otwarte dla Ciebie, **lista pominiętych kontroli** i dokładne komendy na maszynę docelową. Zajrzyj w szczególności do:

- `AGENT/spec/00-assumptions.md` — założenia i Definition of done (to jest Twój kontrakt z projektem);
- `AGENT/START_SUPERVISOR.md` — migawka planu i notatki budowniczego (propozycja partii zatwierdzania, kroki trudne);
- `python AGENT/tools/flow.py report` — raport w tej samej formie, w jakiej zobaczysz go w trakcie pracy.

Jeśli czegoś nie chcesz: popraw wymagania lub napisz modelowi poprawkę (`flow amend` pozwala zmienić plan kontrolowanie, z lintem i unieważnieniem zatwierdzenia zmienionych kroków), po zmianie planu wygeneruj plik startowy ponownie: `flow ready --handoff`, commit, `flow ready`.

## Krok 4. Przygotuj maszynę docelową (raz)

Z katalogu projektu:

```
ollama create qwen3-coder-32k -f AGENT/Modelfile.qwen      # nazwa jak w flow.json → worker.model
export FLOW_SUPERVISOR_API_KEY=...                         # tryb remote: klucz nadzorcy (Windows: setx / $env:)
ollama pull gpt-oss:20b                                    # tryb one-card: model nadzorcy (+ Claude CLI w PATH)
python AGENT/tools/flow.py bench --model gpt-oss:20b       # tryb one-card: test recenzenta na tej karcie (decyzja, czy model zostaje)
python AGENT/tools/flow.py doctor --probe                  # wszystkie FAIL naprawione; zobacz też sekcję 3.1 dokumentu (strojenie Ollamy)
```

`doctor --probe` robi żywą próbę wykonawcy (czy odpowiada tool-callami, ile tok/s) i nadzorcy. Dopiero z zielonym `doctor` idź dalej.

**Tylko aplikacje okienkowe na Windows** (projekt ma scenariusze `AGENT/scenarios/*.json`): ostatnim etapem jest dowód klikalny. Raz na maszynie, na zalogowanym i odblokowanym pulpicie:

```
# FlaUI: trzy DLL w jednym katalogu, ścieżka w AGENT/flow.json → "proof": {"flaui_dir": "C:\\tools\\flaui"}   (szczegóły: AGENT/tools/proof/README.md)
python AGENT/tools/flow.py doctor                          # linia „proof driver” musi być OK
python AGENT/tools/flow.py proof --selfcheck               # PROOF: SELFCHECK PASS (aplikacja demo: poprawny scenariusz przechodzi, błędny pada i zostawia drzewo UI)
```

Sterownik PowerShell nie był uruchomiony tam, gdzie powstał szablon: jeśli `--selfcheck` nie przejdzie, to jest to usterka do naprawienia w `tools/proof/flaui_driver.ps1`, a nie problem Twojej aplikacji. Podczas testów klikanych nie dotykaj myszy ani klawiatury i nie blokuj ekranu.

## Krok 5. Uruchom nadzorcę

> Tryb `one-card`: nadzorca (lokalny model) pracuje WEWNĄTRZ autopilota i nie prowadzi rozmowy, więc to samo zdanie dajesz temu, kto obsługuje przebieg — Tobie albo agentowi w chmurze (np. Claude Code): po `flow plan-approve` uruchamia `flow start`, czeka `flow wait` i przy zatrzymaniu czyta `flow brief`. Możesz też uruchomić `flow autopilot` sam w terminalu.

W katalogu projektu uruchom CLI nadzorcy (ten, którego nazwę pliku kontekstu podałeś w sekcji 10 — `AGENTS.md`/`QWEN.md` itd. wskazują mu `START_SUPERVISOR.md`) i powiedz dokładnie:

> **Przeczytaj AGENT/START_SUPERVISOR.md i zacznij wykonywać**

Nadzorca wtedy: czyta plik, robi `flow resume` i `flow manual`, `flow doctor --probe`, `flow ready` (powtarza na Twojej maszynie bazowy build i red-checki — model budujący mógł nie mieć toolchaina), pokazuje Ci podsumowanie planu (`flow report`) i **pyta o zatwierdzenie**.

Odpowiedz:
- „tak” → `flow plan-approve` (cały plan), albo
- „zatwierdź do S05” → `flow plan-approve --through S05` (pierwsza partia; resztę zatwierdzisz po obejrzeniu wyniku — rozsądne przy pierwszym uruchomieniu nowego projektu), albo
- uwagi → nadzorca zmienia plan przez `flow amend` i pyta ponownie.

Po zatwierdzeniu nadzorca uruchamia `flow start` (autopilot w tle, odłączony od niego) i czeka na `flow wait`, które blokuje i zwraca jeden werdykt: `DONE`, `STOPPED` (z powodem), `CRASHED`, `DIED` (proces zniknął, np. `kill -9`/brak pamięci/restart), `STALLED` (żyje, ale nic się nie zmienia) albo `TIMEOUT` (zdrowy, czekaj dalej). Autopilot sam robi: wykonawca → bramki → (review przy ryzyku) → commit na krok; porażkę cofa i ponawia z notą; kończy `AUTOPILOT: DONE` albo zatrzymuje się z `AGENT/AUTOPILOT_STOP.md` (diagnoza + zalecona akcja).

## Krok 6. W trakcie pracy

| Chcesz | Zrób |
|---|---|
| zobaczyć, co się dzieje | `python AGENT/tools/flow.py watch` (stan przebiegu, krok, próba, ostatnia akcja wykonawcy, tok/s, % kontekstu, ogon logu) |
| wiedzieć na pewno, jak się skończyło | `python AGENT/tools/flow.py wait` — jeden werdykt i kod wyjścia (0 DONE, 1 STOPPED, 3 CRASHED/DIED, 4 STALLED, 5 TIMEOUT); to z niego korzysta nadzorca |
| raport z faktów | `python AGENT/tools/flow.py report` (dowód przy każdym kroku, pokrycie wymagań, niezweryfikowane, blokady, zużycie) |
| powiadomienie o zatrzymaniu/końcu | `autopilot.on_stop_cmd` / `on_done_cmd` w `flow.json` |
| zatrzymać autopilota | `flow stop` (po bieżącej próbie) albo `flow stop --kill` (od razu; zabija też wykonawcę) |
| po awarii prądu/procesu | uruchom autopilota ponownie — sam cofnie przerwaną próbę (`RECOVERY: ...`) |
| dopisać/zmienić krok | nadzorca: `flow amend --add/--replace/--drop`; zmieniony krok wymaga ponownego zatwierdzenia |

Typowe zatrzymania i co znaczą: `SPEC SUSPECT` (ten sam test, te same wartości, trzy próby: test lub wymaganie jest prawdopodobnie błędne — nadzorca porównuje je ze źródłem prawdy i poprawia, informując Ciebie), `circuit breaker` (problem jest w planie lub modelu, nie w jednym kroku), `context overflow` (krok czyta za dużo — do podziału), `invariant violated` (commit dotknął czegoś spoza kroku). Każde ma w `AGENT/AUTOPILOT_STOP.md` instrukcję; nadzorca ma w podręczniku tabelę reakcji.

Na końcu: `flow final` (pełny build, regresja, e2e, pokrycie D-ów) i raport. Pozycje `(human)` z Definition of done oceniasz Ty — raport je wymienia jako niezweryfikowane maszynowo. Nic nie jest wypychane do zdalnego repozytorium bez Twojej wyraźnej zgody (`flow release --i-understand`).

## Rozwiązywanie problemów

| Objaw | Przyczyna i działanie |
|---|---|
| `READY: FAIL ... plan lint` | model budujący nie dokończył pętli walidacji; wyślij mu wynik `flow lint` i poproś o poprawkę, nie osłabianie planu |
| `FAIL red-check ... already PASS` | test akceptacji lub wzorcowy nic nie sprawdza (przechodzi przed implementacją) — do przepisania |
| `FAIL handoff ... stale` | plan zmieniono po wygenerowaniu pliku startowego: `flow ready --handoff`, commit |
| `WARN independent verification` | krok z logiką bez Accept/Spec-tests — dodaj albo świadomie zostaw (kroki trywialne) |
| `FAIL git: uncommitted changes` | commit w `PROJECT_DIR` |
| model budujący skończył bez `READY: PASS` | poproś o dokończenie; jeśli brakuje toolchaina u niego, uruchom `flow ready` u siebie (pełny) |
| wykonawca często pada na jednym typie kroków | zobacz `flow stats`; zwykle krok jest za gruby lub brakuje wzorca w `Read` — popraw plan, nie wykonawcę |
| nadzorca czyta całe logi/diffy | przypomnij: „użyj `flow brief` / `flow digest`” (podręcznik to wymaga) |
| `PROOF: ERROR` / stop z `step=proof` (aplikacje okienkowe) | to środowisko, nie produkt: `flow doctor`, `flow proof --selfcheck`, odblokowany pulpit, `proof.flaui_dir`; potem `flow start` (nadzorca zna procedurę: `flow manual gui-proof`) |
| `PROOF SUSPECT` | scenariusz albo zakres kroku naprawczego jest zły (zły AutomationId/oczekiwana wartość, przyczyna poza plikami kroków) — decyduje nadzorca, nie wykonawca |

## Czego ten proces NIE gwarantuje

- Jakość wymagań wyznacza jakość wyniku: maszyna sprawdza zgodność z testami, które wynikają z Twoich przykładów — nie sprawdzi, czy przykłady są dobre.
- Pozycje `(human)` (wygląd, odczucia, sklepy, licencje) zostają dla Ciebie. Dowód klikalny (aplikacje okienkowe) sprawdza tylko to, co jest zapisane w scenariuszach, i tylko po stronie zachowania, nie wyglądu; sterownik FlaUI jest niezweryfikowany bez Windows.
- Cały mechanizm został zweryfikowany na atrapach modeli (604 testy, Windows 11, 14 pominiętych); prawdziwy przebieg z Qwen3-Coder i Qwen4 Max jest do potwierdzenia na Twojej maszynie — zob. `todo.md`, sekcja B2, punkt o budowniczym. Zapisz, gdzie model budujący się mylił; to wsad do poprawek `PROMPT.md`.
- `PROMPT.md` jest zwykłym tekstem: możesz go dopasować do swojego stylu pracy, ale zachowaj zakazy z sekcji 1 (sekrety, push, zatwierdzanie planu, uruchamianie wykonawcy).
