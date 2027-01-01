# Stepladder

Szablon do budowy dowolnego oprogramowania: **architekt** (silny model w chmurze) planuje, **lokalny model-wykonawca** (okno 32k) pisze kod w małych krokach, a skrypty `flow` (Python, tylko stdlib, Windows/Linux/macOS) decydują, czy krok jest zrobiony. Nadzorca (recenzje, podpowiedzi) i eskalacja (Claude CLI) są konfigurowane jednym przełącznikiem `--preset`. Pełny przepis: [STEPLADDER.md](STEPLADDER.md) (duży, ~100 KB: czytaj sekcjami).

## Najkrótsza droga: jeden prompt

1. Wypełnij [REQUIREMENTS_TEMPLATE.md](REQUIREMENTS_TEMPLATE.md) (co ma robić aplikacja, interfejs, dane, wydanie, akceptacja).
2. Skopiuj [plan_promtpt.template.md](plan_promtpt.template.md), podstaw `<katalog>` i `<plik>` z wymaganiami i daj go silnemu modelowi (Sonnet/Fable…).
3. Model czyta [agent/ARCHITECT_GUIDE.md](agent/ARCHITECT_GUIDE.md), instaluje flow, buduje plan, testy wzorcowe i `init.ps1`, i **zatrzymuje się po `INIT: PASS`** z podsumowaniem planu. Plan zatwierdzasz Ty (`flow plan-approve`), potem `flow start`.

Wariant z gotowym budowniczym (prompt + wymagania + opis procesu): [builder/README.md](builder/README.md).

## Szybki start (ręcznie)

```bash
python install.py /ścieżka/do/projektu --stack python --project Nazwa [--preset remote|one-card|strata]
# profile stosów: python, python-unittest, node, gradle, maven, dotnet, go, rust, c, c-make, php, ruby, bats, custom
cd /ścieżka/do/projektu
# edytuj AGENT/flow.json (adres i model wykonawcy/nadzorcy); klucze tylko w zmiennych środowiskowych:
export FLOW_SUPERVISOR_API_KEY=...        # Windows: setx / $env:
python AGENT/tools/flow.py doctor --probe # sprawdza silnik, modele, doradcę
python AGENT/tools/flow.py status         # co robić teraz
```

Przy `remote` i `one-card` wykonawca działa w Ollamie (`ollama create qwen3-coder-32k -f AGENT/Modelfile.qwen`, raz); przy `strata` w lokalnym silniku zgodnym z OpenAI (bez Ollamy).

Wymagania: Python ≥ 3.8, git, narzędzia stosu (pytest, dotnet, JDK, go, cargo, cmake…), silnik wykonawcy (Ollama albo silnik zgodny z OpenAI). Nadzorca: agentowy CLI z powłoką (tryb interaktywny) i/lub endpoint API zgodny z OpenAI (tryb bezgłowy). Claude CLI jest opcjonalny; w `one-card` i `strata` to eskalacja.

## Praca bez nadzoru: `supervisor.py`

`install.py` kopiuje `supervisor.py` do głównego folderu projektu. To narzędzie użytkownika na przebieg, którego nikt nie pilnuje: deterministyczny strażnik (bez własnego modelu), który co kilka minut czyta `flow status` i reaguje.

```bash
python supervisor.py 5            # zaglądaj do projektu co 5 minut
python supervisor.py 5 --dry-run  # tylko powiedz, co by zrobił
```

Wznawia martwy lub zawieszony autopilot, zatwierdza czekający plan, naprawia plan, który przestał przechodzić lint, uruchamia `flow advise Sxx --hard` na zablokowanym kroku, stosuje zmianę planu od doradcy, uruchamia `flow final`, a to, czego nie rozwiązuje żadna reguła, oddaje edytującemu agentowi CLI (sesja *ratunkowa*, której pracę sprawdza maszyna). **Uruchomienie go jest Twoją zgodą na jego zmiany planu**; nigdy nie pushuje ani nie wydaje, a zatrzymanie, o które poprosiłeś, zostaje zatrzymaniem. Pełny opis, opcje i ograniczenia: sekcja 27 w [STEPLADDER_pl.md](STEPLADDER_pl.md).

## Zawartość

| Ścieżka | Rola |
|---|---|
| `install.py` | instalacja w projekcie (`--update-tools` odświeża tylko narzędzia; nadpisuje też `AGENT/tools`, więc własne ustawienia trzymaj w `flow.json`) |
| `supervisor.py` | strażnik autopilota na przebiegi bez nadzoru, kopiowany do głównego folderu projektu (patrz wyżej) |
| `tools/flow.py`, `tools/flowlib/` | CLI i moduły (check, lint, bramki, wykonawca, autopilot, review, doradca, publish, journal, final, doctor…) |
| `tools/profiles/*.json` | profile stosów — nowy stos = nowy plik JSON |
| `tools/presets/*.json` | presety (`remote`, `one-card`, `strata`) — nakładki na `AGENT/flow.json` |
| `tools/templates/init.ps1` | szablon `init.ps1`, który `install.py` kopiuje do korzenia projektu |
| `agent/` | szablony `AGENT/`: podręczniki (SUPERVISOR, PLANNER, REVIEWER, **ARCHITECT_GUIDE**), protokół wykonawcy (START, RULES, HINTS), stan, spec, `flow.json`, `Modelfile.qwen` |
| `REQUIREMENTS_TEMPLATE.md` | szablon wymagań dla architekta |
| `plan_promtpt.template.md` | gotowy prompt jednorazowy (patrz wyżej) |
| `builder/` | budowniczy projektu: prompt + wymagania + opis procesu |
| `selftest/` | testy: rdzeń, CLI e2e, autopilot z atrapą wykonawcy, atrapa serwera LLM, presety, doradca, `init.ps1`, dziennik, publikacja; uruchamianie: `todo.md` sekcja B |
| `CHANGELOG.md` | zmiany między wersjami (co odświeżyć w istniejących projektach) |
| `todo.md` | co jest NIEZWERYFIKOWANE i do zrobienia na docelowej maszynie |

## Presety

| | `remote` (domyślny) | `one-card` | `strata` |
|---|---|---|---|
| wykonawca | lokalny coder w Ollamie | lokalny coder w Ollamie | model w silniku zgodnym z OpenAI |
| nadzorca | zdalny model (np. Qwen4 Max) lub agentowe CLI | drugi model lokalny (`gpt-oss:20b`) na tej samej karcie | ten sam model co wykonawca |
| eskalacja | domyślnie wyłączona (`escalation.enabled: false`) | Claude CLI (4. próba) | Claude CLI |
| wymiana modeli na karcie | nie | tak (`gpu.swap`, w tle) | nie (jeden silnik, jeden model) |

Wybór: `install.py --preset`, sekcja 10 wymagań dla budowniczego albo później `flow preset` (lista), `flow preset <tryb>` (podgląd), `flow preset <tryb> --apply` (zapis; potem commit). Preset zmienia tylko ustawienia nadzorcy, `gpu`, `escalation`, `reviewer` i część `autopilot`. Szczegóły i kompromisy: sekcje 4.0, 21 i 26 dokumentu.

Przepływ kroku: preflight → próby wykonawcy z kumulatywną notą `tmp/flow/Sxx-hint.md` po każdej porażce → po 3 porażkach eskalacja (Claude CLI) → niezależne bramki → review nadzorcy → commit → opcjonalny push (`autopilot.push`, domyślnie `never`) → następny krok.

## Komendy `flow`

- **stan i diagnostyka:** `status` · `doctor [--probe]` · `stats` · `watch` · `report` · `replay` · `bench` · `preset`
- **plan:** `lint` · `plan` · `plan-accept` · `plan-approve [--through Sxx]` · `amend` · `ready [--handoff]` · `split` · `red-check` · `green-check`
- **praca:** `start` · `wait` · `stop` · `run` · `step` · `autopilot` · `commit` · `check` · `gates` · `static` · `mutate` · `sizes` · `budget` · `review` · `triage` · `proof`
- **sesje nadzorcy:** `resume` · `manual` · `brief` · `digest`
- **blokady i odzyskiwanie:** `advise` · `recover` · `discard`
- **zmiana po zakończeniu:** `change`
- **dziennik i wydanie:** `issue` · `issues` · `final` · `publish` · `release --i-understand`

Opis i kontrakty wyjścia: sekcje 7, 8, 18 dokumentu; `flow <komenda> --help`.

## Mechanizmy

- **Oszczędność tokenów nadzorcy.** Nadzorca nie czyta surowych logów ani diffów: `flow brief` (porażka), `flow digest` (krok zakończony), `flow resume` + `flow manual` (nowa sesja). Review/triage modelem tylko tam, gdzie reguły nie rozstrzygają; `flow stats` pokazuje zużycie per rola, `supervisor.budget_tokens` to twardy bezpiecznik (sekcja 14).
- **Jakość i nadzór mechaniczny (2.1).** Bramki: analiza statyczna, mutacje, testy wzorcowe planisty (wykonawca ich nie zmienia), pokrycie wymagań (`Covers:` ↔ D1, D2…), niezmienniki po commicie. Autopilot: zamek jednej instancji, odzyskiwanie po awarii, bezpieczniki (`SPEC SUSPECT`).
- **Plan sprawdzany przed startem (2.9).** `flow lint` odrzuca zamrożone testy wzorcowe z mniej niż 2 asercjami na test (taki krok blokowałby się na zawsze) i ostrzega, gdy krok czyta/edytuje zbyt wiele tokenów (`limits.max_step_read_tokens`). `flow green-check Sxx --solution DIR` dowodzi, że testy da się spełnić.
- **`init.ps1` (2.8).** W korzeniu każdego projektu: jedno polecenie PowerShell sprawdza git (czyste drzewo, brak plików śledzonych, których nie ma na dysku), `doctor --probe`, `ready` i własne kontrole projektu (blok PROJECT CHECKS wypełnia architekt). Wynik `INIT: PASS|FAIL`; `.\init.ps1 -Start` startuje przebieg. `flow ready` bez niego kończy się FAIL. Nigdy nie zatwierdza planu.
- **Doradca blokerów (2.5).** Bloker (ten sam błąd po błędzie, `SPEC SUSPECT`, czerwony red-check) nie kończy przebiegu bez drugiej opinii: `flow start` pyta mocniejszy model (domyślnie Claude), dostaje pakiet `tmp/flow/Sxx-blocker.md` i odpowiada `ADVICE` (HINT / SPEC_DEFECT / ENV); do 3 rund. `escalation.models` to łańcuch modeli od najmocniejszego; gdy limit dzienny jednego się skończy, sesja przechodzi na następny. Ręcznie: `flow advise Sxx`. Pakiet zawiera fragmenty kodu i idzie do chmury dostawcy CLI.
- **Dziennik problemów (2.9).** Jeden plik `tmp/flow/flow-issues.md` (poza gitem, sekrety wycinane): próby, zatrzymania, polecenia zmieniające stan, ręczne wpisy (`flow issue "tekst"`). `flow issues` podsumowuje, `--export PLIK` zapisuje kopię do analizy przebiegu i aktualizacji szablonu. Mierniki trendu `same_fp_steps`, `time_factor` tylko notują (`breakers.advisory`).
- **Wydanie (2.9).** Binaria ZAWSZE do `./RELEASE/<nazwa>-<wersja>/` (wersja z pliku `VERSION`): `flow publish [--dry-run]`, a `flow final` robi to sam po zielonej bramie. Poprzednie wydanie zostaje, gdy publikacja się nie uda. Brak komendy publikacji w stosie = SKIP.
- **Zmiana po zakończeniu (2.6).** Opis zmiany w pliku (`CHANGES.md`: co zmienić, czego nie ruszać, po czym poznasz sukces) → `flow change CHANGES.md` → CLI planisty (`change.cmd`, w razie braku CLI eskalacji) rozpisuje kroki, testy i rozwiązanie wzorcowe, maszyna sprawdza je w kopii projektu (red-check, bramki, regresja; do 3 rund) → czytasz → `flow plan-approve` → `flow start`. Nic nie trafia do projektu bez przejścia walidacji; plan nie jest zatwierdzony za Ciebie (sekcja 24).
- **Lekcje z pracy w terenie (2.4).** Pełny ślad nieudanej próby (`tmp/flow/Sxx-attemptN-work/`), `flow recover` / `flow discard`; `flow amend --spec` dla niewykonalnych testów; z komunikatu kompilatora runner sam dokleja deklaracje typów i brakujące `using`/`import`; `DELIVERABLE MISSING`; limity dostawcy (503/429 — ponowienie, dzienny limit — `LLM_DOWN` z diagnozą). Werdykt dla każdej pozycji: sekcja 22.
- **Aplikacje okienkowe na Windows.** Ostatni etap to dowód klikalny (`flow proof`, FlaUI; sekcja 11.1, `tools/proof/README.md`); scenariusze pisze planista. Sterownik PowerShell jest niezweryfikowany bez Windows (`flow proof --selfcheck`).

## Własny stos

Skopiuj `tools/profiles/custom.json`, ustaw `test_cmd`, `results` (`junit` | `regex` | `go_json` | `exit_only`), wzorce `test_case_rx`/`assert_rx`, pliki chronione i uwagi o dialekcie. Plik wrzuć do `AGENT/profiles/` projektu (nadpisuje wbudowane) i ustaw `"stack"` w `flow.json`. Pojedyncze nadpisania bez nowego profilu: `profile_overrides` w `flow.json`.

## Uwagi

- Klucze/tokeny wyłącznie w zmiennych środowiskowych; narzędzia nigdy ich nie drukują ani nie zapisują. Wyjście `git push` jest wyciszane.
- Domyślnie nic w tym szablonie nie pushuje: `flow release --i-understand` jest jedyną drogą, a autopilot pushuje tylko po jawnym `autopilot.push` (`step|checkpoint|done`; nigdy `--force`). Wykonawca nigdy nie pushuje.
- **Co jest sprawdzone:** pełny zestaw testów (604 testy, 14 pominiętych) przechodzi na Windows 11 na atrapach: bez prawdziwych modeli wykonawcy i bez kompilatora .NET (ostatni przebieg z historii wydań na Linuksie: 521/521 w 2.9.1). Prawdziwy silnik Strata i Gemini CLI zweryfikował użytkownik na własnych projektach, ale nazwy modeli Gemini w presetach, `dotnet publish`, `init.ps1` i `Pin-Vulnerable*` w PowerShellu pozostają NIEZWERYFIKOWANE; skuteczność pierwszej próby i udział eskalacji do chmury nie były mierzone (po 10+ krokach: `flow stats`, `flow issues`). Na docelowej maszynie zacznij od `todo.md` sekcja B.

## Historia wersji

Pełna lista i instrukcje odświeżania istniejących projektów: [CHANGELOG_pl.md](CHANGELOG_pl.md).

| Wersja | Co |
|---|---|
| niewydane | `supervisor.py`, strażnik przebiegów bez nadzoru; opcjonalny blok PLAN doradcy |
| 1.0.2 | `strata` i `one-card`: doradcą i eskalacją jest Claude CLI |
| 1.0.1 | pierwsze publiczne wydanie |

Historia sprzed wydania (prywatny projekt `project_flow_template`):

| Wersja | Co |
|---|---|
| 2.9.1 | przewodnik architekta, szablon wymagań, prompt jednorazowy; ostrzeżenie lintu o zbyt dużym koszcie czytania kroku |
| 2.9.0 | dziennik problemów, bezpieczniki doradcze, brama asercji dla testów wzorcowych, publikacja do `RELEASE/` |
| 2.8.0 | `init.ps1` w korzeniu projektu |
| 2.7.x | preset `strata` (jeden silnik zgodny z OpenAI); 2.7.1: poprawki po pierwszym przebiegu na żywo |
| 2.6.1 | poprawki z zewnętrznego przeglądu statycznego (`selftest/test_review.py`) |
| 2.6 | `flow change` |
| 2.5 | doradca blokerów, łańcuch modeli |
| 2.4 | lekcje z pracy w terenie |
| 2.3 | presety `remote` / `one-card` |

## Licencja i pochodzenie

Stepladder jest udostępniony na [licencji MIT](LICENSE) (tłumaczenie poglądowe: [LICENSE_pl.md](LICENSE_pl.md)). Powstał z prywatnego projektu `project_flow_template`; jego historię streszcza [CHANGELOG_pl.md](CHANGELOG_pl.md). Każdy dokument Markdown istnieje po angielsku (nazwa bez sufiksu) i po polsku (sufiks `_pl`).

Narzędzia zewnętrzne nie są dołączone: sterownik dowodu GUI oczekuje bibliotek FlaUI (MIT), które instalujesz samodzielnie (zob. `tools/proof/README_pl.md`).
