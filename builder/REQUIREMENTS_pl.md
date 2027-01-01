# REQUIREMENTS — wymagania dla budowniczego projektu

Wypełnij ten plik (kopię, nie oryginał) i podaj jego ścieżkę modelowi budującemu jako `REQUIREMENTS_FILE`. Piszesz po polsku albo angielsku — jak Ci wygodniej.
Zasada: **to, czego tu nie napiszesz, model założy i zapisze jako „założenie do weta”** — ale każde założenie to ryzyko, że zbuduje nie to, co chcesz. Najwięcej jakości daje sekcja 4 (przykłady) i sekcja 3 (kryteria odbioru). Nie wpisuj tu żadnych kluczy ani haseł — tylko NAZWY zmiennych środowiskowych.
Pola z `<<...>>` wypełnij; pola oznaczone „(opcjonalne)” możesz usunąć.

## 1. Projekt
- Nazwa: <<np. csvtool>>
- Co to jest (2–5 zdań): <<co robi, dla kogo, w jakiej sytuacji jest używane>>
- Rodzaj: <<biblioteka | CLI | serwis HTTP | aplikacja desktop | aplikacja mobilna | gra | skrypty | inne>>
- Ma powstać od zera czy rozbudowujemy istniejący kod? <<od zera | istniejący kod w: ścieżka/URL>>

## 2. Stos i platforma
- Język/stos: <<np. Python 3.11 bez zewnętrznych zależności | Node 20 | Kotlin/Gradle | Go 1.22 | „wybierz sam, najprostszy”>>
- Dozwolone biblioteki (zamknięta lista; „tylko stdlib” to poprawna odpowiedź): <<...>>
- Zakazane biblioteki / rozwiązania (opcjonalne): <<...>>
- System docelowy (gdzie to ma działać): <<Windows 11 | Ubuntu 24.04 | macOS | Android 14 | przeglądarka ...>>
- Interpreter Pythona na maszynie z nadzorcą (używany w komendach `flow` i skryptach Accept): <<python | python3 | py>>

## 3. Wymagania funkcjonalne i kryteria odbioru
Każde wymaganie = jedno zdanie + **kryterium, które da się sprawdzić**: „wejście → dokładny wynik” albo „scenariusz → obserwowalny efekt”. Priorytet: M (musi), S (powinno), C (może).
| ID | Pri | Wymaganie | Kryterium odbioru (przykład z dokładnym wynikiem) |
|---|---|---|---|
| R1 | M | <<np. program zlicza wiersze pliku CSV bez nagłówka>> | <<`csvtool count data.csv` dla pliku z nagłówkiem i 3 wierszami wypisuje `3`, kod wyjścia 0>> |
| R2 | M | <<...>> | <<...>> |
| R3 | S | <<...>> | <<...>> |

## 4. Przykłady i dane wzorcowe (NAJWAŻNIEJSZA SEKCJA)
Model nie wymyśla wartości — bierze je stąd albo ze źródła prawdy z sekcji 5. Podaj tyle przykładów, ile masz: poprawne wejścia z dokładnymi wynikami, przypadki brzegowe (puste dane, zero, bardzo duże, znaki spoza ASCII), przypadki błędne wraz z oczekiwanym komunikatem/kodem błędu.
- <<przykład 1: wejście → wynik>>
- <<przykład 2: ...>>
- Pliki z przykładami (opcjonalne): <<ścieżki do plików z danymi wzorcowymi>>

## 5. Źródło prawdy
Skąd wiadomo, że wynik jest poprawny? <<specyfikacja/norma/RFC/istniejący program, który daje wzorcowe wyniki/arkusz/dokumentacja API — ścieżka lub URL; albo „brak: model ma opisać zasady na podstawie sekcji 3–4 i zapytać mnie o wątpliwości”>>

## 6. Poza zakresem
Czego świadomie NIE budujemy: <<...>>

## 7. Wymagania niefunkcjonalne i ograniczenia (opcjonalne)
- Wydajność (np. „1 mln wierszy w < 5 s”): <<...>>
- Offline / sieć / prywatność / licencje / limity sklepu / rozmiar: <<...>>
- Język interfejsu i lokalizacja (np. pl-PL, daty, liczby): <<...>>

## 8. Interfejs użytkownika (opcjonalne; tylko jeśli jest)
- Ekrany/komendy i ich zachowanie: <<...>>
- Co oceniam sam wizualnie (te pozycje trafią do Definition of done jako `(human)` — maszyna ich nie sprawdzi): <<...>>
- **Aplikacja okienkowa na Windows? Ścieżki klikalne do sprawdzenia maszynowo** (każda stanie się scenariuszem testu klikanego na końcu projektu: „kliknę X, wpiszę Y → zobaczę Z”; podaj dokładne teksty/wartości, które mają się pojawić; jeśli nie dotyczy, napisz „nie dotyczy”):
  1. <<np. „Start” przy uruchomionym monitorowaniu → etykieta statusu pokazuje „Running”>>
  2. <<np. dodanie serwera z pustym polem „Host” → komunikat „Host is required”, serwer nie pojawia się na liście>>
  3. <<...>>

## 9. Co oznacza „skończone”
Własnymi słowami, jak sprawdzisz na końcu, że projekt jest gotowy: <<np. „uruchamiam komendy z sekcji 3 na moich plikach i wyniki się zgadzają; całość działa na Windows bez instalowania czegokolwiek poza Pythonem”>>

## 10. Środowisko wykonania (maszyna z nadzorcą i lokalnym modelem)
- **Tryb nadzorcy (przełącznik szablonu)**: <<strata | remote | one-card>>
  - `strata` — jeden lokalny silnik zgodny z OpenAI (np. Strata) trzyma jeden model dla wykonawcy i nadzorcy; doradcą i eskalacją jest Claude CLI.
  - `remote` — nadzorca to silny model zdalny (np. Qwen4 Max przez API) albo agentowe CLI: planuje, recenzuje wg ryzyka, eskaluje i obsługuje zatrzymania.
  - `one-card` — nadzorca to drugi model LOKALNY (domyślnie `gpt-oss:20b`) na tej samej karcie co wykonawca; autopilot wymienia modele na karcie; po 3 nieudanych próbach kroku eskalacja do agenta w chmurze (domyślnie Claude CLI); review przed każdym commitem; zatrzymania obsługuje człowiek albo agent w chmurze.
  Nie wiesz? Zostaw puste = `remote` (zapiszę to jako założenie). Tryb można zmienić później w gotowym projekcie (`flow preset`).
- Tylko dla `one-card`: model nadzorcy w Ollamie: <<gpt-oss:20b | inny>>; karta i pamięć: <<np. RTX 3080 10 GB, 64 GB RAM>>; eskalacja — agentowe CLI i jego komenda: <<claude (domyślnie) | inne + flagi>>; push po commitach: <<never (domyślnie) | step | checkpoint | done>> i nazwa zdalnego repo <<origin>> (poświadczenia tylko w środowisku/menedżerze, nigdy tutaj)
- Model wykonawcy w Ollamie (nazwa po `ollama create`): <<qwen3-coder-32k>>
- Nadzorca (tylko `remote`): CLI/model: <<np. Qwen CLI z Qwen4 Max>>; pliki kontekstu, które czyta ten CLI: <<AGENTS.md,QWEN.md | GEMINI.md | CLAUDE.md ...>>
- Endpoint API nadzorcy (tylko `remote`; dla komend bezgłowych: plan/triage/review) — adres i nazwa modelu: <<base_url, model albo „brak”>>; NAZWA zmiennej środowiskowej z kluczem (nie klucz!): <<FLOW_SUPERVISOR_API_KEY>>
- Reviewer: <<brak | ten sam model co nadzorca | zewnętrzne CLI, np. `gemini -p`>> (opcjonalne; domyślnie: ten sam model, tylko przy ryzykownych krokach)
- Powiadomienie, gdy autopilot się zatrzyma/skończy (opcjonalne): <<komenda, np. `notify-send` / webhook; albo „brak”>>
- Piaskownica dla poleceń wykonawcy (opcjonalne): <<brak | bwrap (Linux) | docker + obraz z narzędziami stosu>>
- Limit czasu jednego wywołania narzędzia w CLI nadzorcy, w sekundach (np. 120, 600; „nie wiem” = 120): <<...>> — `flow wait` blokuje tyle, ile ustawiono w `watch.wait_sec`; po upływie zwraca `TIMEOUT` (zdrowy) i nadzorca wywołuje je ponownie
- Aplikacja okienkowa Windows — maszyna z pulpitem (tylko jeśli są ścieżki klikalne z sekcji 8): czy działa na zalogowanym, odblokowanym, interaktywnym pulpicie (nie usługa, nie zablokowany ekran)? <<tak | nie wiem>>; gdzie leżą biblioteki FlaUI (`FlaUI.Core.dll`, `FlaUI.UIA3.dll`, `Interop.UIAutomationClient.dll` w jednym katalogu): <<ścieżka | „nie ma jeszcze” — doinstaluję według `tools/proof/README.md`>>; komenda budująca aplikację przed testami klikanymi: <<np. dotnet build -c Release>>; UI w WinForms/WPF/innym: <<...>>
- Zainstalowane narzędzia stosu na tej maszynie (wersje): <<np. Python 3.11, git 2.43, node 20>>

## 11. Preferencje jakości (opcjonalne; wpisz „domyślnie”, jeśli nie masz zdania)
- Mutacje (czy testy wykrywają błędy w nowym kodzie): <<domyślnie (według stosu) | ostrzegaj | wymagaj | wyłącz>>
- Punkty kontrolne (pełna weryfikacja co N kroków): <<domyślnie 5>>
- Zatwierdzanie planu partiami: <<tak, pierwsza partia = pierwszy pionowy wycinek | zatwierdzę całość naraz>>
- Co mam dostać na końcu poza kodem (README, dokumentacja, skrypt uruchamiający): <<...>>

## 12. Decyzje i odpowiedzi, które już masz (opcjonalne)
<<wszystko, o co model i tak by pytał: ustalone wybory, preferencje nazewnictwa, rzeczy, których nie lubisz>>
