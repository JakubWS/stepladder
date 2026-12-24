# Wymagania - <nazwa aplikacji>

Wypełnij raz; architekt zbuduje na tej podstawie cały plan bez drugiej rozmowy. Pisz w dowolnym języku; bądź konkretny.
Linia, którą architekt musi zgadnąć, staje się założeniem, które zapisuje i które możesz zawetować, więc im dokładniejszy ten plik, tym mniej założeń.
Usuń podpowiedzi napisane kursywą. Pozycje oznaczone (must) są wymagane; pozostałe mogą mieć wartość „brak".

## 1. Cel (must)
*Jaki problem rozwiązuje aplikacja, dla kogo, w 3-5 zdaniach. Jak dla Ciebie wygląda „skończone"?*

## 2. Platforma i stos (must)
- Docelowy system operacyjny / urządzenie / środowisko uruchomieniowe:
- Język i framework (albo „wybiera architekt; ograniczenia: ..."):
- Zainstalowane na maszynie budującej (worker): *narzędzia, wersje SDK, usługi (baza danych, udział sieciowy), CLI (np. `gemini`, `7z`)*
- Tryb offline czy dozwolona sieć:

## 3. Wymagania funkcjonalne (must)
*Jedna numerowana pozycja na jedno zachowanie. Każda z konkretnym przykładem: wejście -> dokładny wynik. Pomyśl: „co bym kliknął / wpisał / uruchomił i co muszę zobaczyć".*
- R1.
- R2.

## 4. Interfejs (must dla GUI lub CLI)
*Ekrany/okna/polecenia, każda kontrolka z etykietą, jej działaniem, komunikatami walidacji, skrótami, językami. Szkic lub lista.*
- Okno / ekran 1:
  - Kontrolki:
  - Zachowanie:
- Teksty i języki (które, kto dostarcza tłumaczenia):
- Wygląd i odczucie (tylko to, co ma znaczenie; gust pozostaje pozycją akceptacji przez człowieka):

## 5. Dane i źródło prawdy
*Pliki, formaty, tabele, stałe, dokumenty referencyjne, dane przykładowe. Gdzie jest wersja wiążąca? Dołącz lub podlinkuj.*

## 6. Wymagania niefunkcjonalne
- Wydajność / limity rozmiaru:
- Bezpieczeństwo (sekrety, uprawnienia, czego nigdy nie wolno logować):
- Niezawodność (czego nigdy nie wolno utracić; zachowanie przy błędach, przy pełnym dysku, przy braku sieci):
- Dostępność / lokalizacja:

## 7. Ograniczenia
- Dozwolone biblioteki (lista zamknięta) / zabronione biblioteki:
- Musi pozostać zgodne z (istniejący kod, formaty plików, wersje):
- Konwencje kodowania do zachowania:

## 8. Poza zakresem
*Czego aplikacja NIE może robić (zapobiega nadmiernej rozbudowie).*

## 9. Wydanie (must)
- Nazwa produktu użyta w katalogu wydania: `RELEASE/<name>-<version>/` (wersja pochodzi z pliku `VERSION`):
- Schemat wersjonowania i pierwsza wersja:
- Co wchodzi do wydania (instalator, pojedynczy exe, katalog, dokumentacja):

## 10. Akceptacja
*Jak zdecydujesz, że jest dobrze: scenariusze, które wypróbujesz ręcznie, pliki, które porównasz, liczby, które muszą się zgadzać.*

## 11. Otwarte pytania do architekta
*Wszystko, czego nie jesteś pewien; architekt zadaje je w JEDNEJ rundzie albo decyduje i zapisuje założenie.*
