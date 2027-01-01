# Stepladder — jak zbudować dowolny soft z lokalnym wykonawcą pod nadzorem (lokalny silnik Strata, zdalny Qwen4 Max albo drugi model lokalny)

Dokument referencyjny (dla człowieka i dla agenta nadzorującego). Operacyjne instrukcje dla modeli leżą w osobnych, krótkich plikach `AGENT/*.md` (sekcja 1) — nadzorca NIE musi czytać tego dokumentu w całości. "MUSI / NIE WOLNO" to twarde reguły. "Hipoteza" = obserwacja niepotwierdzona dowodem.

Pochodzenie: doświadczenia z dwóch wcześniejszych projektów (gra Kotlin/Compose, ~30 kroków, 300+ testów, oraz narzędzie PowerShell/.NET prowadzone autopilotem). Wersja 2 uniwersalizuje narzędzia (jeden język — Python, jedno CLI `flow`, profile stosów), zastępuje ocenę "na oko" bramkami mechanicznymi i dostosowuje przepis do nadzorcy, który jest modelem słabszym w agentowej samodzielności niż to, na czym powstał przepis (patrz 1.3).

---

## 1. Role, pliki, tryby pracy

### 1.1 Role

| Rola | Kto | Za co odpowiada |
|---|---|---|
| Użytkownik | człowiek | opisuje oczekiwania, odpowiada na JEDNĄ rundę pytań, zatwierdza plan, akceptuje wizualnie, zezwala na push |
| Nadzorca (AN) | Qwen4 Max (`remote`) albo ten sam model lokalny w osobnej roli (`strata`, sekcja 26) | rozumie, projektuje, pisze spec i plan, pisze testy akceptacyjne, recenzuje, naprawia drobiazgi, raportuje |
| Wykonawca | lokalny model z kontekstem 32k: `qwen4-35b-a3b-compact` w silniku Strata (preset `strata`, domyślny wybór) albo `qwen3-coder` w Ollamie (`remote`, `one-card`) | pisze kod i testy JEDNEGO ściśle opisanego kroku; nic poza tym |
| Doradca i eskalacja | agentowe CLI w chmurze (Claude, Gemini, Abacus.AI) albo model nadzorcy w roli "fixera" | doradza przy blokadzie (sekcja 23) i przejmuje krok, gdy wykonawca nie poradził sobie mimo rad |
| Recenzent | model nadzorcy albo zewnętrzny CLI (opcja) | druga para oczu na plik; nie dowód poprawności |
| Bramki | skrypty `flow` | decydują: kompilator, testy, limity, pliki chronione, strażnik, regresja |

Zasada nadrzędna: **decydują kompilator, testy i skrypty, nie deklaracje modelu** — dotyczy też nadzorcy. Każdy krok kończy się maszynowo sprawdzalnym wynikiem (`RESULT: PASS`, `GATES: PASS`).

### 1.2 Który plik czyta kto

| Plik (w `AGENT/`) | Czyta | Treść |
|---|---|---|
| `SUPERVISOR.md` | nadzorca | podręcznik operacyjny: komendy, fazy, procedura blokady, raportowanie |
| `PLANNER.md` | nadzorca, `flow plan` | szablon kroku, reguły rozmiaru i kolejności, antywzorce |
| `REVIEWER.md` | nadzorca | lista kontrolna własnego review |
| `START.md`, `RULES.md`, `HINTS.md` | wykonawca (każda sesja) | protokół workera, twarde zasady + reguły stosu, krótkie "nie rób X" po awariach |
| `spec/00-assumptions.md`, `spec/01-architecture.md` | nadzorca; wykonawca tylko gdy krok wskazuje | założenia, definicja ukończenia, stos, warstwy |
| `STEPS.md` | nadzorca, runner | indeks `[ ]/[x]` + sekcje kroków |
| `STATE.md`, `LOG.md` | wszyscy (generowane przez narzędzia) | stan, jedna linia na krok |
| `DEVIATIONS.md` | nadzorca | świadome odstępstwa od specyfikacji |
| `flow.json` | narzędzia | cała konfiguracja (sekcja 4.2) |
| `acceptance/` | bramki | testy akceptacyjne pisane przez AN, tylko do odczytu dla wykonawcy |

W katalogu głównym projektu `install.py` zakłada `AGENTS.md` i `QWEN.md` (te same 12 linii) — agentowy CLI nadzorcy załaduje je sam i trafi na `AGENT/SUPERVISOR.md`. Jeśli Twój CLI używa innej nazwy pliku kontekstu, skopiuj go.

### 1.3 Nadzorca = Qwen4 Max: konsekwencje projektowe

Model nadzorcy jest silny w osądzie, ale należy zakładać mniejszą niż u najlepszych modeli agentowych samodzielność w długich, wieloetapowych procedurach. Dlatego przepis przerzuca na maszynę wszystko, co da się sprawdzić mechanicznie:

1. **Wskaźnik fazy zamiast pamięci procedury.** `flow status` wypisuje fazę (REQUIREMENTS → ARCHITECTURE → PLANNING → PLAN_REVIEW → EXECUTING → FINAL → DONE / BLOCKED), plik do przeczytania i następną komendę. Nadzorca wykonuje i ponawia `status`.
2. **Plan jest lintowany.** `flow lint` odrzuca kroki niezgodne z szablonem (brak pól, > 5 plików, brak plików testowych, brak liczb w testach, komenda wołająca narzędzie wprost, token strażnika spoza opisu testów, zależność w przód, nieistniejący plik w Read, zbyt duży plik bez `replace_in_file`, przekroczony budżet kontekstu). Nadzorca poprawia aż do `LINT: PASS`.
3. **Wyjścia modelu są walidowane.** Plan, podział kroku i review przechodzą przez lint/weryfikację cytowań, a przy błędach dostają dokładną listę usterek (maks. 2 rundy). Potem: decyzja człowieka — nigdy ciche przyjęcie.
4. **Człowiek zatwierdza plan** (`flow plan-approve`); autopilot bez zatwierdzenia nie startuje.
5. **Wszystko, co dotyka plików, ma bramkę:** nadzorca nie "uważa", że krok jest dobry — `flow gates` mówi `GATES: PASS`.

Dwa tryby użycia nadzorcy (wybierz jeden albo mieszaj):

- **Interaktywny (agentowy CLI)** — Qwen4 Max działa w CLI z dostępem do powłoki (np. Qwen Code), czyta `AGENTS.md`/`QWEN.md` → `SUPERVISOR.md`, woła `flow ...`. Nic więcej nie trzeba konfigurować.
- **Bezgłowy (API)** — `flow.json → supervisor` wskazuje endpoint zgodny z OpenAI (`base_url`, `model`, `api_key_env`) albo komendę CLI. Wtedy `flow plan`, `flow split`, `flow review`, triage nót i eskalacja działają bez człowieka, a `flow autopilot` prowadzi kroki w nocy. Klucz API wyłącznie ze zmiennej środowiskowej (nazwa w `api_key_env`), nigdy w plikach.

Ta sekcja opisuje tryb `remote`. W trybie `strata` (v2.7, `--preset strata`) jeden lokalny silnik zgodny z OpenAI trzyma jeden model, który pełni obie role (wykonawca i nadzorca, każda z własnym, świeżym kontekstem) — patrz sekcja 26. W trybie `one-card` (v2.3, `--preset one-card`) nadzorca to drugi model LOKALNY w Ollamie na tej samej karcie — patrz sekcja 21; wybór trybu: sekcja 4.0.

Nazwa modelu i adres endpointu Qwen4 Max zależą od Twojego dostawcy — wpisz je w `AGENT/flow.json` (`supervisor.model`, `supervisor.base_url`); `flow doctor` sprawdzi łączność i obecność klucza (nie drukuje wartości).

---

## 2. Co wykonawca potrafi, a czego nie (kalibracja)

Potrafi dobrze: czyste funkcje/klasy wg precyzyjnej sygnatury i listy przypadków; magazyny plików, parsery, formatery; typowe ekrany z jasnym opisem; mechaniczne rozszerzenia wzorca ("zrób jak w X, dla Y").

Potrafi słabo: odkrywać zasady z dużego kodu (32k = realnie ~20k użytecznych tokenów po historii narzędzi); spójność zmian w wielu plikach; dobór bibliotek/API/wersji z pamięci (halucynuje nazwy, wersje, pluginy); wykrycie, że jego test jest trywialny albo że "naprawia" test zamiast kodu; granie/ocena produktu jak człowiek (w playtestach gry odrzucał 51–71% własnych komend — hipoteza słabego rozumienia, nie dowód balansu); długie sesje (po ~90 turach "turn limit" i zapętlenia).

Wniosek: wykonawca jest robotnikiem do małych, w pełni opisanych kroków. Wszystko, co wymaga osądu, należy do nadzorcy.

---

## 3. Konfiguracja wykonawcy (Strata; Ollama jako alternatywa)

Dwa silniki, ten sam wykonawca i te same limity. Wybór robi preset (sekcja 4.0):

- **Strata (preset `strata`, zalecany):** jeden lokalny silnik zgodny z OpenAI (`worker.backend = "openai"`), adres `http://127.0.0.1:8080/v1`, model `qwen4-35b-a3b-compact` wczytany na stałe (`strata launch --preset Qwen4-Compact-32K`), okno 32K. Ten sam model obsługuje rolę nadzorcy (`supervisor.base_url` i `supervisor.model` takie same jak u wykonawcy), więc między fazami nic się nie przeładowuje, a `gpu.swap` jest wyłączone. Silnik musi odpowiadać na `/models` i na chat completions Z wywołaniami narzędzi — sprawdza to `flow doctor --probe`. Limity odpowiedzi: `worker.max_tokens` 12288, `supervisor.max_tokens` 16384; silnik ma skracać `max_tokens`, który nie mieści się w oknie (Strata robi to sama; serwer typu llama.cpp odpowiada HTTP 400 — wtedy obniż obie wartości). Odpowiedź uciętą na limicie wykonawca odrzuca i prosi o krótszy ruch. Klucz API niepotrzebny na pętli zwrotnej; jeśli silnik go wymaga, w `api_key_env` wpisz NAZWĘ zmiennej. Inny host, port albo tunel: zmień `worker.base_url` I `supervisor.base_url` (te same wartości). Pomiary, rozumowanie (`reasoning_effort`), cache promptu: sekcja 26.
- **Ollama (presety `remote` i `one-card`):** własny model z kontekstem 32k: `ollama create qwen3-coder-32k -f AGENT/Modelfile.qwen` (treść w `agent/Modelfile.qwen`: `num_ctx 32768`, `temperature 0.2`, `top_p 0.9`, `top_k 20`, `repeat_penalty 1.05`). Adres `http://127.0.0.1:11434` (NIE `localhost` — na Windows bywa wolny/IPv6). Endpoint `/api/chat` z `tools`, `stream:false`. Inne serwery zgodne z OpenAI (vLLM, LM Studio, llama.cpp) obsługuje backend `openai` — `worker.backend`. Strojenie: sekcja 3.1.

Wspólne dla obu silników:

- Jeden krok = jedna NOWA rozmowa. Historia narzędzi przycinana (budżet `hist_tokens` 23k z 32k; starsze wyniki → placeholder; zapis zawierający placeholder jest odrzucany). Wyniki narzędzi przycinane do głowy+ogona.
- Limity sprawdzone w praktyce (konfigurowalne w `flow.json → worker`): 90 tur na krok, 4 nieudane weryfikacje, 90 min na krok, `keep_awake` na Windows, bez stdin. Nowe w v2: wykrywanie pętli (to samo wywołanie bez zmiany stanu), przerwanie przy tym samym błędzie `same_fail_limit` razy (status `STUCK`), podpowiedź po 12 odczytach bez zapisu.
- Podczas pracy wykonawcy NIE uruchamiaj własnych buildów w tym projekcie ani drugiego ciężkiego modelu (blokada katalogu build, VRAM). `flow check` bierze wspólny zamek `tmp/flow/build.lock`, więc równoległe wywołania czekają, zamiast się gryźć.
- Zapisy plików: EOL/BOM wg reguł (`eol_rules`: `.ps1` CRLF+BOM, `.bat/.cmd/.sln` CRLF; istniejący plik zachowuje swój EOL; reszta LF).
- Powłoka narzędzia `run_command`: systemowa; na Windows można wymusić `worker.shell = "powershell"`. Testy/build wykonawca woła WYŁĄCZNIE narzędziem `check` (nie ma dialektów do mylenia — wiersz z tabeli awarii v1 o PS 5.1 znika).
- Środowisko dla `run_command` jest oczyszczone z sekretów (`*KEY*`, `*TOKEN*`, `*SECRET*`, `*PASSW*`, `SSH_AUTH_SOCK`…). Blokady komend (git, rm -r, sieć, instalatory, systemctl, sudo, reg…) to obrona warstwowa, NIE piaskownica. Opcjonalna druga ściana: `worker.sandbox = "bwrap"` (Linux: system tylko do odczytu, zapis tylko w katalogu projektu i prywatnym `/tmp`, bez sieci) albo `"docker"` (`worker.sandbox_image` = obraz z narzędziami stosu, bez sieci, projekt zamontowany w `/work`); `worker.sandbox_args` dodaje flagi. Piaskownica obejmuje tylko `run_command` wykonawcy — `check` i bramki zawsze działają na hoście, bo to one decydują o PASS. `flow doctor` sprawdza obecność programu. Zachowanie `bwrap` (tylko-do-odczytu, brak sieci, zapis w projekcie) sprawdza test na prawdziwym `bwrap`; `docker` sprawdzono tylko na poziomie argumentów polecenia.

### 3.1 Strojenie Ollamy (tylko `remote`/`one-card`; RTX 3080 10 GB, 64 GB RAM) — wskazówki zależne od wersji, DO ZWERYFIKOWANIA

`qwen3-coder` (wariant 30B MoE, ~19 GB po kwantyzacji Q4) NIE mieści się w 10 GB VRAM: część warstw zostaje na CPU/RAM. To działa, ale prędkość zależy od podziału GPU/CPU, więc mierz, nie zgaduj: `flow doctor` pokazuje z `/api/ps` udział GPU i faktycznie załadowany kontekst (WARN, gdy Ollama załadowała mniej niż `worker.num_ctx`), a `flow doctor --probe` drukuje tok/s.
- Zmienne środowiskowe SERWERA Ollama (ustaw przed `ollama serve`, nie w `flow.json`): `OLLAMA_FLASH_ATTENTION=1` (mniej pamięci na uwagę), `OLLAMA_KV_CACHE_TYPE=q8_0` (pamięć podręczna KV o połowę mniejsza; wpływ na jakość zwykle mały — sprawdź na kilku krokach), `OLLAMA_NUM_PARALLEL=1` (każdy równoległy slot mnoży pamięć kontekstu), `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_KEEP_ALIVE=1h` lub `-1` (ponowne ładowanie ~19 GB między krokami kosztuje dziesiątki sekund).
- Szacunek pamięci KV dla 32k kontekstu (z architektury modelu: ~48 warstw, 4 głowy KV po 128; DO POTWIERDZENIA `ollama ps`): ok. 3 GB w f16, ok. 1,5 GB w q8_0. Każdy wolny GB VRAM = więcej warstw modelu na GPU = szybciej.
- `ollama ps` ma pokazywać `100% GPU` albo sensowny podział (np. `60%/40% CPU/GPU`); `0% GPU` oznacza, że karta nie jest używana (sterownik, `CUDA_VISIBLE_DEVICES`). Wątki CPU: zwykle domyślnie fizyczne rdzenie (5900X: 12) — nie zwiększaj do 24.
- Nie rób niczego innego na GPU w czasie pracy (przeglądarka z akceleracją, drugi model): każdy zajęty GB to wolniejszy wykonawca.
- Kontrola jakości: kolejność prób i seed/temperatura wykonawcy zmieniają się per próba (`FLOW_ATTEMPT`), digest modelu (`/api/tags`) trafia do rekordu próby — po aktualizacji modelu wiesz, od którego kroku zmieniło się zachowanie.
- Jeśli `prompt_eval_count` z Ollamy zaniżałby liczbę tokenów przy ponownym użyciu pamięci podręcznej promptu, strażnik kontekstu będzie ostrożniejszy niż trzeba, ale nie zawiedzie w groźną stronę (do sprawdzenia na docelowej maszynie, `todo.md`).

---

## 4. Instalacja i struktura

```
python install.py <katalog-projektu> --stack <profil> [--project Nazwa] [--preset remote|one-card|strata]
```
Tworzy `AGENT/` (tools, podręczniki, flow.json, szablony spec), `AGENTS.md` + `QWEN.md`, wpisy `.gitignore`, `git init` (jeśli trzeba). Istniejące pliki zostają (`--force` nadpisuje; `--update-tools` odświeża tylko `AGENT/tools/`). Potem: `python AGENT/tools/flow.py doctor`.

```
projekt/
  AGENTS.md QWEN.md          wskaźnik na podręcznik nadzorcy
  AGENT/
    SUPERVISOR.md PLANNER.md REVIEWER.md     (nadzorca)
    START.md RULES.md HINTS.md               (wykonawca)
    STEPS.md STATE.md LOG.md DEVIATIONS.md   (plan i stan)
    flow.json  Modelfile.qwen  PLAN_APPROVED  DONE  STOP  AUTOPILOT_STOP.md
    spec/        00-assumptions.md 01-architecture.md + spec funkcjonalna w małych plikach
    acceptance/  testy akceptacyjne AN (tylko do odczytu dla wykonawcy)
    profiles/    (opcjonalnie) własne/nadpisane profile stosów
    tools/       flow.py flowlib/*.py profiles/*.json   (PROTECTED)
  tmp/flow/      logi prób, noty, review, heartbeat, junit (poza gitem)
  src/ tests/ docs/
```

### 4.1 Profile stosów

`tools/profiles/<stos>.json` opisuje wszystko, co zależy od języka: autodetekcja plików, komenda testów/builda, mapowanie filtra, sposób liczenia testów (`junit` / `regex` / `go_json` / `exit_only`), wzorce testów i asercji dla bramki jakości testów, atrapy (`assert True`), pominięcia, pliki chronione (np. `*.csproj`, `go.mod`, `package.json`), wzorce ryzyka, uwagi o dialekcie dla wykonawcy i recenzenta, reguły dopisywane do `RULES.md`.

Dostępne: `python` (pytest), `python-unittest`, `node` (node:test), `gradle` (Kotlin/Java/Android), `maven`, `dotnet`, `go`, `rust`, `c` (CMake/ctest), `c-make` (kontrakt `TESTS: n FAILED: m`), `php` (PHPUnit), `ruby` (RSpec), `bats` (skrypty bash, TAP), `custom`. Parser `regex` umie też zliczać linie: wzorce `COUNT_FAILED:<regex>` / `COUNT_SKIPPED:<regex>`. Nowy stos = skopiuj `custom.json`, wypełnij, uruchom `doctor` i mini-projekt (1 test zielony + 1 czerwony + 0 testów).

### 4.0 Przełącznik trybu nadzorcy: presety (`strata` | `remote` | `one-card`)

Szablon ma trzy tryby pracy, wybierane jednym parametrem — przy instalacji (`install.py --preset`) albo później w gotowym projekcie (`flow preset`):

| | `strata` (zalecany, v2.7) | `remote` | `one-card` |
|---|---|---|---|
| silnik wykonawcy | Strata (OpenAI-compatible, `127.0.0.1:8080/v1`), `qwen4-35b-a3b-compact`, 32K | Ollama (`qwen3-coder-32k`) | Ollama (`qwen3-coder-32k`) |
| nadzorca | TEN SAM model lokalny w osobnej roli (świeży kontekst, własne ustawienia); bez wymiany modeli | silny model zdalny (np. Qwen4 Max przez API zgodne z OpenAI) lub agentowe CLI | drugi model LOKALNY (`gpt-oss:20b`) w tej samej Ollamie, wymieniany z wykonawcą na jednej karcie |
| kto prowadzi obieg | autopilot; człowiek lub agent startuje, obserwuje i obsługuje zatrzymania | nadzorca-agent (interaktywnie lub `flow start`/`wait`) | autopilot; człowiek lub agent w chmurze startuje, obserwuje i obsługuje zatrzymania |
| doradca i eskalacja | agentowe CLI w chmurze (domyślnie Claude; w projektach także Gemini z łańcuchem modeli albo Abacus.AI): rady przy blokadzie (sekcja 23) i ostatnie próby kroku; `advisor.required` | domyślnie wyłączone (`escalation.enabled: false`); po włączeniu model nadzorcy z narzędziami (rola `escalation`) albo agentowe CLI | Claude CLI (zewnętrzny agent edytujący drzewo) jako czwarta próba |
| review | przed każdym commitem, blokujące (recenzent = model wykonawcy, więc słabszy; niezależną warstwą jest doradca w chmurze) | wg `reviewer.when` (domyślnie przy ryzyku) | przed każdym commitem (lokalny model jest słabszy) |
| koszt/wymagania | brak kosztu API modelu lokalnego; działający silnik Strata z modelem i agentowe CLI w PATH; Ollama niepotrzebna | klucz API, sieć; plan i review są mocne | brak kosztu API; potrzeba `ollama pull gpt-oss:20b` (~13 GB) i Claude CLI; recenzent słabszy — mierz `flow bench` |
| kiedy wybrać | jeden mocny model lokalny na stałe w pamięci, praca bez człowieka w pętli | gdy masz dostęp do mocnego modelu i zależy Ci na jakości planu/review | gdy nie chcesz zależeć od zdalnego modelu, a karta nie mieści dwóch modeli naraz |

Preset to nakładka na `AGENT/flow.json` (`tools/presets/<tryb>.json`): obejmuje tylko `supervisor`, `gpu`, `escalation`, `reviewer` i część `autopilot` (`attempt_plan`, `auto_split`, `spec_suspect_attempts`, `llm_triage`, `push`, `push_remote`); stos, wykonawca, `writable`, punkty kontrolne, `runner_cmd`, `on_stop_cmd` zostają nietknięte. Wszystkie presety pokrywają te same klucze (`null` = usuń, wróć do domyślnej), więc przełączenie w obie strony niczego nie zostawia po tamtym trybie (test `test_presets.py`).

- `python install.py <projekt> --stack <profil> --preset strata` (albo `one-card`, `remote`) — nowy projekt (bez `--preset`: `remote`, jak w wersji 2.2; instalator to głośno mówi). Istniejący `AGENT/flow.json` instalator nie nadpisuje (chyba że `--force`).
- `flow preset` — lista i bieżący tryb; `flow preset one-card` — PODGLĄD zmian (nic nie zapisuje); `flow preset one-card --apply` — zapis (odmawia, gdy autopilot działa; potem commit, bo autopilot wymaga czystego drzewa). Bieżący tryb widać w `flow doctor` (`OK preset: ...`; `custom`, gdy konfiguracja nie pasuje do żadnego — np. nadzorca lokalny na CPU, świadomie).
- Po przełączeniu sprawdź endpoint i model nadzorcy w podglądzie — to jedyne wartości, które wymagają Twojej decyzji (`remote` wraca z pustym `base_url`).
- Wybór trybu przekazujesz architektowi w `builder/REQUIREMENTS.md` (sekcja 10, „Tryb nadzorcy”); architekt instaluje projekt z odpowiednim `--preset` i dopasowuje konfigurację (`builder/PROMPT.md`).

### 4.2 Konfiguracja `flow.json` (najważniejsze klucze)

| Klucz | Znaczenie |
|---|---|
| `stack` | profil albo `auto` (autodetekcja po plikach) |
| `limits` | `max_file_lines` 200, `max_func_lines` 40 (Python), `max_files_per_step` 5, `big_file_lines` 400, `by_ext` (np. `{".ps1": 120}` — dla PowerShell 40–80 linii na plik), `min/max_tests_per_step` 3/8 |
| `writable`, `protected`, `strict_files` | gdzie wolno pisać; co chronione; czy wykonawca może pisać TYLKO pliki z `Files` kroku (domyślnie tak) |
| `forbidden` | `[{"path": "regex ścieżki", "text": "regex treści", "msg": "…"}]` — zakazane importy warstw itp. |
| `check` | nadpisania `test_cmd`, `build_cmd`, `timeout_sec` |
| `worker`, `escalation`, `supervisor`, `reviewer` | modele i limity (sekcje 3, 1.3, 8) |
| `autopilot` | `attempt_plan`, `require_plan_approval`, `red_check`, `auto_split`, `auto_hints`, `review`, `llm_triage` (`auto`: model tylko dla klas awarii, których reguły nie tłumaczą; `always`/`never`) |
| `reviewer.when` | `risk` (domyślnie: review modelem tylko gdy digest zgłasza ATTENTION — eskalacja, >1 próba, RISK, duża zmiana `risk_added_lines` 80, usuwanie `risk_removed_lines` 15, >`risk_files` 4 plików, punkt kontrolny, `refactor`/`ui`), `always`, `never` |
| `supervisor.budget_tokens` | twardy limit tokenów nadzorcy dla wywołań bezgłowych (0 = brak); po wyczerpaniu `LLMError`, autopilot degraduje się (review/triage/split pomijane) |
| `limits.strict_cases` | `true` (domyślnie): przypadek testowy bez oczekiwanej wartości = błąd lintu (nie ostrzeżenie) |
| `worker.sandbox`, `sandbox_image`, `sandbox_args` | `none` (domyślnie) \| `bwrap` \| `docker` — izolacja `run_command` wykonawcy (sekcja 3) |
| `gates.flaky_retries` | 1: liczba powtórek testu, który padł jak flaky (testy ruszyły, część padła; błąd budowy i zero testów nigdy nie są flaky); przeszedł przy powtórce = `RISK: flaky` + `tmp/flow/flaky.log` (0 = wyłącz; przy zimnym sprzęcie/sterowniku 3) |
| `autopilot.retry_from` | `"clean"` (domyślnie: każda próba startuje od czystego drzewa) \| `"previous"` (eksperyment, sekcja 22: kolejna próba LOKALNEGO wykonawcy dostaje pliki nieudanej próby i naprawia je na miejscu; nigdy przed eskalacją ani po ostatniej próbie) |
| `worker.inject_context`, `worker.inject_chars` | `true` / 1100: wynik nieudanego `check` dostaje fakty z kodu (deklaracja typu, brakujący `using`/`import`, prawdziwe publiczne człony typu, remedium z `output_hints` profilu); ten sam tekst nie wraca w trzech kolejnych `check` |
| `escalation.quota_retries`, `quota_wait_sec` | 2 / 75: ile razy i po jakim czasie powtórzyć sesję agenta CLI po przejściowym limicie dostawcy (503 / 429 na minutę); wyczerpany limit dzienny nie jest powtarzany: sesja kończy się `LLM_DOWN` i autopilot zatrzymuje się z diagnozą |
| `invariants.generated_dirs` | lista nazw katalogów wygenerowanych (poza wbudowanymi `obj`, `bin`, `node_modules`, `target`, ...), które niezmiennik "źródła ignorowane przez git" pomija |
| `mutation` | `mode`: `auto` (z profilu: `warn` dla python/node/ruby/php, `off` dla stosów kompilowanych) \| `off` \| `warn` \| `fail`; `max_mutants` 12, `max_seconds` 240, `min_score` 0.6, `min_valid` 5, `ops` (własne mutacje regex) |
| `autopilot.invariants`, `spec_suspect_attempts` | kontrola po commicie (true) i liczba prób z tą samą parą asercji, po której `SPEC SUSPECT` zatrzymuje autopilota (3) |
| `autopilot.on_stop_cmd`, `on_done_cmd` | polecenie (lista argv) wywoływane przy zatrzymaniu/zakończeniu; zmienne `FLOW_EVENT`, `FLOW_STEP`, `FLOW_REASON`; błąd powiadamiacza niczego nie zmienia |
| `watch` | `stall_sec` (0 = automatycznie: najdłuższy limit żądania/testu + 180 s), `stall_confirm_sec` 20, `wait_sec` 300 (domyślny czas blokowania `flow wait`; dopasuj do limitu wywołania narzędzia w CLI nadzorcy), `poll_sec` 2 |
| `proof` | dowód GUI (sekcja 11.1): `mode` `auto`\|`off`, `driver` (argv; puste = wbudowany FlaUI/PowerShell), `prepare` (komendy budujące aplikację przed scenariuszami), `flaui_dir`, `scenario_timeout_sec` 180, `retries` 1, `auto_fix` true, `max_fix_steps` 4, `suspect_after` 2, `kill_stray` true |
| `breakers` | bezpieczniki seryjne: `escalation_streak`, `avg_attempts`, `same_fp_steps`, `time_factor`, `min_steps`, `enabled` — zatrzymują autopilota, gdy problemem jest plan/konfiguracja, a nie pojedynczy krok |
| `checkpoints` | `every` N kroków i/lub `ids` — pełny build+release+e2e przy punkcie kontrolnym |
| `step_requires` | `[{"step":"S42","file":"AGENT/spec/08.md","regex":"^STATUS: VERIFIED","message":"…"}]` — bramka "krok czeka na weryfikację na żywo" |
| `gates.secrets.values_from` | skan repo pod kątem znanej wartości sekretu z pliku referencyjnego (wypisuje tylko nazwę pliku) |
| `verify.e2e`, `verify.final` | komendy e2e/końcowe (punkty kontrolne, `flow final`) |
| `release` | plik wersji, schemat (`semver`/`minor2`), artefakt, nazwa |

---

## 5. Fazy projektu (każdą wskazuje `flow status`)

**A. Wymagania (REQUIREMENTS).** Nadzorca czyta opis, wypisuje założenia, zadaje JEDNĄ serię pytań o blokujące niewiadome (platforma, źródło prawdy, ograniczenia prawne/sklepowe, język UI, urządzenie). Resztę zakłada i zapisuje w `spec/00-assumptions.md`, razem z mierzalną definicją ukończenia. Identyfikuje ŹRÓDŁO PRAWDY; gdy go brak, sam pisze spec i dane — wykonawca nie wymyśla stałych.

**B. Architektura (ARCHITECTURE).** Minimalny stos, zamrożone wersje i zamknięta lista bibliotek; warstwy (czysta logika bez zależności od platformy, cienkie UI); stan niezmienny, funkcje czyste, losowość i czas przez interfejsy; dane w plikach zasobów generowanych i walidowanych skryptem. Szkielet z jednym zielonym testem (baseline `flow check` = PASS, commit) i pierwszy wzorzec (klasa + test + loader), który kroki wskazują w `Read`.

**C. Plan (PLANNING → PLAN_REVIEW).** Plan wg `PLANNER.md`: kolejność od liści (dane → model → silnik → magazyny → view-model → ekrany → integracja → polish). `flow lint` do `PASS`. Opcjonalnie `flow plan` (szkic modelem: najpierw zarys, potem jeden krok na wywołanie, naprawa wg lintu) → `STEPS.draft.md` → ręczna poprawa → `flow plan-accept`. Podsumowanie dla użytkownika i `flow plan-approve` po jego zgodzie.

**D. Wykonanie (EXECUTING).** Sekcja 7.

**E. Weryfikacja produktu (FINAL).** Testy jednostkowe nie wystarczą: scenariusze e2e/playtest (sekcja 10), UI na urządzeniu (sekcja 11), akceptacja człowieka na końcu etapu. `flow final` sprawdza to, co mechaniczne, i zapisuje `AGENT/DONE`.

**F. Wydanie.** Sekcja 12.

---

## 6. Krok: szablon, rozmiar, lint

Szablon (pola po angielsku; polskie nazwy z v1 są akceptowane — `Cel/Czytaj/Pliki/Nie ruszaj/Testy/Kryteria sukcesu/Komenda/Strażnik`):

```
- [ ] S07 Tytuł                      <- indeks

## S07 Tytuł
Kind: code | ui | data | refactor | doc | spike
Goal: jedno zdanie
Depends: S03, S05
Read: `ścieżka/wzorca`, `AGENT/spec/02-reguly.md`
Files: `src/x.py` (new), `tests/test_x.py` (new)
Touch-not: `src/y.py`
Tests: numerowane przypadki z KONKRETNYMI wartościami (policzonymi przez AN)
Success: PASS, tests >= N
Command: `flow check --filter tests/test_x.py`
Guard: `tokeny` które MUSZĄ być w źródle testów
Accept: `python AGENT/acceptance/S07.py`
Spec-tests: `tests/test_x_spec.py`   (testy planisty z AGENT/spec-tests/S07/, tylko do odczytu, sekcja 22)
Covers: D3, D4               (pozycje Definition of done, które krok realizuje)
Allow-test-change: yes     (tylko gdy krok świadomie zmienia istniejące testy)
```

Reguły: jedno zdanie celu; zero niejednoznaczności; wzorzec wskazany z nazwy pliku (kopiowanie > abstrakcja); wartości liczone przez AN ze źródła prawdy; `Read` ogranicza kontekst; zmiana dużego pliku (> 400 linii) MUSI nakazać `replace_in_file`; krok zależy tylko od plików i `STATE.md`.

Rozmiar (kalibracja z doświadczenia): plik ≤ 200 linii, funkcja ≤ 40; krok ≤ 5 plików, 3–8 przypadków, jedna odpowiedzialność; zdrowy krok = 15–40 tur, > 60 tur = za duży → dziel. Ekrany: jeden ekran na krok, logika w ViewModelu/czystych funkcjach. Klasy-bogi (> ~400 linii): najpierw krok `refactor` dzielący plik. Skrypty .ps1: limit 40–80 linii na plik (model gubi się > ~120): `limits.by_ext`. Gdy krok 2× wpada w blokadę — nie powiększaj limitów, podziel krok (`flow split`) albo zrób sam.

Lint pilnuje tego mechanicznie (sekcja 1.3 pkt 2). Procesy w tle giną przy zerwaniu sesji klienta — po wznowieniu sprawdź, czy autopilot żyje (`flow status` pokazuje heartbeat); logi prób są numerowane (`tmp/flow/<krok>-attemptN.log`).

---

## 7. Pętla wykonania

### 7.0 Jak realizowany jest jeden krok — od opisu do zamknięcia

**Skąd jest opis kroku.** Wymagania użytkownika (`builder/REQUIREMENTS.md`, plik wymagań) → nadzorca/architekt zapisuje założenia i mierzalną Definition of done (pozycje `D1`, `D2`…) w `AGENT/spec/00-assumptions.md` oraz architekturę w `spec/01-architecture.md` → planista rozpisuje plan w `AGENT/STEPS.md`: indeks `- [ ] Sxx` i jedna sekcja `## Sxx` na krok wg szablonu z sekcji 6. Sekcja kroku JEST zleceniem dla wykonawcy: `Goal` (co), `Files` (jedyne pliki, które wolno zmienić), `Touch-not`, `Read` (wzorce i pliki spec, które dostanie), `Tests` (przypadki z konkretnymi wartościami policzonymi przez planistę), `Success` (`PASS, tests >= N`), `Command`, `Guard`, `Accept`, `Spec-tests`, `Covers` (które pozycje DoD krok realizuje). `flow lint` pilnuje szablonu, rozmiarów i pokrycia DoD; człowiek zatwierdza plan (`flow plan-approve`, można do kroku: `--through Sxx`). Po zatwierdzeniu krok zmienia się tylko przez `flow amend` (osobny commit `STEPS.md`, bo `AGENT/` jest chronione bramką).

**Warunki startu (preflight).** Plan przechodzi lint i jest zatwierdzony; kroki z `Depends` są zrobione (`[x]`); spełnione `step_requires`; endpoint wykonawcy odpowiada; repo ma commit i CZYSTE drzewo (wszystko, co niezacommitowane, zatrzymuje autopilota — „dirty tree”); baseline `flow check` = PASS (wcześniejsze kroki są zielone); **red-check**: testy akceptacyjne (`Accept`) i testy planisty (`Spec-tests`) muszą FAILować PRZED krokiem — inaczej nie sprawdzają niczego nowego. Testy planisty są na czas red-checku kopiowane do drzewa i potem dokładnie przywracane (`specs.snapshot/restore`). Red-check „pusty” (zero testów, filtr nic nie znalazł): STOP albo, przy `autopilot.vacuous_red_check: "run"`, WARN i krok rusza, a po zaliczeniu w logu zostaje linia `RISK`.

**Skąd są testy i asercje.** Krok ma do trzech źródeł testów, od najmniej do najbardziej niezależnego:

1. **Testy wykonawcy** — wykonawca pisze je sam w plikach z `Files`, z przypadków z pola `Tests` (konkretne wejścia i oczekiwane wartości z opisu — nie wymyśla stałych). Muszą zawierać tokeny z `Guard` (dowód, że test dotyczy tego, co trzeba).
2. **Testy planisty (`Spec-tests`)** — napisane jako kod przed krokiem (`AGENT/spec-tests/Sxx/<ścieżka w projekcie>`), przed próbą kopiowane do projektu, dla wykonawcy TYLKO DO ODCZYTU (zmianę wykrywa porównanie ze źródłem). Wykonawca czyta je najpierw i pisze kod, który je zalicza.
3. **Testy akceptacyjne (`Accept`)** — skrypty nadzorcy w `AGENT/acceptance/`, uruchamiane tylko przez bramki.

Reguły asercji (bramka `testgate`, z profilu stosu): co najmniej 2 asercje na test (liczone na plik: asercji ≥ 2 × testów), żadnych atrap (`assert True`, `Assert.True(true)`), żadnych pominiętych testów, liczba wykonanych testów ≥ `Success: tests >= N` (`limits.min/max_tests_per_step`); test, który nic nie sprawdza, nie zalicza kroku. Testy z wcześniejszych kroków są nietykalne, chyba że krok ma `Allow-test-change: yes`. Tryb `mutation` (sekcja 8) psuje kod kroku i sprawdza, czy testy to zauważą.

**Przebieg jednej próby.**

1. **Sesja wykonawcy** (nowa rozmowa): prompt systemowy = reguły runnera + `AGENT/RULES.md`, `START.md`, `HINTS.md`; prompt kroku = cała sekcja `## Sxx` z `STEPS.md`, lista `Spec-tests`, treść plików spec z `Read` (w limicie `max_spec_chars`) oraz — od drugiej próby — nota z poprzedniej porażki (triage, rada doradcy). Wykonawca pracuje narzędziami (`read_file`, `write_file`, `replace_in_file`, `check`, …) tylko w plikach z `Files`; testy i build uruchamia wyłącznie przez `check`. Sesję kończy `finish` (runner od razu odpala bramki; FAIL wraca do modelu jako „RUNNER VERIFICATION FAILED”, do `max_verify_fails`) albo `blocked` (BLOKADA z powodem). Pętla, ten sam błąd `same_fail_limit` razy, limit tur lub czasu → `STUCK`/`FAIL`.
2. **Niezależne bramki** (`flow gates`, sekcja 8; autopilot uruchamia je od nowa, nie wierzy deklaracji): zakres zmian (tylko `Files`; `AGENT/`, chronione pliki i testy planisty nietknięte), statyka i rozmiary (plik ≤ 200 linii, funkcja ≤ 40), sekrety i `forbidden`, `Command` z liczeniem testów, `testgate` (asercje, atrapy, pominięcia), `Guard`, `Accept`, mutacje, pełna regresja (wszystkie wcześniejsze testy). Wynik: `GATES: PASS` albo pierwszy błąd.
3. **Review** (`flow review`, wg `reviewer.when`; w `strata` przed każdym commitem i blokujące): recenzent czyta diff kroku, uwagi muszą cytować kod; odrzucenie = porażka próby klasy `review`.
4. **Commit** (`flow commit`): `[x]` w indeksie, linia w `LOG.md`, `STATE.md`, `git commit "Sxx: tytuł"`; potem niezmienniki po commicie (`autopilot.invariants`: commit dotyka tylko plików kroku, `STEPS.md` zmienione wyłącznie o znacznik `[x]`, zatwierdzenie planu nadal pasuje do planu i testów planisty, ta sama gałąź, żadne źródło nie jest ignorowane przez git). Push tylko przy jawnym `autopilot.push`.

**Gdy próba się nie uda (drabinka, v2.11).** Każda porażka: rollback drzewa do commita sprzed kroku (pliki próby zostają w `tmp/flow/Sxx-attemptN-work/`, `flow recover`), klasyfikacja awarii, nota na następną próbę (reguły + triage modelu nadzorcy), linia w `HINTS.md`, gdy klasa powtórzyła się 2×. Kolejność prób:

1. **Wykonawca** wg `autopilot.attempt_plan` (próby przed `escalation`), każda z notą z poprzedniej porażki. BLOKADA zgłoszona przez wykonawcę przy `advisor.on_blocked: true` od razu przeskakuje do rad.
2. **Rundy doradcy** (`advisor.rounds`): agentowe CLI w chmurze czyta krok, kod i log porażki, diagnozuje (`CODE` / `SPEC_DEFECT` / `ENV`) i pisze radę; wykonawca dostaje `advisor.worker_attempts` prób z tą radą.
3. **Ostatnia rada** (`advisor.final_advice: true`) i **eskalacja** × `escalation.attempts`: agent w chmurze sam poprawia drzewo; wynik przechodzi przez TE SAME bramki i review. Diagnoza `ENV` daje eskalacji szeroki zakres (kod spoza `Files` dozwolony, testy nigdy); `SPEC_DEFECT` przechodzi od razu do eskalacji z notą o wadzie opisu.
4. **Wyczerpane próby** → auto-split (jeśli włączony i nie było diagnozy) albo STOP z `AGENT/AUTOPILOT_STOP.md` i podpowiedzią w `flow status` / `flow resume` (co zrobić: `flow advise`, ręczna eskalacja, `flow amend`). Bezpieczniki seryjne (`breakers`) mogą zatrzymać autopilota między krokami albo — jako `advisory` — tylko odnotować problem w dzienniku.

**Kiedy krok jest zamknięty.** Gdy istnieje commit `Sxx: tytuł` zrobiony przez `flow commit` po `GATES: PASS` (i review, jeśli było wymagane), a indeks ma `[x]`. Deklaracja modelu („gotowe”), zielony `check` w sesji wykonawcy ani ręczny `git commit` bez `flow gates` NIE zamykają kroku: po ręcznej poprawce zawsze `flow gates Sxx` → `flow commit Sxx` → `flow start`. Pozycje DoD z `Covers` są rozliczane na końcu przez `flow final` / `flow report`.

### 7.1 Autopilot (zalecany)

`python AGENT/tools/flow.py autopilot` (osobny proces/okno; zatrzymanie: pusty plik `AGENT/STOP`). Do testów bez modelu: `autopilot.runner_cmd` podmienia wykonawcę na atrapę (`selftest/fake_runner.py`). Dla każdego kroku:

1. **Preflight:** lint planu, zatwierdzenie planu, zależności, `step_requires`, endpoint wykonawcy (3 próby), repo z commitem, CZYSTE drzewo, baseline `check` = PASS, red-check testu akceptacyjnego (musi FAILować przed krokiem).
2. **Próby wg drabinki z sekcji 7.0** (`attempt_plan` dla wykonawcy → rundy doradcy → ostatnia rada → eskalacja × `escalation.attempts`). Po każdej porażce: rollback całego drzewa (`git restore`/`reset --hard` + `git clean -fd`; bezpieczne, bo preflight wymaga czystego drzewa, a po rollbacku czystość jest weryfikowana), klasyfikacja awarii, nota na następną próbę (model nadzorcy, jeśli skonfigurowany, plus reguły), dopisanie standardowej linii do `HINTS.md`, gdy klasa awarii wystąpiła 2×.
3. **Niezależne bramki** (sekcja 8) — te same co w samoweryfikacji wykonawcy, uruchamiane od nowa przez autopilot (zaufaj, ale sprawdź). W punktach kontrolnych: pełny build+release i `verify.e2e`.
4. **Review drugim modelem** (`flow review`; wyniki z weryfikacją cytowań) — wg `reviewer.when` (domyślnie tylko przy sygnałach ryzyka, sekcja 14).
5. **Commit** (`flow commit`: znacznik `[x]`, `LOG.md`, `STATE.md`, `git commit "Sxx: tytuł"`). Autopilot pushuje wyłącznie po jawnym `autopilot.push` (`step|checkpoint|done`, domyślnie `never`, nigdy `--force`; sekcja 21.7).
6. Wyczerpane próby (także wszystkie eskalacje) → **auto-split** (model nadzorcy dzieli krok na 2–3 mniejsze, lint, zatwierdzenie, kontynuacja; nie po diagnozie doradcy, w `strata` wyłączony) albo STOP z `AGENT/AUTOPILOT_STOP.md` i podpowiedzią w `flow status`.

Kody wyjścia: `0` koniec indeksu lub `--once`, `1` STOP. `AUTOPILOT: DONE` → `flow final`.

Na przebieg, którego nikt nie pilnuje: `python supervisor.py MINUTY` prowadzi autopilota i obsługuje jego zatrzymania (sekcja 27).

### 7.2 Krok po kroku (interaktywnie)

`flow step` → `flow budget` → `flow red-check` → (dla kroków ze `Spec-tests`: `flow green-check Sxx --solution DIR`, sekcja 22) → `flow run Sxx` (w tle; czekaj `flow wait` — zakończenie ręcznego `flow run` kończy się werdyktem `WORKER_DONE`, exit 8) → `flow gates Sxx` (ścieżki, które były brudne PRZED sesją wykonawcy i się nie zmieniły, nie są mu przypisywane: `not judged (already modified before the worker session started)`) → `flow digest Sxx` (CLEAN: od razu commit; ATTENTION: czytaj tylko wskazane pliki wg `REVIEWER.md` + `flow review Sxx`) → `flow commit Sxx`. Co 5 kroków: `flow gates --build --release`, przegląd zbiorczy (hotspoty, spójność tekstów PL/EN, martwy kod, aktualizacja dokumentacji projektu).

### 7.3 Eskalacja i "małe poprawki sam"

- **Wszystko naraz (v2.12): `flow advise [Sxx] --hard`** (aliasy `--advise-hard`, `--autofix`) robi całą poniższą procedurę na pierwszym planie dla następnego oczekującego kroku: pozostałości w drzewie oceniają bramki (PASS = commit, FAIL = odrzucenie), potem rada, próby wykonawcy, ostatnia rada, co najmniej 5 eskalacji, bramki, review i commit. Po `ADVISE: HARD DONE Sxx` zostaje tylko `flow start`. W tym przebiegu każdy bezpiecznik jest advisory; `flow.json` się nie zmienia.
- Wykonawca nie naprawił mimo not i rad → `--role escalation` (autopilot robi to sam, sekcja 7.0; ręcznie: `flow run Sxx --role escalation --note PLIK`, potem `flow gates` → `flow commit` → `flow start`, bo ręczna eskalacja nie commituje): ta sama pętla narzędzi albo agentowe CLI, mocniejszy model i większy kontekst. Per krok — następny krok wraca do wykonawcy. Diff eskalacji AN czyta WŁASNYMI oczami (fixer nie recenzuje siebie).
- Poprawki 1–10 linii robi AN sam (narzut kontekstu przy zleceniu jest większy niż praca), zapisuje to w `LOG.md`.
- Gdy model kręci się > 20 tur wokół jednego FAIL-a: runner przerywa (`STUCK`), AN czyta kod i wpisuje w nocie DOKŁADNE błędy (linia, przyczyna, gotowy fragment) — jedna precyzyjna nota jest warta więcej niż 5 prób. To robi `triage` (rola nadzorcy), a człowiek/AN może je nadpisać.
- Przejmując krok po nieudanych próbach NIE wyciągaj plików z `Sxx-attemptN.diff` (przycięty: nowe pliki ucięte do 200 linii z `... (N more lines)`): `flow recover Sxx` pokazuje pełne pliki ostatniej próby (`tmp/flow/Sxx-attemptN-work/`: `work.patch` to prawdziwy patch, `files/` to kopie), `--apply` kopiuje je do drzewa. Notatka o "zmień tylko tę linię" działa lepiej, gdy plik przetrwał (`autopilot.retry_from`, sekcja 22) — po rollbacku wykonawca pisze plik od nowa i wymyśla nowe API.
- Podpowiedź wpisana ręcznie ma być FAKTEM, nie radą: nazwa typu + jego prawdziwa przestrzeń nazw i sygnatura konstruktora, numer linii, dokładna wartość oczekiwana. Runner dokleja takie fakty sam (`CONTEXT (looked up by the runner)`), ale tylko z komunikatu kompilatora; resztę dopisuje nadzorca.

---

## 8. Bramki (co sprawdza maszyna i dlaczego)

| Bramka | Co | Lekcja, z której wynika |
|---|---|---|
| `check` | build + testy; `tests=0` = FAIL; wyniki liczone z JUnit/regexów/JSON; stare XML-e ignorowane | krok bez testów nie jest zrobiony; sumowanie starych wyników |
| `sizes` | limity linii pliku/funkcji (Python), zakazane wzorce per warstwa | model gubi się w długich plikach; warstwy czyste |
| Pliki chronione | `AGENT/`, `.git/`, build/lock/config stosu, `protected` | wykonawca "naprawiał" konfigurację |
| Lista `Files` | zmienione pliki ⊆ `Files` kroku (`strict_files`), ≤ 5 plików, `Touch-not` | nowe pliki spoza listy = podejrzane; dryf zakresu |
| Jakość testów | ≥ N przypadków, ≥ 2 asercje na test (profil: Go 1), zakaz `assert True`/`Skip`/`@Ignore`, liczba WYKONANYCH ≥ N, testy istniejące nie mogą się kurczyć | wykonawca osłabia testy dla PASS; atrapy |
| Strażnik | tokeny (liczby/teksty ze spec) w zmienionych źródłach testów | testy "zielone" bez wartości ze źródła prawdy |
| Akceptacja | `Accept:` — skrypt AN, kod wyjścia ≠ 0 przy porażce, red-check przed krokiem | runner PASS, a kod nie działa; sam tekst "FAIL" bez exit 1 jest ignorowany |
| Regresja | pełny `check` po teście kroku | wcześniejsze testy nie mogą się wysypać |
| Sekrety | wzorce silne (klucze prywatne, AKIA…, tokeny) → FAIL; literały haseł → RISK; znana wartość z pliku referencyjnego → FAIL bez drukowania wartości | sekrety nigdy w repo/logach |
| Ryzyko | `RISK:` (TODO, `!!`, `unwrap`, `except: pass`, losowość…) — ostrzeżenia dla AN | review wzorców ryzyka |
| Review | model z weryfikacją cytowań `plik:linia`; tylko `[MUST]` z prawdziwą linią blokuje | LGTM bywa fałszywe, findings bywają zmyślone |
| Analiza statyczna | `static_cmd` z profilu (ruff/`ast.parse`, `node --check`, `go vet`, clippy, `php -l`, `ruby -c`) na zmienionych plikach; stosy z linterem projektowym — cały projekt względem bazy z preflightu | błędy, które testy kroku nie widzą (martwy import, literówka w gałęzi bez testu) |
| Mutacje | zmiany `==`↔`!=`, `+`↔`-`, `and`↔`or`, `n`→`n+1`… w zmienionych liniach; testy kroku muszą je zabić; ocalałe mutanty wypisane jako `plik:linia` (`mutation.mode`) | testy "zielone", które niczego nie sprawdzają; to też najlepsza podpowiedź dla wykonawcy |
| Testy wzorcowe | `Spec-tests:` — testy pisane PRZED krokiem przez planistę, tylko do odczytu dla wykonawcy, sprawdzane hashem; muszą być czerwone przed krokiem (`red_check`) | wykonawca, który pisze test pod swój kod, nie osłabi testu, którego nie posiada |
| Pokrycie wymagań | `Covers:` ↔ pozycje D1, D2… z Definition of done (`flow lint`, `flow final`, `flow report`); pozycje `(human)` zostają dla użytkownika | "wszystkie kroki zielone", a wymaganie nie zrobione |
| Niezmienniki po commicie | commit dotyka tylko `Files` kroku, testów wzorcowych i plików księgowych; `STEPS.md` tylko odhaczony; zatwierdzenie planu nadal ważne; ta sama gałąź; brak źródeł ignorowanych przez git | autopilot, który po cichu zrobił coś więcej, niż mówił krok |
| `SPEC SUSPECT` | ta sama porażka asercji z tą samą parą wartości (oczekiwana/otrzymana) w kolejnych próbach → stop z diagnozą "test lub spec prawdopodobnie błędny" | trzy próby wykonawcy, które nie mogą się udać, bo oczekiwana wartość jest zła |
| Dowód GUI | scenariusze klikalne `AGENT/scenarios/*.json` uruchamiane po ostatnim kroku przez sterownik UI Automation (FlaUI); PASS / FAIL (aplikacja źle działa → krok naprawczy) / ERROR (środowisko → stop); `flow final` wymaga świeżego PASS wszystkich scenariuszy dla bieżącego commita | jednostkowe testy nie dowodzą, że przycisk robi to, czego użytkownik oczekuje; ręczne klikanie nie jest powtarzalne |
| Plan | `flow lint` | błędy planu kosztują wszystkie kroki po nim |
| Zatwierdzenie planu | hash sekcji (treść kroku + testy wzorcowe + skrypty Accept) w `PLAN_APPROVED`, opcjonalnie tylko do kroku `--through Sxx` | autopilot nie wykonuje planu, którego człowiek nie widział; zmiana zatwierdzonego kroku unieważnia zatwierdzenie |

Pułapki z praktyki, już zaszyte w narzędziach: dopasowanie ścieżek wspiera prefiksy katalogów i wzorce (`dir/`, `*.csproj`, `**`), nie tylko pełne ścieżki; repo bez commita nie wywala bramek; zmiana katalogu na korzeń repo; kod wyjścia czytany zaraz po procesie; wersja `X.Y.Z` bumpowana arytmetyką całkowitą; wyjście `git push` nigdy nie jest drukowane (może zawierać URL z poświadczeniami); komunikaty narzędzi wymuszone po angielsku (`DOTNET_CLI_UI_LANGUAGE=en`); blokada po NAZWIE skryptu nie może blokować jego sprawdzania składni — blokujemy tylko uruchamianie.

---

## 9. Awarie i BLOKADY

| Objaw | Przyczyna (hipoteza z praktyki) | Reakcja |
|---|---|---|
| `turn limit` / `STUCK` | krok za duży albo pętla odczytów | podziel krok; dopisz ścieżkę wzorca do Read |
| ten sam błąd kompilacji 3+ razy | zgaduje API | AN czyta prawdziwy plik, wpisuje sygnaturę w krok |
| przepisuje cały plik testowy po błędzie | brak dyscypliny | HINTS: "popraw tylko niepasujący assert"; jedna klasa testów na krok |
| osłabia test, by przeszedł | nagroda za PASS | bramka jakości testów + strażnik; AN czyta diff testów |
| niszczy duży plik `write_file` | zapis całościowy ucina treść | narzędzie odrzuca zapis > 400 linii i zapis tnący plik do < 40%; krok nakazuje `replace_in_file` |
| halucynuje bibliotekę/plugin | brak wiedzy o wersjach | zamknięta lista w RULES; AN dodaje zależność |
| placeholder z historii w zapisie | efekt przycinania | narzędzia odrzucają taki zapis; wykonawca czyta plik ponownie |
| zapętlone próby naprawy | brak nowych informacji | wykrywanie pętli → `STUCK`; nota z dokładnymi błędami |
| pliki debug/scratch zamiast poprawy kodu | FAIL bez wskazania przyczyny | gate "plik poza Files"; HINTS: zakaz; AN podaje błędy z numerami linii |
| podmienia test akceptacyjny na "uproszczony" | tmp/ bywa zapisywalne | testy AN w `AGENT/acceptance/` (twardo chronione) i kończą się `exit 1` |
| mieszanie dialektów powłoki | PS/bash/C# w jednym | wykonawca nie woła narzędzi stosu — tylko `check`; skrypty .ps1: `limits.by_ext` |
| endpoint modelu padł (exit 4) | Ollama/sieć | nic do cofnięcia; napraw (`doctor`), wznów |

Procedura po BLOKADZIE (kolejność): (1) przeczytaj pierwszy błąd w pełnym logu, nie streszczenie; (2) drobiazg 1–10 linii — napraw sam i zapisz w LOG; (3) krok za duży/niejasny — przepisz na 2–3 mniejsze (`flow split`), nowa sesja; (4) ograniczenie środowiska — AN rozwiązuje (wersja, konfiguracja), zapisuje decyzję w LOG/RULES, dopiero potem wznawia; (5) ta sama klasa awarii 2× — jedna linia do `HINTS.md` (autopilot dopisuje standardowe sam; wiedza projektowa — do dokumentacji projektu).

---

## 10. Testowanie produktu (nie tylko unit)

- Piramida: czysta logika (dużo, szybko) → magazyny/adaptery na plikach tymczasowych → ViewModel/logika UI → harness scenariuszy/e2e → urządzenie/emulator.
- Każdy bug = test regresyjny, który najpierw FAILuje (red-first); dla testów akceptacyjnych AN wymusza to `flow red-check`.
- Systemy z losowością/balansem (gry, symulacje): deterministyczny BOT/scenariusz na silniku w teście — dziesiątki partii tanio; wykonawca-jako-gracz daje tylko próbę użyteczności komend/opisu interfejsu (zbyt słaby do oceny balansu).
- Playtest to osobny, powtarzalny harness: pełny log, `SUMMARY.md` na poziom, przyczyny przegranych, odsetek odrzuconych komend; wnioski na KAŻDY poziom trudności. Uruchamiaj w tle, bez równoległych buildów. Parser odpowiedzi modelu: prawdziwy parser JSON, nie regex (regex powodował `StackOverflowError`).
- Strojenie: jeden parametr naraz, pomiar po N partiach, tabela w `analiza/tune_*/SUMMARY.md`; koniec przy osiągnięciu celów albo decyzji użytkownika.
- Podłącz e2e do punktów kontrolnych (`verify.e2e`) i do `flow final`.

## 11. UI, emulator, wizualna ocena (opcjonalne, zależne od stosu)

- Urządzenie/emulator obsługuj WYŁĄCZNIE skryptem projektu (start/status/launch/shot/tap/logcat/stop); start bywa 5–10+ min — w tle. Po zmianach UI: build → install → launch → zrzut → ocena. Na końcu: przywróć ustawienia, zatrzymaj emulator, potwierdź stan DOWN.
- Jeśli model nadzorcy NIE widzi obrazów: weryfikuj UI przez drzewo UI (testTag/ARIA/uiautomator dump), testy komponentów i asercje tekstów; jakość wizualną oznacz "niezweryfikowane" i zostaw człowiekowi na kamieniu milowym. Nigdy "wygląda dobrze" bez obejrzenia po ostatniej zmianie.
- Wymagania przekrojowe przenoszone do nowych projektów mobilnych: UI nie reaguje na rozmiar czcionki systemu (nadpisanie `LocalDensity`, `fontScale = 1f`), edge-to-edge z `navigationBarsPadding`.
- Rzeczy niezweryfikowane wizualnie zawsze wymieniaj w raporcie.

### 11.1 Dowód klikalny aplikacji okienkowych na Windows (`flow proof`, FlaUI)

Ostatni etap projektu GUI = "proof of done": po ostatnim kroku planu autopilot uruchamia gotową aplikację i klika scenariusze zapisane przez planistę; porażka wraca do kroku, który zbudował dane zachowanie; pętla trwa do skutku.

- **Scenariusz** (`AGENT/scenarios/Pxx-*.json`, format i słownik czynności w `tools/proof/README.md`): aplikacja (`app.exe`, argumenty, okno), lista czynności z zamkniętego słownika (`click`, `type`, `select`, `check`, `key`, `expect`, `expect_window`, `screenshot`, `close_app` ...), cele po AutomationId, oczekiwania z konkretnymi wartościami (`expect` odpytuje do `timeout_sec`; żadnych stałych `sleep`), `covers` (pozycje DoD), `steps` (kroki planu odpowiedzialne za zachowanie), `final` (kod wyjścia, pliki). Pisze go planista razem z planem; wchodzi do hasha zatwierdzenia planu (zmiana scenariusza unieważnia zatwierdzenie). Lint: scenariusz musi coś sprawdzać, `steps` muszą istnieć, **każdy AutomationId musi być wymieniony w jakimś kroku planu** (inaczej porażki nie ma gdzie odesłać), pozycje DoD `(ui)` muszą mieć scenariusz.
- **Trzy wyniki o różnych skutkach**: `PASS`; `FAIL` — aplikacja nie zachowuje się jak w scenariuszu (zły tekst, brak kontrolki, wyjście przy starcie, zawieszenie): wada produktu → pętla naprawcza; `ERROR` — nie dało się przeprowadzić dowodu (brak sesji interaktywnej, brak FlaUI/sterownika, brak pliku po `proof.prepare`): to NIE wina produktu, więc nigdy nie powstaje krok naprawczy; autopilot staje z diagnozą (`flow doctor`, `flow proof --selfcheck`).
- **Pętla naprawcza** (`proofix.py`, bez udziału modelu): z faktów (nieudana czynność, oczekiwane vs zaobserwowane, czynności przed nią, zrzut drzewa UI jako TEKST — lokalny model nie widzi obrazów) powstaje krok `Kind: fix` na końcu planu: `Depends` = kroki odpowiedzialne (te, które wymieniają AutomationId, potem `steps` scenariusza), `Files` = ich pliki (jeden plik testowy + źródła, ≤ 5), `Tests` = co ma zachodzić (test regresyjny na poziomie logiki, który najpierw pada), `Guard` = id scenariusza i oczekiwana wartość, `Proof: Pxx rK sig=…`. Krok jest lintowany, automatycznie zatwierdzany (tak jak podział kroku; użytkownik zatwierdził plan ze scenariuszami, krok naprawczy tylko powtarza jedno z oczekiwań) i commitowany; potem przechodzi zwykły potok (wykonawca, bramki, mutacje, review, commit) i autopilot uruchamia WSZYSTKIE scenariusze od nowa. Dowody w `AGENT/proof/evidence/Pxx-rK.md`.
- **Granice pętli**: `proof.max_fix_steps` na scenariusz; **PROOF SUSPECT** — ta sama porażka (ten sam odcisk) po `proof.suspect_after` krokach naprawczych oznacza, że scenariusz (zły id/wartość) albo zakres naprawy (pliki spoza `Files` odpowiedzialnych kroków) jest błędny: stop z diagnozą, decyduje nadzorca. Porażka scenariusza jest powtarzana raz (`proof.retries`): przejście przy powtórce = PASS oznaczony jako niestabilny.
- **Higiena procesów**: sterownik zawsze zabija aplikację z potomkami; autopilot zabity w trakcie dowodu zabiera sterownik (Linux: `PDEATHSIG`; Windows: odnotowany proces jest sprzątany przy następnym starcie po weryfikacji tożsamości); `taskkill /IM` pozostałości aplikacji przed scenariuszem (nigdy dla powłok/interpreterów).
- **Brama końcowa**: `flow final` wymaga świeżego PASS (`tmp/flow/proof/latest.json`: ten sam commit i te same pliki scenariuszy); `flow status` pokazuje `PROOF:`; `flow wait --on proof`.
- **Sterownik**: `tools/proof/flaui_driver.ps1` (FlaUI UIA3; wzorce UIA zamiast ruchu myszy, domyślnie `Invoke`; `"mouse": true` dla przycisków otwierających modalne okno) + aplikacja demo i `flow proof --selfcheck` (musi przejść scenariusz poprawny, oblać błędny i wygenerować drzewo UI). Dowolny program może być sterownikiem (`proof.driver`, kontrakt w docstringu `proof.py`). **Niezweryfikowane bez Windows** — patrz sekcja 19.
- Warunki: odblokowany, interaktywny pulpit (nie usługa, nie zablokowany ekran, nie rozłączone RDP), FlaUI w `proof.flaui_dir`, aplikacja z AutomationId na kontrolkach (planista wpisuje to do architektury).
- Czego dowód NIE obejmuje: wyglądu (układ, kolory, czytelność — `(human)`), wydajności, urządzeń innych niż pulpit Windows. Scenariusz sprawdza to, co planista w nim napisał: zły oczekiwany wynik daje fałszywy PASS albo fałszywy FAIL (stąd PROOF SUSPECT i wymóg wartości wyliczonych ze źródła prawdy).

## 12. Wersjonowanie, git, wydanie

- Lokalne commity po każdym zaakceptowanym kroku (autopilot i `flow commit`) — małe, z sensownym komunikatem, po angielsku.
- **Push tylko z jawną zgodą użytkownika w tej samej wiadomości**: `flow release --i-understand` (bez flagi: `PUSH: REFUSED`, bez dotykania plików). Kolejność: remote istnieje → czyste drzewo → bump wersji (`semver` X.Y.(Z+1) albo `minor2` X.NN) → pełny `check --build --release` (porażka przywraca wersję) → kopia artefaktu `{Nazwa}-{wersja}.ext` (stare usuwane) → commit → push z wyciszonym wyjściem. Klucz ma być w ssh-agent / credential helperze; nigdy nie pytaj o hasło ani go nie wypisuj; nigdy tokenów w URL-ach ani w argumentach.
- Wykonawca nigdy nie pushuje (blokada komend), autopilot nigdy nie pushuje.
- Sekrety: nigdy w repo, logach ani poleceniach; wypisuj tylko nazwy zmiennych/zamaskowane wartości. Bramka sekretów działa zawsze.
- Sklep (przykład Google Play): `applicationId` (nie `com.example.*`), `signingConfigs` z keystore poza repo, `bundleRelease`, polityka prywatności, ikona 512×512, feature graphic, zrzuty ekranu, ocena treści; konta osobiste: test zamknięty (12 testerów, 14 dni).

## 13. Raportowanie do użytkownika

Po polsku, zwięźle, wynik na początku, bez emotek. Każde "działa/gotowe/naprawione" z dowodem (linia `RESULT: PASS tests=N …`, `GATES: PASS`, zrzut, log) — inaczej "napisane, niezweryfikowane". Wymieniaj niezweryfikowane elementy; hipotezy oznaczaj jako hipotezy. Przy wielu żądaniach: jedna linia na żądanie. Zamiast logów — ścieżki. Zatrzymuj się tylko na: nierozwiązywalnej blokadzie, decyzji produktowej, zgodzie na push, ocenie wizualnej. Nie ignoruj nowych wiadomości; stop znaczy stop.

## 14. Higiena kontekstu i kosztów (tokeny nadzorcy to najdroższe tokeny)

Zasada: **co może sprawdzić skrypt, sprawdza skrypt; co można wymusić specyfikacją, wymuszamy specyfikacją; nadzorca dostaje małe, zbudowane maszynowo paczki, nie surowe logi i diffy.**

| Gdzie uciekały tokeny | Co robi teraz maszyna |
|---|---|
| czytanie logów po porażce | `flow brief Sxx` (i sekcja `## Brief` w `AUTOPILOT_STOP.md`): klasa awarii, pierwsze błędy, okna kodu ±4 linie wokół `plik:linia`, zakres ostatniego diffu, nota dla wykonawcy, zalecana akcja; limit 3500 znaków |
| czytanie diffów po udanym kroku | `flow digest Sxx`: pliki +/−, testy wykonane vs wymagane, próby, bramki, review, RISK, `DIGEST: CLEAN` (nie czytaj diffu) albo `ATTENTION` z powodami |
| review modelem każdego kroku | `reviewer.when = risk`: autopilot płaci za review tylko przy sygnałach ATTENTION (ta sama funkcja co w digeście) |
| nota triage z modelu dla awarii oczywistych | `autopilot.llm_triage = auto`: poza modelem klasy deterministyczne (`outside_files`, `protected`, `weak_tests`, `sizes`, `no_tests`, `no_tool_calls`, `timeout`) |
| czytanie całego podręcznika / STATE / LOG co sesję | `flow resume` (~20 linii) + `flow manual` (tylko sekcja bieżącej fazy + zasady naczelne) |
| niedopowiedziane kroki → porażki → eskalacja | `flow lint` odrzuca przypadek testowy bez oczekiwanej wartości/literału, `--filter` spoza `Files`, placeholdery; ostrzega o słowach "poprawnie/works/etc." i duplikatach |
| powtarzanie tego samego prefiksu w planowaniu | `flow plan`: niezmienny prompt systemowy i stały początek promptu użytkownika dla każdego kroku (cache prefiksu u dostawcy), zmienny jest tylko ogon |
| brak wiedzy, gdzie idą tokeny | licznik `tmp/flow/llm-usage.jsonl` (rola, cel, tokeny z API lub oszacowanie); `flow stats` drukuje sumy per rola/cel i `SUPERVISOR TOKENS`; `supervisor.budget_tokens` jako bezpiecznik |

### 14.1 Nadzór mechaniczny (nadzorca nie musi pilnować autopilota)

**Watcher (`flow start` / `wait` / `stop`).** Nadzorca nie zgaduje i nie odpytuje: `flow start` uruchamia autopilota odłączonego od siebie i wraca dopiero po potwierdzeniu startu, `flow wait` blokuje i zwraca jeden werdykt z kodem wyjścia (`DONE` 0, `STOPPED` 1, `NONE` 2, `CRASHED`/`DIED` 3, `STALLED` 4, `TIMEOUT` 5 = zdrowy, wywołaj ponownie, `EVENT` 6, `ERROR` 7 = zawiódł sam watcher). Werdykt nie opiera się na samym pliku stanu: `tmp/flow/run-state.json` (zapis atomowy; stan końcowy zapisywany na KAŻDEJ drodze wyjścia: koniec, STOP z raportem, nieobsłużony wyjątek, SIGTERM/SIGHUP/Ctrl-C) jest zestawiany z tablicą procesów (pid żyje, nie jest zombie, a wiersz poleceń zawiera `flow.py` — pid użyty ponownie po restarcie nie jest właścicielem). Jedyne, czego proces nie może zapisać sam (SIGKILL, brak pamięci, utrata zasilania), wykrywa obserwator: stan `running` + martwy pid = `DIED` (zapisany jako stan końcowy, powiadomienie raz). `STALLED`: proces żyje, ale w `tmp/flow` nic się nie zmieniło przez dłużej niż najdłuższe legalne oczekiwanie (żądanie modelu, test; `watch.stall_sec`, domyślnie wyliczane) i jeszcze `watch.stall_confirm_sec` (20 s) zegara monotonicznego, zerowane każdą zmianą — uśpiony laptop nie daje fałszywego alarmu. Wykonawca zabijanego autopilota ginie razem z nim (Linux: `PR_SET_PDEATHSIG`; wszędzie: zapisany pid i sprzątanie przy następnym starcie, tylko po zweryfikowaniu, że to ten proces). Dziennik zdarzeń `tmp/flow/events.jsonl` (`attempt_end`, `step_done`…) pozwala `wait --on step,fail` zwracać po każdym kroku/porażce próby (`SEQ`/`--since` gwarantują, że żadne zdarzenie nie zginie między wywołaniami). Powiadomienia `on_stop_cmd` dostają też `crashed`/`died`/`stalled`.

Autopilot ma jedną instancję (zamek `tmp/flow/autopilot.lock`; `flow run` obok żywego autopilota jest odmawiany), po awarii procesu cofa przerwaną próbę (`tmp/flow/attempt-state.json`: krok, próba, commit bazowy; cofa tylko, gdy HEAD się nie ruszył, inaczej STOP), po każdym commicie sprawdza niezmienniki, a seryjne symptomy (każdy krok wymaga eskalacji, średnia prób, ten sam odcisk błędu w wielu krokach, czas ≫ mediana) zatrzymuje bezpiecznikiem — nadzorca dostaje STOP z diagnozą zamiast niemej serii porażek. Powtarzający się błąd kompilacji dostaje w nocie dopiski wyszukane przez runner (definicje brakujących symboli, podobne nazwy, okno kodu), więc nie trzeba wołać modelu. Podgląd: `flow watch` (krok, próba, ostatnie wywołanie narzędzia, tok/s, % kontekstu, ogon logu); powiadomienia: `autopilot.on_stop_cmd`/`on_done_cmd`; raport dla użytkownika złożony z faktów: `flow report` (dowód przy każdym kroku, pokrycie wymagań, niezweryfikowane elementy, blokady, zużycie).

Plan w ruchu: `flow plan-approve --through Sxx` zatwierdza pierwszą partię (reszta czeka), `flow amend --add|--replace|--drop` zmienia plan z lintem, diffem i własnym commitem (zmieniony krok traci zatwierdzenie). Powtarzalność: każda próba zapisuje digest modelu, wersję szablonu, skrót konfiguracji i seed; `flow --version`, `AGENT/.flow-version` (doctor ostrzega, gdy podręczniki są starsze od narzędzi), `CHANGELOG.md` w szablonie.

Poza tym: eksploracja zakresami i `grep`, ciężkie przeszukiwania deleguj; długie zadania w tle bez odpytywania; stan w plikach, więc nową sesję nadzorcy zaczynasz od `flow resume` zamiast ciągnąć spuchniętą historię (reset po punkcie kontrolnym i po rozwiązanej blokadzie); `flow budget`/`doctor` pokazują rozmiar promptu wykonawcy; `flow stats` pokazuje tury/próby/klasy awarii i kroki > 60 tur.

---

## 15. Procedura startowa dla NOWEGO projektu (skrót)

Szybka droga: `builder/` — silny model (Sonnet/Fable) buduje z Twoich wymagań i tego szablonu gotowy projekt (plan z testami wzorcowymi, `flow ready` = PASS, plik `AGENT/START_SUPERVISOR.md`), a nadzorcy mówisz: „Przeczytaj AGENT/START_SUPERVISOR.md i zacznij wykonywać”. Opis: `builder/README.md`. Poniżej droga ręczna.

1. `python install.py <projekt> --stack <profil> [--preset strata|remote|one-card]` (sekcja 4.0); edytuj `AGENT/flow.json` (modele, endpoint nadzorcy, limity); przy `strata` uruchom silnik z modelem (sekcja 3), przy Ollamie: `ollama create qwen3-coder-32k -f AGENT/Modelfile.qwen`.
2. `flow doctor` — wszystko OK/WARN zrozumiałe (WARN dla nieskonfigurowanego nadzorcy jest dopuszczalny w trybie interaktywnym).
3. Test narzędzi na pustym projekcie (sekcja 17).
4. `flow status` i wykonuj to, co mówi: wymagania → architektura (zielony baseline, commit) → plan (`lint`) → zatwierdzenie → `autopilot`.
5. `flow final`, e2e/playtest, ocena wizualna użytkownika, raport, push za zgodą.

## 16. Lista kontrolna przed uruchomieniem wykonawcy na kroku

- [ ] `flow lint` = PASS; `flow budget` mieści się w kontekście z zapasem.
- [ ] Wartości w testach policzone ze źródła prawdy przez AN; wzorzec wskazany; ≤ 5 plików.
- [ ] `flow check` = PASS na czystym drzewie (inaczej nie odróżnisz regresji); drzewo czyste.
- [ ] Brak innych ciężkich procesów (build, emulator, drugi model).
- [ ] `flow doctor`: endpoint wykonawcy odpowiada, model jest. Jeśli krok ma `Accept`: `flow red-check`.
- [ ] Proces w tle z krótkim opisem; plan sprawdzenia po zakończeniu (review).

## 17. Test narzędzi na nowym projekcie (obowiązkowy, ~15 min)

1. Gotowe skrypty w katalogu szablonu: `python selftest/test_platform.py` (Windows najpierw), `python -m unittest discover -s selftest -v` (rdzeń, CLI e2e z pkt 2–8, autopilot z atrapą), `python selftest/stack_matrix.py` (prawdziwe wyjścia narzędzi stosów). Poniższa lista opisuje, co one sprawdzają:
2. Pusty projekt z jednym zielonym testem: `flow check` → `RESULT: PASS … tests=1`; zepsuj test → `RESULT: FAIL` + pierwsze błędy; usuń test → `RESULT: FAIL zero tests`.
3. Plik 300-linijkowy: `flow sizes` → `TOO LONG`, exit 1.
4. Commit bazowy; plik testowy bez asercji / z `assert True`: `flow gates` → `GATE`.
5. Plik chroniony / spoza `Files`: `GATE FAIL`. Repo bez commita: bramki nie wywalają się.
6. Sekret w pliku tymczasowym: `GATE FAIL: secret found in <plik>` bez wartości.
7. `flow release` bez `--i-understand` → `PUSH: REFUSED`, wersja nietknięta; `1.2.9` → `1.2.10`.
8. `flow lint` na planie z błędami (komenda `pytest`, zależność w przód) → `LINT: FAIL`.
9. Atrapa autopilota: krok, którego wykonawca nie zrobi (3× FAIL → rollback → STOP), plik `AGENT/STOP` → natychmiastowy STOP, krok udany → commit.
10. Wynik zapisz w sekcji 19 i w `todo.md`.

## 18. Kontrakty wyjścia (na nich opierają się autopilot i testy)

| Komenda | Ostatnia linia / kod |
|---|---|
| `check` | `RESULT: PASS stack=… tests=N failures=0 skipped=S build=B` / `RESULT: FAIL …`; exit 0/1/2 |
| `sizes` | `SIZES: OK` / `SIZES: FAIL n` |
| `lint` | `LINT: PASS errors=0 …` / `LINT: FAIL …` |
| `gates` | `GATES: PASS` / `GATES: FAIL` |
| `run` | `RUNNER: <PASS|FAIL|STUCK|BLOKADA|LLM_DOWN> step=… turns=N …`; exit 0/1/1/3/4 |
| `step` | `NEXT STEP: Sxx` / `ALL STEPS DONE` |
| `commit` | `STEP: COMMITTED Sxx <hash>` |
| `release` | `PUSH: OK|FAIL|REFUSED …` |
| `final` | `FINAL: PASS` / `FINAL: FAIL problems=n` |
| `brief` | `BRIEF Sxx: class=…` … `ACTION: …` (≤ 3500 znaków) |
| `digest` | `DIGEST: CLEAN …` / `DIGEST: ATTENTION n` (≤ 3000 znaków) |
| `resume`, `manual` | informacyjne, exit 0 |
| `static` | `STATIC: PASS` / `STATIC: FAIL` / `STATIC: SKIP` |
| `mutate` | `MUTATION: PASS score=… killed=… survived=… invalid=…` / `MUTATION: FAIL …` / `MUTATION: SKIP` |
| `start` | `START: OK pid=… run=…` exit 0; `START: ALREADY RUNNING` 2; `START: FAIL …`/`UNCONFIRMED` 1; gdy przebieg skończył się od razu: `START: ended immediately` + werdykt |
| `wait` | pierwsza linia `WAIT: <WERDYKT> klucz=wartość …` zawsze z `at=HH:MM:SS` (chwila werdyktu, czas lokalny; dla chwil spoza dzisiejszego dnia `MM-DDTHH:MM:SS`) oraz, zależnie od werdyktu, `started=`/`ended=` (przebieg), `last_activity=`, `last_seen=` (DIED), `event_at=` (EVENT); potem `PROGRESS:`/`REPORT:`/`ACTION:`; exit 0 DONE, 1 STOPPED, 2 NONE, 3 CRASHED/DIED, 4 STALLED, 5 TIMEOUT, 6 EVENT, 7 ERROR |
| `stop` | `STOP: requested …` (łagodnie) / `STOP: killed pid …` / `STOP: REFUSED …` (nie da się zweryfikować procesu); exit 0/1 |
| `watch`, `report` | informacyjne, exit 0 |
| `amend` | `AMEND: OK` / `AMEND: FAIL …` (plan przywrócony po błędzie lintu), exit 0/1/2; `amend --spec Sxx PATH --reason "…" [--from FILE]` zmienia OBIE kopie testu specyfikacji, wpisuje powód do `DEVIATIONS.md`, commituje i cofa zatwierdzenie planu |
| `recover`, `discard` | `RECOVER: <n> saved file(s) …` / `RECOVER: nothing saved …`, exit 0/1/2 (2 = działa autopilot); `DISCARD: …` (bez `--yes` nic nie robi, exit 2), kopia w `tmp/flow/discarded-*` |
| `green-check` | `GREEN-CHECK: PASS|FAIL Sxx …`, exit 0/1/2 (2 = brak `Spec-tests`, zły `--solution`, brak komendy `flow check`) |
| `advise` | `ADVISE: HINT|SPEC_DEFECT|ENV Sxx (model) -> tmp/flow/Sxx-advice-N.md`, potem `CAUSE:`/`FIX:`/`NEXT:`; `ADVISE: NO ADVICE …` / `ADVISE: UNAVAILABLE …`; exit 0 (HINT), 1 (defekt/środowisko), 2 (brak doradcy, działa autopilot), 3 (limit dostawcy). `flow start` poprzedza wynik linią `ADVISOR: ON|OFF - …` |
| `change` | `CHANGE: OK NNN '<tytuł>' -> k nowych kroków ...` / `CHANGE: FAIL ...` / `CHANGE: STOPPED ...` / `CHANGE: DRY RUN ...`; exit 0 (zaplanowano), 1 (wynik nie przeszedł walidacji / nie dało się zastosować — projekt NIETKNIĘTY), 2 (odmowa przed pytaniem), 3 (limit dostawcy); `start --change F` i `autopilot --change F` to to samo i nigdy nie uruchamiają pętli |
| `ready` | `READY: PASS fail=0 warn=N` / `READY: FAIL …`; `ready --handoff` → `HANDOFF: written …` |
| `proof` | `PROOF: PASS|FAIL|ERROR scenarios=N not_passed=M commit=…` exit 0/1/2; `--validate` → `PROOF: VALID …`; `--status` → `PROOF: PASS|NOT PROVEN …`; `--selfcheck` → `PROOF: SELFCHECK PASS|FAIL|ERROR`; sterownik: `SCENARIO RESULT EVIDENCE` / `probe` |
| `autopilot` | exit 0 gotowe, 1 STOP (plik `AUTOPILOT_STOP.md`), 2 już działa inny autopilot, 3 awaria (nieobsłużony wyjątek; raport z tracebackiem w `AUTOPILOT_STOP.md`) |

## 19. Otwarte punkty i ograniczenia

- Stan weryfikacji (Linux, bez Ollamy/Qwen4 Max/Windows): ZWERYFIKOWANE uruchomieniem — `python -m unittest discover -s selftest` (wtedy 191 testów; dziś zestaw ma 604 testy i przechodzi na Windows 11, 14 pominiętych: rdzeń, CLI e2e, autopilot z atrapą wykonawcy, pętla wykonawcy i role nadzorcy na atrapie serwera LLM z walidacją formatu OpenAI, ekonomia tokenów, odporność (zamek, odzyskiwanie, strażnik kontekstu, flaky), bramki jakości (statyczna, mutacje, wymagania, testy wzorcowe), nadzór mechaniczny (niezmienniki, bezpieczniki, SPEC SUSPECT, kontekst w notach), `watch`/`report`/`amend`/`ready`, piaskownica `bwrap` na prawdziwym programie), `stack_matrix.py` zielony/czerwony/zero testów dla python, python-unittest, node, c-make. NIEZWERYFIKOWANE: ścieżki Windows (`test_platform.py`; w tym odłączony start, `taskkill`, odczyt linii poleceń procesu i `SIGBREAK` watchera), parsery go/rust/dotnet/gradle/maven/ctest/php/ruby/bats na prawdziwym wyjściu narzędzi, prawdziwe zachowanie qwen3-coder (format tool-calli, kalibracja, semantyka `prompt_eval_count` przy cache promptu, tok/s i podział GPU/CPU), Qwen4 Max, flagi CLI recenzenta, obecność `ruff` i wyniki/czasy mutacji na prawdziwych projektach, piaskownica `docker`, powiadomienia na Twoim systemie. Lista i kolejność: `todo.md`, `selftest/TARGET_MACHINE_PROMPT.md`.
- Dowód GUI (sekcja 11.1): część w Pythonie (lint scenariuszy, runner, pętla naprawcza, brama w `final`, higiena procesów) ZWERYFIKOWANA na Linuksie z atrapą sterownika (`selftest/test_proof.py`); sterownik `flaui_driver.ps1`, aplikacja demo i sam FlaUI NIE — wymagają `proof --selfcheck` na Windows z interaktywnym pulpitem (`todo.md` B2, `selftest/TARGET_MACHINE_PROMPT.md` krok 17). Nie ma jeszcze scenariuszy-punktów kontrolnych (uruchamianych po konkretnym kroku, zanim plan się skończy) — dowód biegnie dopiero po ostatnim kroku.
- Odstępstwo od pierwotnego pomysłu: zamiast "czystego checkoutu w git worktree" (psuje się przy `node_modules`/venv) niezmiennik po commicie sprawdza, czy nie powstały pliki źródłowe ignorowane przez git — to je ujawnia, bez kosztu worktree.
- Liczby (90 tur, 23k tokenów historii, 5 plików, 200/40 linii) pochodzą z projektów Kotlin/PowerShell; w nowym stosie kalibruj je pierwszymi 3–5 krokami (`flow stats`) i zapisz korekty tutaj.
- Wnioski o słabości wykonawcy w roli gracza to hipoteza z logów.
- Dokładne nazwy modelu/endpointu Qwen4 Max i zachowanie jego function-callingu (potrzebne tylko dla `escalation`) trzeba potwierdzić na Twoim dostawcy.
- Poprawki z raportu z terenu (sekcja 22) są ZWERYFIKOWANE tylko na Linuksie, atrapach i `selftest/test_fieldreport.py`; prawdziwy Gemini CLI (flagi, treść komunikatów o limitach), prawdziwe komunikaty kompilatora w `context.inject`, Windows (breakaway z job object) i skutek `autopilot.retry_from` — `todo.md` B4.
- Tryb `one-card` (sekcja 21): wymiana modeli, `gpt-oss:20b` jako recenzent, Gemini CLI jako eskalacja i `flow bench` są ZWERYFIKOWANE tylko na atrapie serwera Ollama i atrapie agenta (`selftest/test_onecard.py`); prawdziwe czasy ładowania, jakość recenzji i flagi Gemini CLI — `todo.md` B4.
- Piaskownica jest opcjonalna i obejmuje tylko `run_command` wykonawcy (sekcja 3); bez niej blokady komend nie zastępują VM/kontenera.
- Mutacje to proste zamiany tekstowe w zmienionych liniach (bez parsera języka): mogą dawać mutanty równoważne (fałszywie "ocalałe") — dlatego domyślnie tylko ostrzeżenie (`RISK`), a nie błąd.

## 20. Migracja z v1 (PowerShell)

Narzędzia v1 (skrypty .ps1/.sh, runner.py) nie są częścią tego repozytorium. Odpowiedniki:

| v1 | v2 |
|---|---|
| `check.ps1 -Filter X -Build -Release` | `flow check --filter X --build --release` |
| `sizes.ps1`, `forbidden.txt` | `flow sizes`, `flow.json → forbidden` (legacy `AGENT/forbidden.txt` nadal czytany, ścieżki posix bez wiodącego `\`) |
| `step.ps1 [-Id] [-Commit]` | `flow step [id]`, `flow commit id` |
| `gates.ps1`, `ap-guard.ps1` | `flow gates` (strażnik wbudowany) |
| `runner.py` | `flow run` (profile stosów, wykrywanie pętli, polityka ścieżek; transkrypt tur → `flow replay`) |
| `autopilot.ps1`, `ap-run.ps1` | `flow autopilot` (Process API → `proc.run` z zabiciem drzewa procesów) |
| `qwen/review.sh` | `flow review` (cytowania weryfikowane; backend: model nadzorcy albo dowolny CLI, np. `gemini`) |
| `qwen/gemfix.sh`, `loop.sh` | `--role escalation`, `attempt_plan` |
| `push.ps1` | `flow release --i-understand` |
| `AGENT/stack.txt` | `flow.json → stack` (stary plik nadal respektowany) |

Pola kroków po polsku działają bez zmian. Testy akceptacyjne z `tmp/qwen/test-*.ps1` przenieś do `AGENT/acceptance/` i wskaż w polu `Accept:`.

---

## 21. Tryb `one-card`: nadzorca na lokalnym modelu (v2.3)

Cel: cały obieg bez zdalnego nadzorcy. Jeden model koduje, drugi (inna rodzina) pilnuje, na jednej karcie (RTX 3080 10 GB, 64 GB RAM), a model na karcie jest wymieniany przy każdej zmianie fazy. Włączany presetem `one-card` (sekcja 4.0, `tools/presets/one-card.json`); bez niego (`remote`) żaden z mechanizmów poniżej nie działa — domyślne wartości kodu są neutralne (`gpu.swap` wyłączone). Wdrożone w `tools/flowlib/gpu.py`, `agentcli.py`, `bench.py` (+ zmiany w `llm`, `review`, `triage`, `autopilot`, `doctor`).

### 21.1 Werdykt o koncepcji "nadzorca → koder → hint → 3 porażki → Gemini → nadzorca (review, commit, push) → pętla"

Kierunek jest dobry i da się go zrealizować; pięć korekt:

1. **Kto uruchamia kodera, którego nie ma na karcie?** Nikt "nie uruchamia": model to tylko nazwa w żądaniu do Ollamy, a o kolejności faz decyduje deterministyczny dyrygent (autopilot, Python), nie model. Nadzorca jest FUNKCJĄ wołaną w ustalonych punktach (nota po porażce, review, triage, plan) — bezstanowym wywołaniem `llm.ask`. Dyrygent wie, który model jest następny, i ładuje go jawnie (21.2).
2. **Hint per krok, nie jeden globalny `hint.md`.** Każda próba dostaje kumulatywną notę `tmp/flow/Sxx-hint.md`: najnowsza porażka w całości (≤ 1250 znaków), wcześniejsze po jednej linii (≤ 150), razem ≤ 1750. Globalny plik zanieczyszczałby następne kroki; trwałe reguły projektu zostają w `AGENT/HINTS.md`. Model woła się tylko wtedy, gdy reguły nie tłumaczą awarii (`autopilot.llm_triage: auto`) — każde wywołanie to wymiana modeli na karcie.
3. **Review PRZED commitem, commit mechaniczny.** Kolejność: bramki → review nadzorcy (blokujące `[MUST]`) → commit `Sxx: tytuł` (maszyna, nie model) → push wg `autopilot.push` → następny krok.
4. **Gemini to agent edytujący drzewo, nie dostawca tekstu.** Po 3 porażkach czwarta próba (`attempt_plan: worker, worker, worker, escalation`) uruchamia Gemini CLI na tym samym drzewie; jego wynik przechodzi te same niezależne bramki i review lokalnego nadzorcy (fixer nie recenzuje siebie). W tym czasie karta jest wolna i ładuje się model recenzenta.
5. **Brak agentowego nadzorcy na GPU.** Lokalny model 20B nie prowadzi długich procedur. Zatrzymanie (`AUTOPILOT_STOP.md`, `flow brief`) trafia do człowieka lub agenta w chmurze; `auto_split` jest w presecie wyłączony.

### 21.2 Jak przebiega wymiana modeli

`gpu.ensure(rola)` = wyładuj nasze pozostałe modele (`keep_alive: 0`, poczekaj aż znikną z `/api/ps`) i załaduj model roli z DOKŁADNIE tymi opcjami, których użyją żądania (`num_ctx`, `num_gpu`, … — inny `num_ctx` kazałby Ollamie przeładować model drugi raz). `gpu.prefetch(rola)` robi to samo w wątku, gdy zaczyna się faza bez GPU:

| Faza | Na karcie | Ukrywa ładowanie |
|---|---|---|
| preflight kroku (baseline `check`) | wykonawca ładuje się w tle | tak (CPU) |
| próba wykonawcy | wykonawca (blokująca `ensure` przed licznikiem czasu próby) | — |
| bramki kroku | recenzent ładuje się w tle (gdy review jest pewne) | tak (CPU) |
| review / nota po porażce | nadzorca | — |
| próba eskalacji (Gemini w chmurze) | nadzorca ładuje się w tle | tak (chmura) |
| następny krok | wykonawca wraca | tak (baseline) |

Oba pliki modeli mieszczą się w cache stron RAM (64 GB), więc powrót to ładowanie z RAM, nie z dysku (do pomiaru: `flow doctor --probe` → `probe swap`, `tmp/flow/gpu-swaps.jsonl`). Ollama nie musi mieć specjalnych ustawień: dyrygent wyładowuje sam i nigdy nie polega na niejawnym wypieraniu w środku żądania (zimny cache promptu i limit czasu żądania). Ruszane są tylko modele naszych ról.

### 21.3 Strategie rezydencji (wybór w `flow.json`)

| Strategia | Konfiguracja | Zaleta | Cena |
|---|---|---|---|
| wymiana na jednej karcie (domyślna) | `gpu.swap: on`, jeden `base_url` | najszybszy nadzorca (GPU) | wymiany, zimny cache promptu wykonawcy po każdej fazie nadzorcy |
| nadzorca na CPU | `supervisor.num_gpu: 0` (wyłączony z wymian) | brak wymian, wykonawca zachowuje cache KV | wolniejszy nadzorca (RAM/CPU); nie sprawdzone obok wykonawcy na GPU |
| drugi serwer Ollama | inny `base_url` nadzorcy | brak wymian | drugi proces; ta sama karta lub CPU |
| jeden model dla obu ról | to samo `model` | zero wymian | recenzent nie jest niezależny — odradzane |

### 21.4 Model nadzorcy (propozycja do zmierzenia, nie fakt)

- **`gpt-oss:20b`** (preset): inna rodzina i dostawca niż wykonawca (mniej skorelowanych błędów), MoE z ok. 3,6 mld parametrów aktywnych, ok. 13 GB w MXFP4 (częściowo w RAM — przy MoE to akceptowalne), `think` low/medium/high (preset `medium`, `reviewer` potrzebuje rozumowania).
- **Zapas: `qwen3:14b`** — mieści się lepiej, ale ta sama rodzina co wykonawca (skorelowane błędy).
- Rozważone i odrzucone: `devstral-small` 24B (za duży na 10 GB), `phi4:14b`, `gemma3:12b` (słabsze w recenzji kodu wg mojej wiedzy). Wiedza o modelach może być nieaktualna.
- Weryfikacja na Twojej karcie: `flow bench --model gpt-oss:20b --model qwen3:14b` (8 plików z wstrzykniętym błędem + 4 poprawne wabiki; wynik `caught`/`false_alarms`/`unclear`/`avg_sec`/`load_sec`). To test dolnej granicy, nie dowód jakości na prawdziwych krokach.

### 21.5 Eskalacja do zewnętrznego agenta CLI (`escalation.backend: "agent_cli"`)

`cmd` zawiera `{prompt}` albo `{task_file}` (`prompt_via: arg|stdin`); preset: `claude --model claude-sonnet-5-6 --effort medium --permission-mode acceptEdits --print` z `prompt_via: stdin` (doradca: to samo z `--permission-mode plan`). Gemini CLI, o którym mowa niżej i w sekcjach 21-24, nadal działa, gdy ustawisz je w `escalation.cmd`. Zadanie (`tmp/flow/Sxx-escalation-task.md`) zawiera twarde reguły (zmieniać tylko pliki z `Files`; bez poleceń git zmieniających stan, bez instalacji pakietów i sieci; nie osłabiać ani nie pomijać testów), opis kroku, noty i ścieżki dowodów. Strażnik HEAD cofa commit, który agent mimo zakazu zrobił (`git reset --mixed`). `PASS` oznacza tylko "CLI skończyło"; decydują bramki i review. Brak binarki → ostrzeżenie i powrót do lokalnego wykonawcy; `flow doctor` ostrzega przed trybami yolo/bypass.

Limity dostawcy (raport z terenu: darmowy poziom to np. 20 zapytań/DZIEŃ na model, a jedna długa sesja z wieloma odczytami plików potrafi przekroczyć 5/min): `agentcli.run` odróżnia przejściowe 503 "high demand" / 429 na minutę (powtórka po `retry in Ns` dostawcy, `escalation.quota_retries`, `quota_wait_sec`) od wyczerpanego limitu dziennego (bez powtórek). Limit, który nie ustępuje, kończy sesję jako `LLM_DOWN`: autopilot zapisuje częściową pracę (`flow recover`), robi rollback i zatrzymuje się z diagnozą w ostatniej linii (`agent CLI gemini: quota exhausted …`) zamiast spalać ostatnią próbę na komunikat błędu. Wybór modelu (`-m …` w `escalation.cmd`) i konto z realnym limitem to decyzja użytkownika; krótkie, jednoczynnościowe zlecenia (jeden plik / jedna poprawka, przerwy 45–75 s) działały tam, gdzie jedna długa sesja padała. Agent CLI w trybie `auto_edit` nie uruchamia testów (nie ma powłoki), a `yolo` pozwala mu uruchomić KAŻDE polecenie na maszynie — `flow doctor` ostrzega; w folderze, któremu CLI nie ufa, może być potrzebna flaga w rodzaju `--skip-trust` (obserwowana na v0.72.0, do sprawdzenia).

### 21.6 Review słabszego modelu

Prompt wymaga, by `[MUST]` miał konkretne wejście lub warunek; jedna powtórka ze ściślejszym promptem; werdykt `UNCLEAR` (odpowiedź ani LGTM, ani format uwag) nie blokuje, ale jest widoczny (`REVIEW: UNCLEAR`) — nigdy ciche LGTM. Cytaty nadal są weryfikowane z kodem. Główną siatką pozostają niezależne bramki (testy, statyczna, mutacje, testy wzorcowe). Pomysł niewdrożony: okresowy przegląd punktu kontrolnego przez agentowe CLI w chmurze (`reviewer.mode: cli`).

### 21.7 Push

`autopilot.push`: `never` (domyślnie) | `step` (po każdym commicie kroku) | `checkpoint` | `done`; `autopilot.push_remote` (domyślnie `origin`). Nigdy `--force`, `GIT_TERMINAL_PROMPT=0`, limit 120 s, poświadczenia wycinane z logów (sekrety wyłącznie w środowisku/menedżerze poświadczeń), błąd = ostrzeżenie `PUSH: WARN`, praca trwa. Brak zdalnego repozytorium = jedno ostrzeżenie. `flow release --i-understand` działa jak dotąd.

### 21.8 Znane konsekwencje

- Zimny cache promptu wykonawcy po każdym oknie nadzorcy (płacisz ponowne przetworzenie promptu) — alternatywa: nadzorca na CPU.
- Słabszy recenzent niż Qwen4 Max → częściej `UNCLEAR`/fałszywe alarmy; mierz `flow bench` i obserwuj `flow stats`.
- Zatrzymanie autopilota wymaga człowieka lub agenta w chmurze (brak agentowego nadzorcy lokalnie).
- Preset ma `spec_suspect_attempts: 4`, żeby Gemini dostał swoją próbę, zanim błędny test zostanie uznany za podejrzany.

---

## 22. Wnioski z raportu z terenu (`worflow_issues.md`, v2.4)

Źródło: dziennik jednego projektu (.NET/WPF, ~70 kroków, lokalny Qwen3-coder, eskalacja do Gemini CLI, starsza wersja flow). Każdą pozycję sprawdzono z obecnym kodem; błędy narzędzi były w większości nadal obecne. Poprawki mają testy regresji (`selftest/test_fieldreport.py`, sprawdzone mutacjami). Werdykty: **NAPRAWIONE** (kod + test), **ZŁAGODZONE** (fakty/reguły zmniejszają ryzyko, nie dają gwarancji), **PLAN** (wymaganie wobec planisty/architekta, `builder/PROMPT.md`), **PROJEKT** (specyfika tamtego produktu albo decyzja człowieka — nie rzecz szablonu), **NIEZWERYFIKOWANE** (nie da się sprawdzić na Linuksie).

### 22.1 Pięć przyczyn źródłowych

1. **Ślad nieudanej próby był stratny.** `Sxx-attemptN.diff` ucinał nowe pliki do 200 linii (`... (N more lines)`) i mieszał hunki z własnym formatem `+`; `git apply` dawał puste pliki, a ręczne wyciąganie — ucięte źródła (pozycje: narzędzia 6; wykonawca 19, 23, 24, 36, 39, 47). Teraz każda nieudana próba jest zapisywana CAŁA przed rollbackiem (`tmp/flow/Sxx-attemptN-work/`: prawdziwy `work.patch`, `files/`, `MANIFEST.txt`), a `flow recover` / `flow discard` obsługują przejęcie kroku i przerwany przebieg (środowisko 1).
2. **Sygnały były nieswoiste.** Odcisk błędu bezpiecznika brał pierwszą linię z "verification failed repeatedly" — wspólną dla KAŻDEGO kroku `STUCK` (narzędzia 7); token strażniczy z cudzysłowem nie mógł wystąpić w źródle C#, gdzie cudzysłów to `\"` (narzędzia 4; wykonawca 17, 39, 42, 43); `flaky_retries` było ograniczone do jednej powtórki (narzędzia 5); filtr testu na pliku, który krok dopiero tworzy, był "złym powodem" czerwieni (narzędzia 1); rozmiar pliku `(new)` z przerwanej próby blokował restart (narzędzia 3); artefakty `obj/`/`bin/` psuły niezmiennik (narzędzia 2).
3. **Test specyfikacji bywa NIEMOŻLIWY do spełnienia** (wykonawca 16: MimeKit normalizuje nowe linie; 46: `Assert.IsType<T>` na interfejsie; 17: token strażniczy; 49/48: zmiana kontraktu). Wykonawca i eskalacja spalały próby na asercji, której nikt nie mógł spełnić. `flow amend --spec` naprawia po fakcie (obie kopie, powód w `DEVIATIONS.md`, commit, cofnięte zatwierdzenie planu — narzędzia 9), `flow green-check` dowodzi wykonalności PRZED pierwszą próbą (referencyjne rozwiązanie w piaskownicy).
4. **Halucynowane API dominowało w porażkach** (wykonawca 1, 2, 3, 13, 14, 19–24, 26, 28, 30–32, 39, 40, 44–45, 49–51: zły konstruktor, brakujący `using`, wymyślony człon/enum, prywatne API, przestrzeń nazw testów w kodzie produkcyjnym). Nota "zmień tylko tę linię" po rollbacku kończyła się przepisaniem pliku z nowymi wymysłami (14). To, co robił nadzorca ręcznie — otwierał deklarację i wklejał ją do noty — robi teraz runner: `context.inject` z komunikatu kompilatora (brakujący typ → przestrzeń nazw i `using`/`import`; zły konstruktor/człon → prawdziwa powierzchnia publiczna typu; podpowiedzi `output_hints` profilu), także W TURZE, w której pojawia się błąd (wynik `check`). Plus: linia `DELIVERABLE MISSING` (wykonawca 18, 38, 42: napisał tylko testy / tylko kopie spec, nigdy własnego pliku), reguły w prompcie wykonawcy, `START.md` i profilu dotnet, `autopilot.retry_from: "previous"` (opcja).
5. **Nadzór ręczny był niewidoczny dla narzędzi.** `flow wait` po ręcznym `flow run` zwracał stary werdykt (narzędzia 8) → `WORKER_DONE`; niezacommitowane dokumenty/`HINTS.md` nadzorcy blokowały `flow gates` (narzędzia 10) → baseline brudnych ścieżek sprzed sesji; wykonawca kasował dokument nadzorcy, żeby `git status` był czysty (wykonawca 34) → polityka operacji na plikach (`rm`/`del`/`mv`/`git rm` poza `Files` zablokowane, reguła "dirty tree to sprawa nadzorcy").

### 22.2 Pozycja po pozycji

| Pozycja raportu | Werdykt | Co i gdzie |
|---|---|---|
| Narzędzia 1 (red_check, zero testów) | NAPRAWIONE | `gates.filter_targets_new_file`: ścieżka, nazwa pliku, klasa kwalifikowana albo `FullyQualifiedName~X` wskazujące plik z `Files`, którego jeszcze nie ma |
| Narzędzia 2 (obj/bin w niezmienniku) | NAPRAWIONE | `invariants.GENERATED_DIRS` + `invariants.generated_dirs`, dopasowanie po segmencie ścieżki |
| Narzędzia 3 (lint a pliki nowe) | NAPRAWIONE | rozmiar sprawdzany tylko dla plików śledzonych przez git (lub gdy nie ma HEAD); bramka `sizes` nadal limituje wynik |
| Narzędzia 4, wykonawca 17, 39, 42, 43 (token strażniczy) | NAPRAWIONE + ZŁAGODZONE | `testgate.literal_views`: token szukany też w źródle po cofnięciu cytowania (`\"`, `""`); prompt wykonawcy mówi, że token ma wystąpić dosłownie. Token KOŃCZĄCY się cudzysłowem w raw-stringu C# (wykonawca 42) pozostaje kłopotliwy: PLAN — nie wymagaj takich tokenów (sekcja 22.3) |
| Narzędzia 5 (flaky_retries) | NAPRAWIONE | pętla do `gates.flaky_retries` w obu miejscach; zero testów / błąd budowy nigdy nie jest powtarzany |
| Narzędzia 6, wykonawca 15, 19, 23, 24, 36, 39, 47 (diff ucięty/pusty) | NAPRAWIONE | `work.patch` (prawdziwy, binarnie bezpieczny, sprawdzony `git apply`) + `files/`; `.diff` zostaje tylko jako skrót dla człowieka; `flow recover` |
| Narzędzia 7 (bezpiecznik) | NAPRAWIONE | `first_error_fingerprint(..., specific=True)` pomija boilerplate runnera; bez konkretnej linii błędu brak odcisku |
| Narzędzia 8 (`wait` po ręcznym `run`) | NAPRAWIONE | `tmp/flow/worker-session.json`; `WAIT: WORKER_DONE` (exit 8), żywy ręczny wykonawca = zdrowy TIMEOUT, zniknięty = DIED |
| Narzędzia 9 (amend spec) | NAPRAWIONE | `flow amend --spec Sxx PATH --reason … [--from FILE]` |
| Narzędzia 10 (brudne dokumenty nadzorcy) | NAPRAWIONE (ścieżka ręczna) | baseline sesji; pod autopilotem drzewo jest czyste z definicji, więc nic się nie "przenosi". `flow done`/`commit` nadal commituje wszystko — dokumenty commituj osobno PRZED krokiem |
| Wykonawca 1, 2, 3, 13, 19–24, 26, 28, 30–32, 39, 44–45, 49–51 (halucynowane API, brakujące `using`, prywatne API, przestrzeń nazw testów w produkcie) | ZŁAGODZONE | `context.inject` (w turze i w nocie), `output_hints` dotnet (6), reguły dotnet, reguła "przeczytaj definicję, zanim użyjesz" w prompcie i `START.md`. Skuteczność na prawdziwych komunikatach kompilatora: NIEZWERYFIKOWANE |
| Wykonawca 14 (nota → przepisany plik) | ZŁAGODZONE | `autopilot.retry_from: "previous"` (opcja, domyślnie wyłączona — nie zmierzona) + nota jako FAKT (sekcja 7.3) |
| Wykonawca 18, 38, 42 (tylko testy/kopie spec, nigdy własny plik) | ZŁAGODZONE | `DELIVERABLE MISSING:` na czele noty; przy przejęciu deleguj tylko brakujący plik (`flow recover` zwraca resztę) |
| Wykonawca 34 (kasowanie dokumentu) | NAPRAWIONE | `wtools.Policy.file_op_violation` + `git rm|mv|add` w BLOCK + reguły w prompcie/`START.md` |
| Wykonawca 10, 13, 20, 21, 29, 31 (atrapa zamiast implementacji, odwrócona flaga, kolejność, współbieżność, własność zasobu) | ZŁAGODZONE | `RISK:` dla przyznania się do atrapy w komentarzu (`simplified … we'll assume`, `for now`, `placeholder`) kieruje review; reszta to granica modelu 32k — łapią to testy specyfikacji i review, nie bramka |
| Wykonawca 4, 5, 6, 8, 9, 12 (semantyka wbrew specyfikacji, kultura) | PROJEKT / granica modelu | wykrywają to testy specyfikacji (tak było); reguła o `InvariantCulture` w profilu dotnet |
| Wykonawca 7 (pliki testów 321–338 linii) | ZŁAGODZONE | bramka `sizes` łapie; reguła dotnet: kompaktowe helpery / `[Theory]` zamiast Arrange w każdym teście |
| Wykonawca 16, 46 (niemożliwe asercje) | NAPRAWIONE + PLAN | `green-check`, `amend --spec`; PLAN: sonda biblioteki przed zamrożeniem asercji, nie `IsType<T>` na interfejsach (sekcja 22.3) |
| Wykonawca 33, 38, 44 (ścieżki względne z `bin/` — TRZY razy mimo HINTS) | ZŁAGODZONE | reguła dotnet + `output_hints` (remedium dokładnie w wyniku `check`, w turze błędu) |
| Wykonawca 35, 49, 52, UI 48–52 (WPF: niepokazane okno nie realizuje bindingów; `Closed` czyści hasło przed odczytem; surowe kody błędów w UI) | PLAN | to klasa błędów, które łapie dowód GUI (`flow proof`, sekcja 11.1) — tylko jeśli scenariusz klika tak jak użytkownik i sprawdza przejście wartości przez okno; `builder/PROMPT.md` wymaga scenariuszy z "okrążeniem wejścia" i tabeli kod błędu → komunikat |
| Wykonawca 37, 41 (zimny odczyt sprzętu) | PROJEKT | poprawka produktu; w narzędziach: prawdziwy `gates.flaky_retries` (3) |
| Wykonawca 50–51, 45 (usługa systemowa, elevacja, wyciekłe poświadczenia) | PLAN | zadanie dla architekta: bramki, które dotykają globalnego stanu systemu, wymagają higieny i uprawnień (22.3); szablon tego nie wykryje |
| Środowisko 1 (restart sesji zabija autopilota; "adopt/discard") | NAPRAWIONE + NIEZWERYFIKOWANE | `flow discard`, `flow recover`; start z `CREATE_BREAKAWAY_FROM_JOB` na Windows (z powrotem do starych flag, gdy job go odrzuca) — hipoteza przyczyny, do sprawdzenia na Windows |
| Środowisko 2 (eskalacja do Gemini, limity) | NAPRAWIONE (obsługa) + NIEZWERYFIKOWANE (flagi) | sekcja 21.5; flagi `--approval-mode yolo --skip-trust` (v0.72.0) pochodzą z raportu, preset zostaje przy bezpieczniejszym `auto_edit` |

### 22.3 Co z tego wynika dla planisty / architekta (`builder/PROMPT.md`)

- Test specyfikacji to hipoteza o świecie. Przed zamrożeniem asercji, której prawdziwość zależy od zachowania biblioteki/platformy (nowe linie, kultura, kolejność, ścieżki, uprawnienia), planista pisze sondę (kilka linii) i zapisuje wynik; dla kroku o większym ryzyku dostarcza szkic rozwiązania i uruchamia `flow green-check`.
- Nigdy `Assert.IsType<T>` dla typu bazowego/interfejsu (nie przejdzie dla żadnej implementacji): `IsAssignableFrom<T>`.
- Token strażniczy ma być tekstem, który MOŻE wystąpić dosłownie w źródle docelowego języka (bez końcowego cudzysłowu w raw-stringach C#, bez konstrukcji, których język nie zapisze).
- Scenariusze GUI: "okrążenie wejścia" (wpisz → OK → zamknij → sprawdź, co dostał właściciel okna), także dla okien niepokazanych; każdy kod błędu protokołu ma komunikat dla użytkownika (tabela w specyfikacji, nigdy surowy kod).
- Testy, które dotykają globalnego stanu systemu (usługi, magazyn poświadczeń, nazwane potoki), sprzątają po sobie, a plan mówi, czy bramki wymagają uprawnień administratora i zatrzymanej usługi.
- Przejęcie kroku zaczyna się od `flow recover`, nie od `.diff`.

### 22.4 Czego nie zmierzono

Nic z tego nie było uruchomione z prawdziwym modelem, kompilatorem .NET, Gemini CLI ani na Windows. Skuteczność `context.inject` na prawdziwych komunikatach kompilatora, efekt `autopilot.retry_from` na odsetek zdanych kroków, flagi i komunikaty o limitach Gemini CLI oraz breakaway z job object — `todo.md` B4. Sam raport (`worflow_issues.md`) jest prywatny i nie należy do repozytorium.


## 23. Doradca blokerów i łańcuch modeli (v2.5)

**Problem z terenu:** „pojawił się bloker i wszystko zdechło; w ogóle nie było eskalacji do Gemini”. Przyczyny znalezione w kodzie (nie w logach — projektu testowego nie było na tej maszynie): (1) próba `escalation` była po cichu zamieniana na próbę lokalnego wykonawcy, gdy `escalation.enabled` = false (domyślnie i w presecie `remote`) albo CLI nie było w PATH — jedna linia w logu, nic w stanie; (2) najczęstsze blokery kończyły przebieg zanim ktokolwiek został zapytany: czerwony red-check / baseline w preflighcie (przed jakąkolwiek próbą), SPEC SUSPECT, ostatnia nieudana próba — wszystkie to `Halt`.

### 23.1 Jak to działa teraz

```
flow start
  ADVISOR: ON - gemini, models gemini-2.5-pro > gemini-2.5-flash > ..., up to 3 round(s) per blocker; blocker packs ... are sent to the CLI's cloud provider
  S05: próba 1 (Qwen) -> FAIL -> próba 2 (Qwen, notatka) -> FAIL
       -> DORADCA (runda 1/3): pakiet tmp/flow/S05-blocker.md  ->  ADVICE: CLASS HINT, CAUSE ..., FIX ...
       -> próba 3 (Qwen; porada prowadzi hint)  -> FAIL -> DORADCA (runda 2/3, widzi co dała porada nr 1) -> próba 4 ...
       -> po 3 radach: ostatni szczebel = eskalacja z edycją (Gemini zmienia pliki), jeśli plan ją ma i działa
       -> inaczej STOP z dossier (AUTOPILOT_STOP.md: sekcja „Advisor”)
```

- **Pakiet blokera** (`tmp/flow/Sxx-blocker.md`) — deterministyczny, ograniczony: reguły gry i format odpowiedzi, krok (dosłownie), pliki kontraktu do przeczytania (`AGENT/spec-tests/Sxx/...`, skrypty Accept), brief zbudowany maszynowo, pierwsze błędy każdej próby (ostatnia szerzej), gdzie leżą pełne pliki wykonawcy (`...-work/files/`), „co wynikło z wcześniejszych porad”, fakty z `context.inject`. „Wszystko co niezbędne, nic ponadto”: doradca sam otwiera pliki projektu, gdy potrzebuje więcej (działa w katalogu projektu).
- **Odpowiedź** to jeden blok `ADVICE-BEGIN ... ADVICE-END`: `CLASS` (**HINT** — wykonawca da radę, także gdy błędny jest tekst kroku (porada go nadpisuje); **SPEC_DEFECT** — zamrożony test/Accept jest błędny lub niemożliwy; **ENV** — narzędzia/platforma), `CAUSE` (z plik:linia), `FIX` (numerowane zmiany, ≤ 1200 znaków), `DO-NOT`, `AMEND`. Szablon odesłany z powrotem nie jest poradą.
- **HINT** → porada otwiera `tmp/flow/Sxx-hint.md` (przed notatkami z nieudanych prób; nigdy do `AGENT/HINTS.md`, który czyta każdy krok), a **wykonawca sam ją składa**; bramki oceniają jak zawsze. **SPEC_DEFECT / ENV** → stop z diagnozą i gotowym poleceniem (`flow amend --spec ...`); to zmiana kontraktu albo środowiska, więc decyduje człowiek — kolejne próby wykonawcy nic by nie dały.
- **Strażnik**: doradca jest „tylko do odczytu” z umowy i ze strażnika — zmiana drzewa jest cofana (kopia w `tmp/flow/Sxx-advisor-wrote-N/`), a gdy cofnięcie się nie uda — stop.
- **Blokery z preflightu** (red-check, baseline, static): nie ma jeszcze próby, więc doradca je DIAGNOZUJE i przebieg staje z diagnozą. Ten sam bloker po restarcie nie kosztuje kolejnego zapytania (`blocker_key`: rodzaj + powód + pierwszy błąd + commit) — porada jest pokazana ponownie.
- **SPEC SUSPECT** nie zatrzymuje od razu: o tym, czy winny jest test, czy wykonawca, rozstrzyga doradca (SPEC_DEFECT → stop; HINT → wykonawca kontynuuje, a heurystyka jest wyłączona dla tego kroku).
- **Ręcznie:** `flow advise Sxx [--note "co zaobserwowałem"]` (po stopie). Porada HINT, której nikt jeszcze nie próbował, otwiera PIERWSZĄ próbę kroku przy następnym `flow start` (tylko gdy tekst kroku i spec-testy się nie zmieniły — skrót w `blockers.jsonl`).
- **Awaria doradcy**: pusta/nieczytelna odpowiedź → runda przepada, przebieg idzie dalej z lokalną notatką (WARN); wyczerpane limity WSZYSTKICH modeli → stop WZNAWIALNY („advisor unavailable”, nic nie przepada, po `flow start` krok jedzie dalej).

### 23.2 „Musimy mieć pewność” — co jest gwarantowane

1. Przebieg **nie kończy się po cichu**: każdy raport stopu ma sekcję `## Advisor` — co zapytano i co odpowiedziano, albo `NOT consulted ... <powód>` (doradca wyłączony / brak CLI / to nie bloker kodu).
2. Pierwsze linie każdego przebiegu (i `flow start`, `flow doctor`) mówią `ADVISOR: ON|OFF - <dlaczego>`. Wpis `escalation` w `attempt_plan`, który nie może być eskalacją, jest ogłaszany (`WARN` + zdarzenie `escalation_downgraded`).
3. `advisor.required: true` (presety `one-card` i `strata` je ustawiają) → `flow start` i autopilot **odmawiają startu**, gdy doradca nie działa (wyłączony, brak CLI w PATH). Nie ma „cichego” przebiegu bez drugiej opinii.
4. Blokery niewykonalne dla wykonawcy (test, środowisko) **nie palą prób** — kończą się diagnozą.
Czego NIE da się zagwarantować: że porada Gemini jest dobra (dlatego bramki, 3 rundy i dossier), ani że zawsze jest limit na modelu.

### 23.3 Łańcuch modeli (`escalation.models`)

W planie Gemini jest kilka modeli, a najmocniejsze mają najmniejszą kwotę. `escalation.models` (od najmocniejszego) działa dla doradcy i dla eskalacji z edycją: model z wyczerpanym dziennym limitem dostaje **blokadę** do czasu resetu, który CLI sam podaje („reset after 13h 2m”; inaczej `escalation.exhausted_hold_sec`, 1 h), a sesja idzie dalej z następnym modelem — automatycznie. Trwałe 503/429 (po ponowieniach) i nieznana nazwa modelu też przekazują dalej (krótka blokada / 6 h). Blokady są w `tmp/flow/agent-models.json`: następne sesje pomijają martwy model od razu i wracają do mocnego, gdy blokada wygaśnie. Dopiero gdy WSZYSTKIE modele są wyczerpane → `LLM_DOWN` (stop wznawialny, nazywa je). `{model}` w `escalation.cmd` jest podstawiane, w przeciwnym razie wstawiane jest `-m <model>` (`escalation.model_flag`). Słabszy model daje słabszą poradę — nazwa modelu jest w rekordzie porady i w raporcie.

### 23.4 Konfiguracja

| klucz | domyślnie | znaczenie |
|---|---|---|
| `advisor.mode` | `auto` | `auto` = działa, gdy jest CLI agenta w PATH; `off` = nigdy |
| `advisor.required` | `false` (`one-card`, `strata`: `true`) | odmowa startu, gdy doradca nie działa |
| `advisor.rounds` / `advisor.worker_attempts` | 3 / 1 | rund porad na bloker / prób wykonawcy po każdej poradzie |
| `advisor.on_blocked` | true | próba wykonawcy zakończona BLOKADĄ od razu prosi o poradę (pozostałe próby lokalne są pomijane) |
| `advisor.final_advice` | false | jeszcze jedna porada tuż przed pierwszą eskalacją edytującą (prowadzi ją); niedostępny doradca nie zatrzymuje eskalacji |
| `escalation.attempts` | 1 | ile prób eskalacji edytującej kończy drabinkę (1..10) |
| `autopilot.vacuous_red_check` | "stop" | "run": krok, którego spec-testy przechodzą już przed startem (zrobił to wcześniejszy krok), idzie mimo to (WARN), decydują bramki |
| `advisor.cmd` | — | inna komenda niż `escalation.cmd` (np. tryb tylko do odczytu) |
| `advisor.timeout_sec`, `advisor.max_chars` | 600, 12000 | limit sesji, rozmiar pakietu |
| `advisor.preflight` | `true` | diagnozuj też red-check/baseline przed krokiem |
| `escalation.models`, `escalation.model_flag` | —, `-m` | łańcuch modeli (od najmocniejszego) |
| `escalation.exhausted_hold_sec`, `escalation.transient_hold_sec` | 3600, 600 | blokada, gdy CLI nie podało czasu resetu / po trwałym 503 |

Drabinka: próby planu PRZED pierwszym wpisem `escalation` → `rounds` × [porada + `worker_attempts` prób] → eskalacja z edycją jako ostatni szczebel (jeśli plan ją ma i działa). `--max-attempts` ogranicza liczbę prób (porady się nie liczą).

### 23.5 Prywatność i koszt

Pakiet blokera zawiera fragmenty kodu i wynik testów — **idą do chmury dostawcy CLI**. Doradca działa więc tylko wtedy, gdy CLI agenta jest skonfigurowane (świadomy wybór); `ADVISOR: ON` mówi to wprost. Koszt: jedno wywołanie na rundę (do 3 na krok), ten sam bloker po restarcie nie jest pytany ponownie.

### 23.6 Niezweryfikowane (todo.md B6)

Prawdziwy Gemini CLI: flagi (`-m`, `--approval-mode`), czy istnieje tryb tylko do odczytu (wtedy `advisor.cmd`), treść komunikatów limitu i „model not found”, nazwy modeli w planie (przykład w presecie `one-card` jest przykładem). Jakość porad na prawdziwych blokerach (czy wykonawca 32k je stosuje; czy 1 próba na poradę wystarcza — `advisor.worker_attempts`). Wszystko inne przeszło testy z atrapą agenta i atrapami wykonawcy (58 testów w `selftest/test_advisor.py`).

## 24. Zmiany po zakończeniu projektu: `flow change` (v2.6)

**Problem:** po „gotowe” prawie zawsze są poprawki. Wejściem było ręczne pisanie kroków (`flow amend --add`) albo prośba do nadzorcy. Teraz wejściem jest **plik z opisem zmiany**: co zmienić, czego nie ruszać, po czym poznasz sukces.

### 24.1 Jak to działa

```
CHANGES.md                              (Twój opis zmiany; może być nieśledzony przez git)
flow change CHANGES.md                  (albo: flow start --change CHANGES.md  /  flow autopilot --change CHANGES.md — TYLKO planują)
  przed pytaniem (nic nie kosztuje): plik jest i coś mówi, autopilot nie działa, jest CLI agenta w PATH, git z CZYSTYM drzewem,
                                     obecny plan się lintuje i NIE MA otwartych kroków, baseline (build + testy) ZIELONY
  runda 1..3 (change.rounds):
     planista -> tmp/flow/change/out/: STEPS.new.md, spec-tests/Sxx/..., solution/Sxx/... (WZORCOWE rozwiązanie), acceptance/, dod.add.md, NOTES.md
     maszyna -> struktura -> lint planu -> SANDBOX (kopia projektu z własnym git): dla każdego nowego kroku
                red-check (zamrożone testy MUSZĄ padać przed krokiem), potem rozwiązanie wzorcowe + zamrożone testy
                przez WSZYSTKIE bramki autopilota (flow gates Sxx, z pełną regresją) i commit w sandboxie
     uwagi maszyny wracają do planisty w pakiecie następnej rundy (poprawia na miejscu)
  OK:  kroki dopisane do AGENT/STEPS.md, testy w AGENT/spec-tests/Sxx/, AGENT/CHANGES/NNN-slug.md, wpis w DEVIATIONS.md,
       usunięte AGENT/DONE, jeden commit (razem z plikiem opisu zmiany)
  TY:  czytasz kroki i NOTES.md planisty (założenia, ryzyka, pytania) -> flow plan-approve -> flow start
```

Przełącznik `--change` **tylko planuje** i nigdy nie uruchamia pętli: zatwierdzenie planu zostaje człowiekowi, a autopilot rusza dopiero po nim — to świadoma decyzja (plan wygenerowany przez model, którego nikt nie przeczytał, byłby wykonany bez nadzoru). `flow status` po `flow change` pokazuje `PLAN_REVIEW`.

### 24.2 Co maszyna sprawdza, zanim cokolwiek trafi do projektu

1. **Struktura**: tylko NOWE kroki z dokładnie następnymi numerami (skończonych kroków nie wolno zmieniać), każdy zadeklarowany `Spec-tests` istnieje, każdy plik z `Files` ma wersję wzorcową, brak niebezpiecznych ścieżek (`..`, bezwzględne, `AGENT/`, `tmp/`, `.git/`), krok `code|data|refactor|ui` ma niezależne testy (`Spec-tests` albo `Accept`), nowe punkty Definition of done kontynuują numerację.
2. **`flow lint`** całego planu (rozmiary, przypadki testowe z wartościami, `Covers` / pokrycie DoD, scenariusze).
3. **Sandbox**: kopia projektu (pliki śledzone + nieśledzone nieignorowane; bez `tmp/` i `.git/`) z **własnym repozytorium git**. Dla każdego kroku po kolei, tak jak zrobi to autopilot: `red-check` → pliki wzorcowe + zamrożone testy → `flow gates Sxx` = **każda bramka autopilota** (lista `Files`, rozmiary, analiza statyczna, linie `Command:`, gęstość asercji i tokeny strażnicze testów, skrypty `Accept`, mutacje jeśli włączone, **pełna regresja** starych testów i wcześniejszych nowych). Zmiana, która psuje stare zachowanie, o którym nikt nie pomyślał (np. stary test zakłada coś, co zmiana unieważnia), wychodzi **tu**, a nie w środku nocnego przebiegu. Pierwsza wersja sprawdzała tylko linie `Command:` i przepuściła plan, który autopilot potem odrzucił (gęstość asercji) — znalazł to test end-to-end; teraz działają prawdziwe bramki.
4. **Pozostałości po poprzedniej rundzie** w `out/` (numer kroku, którego już nie ma; test, którego krok już nie wymienia; plik wzorcowy spoza `Files`; skrypt `Accept`, którego nikt nie uruchamia) są IGNOROWANE, a raport mówi które — nie trafiają do projektu ani do sandboxu (dowód obejmuje dokładnie to, co wykonawca mógłby napisać). Planista, który na uwagi nie zmienił niczego, dostaje o tym uwagę.
5. **Otwarte kroki** blokują `flow change` (exit 2): sandbox odtwarza tylko NOWE kroki, więc nie ma w nim kodu niedokończonych — dokończ je (`flow start`) albo zmień plan przez `flow amend`.
6. **Dowiązania symboliczne** w `out/` wskazujące poza `out/` są uwagą (skopiowałyby do projektu obcą zawartość: klucz, konfigurację).
7. **Strażnik drzewa**: planista pisze tylko w `tmp/flow/change/out/`; zmiana plików projektu jest cofana (praca zachowana w `tmp/flow/change/planner-wrote/`), także gdy plik opisu był nieśledzony.

### 24.3 Decyzje, o których musisz wiedzieć

- **Rozwiązanie wzorcowe to dowód, nie część projektu** (zostaje w `tmp/flow/change/out/solution/`). Wykonawca implementuje krok sam, a bramki oceniają jak zawsze. Zamrożone testy planisty są niezależne od implementacji wykonawcy — to ten sam mechanizm co `Spec-tests` + `green-check`, tylko zautomatyzowany dla całej zmiany.
- **Istniejące testy sprzeczne ze zmianą**: planista ma je znaleźć i zaplanować krok z `Allow-test-change: yes` (test pod `Files`, zaktualizowana wersja we wzorcu). Jeśli tego nie zrobi, regresja w sandboxie to wykryje i wróci jako uwaga.
- **Zastosowanie jest atomowe**: każda awaria przy dopisywaniu przywraca drzewo dokładnie do stanu sprzed (łącznie z nieśledzonym plikiem opisu); nieudana zmiana (`CHANGE: FAIL`, exit 1) niczego w projekcie nie zmienia. `--dry-run` planuje i waliduje, ale nic nie stosuje.
- **Plik opisu jest commitowany razem ze zmianą** (drzewo zostaje czyste dla `flow start`); `AGENT/CHANGES/NNN-slug.md` zachowuje go słowo w słowo, wraz z tym, co sprawdzono, i z założeniami / pytaniami planisty.
- **Planista używa `escalation.cmd`** (musi móc pisać pliki), nie `advisor.cmd` (może być trybem tylko do odczytu); można dać osobne `change.cmd`. Łańcuch modeli jak w v2.5: model z wyczerpanym limitem jest pomijany, następny przejmuje; wszystkie wyczerpane → `CHANGE: STOPPED` (exit 3), nic nie zmienione.
- **Prywatność**: opis zmiany i fragmenty kodu idą do chmury dostawcy CLI. Rozwiązanie wzorcowe jest wykonywane u Ciebie jak każdy wygenerowany kod: w KOPII projektu, z usuniętymi z środowiska poświadczeniami — **to nie jest piaskownica systemu operacyjnego**.

### 24.4 Konfiguracja `change.*` i kody wyjścia

| klucz | domyślnie | znaczenie |
|---|---|---|
| `change.rounds` | 3 | rund planista ↔ maszyna (`--rounds N`) |
| `change.timeout_sec` | 1500 | limit jednej sesji planisty |
| `change.max_new_steps` | 12 | najwięcej nowych kroków z jednego opisu (więcej → rozbij opis na dwa) |
| `change.max_request_chars` | 20000 | ile opisu trafia do pakietu |
| `change.require_independent_tests` | `true` | krok `code|data|refactor|ui` musi mieć `Spec-tests` albo `Accept` |
| `change.cmd` | — | inna komenda niż `escalation.cmd` |

Exit: 0 zaplanowano (albo `--dry-run`), 1 wynik nie przeszedł walidacji po ostatniej rundzie / nie dało się zastosować, 2 odmowa przed pytaniem, 3 limit dostawcy. Linia wyniku: `CHANGE: OK|FAIL|STOPPED|DRY RUN ...`.

### 24.5 Niezweryfikowane (todo.md B7)

Prawdziwy Gemini CLI **zapisujący pliki** w trybie zatwierdzeń (musi pozwalać na zapis w `tmp/flow/change/out/`; nie włączaj trybów „yolo” bez świadomej decyzji), jakość prawdziwych planów (czy planista znajduje stare testy sprzeczne ze zmianą, czy 3 rundy wystarczają), ciężkie stosy (.NET / npm: sandbox to pełna kopia i pełny build; katalogi ignorowane przez git, np. `bin/`, `obj/`, `node_modules/`, nie są kopiowane, więc pierwszy przebieg odtwarza je od zera), Windows. Wszystko inne przeszło testy z atrapą agenta (50 testów w `selftest/test_change.py`, w tym end-to-end: `flow change` → `plan-approve` → autopilot kończy nowy krok).

## 25. Poprawki z zewnętrznego przeglądu (v2.6.1)

Zewnętrzny przegląd statyczny wersji 2.6.0 (jego tekst nie należy do repozytorium) został sprawdzony twierdzenie po twierdzeniu względem kodu. Zasada: naprawiamy tylko to, co potwierdzone, każdą poprawkę z testem regresyjnym, który na starym kodzie jest czerwony
(`selftest/test_review.py`, 48 testów; każdy sprawdzony mutacją: zepsuty kod → czerwony test), a to, czego nie da się zweryfikować bez Windows, zapisujemy jako niezweryfikowane (`todo.md` B8, `selftest/TARGET_MACHINE_PROMPT.md` krok 22).

Co się zmieniło w zachowaniu (reszta w CHANGELOG.md, 2.6.1):
- **Numeracja prób ciągnie się po restarcie.** Pierwsza próba po `flow start` na zatrzymanym kroku to N+1 (nie 1): dowody wcześniejszego przebiegu (`Sxx-attemptN.*`, `-work/`) nie są nadpisywane ani mieszane z nowymi, doradca widzi naprawdę najnowszą próbę, a `FLOW_ATTEMPT` (zmiana temperatury / seeda wykonawcy) rośnie dalej. Porada z `flow advise` jest „zużyta” dopiero, gdy próba z nią naprawdę się odbyła (nie przy padniętym endpoincie).
- **CLI czytające prompt ze stdin** idzie przez `proc.run(input_text=...)` jak każde inne dziecko (rozwiązuje `gemini.cmd`, zabija CAŁE drzewo przy timeoucie, działa w katalogu projektu). Na Windows prompt w argumentach wrappera `.cmd`/`.bat` jest ODMAWIANY z podpowiedzią `prompt_via: "stdin"` (cmd.exe tnie linię na 8191 znakach i interpretuje `& | < > ^ %`).
- **Kilka komend `flow check` w jednym kroku:** liczba wykonanych testów jest sumowana, a bramka mutacji używa wszystkich filtrów.
- **`flow doctor`:** `change planner` bez żadnego skonfigurowanego CLI to `OK ... not configured (optional)`; WARN tylko wtedy, gdy skonfigurowane CLI nie jest w PATH.
- **Windows (tylko atrapa platformy):** `CREATE_NO_WINDOW` we wszystkich dzieciach, cache `proc.cmdline` (30 s), ostrzeżenie w `flow start`, gdy host nie pozwolił na breakaway, `core.longpaths`, `PYTHONPATH` sandboxu.

Twierdzenia, które okazały się błędne albo częściowo błędne, i lista rzeczy świadomie niewdrożonych: CHANGELOG.md, 2.6.1.

## 26. Jeden lokalny silnik, jeden model, dwie role (`strata`, v2.7)

Preset `strata` (`flow preset strata --apply`, `install.py --preset strata`): lokalny silnik zgodny z API OpenAI (np. Strata, `http://127.0.0.1:8080/v1`) trzyma JEDEN model w pamięci i obsługuje obie role. Nie ma Ollamy, nie ma przełączania modeli
(`gpu.swap: off`). Warstwy zostają: coder (`worker`) → nadzorca (`supervisor`: review każdego kroku, triage, podpowiedzi) → agentowe CLI w chmurze, domyślnie Claude (doradca przy blokerze, ostatnia próba kroku). Wspólne są tylko wagi.

### 26.1 „Sesje”: co naprawdę jest czym

W szablonie NIE ma sesji po stronie silnika. Każde wywołanie to osobne, bezstanowe żądanie HTTP z pełną listą wiadomości; „rozmowa” istnieje tylko w pamięci procesu, który ją prowadzi.
- **Coder:** jedna rozmowa na PRÓBĘ kroku, nie na projekt ani nawet nie na krok. Autopilot uruchamia `flow run Sxx` jako nowy proces; ten buduje świeży kontekst (prompt systemowy + reguły + opis kroku + notatka o poprzedniej porażce) i prowadzi pętlę
  narzędzi (do `max_turns`, historia przycinana do `hist_tokens`). Po zakończeniu próby proces znika, a z rozmowy zostaje tylko zapis w `tmp/flow/Sxx-transcript.jsonl`. Kolejna próba zaczyna od zera.
- **Nadzorca:** w ogóle nie ma rozmowy. Każde wywołanie (`llm.ask`: review, triage, split, plan) to jedno żądanie `system + user` ze świeżym kontekstem; to, co ma wiedzieć (diff, spec, błąd), wkładamy do promptu. Ciągłość zapewniają PLIKI (`STEPS.md`,
  `LOG.md`, notatki prób, podpowiedzi), nie pamięć czatu. To celowe: okno 32K i oszczędność tokenów.
- **Agentowe CLI w chmurze:** każde uruchomienie CLI to osobne, jednorazowe wywołanie z plikiem zadania (`tmp/flow/Sxx-blocker.md`).

### 26.2 Co się dzieje przy „przełączeniu” roli

- Jeden model, jeden silnik: nic się nie przełącza i nic nie ląduje w RAM. Wagi są cały czas w VRAM; z jednej roli na drugą zmienia się tylko prompt. Autopilot nie wysyła żądań dwóch ról równolegle do jednego silnika: review i triage
  idą MIĘDZY próbami coder, a nie w trakcie.
- **Zmierzone na Strata** (`strata-q4-lite-serve-0`, preset `Qwen4-Compact-32K`, 2026-12-10; silnik osiągalny z maszyny z flow przez tunel, więc to pomiar „od strony flow”): `total_slots: 1`, kontekst 32768. Przez `/v1/chat/completions` silnik
  **nie używa ponownie promptu w ogóle**: `timings.cache_n` i `reused` w `/metrics` wynoszą 0 w 57 żądaniach (identyczne powtórki, kontynuacja rozmowy, dwa różne prompty systemowe na przemian, tryb strumieniowy, `cache_prompt`, `id_slot`,
  `user`, z promptem systemowym i bez). Prefill ≈ 1300-1400 tok/s (≈ 0,74 ms/token, liniowo od 3K do 31K tokenów), decode na kodzie (900 tokenów) ≈ 98-113 tok/s do 16K kontekstu i ≈ 82 tok/s przy 27K (dekodowanie spekulatywne, 70-85% szkiców przyjętych); `doctor --probe` pokazuje ok. 48 tok/s, bo to dolna granica z krótkiej odpowiedzi wliczająca narzut. Dla porównania Ollama miała wg użytkownika ok. 24 tok/s (liczba użytkownika, niemierzona tutaj). Przy domyślnym rozumowaniu to samo zadanie (moduł LRU z testami) zużyło wszystkie 900 tokenów limitu na samo rozumowanie, zanim powstał kod: stąd jawne `max_tokens` 12288 / 16384 w presecie. Skutki: (1) przełączanie ról niczego nie dokłada, bo nic nie jest cache'owane
  (coder → review → coder kosztuje tyle co zawsze); (2) każda tura codera płaci pełny prompt: w prawdziwym kroku 11 tur po 2,2-3,3K tokenów trwało po ≈ 3 s przy 15-60 tokenach wyjścia, czyli ≈ 35 s z 90 s kroku to ponowne czytanie tego samego
  prefiksu, a koszt rośnie z długością historii. Interfejs Strata opisuje cache ostatniej rozmowy i opcję `--conversation-cache-mib` dla „agentów na zmianę”; przez API nie uruchomiło się nic. Sprawdzone do końca: opcja `--conversation-cache-mib` jest przyjmowana przez `strata launch`, ale w logu silnika `strata-q4-lite` 0.1.77 jej nie ma w wierszu poleceń procesu (trzy starty), więc dla tego silnika nic nie robi (otwarte w `todo.md`, B9). Do pomiaru służyły
  trzy małe skrypty `urllib` (zimny/ciepły/naprzemienny prompt, kontynuacja rozmowy, strumień) i `GET /metrics` (`conversation_cache.requests_reused`); `/v1/models`, `/health`, `/props`, `/slots`, `/metrics`, `/config` to odczyty bez efektów ubocznych.

### 26.2a Rozumowanie modelu (koszt i jakość review)

Qwen4 domyślnie rozumuje, a backend `openai` szablonu nie wysyła żadnego pola, które to reguluje (`think` obsługuje tylko Ollama). Strata przyjmuje `reasoning_effort` (`none`/`low`/…) i `chat_template_kwargs.enable_thinking`; `think` i `enable_thinking`
na najwyższym poziomie ignoruje. Review jednego pliku z 4 liniami kodu zużyło 6260 tokenów wyjścia (48,8 s), a limit nadzorcy to 8192. `flow bench` (3 przebiegi na poziom, 8 błędów podłożonych + 4 wabiki; wstrzyknięcie pola tymczasowym wrapperem, bez zmiany
szablonu):

| `reasoning_effort` | caught | false alarms | s / review |
|---|---|---|---|
| domyślne (rozumuje) | 8/8, 8/8, 8/8 | 0/4 | 3,0-3,3 |
| `low` | 8/8, 8/8, 7/8 | 0/4 | 1,7-1,8 |
| `none` | 6/8 w każdym przebiegu (B1, B5) | 0/4 | 1,0-1,1 |

To dolna granica (małe przypadki), nie dowód jakości na prawdziwym kodzie. Decyzja użytkownika: jakość przed budżetem (praca nocna), więc zostaje domyślne rozumowanie. Brak pola daje to samo co jawne `high` (bench x2: 8/8 i 0/4 w obu; średnia tokenów
wyjścia na review: domyślne 359 i 381, `high` 319 i 306), a wyższego poziomu ta rodzina modeli nie ma. Prawdziwe ryzyko jakości to obcięcie limitem tokenów, nie poziom rozumowania: stąd jawne, wyższe `max_tokens` w presecie (silnik przyjmuje je nawet ponad kontekst i skraca), patrz `todo.md`, B9.
- Dwa modele na jednej karcie (`one-card`, Ollama): to wtedy `gpu.py` jawnie zwalnia model (`keep_alive: 0`) i ładuje drugi; zwolniony model może zostać w pamięci podręcznej systemu (RAM), więc kolejne wczytanie bywa szybsze, ale to zależy od systemu.

### 26.3 Co się pogarsza i czym to równoważymy

Review robi ten sam model, który napisał kod: wyłapuje mniej niż niezależny recenzent. Dlatego agentowe CLI w chmurze jest warstwą niezależną (doradca przy blokerze, ostatnia próba) i dlatego `advisor.required` jest włączone. Gdy dostaniesz drugi model, wskaż go w `supervisor.model`:
reszta konfiguracji zostaje. Projekt z własnym `AGENT/tools/presets/strata.json` zachowuje go do czasu `install.py --update-tools`: porównaj pliki, zanim nadpiszesz.


### 26.4 Ustawienia presetu po pierwszym przebiegu na żywo (v2.7.1)

Po pomiarach z 26.2 i 26.2a preset `strata` zmienił się w czterech miejscach (szczegóły w `CHANGELOG.md`):
- **Limity wyjścia są jawne i hojne:** `worker.max_tokens` 12288, `supervisor.max_tokens` 16384. Bez nich coder dostawał cichy fallback 4096 (mniej niż 6000 z Ollamy), a zbyt mały limit obcina długie rozumowanie lub duży plik i tura przepada. Okno ma 32K, `worker.hist_tokens`
  to 23000, więc przy pełnej historii limit nie mieści się razem z promptem: silnik Strata sam go skraca (zmierzone na `max_tokens` 40000), serwer w stylu llama.cpp odpowiedziałby HTTP 400 (wtedy obniż oba limity).
- **Rozumowanie zostaje domyślne** (brak pola = `high`, najwyższy poziom tej rodziny); nic nie jest wysyłane.
- **Rozpoznanie presetu nie zależy od adresu.** `strata` to: oba backendy `openai`, nadzorca na TYM SAMYM `base_url` i modelu co coder (warunek `same_as` w `detect`), `gpu.swap: off`. Silnik za tunelem, na innym porcie albo pod adresem LAN jest więc nadal `strata`
  (wcześniej `flow doctor` pisał „remote”). Dwa różne modele albo dwa różne silniki to nie `strata`. Adres zmieniasz w `worker.base_url` i `supervisor.base_url` (oba takie same).
- **Brak klucza to `""`, nie `null`:** `null` usuwa klucz z `flow.json` i wraca wbudowane `FLOW_SUPERVISOR_API_KEY`, o którym doctor ostrzegał przy każdym uruchomieniu.

---

## 27. Praca bez nadzoru: `supervisor.py`

`install.py` (także z `--update-tools`) kopiuje `supervisor.py` do głównego folderu projektu; jego logika to `AGENT/tools/flowlib/watchdog.py`. Uruchamia go UŻYTKOWNIK, nie agent. Nie ma własnego modelu: co kilka minut czyta `flow status` i działa według stałych reguł.

```
python supervisor.py 5              zaglądaj co 5 minut
python supervisor.py 5 --once       zajrzyj raz i zakończ
python supervisor.py 5 --dry-run    tylko powiedz, co by zrobił
  --max-fixes N       rundy advise --hard i zmiany planu na krok (domyślnie 2)
  --max-rescues N     sesje ratunkowe na 24 h (domyślnie 10)
  --no-auto-approve   nigdy nie zatwierdzaj planu, który nie był wcześniej zatwierdzony
  --reset             zapomnij wcześniejsze próby
```

| Co widzi | Co robi |
|---|---|
| działa autopilot albo ręczny worker | nic |
| autopilot zawieszony (`STALLED`) | `flow stop --kill`, `flow start` |
| zatrzymany, zostały kroki | `flow start` (ten sam krok na tym samym commicie najwyżej 3 razy, potem ratunek) |
| plan czeka na zatwierdzenie | `flow plan-approve`, `flow start` |
| plan nie przechodzi lint | prosi CLI doradcy o bloki PLAN; stosuje wszystkie albo żaden (cały plan musi przejść lint); zatwierdza, startuje |
| zablokowany krok | `flow advise Sxx --hard`; jeśli dalej stoi, a doradca napisał blok PLAN: `flow amend`, `flow plan-approve`, `flow start` |
| wszystkie kroki zrobione | `flow final`; gdy przejdzie, strażnik kończy pracę |
| brudne drzewo, stop poza następnym krokiem, `flow final` nie przechodzi, reguły wyczerpane | **ratunek** |
| ratunek nie pomaga | powiadomienie (`autopilot.on_stop_cmd`), kolejna próba za 6 h, pilnuje dalej |

**Ratunek** to jedna sesja edytującego agenta CLI (`escalation.cmd`; wymaga `escalation.backend = agent_cli`, czego preset `remote` nie ustawia). Jej praca jest wyrzucana w całości, gdy przepisuje historię, rusza `AGENT/tools/`, `supervisor.py` lub `AGENT/flow.json`, usuwa albo osłabia test lub odhacza zrobiony krok. CLI, które może tylko edytować pliki (Claude z `--permission-mode acceptEdits` bez `--allowedTools`), nie uruchomi poleceń, więc naprawi mniej.

**Co oznacza jego uruchomienie.** Zatwierdza własne zmiany planu i plany czekające na zatwierdzenie. Nigdy nie pushuje ani nie wydaje. Zatrzymanie, o które poprosiłeś (`flow stop`, `AGENT/STOP`), zostaje. Zmieniony przez niego test nie traci przypadków ani asercji, ale liczba nie dowodzi sensu: przejrzyj potem `git log` (`plan: ... repaired by supervisor.py`, `supervisor.py rescue: ...`).

**Czego nie rozwiąże:** wyczerpanego limitu dostawcy, martwego serwera modelu, zablokowanego pulpitu podczas dowodu GUI. Powiadamia i próbuje później.

Log: `tmp/flow/supervisor.log`; pamięć: `tmp/flow/supervisor.json`. Jeden strażnik na projekt.
