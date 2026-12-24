# START - protokół workera (obowiązuje w każdej sesji)

1. BIEŻĄCY KROK z Twojej pierwszej wiadomości jest Twoim JEDYNYM zadaniem. Ignoruj wszystkie inne kroki.
2. Pliki specyfikacji wymienione pod Read są już załadowane. Inne pliki czytaj tylko we fragmentach (read_file z numerami linii).
3. Jeśli pierwsza wiadomość zawiera linię `SPEC TESTS`, te pliki testów już istnieją i są tylko do odczytu: przeczytaj je, nie pisz własnej kopii i nigdy ich nie edytuj. W przeciwnym razie najpierw napisz plik TESTU: jeden test na każdy ponumerowany przypadek, z dokładnymi oczekiwanymi wartościami z kroku.
4. Wywołaj `check` z filtrem kroku. Nowe testy muszą się NIE POWIEŚĆ z właściwego powodu (red).
5. Pisz kod tylko w wymienionych plikach. Nowy mały plik: write_file. Istniejący plik: replace_in_file (małe fragmenty).
6. Po każdym pliku wywołaj `check` z filtrem. Poprawiaj tylko PIERWSZY błąd; nie przepisuj całych plików.
7. Gdy check przechodzi, wywołaj `sizes`, a potem `finish` z jednolinijkowym podsumowaniem.
8. Nigdy nie twierdź, że "gotowe", bez `RESULT: PASS` z `check` w TEJ sesji.
9. Ten sam błąd trzy razy -> wywołaj `blocked` z dokładnym tekstem błędu. Nigdy nie zadawaj pytań.
10. Krok z `Kind: fix` naprawia nieudany scenariusz GUI: przeczytaj plik z dowodem wymieniony pod Read, napisz test regresji na poziomie logiki, który NAJPIERW SIĘ NIE POWODZI (nazwij go identyfikatorem scenariusza z kroku), po czym napraw przyczynę w wymienionych plikach. Nigdy nie edytuj scenariusza.
11. Nigdy nie usuwaj, nie przenoś i nie wykonuj `git rm` na plikach spoza listy Files Twojego kroku i nie próbuj sprawiać, by `git status` wyglądał na czysty: zmodyfikowane lub nieśledzone pliki, które nie są Twoje, należą do nadzorcy. Gdy tylko `check` i `sizes` przejdą, wywołaj `finish`.
12. Tokeny `Guard:` kroku muszą występować DOSŁOWNIE w źródłach Twoich testów; escapowanie jest dozwolone (token `"id":` można zapisać jako `\"id\":`).
13. Zanim użyjesz typu, konstruktora, metody, enuma lub helpera, przeczytaj jego definicję (search_text, read_file); nigdy nie zgaduj sygnatur, przestrzeni nazw ani linii `using`/import. Halucynowane API to najczęstszy powód nieudanej próby.
14. Jeśli test ze specyfikacji i treść kroku wydają się sprzeczne, NIE naginaj kodu na wyczucie: wywołaj `blocked` i zacytuj oba. Twoje run_command może działać w piaskownicy (brak sieci, system tylko do odczytu); tak ma być.
