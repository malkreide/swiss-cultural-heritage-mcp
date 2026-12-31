# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Die SIKART-Suche verlinkt Wikidata, GND und HLS.** `heritage_search_artists`
  zeigt in der Markdown-Ansicht neben dem SIKART-Eintrag die Normdaten-Links,
  die SIKART selbst liefert. Bisher standen sie nur im Profil und in der
  JSON-Ausgabe. Fehlende Links fallen weg.

## [0.6.2] - 2026-12-31

Wichtigster Punkt: Die SIKART-Werkzeuge liefern wieder Namen, IDs und Profile.
Wer in der JSON-Ansicht alte Feldnamen wie `HAUPTNR` liest, muss umstellen: Die
Quelle hat sie umbenannt, der Server reicht sie unverändert durch.

### Fixed

- **SIKART zeigt wieder Namen, IDs und Profile.** Die Quelle hat zwischen dem
  20.09. und dem 31.12.2026 ihre Spalten umbenannt (`HAUPTNR` → `ID`,
  `NAME`/`VORNAME` → `VORNAME_NACHNAME`, `SIKART_LINK` → `PERMALINK`, Geburt und
  Tod → `STARTDATUM`/`ENDDATUM` mit Typangabe). `heritage_get_artist` scheiterte
  deshalb an jeder ID mit HTTP 409, und `heritage_search_artists` sowie
  `heritage_cross_search` nannten in der Markdown-Ansicht jede Person
  «(Unbekannt)». Das Profil zeigt neu auch die Wikidata-ID.
- **Ein weiterer Spaltenwechsel fällt auf.** Fehlt die Schlüsselspalte, melden
  die SIKART-Werkzeuge einen Schema-Fehler statt namenloser Treffer. Ein neuer
  Live-Test ruft nachts ein Profil ab; bisher prüfte keiner diesen Weg.
- **Eine nicht numerische `artist_id`** ergibt eine Fehlermeldung, die sagt,
  woher die ID kommt.

### Changed

- Tool-Pin neu erzeugt: Die Beschreibung von `heritage_get_artist` nennt das
  Feld `ID` statt `HAUPTNR`. Name, Parameter und Annotationen sind unverändert.

## [0.6.1] - 2026-12-28

Wichtigster Punkt: Dodis und die Nationalbibliothek (Helveticat) liefern wieder
Ergebnisse. Für Clients sichtbar sind zudem der neue `serverInfo.name` und zwei
korrigierte Tool-Beschreibungen, siehe «Changed».

### Fixed

- **Dodis antwortet wieder.** Die Schnittstelle ist von `beta.dodis.ch` nach
  `dodis.ch` umgezogen; der alte Host antwortet mit 301. Der Abruf eines
  Dokuments scheiterte an der Egress-Allow-List («Host nicht in Allow-List:
  dodis.ch»), die Suche daran, dass ein POST keinem Redirect folgt. Basis-URL
  und Allow-List nennen jetzt `dodis.ch`, `beta.dodis.ch` ist entfernt. Die
  Pfade unter `/api` sind unverändert. Nightly rot seit 22.12.2026 (#123).

### Added

- **Das Nightly-Issue nennt, was gefallen ist.** Issue #121 (5.12.2026)
  enthielt nur den Link zum Lauf; dass Memobase viermal mit HTTP 503
  geantwortet hatte und kein Schema gebrochen war, stand erst im Log.
  `scripts/classify_live_run.py --befunde DATEI` liest jetzt jedes
  `<failure>` und `<error>` aus dem JUnit-XML und schreibt Test und Meldung
  als Markdown-Liste — einzeilig, auf 300 Zeichen gekürzt, als Code-Span,
  damit Text der Quelle weder Link noch @-Erwähnung wird. Der Workflow setzt
  die Liste ins Issue, ins Log von «Ergebnis durchreichen» und in die
  Zusammenfassung des Laufs. Die Tests lassen pytest selbst ein XML
  schreiben, statt eines von Hand anzunehmen.

- **Ein rotes `main` öffnet ein Issue** (`.github/workflows/main-rot.yml`).
  Nach jedem CI-Lauf entscheidet `scripts/main_ci_status.py`: Rot auf der
  Spitze des Standard-Branches öffnet ein Issue mit Label `main-rot` oder
  ergänzt das offene um Lauf, Commit und die nicht grünen Jobs samt Schritt;
  Grün auf der Spitze schliesst es.

  Anlass: Vom 08. bis 12.11.2026 war `main` rot, ohne dass es jemand sah.
  PR #110 (ruff-Bump) trug einen grünen Check vom 01.11., gerechnet gegen einen
  Stand ohne die Audit-Reports, die #111 dreissig Sekunden vor dem Merge nach
  `main` gebracht hatte. Verhindern lässt sich das nur in den
  Repo-Einstellungen («Require branches to be up to date before merging»);
  dieser Workflow sorgt dafür, dass es nicht wieder Tage unbemerkt bleibt.

  Nur der Lauf der aktuellen Spitze zählt: An jenem Tag gingen drei PRs binnen
  dreissig Sekunden nach `main`, und in welcher Reihenfolge ihre Läufe enden,
  ist nicht garantiert — ein später endender grüner Lauf eines älteren Commits
  schlösse sonst ein berechtigtes Issue. Ist die Spitze nicht ermittelbar, wird
  Rot trotzdem gemeldet und Grün schliesst nichts. `cancelled` und `skipped`
  ändern nichts. Der Standard-Branch kommt aus der Payload, nicht aus einem
  `main` im Code.

  Per `workflow_dispatch` lässt sich der Melder einmal probefahren, mit
  eigenem Label `main-rot-probe`, das kein echtes Issue berührt. Werte aus der
  Payload gehen nur über `env:` in Shell und Skript, nie über `${{ }}`.

- **Der SessionStart-Hook meldet ein nicht gesetztes `core.hooksPath`.**
  `core.hooksPath` gilt pro Klon und ist nicht versionierbar; ein
  pre-commit-Hook, den niemand installiert, schuetzt nichts. Solange es nicht
  auf `.githooks` zeigt, nennt `.claude/hooks/session-start.sh` das beim
  Sessionstart, mit dem Befehl. Zeigt es auf `.githooks`, schweigt er — in
  jeder Schreibweise, die git ausfuehrt. Verglichen werden dafuer
  Verzeichnisse, nicht Zeichenketten: git fuehrt den Hook bei `.githooks`,
  `./.githooks`, `.githooks/` und dem absoluten Pfad gleichermassen aus
  (nachgemessen mit git 2.43), und ein Stringvergleich haette bei zwei davon
  bei jedem Sessionstart einen Fehlalarm gegeben. `~` und Symlinks werden
  aufgeloest.

  Er **meldet**, er setzt nicht: Der Hook bleibt streng lesend und ueberschreibt
  keine Einstellung, die jemand bewusst anders haben kann. Zeigt
  `core.hooksPath` anderswohin, nennt die Meldung den Wert.

  Bedingung ist eine ausfuehrbare Datei in `.githooks/`, nicht der Name
  `pre-commit` — so bleibt die Zeile aus Repos ohne ausgelieferte Hooks fern,
  ohne Ausnahmeliste fuer die README. Sie haengt nicht am Remote und laeuft
  darum auch in einem Klon ohne `origin`.

  Eigener Abschalter `CLAUDE_SKIP_HOOKS_CHECK=1`. `CLAUDE_SKIP_FRESHNESS_CHECK`
  schaltet weiter **nur** die Aktualitaetspruefung ab: Eine Variable mit diesem
  Namen, die auch die neue Zeile schluckte, loege ueber das, was sie tut. Wer
  sie gesetzt hatte, um Ruhe zu haben, sieht die neue Zeile also einmal.

- **pre-commit-Hook gegen den unvollstaendigen Versions-Bump**
  (`.githooks/pre-commit`). Einmal pro Klon aktivieren:
  `git config core.hooksPath .githooks`.

  Anlass war der Bump auf 0.5.0: Die Version war gehoben, der Tool-Pin stand
  noch auf 0.4.0, und rot wurde das erst in der CI auf Python 3.11 — in
  `TestToolPins::test_pin_records_the_declared_version`, einem Namen, der den
  Zusammenhang nicht nennt.

  Der Hook bildet keine Pruefung nach, er ruft das vorhandene Gate
  `scripts/check_version_sync.py` auf; Hook und CI koennen damit nicht
  auseinanderlaufen. Er braucht keine Dev-Installation, laeuft in rund 140 ms,
  schweigt bei Erfolg und laesst sich mit `git commit --no-verify` oder
  `SKIP_VERSION_SYNC_HOOK=1` umgehen.

  Geprueft wird der **Index**, nicht der Arbeitsbaum. Nachgemessen: Steht `A`
  im Index und `B` im Arbeitsbaum, legt `git commit` `A` ab — ein
  Arbeitsbaum-Check ginge genau beim regenerierten, aber nicht gestagten Pin
  gruen durch. Bei `git commit -a` ist der Index bereits aktualisiert, wenn der
  Hook laeuft, also gibt es keinen Fall, in dem der Index die falsche Quelle
  waere.

  Aus eigener Fehlfunktion blockiert er nicht: kein python, unaufgeloester
  Merge oder Gate nicht im gestagten Stand → Commit durch, plus eine Zeile auf
  stderr, dass nichts geprueft wurde.

- **`scripts/check_version_sync.py` haelt jetzt auch `generated_for_version`**
  im Tool-Pin (`audits/tool-pins/current.json`). Vorher hielt das Feld nur
  `tests/test_server.py::TestToolPins::test_pin_records_the_declared_version`
  — dort gehoert es auch hin, weil derselbe Test die *lebenden*
  Tool-Definitionen gegen die Hashes stellt und dafuer die
  Projekt-Installation braucht. Genau deshalb konnte es aber nicht ueberall
  greifen: Der Hook faehrt ohne installiertes Paket.

  Die Meldung ist absichtlich eine eigene und nicht eine Zeile in der
  Drift-Liste: Den Pin traegt man **nicht** von Hand nach. Die Hashes daneben
  beschreiben die freigegebene Tool-Oberflaeche; ein nachgeschriebenes Feld
  behauptete eine Freigabe fuer eine Version, gegen die nie geprueft wurde.
  Das pauschale «Alle Stellen im selben Commit bumpen» fuehrte also genau in
  diesen Fehler.

  Die Erfolgsausgabe nennt jede geprüfte Stelle. Ohne das sieht ein gruener
  Lauf genauso aus, wenn eine Pruefung stillschweigend herausfaellt.

### Removed

- **Das Codex-Gate ist entfernt.** Weg sind `.github/workflows/codex-gate.yml`,
  `scripts/classify_codex_review.py` und `tests/test_classify_codex_review.py`;
  dazu die Codex-Zeile samt Erlaeuterung im PR-Template, der Abschnitt
  «Codex review gate» in beiden READMEs und die Gate-Abschnitte in `CLAUDE.md`.

  **Die Branch-Protection-Regel muss von Hand weg,** falls hier eine
  eingetragen ist: Diese Einstellung sperrt der Agent-Proxy mit HTTP 403 und
  ist von hier aus weder les- noch aenderbar. Bleibt sie stehen, waehrend der
  Workflow weg ist, verlangt der Default-Branch einen Check, den nichts mehr
  meldet.

  Stehen bleiben die Herkunftsangaben zu Befunden in `tests/`, die
  Branch-Namen der Zwei-Agenten-Anekdote und die bisherigen Eintraege hier.
  In `PROBE_REPORT_helveticat.md` ist der Verweis auf den entfernten
  `CLAUDE.md`-Abschnitt umformuliert statt geloescht — die Lehre («den Text
  lesen, nicht den Code») traegt ohne ihn.

### Fixed

- **Zwei Stellen behaupteten, der Nightly-Lauf bleibe grün.** Der Kopf von
  `nightly-live.yml` («The job itself stays green by design») und
  `CLAUDE.md` («statt den Lauf rot zu färben») widersprachen dem Schritt
  «Ergebnis durchreichen», der bei jedem Befund mit `exit 1` endet. Beide
  beschreiben jetzt, was passiert. Aus dem Issue-Text fällt die Liste der
  Quellen: Sie nannte SIK-ISEA, opendata.swiss und die Nationalbibliothek,
  nicht aber Memobase und Dodis, die nach ihr dazukamen. Welche Quelle
  betroffen ist, sagt jetzt der Testname.

- **Eine hängende Anfrage wird abgebrochen und wiederholt, statt den
  Aufruf zu beenden.** Die geplanten Live-Läufe 184 und 185 (21. und
  22.11.2026) fielen je an einem SIKART-Test: `httpx.ReadTimeout` nach 30 s
  gegen `datastore_search` auf opendata.swiss. Nachgemessen am 22.11.2026: Die
  Quelle war erreichbar und ihr Schema intakt, gesunde Antworten kamen in
  0,4–3,5 s, aber einzelne Anfragen hingen über 60 s — und dieselbe Anfrage
  direkt danach kam in 1,9 s. Drei Lücken machten daraus einen Fehler:
  1. **Zehn Aufrufstellen umgingen `_fetch_with_retry` ganz** — alle
     Werkzeuge für SIKART, Nationalmuseum und Helveticat samt Quersuche. Der
     Retry kam mit Memobase und Dodis ins Haus und wurde nur dort eingebaut.
     Ein Hänger hiess dort 30 s httpx-Timeout und Schluss, länger als das
     Budget von 25 s, das dem Client zugesagt ist. Jetzt laufen alle
     Upstream-Aufrufe über den Retry; `tests/test_retry_haenger.py` prüft das
     am Quelltext und nennt jede Stelle mit Zeilennummer, die es nicht tut.
  2. **Der erste Versuch bekam das ganze Budget.** Auch über den Retry hätte
     ein Hänger die 25 s allein verbraucht. Neu begrenzt
     `retry_attempt_timeout` (10 s) jeden Versuch einzeln; das ist fast die
     dreifache Reserve gegenüber der langsamsten gesunden Antwort und passt
     zweimal ins Budget. Live belegt am 22.11.2026: Eine
     `package_search`-Anfrage wurde nach 10,01 s abgebrochen, die Wiederholung
     kam in 0,80 s, und das Werkzeug lieferte sein Ergebnis.
  3. **Ein abgelaufenes Budget wurde zum «Interner Fehler».** Die Wanduhr ist
     ein `asyncio.timeout`, und das eingebaute `TimeoutError` steht nicht in
     `ExpectedUpstreamError`. So erreichte eine hängende Quelle das Modell
     auch bei Memobase und Dodis als Bug in diesem Server. Jetzt kommt ein
     `UpstreamTimeoutError`, eine Unterklasse von `httpx.TimeoutException`,
     und damit die Meldung «Zeitüberschreitung». Seit dem 7.8.2026 lag das
     offen; der bestehende Timeout-Test wirft `httpx.TimeoutException` sofort
     und simulierte nie einen Hänger.

  Jede der drei Zusicherungen ist einzeln gegengeprüft: neutralisiert, fallen
  je genau die zwei zugehörigen Tests. Wer die Quelle mit `curl` nachmisst,
  bekommt von opendata.swiss ein HTTP 403 vom nginx der Quelle — der
  User-Agent `curl/*` wird abgewiesen, `python-httpx` und der des Servers
  nicht (gemessen am 22.11.2026). Das ist keine Sperre der Quelle, sondern des
  Werkzeugs.

- **`scripts/check_version_sync.py` war unter Windows immer rot.** Auf einer
  cp1252-Konsole fand das Gate keine Abweichung und endete trotzdem mit Exit 1:
  ein `UnicodeEncodeError` an dem `→` in der *Erfolgsmeldung* (gemessen am
  8.11.2026, Windows 11). Damit haette auch der pre-commit-Hook jeden Commit
  abgelehnt, sobald `core.hooksPath` gesetzt ist. Die Ausgaben tragen jetzt
  `->`. Die CI sah das nie, weil ihre Runner UTF-8 sprechen;
  `tests/test_gates_cp1252.py` erzwingt die Kodierung per `PYTHONIOENCODING`
  und faellt deshalb auch auf Linux, gegengeprueft an der alten Fassung (beide
  Faelle rot).

- **Die Nationalbibliothek lieferte nichts — und die Quelle war nie zu.** Zwei
  der drei NB-Werkzeuge antworteten auf **jede** Eingabe mit einem Fehler,
  `heritage_get_publication` für jede gültige ID mit `idDoesNotExist`, und jede
  Quersuche mit dem Standard-`sources` trug einen `badArgument`-Block. Der
  Grund war ein einziger Parameter: der verdrahtete `metadataPrefix=oai_dc`.

  Der Endpunkt läuft auf Ex Libris Alma, und dort hängt ein `metadataPrefix`
  nicht am Repositorium, sondern an einem **Publishing Profile je Set**.
  `ListMetadataFormats` beschreibt deshalb, was die Software kann, nicht was
  dieses Haus publiziert. Gemessen am 20.09.2026 über alle 68 Sets × alle 5
  Prefixe (340 Abfragen `ListIdentifiers`):

  | `metadataPrefix` | Sets mit Profil | welche |
  |---|---:|---|
  | `marc21` | 66 / 68 | alle ausser `RFN`, `RFN2` |
  | `oai_dc` | 1 / 68 | nur `RFN` |
  | `oai_qdc` | 1 / 68 | nur `RFN2` |
  | `mods` | 0 / 68 | — |
  | `etdms` | 0 / 68 | — |

  Verdrahtet war also für 67 von 68 Sets das einzige Format, das nicht geht.
  Die Quelle antwortete mit `noRecordsMatch: No Publishing profile exists for
  given set and metadataPrefix`, und das las sich wie eine Absage. Es war die
  Antwort auf eine Anfrage, die es so nicht gibt — derselbe Fehlschluss, den
  `CLAUDE.md` unter «Ein 4xx ist kein Nein» am `lotId`-Fall festhält. Die
  **Positivkontrolle** stand dabei im eigenen Haus: `set_spec="RFN"` lief die
  ganze Zeit durch, mit demselben Code und derselben Allow-List.

  `_parse_oai_records` ist jetzt formatunabhängig — es nimmt das Kindelement
  von `<metadata>`, wie es kommt. MARCXML liest ein Mapping in dieselben
  Schlüssel, die der Dublin-Core-Zweig erzeugt; `oai_dc` und `oai_qdc` tragen
  denselben Code. Ein auf MARC umgestellter Parser hätte die zwei Sonderfälle
  lautlos geleert: Records ohne ein einziges Feld, sichtbar nur als «Ohne
  Titel».

- **`heritage_search_helveticat` sucht jetzt serverseitig.** Dieselbe Domain
  trägt einen SRU-Endpunkt (`/view/sru/41SNL_51_INST`, SRU 1.2 über CQL,
  `recordSchema=dc`, 327 Indexe) mit echter Volltextsuche über den
  Gesamtbestand. Ein `query` ohne `set_spec` läuft dorthin; `set_spec` und
  Zeitfenster weiter über OAI-PMH. Die Trennung ist gemessen und nicht
  Geschmack: SRU kennt die OAI-Sets nicht
  (`alma.mms_memberOf="helveticat"` → 0 Treffer), OAI-PMH kennt keine
  Volltextsuche.

  Vorher filterte `query` clientseitig über die ersten 100 Records eines Sets —
  100 aus Millionen, in einer Reihenfolge, die niemand wählt. «Volksschule
  Zürich» fand dort praktisch nie etwas. Über SRU: 4 Treffer eng, 346
  gelockert; `alma.title="Volksschule"` ergibt 960.

  Keine neuen Werkzeuge (weiter 11 von 15), keine geänderten Tool-Signaturen,
  keine neue Domain (die Egress-Allow-List bleibt unverändert). Die
  Identifier-Brücke ist als Roundtrip geprüft: SRU nennt eine MMS-ID,
  `heritage_get_publication` bekommt daraus `oai:helveticat.nb.admin.ch:<id>`
  und antwortet.

- **Drei stille Falschantworten, gegen die jetzt etwas steht.** Ein unbekannter
  SRU-Index ergibt HTTP 200, kein `diagnostic` und den **ganzen Katalog**:
  `dc.title="Volksschule"` liefert 2'244'233 statt 960 Treffern — und `dc.` ist
  der naheliegende Tippfehler, weil daneben `recordSchema=dc` steht. Deshalb
  eine Index-Whitelist statt einer Durchreiche, plus CQL-Maskierung.
  `maximumRecords` ist serverseitig bei 50 gedeckelt, lautlos. Und Alma füllt
  `dc:creator` in der SRU-Ansicht nie: alle Urheber stehen in
  `dc:contributor`, mit GND-Nummer und Relator-Code daran — ohne Rückgriff und
  Schnitt verschwiege die Markdown-Ansicht **jede** Autorenangabe.

- **Ein vorbestehender Anzeigefehler.** `date` und `language` dürfen in Dublin
  Core mehrfach vorkommen, und die Nationalbibliothek nutzt das. Die
  Markdown-Ansicht schrieb `['[2010]', '2010']` — die Python-Repräsentation der
  Liste — als Erscheinungsjahr in die Antwort.

- **Ein Kommentar in `server.py` behauptete etwas, das die Tabelle direkt
  darüber widerlegt.** Dort stand, `oai_dc` sei «für 67 von 68 Sets das einzige
  Format, das nicht geht» — `mods` und `etdms` antworten für *gar kein* Set,
  `oai_qdc` nur für eines. Der Satz verdeckte zudem den eigentlichen Defekt: Er
  liegt nicht in einer Lücke des Formats, sondern darin, dass der Server
  voreingestellt nach einem Format fragte, das dieses Haus für ein einziges Set
  publiziert.

  Gefunden hat das ein Codex-Review — an einer Abschrift dieses Satzes, nicht
  am Original. Deshalb hier an der Quelle korrigiert: sonst schreibt ihn der
  nächste Eintrag wieder ab. Ein `#`-Kommentar ausserhalb jeder Docstring, der
  SEC-022-Pin-Test belegt die unveränderte Tool-Oberfläche.

- **Der NB-Fehlertest prüfte nichts.** `test_direct_call_raises_tool_error`
  mockte OAI-PMH mit HTTP 503 und rief `heritage_search_helveticat` mit
  `query="x"` auf — seit dem 20.09.2026 der SRU-Weg. Die gemockte Route wurde
  nie angefragt; die ungemockte SRU-Anfrage endete in einem respx-Fehler, der
  als «Interner Fehler bei der Tool-Ausführung» herauskam, und
  `match="Fehler"` passte auf das Wort darin. Gegengeprüft am 22.11.2026:
  Entfernt man die 503-Behandlung in `_handle_error`, blieb der alte Test
  grün. Jetzt fährt er beide Zugänge (SRU und OAI-PMH), verlangt, dass die
  Route getroffen ist, und prüft die Meldung für 503 statt nur das Wort
  «Fehler». Mit derselben Neutralisierung fallen beide Fälle.

### Changed

- **⚠️ Neu-Abnahme nötig (SEC-022): Zwei Tool-Beschreibungen haben sich
  geändert.** Der Tool-Pin (`audits/tool-pins/current.json`) ist neu erzeugt.
  Die übrigen neun Tool-Definitionen sind unverändert; beide Änderungen
  korrigieren eine Beschreibung, die **falsch** war, nicht bloss knapp.

  `heritage_search_helveticat` — `query`, `set_spec`, `from_date` und
  `until_date` beschreiben jetzt, was sie wirklich tun. Insbesondere meinen
  `from_date`/`until_date` das **Änderungsdatum des Katalogsatzes**, nicht das
  Erscheinungsjahr; ein Buch von 1890 kann letzte Woche bearbeitet worden sein.

  `heritage_get_publication` — die Beschreibung versprach «vollständige
  Dublin-Core-Metadaten». Beides stimmte nicht: Die Quelle liefert MARCXML, und
  das Werkzeug bildet daraus eine **Auswahl** von Feldern ab. Was ausserhalb
  der Abbildung liegt — Kontrollfelder, die Ausgabebezeichnung (MARC 250),
  Erscheinungsverlauf, lokale Felder — fällt weg. Ein Modell, das «vollständig»
  liest, behandelt einen unvollständigen Satz als massgeblich. Die Beschreibung
  nennt jetzt die enthaltenen Felder, sagt ausdrücklich, was fehlt, und
  verweist für den ganzen Katalogsatz auf den Permalink.

- **`serverInfo.name` heisst jetzt `swiss-cultural-heritage-mcp`.** Vorher
  `swiss_cultural_heritage_mcp` — die Schreibweise des Python-**Moduls**, die
  es als Server-Bezeichner sonst nirgends gibt: `server.json` führt
  `io.github.malkreide/swiss-cultural-heritage-mcp` und als PyPI-Namen
  `swiss-cultural-heritage-mcp`, das Konsolen-Skript heisst so, das Repo auch,
  und der User-Agent meldete es schon immer mit Bindestrichen.

  Für Clients sichtbar: Seit der Ära `2026-07-28` steht die Identität in
  `_meta` **jeder** Antwort. Gemessen landet der Name auf allen sechs
  Antwortwegen — `tools/list`, `resources/list`, `resources/templates/list`,
  `prompts/list`, `server/discover` und `initialize`. Der Modulpfad bleibt:
  `python -m swiss_cultural_heritage_mcp.server` ist kein Fehlstand, sondern
  die einzige Schreibweise, die Python für Paketnamen zulässt.

  Der Wert kommt aus `__dist__` und ist kein Literal mehr — vorher standen zwei
  Schreibweisen desselben Namens an drei Stellen.

- **Reichhaltigere Felder im JSON-Modus.** `total` trägt bei einer SRU-Suche
  erstmals eine echte Gesamtzahl (`numberOfRecords`); OAI-PMH nennt keine, dort
  bleibt das Feld leer. Records aus OAI-PMH führen neu ihre Setzugehörigkeit
  (`sets`), Records aus SRU zusätzlich die Alma-`mms_id`. Ein Suchbegriff ohne
  Treffer löst einen gelockerten zweiten Anlauf aus (alle Wörter statt der
  Wortfolge) und wird dann als `match_type: fuzzy` markiert — dasselbe
  ARCH-003-Muster wie bei `heritage_search_artists`.

- **Die Quelle nennt sich ohne Protokoll.** `SOURCE_NB.name` lautet
  «Schweizerische Nationalbibliothek (Helveticat)» statt «… (Helveticat
  OAI-PMH)»: Die Quelle hat zwei Zugänge, und ein Lizenzhinweis, der einen
  davon nennt, wäre für die Hälfte der Ergebnisse falsch.

### Added

- **`PROBE_REPORT_helveticat.md`** — der Messbericht, auf dem die Änderungen
  oben beruhen: Befunde, funktionierende Kombinationen, drei Optionen mit
  Aufwand, eine Empfehlung und eine ausformulierte Verwerfen-Option. Sein
  letzter Abschnitt hält fest, was die Probe **nicht** hergibt: ein Zeitpunkt
  statt einer Reihe, ungeprüfte Nutzungsbedingungen des SRU, keine Aussage
  über die Herkunft der Profilkarte.

- **Aufzeichnungen, die es vorher nicht geben konnte.** `helveticat_1.xml`
  (SRU) und `publication_1.xml` (MARCXML) — der Recorder vermerkte bis jetzt,
  eine Erfolgs-Aufzeichnung gebe es «erst, wenn der Parser MARC21 lesen kann».
  Die ID des Einzelabrufs stammt aus der Suche daneben und nicht aus dem Code;
  zwei hingeschriebene IDs könnten nur belegen, dass zwei Stellen dieselbe
  Annahme teilen. Die OAI-Seite einer Sammlung fehlt weiterhin, jetzt aber aus
  genanntem Grund: 345 KB, und OAI-PMH kennt keinen Parameter für die
  Seitengrösse.

- **Der nächtliche Live-Lauf wacht jetzt über die Profilkarte.** Bisher deckte
  er von der Nationalbibliothek nur `ListSets` ab — das eine NB-Verb, das kein
  Publishing Profile braucht und als einziges nie kaputt war. Der Lauf wäre
  durch den ganzen Ausfall grün geblieben. Neu sind vier Fälle: Volltextsuche,
  Sammlungsabruf, die zwei Sonderfälle `RFN`/`RFN2` und die Brücke von der
  Suche zum Einzelabruf. Gegen die echte Quelle geprüft, dass sie den
  ursprünglichen Defekt fangen.

- **`serverInfo.name` wird gemessen.** `tests/test_server_identity.py` prüfte
  jedes Identitätsfeld — ausser `name`. Genau das eine ungemessene Feld war das
  eine, das abwich; der dortige Gegenprobe-Nachweis («6 Fälle rot») belegte das
  nicht und konnte es nicht, weil er die Fälle der gemessenen Felder zählte.
  Neu sind sechs Draht-Zusicherungen plus eine, die `__dist__` gegen
  `server.json` bindet. Die zweite ist nicht Zierde: Ohne sie vergleichen die
  sechs den Wert gegen sich selbst und bleiben grün, wenn man `__dist__`
  verdreht.

- **`tests/test_helveticat_zugaenge.py`** — 32 Fälle über die Profilkarte, den
  MARC-Parser, den SRU-Index-Schutz, die Zugangswahl, die gelockerte Suche und
  die Ausgabe. Gegenprobe über 16 Mutationen gefahren, jede Zusicherung einzeln
  neutralisiert, jede fällt mit den zugehörigen Tests. Sie hat dabei einen
  wertlosen Test widerlegt: Der Deckel-Test lief über das Werkzeug, dessen
  `limit` selbst auf 50 begrenzt ist, und blieb ohne den Deckel grün.

- **`tests/test_helveticat_doku.py`** — hält die READMEs gegen den Code, nicht
  gegen eine Liste im Test: Ist ein SRU-Endpunkt konfiguriert, muss das Wort in
  beiden Sprachfassungen stehen; der voreingestellte `metadataPrefix` muss
  genannt sein, wie er heisst. Anlass war, dass genau diese Doku nach der
  Umstellung zwei Tage lang den Zustand davor beschrieb, ohne dass ein Gate
  etwas sagte — die CI prüft Code, nicht Prosa.

  Gegenprobe: READMEs auf den Stand vor der Nachführung → alle vier Fälle rot;
  nur `SRU` entfernt → nur die zwei SRU-Fälle; nur `marc21` entfernt → nur die
  zwei Prefix-Fälle.

  Sein Docstring sagt auch, was er **nicht** kann: Er zählt Namen, keine
  Aussagen. Ob der Text die Zugänge richtig *beschreibt*, hält er nicht — genau
  daran ist der `INSTRUCTIONS`-Text im September vorbeigelaufen, der alle fünf
  Quellen nannte und trotzdem das falsche Tool als quellenübergreifenden
  Einstieg auswies.

## [0.6.0] - 2026-09-19

### Added

- **Das Codex-Urteil ist jetzt ein Check** (`.github/workflows/codex-gate.yml`,
  `scripts/classify_codex_review.py`). Anlass war die Frage nach Auto-Merge —
  und der Befund, dass Auto-Merge das Problem nicht loest: Es wartet auf
  *required status checks*, und Codex erzeugt keinen. Gemessen am 19.09.2026 an
  PR #91 nennt `get_check_runs` nur die drei `test`-Jobs, die Commit-Statuses
  sind leer (`total_count: 0`). Ein Befund ist ein Review-Objekt, ein
  befundloser Lauf ein Issue-Kommentar — keines von beidem kann ein Check sein
  oder «approven». Auto-Merge haette gemergt, sobald die CI gruen ist; das
  dauerte auf #91 26 Sekunden, Codex startete 2 Sekunden nach «ready».

  Die Einordnung steht in einem Skript neben ihrem Test und kennt die vier
  dokumentierten Faelle — Review-Objekt, Befundlos-Meldung, Kontingent,
  fehlende Environment — plus einen fuenften: Ein unbekannter Codex-Text wird
  woertlich zitiert statt einsortiert. `quota` und `environment` faerben rot,
  weil sie aussehen wie Stille und eine Absage sind; ein befundloser Lauf
  faerbt gruen, weil er ein Beleg ist und kein fehlendes Review.

  Gegenprobe je Zusicherung einzeln gefahren: entschaerfter Kontingent-Marker,
  entfernte Commit-Bindung, entfernte Autor-Pruefung, nicht uebersprungene
  Statustabelle und geschluckter Unbekannt-Text lassen jeweils genau den
  zugehoerigen Test fallen. Der Poll-Loop des Workflows ist gegen Fixtures
  gefahren (Befundlos in Runde 3, Kontingent, Timeout) und schreibt
  `GITHUB_OUTPUT` genau einmal.

  **Wirksam wird der Job erst als required check** fuer `main`; bis dahin ist
  er ein Hinweis. Und er belegt nur, dass Codex diesen Commit angesehen hat —
  ob ein gemeldeter Befund behoben wurde, prueft er nicht. Das steht so auch
  in seiner Zusammenfassung.

  **Die Statustabelle ist das Urteil, nicht ein Kommentar daneben.** Die erste
  Fassung dieses Gates wartete auf einen eigenen Kommittentext und uebersprang
  die Tabelle (`codex-pull-request-review-summary`). Die echten Daten des
  eigenen PR haben das widerlegt, bevor es Schaden anrichten konnte: Auf #90
  und #91 lief der Review durch (`Completed` um 06:37:08 bzw. 06:57:34, je rund
  60 Sekunden nach dem Merge) und Codex hinterliess WEDER ein Review-Objekt
  NOCH einen eigenen Kommentar. Das Gate haette jeden sauberen PR zwanzig
  Minuten blockiert und dann rot gemeldet. Die Tabelle wird jetzt gelesen, vor
  den Meldungstexten, und ueber ihre Commit-Spalte gebunden statt ueber einen
  Zeitstempel — sie wird in Ort fortgeschrieben, ihr `created_at` altert.

  Zwei weitere Annahmen sind damit korrigiert, beide datiert in CLAUDE.md:
  Codex meldet sich sehr wohl auf einem Draft (#92, acht Sekunden nach dem
  Anlegen, Environment-Meldung), und diese Meldung allein belegt nicht, dass
  in einem Repo keine Reviews laufen — #90 und #91 wurden am selben Morgen
  regulaer geprueft. Deshalb schlaegt eine `Completed`-Zeile zum Head die
  Environment-Meldung; fehlt die Zeile, gilt die Meldung und das Gate wird rot.

  Aufgezeichnet statt nachgebaut: Die Statustabelle in beiden Zustaenden und
  die Environment-Meldung samt Markdown-Link stehen woertlich mit Aufnahme-
  datum in `tests/test_classify_codex_review.py`.

- **Frischehinweise auf den auflistenden Methoden** (SEP-2549, Spec
  `2026-07-28`): `tools/list`, `resources/list`, `resources/templates/list`,
  `prompts/list` und `server/discover` antworten mit `ttlMs` 300000 und
  `cacheScope` `public`. Das SDK setzt sonst «sofort veraltet, nie geteilt» und
  lässt damit jeden Client bei jeder Verbindung neu auflisten — für
  Verzeichnisse, die per Dekorator beim Import feststehen.

  `resources/read` und `prompts/get` bleiben ohne Hinweis: das wäre eine
  Zusicherung über den Inhalt statt über das Verzeichnis.

- **Die Pruefsummen im Fixture-Nachweis waren Zierde.** `PROVENANCE.md` fuehrt
  je Datei einen SHA-256 — um genau einen Fall zu fangen: eine Aufzeichnung,
  die nach dem Lauf von Hand nachgebessert wurde. Eine korrigierte Antwort ist
  wieder eine erfundene, und von aussen ist ihr das nicht anzusehen.
  Nachgerechnet hat sie kein Test. `test_die_pruefsumme_im_nachweis_stimmt`
  tut es jetzt, ueber die Bytes auf der Platte statt ueber den Loader — genau
  die hat der Recorder gehasht.

- **Der Fixture-Nachweis wies jede gekürzte Aufzeichnung als vollständig aus.**
  `_kuerze` gab seine Zähler als `return vorher, nachher, geh(daten)` zurück.
  Python wertet von links nach rechts aus und liest die beiden Zahlen, **bevor**
  `geh` sie hochzählt — sie waren immer `(0, 0)`. Über jeder gekürzten Datei
  stand «ungekuerzt»; neun der zehn Aufzeichnungen sind es, die grösste trägt
  159 von 192 Listeneinträgen. Die Fixtures sind neu aufgezeichnet, damit die
  Zahlen aus einem echten Lauf stammen, und
  `test_der_nachweis_meldet_was_gekuerzt_wurde` fällt, wenn die Zähler wieder
  blind werden.

- **Protokoll-Gate: beide Spec-Aeren gepinnt und geprueft**
  (`tests/test_protocol_version.py`). `mcp` 2.x bedient zwei Aeren ueber
  denselben Server — den `initialize`-Handshake, der bei `2025-11-25`
  deckelt, und den Pro-Request-Envelope, der `2026-07-28` erreicht.
  `LATEST_PROTOCOL_VERSION` ist ein Alias auf die **moderne** Aera; wer nur
  dagegen pinnt, laesst genau die Aera frei wandern, die heutige Clients
  aushandeln. Beide sind jetzt einzeln gepinnt, ein Dependabot-Bump von
  `mcp` kann keine davon still verschieben.

  Nachgemessen statt aus Konstantennamen geschlossen: ein echter `initialize`
  durch den zusammengebauten ASGI-Stack. Ein Client, der ueber den Handshake
  nach `2026-07-28` fragt, bekommt `2025-11-25` zurueck.

  Beide READMEs beschreiben die Aeren; ein Test haelt jede Sprache einzeln
  dagegen — im Portfolio sind EN und DE desselben Repos schon dreimal
  auseinandergelaufen, weil nur eine Fassung nachgezogen wurde.

- **`Mcp-Session-Id` ist weiterhin freigegeben — und das steht jetzt in einem
  Test statt in einem Satz.** Der Docstring von `tests/test_cors.py` nannte den
  Header die Spur einer Mechanik, die `2026-07-28` abgeschafft habe. Das stimmt
  nicht: `mcp` 2.x bedient beide Protokoll-Aeren, die Session gehoert zur
  Handshake-Aera, und der Server gibt den Header nicht ohne Grund auch in
  `expose_headers` frei.

  Nachgemessen statt aus Spec-Text geschlossen: `MCP_SESSION_ID_HEADER` steht
  unveraendert in `mcp/server/streamable_http.py`, und ein echter `initialize`
  durch den zusammengebauten ASGI-Stack bekommt eine Session-ID im
  Antwort-Header zurueck.

  `test_der_session_header_ist_weiterhin_freigegeben` haelt beides fest. Die
  Gegenprobe zeigt, dass es die Luecke wirklich gab: nimmt man den Header aus
  der Freigabeliste, faellt genau dieser eine Test, und die sieben bestehenden
  bleiben gruen.

- **SessionStart-Hook `.claude/hooks/session-start.sh`** — meldet beim
  Sessionstart, wie viele Commits der ausgecheckte Stand hinter
  `origin/<Standard-Branch>` liegt, und schweigt bei 0. Anlass: ein veralteter
  Klon hat am 3.8.2026 zweimal eine rote CI erzeugt, deren Ursache nicht im
  Diff stand — es fehlten jeweils genau die Commits, die das Gate einfuehrten,
  an dem der Branch scheiterte. Der Handgriff stand schon in `CLAUDE.md`; neu
  ist, dass niemand mehr daran denken muss.
  Der Hook blockiert nie: kein `set -e` (Absicht, nicht Nachlaessigkeit — unter
  `set -e` wuerde der erste fehlschlagende git-Aufruf mit dessen Exit-Code
  enden, und ein Exit != 0 aus einem SessionStart-Hook wird gemeldet statt
  still verworfen), unbedingtes `exit 0`, Zeitlimit auf jeden Netzaufruf
  (Default 5 s), keine interaktiven git-Abfragen. Kein Repo, kein Remote,
  leeres Repo, haengendes Netz — alles geht still durch.
  Der Standard-Branch wird ueber `git ls-remote --symref origin HEAD`
  ermittelt, nicht als `main` angenommen: drei Server im Portfolio heissen ihn
  `master`. Derselbe Aufruf liefert auch die Spitze, weshalb der Normalfall
  ohne `fetch` auskommt.
  `tests/test_session_start_hook.py` faehrt das Skript gegen echte
  Wegwerf-Repos mit lokalen `file://`-Remotes; kein Test braucht Netz.

- **Aufgezeichnete Fixtures** in `tests/fixtures/` — zehn echte Antworten, eine
  je Abfrageform (vier Quellen, aber mehr Abfrageformen als Hosts). Abgegriffen
  über einen httpx-Response-Hook auf dem geteilten Client, ausgelöst von den
  Werkzeugen selbst. Herkunft, Datum, Auswahlregel und SHA-256 je Datei in
  `tests/fixtures/PROVENANCE.md`, neu aufzeichnen mit
  `scripts/record_fixtures.py`, geladen über `tests/fixture_data.py`.
  Portfolio-Konvention, gleich wie in `meteoswiss-mcp` und
  `swiss-statistics-mcp`.

  Zugeordnet wird beim Abspielen nach der **Anfrage** und nicht nach der
  Reihenfolge: `heritage_cross_search` und `search_heritage` fragen mehrere
  Quellen in einem Aufruf ab. Die Sets der Nationalbibliothek bleiben
  ungekürzt — das Werkzeug listet den Bestand, gekürzt log es.

- **`OaiError` und `_raise_if_oai_error`.** OAI-PMH meldet Fehler *im Rumpf*
  und mit HTTP 200: ein `<error code="…">` statt einer Trefferliste. Ohne
  Erkennung parst man null Records und meldet «keine Publikationen gefunden» —
  ein Ausfall in der Form eines gültigen Negativbefunds. `OaiError` erbt von
  `ValueError` und damit von `ExpectedUpstreamError`, dasselbe Muster wie
  `UpstreamSchemaError`: in `heritage_cross_search` fällt nur diese Quelle aus,
  während die anderen weiter antworten.

### Fixed

- **Die `instructions` schickten Clients auf das falsche Tool.** Die erste
  Fassung (PR #90) zaehlte fuenf Quellen auf und nannte danach
  `search_heritage` als DEN quellenuebergreifenden Einstieg. Dieses Tool
  erreicht nur Memobase und Dodis — `HeritageCollection` fuehrt genau diese
  zwei plus `all`. Fuer SIKART, Nationalmuseum und Helveticat gibt es ein
  zweites, `heritage_cross_search` («Quellenuebergreifende Kulturerbe-Suche
  (SIK-ISEA + SNM + NB)»), das ungenannt blieb. Eine Frage nach Ferdinand
  Hodler waere damit auf das Tool geroutet worden, das SIKART gar nicht kennt.

  Zwei weitere Saetze im selben Text waren falsch:
  `list_heritage_collections` war als Auskunft darueber ausgewiesen, «welche
  Institutionen angebunden sind» — es fuehrt aber nur die
  Gedaechtnisinstitutionen (memobase, dodis, bar, landesmuseum), sodass ein
  Client SIKART, Nationalmuseum und Helveticat als nicht verfuegbar gemeldet
  haette, im Widerspruch zu `serverInfo.description` und `tools/list`. Und
  «`response_format='json'` liefert denselben Inhalt» stimmt nicht:
  `get_heritage_item` entfernt `_DODIS_FULLTEXT_FIELDS` nur aus dem
  JSON-Zweig, waehrend die Markdown-Ansicht eine Whitelist ist, die
  `doc_summary` kuerzt. Keines der beiden Formate enthaelt das andere.

  Das wiegt, weil `instructions` das einzige Feld ist, das `server/discover`
  neben den Capabilities traegt: In der Aera `2026-07-28` ist es das Einzige,
  was ein Client ueber diesen Server erfaehrt, bevor er ein Tool waehlt.

  Gefunden hat es ein Review, kein Test — der Marker-Test prueft
  Quellennamen als Teilzeichenketten, und alle drei Saetze kamen dort gruen
  durch. `tests/test_server_identity.py` haelt jetzt wenigstens die
  mechanische Haelfte: Jeder Tool-Name, den die `instructions` in Backticks
  nennen, muss ein registriertes Tool sein, und es muessen mindestens zwei
  sein. Fliesstext liest auch dieser Test nicht, und das steht dort.

- **Der Server meldete bei jedem Aufruf `"version": ""`.** `MCPServer` nimmt
  `version`, `title`, `description`, `website_url` und `instructions` entgegen
  und setzt fuer keines davon etwas Eigenes ein — das SDK sagt es selbst
  (`Server.server_info`): «An unversioned server reports an empty `version`;
  the SDK never substitutes its own.» Uebergeben wurde keines der fuenf.

  Unter `initialize` stand `serverInfo` einmal je Verbindung. Seit
  `2026-07-28` gibt es keinen Handshake mehr, und das SDK stempelt die
  Identitaet stattdessen in `_meta` **jeder** Antwort — gemessen am 18.09.2026
  an `tools/list`, `resources/list`, `prompts/list` und `server/discover`, alle
  vier mit leerer Version. `server/discover`, die Methode, mit der die moderne
  Aera ueberhaupt erst nach dem Server fragt, lieferte ausserdem
  `"instructions": null`: Ein Client erfuhr, WAS es gibt, nie wofuer.

  Version, Beschreibung und Projekt-URL kommen jetzt aus den Paket-Metadaten,
  nicht aus Literalen. Die URL stand bis dahin als Literal im User-Agent, ein
  zweites Mal neben `[project.urls].Homepage`.

  `tests/test_server_identity.py` misst alle fuenf Felder durch echte
  HTTP-Anfragen auf beiden Aeren: Ein gesetztes Konstruktor-Argument ist noch
  kein Feld auf dem Draht — `instructions` etwa traegt `server/discover`, aber
  keine der auflistenden Methoden. Gegenprobe je Feld einzeln gefahren, keines
  blieb bei entferntem Argument gruen.

- **Der PyPI-Einzeiler nannte drei der fuenf Quellen.**
  `[project].description` sagte «SIK-ISEA, Nationalmuseum,
  Nationalbibliothek» — Memobase und Dodis fehlten. Genau der Fehlstand, den
  `tests/test_registry_manifest.py` fuer `server.json` und den Modul-Docstring
  schon hielt, an einer Stelle, an die er nicht sah. Er wiegt jetzt schwerer
  als vorher: Dieselbe Zeile ist seit dieser Aenderung
  `serverInfo.description` und steht damit in jeder Antwort der Aera
  `2026-07-28`.

  Die Marker-Pruefung laeuft neu ueber `_beschreibungen()` und damit ueber
  jeden Ort, der diesen Server in einem Satz beschreibt — `server.json`,
  `[project].description` und `INSTRUCTIONS`. Ein Ort mehr ist dort eine
  Zeile. Gegenprobe: Mit der alten Beschreibung fallen genau die beiden
  fehlenden Quellen auf.

- **Browser-Clients scheiterten am Preflight.** Spec `2026-07-28` routet eine
  Streamable-HTTP-Anfrage über `Mcp-Method`, `Mcp-Name` und
  `Mcp-Protocol-Version`; die CORS-Freigabeliste nannte nur `Mcp-Session-Id`
  und `Content-Type` — also den Session-Header, der für sich genommen keine
  Anfrage routet, und keinen der drei neuen. Ein Browser darf einen nicht
  safelisteten Header nicht senden, wenn der Server ihn nicht nennt: die
  Anfrage starb vor dem ersten MCP-Byte, während stdio und Python, für die kein
  Preflight gilt, weiterliefen. Deshalb war nichts rot.

- **`heritage_search_museum_datasets` lieferte zu jeder Anfrage nichts.** Der
  Organisationsfilter hiess `schweizerisches-nationalmuseum`; auf
  opendata.swiss heisst die Organisation `schweizerisches-nationalmuseum-snm`.
  CKAN beantwortet einen `q` mit einem unbekannten `organization:`-Term mit
  HTTP 200 und null Treffern, ohne Fehler und ohne Warnung. Gemessen am
  15.08.2026: ohne Kürzel 0 Datensätze, mit 10. Betroffen war auch die
  SNM-Spur von `heritage_cross_search`.

- **Sechs CKAN-Stellen schrieben eine Strukturänderung in eine Leermenge um.**
  Dreimal auf `records` (DataStore), zweimal auf `results` (`package_search`),
  einmal auf beides im Mehrquellen-Werkzeug — alle nach dem Muster
  `data.get("result", {}).get(<feld>, [])`.

  Fällt `result` weg, war die Trefferliste leer, und das Werkzeug antwortete
  «Keine Daten gefunden»: für das Modell nicht davon zu unterscheiden, dass
  SIK-ISEA oder das SNM nichts haben. **Zwei der sechs** lasen die Hülle sogar
  direkt aus `resp.json()`, ohne das `success`-Envelope überhaupt anzusehen —
  die beiden waren am leichtesten zu übersehen.

  Alle sechs laufen jetzt über `_ckan_result()`, das `result` **und** das
  gelesene Feld bestätigt und sonst `UpstreamSchemaError` wirft, mit den
  tatsächlich vorhandenen Schlüsseln in der Meldung.

  Der Typ erbt von `ValueError` und ist damit automatisch Teil von
  `ExpectedUpstreamError` — das ist hier tragend: Die Formänderung wird zur
  handlungsorientierten Meldung statt zu einem maskierten «Interner Fehler»,
  und im Mehrquellen-Werkzeug fällt nur *diese* Quelle aus, während die anderen
  weiter antworten.

  `records: []` bleibt ein normales Ergebnis: Bestätigt wird die **Anwesenheit**
  des Schlüssels, nicht sein Inhalt. CKAN liefert `records` bzw. `results` auch
  bei null Treffern.

  **Unverändert:** Eine Antwort, die statt eines Objekts eine nackte Liste ist,
  scheitert weiterhin an `data.get("success")` und wird als «Interner Fehler»
  maskiert — eine bewusste Entscheidung dieses Repos mit eigenem Test.

  Gefunden im Portfolio-Durchlauf zu
  [`FID-006`](https://github.com/malkreide/mcp-audit-skill/blob/main/checks/FID-006.md)
  am 2026-08-07: Acht Server im Portfolio sprechen mit CKAN, alle acht prüfen
  das `success`-Envelope, sieben defaulteten `result` danach.

- **The retry had six defects, all inherited from the shared template.** This
  server copied its retry from `reference/retry_backoff.py` in
  [mcp-data-source-probe-skill](https://github.com/malkreide/mcp-data-source-probe-skill),
  and the template shipped these until 2026-08-07. A sweep across eleven
  servers found that none read `Retry-After` and none jittered — one template,
  eleven copies, not eleven independent omissions.
  1. **No jitter.** The ladder was deterministic, so every client that hit the
     same outage retried in lockstep and the load returned as a wave exactly
     when the source recovered — the retry storm extending the outage it was
     meant to bridge. Now spread into `[0.5x, 1.5x]`.
  2. **`Retry-After` was never read.** A 429 or 503 answers the very question
     the backoff curve guesses at. Both RFC 9110 §10.2.3 forms are now read
     (delta-seconds and HTTP-date); an unparseable header yields `None` and
     falls back to the curve — it must never crash on the error path. The
     jitter on top is one-sided `[1.0x, 1.25x]`: the source said *when*, so
     later is polite and earlier ignores the value just read.
  3. **No cap on a single wait**, and the cap now binds *after* the jitter.
     `min(cap, base) * jitter` and `min(cap, base * jitter)` both contain a cap
     and a jitter; only the second is bounded — 20s times 1.5 is 30s.
  4. **The budget counted attempts, not seconds.** Four attempts against an
     upstream that takes 30s to time out is two minutes inside one tool call,
     and an attempt count never says so. Now 25s for the whole call, anchored
     on the MCP SDK's `MCP_DEFAULT_TIMEOUT = 30.0`.
  5. **Nothing held that budget.** It is now an `asyncio.timeout` wall-clock
     deadline rather than an httpx timeout: httpx bounds each *operation*, and
     its read timeout restarts with every chunk, so a slowly trickling response
     outlived the budget without any single read expiring.
  6. **Point six did not apply here.** `_fetch_with_retry` already ended in
     `raise last_error` rather than wrapping — the caller keeps the exception
     type and `.response`. A structured `upstream_unreachable` warning now
     records the type and which of the two limits ran out; the raise is
     unchanged. `UpstreamUnavailableError` covers the one case with no original
     exception.

  The new knobs are settings fields, matching how `retry_attempts` and
  `retry_backoff_base` are already configured: `retry_total_budget`,
  `retry_max_delay`, `retry_jitter_spread`, `retry_after_jitter`.

  New `tests/test_retry_policy.py`: `Retry-After` in both forms plus the
  refusal cases, the jitter spread, that the cap binds after jittering, and the
  one-sided `Retry-After` jitter.

### Bekannt / Known

- **`heritage_search_helveticat` und `heritage_get_publication` liefern keine
  Datensätze.** Sie fragen OAI-PMH mit `metadataPrefix=oai_dc` und ohne `set`.
  Die Schnittstelle verlangt ein `set` (`<error code="badArgument">The request
  is missing required set argument</error>`) und publiziert `oai_dc` nicht:
  `ListMetadataFormats` nennt mods, oai_dc, oai_qdc, marc21 und etdms, Records
  liefert aber nur `marc21` — dort 100 je Set (`helveticat`,
  `helveticat4slsp`, `xehelv`, `xdigicoll`; gemessen am 15.08.2026).

  Behoben ist damit die *Stummheit*, nicht die Funktion: statt «keine
  Publikationen gefunden» sagen die Werkzeuge jetzt, dass die Quelle die
  Anfrage abgelehnt hat. Damit sie wieder Datensätze liefern, muss
  `_parse_oai_records` MARC21 lesen können statt Dublin Core — ein eigener
  Schritt. Bis dahin gibt es für diese beiden Werkzeuge auch keine
  Erfolgs-Aufzeichnung; `tests/fixtures/PROVENANCE.md` sagt, warum.

- **Eine unerwartete Dodis-Antwort wurde zu null Treffern.** `_search_dodis`
  las `data if isinstance(data, list) else data.get("results", [])`.

  Zwei Formen sind hier wirklich gültig — Dodis antwortet als nackte
  Trefferliste **und** als Objekt mit `results`. Der stille Rest war der dritte
  Fall: ein Objekt **ohne** `results` — eine Fehlerseite mit HTTP 200, eine
  umgebaute Antwort — wurde zu null Treffern, und das liest sich wie «Dodis
  kennt dazu nichts».

  Der dritte Fall wirft jetzt `UpstreamSchemaError` mit den tatsächlich
  vorhandenen Schlüsseln. Beide gültigen Formen gehen unverändert durch; eine
  Bestätigung, die die Listenform mitgefangen hätte, hätte die Quelle
  kaputtgemacht statt sie zu prüfen.

  Nachtrag zum Portfolio-Durchlauf
  ([`FID-006`](https://github.com/malkreide/mcp-audit-skill/blob/main/checks/FID-006.md)):
  Der CKAN-Sweep reparierte die sechs CKAN-Stellen dieses Servers, Dodis ist
  die siebte Quelle.

## [0.5.0] - 2026-07-31

### Hinzugefuegt

- **Der Server nennt jetzt seinen Namen.** Bisher ging gegenueber jedem
  Upstream der httpx-Default hinaus: der Betreiber der Datenquelle sah
  eine Bibliothek, nicht uns, und hatte keinen Weg, uns bei Fehlverhalten
  zu erreichen. Neu traegt den HTTP-Client
  `swiss-cultural-heritage-mcp/<version> (+github.com/malkreide/swiss-cultural-heritage-mcp)`.

  Die Version stammt aus `importlib.metadata` und kann nicht getrennt vom
  Paket driften.

### Fixed

- **HTTP-Modus wies unter jedem echten Hostnamen mit 421 ab (SEC-005).**
  `build_http_app()` rief `mcp.streamable_http_app()` ohne `host` auf. Unter
  mcp 2.x ist das kein neutraler Default: das SDK leitet daraus seine
  Host-Allow-List ab und aktiviert bei loopback-artigem Wert automatisch
  `127.0.0.1:*`. Da das Argument selbst auf `127.0.0.1` defaultet, traf das jeden
  Container mit `MCP_HOST=0.0.0.0` — also den dokumentierten Deployment-Fall.
  Vor der Migration ging `host` an den `FastMCP`-Konstruktor, wo dieselbe Logik
  den echten Bind sah und den Schutz korrekt ausliess.

  Der Bind reist jetzt in die App, und eine echte Allow-List wird aus dem neuen
  `MCP_INBOUND_ALLOWED_HOSTS` gebaut. Ohne diese Variable bleibt der Schutz auf
  einem Nicht-Loopback-Bind bewusst aus und der Aufrufer warnt — eine geratene
  Liste wäre genau der 421-Fall.

  Die Einstellung heisst bewusst `inbound_allowed_hosts` und nicht
  `allowed_hosts`: letzteres ist in diesem Server die **Egress**-Allow-List
  (SEC-021) und meint die Gegenrichtung. Ein Test hält fest, dass ein Upstream
  wie `ckan.opendata.swiss` nicht in die eingehende Liste gerät.

  13 neue Tests, darunter der tragende Fall „richtiger Hostname, falscher Port"
  — nur er unterscheidet eine portgenaue Allow-List von einer, die alles
  durchlässt. Mutationsgetestet: nimmt man den `host`-Kwarg wieder weg,
  reproduziert der Test das 421.

  Geprüft mit dem wörtlichen CI-Kommando: 137 passed, 2 skipped, 7 deselected;
  `ruff check src/ tests/` clean.

- **The tool pin recorded the wrong release, and could not have recorded the
  right one (SEC-022).** `audits/tool-pins/current.json` said
  `generated_for_version: 0.3.3` while the package was at `0.4.0`, so the pin
  documented *which* tool surface was approved but not *for which* release.

  The cause was in the generator, not the file: `scripts/pin_tools.py` read
  `importlib.metadata.version()`, which returns `0.0.0+local` under the
  documented `PYTHONPATH=src` invocation. The value therefore depended on
  whatever happened to be installed in the caller's environment — which is why
  the pin test carried the comment *"version is environment-dependent and
  intentionally not compared"*. Uncomparable meant unchecked, and it drifted.

  The generator now reads the version from `pyproject.toml`. That makes the
  output deterministic — correct even with nothing installed, which the old
  code could not manage — and makes the field safe to assert. Two tests do:
  one compares the pin against `pyproject.toml`, one pins the generator's own
  version source so a regression there cannot make the first test fail for the
  wrong reason. Both are mutation-tested.

  **No tool contract moved:** `manifest_sha256` stays `fc22092d79e4…` and every
  per-tool hash is byte-identical; the version line is the whole diff.
  Regeneration is idempotent.

### Changed

- **Migrated to the `mcp` 2.x server API.** Pin `>=1.28.1,<2` → `>=2.0.0,<3`;
  `FastMCP` → `MCPServer` (`mcp.server.mcpserver`). The floor is hard: 2.0.0
  removed `mcp.server.fastmcp` with no compatibility shim, so this code cannot
  run on 1.x, and a `>=1.x` range would let a resolver pick a version that
  fails at import.

  Existing clients see no difference — the legacy `initialize` handshake still
  caps at 2025-11-25. mcp 2.x does additionally serve a "modern" per-request
  envelope era that reaches 2026-07-28, so a 2.x-aware client negotiates the
  newer revision. Not a break, but not a protocol no-op either.

- **The OBS-001 error-flag test now goes through the real protocol path.** It
  reached into `mcp._mcp_server.request_handlers[CallToolRequest]`, a mapping
  2.x no longer has. The replacement uses the in-process `mcp.client.Client`,
  which is closer to what a real client does: `is_error` is set by the server's
  CallTool handler, not by the tool function, so `MCPServer.call_tool()` alone
  would not have exercised it.

  Verified: 2 failed / 122 passed / 7 deselected — identical to the 1.x
  baseline, and the two failures are the pre-existing `TestTracing` ones
  (missing optional OpenTelemetry packages), confirmed to fail the same way
  under mcp 1.x. `ruff check src/ tests/` clean, fresh-venv install clean.

  **No tool contract moved:** `scripts/pin_tools.py` regenerates a
  byte-identical `manifest_sha256` (`fc22092d79e4…`, 11 tools). Unrelated
  observation, left alone: `generated_for_version` in the committed pin still
  reads `0.3.3` while the package is at `0.4.0`.

## [0.4.0] - 2026-07-19

Adds a **federated memory-institution facade** over two newly probed Swiss sources —
**Memoriav / Memobase** and **Dodis** (Diplomatic Documents of Switzerland) — bringing
the server to **11 tools across five data sources**. The server stays in **Phase 1
(read-only)**: all three new tools are annotated `readOnlyHint: true` and only issue
HTTP GET/POST reads against public, no-auth upstreams.

### Added
- **Three federated tools** (`MODUL 5` in `server.py`), following the task's requested
  signatures:
  - `search_heritage(query, collection, date_from, date_to, media_type)` — `collection`
    is an enum (`memobase | dodis | all`). For `all`, both sources are queried in
    parallel with per-source progress/warnings via the injected `Context`; if one
    source fails the other still returns (surfaced in `meta.errors`), and only a
    total outage raises `isError`.
  - `get_heritage_item(collection, item_id)` — full metadata for one object.
  - `list_heritage_collections()` — discovery tool listing each source's protocol,
    auth and licence, **including the probed-but-not-connected sources** (Bundesarchiv,
    Landesmuseum) and the reason each is excluded.
- **Provenance + split licence in every result.** Each hit carries `source`, a
  `permalink`, and the licence reported **separately for metadata and for the digitised
  object** — they diverge (metadata is open Linked Open Data; a Memobase digitised
  object may be `In Copyright` / access `onsite`, exposed from
  `rightsstatements.org`). Only metadata and links are returned; **copyright-protected
  full texts are never reproduced** — Dodis transcription/fulltext fields
  (`doc_att_file_content`, `doc_att_xmlTranscription_ids`) are excluded from both the
  markdown view and the JSON envelope, and the Dodis regest is length-capped.
- **Resilience: retry with exponential backoff.** New `_fetch_with_retry` wraps the
  memory-institution fetches (5xx / 429 / network / timeout → up to `retry_attempts`
  tries with `retry_backoff_base * 2**(n-1)` waits, default 2s/4s/8s; 4xx except 429
  never retried). `_http_post` (JSON) and an optional `headers` argument on `_http_get`
  were added (Memobase requires `Accept: application/ld+json` content-negotiation).
- Egress allow-list extended with `api.memobase.ch` and `beta.dodis.ch` (see
  `docs/network-egress.md`); permalink hosts are linked but never fetched, so they are
  deliberately not allow-listed.
- Architecture-decision section (bilingual READMEs) documenting the **live probe of
  2026-07-19**: why Memobase and Dodis are connected and why Bundesarchiv (eIAM +
  reCAPTCHA) and Landesmuseum (no public API) are not.
- New unit tests (happy path, single/all collection, client-side date & media-type
  filters, partial failure, retry-on-503, timeout, fulltext-non-leak, discovery) and
  `@pytest.mark.live` tests against the real Memobase and Dodis APIs.

### Security
- **`SEC-022` tool-pin re-approval note:** `audits/tool-pins/current.json` was
  regenerated (8 → 11 tools) to record the three new tools `search_heritage`,
  `get_heritage_item`, `list_heritage_collections`. No existing tool's name,
  description, or schema changed; the pin update reflects only the added tools.

## [0.3.0] - 2026-06-02

This release lands the full **mcp-audit-skill** remediation series (PRs #19–#30) on top of the SIK-ISEA / NB data-source rebuild: typed structured output, optional distributed tracing, structured JSON logging, OGD licence attribution, fuzzy search fallback, `isError` error flagging, a single env-driven configuration object, and tool-prompt drift pinning. The audit board moves from `0 PASS / 17 PARTIAL / 4 FAIL` to **19 PASS / 2 accepted-risk / 0 open** — see [`audits/2026-06-02-swiss-cultural-heritage-mcp-rerun/report.md`](audits/2026-06-02-swiss-cultural-heritage-mcp-rerun/report.md).

> **⚠️ Breaking for JSON consumers** (`response_format="json"`): see the Changed section. Markdown output (the default) is unchanged.

### Security
- Audit finding `SEC-022`: tool-definition pinning for rug-pull / drift detection. `audits/tool-pins/current.json` now commits a SHA-256 of every tool's `name` + cleaned docstring (the LLM-facing `description`, plus a manifest hash); `scripts/pin_tools.py` regenerates it and a new `TestToolPins` fails CI on any silent change, forcing a conscious update + a CHANGELOG re-approval note. The pin intentionally excludes the pydantic/SDK-generated JSON schema, whose serialised form varies across dependency versions (so it stays stable across benign dependency bumps); the schema/IO contract is covered by the structured-output and input-validation tests. The `<server>__<tool>` namespacing half is breaking (every tool id changes → major bump) and is documented as a deferred Phase-2 decision in `docs/security.md`; the consistent `heritage_` prefix is retained. **Re-approval note:** this change does not alter any tool's name, description, or schema — the pin records the existing definitions, so no client re-approval is required.
- Audit finding `OBS-001`: handled upstream failures (HTTP error, timeout, network, XML-parse, CKAN `success:false`) are now **raised as `ToolError`** via a new `_raise_tool_error` helper instead of being returned as plain `Fehler: …` strings. The masking decorator passes `ToolError` through and the MCP SDK wraps it in a `CallToolResult` with `isError: true`, so the client/LLM can distinguish a failure from a successful (or empty) result. Genuine empty results ("Keine … gefunden") remain normal, non-error responses. The structured `upstream.error` warning (`OBS-003`) is still logged on the way out.
- Audit finding `SEC-004`: `_assert_allowed` now also enforces an **HTTPS-only scheme** (rejects `http://`/`file://` and other schemes even for an allow-listed host, e.g. a redirect downgrade) — defense-in-depth on top of the two-host egress allow-list. The heavier IP-blocklist and DNS-pinning (`SEC-005`) measures are documented as deliberately deferred (low real risk given the closed allow-list and no user-controlled host), with the explicit trigger that would make them required — see `docs/security.md` (SSRF & DNS rebinding).
- Audit findings `SCALE-002` / `SCALE-003`: documented the **single-instance constraint** for the Streamable-HTTP deployment and the path to safe horizontal scaling (edge sticky-sessions on `Mcp-Session-Id` with failover testing, or a shared Redis/Durable-Objects session backend) in a new `docs/scaling.md`, linked from both READMEs. The transport session is in-process; the tool logic itself remains stateless.
- Audit finding `OBS-002`: unhandled (programming) errors no longer leak their internal exception text to the client/LLM. The official `mcp.server.fastmcp` SDK has no `mask_error_details` flag (that exists only in the standalone `fastmcp` package) and otherwise wraps every tool exception as `ToolError(f"Error executing tool {name}: {e}")`. A new `mask_unexpected_errors` decorator on every tool logs the full exception to stderr (server-side) and re-raises a generic `ToolError`, so the error is still surfaced as an error result (`OBS-001`) but with internals masked.
- Audit finding `SDK-004`: Streamable-HTTP transport now mounts CORS middleware that exposes `Mcp-Session-Id` (so browser clients can read/continue the session) with an explicit, non-wildcard origin allow-list via `MCP_CORS_ORIGINS`.
- Audit finding `SEC-016`: the HTTP host now defaults to `127.0.0.1`; only the container image sets `MCP_HOST=0.0.0.0`, preventing accidental all-interface binding outside a container.

### Added
- Audit finding `ARCH-004`: a single `Settings(BaseSettings)` object (env prefix `MCP_`, via `pydantic-settings`) is now the source of truth for all configuration — upstream endpoints, the SIKART resource id, HTTP timeout/limits/redirects, the egress allow-list, and transport/host/port/log-level/CORS-origins. Every field is overridable per environment via `MCP_*` env vars (e.g. `MCP_HTTP_TIMEOUT=10`, `MCP_TRANSPORT=http`) **without editing code**, removing the previous reliance on global module constants. The public module constants (`CKAN_API`, `ALLOWED_HOSTS`, …) remain as stable aliases derived from `settings`. The entry point selects the transport from `MCP_TRANSPORT` (with `--http` kept as a CLI alias) instead of parsing `sys.argv` for host/port.
- Audit finding `OBS-006`: optional OpenTelemetry distributed tracing. New `_init_tracing()` sets up an OTLP exporter, a resource (`service.name`/`service.version`/`deployment.environment`), and httpx auto-instrumentation; `mask_unexpected_errors` opens one span per call (`mcp.tool.<name>` with `mcp.tool.name` + `is_error` attributes — no payloads/PII), so each upstream request (SIKART/SNM/NB) appears as a child span and cross-search fan-out latency is observable. It is **gated behind `OTEL_EXPORTER_OTLP_ENDPOINT`** and packaged as an optional `otel` extra (`pip install '.[otel]'`), so stdio/local runs have zero overhead and no extra dependency; if the env var is set but the packages are missing, it logs a warning and continues without tracing. Endpoint/headers follow the standard `OTEL_*` env vars; `DEPLOYMENT_ENV` sets the environment label.
- Audit finding `OBS-003`: structured logging. Added `structlog` (new runtime dependency) configured to emit **JSON to stderr** — stdout stays reserved for the MCP stdio protocol (`OBS-004`). Every tool call is logged via `mask_unexpected_errors` with bound context (`tool` name + best-effort MCP `request_id`, propagated through `contextvars` so deep logs inherit it): an `info` `tool.call` per invocation, an `error` `tool.unexpected_error` (with `exc_info`) on masked failures, and a `warning` `upstream.error` (error class + HTTP status only — no payloads/PII) for each handled upstream failure in `_handle_error`. Level is configurable via `MCP_LOG_LEVEL`; the prior stdlib `logging` last-resort logger is replaced.
- Audit finding `ARCH-003`: "not found" heuristics. The `ResultEnvelope` gained a `match_type` field (`Literal["exact","fuzzy","none"]`). The two free-text CKAN search tools now retry on zero exact hits with a loosened query and label the result `fuzzy` — `heritage_search_artists` re-queries with the most specific (longest) term, `heritage_search_museum_datasets` re-queries with OR-joined Solr prefix wildcards. Markdown responses show a fuzzy notice; JSON `none` results are now a structured envelope (`count: 0`, `match_type: "none"`) instead of a bare string, while keeping the existing actionable hint text. NB/Helveticat has no server-side search, so it stays exact-only (documented in the tool + the empty-result hint).
- Audit finding `SDK-003`: context injection for progress + logging. `heritage_cross_search` (which fans out to three upstreams, typically > 2 s) now accepts an SDK-injected `ctx: Context` and calls `ctx.report_progress()` after each completed source and `ctx.warning()` for each failing source — so clients get an incremental progress signal and a *structured* warning instead of the per-source error being silently folded into the result text. The fan-out switched from `asyncio.gather` to `as_completed` for incremental reporting (requested source order is preserved in the output). `ctx` is excluded from the public input schema and defaults to `None`, so direct/test calls without a request still work.
- Audit finding `CH-004`: OGD-CH licence/attribution compliance. Every markdown response now ends with a **"Datenquelle & Lizenz"** footer (source name, licence, URL), and `heritage_cross_search` tags each result line with its own source (`` `[SIK-ISEA]` ``/`` `[SNM]` ``/`` `[NB]` ``) so provenance survives when a single item is copied out of an aggregated answer; its JSON sections now carry `license`/`url` per source. Builds on the `ResultEnvelope.source` block from `SDK-002`. The SIK-ISEA source-level licence was also corrected to `CC BY` to match the project's own documented OGD terms (`heritage://sik-isea/overview`, README).
- Audit finding `SDK-002`: typed structured output. Search/list tools now return a consistent `ResultEnvelope` Pydantic model (`source` + licence, `count`, `total`, `offset`, `has_more`, `results`, optional `meta`) in `response_format="json"` mode, so the official SDK emits real MCP structured content plus an `outputSchema`. Markdown remains the default human-readable view over the same data (return type is `ResultEnvelope | str`). `heritage_cross_search` gained a `response_format` parameter and returns multi-source provenance in its envelope.
- Audit finding `ARCH-012`: `.github/dependabot.yml` (monthly pip / GitHub Actions / Docker update PRs) and a "MCP Protocol Version" section in both READMEs documenting the supported version (`2025-11-25`) and SDK-pin update policy.
- Audit finding `OPS-003`: `docs/roadmap.md` declaring the read-only Phase 1 scope and the Phase 1 → 2 gate; the phase is now stated in both READMEs.
- Audit findings `SEC-019` / `SEC-013` / `SCALE-006`: lethal-trifecta assessment, secret-management note, and recommended container resource limits added to `docs/security.md`.

### Changed
- **Breaking (JSON consumers):** `response_format="json"` now returns the typed `ResultEnvelope` (fields `source`/`count`/`total`/`offset`/`has_more`/`results`/`meta`) instead of the previous ad-hoc keys (`artists`/`datasets`/`records`/`sets`). Record lists moved under `results`; provenance and licence are under `source`. Markdown output is unchanged.
- `_http_get` follows redirects manually and re-checks the egress allow-list (`ALLOWED_HOSTS`) on every hop; the client keeps `follow_redirects=False` so per-hop validation still closes the redirect-chain SSRF vector
- `nightly-live.yml` no longer hard-fails on upstream API breakage — it opens or updates a `nightly-live-failure` GitHub issue instead, matching the workflow's documented intent
- SIK-ISEA: `heritage_search_artists` / `heritage_get_artist` now query the CKAN DataStore API (`datastore_search` on the SIKART resource) with server-side full-text search and pagination
- Nationalbibliothek: `NB_OAI_PMH` now targets `helveticat.nb.admin.ch/view/oai/41SNL_51_INST/request`; the OAI-PMH (`oai_dc`) design is unchanged
- CKAN base URL switched to the canonical `ckan.opendata.swiss` host (avoids the `302` from `opendata.swiss`)
- Egress allow-list reduced to the hosts actually used: `ckan.opendata.swiss`, `helveticat.nb.admin.ch`
- Documentation (`README.md`, `README.de.md`, `EXAMPLES.md`, `docs/`) updated to match the rebuilt SIK-ISEA / NB data sources

### Removed
- `heritage_search_artists` parameters `period` and `technique` — the SIKART dataset has no structured fields for them; `query` covers professions via the biography line
- Unused `_paginate` helper (artist search now paginates server-side via CKAN)

### Fixed
- HTTP entry point: `--http` mode previously called `mcp.run(transport="streamable-http", port=port)`, but the official SDK's `run()` takes no `port` argument — the server now configures host/port on `mcp.settings` and serves the CORS-wrapped app via uvicorn (`SDK-004` / `SCALE-001`).
- Documentation drift: both READMEs said "9 tools"; the server registers 8 (`OPS-002`).
- Test isolation: the shared `httpx.AsyncClient` is now reset between tests, fixing `RuntimeError: Event loop is closed` when live tests run in pytest's per-test event loops
- HTTP redirects are followed again — a `302` from opendata.swiss previously surfaced to users as `Fehler: API-Anfrage fehlgeschlagen (HTTP 302)`
- SIK-ISEA module pointed at a non-existent host (`api.sik-isea.ch`); it now uses the real SIKART artist dataset (~17'000 records) on opendata.swiss
- Nationalbibliothek module pointed at a non-existent OAI-PMH endpoint (`www.nb.admin.ch/oai/oai-provider`); it now uses the real Helveticat OAI-PMH provider

## [0.2.0] - 2026-05-21

### Added
- `/health` endpoint for Render / Kubernetes / Cloud Run liveness probes
- Hardened `Dockerfile` (non-root UID 10001, slim Python base)
- `docs/security.md`, `docs/network-egress.md`, `docs/data-residency.md`
- Nightly live-test CI workflow (`.github/workflows/nightly-live.yml`)
- `NbCollectionsInput` Pydantic model for `heritage_list_nb_collections`
- `.gitignore`
- Reproducible audit deliverables under `audits/` (baseline + re-run reports, per-finding files)

### Changed
- HTTP client now owned by FastMCP `lifespan`; a single `httpx.AsyncClient` is reused across all requests
- All tools catch the narrow `ExpectedUpstreamError` tuple instead of bare `Exception`
- Dependency upper bounds tightened (`<2.0.0` on `mcp`, `<1.0.0` on `httpx`, `<3.0.0` on `pydantic`, `<1.0.0` on `defusedxml`)
- `__version__` derived from `importlib.metadata.version()` (single source of truth)
- `heritage_cross_search.idempotentHint` corrected from `False` to `True`
- README (EN + DE): Render section now requires the Frankfurt region for Swiss public-sector deployments

### Security
- Egress allow-list (`ALLOWED_HOSTS` frozenset) enforced on every HTTP request
- `follow_redirects=False` on the shared httpx client to close the redirect-chain SSRF vector
- Swapped `xml.etree.ElementTree` → `defusedxml.ElementTree` for OAI-PMH parsing
- Programming bugs now propagate to the framework layer instead of being hidden in user-facing strings

## [0.1.0] - 2026-03-13

### Added
- Initial release with Phase 1 implementation (no authentication required)
- **SIK-ISEA module**: `heritage_search_artists`, `heritage_get_artist`
- **SNM module**: `heritage_search_museum_datasets`, `heritage_browse_collection`
- **NB module**: `heritage_search_helveticat`, `heritage_list_nb_collections`, `heritage_get_publication`
- **Cross-source**: `heritage_cross_search` — parallel search across all three sources
- 2 Resources: `heritage://sik-isea/overview`, `heritage://nb/collections`
- 2 Prompts: `heritage_research_artist`, `heritage_find_educational_resources`
- Dual transport: stdio (Claude Desktop) + Streamable HTTP (cloud/Render.com)
- GitHub Actions CI (Python 3.11, 3.12, 3.13)
- Bilingual documentation (DE/EN)
- 36 unit and integration tests (mocked HTTP via respx)
