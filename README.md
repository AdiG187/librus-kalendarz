# Librus → Kalendarz Google (kontener Docker)

Kontener sam sprawdza **Librus Synergia** i wpisuje terminy dziecka do wybranego **Kalendarza Google**:
sprawdziany, kartkówki, zadania domowe, wycieczki, zebrania, dni wolne – oraz terminy z wiadomości
od nauczycieli dziecka. Wszystko, co zrobi, widać w panelu WWW.

```
co 60 min ─► Librus (tylko odczyt)
              ├─ Terminarz: sprawdziany, kartkówki, wycieczki, zebrania, dni wolne ─► reguły
              ├─ Zadania domowe                                                    ─► reguły
              └─ Wiadomości ─ od nauczycieli dziecka? ─ nie ─► tylko temat w panelu
                                                     └ tak ─► Claude wyciąga terminy
                              ▼
              propozycje wpisów ─► [Wyślij] w panelu albo tryb auto ─► Google Calendar
```

**Claude działa tylko przy nowej wiadomości od nauczyciela.** Terminarz i zadania domowe są
przetwarzane regułami, bez AI. Zużycie widać w zakładce „Zużycie Claude”.

## Panel

| Zakładka | Co pokazuje |
|---|---|
| Przegląd | stan, następne sprawdzenie, „Sprawdź teraz”, najbliższe wpisy, historia przebiegów |
| Kalendarz | każdy wpis: do wysłania / w kalendarzu / połączony z ręcznym wpisem / pominięty / odwołany; podgląd tytułu, opisu i przypomnień; Wyślij / Pomiń |
| Librus | wszystko odczytane z Terminarza i zadań (surowe dane) i co się z tym stało |
| Wiadomości | dozwolone i odfiltrowane, treść, co Claude z niej wyciągnął |
| Nauczyciele | dozwoleni nadawcy (wychowawca + nauczyciele z Terminarza i zadań), włącz/wyłącz, dodaj |
| Zużycie Claude | tokeny i koszt wg cennika API |
| Log | dziennik |
| Ustawienia | dziecko i szkoła, adres logowania, kolor, przypomnienia, tryb, harmonogram, Google |

### Ustawienia w panelu

| Ustawienie | Opis |
|---|---|
| Prefiks w tytule | np. imię dziecka: „ZOSIA – Sprawdzian: Matematyka 📝”; puste = bez prefiksu |
| Klasa | w opisie wpisu: „Szkoła, klasa 2a” |
| Wychowawca | zawsze na liście dozwolonych nadawców wiadomości |
| Adres logowania | puste = zwykłe logowanie Librusa; logowanie przez stronę miasta (np. VULCAN) → `https://synergia.librus.pl/loguj/<miasto>` |
| Kolor wpisów | kolor wydarzenia w Google Calendar |
| Zakres | ile dni do przodu czytać Terminarz; z ilu ostatnich dni analizować wiadomości |
| Przypomnienia | osobno dla każdego rodzaju wpisu (minuty przed dniem wydarzenia) |
| Tryb | z zatwierdzaniem (przycisk Wyślij) albo automatyczny |
| Harmonogram | co ile minut i w jakich godzinach sprawdzać |
| Kalendarz Google | do którego kalendarza wpisywać |

Login, hasło i token Claude są **tylko** w zmiennych środowiskowych kontenera.

## Instalacja

### 0. (opcjonalnie) Podgląd na danych testowych
`DEMO: "1"` w `docker-compose.yml` – panel z przykładowymi danymi, bez Librusa i bez Google.

### 1. Token Claude
```bash
claude setup-token
```
Token `sk-ant-oat01-…` → `CLAUDE_CODE_OAUTH_TOKEN`. Alternatywa: `AI_BACKEND: api` + `ANTHROPIC_API_KEY`,
albo `off` (bez analizy wiadomości).

### 2. Google Cloud – klient OAuth (jednorazowo)
1. <https://console.cloud.google.com> → nowy projekt.
2. **APIs & Services → Library → Google Calendar API → Enable**.
3. **OAuth consent screen**: typ *External*, potem **Publish app → In production**
   (w trybie testowym token wygasa po 7 dniach). Ostrzeżenie „aplikacja niezweryfikowana” jest
   normalne – to Twoja własna aplikacja.
4. **Credentials → Create credentials → OAuth client ID → Desktop app** → pobierz JSON.

Konto usługi się nie nadaje: przypomnienia w Google Calendar są zapisywane dla konta, które tworzy wydarzenie.

### 3. Uruchomienie
1. Zrób fork / własną kopię repozytorium – GitHub Actions zbuduje obraz `ghcr.io/<login>/<repo>:latest`.
2. W `docker-compose.yml` podmień `OWNER` na swój login GitHub (małymi literami).
3. Skopiuj `.env.example` do `.env` i uzupełnij login, hasło i token.
4. `docker compose up -d`

Panel nie ma logowania (można dodać `UI_USER`/`UI_PASSWORD`). Udostępniaj go tylko w sieci domowej
– w kontenerze są dane logowania do Librusa i Google.

### 4. W panelu
1. **Ustawienia → Dziecko i szkoła**: prefiks, klasa, wychowawca, adres logowania.
2. **Ustawienia → Google Calendar**: wgraj JSON klienta → „Połącz z Google” → po zgodzie przeglądarka
   pokaże błąd strony `localhost` – skopiuj cały adres z paska i wklej → wybierz kalendarz.
3. **Przegląd → Sprawdź teraz**, przejrzyj zakładki Nauczyciele i Kalendarz, wyślij wpisy.
   Gdy wszystko wygląda dobrze, przełącz tryb na automatyczny.

## Zasady wpisów
- Całodniowe, „wolny”; zebranie z godziną – wydarzenie godzinne.
- Kolejne dni wolne (np. przerwa świąteczna) = jeden wpis kilkudniowy.
- **Bez duplikatów:** jeśli ktoś wpisał to samo ręcznie (ten sam dzień, podobny tytuł), kontener nie tworzy
  drugiego wpisu – dopisuje tylko znacznik Librusa i nie nadpisuje ręcznego wpisu.
- Zmiana w Librusie → aktualizacja wpisu; zniknięcie z Librusa → `❌` w tytule. **Nic nie jest usuwane.**
- Pomijane: zastępstwa, odwołane zajęcia, nieobecności nauczycieli, ogłoszenia szkolne, wiadomości spoza listy nauczycieli.

## Ograniczenia
- Pobranie treści wiadomości oznacza ją w Librusie jako **przeczytaną** (tylko wiadomości od nauczycieli z listy).
- `librus-apix` to nieoficjalny klient – zmiany w Librusie mogą go chwilowo zepsuć.
- Konta z interaktywnym 2FA nie są obsługiwane.

## Kopia zapasowa
Wszystko jest w `/data` (baza SQLite, token Google, plik klienta OAuth).
