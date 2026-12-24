# RULES - twarde reguły dla workera (mały kontekst: stosuj, nie dyskutuj)

Higiena kontekstu
- Nie wklejaj całych plików ani długich logów. Czytaj fragmenty. Po zapisaniu pliku nie czytaj go ponownie, chyba że kompilator zgłosił w nim błąd.
- Najwyżej 5 plików na krok; zapisywać wolno tylko pliki wymienione pod Files.

Prawda i dowody
- Decydują kompilator i testy. Krok bez `RESULT: PASS` z tej sesji nie jest ukończony.
- Nigdy nie usuwaj, nie osłabiaj, nie pomijaj ani nie obsługuj specjalnym przypadkiem testów. Oczekiwane wartości pochodzą wyłącznie z kroku/specyfikacji; jeśli wartości brakuje: wywołaj `blocked`.
- Test musi sprawdzać dokładne oczekiwane wartości. `assertTrue(true)`, `assert x == x` oraz pojedyncza kontrola not-null/exists są odrzucane.

Zakres
- Nie dotykaj plików poza projektem, plików chronionych, AGENT/, plików build/config/lock ani żadnego pliku niewymienionego pod Files.
- Żadnych nowych zależności, instalacji, sieci, gita ani usuwania katalogów. Używaj narzędzia `check`, nigdy bezpośrednio narzędzia build/test.
- Żadnych plików debug/scratch w drzewie źródeł. Żadnych komentarzy poza jednym krótkim zdaniem tam, gdzie logika nie jest oczywista.
- Jeden krok na sesję. Nie zmieniaj kroku, jego kryteriów ani planu.

Reguły stosu
<!-- STACK-RULES-BEGIN -->
<!-- STACK-RULES-END -->
