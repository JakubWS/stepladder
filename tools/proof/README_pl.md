# Dowód ukończenia GUI (FlaUI) - konfiguracja i przewodnik po scenariuszach

`flow proof` to ostatnia faza projektu aplikacji desktopowej dla Windows: po ostatnim kroku planu autopilot uruchamia gotową aplikację
i przeklikuje scenariusze napisane przez planistę (`AGENT/scenarios/Pxx-*.json`). Scenariusz, który się nie powiedzie, staje się **krokiem
naprawczym** dla kroku planu, który zbudował dane zachowanie; worker go naprawia, bramki weryfikują, a dowód jest uruchamiany ponownie - aż przejdzie.
`flow final` zapisuje `AGENT/DONE` tylko wtedy, gdy każdy scenariusz przeszedł na bieżącym commicie.

> **Status:** część w Pythonie (lint scenariuszy, runner, pętla napraw, bramka końcowa) jest przetestowana na Linuksie z atrapą sterownika. Sterownik FlaUI
> `flaui_driver.ps1` oraz aplikacja demo nie mogły zostać uruchomione tam, gdzie to powstawało: zweryfikuj je poleceniem `flow proof --selfcheck` na maszynie docelowej.

## 1. Jednorazowa konfiguracja na maszynie z Windows

1. **Biblioteki DLL FlaUI.** Pobierz `FlaUI.Core.dll`, `FlaUI.UIA3.dll` i `Interop.UIAutomationClient.dll` (pakiety NuGet `FlaUI.UIA3` 4.x i jego
   zależności; `lib\net48` jest właściwe dla Windows PowerShell 5.1) i umieść je w jednym katalogu, np. `C:\tools\flaui`.
   Przykład: `nuget install FlaUI.UIA3 -OutputDirectory C:\tools\flaui-pkg`, a następnie skopiuj trzy pliki DLL.
2. Wskaż flow, gdzie się znajdują: `"proof": {"flaui_dir": "C:\\tools\\flaui"}` w `AGENT/flow.json` (lub zmienna środowiskowa `FLOW_FLAUI_DIR`).
   Bez tego sterownik szuka **każdej biblioteki DLL osobno** w `tools/proof/lib`, a potem w pamięci podręcznej NuGet
   (`%USERPROFILE%\.nuget\packages\flaui.core`, `flaui.uia3`, `interop.uiautomationclient`; preferowane `lib\net4*`). Mieszanie wersji z pamięci
   podręcznej jest ryzykowne - jeden katalog z trzema bibliotekami DLL tego samego wydania FlaUI (`FLOW_FLAUI_DIR`) to niezawodna konfiguracja.
3. **Interaktywna, odblokowana sesja pulpitu.** Automatyzacja UI nie działa w usłudze, w zadaniu harmonogramu bez pulpitu,
   przy zablokowanym ekranie ani przy rozłączonej sesji RDP. Uruchom cały flow (`flow start`) z zalogowanego pulpitu. Wyłącz blokadę ekranu / uśpienie
   na czas działania; przy RDP utrzymuj połączoną sesję (lub użyj sesji konsoli / `tscon`). Nie dotykaj myszy ani klawiatury podczas dowodu.
4. `proof.prepare`: polecenia budujące aplikację przed uruchomieniem scenariuszy, np.
   `"prepare": [["dotnet", "build", "-c", "Release"]]`. Plik `app.exe` ze scenariusza musi po nich istnieć.
5. **Sprawdź wszystko:** `python AGENT/tools/flow.py doctor` (linia `proof driver`) oraz
   `python AGENT/tools/flow.py proof --selfcheck` - uruchamia małą aplikację demo WinForms, musi ZALICZYĆ jeden scenariusz, musi NIE ZALICZYĆ jednego celowo błędnego
   scenariusza i musi dla niego wytworzyć tekstowy zrzut drzewa UI. Jeśli selfcheck nie jest zielony, nie można ufać niczemu innemu w dowodzie.

## 2. Czym jest scenariusz

```json
{
  "id": "P01", "title": "Start monitoring", "covers": ["D2"], "steps": ["S04", "S05"],
  "app": {"exe": "{root}/src/ServerMonitor/bin/Release/ServerMonitor.exe", "args": [], "cwd": "{root}",
          "env": {"SERVERMONITOR_HOME": "{work}"},
          "window": {"title": "Server Monitor", "match": "contains"}, "start_timeout_sec": 20},
  "setup": {"files": [{"path": "{work}/servers.json", "content": "[{\"host\": \"localhost\"}]"}]},
  "timeout_sec": 120,
  "actions": [
    {"do": "click", "target": "btnStart"},
    {"do": "expect", "target": "lblStatus", "property": "text", "equals": "Running", "timeout_sec": 5},
    {"do": "type", "target": "txtHost", "text": "localhost"},
    {"do": "select", "target": "cmbInterval", "item": "5 s"},
    {"do": "check", "target": "chkAutoStart"},
    {"do": "key", "keys": "CTRL+S"},
    {"do": "expect_window", "title": "Saved", "timeout_sec": 3},
    {"do": "click", "target": {"name": "OK", "in": "Saved"}},
    {"do": "screenshot", "name": "after-start"},
    {"do": "close_app"}
  ],
  "final": {"exit_code": 0, "files": [{"path": "{work}/servers.json", "contains": "localhost"}]}
}
```

* `{root}` to katalog główny projektu, `{work}` to pusty katalog tworzony na każde uruchomienie (izoluj w nim ustawienia aplikacji przez `app.env`), `{evidence}` to katalog dowodów,
  `{tools}` to katalog narzędzi szablonu.
* **Czasowniki** (zbiór zamknięty): `click`, `double_click`, `type`, `select`, `check`, `uncheck`, `key`, `expect`, `expect_window`, `screenshot`, `close_app`.
  `expect_window` przyjmuje także `"exists": false` (okno musi zniknąć). Aplikacja jest zawsze zamykana (i zabijana) na końcu.
  `type` **zastępuje** zawartość pola. `key` przyjmuje klawisze połączone znakiem `+`: modyfikatory `CTRL ALT SHIFT WIN` oraz jeden klawisz (`A`-`Z`, `0`-`9`,
  `F1`-`F12`, `ENTER ESC TAB SPACE DEL BACKSPACE PGUP PGDN HOME END`, strzałki `LEFT RIGHT UP DOWN` lub dowolna nazwa FlaUI `VirtualKeyShort`).
* **Liczą się tylko okna samej aplikacji.** `expect_window`, `in` oraz wyszukiwanie okna startowego biorą pod uwagę okna uruchomionego procesu
  i procesów przez niego uruchomionych - okno Eksploratora lub edytora o tym samym tytule nie może spełnić scenariusza. Launcher, który przekazuje pracę
  niezwiązanemu procesowi (aktywacja aplikacji Store, usługa, serwer COM), nie może więc być w ten sposób udowodniony: uruchom bezpośrednio prawdziwy plik exe.
* **Cele:** łańcuch AutomationId lub `{"id"|"name", "type", "in", "index", "mouse"}`. `in` = tytuł okna lub id kontenera.
  `"mouse": true` klika myszą zamiast wzorcem UIA Invoke - potrzebne, gdy przycisk otwiera **okno modalne** (Invoke może się zablokować).
* Właściwości `expect`: `exists enabled visible checked selected` (wartość porównania `true`/`false`) oraz `text value name count`
  (komparatory `equals`, `not_equals`, `contains`, `matches`; konkretna wartość jest obowiązkowa). `text` = wzorzec Value, jeśli istnieje, w przeciwnym razie nazwa UIA
  (etykiety). Każde `expect` odpytuje, aż warunek zajdzie lub minie `timeout_sec` (domyślnie 5) - nigdzie nie ma stałych uśpień.
* `steps`: kroki planu, które zbudowały dane zachowanie: niepowodzenie jest odsyłane do nich (oraz do kroków, których tekst wspomina o nieudanym AutomationId).
* `final`: co musi zachodzić po zamknięciu aplikacji: `exit_code`, pliki (`exists`, `contains`, `matches`).

### Reguły egzekwowane przez lint planu
Każdy scenariusz wymaga co najmniej jednego oczekiwania; `steps` muszą istnieć; każdy użyty AutomationId musi być **wspomniany przez jakiś krok planu** (nazwij
kontrolki w Tests/Goal kroku `Kind: ui`: `btnStart`, `lblStatus`, ...); pozycja Definition-of-done oznaczona `(ui)` wymaga scenariusza, który ją `covers`.
Pliki scenariuszy są częścią skrótu zatwierdzenia planu: zmiana któregokolwiek unieważnia zatwierdzenie.

### Jak uczynić aplikację testowalną (powiedz to planiście)
* Nadaj **każdej** kontrolce, której użytkownik może dotknąć lub którą może odczytać, AutomationId: WinForms `control.Name`, WPF `AutomationProperties.AutomationId` / `x:Name`.
  Konwencja: `btn... txt... lbl... chk... cmb... lst... grd... mnu... dlg... tab...`.
* Status widoczny dla użytkownika musi być czytelnym tekstem (etykieta/pole tekstowe), nie tylko kolorem czy ikoną.
* Przekazuj ustawienia/ścieżki przez zmienne środowiskowe lub argumenty, aby scenariusz mógł startować ze znanego, pustego stanu w `{work}`.
* Żadnego modalnego okna komunikatu przy starcie; nieuniknione dostaje własne `expect_window` + kliknięcie.

## 3. Pętla

```
steps done -> flow proof (all scenarios) --PASS--> DONE -> flow final
                    |FAIL (the app misbehaves)
                    v
       fix step S<n> (Kind: fix, generated from the facts) -> worker -> gates -> commit -> rerun ALL scenarios
ERROR (no desktop, no driver, build missing) -> the run stops; fix the environment; it never creates fix steps
```
Zatrzymania z diagnozą zamiast nieskończonej pętli: `proof.max_fix_steps` (4) na scenariusz oraz **PROOF SUSPECT**, gdy ta sama awaria
powtarza się po `proof.suspect_after` (2) krokach naprawczych (wtedy błędny jest scenariusz - zły identyfikator lub oczekiwana wartość - albo zakres naprawy).
Scenariusz, który się nie powiedzie, jest uruchamiany ponownie raz (`proof.retries`); zaliczenie przy ponowieniu się liczy, ale jest wymienione jako niestabilne (flaky) w `flow final`.
`timeout_sec` scenariusza (domyślnie `proof.scenario_timeout_sec`, 180) jest egzekwowany dwukrotnie: sterownik zatrzymuje się około 5-20 s wcześniej i zgłasza rodzaj
`timeout` wraz ze zrzutem drzewa UI; orkiestrator zabija go na limicie, jeśli nawet to zawiedzie. Aplikacja, która umrze w trakcie, jest zgłaszana jako
`app_exited` (z kodem wyjścia), a nie jako brakująca kontrolka. Scenariusz, którego sterownik nie może wykonać (nieznany klawisz, wyrażenie regularne odrzucone przez .NET, nieznany
`type` kontrolki), jest **ERROR** (`driver`), nigdy krokiem naprawczym.

## 4. Kontrakt sterownika (aby podłączyć inne narzędzie)
`<driver...> SCENARIO.json RESULT.json EVIDENCE_DIR` oraz `<driver...> probe`; zobacz docstring w `tools/flowlib/proof.py`.
Ustaw `"proof": {"driver": ["your.exe", "args"]}`. Dowody muszą być tekstem; lokalny model nie potrafi oglądać zrzutów ekranu.
