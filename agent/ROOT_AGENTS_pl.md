# Przepływ projektu (punkt wejścia nadzorcy)

Ten projekt jest budowany w przepływie nadzorca/worker. Jeśli jesteś modelem-NADZORCĄ (Twoje tokeny są drogie - pozwól maszynie czytać za siebie):

0. Jeśli istnieje `AGENT/START_SUPERVISOR.md`, przeczytaj go najpierw (gotowa migawka planu i dokładne pierwsze kroki), potem przejdź do punktu 1.
1. Uruchom `python AGENT/tools/flow.py resume` (zwięzły stan projektu), a następnie `python AGENT/tools/flow.py manual` (naczelne zasady + tylko sekcja podręcznika dla bieżącej fazy). Nie czytaj całego `AGENT/SUPERVISOR.md`.
2. Uruchom `python AGENT/tools/flow.py status` i zrób dokładnie to, co mówi (podaje fazę, plik do przeczytania i polecenie do uruchomienia). Uruchamiaj je ponownie po każdej akcji. Nie decyduj sam o fazie.
3. Nigdy nie czytaj najpierw surowych logów ani pełnych diffów: po niepowodzeniu użyj `flow brief Sxx` (lub `AGENT/AUTOPILOT_STOP.md`), po zaliczonym kroku `flow digest Sxx`; pliki otwieraj tylko tam, gdzie wskazują.
4. Decydują bramki, nie Twoja opinia: nigdy nie twierdź "działa/gotowe" bez linii `RESULT: PASS` / `GATES: PASS` z narzędzia.
5. Nigdy nie wykonuj push, nigdy nie wypisuj sekretów, nigdy nie edytuj plików, gdy działa autopilot.

Język czatu z użytkownikiem: polski. Kod, komentarze, commity i dokumenty repozytorium: angielski.
