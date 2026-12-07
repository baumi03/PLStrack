# Scannersteuerung für den Z+F IMAGER 5016 und neue Farbschemata in LK5Control

* **Author:** Pascal Baumann
* **Date:** 2026-12-07

## Overview

LK5Control steuert heute Schlitten und Interferometer. Den Scan startet eine Person von Hand und bestätigt ihn danach mit einer Scan-ID. Künftig soll LK5Control auch den Scanner bedienen, mit sechs Funktionen:

1. per IP-Adresse verbinden und trennen
2. Status lesen
3. Scaneinstellungen setzen
4. Scan starten und stoppen
5. Scanende zuverlässig erkennen und den Scannamen mit dem Interferometer-Datensatz verknüpfen
6. Scandatei in den Projektordner kopieren

Dafür startet LK5Control das vorhandene Hilfsprogramm `PLSMon_Z+F_Ctrl.exe` aus einer lokalen PLSmon-Installation als unsichtbaren Kindprozess. Die bedienende Person gibt die Zielpositionen ein und bestätigt einmal pro Messreihe, dass die Kabel am drehenden Scannerkopf sicher liegen. Danach laufen Fahrt, Beruhigung, Interferometer-Messung, Scan und Speichern ohne weitere Eingaben.

Unabhängig davon bekommt die Oberfläche neue Farben für den hellen und den dunklen Modus.

**Ergebnis des Brainstormings:** Das Vorhaben ist grundsätzlich machbar, der echte Scanner-Adapter kann aber noch nicht gebaut werden. Es fehlen die Erlaubnis zum Start der EXE und ein am Gerät bestätigtes Protokoll. Außerdem hat die heutige Ablaufsteuerung Lücken, die vor einer automatischen Messreihe zu schließen sind. Der manuelle Ablauf sollte als Rückfallweg bleiben.

**Grundlage:** Sieben Prüfperspektiven, alle abgeschlossen: Architektur, Code-Details, Umfang, Verständlichkeit und Bedienung, Umsetzbarkeit, Struktur, Widerspruchsanalyse. Es wurde nur gelesen. Kein Programm wurde gestartet und kein Gerät angesprochen.

Pfadkürzel in diesem Dokument:

* `S/` = `Quellcode/src/ifm_bridge/`
* `Design` = `docs/designs/interferometer_stage_tls_test_track.md`
* `PLS/` = `C:/Program Files/PLSmon 0.1.44/_internal/PLSMon_Z+F_Ctrl/`
* `O/` = Konstantenauszüge aus dem PLSmon-Bytecode (temporärer Ordner, nicht im Repository)

## Analysis

### Belegte Fakten

„Belegt“ heißt: im Code oder Dokument gelesen, nicht an der Hardware geprüft.

**Erlaubnis und Schnittstelle**

| Fakt | Beleg |
| :--- | :--- |
| Die Nutzung der proprietären Teile braucht eine Genehmigung von Z+F. Der Lizenzhinweis selbst erteilt keine. | `PLS/LICENSE.txt:35-38` |
| Es gibt eine Protokollbeschreibung: `ACQUISITION_BACKEND.md` und `ACQUISITION_CONTRACT.md`. Sie liegt im externen Projekt des PLSmon-Entwicklers und uns nicht vor. | `PLS/README.md:17-18` |
| PLSmon kennt getrennte Ereignisse für „Aufnahme fertig“, „Prüfung fehlgeschlagen“ und „Download fehlgeschlagen“. | `O/backend_events.outline.txt:75` |
| PLSmon kennt den Fall, dass eine Scandatei nur einen Teilscan enthält. | `O/recording.outline.txt:89` |
| Endet das Hilfsprogramm vorzeitig, ist laut PLSmon-Meldung das Freigeben des Scannermotors nicht garantiert. | `O/backend_events.outline.txt:79` |

**Protokoll (nach der Prüfung ergänzt)**

Quelle ist der Bytecode des GPL-lizenzierten Python-Teils von PLSmon 0.1.44. Das Hilfsprogramm wurde dafür nicht gestartet.

| Befund | Fundstelle in PLSmon |
| :--- | :--- |
| Eine Anfrage ist eine JSON-Zeile in UTF-8 mit `protocol` (`zfctrl-acquisition/1`), `id`, `command` und `params`. | `backend.send_command` |
| Der erste Befehl ist `hello` mit `client` und `protocol` (`jsonl-v1`). Danach folgt `connect` mit `ip`, `port` und `polling`. | `connection._on_backend_started`, `_send_connect` |
| `get_last_scan` und `get_scan_name` sind PLSmon-interne Namen. Gesendet wird `command` mit `command_text` = `scanresult` oder `usersettings`. | `backend.send_command` |
| Vor dem Scan sendet PLSmon `load_profile` mit `profile` und `ini_file`. Die Daten für `start_scan` enthalten `profile`, `arguments` und `sdk_openmp`. | `recording._begin_scan` |
| Scanende bei 3D: Der Scanner war aktiv, danach melden drei neue Statusstände `scanner_program_active` = false. Dann folgt `stop_all` mit `finalize_recording`. | `panorama.observe_status`, `recording.stop` |
| Der Scanbereich ist begrenzbar: horizontal 0–181°, vertikal 0–360°. | `scan_options.ScanOptions.arguments` |
| PLSmon beendet das Hilfsprogramm, indem es dessen Eingabe schließt. | `backend.shutdown` |

**Heutige Ablaufsteuerung**

| Fakt | Beleg |
| :--- | :--- |
| Ein Pausenzustand fehlt. Jede Fehlersperre schreibt `ABORTED` und löscht Lauf, Schrittliste und Schrittnummer. | `S/controller.py:355-373`, `409-415` |
| Nur bei zu großer Drift bleibt der Lauf erhalten und wartet auf eine Wiederholung von Hand. | `S/controller.py:658-659`, `1111-1127` |
| Fahrt und Referenzfahrt haben dasselbe Zeitlimit von 60 s. Die Fahrgeschwindigkeit ist 10 mm/s. | `LK5_Control/config.json:4,63`; `S/controller.py:565,573` |
| Die Referenzfahrt läuft mit 200 Hz × 0,00549863 mm, also rund 1,1 mm/s. | `S/server.py:566`; `LK5_Control/config.json:30` |
| Zwischen Zustandswechsel und Fahrbefehl wird nicht erneut geprüft, ob inzwischen ein STOP kam. | `S/controller.py:669-697`, `747-751` |
| Bei einem Lesefehler des Schlittens wird kein STOP gesendet. | `S/controller.py:499-504` |
| Die Ablaufschleife fängt keine Ausnahmen ab. Ein Schreibfehler in der CSV beendet sie und damit auch die Zeitüberwachung. | `S/controller.py:541-545`, `679-680` |
| NOT-HALT und Abbruch wirken nur auf den Schlitten. | `S/controller.py:795-826`, `1131-1165` |
| `READY_FOR_TLS` hat kein Zeitlimit. | `S/controller.py:564-605` |
| Die Oberfläche sendet `checklist_confirmed: true` immer mit. Ein Kontrollkästchen gibt es nicht. | `S/ui/app.js:1084` |

**Vorgaben und Projektstand**

| Fakt | Beleg |
| :--- | :--- |
| Das freigegebene Design schließt Scannersteuerung aus (NG4) und verlangt einen Ablauf mit Person (G3). | `Design:28,38` |
| Nach Strahlverlust verlangt das Design eine neue Referenzfahrt und Nullung. | `Design:67` |
| Der Hardware-Not-Aus muss bei allen Fahrten in Griffweite sein. | `README.md:22` |
| Die Prüfungen von Not-Aus und Endschaltern sind in der Checkliste noch offen. Scannermodell, Mindestabstand und Scanner-Offset sind leer. | `docs/phase0_inventory_checklist.md:69-73,101-107` |
| Der Rückfallrechner läuft mit 32-Bit-Windows 7 und kann das 64-Bit-Hilfsprogramm nicht ausführen. | `docs/phase0_inventory_checklist.md:96-97` |

### Annahmen

* Das Hilfsprogramm verhält sich so, wie die ausgelesenen Konstanten vermuten lassen. Bisher wurde es nie von uns gestartet.
* `start_scan` allein liefert vermutlich noch keine geprüfte Datei. Ob für 3D-Scans zusätzlich `enable_recording` nötig ist, ist offen.
* Die eingestellte Schrittweite und Geschwindigkeit des Motors stimmen mit der Hardware überein.
* Der 5016 ist der Scanner der Messkampagne.

### Schwerwiegende Einwände

1. **Die Erlaubnis fehlt, und das Protokoll ist nur aus dem Code abgeleitet.** Pflichtfelder von `load_profile`, echte Antworten des 5016 und das Verhalten bei Verbindungsabbruch sind unbekannt. Ein Mock prüft bis dahin nur unseren Kenntnisstand.
2. **„Pausieren“ gibt es nicht und ist nicht bei jedem Fehler möglich.** Nach einem Strahlverlust ist der Interferometer-Nullpunkt ungültig. Weitermessen im selben Lauf wäre falsch.
3. **Die heutigen Zeitlimits können Reihen abbrechen.** Rechnerisch schafft eine Fahrt in 60 s rund 600 mm, die Standardschritte von 500 mm passen also knapp. Die Referenzfahrt schafft nur rund 66 mm. Jede Reihe beginnt mit einer Referenzfahrt und scheitert daher, wenn der Schlitten weiter entfernt steht. Der Mock fährt ohne Verzögerung, deshalb fällt das in Tests nicht auf.
4. **STOP ist für unbeaufsichtigten Ablauf nicht ausreichend.** Ein Fahrbefehl kann nach einem STOP noch hinausgehen. Den Scanner erreicht kein STOP-Knopf.
5. **Die Kabelbestätigung hat noch keine Grundlage.** Würde sie das vorhandene Feld nutzen, wäre eine Prüfung protokolliert, die niemand gemacht hat.

### Widersprüche, Lösungsmuster und Nebenwirkungen

| Widerspruch | Vorgeschlagenes Muster | Nebenwirkung |
| :--- | :--- | :--- |
| Bei Fehlern sofort anhalten, aber die Messreihe behalten | **Fehler nach ihrer Folge trennen.** Scanner- und Kopierfehler: neue Pause, der Lauf bleibt erhalten, der Schlitten steht. Fehler an Strahl, Interferometer, Schlitten oder Endschalter sowie NOT-HALT: Abbruch wie heute. | Ein zusätzlicher Zustand. Fortsetzen nur, wenn der Scanner nachweislich ruht. |
| Automatik gewünscht, aber abhängig von fremder EXE | **Austauschbare Schnittstelle** neben den drei vorhandenen in `S/hal.py`. Betriebsarten `manual`, `mock` und `plsmon`, Standard ist `manual`. | Zwei Abläufe müssen getestet werden. |
| Schnell weiterfahren, aber Scanende und Datei sicher zuordnen | **„Fertig“ in Stufen teilen:** Scan beendet, Interferometer nachgemessen, Datei kopiert, Datei geprüft. Erst danach fahren. | Kopierzeit verlängert jede Position. |
| Nur eine Bestätigung, aber Kabelsicherheit für die ganze Reihe | **Bestätigung an feste Werte binden:** Positionen, Scanbereich, Wiederholungen und Scanner. | Geänderte Werte verlangen eine neue Bestätigung. Ein hängendes Kabel erkennt die Software trotzdem nicht. |
| Einheitliche Komplementärfarben, aber eindeutige Warnfarben | **Ausnahme für Hauptknöpfe:** `#007D9B` in beiden Modi. Warme Flächen nicht hinter Statusanzeigen. | Der helle Modus ist nicht vollständig komplementär. |

Für weitere Z+F-Modelle ist kein Plugin-System nötig. Eine Schnittstelle und eine Liste freigegebener Modelle reichen.

### Vorschlag: Wann ein Scan als beendet gilt

Diese Regel ist ein Entwurf und muss am Gerät bestätigt werden. Alle Punkte müssen erfüllt sein:

1. Das Endereignis gehört zu unserer Aufnahmesitzung.
2. Der Scanner war nach dem Start aktiv, meldet danach in drei neuen Statusständen Ruhe, und `stop_all` bestätigt den Stillstand.
3. Der letzte Scan ist ein anderer als vor dem Start und passt zum vergebenen Namen.
4. Es gibt keinen Hinweis auf einen Teilscan, und die Prüfung war erfolgreich.

Andernfalls lautet der Status „Scannerzustand unbekannt“ und die Reihe pausiert. Uhrzeit oder nächster Dateizähler dürfen nicht zur Zuordnung dienen. PLSmon schließt den Dateizähler ebenfalls aus (`O/recording.outline.txt:17`).

### Vorschlag: STOP und Prozessführung

* Der Schlitten-STOP geht immer zuerst hinaus und wartet nie auf den Scanner. Der Scan-Stopp folgt getrennt.
* Der Scanner bekommt eine eigene Sperre und eigene Lesethreads für Ausgabe und Fehlerausgabe.
* Beendet sich das Hilfsprogramm, ist der Scannerzustand „unbekannt“, nicht „gestoppt“. Automatische Fahrten bleiben dann gesperrt.
* Beim Ändern von Einstellungen baut LK5Control den Controller neu auf (`S/server.py:442-447`). Dabei darf kein zweites Hilfsprogramm entstehen.
* Die Oberfläche unterscheidet „NOT-HALT“, „Messreihe beenden“, „Scan stoppen“ und „Motor stoppen“. Heute heißen zwei Knöpfe nur „STOP“ (`S/ui/index.html:51,144`).

### Sekundäre Abwägungen

* **Positionen:** Das Eingabefeld meint die Schlittenposition. Der Abstand zum Scanner ist derzeit Position plus 2000 mm (`S/controller.py:1012`). Eine Vorschau sollte beide Werte zeigen.
* **Wiederholungen:** Die geplante Auswertung nimmt je `step_idx` nur die letzte gültige Zeile (`Design:432`). Mehrere Scans unter derselben Nummer gingen dort verloren. Einfachste Lösung: Jede Wiederholung wird ein eigener Schritt. Das kostet jeweils eine zusätzliche Beruhigung.
* **Speicherung:** `sequence.csv` sollte unverändert bleiben. Eine zusätzliche `scans.csv` im Laufordner kann Scanname, Sitzung, Dateien, Größe, Prüfsumme und Status aufnehmen. Alternativ werden Spalten angehängt. Dann müssen alte Läufe lesbar bleiben.
* **Scandateien und Git:** `.gitignore` schließt weder Scandateien noch Z+F-Dateien aus. Vor dem ersten Kopieren ist das zu ergänzen, weil Änderungen regelmäßig auf GitHub geschoben werden.
* **Klimadaten:** Das ausgelieferte Programm nutzt feste Klimawerte (`LK5_Control/config.json:61`). Bei langen automatischen Reihen bleiben echte Änderungen dann unbemerkt.

### Farbschemata

`#912018` ist im Code nur die dunklere Gefahrenfarbe des hellen Modus. Die normale Gefahrenfarbe ist `#d92d20`, im dunklen Modus `#ef4444` (`S/ui/styles.css:14-15,33-34`). Die Entscheidung für `#007D9B` bleibt trotzdem sinnvoll, weil `#9B1E00` ebenfalls rot ist.

Berechnete Kontraste nach WCAG. Normaler Text braucht 4,5:1, große Schrift und wichtige Grafikelemente brauchen 3:1.

| Farbpaar | Kontrast | Folgerung |
| :--- | ---: | :--- |
| Weiß auf `#007D9B` | 4,77 | geeignet, knapp |
| `#57B4D1` auf `#001A23` | 7,55 | geeignet |
| `#C9EFFF` auf `#00455E` | 8,58 | geeignet |
| `#007D9B` auf `#001A23` | 3,76 | nicht für normalen Text |
| `#D17457` auf Weiß | 3,31 | nur Rahmen und Akzente |
| `#D17457` auf `#FFD9C9` | 2,52 | nur Dekoration |
| `#d92d20` auf `#FFD9C9` | 3,69 | Statustext dort vermeiden |
| `#ef4444` auf `#00455E` | 2,77 | Statustext dort vermeiden |

Karten, Tabellen und Statusbereiche sollten im hellen Modus weiß oder fast weiß bleiben. Ein Tausch der Variablen reicht nicht: Auch die Grafiken in `S/ui/app.js` (ab Zeile 740) sowie Kopfzeile und Statusfelder in `S/ui/styles.css` enthalten feste Farben.

### Ideal Final Result

Die bedienende Person gibt Positionen ein und bestätigt einmal. Der vorhandene Ablauf bleibt gleich, nur meldet der Scanner das Scanende statt einer Person. Jede gültige Messzeile verweist auf genau einen geprüften Scan. Fehlt das Hilfsprogramm oder fällt es aus, lässt sich mit der manuellen Bestätigung weitermessen.

## Goals vs. Non-Goals

### In-Scope Goals

* **Sechs Scannerfunktionen** für den Z+F IMAGER 5016 über das lokal installierte Hilfsprogramm.
* **Automatische Messreihe** ohne Eingabe pro Position, mit einer echten und gespeicherten Kabelbestätigung.
* **Pause ohne automatische Wiederholung** bei Scanner-, Kopier- und Verbindungsfehlern sowie Zeitüberschreitungen des Scanners. Für andere Fehler siehe offene Frage 3.
* **Eindeutige Verknüpfung** von Scanname, Interferometer-Werten und geprüfter Datei. Vorhandene Dateien werden nie überschrieben.
* **Einstellbarer Scanbereich und einstellbare Wiederholungen.** Die verwendeten Werte werden je Lauf gespeichert.
* **Eigener Mock** als getrennter Prozess. Er bildet auch Abstürze, fehlende oder doppelte Meldungen und Teilscans nach.
* **Manueller Ablauf** mit `confirm_scan` bleibt dauerhaft nutzbar.
* **Neue Farbschemata** für hell und dunkel mit unterscheidbaren Statusfarben, als getrenntes Arbeitspaket.

### Out-of-Scope Non-Goals

* Direkte Kommunikation mit dem Scanner ohne das Hilfsprogramm.
* Live-Ansicht, GNSS, Stationsverwaltung, P40 und Auswertung aus PLSmon.
* Freigabe anderer Z+F-Modelle in dieser Version. Sie gelten später zunächst als ungetestet.
* Weitergabe von EXE oder Z+F-DLLs über unser Repository oder Programmpaket.
* Automatische Wiederholung oder automatisches Fortsetzen nach einem Neustart.
* Löschen oder Ändern von Dateien auf dem Scanner.
* Punktwolken zuschneiden oder auswerten. Dieser Teil von NG4 bleibt bestehen.
* Scannersteuerung auf dem Windows-7-Rückfallrechner.
* Vorschlag: kein Betrieb ohne anwesende Person (siehe offene Frage 4).

## Alternatives Weighed

| Alternative | Bewertung | Technischer Grund |
| :--- | :--- | :--- |
| **Hilfsprogramm als Kindprozess starten** | bevorzugt, unter Vorbehalt | Trennt 32-Bit-LK5Control vom 64-Bit-Hilfsprogramm. Braucht Erlaubnis und Protokollnachweis. Das Design hatte einen Unterprozess für die Interferometer-DLL wegen Mehraufwand abgelehnt (`Design:227-231`). Hier ist er wegen der verschiedenen Architekturen begründet. |
| **EXE ersetzen und direkt mit dem Scanner sprechen** | vorerst verworfen | Braucht das Z+F-SDK, eine Schnittstellenbeschreibung oder Netzwerkmitschnitte. Aufwand und Risiko sind bis Januar zu groß. |
| **PLSmon vollständig integrieren** | vom Autor verworfen | Nur wenige Steuerfunktionen werden gebraucht. Der Rest erhöht Umfang und Abhängigkeiten. |
| **Scan in PLSmon starten, LK5Control überwacht den Zielordner** | Rückfalloption | Kein eigener EXE-Start nötig. Setzt voraus, dass die Datei lokal erscheint und ihre Vollständigkeit erkennbar ist. Der Start bleibt manuell. |
| **Heutigen manuellen Ablauf behalten** | Rückfallweg | Funktioniert ohne fremde Software. Braucht eine Eingabe je Scan. |
| **Vorhandene Fehlersperre als Pause nutzen** | verworfen | Sie löscht Lauf und Schrittliste. Nach Strahlverlust fehlt zudem ein gültiger Nullpunkt. |
| **Vollständig komplementäre helle Palette** | zurückgestellt | `#9B1E00` für Hauptknöpfe ist kaum von den roten Gefahrenfarben zu unterscheiden. |

Für die Pause wurde ein eigener Zustand `PAUSED` gewählt. Ein Fehlerkennzeichen in `READY_FOR_TLS` wäre kleiner, aber für Bedienung und Tests weniger eindeutig.

## Key Decisions & Staging for Next Steps

### Bereits entschieden

* Die sechs Funktionen bleiben im Umfang. Das erste Modell ist der 5016.
* PLSmon darf auf dem Messrechner als Voraussetzung installiert sein.
* Proprietäre Dateien kommen nicht ins Repository.
* Es gibt keine automatische Wiederholung.
* Nur Scanner- und Kopierfehler pausieren die Reihe. Strahlverlust, Interferometer-, Schlitten- und Endschalterfehler sowie NOT-HALT beenden sie.
* Während einer automatischen Reihe bleibt eine Person im Raum.
* Die Oberfläche übernimmt Aufbau und Standardfarben des PLSmon-Messmodus (Akzent `#0069B4`). Das ersetzt die Farbschemata weiter oben.

### Empfohlen, noch zu bestätigen

* Ein eigenes Scanner-Design schreiben. Das bestehende Design nur dort ändern, wo es widerspricht: G3, NG4, CUJ 2 und 3, Zustandsautomat und ein Verweis.
* Farbschemata getrennt umsetzen und ausliefern.
* Erst nach geprüfter Dateikopie zur nächsten Position fahren.
* Die Lücken bei STOP, Zeitlimits und Ablaufschleife vor der Scannerarbeit schließen. Sie betreffen auch den heutigen Betrieb.

### Umsetzungsstand 2026-12-07

* Im Quellcode umgesetzt und mit dem Mock getestet: Sperre für Fahrbefehle nach STOP, Zeitlimits aus Weg und Geschwindigkeit, keine Nullung mit veraltetem Referenzstatus, neue Farbschemata. Am echten Schlitten noch nicht geprüft. Die Zeilenangaben oben beziehen sich auf den Stand davor (Commit `a4c1a40`).
* Ebenfalls umgesetzt: Fehler der Ablaufschleife und Lesefehler des Schlittens lösen STOP und Fehlersperre aus.
* Scannerschnittstelle mit **simuliertem** Scanner (`scanner_mode: mock`): eigener Zustand `PAUSED`, Fortsetzen nur mit neuer Kabelbestätigung, Weiterfahrt erst nach geprüfter Dateikopie, `scans.csv` und Ordner `scans/` je Lauf. Voreinstellung bleibt `manual`.
* Noch offen: Anbindung des echten Scanners (wartet auf Erlaubnis und Protokollbeschreibung), Prüfung von Not-Aus und Endschaltern.

### Offene Fragen

1. **Erlaubnis:** Dürfen wir die EXE aus LK5Control starten? Nötig sind Antworten des PLSmon-Entwicklers und, wegen der Lizenz, eine Klärung mit Z+F.
2. **Protokoll:** Bekommen wir die beiden Beschreibungsdateien und einen Beispielmitschnitt?
3. **Pause:** entschieden, siehe oben.
4. **„Unbeaufsichtigt“:** entschieden, siehe oben.
5. **Kabelbestätigung:** umgesetzt. Sie ist vor jeder automatischen Reihe und vor jedem Fortsetzen nötig.
6. **Scan:** Welcher Bereich und wie viele Wiederholungen? Wie lange dauern ein Scan und das Kopieren?
7. **Termine:** Wann sind 5016 und Labor verfügbar?
8. **Nullpunkt:** Die zehn Werte vom 7. Dezember stammen aus zehn Referenzfahrten. Sie streuen mit 0,21 mm Standardabweichung (Spannweite 0,57 mm), also etwa 0,41 mm bei k = 2. Das Ziel für Absolutstrecken ist 0,25 mm. Was ist die Ursache, und wie wird der Nullpunkt künftig an das Lasertracker-Netz angeschlossen?

### Stufen

Die Termine sind Vorschläge und hängen vom Laborzugang ab. Das Design plant die Messkampagne für die Wochen 5 und 6 (`Design:84`). Ab dem 1. Dezember gezählt beginnt sie um den 29. Dezember. Sie darf nicht auf die Automatik warten.

| Stufe | Inhalt | Weiter, wenn | Sonst |
| :--- | :--- | :--- | :--- |
| **0, sofort** | Fahrbefehle nach STOP verhindern, Zeitlimits aus Weg und Geschwindigkeit berechnen, Fehler der Ablaufschleife abfangen. Not-Aus und Endschalter prüfen. | Eine manuelle Messreihe läuft vollständig durch. | Keine Automatik. |
| **1, bis 11. Dez.** | Erlaubnis und Protokollbeschreibung anfragen. Danach das Hilfsprogramm ohne Scanner starten und nur Begrüßung und Fehlerantworten protokollieren. | Schriftliche Erlaubnis liegt vor, Antworten sind verstanden. | Kein EXE-Start. Manueller Ablauf oder Ordnerüberwachung. |
| **2, bis 18. Dez.** | Mit stehendem Schlitten: verbinden und Status lesen, dann ein beaufsichtigter kurzer Scan mit Dateikopie. Vorher klären, ob Verbinden oder Trennen den Scannermotor beeinflusst. | Scanende und Datei sind eindeutig zugeordnet. | EXE-Arbeit stoppen. |
| **3, bis 8. Jan.** | Mock aus echten Mitschnitten, Adapter, Pause und Speicherung. Scan-Stopp und Verbindungsabbruch am Gerät testen. | Beaufsichtigte Reihe mit drei Positionen gelingt, Fehlerfälle halten richtig an. | Kampagne manuell durchführen. |
| **4, bis 15. Jan.** | Automatische Reihe freigeben, danach nur noch Fehler beheben. | – | – |
| **Getrennt** | Farbschemata mit Kontrastprüfung. Braucht keine Laborhardware. | Statusfarben sind in beiden Modi klar lesbar. | Bisherige Farben behalten. |

### Abnahmekriterien für das spätere Design

| Funktion | Vorgeschlagenes Kriterium |
| :--- | :--- |
| Verbinden und trennen | Zehn Durchgänge ohne übrig gebliebenen Prozess. Eine falsche IP meldet innerhalb des Zeitlimits einen klaren Fehler. |
| Status | Veraltete Werte sind als veraltet markiert. |
| Einstellungen | Zurückgelesene Werte stimmen. Ungültige Werte werden vor der Fahrt abgelehnt. |
| Start und Stopp | Ein Start erzeugt genau einen Scan. Ein Stopp gilt erst nach Bestätigung durch den Scannerstatus. |
| Scanende und Zuordnung | Zehn von zehn Scans sind richtig verknüpft. Ein abgebrochener Scan gilt nie als gültig. |
| Dateikopie | Größe stimmt, Prüfsumme ist gespeichert, Datei lässt sich in der Auswertesoftware öffnen. |

Ein erfolgreicher Mock-Test zeigt nicht, dass der echte Scanner funktioniert. Dafür ist immer ein Test am Gerät nötig.
