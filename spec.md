# Specyfikacja projektu Mouldbase / ToolShop 2.0

**Status:** opis stanu istniejącego i punkt odniesienia dla dalszego rozwoju  
**Ostatnia weryfikacja kodu:** 2026-11-14  
**Zakres:** `mouldbase_v2_backend`, `mouldbase_v2_frontend` oraz synchronizacja Oracle → PostgreSQL

## 1. Cel i zasady pracy ze specyfikacją

System wspiera ewidencję form wtryskowych, planowanie produkcji, przezbrojenia, serwis, pracę operatorów w MES i analizę danych. Backend udostępnia API i zapisuje dane w PostgreSQL; frontend prezentuje widoki dla operatorów oraz administracji. Wybrane dane planistyczne są pobierane jednokierunkowo z Oracle.

Ten plik jest specyfikacją bazową dla *specification-driven development*. Przed zmianą zachowania należy dopisać lub zaktualizować wymaganie, reguły danych i scenariusze akceptacji, a następnie zmienić kod i sprawdzić te scenariusze. Opis poniżej dotyczy zachowania stwierdzonego w kodzie; nie potwierdza konfiguracji ani stanu danych na serwerze produkcyjnym.

Identyfikatory wymagań (`FR-*`, `DR-*`, `NFR-*`) są stałymi odnośnikami do decyzji projektowych. Nowe funkcje otrzymują własne identyfikatory zamiast zmieniać znaczenie istniejących.

## 2. Architektura i granice systemu

| Obszar | Źródło w repozytorium | Odpowiedzialność |
| --- | --- | --- |
| Frontend | `../mouldbase_v2_frontend/src/` | React, Vite, nawigacja, formularze, widoki MES i analityka |
| Backend | `backend/main.py`, `backend/routers/`, `backend/models/`, `backend/schemas/` | FastAPI, reguły domenowe, autoryzacja, API, zapis danych |
| Baza aplikacji | PostgreSQL `mouldbase` | Formy, zdarzenia MES, raporty, produkcja i przezbrojenia |
| Import Oracle | `backend/synch_przezbrojenia.py`, `backend/synch_produkcja.py` | Jednokierunkowa synchronizacja do PostgreSQL |
| Dane zewnętrzne | Oracle | Zlecenia przezbrojeń oraz planowane pozycje produkcji |

API jest montowane w `backend/main.py`; aktualne ścieżki i role należy potwierdzać w routerach. Baza aplikacji jest konfigurowana obecnie w `backend/db/database.py`, a frontendowy adres API w `../mouldbase_v2_frontend/src/config/api.js`. Oba pliki zawierają ustawienia zależne od środowiska. Specyfikacja nie utrwala adresów serwerów ani haseł.

## 3. Role i dostęp

`FR-AUTH-01` Użytkownik loguje się do aplikacji; dostęp do widoków MES, administracji i superadmina jest ograniczany według roli. Frontend stosuje `RequireAuth` i `RequireRole`, a operacje uprzywilejowane backendu używają zależności autoryzacyjnych.

`FR-AUTH-02` Widok `/work-hours` oraz endpointy `/work-hours/*` wymagają roli `superadmin`.

`FR-AUTH-03` Uruchomienie synchronizacji przez API wymaga uprawnień administracyjnych. Odczyt logów i pozycji synchronizacji produkcji wymaga roli `superadmin`.

Widoki frontendu nie stanowią granicy bezpieczeństwa: każda operacja zapisu musi zachować kontrolę uprawnień po stronie API.

## 4. Kartoteka form i TPM

`FR-MOULD-01` Forma jest identyfikowana wewnętrznie przez `moulds.id`; `mould_number` jest unikalnym numerem prezentowanym użytkownikowi. Szczegóły formy obejmują podstawowe dane, zdjęcia, notatki, książkę formy i zgłoszenia TPM.

`FR-MOULD-02` Pole `moulds.czy_przezbrajalna` określa, czy forma podlega analizie potrzeby planowania przezbrojenia. Otwarte TPM formy należy wiązać przez `mould_id`, aby numery takie jak `D1-321` i `ZD1-321` nie mieszały zgłoszeń.

`FR-MOULD-03` Aktywny wpis kalendarza narzędziowni blokuje dostępność formy, jeżeli jego przedział czasu nakłada się na planowany przedział produkcji.

**Akceptacja:** zgłoszenie TPM przypisane do `D1-321` nie jest widoczne przy `ZD1-321`; zaznaczenie „czy przezbrajalna” zapisuje odpowiednie pole formy; wpis narzędziowni nachodzący na produkcję skutkuje blokadą w raporcie przygotowania.

## 5. Przezbrojenia

`FR-CHG-01` Rekord `changeovers` ma oddzielne `from_mould_id` i `to_mould_id`, daty `available_date` i `needed_date` oraz flagę `czy_wykonano`. `needed_date` („Potrzebna na”) wyznacza chronologię wykonanego przezbrojenia. Lista pokazuje najpierw niezrealizowane, następnie zrealizowane od najnowszej `needed_date`; frontend udostępnia wyszukiwanie i strony po maksymalnie 10 wpisów.

`FR-CHG-02` Potwierdzenie zamówienia `T` w danych Oracle oznacza wykonane przezbrojenie (`czy_wykonano = true`). Synchronizacja dodaje brakujące pozycje i może podnieść istniejący wpis do stanu wykonanego zgodnie z logiką importu; nie może automatycznie cofać ręcznie potwierdzonego wykonania.

`DR-CHG-01` Role „z formy” i „na formę” są przechowywane osobno także w raporcie serwisowym. Mogą jednak wskazywać ten sam `moulds.id`, jeżeli taki jest rekord `changeovers`. Sam identyfikator formy nie przechowuje wersji konfiguracji. Wymaganie rozróżnienia dwóch wersji tej samej formy wymaga osobnych danych wersji i nowej specyfikacji; nie należy zgadywać wersji z numeru formy.

**Akceptacja:** zlecenie z `POTWIERDZENIE_ZAMOWIENIA = 'T'` jest wykonane po imporcie; na liście wykonanych wpis o późniejszej `needed_date` poprzedza wcześniejszy; raport pokazuje faktyczne identyfikatory „z” i „na”, także gdy są równe.

## 6. Synchronizacja Oracle → PostgreSQL

`FR-SYNC-01` `synch_przezbrojenia.py` pobiera z Oracle zamówienia rodzaju `ZSZF`, ustala wersję bieżącą, docelową i termin, mapuje formy na kartotekę PostgreSQL oraz zapisuje do `changeovers`. Brakujące formy i niepoprawne wiersze są liczone; brakujące mapowania trafiają do `changeovers_sync_missing`.

`FR-SYNC-02` `synch_produkcja.py` pobiera planowane pozycje produkcji i zapisuje je do `public.produkcja`. Powtórzenia tej samej formy i godziny rozpoczęcia nie powinny tworzyć podwójnych pozycji. Synchronizacja przechowuje statystyki oraz pominięte wiersze.

`FR-SYNC-03` Przyciski synchronizacji w interfejsie wywołują `POST /changeovers/sync` i `POST /production/sync`. `GET /changeovers/sync/status` i `GET /production/sync/status` zwracają czas ostatniej udanej synchronizacji. Błędy są dopisywane do plików `backend/synch_przezbrojenia_errors.log` i `backend/synch_produkcja_errors.log`.

`DR-SYNC-01` Kierunek importu to tylko Oracle → PostgreSQL. Sekrety Oracle (`ORACLE_USER`, `ORACLE_PASSWORD`) i PostgreSQL (`PGPASSWORD`) są przekazywane przez środowisko procesu. Konfiguracja połączenia importera może używać `ORACLE_DSN`, `PGUSER`, `PGHOST`, `PGPORT`, `PGDATABASE`; wartości domyślne są w modułach synchronizacji. Nie umieszczać sekretów w tym pliku ani w zmianach kodu.

**Akceptacja:** ponowne uruchomienie synchronizacji na tych samych danych nie dodaje duplikatów; brak formy jest widoczny w danych diagnostycznych; nieudana synchronizacja nie zmienia czasu ostatniego sukcesu i pozostawia wpis w logu backendu.

## 7. Raport przygotowania form

`FR-PREP-01` `GET /production-preparation/` przyjmuje `date_from` i `date_to`. Domyślny horyzont to dziś do dziś + 2 dni, włącznie z całym dniem końcowym. Raport bierze planowane rozpoczęcia produkcji z `public.produkcja` w tym okresie.

`FR-PREP-02` Dla każdej pozycji raport ustala wymaganą formę, otwarte TPM, aktywny kalendarz narzędziowni, stan przezbrojenia i wpis „Sprawdzenie przed produkcją” z książki formy. Niewykonane przezbrojenie na wymaganą formę oznacza czynność **wykonać przezbrojenie**; brak planu przy innej bieżącej formie oznacza **zaplanować przezbrojenie**. Wykonane przezbrojenia są analizowane według `needed_date`, z `id` jako rozstrzygnięciem remisu.

`FR-PREP-03` Statusy API: `blocked`, `requires_changeover`, `requires_tpm`, `requires_pre_production_check`, `ready`. Priorytet rozstrzygania jest następujący: brak formy lub blokada narzędziowni, TPM natychmiastowy, nieustalona wersja, wymagane przezbrojenie, pozostałe otwarte TPM, brak sprawdzenia przed produkcją, gotowa. Sprawdzenie wykonane przed ostatnim właściwym przezbrojeniem nie potwierdza gotowości.

`FR-PREP-04` Brak `czy_przezbrajalna` nie generuje potrzeby *zaplanowania* przezbrojenia z samej historii formy. Istniejące, niewykonane przezbrojenie skierowane na formę jest jednak nadal widoczne jako czynność do wykonania.

**Akceptacja:** produkcja poza wybranym zakresem nie pojawia się w raporcie; forma w narzędziowni ma `blocked`; forma z planowanym niewykonanym przezbrojeniem ma `requires_changeover`; forma bez innych przeszkód staje się `ready` dopiero po wpisie sprawdzenia.

## 8. MES i raporty zmianowe

`FR-MES-01` Operator wybiera lub przejmuje stanowisko i realizuje operacje produkcyjne albo zlecenia serwisu/przezbrojenia. Aktywność jest zapisywana w logach MES. Raporty operatora obejmują czynności z całego wybranego dnia kalendarzowego, również wykonane przed wylogowaniem i ponownym zalogowaniem. Operator może uzupełnić raport z minionego dnia, ale nie z przyszłej daty.

`FR-REPORT-01` Raport maszyny agreguje zlecenia produkcyjne operatora z wybranego dnia, niezależnie od liczby logowań. Dla każdego zlecenia operator wybiera liczbę 1–8 godzin pozostałych na następną zmianę **albo** `+` oznaczające wykonanie. Zapis obejmuje datę, początek okresu raportu, operatora, zlecenie, stanowisko, deklarację i `czy_zatwierdzony`.

`FR-REPORT-02` Raport serwisowy jest wspólny dla przezbrojeń i serwisowania. Każda pozycja ma własną deklarację 1–8 albo `+`, stanowisko i flagę zatwierdzenia. Powiązania z formami są osobnymi rekordami `service_shift_report_moulds` o rolach `from`, `to`, `serviced`; umożliwia to filtrowanie historii po konkretnej formie.

`FR-REPORT-03` Operator może zatwierdzić raport i cofnąć zatwierdzenie do edycji. Administrator widzi zapisane raporty w Analityka → Raporty i może filtrować po dacie oraz formie. API: `/machine-shift-reports/current`, `/service-shift-reports/current`, operacje `/current/confirm`, `/current/unconfirm` i listy administracyjne pod `/machine-shift-reports/` oraz `/service-shift-reports/`.

**Akceptacja:** po pracy nad przezbrojeniem i serwisem w tej samej zmianie operator widzi obie pozycje w jednym raporcie serwisowym; deklaracja dla jednej pozycji nie zmienia drugiej; wyszukiwanie formy obejmuje właściwą rolę powiązania; cofnięcie zatwierdzenia umożliwia poprawkę.

## 9. Analityka i godziny pracy

`FR-HOURS-01` Superadmin wybiera `task` oraz daty „od” i „do” w widoku Work hours. API `/work-hours/tasks` dostarcza listę zadań, a `/work-hours/summary` miesięczne sumy godzin, całkowitą liczbę godzin i grupowanie po STK. Wykres pokazuje godziny według miesiąca; tabelę STK można rozwinąć do pozycji składowych.

`FR-HOURS-02` Dla STK 1–5 źródłem są godziny maszyn z `work_hours` powiązane przez `stk`. Dla STK 6–7 źródłem są godziny ludzi z `work_hours_human`. Godziny ludzi dla STK 1–5 nie wchodzą do sumy.

`FR-HOURS-03` Koszt, gdy jest obliczany w odpowiedzi API, bierze stawkę z `stawki` dla STK i okresu `YYYY-MM`; gdy brak stawki z tego okresu, używa średniej dostępnych stawek danego STK. Źródłem nie jest `stk_cost`. Obecny wykres pokazuje wyłącznie godziny.

**Akceptacja:** zmiana zadania lub zakresu dat przelicza sumę i miesiące; godziny z niewłaściwego źródła STK nie są doliczane; brak stawki miesięcznej używa średniej tylko dla tego samego STK.

## 10. Wymagania dotyczące danych i działania

`FR-REPORT-04` Administrator może wysłać email z raportami produkcji, serwisu i przezbrojeń z wybranego dnia w Analityka → Raporty. MES → Settings pozwala superadminowi ustawić odbiorców, adres nadawcy i dwie godziny codziennej wysyłki według czasu serwera oraz ręcznie wysłać raport z wybranej daty. Ręczna wysyłka używa zapisanych ustawień. Pusta lista odbiorców wyłącza automat. Wiadomość HTML zawiera dwie tabele: **Maszyny** z pracą produkcyjną oraz **Serwis** z serwisowaniem i przezbrojeniami. Tabele pokazują datę, operatora, zlecenie, formy, stanowisko, deklarację i stan zatwierdzenia; wersja tekstowa pozostaje dostępna. Rejestr `report_email_send_slots` zapobiega automatycznej powtórce każdej z dwóch wysyłek po ponownym uruchomieniu backendu; ręczne ponowienie pozostaje możliwe.

Serwer SMTP, port, użytkownik, hasło, nadawca i rodzaj połączenia są konfigurowane w MES → Settings. Hasło jest szyfrowane w bazie i nigdy nie jest zwracane przez API. Backend przy pierwszym zapisie hasła tworzy prywatny plik `backend/.report_email.key` z uprawnieniami `0600`. Można zamiast tego ustawić stały `REPORT_EMAIL_ENCRYPTION_KEY` (Fernet) w środowisku procesu. Klucz musi być zachowany przy wdrożeniach i odtwarzaniu bazy; utrata klucza uniemożliwia odszyfrowanie zapisanego hasła. Dotychczasowe zmienne `SMTP_HOST`, `SMTP_FROM`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS` i `SMTP_SSL` służą jako wartości domyślne podczas przejścia na ustawienia z panelu. Czas wysyłki odpowiada lokalnemu czasowi procesu backendu.

**Akceptacja:** ręczna wysyłka wymaga wskazania dnia i zwraca liczbę pozycji; bez odbiorców, nadawcy lub konfiguracji SMTP pojawia się błąd; automat wysyła raport danego dnia po razie o każdej z dwóch godzin, także po restarcie lub przy wielu procesach backendu.

`DR-01` Relacje do form mają zachowywać `moulds.id` tam, gdzie to możliwe. Numer formy służy do prezentacji i do mapowania z systemów zewnętrznych; takie mapowanie musi być jawne i odporne na podobne numery.

`DR-02` Raporty zmianowe przechowują zarówno identyfikator operatora i zlecenia/pozycji, jak i datę oraz stanowisko. Deklaracja czasu 1–8 i zakończenie `+` są wzajemnie wykluczające się.

`NFR-01` Błąd importu musi być możliwy do odtworzenia z logu serwera bez ujawniania hasła w komunikacie frontendowym. Czas ostatniej udanej synchronizacji jest aktualizowany tylko po sukcesie.

`NFR-02` Operacje odczytu i zapisu mają respektować role w API, niezależnie od widoczności przycisków w frontendzie.

`NFR-03` Zmiana schematu bazy wymaga opisania migracji i sposobu obsługi danych istniejących. `backend/main.py` obecnie wykonuje `Base.metadata.create_all()` oraz ręczne instrukcje `ALTER TABLE` i uzupełnienia danych przy starcie; przed następną większą zmianą schematu należy ustalić jeden mechanizm wersjonowanych migracji.

## 11. Przebieg następnej zmiany

1. Dodaj do tego pliku cel zmiany, identyfikator wymagania i mierzalne scenariusze akceptacji. Oznacz decyzje jeszcze nieustalone.
2. Wskaż właściciela danych, tabele, kontrakt API, role i wpływ na frontend oraz import Oracle.
3. Zmień implementację i przygotuj migrację, jeśli zmienia się schemat danych.
4. Zweryfikuj scenariusze na danych reprezentujących przypadek zwykły, brak danych, duplikat i konflikt uprawnień, odpowiednio do zmiany.
5. Zaktualizuj specyfikację, jeżeli wynik implementacji różni się od pierwotnego wymagania.

## 12. Otwarte decyzje i ograniczenia stanu obecnego

- **Wersje tej samej formy:** `changeovers` przechowuje tylko dwa identyfikatory form. Gdy `from_mould_id = to_mould_id`, interfejs poprawnie wyświetla ten sam numer dwa razy, lecz nie pokazuje wersji „przed” i „po”. Przed dodaniem wersji trzeba określić ich źródło, identyfikator i wpływ na synchronizację oraz raport przygotowania.
- **Konfiguracja środowisk:** backendowy URL bazy i frontendowy adres API są obecnie wpisane w kodzie. Docelowy sposób konfiguracji dla środowisk lokalnego i produkcyjnego wymaga osobnej decyzji.
- **Migracje:** część zmian schematu jest wykonywana podczas importu aplikacji. Należy ustalić wersjonowanie i kolejność wdrażania zmian bazy przed dalszą rozbudową tabel raportowych.

## 13. Mapa do kodu

- Formularze i nawigacja: `../mouldbase_v2_frontend/src/App.jsx`, `../mouldbase_v2_frontend/src/components/`.
- Modele i autoryzacja: `backend/models/`, `backend/routers/auth.py`.
- Raport przygotowania: `backend/routers/production_preparation.py`, `backend/schemas/production_preparation.py`.
- Przezbrojenia i synchronizacja: `backend/routers/changeovers.py`, `backend/routers/changeovers_sync.py`, `backend/synch_przezbrojenia.py`.
- Produkcja i synchronizacja: `backend/routers/production.py`, `backend/routers/production_sync.py`, `backend/synch_produkcja.py`.
- Raporty zmianowe: `backend/routers/machine_shift_reports.py`, `backend/routers/service_shift_reports.py`, `backend/models/production.py`, `backend/models/service.py`.
- Godziny pracy: `backend/routers/work_hours.py`, `../mouldbase_v2_frontend/src/components/WorkHours.jsx`.
