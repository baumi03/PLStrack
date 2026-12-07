# Vereinheitlichte Interferometer- & Motorsteuerung + TLS-Nahbereichsprüfstrecke

*   **Author:** Pascal Baumann
*   **Status:** Approved
*   **Date:** 2026-12-01

--------------------------------------------------------------------------------

## Overview

Dieses Design-Dokument beschreibt die Software-Architektur und den messtechnischen Projektablauf zur Wiederinbetriebnahme einer $8\,\text{m}$ langen Linear-Prüfstrecke im Labor für Messtechnik (4er-Team, 8 Kalenderwochen bis Ende Januar bzw. ca. 5–6 Netto-Arbeitswochen unter Berücksichtigung des Jahreswechsels). Die bestehende Anlage kombiniert ein inkrementelles HeNe-Laserinterferometer (**HP/Agilent/Keysight 5519A**-Laserkopf samt USB-Messmodul und Umgebungssensorik für Lufttemperatur, -druck und -feuchte) mit einem motorisierten Schiebemesstisch (`DeMag LKS V2`). Beide Geräte werden bisher über getrennte Altanwendungen auf einem Windows-7-Rechner gesteuert. Ziel ist eine einheitliche, sichere und halbautomatisierbare Steuerungsanwendung sowie eine per Lasertracker-Netz charakterisierte Nahbereichsprüfstrecke für einen separat betriebenen terrestrischen Laserscanner (TLS).

## The Problem

Der aktuelle Laboraufbau verhindert effiziente, reproduzierbare und metrologisch abgesicherte Nahbereichsprüfungen von Laserscannern aus vier Gründen:

1. **Getrennte, veraltete Bedienabläufe ohne Messsynchronisation:** Motorpositionierung (`DeMag LKS V2`) und Interferometer-Auslesung (legacy Agilent/Keysight-Software) laufen in zwei getrennten Programmen auf einem Windows-7-PC. Es fehlt eine gemeinsame Ablaufsteuerung sowie eine automatische Verknüpfung von Sollposition, gemessener Interferometer-Strecke $\Delta d_{\text{IFM}}$, Umgebungsdaten ($T, p, RH$) und TLS-Scan-ID.
2. **Unklare Windows-10/11-Lauffähigkeit & Legacy-Risiko:** Ein erster Anschlusstest über den gemeinsamen USB-A-Anschluss an einem Windows-11-Laptop scheiterte an fehlender Geräteerkennung (wahrscheinlich fehlende 64-Bit-Keysight-Treiber, Windows-Treibersignatur-/Speicherintegritätsprüfung HVCI – *Hypervisor-Protected Code Integrity* – oder ein veralteter USB-Seriell-Adapter). Gleichzeitig ist das bestehende Windows-7-System das produktive Rückfallsystem, falls ein Legacy-Treiber unter Windows 11 dauerhaft blockiert bleibt.
3. **Betriebs- und Bedienrisiken im $10\,\text{m}$-Messraum:** Das $8\,\text{m}$-Verfahrsystem birgt bei ungeprüften eigenen Steuerbefehlen Kollisionsrisiken mit dem 5519A-Laserkopf und dem gegenüberliegenden TLS-Pfeiler. Zudem muss der Hardware-Host aufgrund der maximalen passiven USB-Kabellänge ($\le 5\,\text{m}$) in Nähe des Interferometers stehen, während der TLS auf der gegenüberliegenden Seite bedient wird – häufiges Hin- und Herlaufen durch den Raum gefährdet den Laserstrahl und macht den inkrementellen Nullpunkt des 5519A ungültig.
4. **Fehlende metrologische Rückführung der Prüfstrecke:** Das Interferometer liefert Relativverschiebungen mit einer Auflösung im Sub-Mikrometerbereich ($< 1\,\mu\text{m}$), kennt aber weder die Absolutdistanz zum TLS-Instrumentenursprung (Stehachsenschnittpunkt) noch Führungsfehler der $8\,\text{m}$-Schiene (Geradheit, Nicken, Gieren $\rightarrow$ Abbe-Fehler), die Wiederholgenauigkeit der Motor-Nullstellung oder die Ebenheit der vier Holz-Zieltafeln (weiß, grau, grün, schwarz). Zudem verursacht eine fehlende oder doppelte Brechungsindex-Kompensation bei Normluftbedingungen ($20\,^\circ\text{C}$, $1013{,}25\,\text{hPa}$, $50\,\%\,\text{RH}$; $n_{\text{air}} - 1 \approx 272\,\text{ppm}$) einen systematischen Fehler von ca. $2{,}17\,\text{mm}$ über $8\,\text{m}$.

**Vorgeschlagener Lösungsansatz:** Eine entkoppelte Architektur aus **minimaler Hardware-Bridge** plus **lokaler Web-UI über HTTP** (und getrenntem Offline-Auswertepaket) deckt nach einer zerstörungsfreien Phase-0-Bestandsaufnahme sowohl Windows 11 (Pfad A) als auch Windows 7 als Hardware-Host (Pfad B) ohne doppelte Codebasis ab und erlaubt die Bedienung per Browser über das Labor-LAN vom TLS-Pfeiler aus. Für die 3D-Netzausgleichung und Punktwolken-Vorverarbeitung werden bestehende Werkzeuge (**JAG3D** – *Java Applied Geodesy 3D* – inkl. vorhandenem Konverter und **CloudCompare**) wiederverwendet.

## Goals

*   **G1 – Einheitliche Linear- & Motorsteuerung:** Eine Steuerungsanwendung (Bridge + Web-UI) vereint alle für den Prüfstreckenbetrieb erforderlichen Kernfunktionen: 5519A-Nullung, Live-Anzeige, Umgebungskompensation, Strahlverlust-Erkennung sowie Motor-Referenzfahrt, manuelles Verfahren (`Jog`/`Move`), automatisierte Zielpositionierung, Software-Verfahrbereichsgrenzen ($0{,}0\text{–}7{,}8\,\text{m}$) und sofortigen Software-STOP.
*   **G2 – Zwei-Pfad-Betriebsfähigkeit (Win11 & Win7):** Nach dem Phase-0-USB-Check läuft dieselbe Codebasis entweder mit dem Windows-11-Laptop als Hardware-Host (Pfad A) oder mit dem Windows-7-Labor-PC als Bridge und Bedienung per Browser über Labor-LAN vom TLS-Pfeiler (Pfad B).
*   **G3 – Halbautomatisierte Messabläufe mit Integritätsnachweis:** Eine Human-in-the-Loop-Ablaufsteuerung fährt definierte Sollpositionen offen an, prüft Stillstand vor dem TLS-Scan ($\sigma < 0{,}005\,\text{mm}$), protokolliert Interferometer-Werte sowie Roh-Umgebungsdaten ($T, p, RH, n_{\text{air}}$) vor und nach jedem Scan (inkl. Zeitstempel, Driftprüfung $\le 0{,}02\,\text{mm}$ und Scan-ID) und schreibt nicht überschreibbare Lauf-Ordner (`sequence.csv` und `metadata.json`).
*   **G4 – Verifizierte Mess- und Betriebssicherheit:** Die eigene Interferometer-Auslesung stimmt bei reproduzierbaren Relativfahrwegen über den nutzbaren Verfahrbereich ($0\text{–}7{,}8\,\text{m}$; $0{,}2\,\text{m}$ Reserve für Schlittenlänge und Endschalter) auf $< 1\,\mu\text{m}$ mit der originalen Keysight-Anzeige überein; jeder Strahlverlust aktiviert eine selbsthaltende Fehlersperre (`FAULT_LATCHED` / `BEAM_LOST`) bis zur Fehlerquittierung und Neunullung; physischer Hardware-Not-Aus und Hardware-Endschalter sind vor dem ersten Software-Fahrbefehl verifiziert.
*   **G5 – Metrologisch charakterisierte Prüfstrecke:** Das Lasertracker-Netz (Magnetnester, ausgeglichen in JAG3D) liefert die 3D-Charakterisierung von Schienenachse $\vec{v}_{\text{rail}}$, Interferometer-Strahlachse $\vec{v}_{\text{IFM}}$, Führungsfehlern (Geradheit sowie Nicken und Gieren an Stützstellen für das 2D-Abbe-Budget), Nullpunkt-Wiederholbarkeit ($N_{\text{rep}} = 10$), Umkehrspiel, Anschlag-Wiederholbarkeit ($N_{\text{rep}} = 5$), mittlerer Tafelebene inkl. Ebenheits-RMS $u_{\text{flat}, k}$ und 6-DOF-TLS-Registrierung inkl. Ausgleichungsdiagnostik (Freiheitsgrade $f = n_{\text{obs}} - u$, empirische Standardabweichung $s_0$, $v^T P v$, Kovarianzmatrix $\Sigma_{\hat{x}\hat{x}}$). Ziel-Unsicherheiten ($k = 2$): $U_{\text{rel}} \le 0{,}05\,\text{mm}$ für Relativverschiebungen und vorläufiges Budget-Ziel $U_{\text{abs}} \le 0{,}25\,\text{mm}$ für 3D-Absolutstrecken (Verifikation aus den realen Phase-2-Daten).
*   **G6 – Durchführung & Auswertung der Nahbereichs-TLS-Kampagne:** Innerhalb der 8 Kalenderwochen (ca. 5–6 Netto-Arbeitswochen) liegen ausgewertete Messreihen zur Streckenlinearität, zu farb-/reflexionsabhängigen Streckenabweichungen und zu Intensitätswerten für alle vier Zieltafeln (weiß, grau, grün, schwarz) inkl. Unsicherheitsbudget nach **GUM** (*Guide to the Expression of Uncertainty in Measurement*) vor.

## Non-Goals

*   **NG1 – Keine Mixed-Pixel-Untersuchungen:** Bau eines Zwei-Ebenen-Stufentargets und Mixed-Pixel-Messreihen sind ausdrücklich ausgeschlossen.
*   **NG2 – Kein Vollnachbau der Keysight-Software:** Spezialmodi wie Winkel-, Geradheits-, Ebenheits-, Rechtwinkligkeits- oder FFT-Dynamikmessungen werden nicht implementiert.
*   **NG3 – Keine eigenen Kernel-Treiber oder Deaktivierung von OS-Sicherheitsfunktionen:** Es werden weder eigene Windows-Treiber entwickelt noch Sicherheitsrichtlinien (HVCI) auf verwalteten Laptops dauerhaft abgeschaltet.
*   **NG4 – Keine TLS-Steuerung oder Punktwolken-Vorverarbeitung in der Steuerungsanwendung:** Der Laserscanner wird separat bedient; das Freistellen der Zieltafel-Ausschnitte erfolgt in bestehender Punktwolken-Software (CloudCompare).
*   **NG5 – Kein Closed-Loop-Servo zwischen Interferometer und Motor:** Die Positionierung erfolgt offen (Open-Loop-Anfahrt + Interferometer-Istwert-Messung im Stillstand), um Schwingen und Weglaufen bei Strahlverlust auszuschließen.
*   **NG6 – Keine vollständige Feldprüfung nach ISO 17123-9:** Eine Winkel-/Zwei-Lagen-Kalibrierung gemäß **ISO 17123-9** (*Optics and optical instruments — Field procedures for testing geodetic and surveying instruments — Part 9: Terrestrial laser scanners*) erfolgt nicht; die Prüfung beschränkt sich auf die lineare Nahbereichsprüfstrecke.

## Open Questions

*   **OQ1 – Tatsächliche USB-Hardware, Win7-Voraussetzungen & Treiber (Phase-0-Check):** Welche exakten USB-Geräte (Hardware-IDs, Hub-Topologie, Keysight-E1735A-Interface vs. anderer Adapter, Motor-USB-Seriell-Chipsatz wie FTDI vs. Prolific PL2303HXA) sind am Windows-7-PC angeschlossen, erkennt Windows 11 sie nach Installation der aktuellen 64-Bit-Keysight-Software, und verfügt der Windows-7-PC über SP1 sowie Universal C Runtime (KB2999226) für eine Offline-Python-3.8-Installation?
*   **OQ2 – Interferometer-Bibliothek & Sensor-Auslesung:** Ist die vorhandene Keysight-DLL 32-Bit oder 64-Bit, welche konkreten C-Symbole exportiert sie, liefert sie rohe Interferenz-Zähler, Vakuumstrecke oder bereits luftkompensierte Distanzen, und über welche Schnittstelle (integriert in der DLL oder separater USB-/COM-Sensor) werden $T, p, RH$ ausgelesen?
*   **OQ3 – `DeMag LKS V2`-Protokoll & Endschalter-Autonomie:** Welches serielle Protokoll nutzt `DeMag LKS V2`, und greifen die Hardware-Endschalter autonom im Motor-Controller (unabhängig vom PC)?
*   **OQ4 – Minimale TLS-Messdistanz $d_{\min}$:** Welche minimale Messdistanz $d_{\min}$ (z. B. $1{,}5\text{–}2{,}0\,\text{m}$) spezifiziert der eingesetzte Laserscanner ohne Nahfeld-Verzerrungen? (Bestimmt den minimal zulässigen Startabstand zwischen TLS-Instrumentenursprung und erster Messposition in der Schrittliste.)

## Critical User Journeys (CUJs)

### CUJ 1: Zerstörungsfreie Bestandsaufnahme & OS-Pfad-Wahl (Phase 0)

*   **Given:** Der bestehende Windows-7-Labor-PC steuert den HP 5519A und `DeMag LKS V2` funktionsfähig über einen gemeinsamen USB-A-Anschluss; ein Windows-11-Laptop liegt bereit.
*   **When:** Das Team erstellt zunächst ein vollständiges System-Image (bzw. Wiederherstellungspunkt) und sichert Installationsordner, Konfigurationen und Treiber (read-only), prüft Win7-SP1/UCRT-Status, USB-Hardware-IDs, Hub-Topologie, COM-Parameter, DLL-Architektur sowie Hardware-Not-Aus/Endschalter, zeichnet einen kurzen Live-Mitschnitt (primär User-Space-COM-Sniffer) auf und testet danach die aktuellen 64-Bit-Treiber am Windows-11-Laptop.
*   **Then:** Der Windows-7-PC bleibt unverändert einsatzfähig, die Protokollbasis für die Motoranalyse ist gesichert, und das Team legt anhand der Prüfergebnisse fest, ob Pfad A (Win11 als Hardware-Host) oder Pfad B (Win7 als Bridge + Win11 als Bedien-Client im LAN) aktiviert wird.

### CUJ 2: Halbautomatische TLS-Messreihe ohne Strahlkreuzung

*   **Given:** Der 5519A ist mindestens $15\,\text{min}$ aufgewärmt, die Zieltafel (z. B. grau) sitzt am reproduzierbaren Vorderflächen-Anschlag der Wechselhalterung, der Schlitten des Schiebemesstischs steht in der referenzierten Nullstellung, die Hardware-Bridge läuft auf dem Host am Interferometer (Pfad A oder B), und die Bedienperson bedient die Web-UI (authentifiziert per Session-Token) vom TLS-Pfeiler über Labor-LAN (Pfad B bzw. Zweitgerät in Pfad A) oder seitlich neben dem Tisch außerhalb der Strahlachse (Pfad A mit einem Gerät).
*   **When:** Die Bedienperson startet eine konfigurierte Messreihe (über eine im UI gewählte oder übergebene Schrittliste im gültigen Abstandsbereich $\ge d_{\min}$, z. B. $0{,}0\,\text{m}$ bis $7{,}5\,\text{m}$ in $0{,}5\,\text{m}$-Schritten). Pro Schritt fährt die Software den Schlitten offen an, prüft die Messwert-Stabilität ($\sigma < 0{,}005\,\text{mm}$), speichert Pre-Scan-Interferometer- und Klimadaten, signalisiert Scan-Bereitschaft, wartet nach manuellem TLS-Scan auf Eingabe/Bestätigung der Scan-ID und liest anschließend Post-Scan-Interferometer- und Klimadaten zur Drift- und Strahlprüfung aus.
*   **Then:** Nach Abschluss aller Positionen liegt ein nicht überschreibbarer Lauf-Ordner mit `sequence.csv` und `metadata.json` (Pre-/Post-Scan-$\Delta d_{\text{IFM}}$, Pre-/Post-Scan-Klimadaten $T, p, RH, n_{\text{air}}$, Zeitstempel, Scan-ID, Tafel-ID, Schrittstatus) vor, ohne dass die Bedienperson den Interferometer-Strahl kreuzen musste.

### CUJ 3: Strahlunterbrechung oder Software-/Not-Halt während einer Messreihe

*   **Given:** Eine Messreihe befindet sich im Zustand `HOMING`, `MOVING_TO_STEP`, `SETTLING`, `READY_FOR_TLS` oder `POST_SCAN_VERIFY`.
*   **When:** Entweder sinkt das 5519A-Strahlsignal unter den Grenzwert (z. B. Person oder Kabel im Strahl), oder die Bedienperson betätigt den Software-Stopp-Button (`Esc` außerhalb von Textfeldern) bzw. den physischen Hardware-Not-Aus.
*   **Then:** Die Bridge sendet sofort den prioritären STOP-Befehl an den Motor, setzt eine selbsthaltende In-Memory-Fehlersperre (`FAULT_LATCHED` mit Ursache `BEAM_LOST` oder `ESTOP_TRIGGERED`), sperrt jede weitere Messwert-Aufzeichnung und markiert den abgebrochenen Schritt im Protokoll als `ABORTED`. Nach Fehlerquittierung wechselt das System nach `IDLE` (dort ist manuelles Freifahren möglich); eine neue Messreihe ist erst nach erneuter Referenzfahrt und Interferometer-Nullung zulässig.

### CUJ 4: 3D-Lasertracker-Kalibrierung der Prüfstrecke (Phase 2)

*   **Given:** Das Magnetnest-Netz im Messraum ist eingerichtet, der Schlitten trägt Retroreflektor, ein zentrales Zieltafel-SMR-Nest (*Spherically Mounted Retroreflector*) plus zwei orthogonale Offset-SMRs an ausgewählten Stützstellen für Kippwinkel sowie die Wechselhalterung, und im gemeinsamen Sichtfeld von Lasertracker und TLS sind mindestens drei Referenzkugeln positioniert.
*   **When:** Das Team misst (1) das Magnetnest-Netz inkl. der Referenzkugeln für die 6-DOF-TLS-Registrierung, (2) die Schienenlinie und Geradheit im Vor- und Rücklauf mittels des zentralen SMRs sowie Nicken und Gieren an ausgewählten Stützstellen (inkl. Start-/Endlage des Retroreflektors für $\vec{v}_{\text{IFM}}$), (3) $N_{\text{rep}} = 10$ Wiederholanfahrten der Motor-Nullstellung und $N_{\text{rep}} = 5$ Ein-/Ausspannungen am Vorderflächen-Anschlag sowie (4) die mittlere Tafelebene und Ebenheits-RMS aller vier Holztafeln zeitnah vor Phase 3 und gleicht das 3D-Netz in JAG3D aus.
*   **Then:** Aus der JAG3D-Netzausgleichung (inkl. $f = n_{\text{obs}} - u$, $s_0$, $v^T P v$, $\Sigma_{\hat{x}\hat{x}}$) und der nachgelagerten Geometrieauswertung liegen der 3D-Schienenvektor $\vec{v}_{\text{rail}}$, die Strahlachse $\vec{v}_{\text{IFM}}$, das 2D-Abbe-Fehlerbudget, die mittleren Tafelebenen samt Ebenheits-RMS $u_{\text{flat}, k}$ sowie die 3D-Referenzstrecken vom TLS-Instrumentenursprung zur jeweiligen Zieltafel mit dokumentierter Unsicherheit vor (Abnahmekriterien $k=2$: Zielwert $U_{\text{rel}} \le 0{,}05\,\text{mm}$ und vorläufiges Budget-Ziel $U_{\text{abs}} \le 0{,}25\,\text{mm}$).

## Technical Plan (Architecture)

### 1. Projektphasen & Team-Aufteilung im 8-Wochen-Zeitplan

Die vier Teammitglieder arbeiten parallel in vier Verantwortungsbereichen (**Hardware/Protokollanalyse**, **Bridge/Web-UI**, **Mechanik/Lasertracker**, **TLS-Kampagne/Auswertung**) über fünf Phasen innerhalb von **8 Kalenderwochen (ca. 5–6 Netto-Arbeitswochen wegen Weihnachten/Neujahr)**:

*   **Phase 0 (Woche 1, Tage 1–3) – Bestandsaufnahme, Sicherheitscheck & OS-Entscheidung:** System-Image und Read-only-Sicherung des Win7-PCs, Prüfung von Win7-SP1/UCRT, USB-Hardware-IDs, Hub-Topologie und DLL-Architektur (`OQ1`, `OQ2`), Verifikation von Hardware-Not-Aus/Endschaltern (`OQ3`), erste Live-Mitschnitte sowie USB-Test am Win11-Laptop (verbindliche Wahl zwischen **Pfad A** und **Pfad B**). Gleichzeitig startet sofort in Woche 1 die mechanische Konstruktion und Materialbeschaffung der Wechselhalterung vor der Werkstatt-Feiertagspause.
*   **Phase 1 (Wochen 1–2 $\rightarrow$ Woche-2-Gate) – Protokollanalyse & paralleler Software-/Mechanikaufbau:** Live-Mitschnitt + gezielte Binary-Analyse von `DeMag LKS V2` sowie paralleler Bau von Steuerungs-Bridge (gegen In-Memory-Mock), Auswertepaket (gegen synthetische Testdaten) und der Abbe-minimierten Wechselhalterung. Greift das Woche-2-Gate (Motorprotokoll nicht dekodiert), wird erst dann der manuelle Rückfallmodus nachgezogen.
*   **Phase 2 (Wochen 3–4) – Labor-Integration (HIL) & 3D-Lasertracker-Kalibrierung:** Hardware-in-the-Loop-Abgleich gegen die originale Keysight-Anzeige über reproduzierbare Relativfahrwege ($< 1\,\mu\text{m}$), Sicherheits- und Strahlverlusttests sowie 3D-Lasertracker-Kampagne (Schiene, Stützstellen für Nicken/Gieren, 6-DOF-TLS-Kugeln, mittlere Tafelebenen + Ebenheits-RMS zeitnah zur TLS-Kampagne) inkl. JAG3D-Ausgleichung.
*   **Phase 3 (Wochen 5–6) – TLS-Nahbereichs-Messkampagne:** Strukturierte Scans der vier Holztafeln (weiß, grau, grün, schwarz) über den zulässigen Verfahrbereich ($\ge d_{\min}$) mit separater TLS-Bedienung und laufender Drift-Kontrolle. Bei Zeitverzug greift eine definierte Messmatrix-Reduktion (gröbere Schrittweite im Fernbereich $4\text{–}7{,}5\,\text{m}$ bzw. Priorisierung Weiß/Grau/Schwarz vor Grün).
*   **Phase 4 (Wochen 7–8) – Auswertung, Unsicherheitsbudget & Abschluss:** Punktwolken-Zuschnitt in CloudCompare, Auswertung in `analysis/`, GUM-Unsicherheitsnachweis, Dokumentation und Projektbericht.

### 2. Systemarchitektur, Domänen-Trennung & Zwei-Pfad-Topologie

Das System trennt zwei Software-Domänen, damit Betriebssystem-Grenzen (Windows 7) nicht den Auswerte-Stack einschränken:

1. **Steuerungsanwendung (Hardware-Bridge + statische Web-UI):** Bündelt Hardware-Anbindung, Sicherheitsüberwachung, Zustandsautomat, Datenablage und einen synchronen HTTP-Server mit statischer Browser-Oberfläche ohne Build-Kette. Die Bridge kommt ohne wissenschaftliche Drittbibliotheken aus. Ihre Ziel-Python-Version wird erst nach Phase 0 festgelegt: greift Pfad A (Win11), läuft sie auf aktuellem Python passender Bitness zur Hersteller-DLL; greift Pfad B (Win7), läuft dieselbe Codebasis auf Python 3.8 (32-Bit) auf dem Labor-PC.
2. **Offline-Auswertepaket (`analysis/`):** Läuft unabhängig von der Labor-Hardware auf den Arbeits-Laptops (aktuelles Python) und übernimmt die nachgelagerte 3D-Geometrie- und TLS-Vergleichsrechnung auf Basis der JAG3D- und CloudCompare-Exporte.

```text
+-----------------------------------------------------------------------------------+
| Bedien-Client (Browser am TLS-Pfeiler via LAN / seitlich am Tisch)                |
| - Authentifiziert per Start-Session-Token (Bearer-Header)                         |
| - Live-Anzeige per Status-Polling (4 Hz): Delta d_IFM, Klima, Status              |
| - Pre-Run-Checkliste (15 min Warm-up), Manuelle Fahrt, Ablaufsteuerung            |
| - Permanent sichtbarer roter Stopp-Button (Esc außerhalb Textfeld)                |
+-----------------------------------------+-----------------------------------------+
                                          | HTTP / JSON + Bearer-Token
                                          | Bindung: Labor-LAN-IP (Pfad A & B)
                                          v
+-----------------------------------------------------------------------------------+
| Synchroner HTTP-Server + getrennte Hardware-Locks (in USB-Reichweite <= 5 m)      |
|                                                                                   |
|  +-----------------------+    +------------------------------------------------+  |
|  | Threaded HTTP-Server  |--->| Controller (Sicherheit + Ablaufsteuerung)      |  |
|  | Bearer-Token-Prüfung  |    | - Getrennte Locks (IFM / Stage / State)        |  |
|  +-----------------------+    | - Prioritärer STOP-Durchgriff & Fahr-Watchdog  |  |
|             |                 +------------------------+-----------------------+  |
|             v                                          |                          |
|  +-----------------------+                             v                          |
|  | Nicht überschreibbare |    +------------------------------------------------+  |
|  | Messdaten-Ablage      |    | Hardware-Abstraktionsschicht (HAL)             |  |
|  | (sequence.csv +       |    | - Interferometer-Adapter (DLL / Mock)          |  |
|  |  metadata.json + Log) |    | - Antriebs-Adapter (Seriell / Mock)            |  |
|  +-----------------------+    | - Klima-Adapter (Sensor laut OQ2 / Mock)       |  |
|                               +----------+-------------------------+-----------+  |
+------------------------------------------|-------------------------|--------------+
                                           | USB-A (aktiver Hub / getrennte Ports)
                                           v
                        [HP 5519A + USB-Modul + Klima]   [DeMag LKS V2 Motorsteuerung]
```

**Physische Aufstellung & LAN-Absicherung in Pfad A und Pfad B:**
*   In **beiden** Pfaden steht der Hardware-Host in USB-Reichweite ($\le 5\,\text{m}$) direkt beim Interferometer bzw. der Motorsteuerung, damit keine USB-Langstrecken-Extender nötig sind.
*   Die HTTP-Bridge bindet an das Labor-LAN (oder lokal für Einzelgerät-Betrieb). Um Fehlzugriffe aus dem Subnetz und CSRF über gleichzeitig aktives Campus-WLAN zu verhindern, generiert die Bridge beim Start einen zufälligen **Session-Token** (`Authorization: Bearer`), der für alle schreibenden Endpunkte erforderlich ist. Weil `Bearer`-Header von Browsern bei Cross-Origin-Anfragen nicht automatisch mitgesendet werden und nur eine Person im Einzelbenutzer-Laborbetrieb steuert, entfallen zusätzliche Zustands-Locks oder Host-/Origin-Prüfungen.
*   In **Pfad B** (Windows-7-PC bleibt Hardware-Host) steuert die Bedienperson den Schlitten über den Windows-11-Laptop am TLS-Pfeiler per Browser im LAN. In **Pfad A** (Windows-11-Laptop übernimmt USB-Hardware) steht der Laptop am Interferometer (Bedienung dort seitlich außerhalb des Laserstrahls oder über ein zweites Browser-Gerät im LAN vom TLS-Pfeiler aus). Die Umschaltung zwischen Echtbetrieb und Mock-Test erfolgt per Konfigurationsflag ohne Code-Änderung.

### 3. Komponenten & Sicherheitsdesign

#### 3.1 Hardware-Abstraktionsschicht (HAL)
Drei Schnittstellen entkoppeln die Hardware-Protokolle von Steuerung und UI:
*   **Interferometer-Schnittstelle:** Verbinden, Nullen (gesperrt bei schwachem Strahl oder aktiver Fehlersperre) und Auslesen von Distanz, Signalstärke, Gültigkeitsflag sowie der Information, ob die Hardware bereits luftkompensiert misst.
*   **Umgebungs-Schnittstelle:** Auslesen von Temperatur, Luftdruck, relativer Luftfeuchte und Luftbrechungsindex $n_{\text{air}}$ über das in Phase 0 (`OQ2`) ermittelte Sensor-Interface (oder über den In-Memory-Mock). Ein zusätzlicher manueller Eingabe-Fallback wird nur ergänzt, falls `OQ2` eine fehlende Treiber-Auslesung ergibt.
*   **Antriebs-Schnittstelle:** Verbinden, Referenzfahrt, Zielpositionierung, Tippbetrieb, Statusabfrage (Position, Bewegung, Endschalter, Fehlercode) sowie ein prioritärer STOP-Befehl.

Für die Off-Lab-Entwicklung und automatisierte Tests ist ein minimaler **In-Memory-Mock** (sofortige Zielübernahme, umschaltbare Strahlverlust- und Drift-Flags) vorgesehen.

#### 3.2 Threading-Modell, Sicherheitsinvarianten & Zustandsautomat
*   **Getrennte Locks & blockierungsfreier STOP:** Um Deadlocks und Blockaden durch hängende C-DLL-Aufrufe oder serielle Timeouts zu verhindern, nutzt das Backend strikt **getrennte Locks** (`IFM-Lock`, `Stage-Serial-Lock`, `State-Lock`), separate Polling-Schleifen für Interferometer ($10\text{–}20\,\text{Hz}$) und Motor sowie kurze serielle Lese- und Schreib-Timeouts ($\le 50\,\text{ms}$). Ein STOP-Befehl setzt sofort das Abbruch-Flag und sendet das STOP-Telegramm direkt unter dem Antriebs-Lock, ohne auf laufende Interferometer-Aufrufe oder Verfahr-Waits zu warten.
*   **Verfahrbereichsgrenzen, Aufwärmzeit & Bewegungs-Watchdog:**
    *   *Nutzbereich:* $0{,}0\text{–}7{,}8\,\text{m}$ innerhalb der physischen Endschalter der $8\,\text{m}$-Schiene ($0{,}2\,\text{m}$ Reserve für Schlittenlänge und Endschalter-Anlauf). Fahrbefehle außerhalb dieses Bereichs werden vor dem Senden abgelehnt.
    *   *Pre-Run-Checkliste:* Erzwingt Bestätigung der $15\,\text{min}$ Laser-Aufwärmzeit, des getesteten Hardware-Not-Aus und der eingesetzten Zieltafel-Farbe.
    *   *Bewegungs-Watchdog:* Löst automatischen STOP und Fehlersperre aus, wenn eine Fahrt die maximale Schritt-Sollzeit überschreitet. Auf einen Browser-Heartbeat-Watchdog wird bewusst verzichtet, damit ein Fensterwechsel zur TLS-Software (Drosselung von Hintergrund-Tabs) während der Fahrt keinen Fehlalarm auslöst; die UI warnt stattdessen visuell, sobald die Verbindung zur Bridge abbricht.
*   **Selbsthaltende Fehlersperre (In-Memory-Latch):** Der Zustand `FAULT_LATCHED` speichert die Fehlerursache (`BEAM_LOST`, `ESTOP_TRIGGERED`, `LIMIT_HIT`, `WATCHDOG_TIMEOUT`, `COMM_ERROR`). Solange das Latch aktiv ist, sind Interferometer-Nullung, Sequenzstart und Messwertaufnahmen gesperrt. Nach expliziter Fehlerquittierung wechselt das System nach `IDLE`. Im Ruhezustand `IDLE` rastet `BEAM_LOST` nicht ein, sodass manuelles Verfahren (`Jog`/`Home`) zum Freifahren auch bei unterbrochenem Strahl möglich bleibt (verhindert Deadlocks); Nullen und das Starten einer Messreihe bleiben jedoch gesperrt, bis ein gültiger Strahl anliegt. Bei Abbruch einer Messreihe wird der abgebrochene Lauf sauber abgeschlossen (`ABORTED`); nach Neunullung wird ein eigenständiger neuer Lauf gestartet (in der Auswertung über die gemeinsame Null-Referenz auswertbar).
*   **Open-Loop-Positionierung, Beruhigung & Drift-Retry:** Die Software fährt Sollpositionen offen an, prüft Stillstand über ein gleitendes Fenster ($\sigma < 0{,}005\,\text{mm}$ innerhalb des Beruhigungs-Timeouts; bei Überschreitung Übergang in `FAULT_LATCHED`) und erfasst pro TLS-Scan **Pre-Scan-** und **Post-Scan-Werte** (Interferometer und Klimadaten). Bei reiner Drift-Überschreitung ($|\Delta d_{\text{post}} - \Delta d_{\text{pre}}| > 0{,}02\,\text{mm}$) ohne Strahlverlust markiert die Software den Versuch als `INVALID` und bietet in der UI unmittelbar an, **denselben Schritt zu wiederholen** (`Retry` zurück nach `SETTLING` und `READY_FOR_TLS`), statt die gesamte Messreihe abzubrechen. Ein Strahlverlust führt hingegen zwingend zu `FAULT_LATCHED` (`BEAM_LOST`).
*   **Sichere Bedienung:** Der physische Hardware-Not-Aus am Antrieb bleibt die primäre Sicherheitsinstanz. Auf Browser-Ebene dienen der permanent sichtbare rote Stopp-Button sowie `Esc` (sofern kein Eingabefeld fokussiert ist) dem Software-Halt; die Leertaste wird nicht global abgefangen, damit die Eingabe von Scan-IDs störungsfrei bleibt.

```text
  +---(manuelles Home/Jog/Move; Freifahren auch ohne Strahl)---+
  v                                                            |
[IDLE] --(Start + Checkliste ok + Strahl gültig)--> [HOMING] (Referenzfahrt + Nullen)
  ^  ^                                                 |  |
  |  | (Abort -> Motor-STOP)                           |  +--(Fault/EStop/BeamLoss)---> [FAULT_LATCHED]
  |  +--------------------------+                      | (Referenz & Nullen ok)              ^  ^  ^  ^
  |                             |                      v                                     |  |  |  |
  | (Fehler quittiert           |              [MOVING_TO_STEP] <---(nächster Schritt)--+    |  |  |  |
  |  -> Reset in IDLE)          |                 |         |                           |    |  |  |  |
[FAULT_LATCHED]                 |                 |         +--(Fault/Timeout/EStop)----+----+  |  |  |
                                |                 v (Ziel erreicht)                     |       |  |  |
                                |             [SETTLING] (Sigma < 0,005 mm) <-------+   |       |  |  |
                                |                 |         |                       |   |       |  |  |
                                |                 |         +--(Fault/SettleTimeout)|---+-------+  |  |
                                |                 v (Pre-Scan IFM & Klima geloggt)  |   |          |  |
                                +----------- [READY_FOR_TLS]                        |   |          |  |
                                                  |         |                       |   |          |  |
                                                  |         +--(Fault/EStop/BeamLoss|)--+----------+  |
                                                  v (Scan-ID bestätigt)             |   |             |
                                             [POST_SCAN_VERIFY] --(Fault/BeamLoss)--+---+-------------+
                                                |    |       |                      |   |
                                  (INVALID:     |    |       +--(weiterer Schritt ok)---+
                                   Retry-Scan)--+----+
                                                     v (letzter Schritt fertig)
  [IDLE] <----(Neuer Lauf / Tafelwechsel)------ [COMPLETED]
```

### 4. Protokollanalyse & Hardware-Integration (Phase 0 & Phase 1)

#### 4.1 Interferometer (`HP 5519A` + USB-Modul + Umgebungssensorik)
1. **Bestandsaufnahme:** Typischerweise wird der HP-5519A-Laserkopf über ein Keysight/Agilent-**E1735A**-USB-Achsmodul (5530-System) angebunden; als Arbeitshypothese für die C-Bibliothek dienen die dokumentierten DLL-Funktionen aus Open-Source-Referenzen (`MSLNZ/Trolley-Control`). In Phase 0 werden auf dem Windows-7-PC die tatsächlichen USB-Geräte-IDs, die Hub-Topologie (einzelne Adapter vs. gemeinsamer interner Hub), die Sensor-Anbindung für $T, p, RH$ sowie die Bit-Architektur (32-Bit vs. 64-Bit) und Exporte der Keysight-DLL (`OQ1`, `OQ2`) verifiziert; vorab werden ein System-Image und unveränderte Ordner-Backups erstellt. Zeigt Phase 0 ein anderes USB-Interface oder abweichende Funktionsnamen, wird ausschließlich der gekapselte Interferometer-Adapter angepasst.
2. **Win11-Treiberprüfung:** Test der aktuellen 64-Bit-Keysight-Software auf dem Laptop. Blockieren Systemrichtlinien (HVCI / Speicher-Integrität) oder unbekannte Adapter den Betrieb, wird ohne weiteren Treiber-Umbau **Pfad B (Win7-Bridge)** aktiviert (Voraussetzung: Offline-Check für Win7 SP1 + UCRT KB2999226 + lokales Python-3.8-Bundle).
3. **Schnittstellen-Abgleich & Luftkompensation:** Erst wenn Phase 0 (`OQ2`) zeigt, dass die DLL unkompensierte Rohwerte statt luftkompensierter Strecken liefert, wird eine Brechungsindex-Kompensation nach **Ciddor (1996)** ergänzt. Da Keysight-Software und Python-Bridge das USB-Modul exklusiv öffnen (ein Prozesswechsel setzt den inkrementellen Zähler zurück), erfolgt der `< 1 µm`-HIL-Abgleich über **reproduzierbare Relativfahrwege zwischen definierten Referenz-/Anschlagpunkten** über $0\text{–}7{,}8\,\text{m}$ bei konstantem Raumklima (z. B. 5 Positionspaare), um fehlende oder doppelte Luftkompensation sicher auszuschließen.

#### 4.2 Motorsteuerung (`DeMag LKS V2` — Wire-First + gezieltes REA)
1. **Live-Mitschnitt (Wire-First):** Nach Erstellung des Windows-7-System-Images wird der Datenverkehr bei atomaren Aktionen mitgeschnitten (`Connect`, `Status`, `Home`, `Jog`, `Move`, `Stop`, `Endschalter`). Primär kommen risikoarme User-Space-COM-Logger (bzw. ein serieller Hardware-TAP) zum Einsatz; Kernel-USB-Filtertreiber wie `USBPcap` werden nur nach gesichertem System-Image installiert. Parallel wird geprüft, ob ein unter Win11 blockierter USB-Seriell-Chipsatz (z. B. Prolific PL2303HXA) einzeln durch einen FTDI-Adapter ersetzt werden kann (sofern nicht fest in einem gemeinsamen Hub verlötet).
2. **Gezielte Binary-Analyse mit REA:** Bleiben im Mitschnitt binäre Frames, Prüfsummen oder Fehlercodes unklar, wird die gesicherte Kopie von `DeMag LKS V2` mittels **REA** (*Reverse Engineer Anything*, Werkzeugsatz zur statischen und Laufzeit-Analyse kompilierter Programme) – über .NET-Decompilierung bzw. native Disassemblierung – gezielt nach diesen Sequenzen untersucht.
3. **Notfallplan Woche-2-Gate-Fallback (wird erst bei Gate-Auslösung gebaut):** Gelingt die serielle Protokolldekodierung bis Ende Woche 2 nicht vollständig, wird als dokumentierte Rückfalloption die automatische Ansteuerung durch manuelles Verfahren im laufenden Originalprogramm ersetzt (in Pfad B per lokalem VNC/RDP vom TLS-Pfeiler oder durch eine zweite Bedienperson am Labor-PC) – ergänzt um einen schlichten Bestätigungs-Dialog in der Mess-Software inklusive UI-Warnung, dass der Software-Stopp in diesem Modus keinen Einfluss auf den Motor hat. Dieser Fallback wird in Phase 1 nicht vorab implementiert.

### 5. Datenmodell, Vorzeichenkonvention & Rohdaten-Protokollierung

*   **Kanonische Koordinaten-, Richtungs- und Distanzkonvention:**
    *   Der Motor-Nullpunkt ($x = 0{,}000\,\text{mm}$) liegt an der referenzierten Startstellung auf der Interferometer-Seite. Der PLS steht gegenüber auf einem der Messpfeiler P1 bis P9 (`pls_pillar`, Standard P1; P9 steht am Schlitten), positive Positionen verkürzen also die Distanz. Distanz = Strecke Pfeiler–P9 aus der Netzmessung + `p9_to_stage_zero_mm` − Position. Bis zur Einmessung mit dem Lasertracker ist `p9_to_stage_zero_mm` mit $4500\,\text{mm}$ angenommen (Verfahrweg endet frühestens an P9); $s_{\text{dir}}$ ist dann ebenfalls zu prüfen. Die minimale TLS-Messdistanz $d_{\min}$ (`OQ4`) bestimmt den zulässigen Mindestabstand zwischen TLS-Instrumentenursprung und erster Messposition $x_i$ der Schrittliste.
    *   Der Einheits-Schienenvektor $\vec{v}_{\text{rail}}$ zeigt konventionell in Richtung **zunehmender TLS-Distanz**. Der Vorzeichenfaktor $s_{\text{dir}} \in \{+1, -1\}$ bildet die gemessene Interferometer-Änderung $\Delta d_{\text{IFM}}$ eindeutig auf diese Richtung ab, sodass die Soll-Verschiebung entlang der Schiene $s_{\text{dir}} \cdot \Delta d_{\text{IFM}}$ lautet.
*   **Nicht überschreibbare Datenablage:** Jede Messreihe legt einen eindeutigen neuen Lauf-Ordner an (Abbruch bei Namenskonflikt). Darin speichert die Steuerungsanwendung `sequence.csv` (Sollposition $x_i$, gemeldete Tischposition, Pre-/Post-Scan-Interferometerwerte, Beruhigungsstreuung $\sigma$, **Pre- und Post-Scan-Klimadaten** $T, p, RH$ und $n_{\text{air}}$, minimale Signalstärke, Schrittstatus `OK` | `INVALID` | `ABORTED` sowie UTC-Zeitstempel) und `metadata.json` (aktiver OS-Pfad, Tracker-Kalibrier-ID, 2D-Abbe-Offset $\vec{h} = (h_y, h_z)$, Vorzeichenfaktor $s_{\text{dir}}$, Target-Farbe, optionaler Commit-Stand). Technische Kommunikationsereignisse und Fehler werden über Standard-Rotating-File-Logging festgehalten.

### 6. Metrologisches 3D-Modell, Reuse & Lasertracker-Kalibrierung

Die Auswertung trennt zwischen **Relativmaßstab** (Interferometer-dominiert) und **3D-Absolutstrecke** (Lasertracker-Netz-dominiert) und nutzt vorhandene Labor-Werkzeuge:

1. **3D-Netzausgleichung mit JAG3D:** Beobachtungen aus mehreren Tracker-Standpunkten werden mittels des im Workspace vorhandenen Konverters für **JAG3D** (alternativ *SpatialAnalyzer USMN* – *Unified Spatial Metrology Network*) aufbereitet und ausgeglichen. Dokumentiert werden Freiheitsgrade $f = n_{\text{obs}} - u$, empirische Standardabweichung a posteriori $s_0$, Verbesserungsquadratsumme $v^T P v$ und Kovarianzmatrix $\Sigma_{\hat{x}\hat{x}}$. Der JAG3D-HTML-Bericht (ausgeglichene geodätische Koordinaten $y, x, z$ in $\text{m}$ und Punkt-Standardabweichungen $\sigma_y, \sigma_x, \sigma_z$ in $\text{mm}$, umgerechnet auf rechtshändiges kartesisches $X, Y, Z$ in $\text{mm}$) bildet die Eingangsbasis für die nachgelagerte Geometrieauswertung.
2. **Übertragungsmodell (TLS-Instrumentenursprung $\leftrightarrow$ Schlitten $\leftrightarrow$ Zieltafel):**
   * **6-DOF-TLS-Registrierung:** Im gemeinsamen Sichtfeld von Lasertracker und TLS stehen mindestens **drei räumlich verteilte magnetische Referenzkugeln**. Durch Einmessen der Kugelzentren mit beiden Sensoren ergibt die 3D-Starrkörpertransformation sowohl den **TLS-Instrumentenursprung (Stehachsenschnittpunkt) $(X_0, Y_0, Z_0)$** als auch die volle **3D-Orientierung $R_{\text{TLS}}$** des lokalen TLS-Koordinatensystems im Tracker-Netz. Ein Zwangszentrierungs-Adapter auf dem Pfeiler dient optional als unabhängige Höhen-/Lagekontrolle, ersetzt aber nicht die Kugel-Orientierung.
   * **Schlitten-Geometrie & mittlere Tafelebene:** Entlang der Schiene wird im Vor- und Rücklauf ein zentrales SMR-Nest auf Zieltafelhöhe gemessen (ergibt $\vec{v}_{\text{rail}}$, Geradheit und Umkehrspiel). Zur Bestimmung von Nicken $\theta_y(x)$ und Gieren $\theta_z(x)$ für das 2D-Abbe-Budget genügen zwei orthogonale Offset-SMRs an ausgewählten Stützstellen (z. B. 5 Positionen entlang der $8\,\text{m}$), wodurch dreifache SMR-Umsetzungen an jeder einzelnen Station entfallen. In der Nullstellung misst der Lasertracker zudem jede eingespannte Holztafel ($k \in \{\text{white, grey, green, black}\}$) zeitnah zu Phase 3 am Vorderflächen-Anschlag, woraus eine **mittlere Best-Fit-Tafelebene** im Tracker-System sowie deren **Ebenheits-RMS $u_{\text{flat}, k}$** für das GUM-Budget bestimmt werden. Zusätzlich werden in Phase 2 die Anschlag-Wiederholbarkeit ($N_{\text{rep}} = 5$ Ein-/Ausspannungen) und eine ggf. erforderliche rückseitige Tafelversteifung gegen Holzverzug geprüft.
   * **Interferometer-Strahlachse & 2D-Abbe-Offset:** Durch Vermessen des Tisch-Retroreflektor-Pfads in Start- und Endlage wird die 3D-Strahlrichtung $\vec{v}_{\text{IFM}}$ bestimmt und der Kosinusfehler $\cos(\angle(\vec{v}_{\text{IFM}}, \vec{v}_{\text{rail}}))$ explizit korrigiert. Der 2D-Abbe-Hebelarm $\vec{h} = (h_y, h_z)$ bezeichnet den horizontalen und vertikalen senkrechten Versatz zwischen der optischen Strahlachse $\vec{v}_{\text{IFM}}$ und der vom TLS angemessenen Zieltafel-Mitte.
3. **Schienen-, Abbe- & Wiederholbarkeits-Charakterisierung:** Aus den ausgeglichenen 3D-Punkten berechnet die Geometrieauswertung:
   * den Einheits-Schienenvektor $\vec{v}_{\text{rail}}$ und die 3D-Abweichung zur TLS-Sichtachse,
   * Geradheitsabweichungen sowie stützstellenweises Nicken $\theta_y(x)$ und Gieren $\theta_z(x)$ entlang der Schiene,
   * das 2D-Abbe-Fehlerbudget $e_{\text{Abbe}}(x) = h_z \cdot \theta_y(x) + h_y \cdot \theta_z(x)$ (bei $|h_y|, |h_z| \le 25\,\text{mm}$ und $|\theta_y|, |\theta_z| \le 2\,\text{mrad}$ bleiben die Einzelkomponenten $\le 0{,}05\,\text{mm}$),
   * Wiederholbarkeit der Motor-Nullstellung ($N_{\text{rep}} = 10$ Anfahrten) und Umkehrspiel.
4. **TLS-Punktwolken-Vorverarbeitung, einheitliche Distanzdefinition & GUM-Budget:** Die gescannten Zieltafel-Ausschnitte werden in **CloudCompare** freigestellt und als 4-spaltige XYZI-CSV (`X,Y,Z,Intensity` im lokalen TLS-Koordinatensystem, abgelegt unter `<run_id>/<scan_id>_<target_id>.csv`) exportiert. Um eine konsistente Messgröße unabhängig von Tafelneigung und Querversatz zu sichern, gilt auf beiden Seiten eine Best-Fit-Ebenen-Definition:
   * Aus der freigestellten ROI wird eine Best-Fit-Ebene berechnet und der **Schwerpunkt-Zielstrahl** vom TLS-Ursprung $(0,0,0)$ durch den ROI-Schwerpunkt mit dieser Ebene geschnitten; der radiale Abstand dieses Durchstoßpunkts vom Ursprung ist die gemessene TLS-Strecke $d_{\text{TLS}}$ (mittlere Punkt-Radialdistanz dient nur als Plausibilitätskontrolle).
   * Über die 6-DOF-Transformation $(X_0, Y_0, Z_0, R_{\text{TLS}})$ wird exakt derselbe Schwerpunkt-Zielstrahl in das Tracker-Netz projiziert und mit der um $s_{\text{dir}} \cdot \Delta d_{\text{IFM}}$ (kosinuskorrigiert) entlang $\vec{v}_{\text{rail}}$ verschobenen **mittleren Best-Fit-Tafelebene** geschnitten; dieser Abstand bildet $d_{\text{ref}}(x_i)$ für Schrittposition $x_i$.
   * Die Auswertung trennt **relative Streckenlinearität / Maßstab** ($\Delta d_{\text{TLS}}$ gegen $s_{\text{dir}} \cdot \Delta d_{\text{IFM}}$) von **farbabhängigen Absolutabweichungen und Intensitäten** ($d_{\text{TLS}} - d_{\text{ref}}(x_i)$).
   * Das **GUM-Unsicherheitsbudget ($k=2$)** bilanziert getrennt $U_{\text{rel}}$ (Ziel $\le 0{,}05\,\text{mm}$: Interferometer, 2D-Abbe-Restfehler, Kosinus-Restfehler, Luftkompensation, Beruhigungsstreuung) und $U_{\text{abs}}$ (vorläufiges Ziel $\le 0{,}25\,\text{mm}$: zusätzlich JAG3D-Tracker-Netz, 6-DOF-Kugelregistrierung des TLS, Tafel-Ebenheits-RMS $u_{\text{flat}, k}$, Anschlag-Wiederholbarkeit und Nullpunkt-Wiederholbarkeit).

## Alternatives Considered

### Alternative A: Monolithische Windows-10/11-Desktop-App (z. B. Python 3.12 + Qt6)

*   **Pros:** Klassische native GUI ohne HTTP-Schicht zwischen Backend und Bedienoberfläche.
*   **Cons:** Läuft auf dem bestehenden Windows-7-Labor-PC nicht (Windows 7 endet bei Python 3.8 und unterstützt kein Qt6) und bindet die Bedienung starr an den Standort neben dem Interferometer.
*   **Reason for Rejection:** Mit einer entkoppelten Hardware-Bridge plus Web-UI laufen Pfad A (Windows 11) und Pfad B (Windows-7-Bridge + Laptop-Browser am TLS-Pfeiler) auf derselben Codebasis.

### Alternative B: Bridge in C# / .NET Framework 4.7.2 oder separater 32-Bit-Subprozess-Worker

*   **Pros:** Eine .NET-4.7.2-Anwendung umgeht die Python-3.8-Grenze unter Windows 7; ein separater 32-Bit-Subprozess-Worker trennt unter Windows 11 eine 64-Bit-Hauptanwendung von einer 32-Bit-DLL.
*   **Cons:** C# spaltet das 4er-Team in zwei Programmiersprachen und erfordert eine Build-Toolchain; ein zusätzlicher Subprozess erhöht IPC- und Watchdog-Komplexität.
*   **Reason for Rejection:** Ein reiner Python-Stack mit Trennung zwischen minimaler Bridge (ohne wissenschaftliche Bibliotheken) und modernem Auswertepaket hält Wartung und Team-Einarbeitung niedrig.

### Alternative C: Asynchroner `aiohttp`/WebSocket-Server statt synchronem Threaded-HTTP + Polling

*   **Pros:** Event-getriebene Push-Updates über WebSockets.
*   **Cons:** Das Mischen einer `asyncio`-Event-Loop mit blockierenden C-DLL-Aufrufen und serieller Port-Kommunikation erzeugt zusätzliche Synchronisations- und Deadlock-Risiken im Einzelbenutzer-Laborbetrieb, ohne bei Sekunden-/Minuten-Messabläufen einen Nutzen gegenüber $4\,\text{Hz}$-HTTP-Polling zu bieten.
*   **Reason for Rejection:** Ein synchroner `ThreadingHTTPServer` mit getrennten Hardware-Locks und einfachem Frontend-Polling vermeidet Event-Loop-Stalls sowie Keep-Alive-Sonderlogik.

### Alternative D: UI-Automatisierung (`pywinauto`) als Woche-2-Motor-Fallback

*   **Pros:** Könnte bei nicht dekodierbarem Motor-Protokoll Fahrbefehle automatisch an die Original-GUI senden.
*   **Cons:** Fragile GUI-Fernsteuerung (Fokusverlust, Pop-ups) an einem $8\,\text{m}$-Motorantrieb stellt ein erhebliches Sicherheitsrisiko dar.
*   **Reason for Rejection:** Greift das Woche-2-Gate, wird der Schlitten sicher manuell über die Original-Software (per VNC/RDP oder Zweitperson) verfahren und jede Position erst bei Bedarf über eine schlanke Bestätigung erfasst.

### Alternative E: Dauerhafte VNC/RDP-Fernsteuerung beider Altanwendungen statt neuer Web-UI

*   **Pros:** Kein Entwicklungsaufwand für eigene Steuerungssoftware.
*   **Cons:** Verfehlt das Projektziel einer vereinheitlichten Anwendung (`G1`), bietet weder automatische Pre-/Post-Scan-Synchronisation (`G3`) noch eine programmierbare Strahlverlust-Sperre (`G4`).
*   **Reason for Rejection:** VNC/RDP dient ausschließlich als optionales Hilfsmittel im manuellen Woche-2-Motor-Fallback, nicht als Primärarchitektur.

### Alternative F: Eigenbau-Ausgleichungs- und Punktwolken-Parser statt JAG3D & CloudCompare

*   **Pros:** Vollständig eigene Skripte für 3D-Netzausgleichung und `.e57`/`.pts`-Einlesen.
*   **Cons:** Verdoppelt den Entwicklungsaufwand im 8-Wochen-Zeitplan, obwohl im Workspace bereits ein JAG3D-Konverter existiert und CloudCompare das ROI-Freistellen direkt abdeckt.
*   **Reason for Rejection:** JAG3D und CloudCompare werden wiederverwendet; eigene Python-Skripte decken gezielt die Schienen-/Abbe-Geometrie und den TLS-Vergleich ab.

### Alternative G: Closed-Loop-Positionierung über Interferometer-Feedback

*   **Pros:** Aktive Feinregelung der Schlittenposition auf Mikrometer-Sollwerte.
*   **Cons:** Bei Strahlunterbrechung oder Slew-Rate-Fehler während der Fahrt bricht das Feedback weg, wodurch der Antrieb schwingen oder gegen Endlagen laufen kann; für die TLS-Prüfung zählt allein der exakt gemessene Ist-Wert im Stillstand.
*   **Reason for Rejection:** Offene Positionierung mit Beruhigungsprüfung und Pre-/Post-Scan-Istwert-Protokollierung erreicht dieselbe Referenzgenauigkeit ohne Regelkreis-Risiko.

### Alternative H: Ungezieltes statisches Reverse Engineering beider Altanwendungen

*   **Pros:** Rein statische Analyse ohne vorherige Labor-Mitschnitte.
*   **Cons:** Hoher Zeitverlust durch GUI-Boilerplate, obwohl für Keysight dokumentierte DLL-Schnittstellen existieren und serielles Sniffing die `DeMag LKS V2`-Kommandos deutlich schneller freilegt.
*   **Reason for Rejection:** Wire-First-Analyse vor gezielter REA-Binary-Analyse reduziert den Aufwand auf die tatsächlich unbekannten Protokollteile.

### Alternative I: Reine Pfeiler-Zwangszentrierung ohne 6-DOF-Kugelregistrierung

*   **Pros:** Weniger Messaufwand am TLS-Pfeiler.
*   **Cons:** Liefert nur das Zentrum $(X_0, Y_0, Z_0)$, aber keine Azimut-Orientierung $R_{\text{TLS}}$ für die Projektion der im lokalen TLS-System exportierten CloudCompare-ROIs auf die Tafelebenen.
*   **Reason for Rejection:** Eine 6-DOF-Registrierung über $\ge 3$ Referenzkugeln ist für die konsistente 3D-Strahlprojektion erforderlich; Zwangszentrierung dient höchstens als Zusatzkontrolle.

### Alternative J: Mixed-Pixel-Untersuchungen mit Zwei-Ebenen-Stufentarget

*   **Pros:** Würde zusätzlich Kanten- und Mehrfachecho-Effekte am TLS abdecken.
*   **Cons:** Zusätzlicher mechanischer Fertigungs-, Kalibrier- und Messaufwand im engen 8-Wochen-Zeitplan über den Jahreswechsel.
*   **Reason for Rejection:** Bewusst außerhalb des Projektumfangs (`NG1`), um Kapazität auf Streckenlinearität, farbabhängige Abweichungen und Intensitätswerte zu bündeln.

--------------------------------------------------------------------------------

## Non-Functional Requirements

*   **Betriebssicherheit & Stopp-Latenz:** Der prioritäre Software-STOP-Befehl darf nicht durch laufende Interferometer-Aufrufe oder serielle Timeouts ($\le 50\,\text{ms}$) blockiert werden; Ziel-Auslösezeit $< 100\,\text{ms}$, gemessen **ab HTTP-Eingang in der Bridge bis zum Abschluss des seriellen Schreibaufrufs**. Physischer Hardware-Not-Aus (und bei positiver `OQ3`-Prüfung Hardware-Endschalter) wirken unabhängig von der PC-Software.
*   **Metrologische Genauigkeitsanforderungen:** Interferometer-Abgleich gegen Keysight-Anzeige $< 1\,\mu\text{m}$ bei reproduzierbaren Relativfahrwegen (`G4`); GUM-Referenzunsicherheit ($k=2$) Ziel $U_{\text{rel}} \le 0{,}05\,\text{mm}$ (relativ) und vorläufiges Ziel $U_{\text{abs}} \le 0{,}25\,\text{mm}$ (3D-absolut, `G5`).
*   **Messdaten-Integrität & Datenhygiene:** Rohdaten (`sequence.csv`, `metadata.json`, Scanner-Rohscans, Tracker-Rohdaten) sowie abgeleitete CloudCompare-Exporte werden getrennt abgelegt, pro Lauf in nicht überschreibbaren Ordnern gespeichert und niemals überschrieben. Strahlunterbrechungen aktivieren eine selbsthaltende In-Memory-Fehlersperre (`FAULT_LATCHED` / `BEAM_LOST`).
*   **LAN-Sicherheit:** Die HTTP-Bridge schützt alle schreibenden Endpunkte per zufälligem Start-Session-Token (`Authorization: Bearer`) vor Fremdzugriffen und CSRF im Labor-LAN.
*   **Rollout, Rückfallfähigkeit & Woche-2-Gate:** Vor Änderungen oder Sniffer-Installationen am Windows-7-Labor-PC werden ein vollständiges System-Image und Ordner-Backups gesichert. Scheitern Win11-Treiber oder die serielle Protokoll-Dekodierung bis Ende Woche 2, greift verbindlich Pfad B (Win7-Bridge) bzw. der Notfallplan mit manuellem Motorbetrieb.
*   **Bedien-Ergonomie:** Die Browser-Oberfläche pollt Statusdaten mit $4\,\text{Hz}$, benötigt keinen Node.js-Build-Schritt und bindet `Space` niemals als globalen Not-Halt-Hotkey.

--------------------------------------------------------------------------------

## Risks & Mitigations

| Risiko / Ausfallmodus | Auswirkung | Technische / Organisatorische Mitigation |
| :--- | :--- | :--- |
| **USB-Disconnect oder blockierende I/O während $8\,\text{m}$-Fahrt** | Motor läuft weiter oder STOP verzögert sich. | Getrennte Locks (`IFM`, `Stage`, `State`), Lese-/Schreib-Timeouts $\le 50\,\text{ms}$, Schritt-Fahrzeit-Watchdog, physischer Hardware-Not-Aus am Antrieb. |
| **Absturz/Segfault einer nativen Keysight-DLL im Python-Prozess** | Bridge-Prozess beendet sich abrupt während einer Messreihe. | Web-UI erkennt Verbindungsabriss nach 3 fehlgeschlagenen Polls (ca. $0{,}75\,\text{s}$) und blendet eine deutliche visuelle Sperrwarnung ein; beim Neustart startet die Bridge stets in `IDLE` mit Pflicht zur Neureferenzierung; Hardware-Not-Aus bleibt PC-unabhängig. |
| **Fehlende Hardware-Endschalter-Autonomie (`OQ3`)** | Motor-Controller stoppt bei Softwarefehler nicht selbstständig an den Schienenenden. | Zwingende Prüfung in Phase 0 vor erster Softwarefahrt. Falls Endschalter rein softwareseitig wirken: mechanische Endanschläge prüfen, Software-Soft-Limits weiter einschränken und Fahrten nur unter permanenter Sichtaufsicht mit Hand am Hardware-Not-Aus durchführen. |
| **Unbefugter LAN-Zugriff oder CSRF im Subnetz** | Ungewollte Bewegung des $8\,\text{m}$-Schlittens. | Zufälliger Start-Session-Token (`Authorization: Bearer`), Betrieb im Labor-LAN. |
| **Win7-SP1/UCRT-Lücken oder USB-Stack-Beschädigung durch `USBPcap`** | Ausfall des produktiven Windows-7-Rückfallsystems. | Vollständiges System-Image vor jeder Treiber-/Sniffer-Installation; primär User-Space-COM-Sniffing; Offline-Prüfung von Win7 SP1, UCRT (KB2999226) und Offline-Python-3.8-Bundle in Phase 0. |
| **Feiertags-/Werkstatt-Engpass (Weihnachten/Neujahr) & 64+ TLS-Scans** | Verspätete Halterung blockiert Phase 2; Zeitmangel für CloudCompare & Auswertung. | Mechanische Konstruktion/Materialbeschaffung sofort in Woche 1 priorisieren; Contingency-Messmatrix (gröbere Schrittweite ab $4\,\text{m}$ bzw. Priorisierung Weiß/Grau/Schwarz vor Grün). |
| **Hygroskopischer Holzverzug zwischen Phase 2 und Phase 3** | Kalibrierte Tafelebenen weichen in der TLS-Kampagne ab. | Rückseitige Versteifung der Tafeln (falls mechanisch möglich), Prüfung der Anschlag-Wiederholbarkeit ($N_{\text{rep}} = 5$) sowie zeitnahe Durchführung der Phase-2-Tafelmessung unmittelbar vor Phase 3. |

--------------------------------------------------------------------------------

## Additional Resources

*   Vorhandener JAG3D-Konverter & Netzmessungs-Übung im Workspace: `06_Netzmessung/Übung_Lasertracker_Netzmessung/prepare_jag3d.py` und `02_TLS/`
*   Keysight E1733A / 5530 Dimensional Metrology Software (Win64-Treiberpaket für E1735A)
*   Open-Source-Referenz für `E1735A.dll` / `E1735A.h` / `E1735A.bas`: `MSLNZ/Trolley-Control` (GitHub)
*   JAG3D (*Java Applied Geodesy 3D*) & CloudCompare (Punktwolken-Vorverarbeitung)
*   Brechungsindex-Standard (nur bedingt nach `OQ2`): Ciddor, P. E. (1996), *Refractive index of air: new equations for the visible and near infrared*, Applied Optics 35(9)

--------------------------------------------------------------------------------

## Detailed Implementation Plan

Alle Dateien werden innerhalb von `c:/Users/passi/Documents/Studium/Master/02_Semester/Messtechnik/07_Interferometer_Pruefstrecke/` angelegt. Steuerung (`bridge/`) und Offline-Auswertung (`analysis/`) sind strikt in zwei eigenständige Python-Pakete getrennt:
*   **`bridge/`**: Benötigt ausschließlich die Python-Standardbibliothek (`http.server.ThreadingHTTPServer`, `ctypes`, `statistics`, `math`, `logging.handlers.RotatingFileHandler`, `pathlib.Path`, `threading`, `csv`, `json`, `secrets`) plus `pyserial`. Alle Module in `bridge/` beginnen mit `from __future__ import annotations` und nutzen Python-3.8-kompatible Typen (`typing.Optional`, `typing.List`, `typing.Dict`, `typing.Protocol`), damit dieselbe Codebasis nach Phase 0 sowohl unter `Python 3.8` 32-Bit (Pfad B auf Win7 via Offline-`pip`, inkl. `pytest < 8.4`) als auch unter aktuellem Python passender DLL-Bitness (Pfad A auf Win11 via `uv`) läuft.
*   **`analysis/`**: Nutzt modernes `Python >= 3.11` mit `uv` (`numpy`, `scipy`, `xlrd`) für nachgelagerte 3D-Geometrie- und TLS-Vergleichsrechnungen auf den Arbeits-Laptops.

### Target Files to Create/Modify (gegliedert in 4 inkrementelle Checkpoints)

#### Checkpoint 0 – Phase 0: Bestandsaufnahme & Protokoll-Dokumentation

##### 1. `07_Interferometer_Pruefstrecke/README.md` (Create)
*   **Type / Scope:** Projekt-, Sicherheits- und Betriebsdokumentation.
*   **Proposed Changes:** Beschreibt Team-Aufteilung (Hardware/REA, Bridge/Web-UI, Mechanik/Tracker, TLS-Auswertung) über 8 Kalenderwochen (ca. 5–6 Netto-Arbeitswochen abzüglich der Feiertagspause), das $8\,\text{m}$-Sicherheitsprotokoll (Hardware-Not-Aus, Stopp-Testposition Bahnmitte $4\,\text{m}$), Startkommandos (`python -m ifm_bridge --config config.json [--mock]`, Ausgabe des Session-Tokens) sowie den Labor-Workflow inkl. JAG3D und CloudCompare.

##### 2. `07_Interferometer_Pruefstrecke/docs/phase0_inventory_checklist.md` (Create)
*   **Type / Scope:** Strukturierte Labor-Checkliste & Befundprotokoll für Phase 0 (Tage 1–3).
*   **Proposed Changes:** Dokumentiert Win7-System-Image & Backup-Prüfsummen, Win7-SP1/UCRT-Status, Diagnose-Werkzeuge (portables `Dependencies.exe` sowie optional `dumpbin /headers /exports E1735A.dll` bei vorhandenen MSVC-Build-Tools, `python -m serial.tools.list_ports -v` für `VID`/`PID` & COM-Ports, primär User-Space-COM-Sniffer und erst nach Image-Sicherung `Wireshark/USBPcap`), Win11-HVCI-Testergebnis, Hub-Topologie sowie die verbindlichen Antworten zu `OQ1` (USB-Hardware & OS-Pfad A vs. B), `OQ2` (DLL-Bitness, Exporte, Rohwerte vs. luftkompensierte Ausgabe, Klimasensor-Anbindung), `OQ3` (Endschalter-Autonomie) und `OQ4` ($d_{\min}$).

##### 3. `07_Interferometer_Pruefstrecke/docs/wire_protocol_demag.md` (Create)
*   **Type / Scope:** Protokollspezifikation für `DeMag LKS V2`.
*   **Proposed Changes:** Hält alle aus COM-/USB-Mitschnitten und gezielter REA-Analyse gewonnenen Telegramme (`INIT`, `STATUS`, `HOME`, `MOVE_ABS`, `JOG`, `STOP`), Baudrate/Framing, Prüfsummen, Einheiten und Endschalter-Statuscodes fest.

#### Checkpoint 1 – Phase 1: `bridge/` Core, Mock, Web-UI & Off-Lab-Verifikation

##### 4. `07_Interferometer_Pruefstrecke/bridge/pyproject.toml` (Create)
*   **Type / Scope:** Paket- und Build-Konfiguration der Hardware-Bridge (`uv` unter Win11, Offline-`pip` unter Win7).
*   **Proposed Changes:** Definiert `[build-system]` (`setuptools`), `[tool.setuptools.packages.find]` mit `where = ["src"]`, `requires-python = ">=3.8"`, Laufzeitabhängigkeit `pyserial`, `dev`-Extras (`pytest`, `ruff`; im Win7-Offline-Bundle gepinnt auf `pytest<8.4`), `[tool.pytest.ini_options] pythonpath = ["src"]` und `[tool.ruff] target-version = "py38"` (stellt 3.8-Kompatibilität auf Win11-Entwicklungsrechnern sicher).

##### 5. `07_Interferometer_Pruefstrecke/bridge/config.json` (Create)
*   **Type / Scope:** Einheitliche Laufzeitkonfiguration (relative Pfade wie `"../data"` und `"../logs"` werden stets relativ zum Speicherort von `config.json` aufgelöst).
*   **Proposed Changes:** Vollständige Konfigurationsschlüssel:
    *   `os_path` (`"win11"` | `"win7"` | `"mock"`), `host` (`"0.0.0.0"` oder `"127.0.0.1"`), `port` (`8765`), `data_dir` (`"../data"`), `log_dir` (`"../logs"`)
    *   `interferometer_mode` (`"e1735a"` | `"mock"`), `stage_mode` (`"demag_serial"` | `"mock"`), `e1735a_dll_path` (`""`), `dll_returns_compensated_air` (`true`), `serial_port` (`"COM1"`), `baudrate` (`9600`), `serial_timeout_ms` (`50`)
    *   `min_beam_strength_pct` (`50.0`), `ifm_poll_hz` (`20.0`), `stage_poll_hz` (`10.0`), `soft_limits_mm` (`[0.0, 7800.0]`), `target_tolerance_mm` (`0.25`), `default_speed_mm_s` (`100.0`), `jog_step_mm` (`10.0`)
    *   `pls_pillar` (`1`), `p9_to_stage_zero_mm` (`4500.0`, vorläufig, in Phase 2 kalibriert), `min_tls_distance_mm` (`1500.0`, aus `OQ4`; Validierung je Schritt `Abstand(Pfeiler, P9) + p9_to_stage_zero_mm - step_mm >= min_tls_distance_mm`), `default_steps_mm` (`[0.0, 500.0, 1000.0, 1500.0, 2000.0, 2500.0, 3000.0, 3500.0, 4000.0, 4500.0, 5000.0, 5500.0, 6000.0, 6500.0, 7000.0, 7500.0]`)
    *   `settle_window_size` (`10`), `settle_sigma_mm` (`0.005`), `settle_timeout_s` (`15.0`), `move_timeout_s` (`60.0`), `max_drift_mm` (`0.02`), `sign_relative_to_tls` (`1`), `abbe_offset_mm` (`{"hy": 0.0, "hz": 0.0}`)
    *   (Klimasensor-Parameter werden nach `OQ2` ergänzt; ein manueller Motor-Fallback nur bei Auslösung des Woche-2-Gates.) Per CLI-Flag `--mock` startet die Bridge ohne Dateiänderung im Simulationsmodus.

##### 6. `07_Interferometer_Pruefstrecke/bridge/src/ifm_bridge/__init__.py`, `__main__.py` & `hal.py` (Create)
*   **Type / Scope:** Paket-Einstiegspunkt (`__main__.py` delegiert an `server.main()` für `python -m ifm_bridge`), Datentypen, HAL-Protokolle und In-Memory-Mock.
*   **Proposed Changes:** Definiert in `hal.py`:
    *   Dataclasses (alle Längen in `mm`, Temperaturen in `°C`, Druck in `hPa`, Luftfeuchte in `%`):
        *   `InterferometerSample(timestamp_utc: str, raw_value: float, distance_mm: float, beam_strength_pct: float, is_beam_valid: bool, error_flags: int, is_air_compensated: bool)`
        *   `EnvSample(timestamp_utc: str, temp_c: float, pressure_hpa: float, rh_pct: float, n_air: Optional[float], source_mode: str)`
        *   `StageStatus(position_mm: float, is_moving: bool, is_homed: bool, limit_min_hit: bool, limit_max_hit: bool, fault_code: int)`
    *   Enums: `FaultState` (`NONE`, `BEAM_LOST`, `ESTOP_TRIGGERED`, `LIMIT_HIT`, `WATCHDOG_TIMEOUT`, `COMM_ERROR`), `SequenceState` (`IDLE`, `HOMING`, `MOVING_TO_STEP`, `SETTLING`, `READY_FOR_TLS`, `POST_SCAN_VERIFY`, `COMPLETED`, `FAULT_LATCHED`).
    *   Backend-Protokolle:
        *   `InterferometerBackend`: `connect() -> Dict[str, object]`, `disconnect() -> None`, `zero() -> None`, `read_sample() -> InterferometerSample`
        *   `EnvironmentBackend`: `read_environment() -> EnvSample`
        *   `StageBackend`: `connect() -> Dict[str, object]`, `disconnect() -> None`, `home() -> None`, `move_absolute(target_mm: float, speed_mm_s: float) -> None`, `jog(delta_mm: float, speed_mm_s: float) -> None`, `emergency_stop() -> None`, `read_status() -> StageStatus`
    *   `MockBackend`: In-Memory-Stub mit sofortiger Positionsübernahme sowie Test-Methoden `inject_beam_loss(active: bool)`, `inject_limit_hit(active: bool)`, `inject_drift(delta_mm: float)`, `inject_comm_error(active: bool)`.

##### 7. `07_Interferometer_Pruefstrecke/bridge/src/ifm_bridge/ciddor.py` (Create)
*   **Type / Scope:** Brechungsindex-Berechnung nach Ciddor (1996) mittels Stdlib-`math` ($\lambda = 632{,}991354\,\text{nm}$, Standard-$\text{CO}_2$-Gehalt $450\,\text{ppm}$).
*   **Proposed Changes:** Stellt `compute_refractive_index(temp_c: float, pressure_hpa: float, rh_pct: float, co2_ppm: float = 450.0) -> float` und `apply_air_compensation(vacuum_mm: float, n_air: float) -> float` bereit. Dient immer zur Protokollierung von `n_air_pre`/`n_air_post` aus $T, p, RH$ (falls der Sensor keinen eigenen $n_{\text{air}}$-Wert liefert), während die Streckenkorrektur ausschließlich angewendet wird, wenn `not dll_returns_compensated_air`.

##### 8. `07_Interferometer_Pruefstrecke/bridge/src/ifm_bridge/storage.py` (Create)
*   **Type / Scope:** Nicht überschreibbarer CSV-/JSON-Exporter & zentrale Logging-Initialisierung.
*   **Proposed Changes:** Initialisiert zentral `logging.handlers.RotatingFileHandler` für `<log_dir>/bridge.log` (wird einmalig beim Start in `server.py` aufgerufen). Erzeugt pro Lauf einen eindeutigen Ordner `<data_dir>/raw/runs/<run_id>/` mit `run_id = YYYYMMDD_HHMMSS_<target_color>` (UTC; bricht ab, falls Ordner existiert). Schreibt `metadata.json` (`run_id`, `os_path`, `target_id` [Default = `target_color`], `target_color`, `sign_relative_to_tls`, `calibration_ref_id` [Default `"uncalibrated"` vor Phase 2], `abbe_offset_mm`, `operator`, `git_commit` [Python `Optional[str]`, JSON `null` falls `git` fehlt]) und flusht nach jedem abgeschlossenen/abgebrochenen Schritt eine Zeile in `sequence.csv` (UTC-Zeitstempel als `YYYY-MM-DDTHH:MM:SS.fffZ`):
    *   Spalten: `step_idx`, `run_id`, `target_id`, `scan_id`, `nominal_pos_mm`, `stage_reported_pos_mm`, `ifm_pre_mm`, `ifm_post_mm`, `ifm_delta_drift_mm`, `settle_sigma_mm`, `temp_pre_c`, `pressure_pre_hpa`, `rh_pre_pct`, `n_air_pre`, `temp_post_c`, `pressure_post_hpa`, `rh_post_pct`, `n_air_post`, `beam_strength_min_pct`, `step_status`, `timestamp_pre_utc`, `timestamp_post_utc`.
    *   Vertrag: `ifm_pre_mm`/`ifm_post_mm` speichern stets die **luftkompensierte Distanz in `mm`**; `ifm_delta_drift_mm = ifm_post_mm - ifm_pre_mm` (vorzeichenbehaftet); `beam_strength_min_pct` ist das Minimum zwischen `Pre-Scan` und `Post-Scan`; `step_status` $\in \{\text{OK}, \text{INVALID}, \text{ABORTED}\}$; ein `retry-step` hängt eine neue Zeile mit identischem `step_idx` an; bei `ABORTED` vor Schrittende werden fehlende Felder als leerer String `""` geschrieben.

##### 9. `07_Interferometer_Pruefstrecke/bridge/src/ifm_bridge/controller.py` (Create)
*   **Type / Scope:** Sicherheits-, Latch- und Ablaufsteuerungs-Modul.
*   **Proposed Changes:** Betreibt zwei Polling-Schleifen (`ifm_poll_hz` und `stage_poll_hz`) mit separatem `State-Lock`, überwacht `beam_strength_pct < min_beam_strength_pct` bzw. `not is_beam_valid`, Hardware-Endschalter und `move_timeout_s`.
    *   *Zustands- und Fehlerregeln:* `BEAM_LOST` rastet nur in aktiven Sequenz-Zuständen (`HOMING` bis `POST_SCAN_VERIFY`) oder bei `zero()` ein, nicht in `IDLE`. `HOMING` endet bei `status.is_homed and not status.is_moving`; `MOVING_TO_STEP` endet bei `not status.is_moving and abs(status.position_mm - target_mm) <= target_tolerance_mm`. `SETTLING` prüft `len(window) == settle_window_size` bevor `statistics.stdev(window) < settle_sigma_mm` ausgewertet wird; `ifm_pre_mm` und `ifm_post_mm` sind jeweils der arithmetische Mittelwert des letzten gültigen Fensters. `retry-step` führt aus `POST_SCAN_VERIFY` (bei `INVALID`) zurück nach `SETTLING`; `reset` führt ausschließlich aus `COMPLETED` zurück nach `IDLE`; `abort` ruft `emergency_stop()` auf, schreibt `ABORTED` und geht nach `IDLE`. `start_sequence()` prüft `checklist_confirmed == True`, `soft_limits_mm` und `Abstand(Pfeiler, P9) + p9_to_stage_zero_mm - step_mm >= min_tls_distance_mm`.

##### 10. `07_Interferometer_Pruefstrecke/bridge/src/ifm_bridge/server.py` (Create)
*   **Type / Scope:** Synchroner `ThreadingHTTPServer` + CLI-Einstiegspunkt (`main()`).
*   **Proposed Changes:** Lädt `config.json` (bzw. `--mock`), ruft `storage.configure_logging()` auf, generiert beim Start einen Session-Token (`secrets.token_urlsafe`), liefert `web/` ohne Auth aus und bedient folgenden HTTP-Vertrag (Fehlercodes: `400` ungültiger Input/Soft-Limit/$d_{\min}$, `401` fehlender/falscher Bearer-Token, `409` unzulässiger Zustand/`FAULT_LATCHED`, `503` Hardware-I/O-Fehler):
    *   `GET /api/health` (ohne Token): `{"status": "ok", "os_path", "mock_mode", "dll_bitness"}` (gibt keinen Token aus).
    *   `GET /api/status` (Bearer-Token): `{"sequence_state", "fault_state", "fault_detail", "active_run_id", "current_step_idx", "total_steps", "ifm", "env", "stage", "recent_steps"}`.
    *   `POST /api/interferometer/zero` (Bearer): Nullung.
    *   `POST /api/stage/home` (Bearer): Referenzfahrt in `IDLE`.
    *   `POST /api/stage/move` (Bearer): `{"target_mm": float, "speed_mm_s"?: float}`.
    *   `POST /api/stage/jog` (Bearer): `{"delta_mm": float, "speed_mm_s"?: float}`.
    *   `POST /api/estop` (Bearer): Priorisierter Motor-STOP + `FAULT_LATCHED` (`ESTOP_TRIGGERED`).
    *   `POST /api/fault/acknowledge` (Bearer): Quittiert `FAULT_LATCHED -> IDLE`.
    *   `POST /api/sequence/start` (Bearer): `{"target_color": "white|grey|green|black", "target_id"?: str, "operator": str, "calibration_ref_id"?: str, "steps_mm"?: list[float], "checklist_confirmed": true}`.
    *   `POST /api/sequence/confirm-scan` (Bearer): `{"scan_id": str}`.
    *   `POST /api/sequence/retry-step` (Bearer): Wiederholt `INVALID`-Schritt (`-> SETTLING`).
    *   `POST /api/sequence/abort` (Bearer): Stoppt Motor, loggt `ABORTED -> IDLE`.
    *   `POST /api/sequence/reset` (Bearer): Setzt `COMPLETED -> IDLE` für nächsten Lauf.

##### 11. `07_Interferometer_Pruefstrecke/bridge/web/index.html`, `web/styles.css`, `web/app.js` (Create)
*   **Type / Scope:** Statische Bedien-Web-UI (Vanilla-JS, `fetch`-Polling alle $250\,\text{ms}$).
*   **Proposed Changes:** Eingabefelder für Session-Token, `operator`, `target_color` (`white`/`grey`/`green`/`black`), optional `target_id` und `calibration_ref_id`; Live-Anzeige ($\Delta d_{\text{IFM}}$, Strahlstärke, $T/p/RH/n_{\text{air}}$, Tischposition, Zustand/Fehlerursache); visuelle Sperrwarnung nach 3 fehlgeschlagenen Polls; Pre-Run-Checkliste mit clientseitigem $15\,\text{min}$-Aufwärm-Timer + Bestätigungs-Checkbox (`checklist_confirmed: true`, kein harter 15-min-Server-Lock nach Neustart); manuelle Verfahr-/Null-Buttons; Schrittlisten-Editor/-Runner (`Scan-ID`, `Schritt wiederholen`, `Neuer Lauf / Reset`); permanent sichtbarer roter Stopp-Button (`Esc` nur bei nicht fokussiertem Eingabefeld; kein `Space`-Hotkey).

##### 12. `07_Interferometer_Pruefstrecke/bridge/tests/test_controller_and_api.py` (Create)
*   **Type / Scope:** Automatisierte Unit- und HTTP-Integrationstests gegen `MockBackend`.
*   **Proposed Changes:** Prüft `ciddor.py` gegen Ciddor-(1996)-Referenzwerte ($\Delta n < 0{,}01\,\text{ppm}$ und $\approx 272\,\text{ppm}$ / ca. $2{,}17\,\text{mm}$ bei Normluft), `BEAM_LOST`-Latch (in aktiver Sequenz vs. erlaubt in `IDLE`), `ESTOP_TRIGGERED` inkl. $< 100\,\text{ms}$-Auslösung bei blockiertem Mock-DLL-Call, `LIMIT_HIT`, `COMM_ERROR`, `move_timeout_s`, `SETTLING`-Timeout, `soft_limits_mm`- und `min_tls_distance_mm`-Ablehnung (`400`), `INVALID`-Drift mit `retry-step`, `reset` (`COMPLETED -> IDLE`), Bearer-Token-Prüfung (`401`), 3-Punkt-E2E-Ablauf über `ThreadingHTTPServer` + `urllib` sowie unveränderliche CSV-/JSON-Ausgabe inkl. `ABORTED`-Leerspalten.

#### Checkpoint 2 – Phase 1: `analysis/` & synthetische Verifikation

##### 13. `07_Interferometer_Pruefstrecke/analysis/pyproject.toml` (Create)
*   **Type / Scope:** Eigenständige Auswerte-Umgebung (`uv`, `requires-python = ">=3.11"`).
*   **Proposed Changes:** Definiert `[tool.uv] package = false`, Laufzeitabhängigkeiten `numpy`, `scipy`, `xlrd`, `dev`-Extras `pytest`, `ruff` sowie `[tool.pytest.ini_options] pythonpath = ["."]`.

##### 14. `07_Interferometer_Pruefstrecke/analysis/prepare_jag3d_track.py` (Create)
*   **Type / Scope:** Parametrisierter JAG3D-Import-Konverter (abgeleitet von `06_Netzmessung/Übung_Lasertracker_Netzmessung/prepare_jag3d.py`, ohne das Übungsskript zu verändern).
*   **Proposed Changes:** Nimmt `--composite-xls`, `--pt-out`, `--datum-prefix` und `--out-dir` per CLI entgegen und erzeugt die JAG3D-Importdateien (`Standpunkte.txt`, `Datumspunkte.txt`, `Neupunkte.txt`, `Richtungen_*.txt`, `Strecken.txt`, `Zenitwinkel.txt`) in geodätischer Reihenfolge `(Name, y [m], x [m], z [m])`.

##### 15. `07_Interferometer_Pruefstrecke/analysis/tracker_network.py` (Create)
*   **Type / Scope:** Nachgelagerte Schienen-, Abbe- & Tafel-Auswertung aus JAG3D-HTML-Bericht + TLS-Kugelzentren.
*   **Proposed Changes:**
    *   *CLI:* `python tracker_network.py --jag3d-html <path> --tls-spheres <path> --tilt-offsets-json <path> --abbe-hy <mm> --abbe-hz <mm> --ref-id <id> --out <path>`.
    *   *Eingaben & Achsenkonvention:* Parst den JAG3D-HTML-Bericht per Stdlib `html.parser` (Tabellen `Punktnummer | ... | Rechts y [m] | Hoch x [m] | Höhe z [m] | σ_y [mm] | σ_x [mm] | σ_z [mm]` plus `f`, `s_0`, `v^T P v`) und konvertiert explizit geodätisch $\rightarrow$ rechtshändig kartesisch in `mm` (`X_mm = x_m * 1000`, `Y_mm = y_m * 1000`, `Z_mm = z_m * 1000`, `sigma_X = sigma_x`, `sigma_Y = sigma_y`, `sigma_Z = sigma_z`). Liest korrespondierende TLS-Kugelzentren aus `<data_dir>/raw/tracker/<calibration_ref_id>/tls_spheres.csv` (`sphere_id,X_mm,Y_mm,Z_mm`, Komma-separiert im lokalen TLS-System).
    *   *JAG3D-Punktnamen-Konvention:* `SPH_<id>` (Referenzkugeln, übereinstimmend mit `sphere_id`), `RAIL_FWD_<idx>` / `RAIL_BWD_<idx>` (zentraler Schienen-SMR), `TILT_S<idx>_C` / `_Y` / `_Z` (Stützstellen-Zentrum + orthogonale Offset-SMRs mit Hebelarmen aus `--tilt-offsets-json`; lineare Interpolation von $\theta_y(x), \theta_z(x)$ zwischen Stützstellen), `IFM_START` / `IFM_END` ($\vec{v}_{\text{IFM}}$), `HOME_REP_<01..10>`, `MOUNT_REP_<01..05>`, `TGT_<color>_<idx>` (`white|grey|green|black`).
    *   *Output-Schema (`<data_dir>/processed/calibration/<calibration_ref_id>.json`, alle Längen `mm`, Winkel `rad`):* `calibration_ref_id`, `jag3d_diagnostics` (`{"dof_f": int, "s0": float, "vtpv": float, "u_tracker_mean_mm": float}`), `tls_registration` (`{"origin_mm": [3], "R_tls_to_tracker": [[3x3]], "rmse_mm": float, "u_reg_mm": float}`), `v_rail_unit` (`[3]`), `v_ifm_unit` (`[3]`), `cosine_factor` (`float`), `abbe_offset_mm` (`{"hy": float, "hz": float}`), `tilt_stations` (`[{"x_mm", "theta_y_rad", "theta_z_rad"}]`), `repeatability` (`{"home_std_mm", "mount_std_mm", "backlash_mm"}`), `target_planes` (`{<color>: {"point_mm": [3], "normal_unit": [3], "u_flat_rms_mm": float}}`, Normale stets Richtung TLS orientiert).

##### 16. `07_Interferometer_Pruefstrecke/analysis/tls_comparison.py` (Create)
*   **Type / Scope:** TLS-Vergleichsrechnung & GUM-Unsicherheitsbudget (Phase 3/4).
*   **Proposed Changes:**
    *   *CLI:* `python tls_comparison.py --run-dir <path> --calib <path> --tls-dir <path> --tls-unit m|mm --out-dir <path>` (Default `--tls-unit m`, intern Umrechnung auf `mm`).
    *   *Eingaben:* `sequence.csv` + `metadata.json` (filtert auf letzten `step_status == "OK"` je `step_idx`), `<calibration_ref_id>.json` sowie CloudCompare-XYZI-CSVs unter `<tls_dir>/<scan_id>_<target_id>.csv` (erkennt Komma/Semikolon und optionalen `//`-Header wie `//X,Y,Z,Intensity`).
    *   *Geometrie- & GUM-Gleichungen:* Kosinuskorrigierte Schlittenverschiebung `delta_d_rail_mm = s_dir * delta_d_ifm_mm / dot(v_ifm_unit, v_rail_unit)`; Schwerpunkt-Zielstrahl-Durchstoßpunkt auf ROI-Best-Fit-Ebene ($d_{\text{TLS}}$) vs. um `delta_d_rail_mm` entlang `v_rail_unit` verschobene mittlere Best-Fit-Tafelebene ($d_{\text{ref}}(x_i)$). Varianzsummen ($k=2$): $u_{\text{rel}}^2 = u_{\text{IFM}}^2 + u_{\text{Abbe}}^2 + u_{\text{cos}}^2 + u_{\text{air}}^2 + \sigma_{\text{settle}}^2$ und $u_{\text{abs}}^2 = u_{\text{rel}}^2 + u_{\text{tracker}}^2 + u_{\text{reg}}^2 + u_{\text{flat}, k}^2 + u_{\text{mount}}^2 + u_{\text{home}}^2$ (mit konfigurierbaren Typ-B-Standardunsicherheiten, Default: $u_{\text{IFM}} = 0{,}001\,\text{mm} + 0{,}5\,\text{ppm} \cdot L$, $u_{\text{air}}$ aus $\Delta T = 0{,}5\,\text{K}, \Delta p = 1\,\text{hPa}, \Delta RH = 5\,\%$).
    *   *Outputs:* `<out_dir>/comparison_steps.csv` (`step_idx`, `scan_id`, `target_color`, `d_tls_mm`, `d_tls_mean_radial_mm`, `d_ref_mm`, `diff_abs_mm`, `delta_tls_mm`, `delta_ref_mm`, `diff_rel_mm`, `mean_intensity`, `u_rel_k2_mm`, `u_abs_k2_mm`) und `<out_dir>/summary_gum.json`.

##### 17. `07_Interferometer_Pruefstrecke/analysis/tests/test_analysis_synthetic.py` (Create)
*   **Type / Scope:** Verifikation der Geometrie-, JAG3D-Parser- und GUM-Rechnungen.
*   **Proposed Changes:** Testet `tracker_network.py` und `tls_comparison.py` an einem synthetischen JAG3D-HTML-Report (inkl. geodätischer `y, x, z`-Vertauschung), `tls_spheres.csv` und XYZI-CSVs (inkl. `//`-Header und `--tls-unit m`) mit bekannten Sollfehlern (Toleranz ohne Rauschen: $< 10^{-4}\,\text{mm}$ für Strecken/Offsets und $< 10^{-6}\,\text{rad}$ für Orientierung/Kippwinkel).

#### Checkpoint 3 – Phase 1/2: Hardware-Adapter & Labor-Integration (nach `OQ1`–`OQ3`)

##### 18. `07_Interferometer_Pruefstrecke/bridge/src/ifm_bridge/e1735a.py` (Create)
*   **Type / Scope:** `ctypes`-Wrapper für das Interferometer-USB-Modul (+ ggf. kombinierte Klima-Auslesung gemäß `OQ2`).
*   **Proposed Changes:** Kapselt eine gemeinsame `E1735ASession`-Instanz mit genau einem `IFM-Lock`, über die sowohl `InterferometerBackend` als auch (falls `OQ2` integrierte Sensoren in derselben DLL ergibt) `EnvironmentBackend` sicher zugreifen; bei separatem seriellen Klimasensor wird `EnvironmentBackend` über einen eigenen Port gelesen. Prüft DLL-Bitness gegen `struct.calcsize("P") * 8`, bindet die in Phase 0 bestätigten C-Exports (Arbeitshypothese aus `MSLNZ/Trolley-Control`: `Initialize`, `Reset`, `GetAxisPosition`, `GetBeamStrength`, `GetStatusFlags`), ruft `ciddor.py` zur Streckenkorrektur nur bei `not dll_returns_compensated_air` auf und nutzt das zentrale Logging aus `storage.py`.

##### 19. `07_Interferometer_Pruefstrecke/bridge/src/ifm_bridge/demag_serial.py` (Create)
*   **Type / Scope:** Serieller Treiber für `DeMag LKS V2` über `pyserial`.
*   **Proposed Changes:** Implementiert Framing, Prüfsummen, Positionsabfrage und prioritäres `emergency_stop()` mit eigenem `Stage-Serial-Lock` sowie `timeout = write_timeout = serial_timeout_ms / 1000.0` ($\le 0{,}05\,\text{s}$), damit laufende I/O-Aufrufe keinen STOP blockieren. Nutzt das zentrale Logging aus `storage.py`.

### Verification Plan

*   **Checkpoint 1 – Bridge-Linting & Off-Lab-Tests:** `uv run ruff check` (auf Win11-Entwicklungsrechnern mit `target-version = "py38"`) sowie `pytest -v` in `bridge/` (via `uv run pytest -v` auf Win11 bzw. Offline-`pytest < 8.4` im Python-3.8-Env auf Win7); alle Ciddor-, Controller-, Safety-, Bearer-Token-, Watchdog-, Retry-, Reset-, Storage- und HTTP-E2E-Tests grün.
*   **Checkpoint 2 – Analysis-Linting & Tests:** `uv run ruff check` und `uv run pytest -v` in `analysis/` (synthetische JAG3D-HTML-, 6-DOF-Registrierungs-, Kosinus-, Abbe- und GUM-Tests innerhalb $< 10^{-4}\,\text{mm}$ / $< 10^{-6}\,\text{rad}$ grün).
*   **Phase-0-Inventur im Labor:** System-Image gesichert; Ausführung von portablem `Dependencies.exe` (optional `dumpbin /headers /exports E1735A.dll`) und `python -m serial.tools.list_ports -v`; Befunde (`OQ1`–`OQ4`, Win7-SP1/UCRT-Status, OS-Pfad-Entscheidung Pfad A vs. Pfad B) in `docs/phase0_inventory_checklist.md` protokolliert.
*   **Checkpoint 3 – Hardware-in-the-Loop (HIL) im Labor (Phase 2):**
    *   *Interferometer-Abgleich:* 5 reproduzierbare Relativfahrwege zwischen definierten mechanischen Referenz-/Anschlagpunkten über $0\text{–}7{,}8\,\text{m}$ (`soft_limits_mm`) bei Klimaschwankung $< 0{,}2\,\text{K}$ zeigen $< 1\,\mu\text{m}$ Abweichung zur originalen Keysight-Anzeige (Nachweis ohne Doppelkompensation).
    *   *Sicherheits-Tests:* Manuelle Strahlunterbrechung während aktiver Sequenz löst `FAULT_LATCHED` (`BEAM_LOST`) aus; Software-Stopp-Button/`Esc` erreicht in Bahnmitte ($\approx 4\,\text{m}$) eine Auslösezeit $< 100\,\text{ms}$ (HTTP-Eingang bis Abschluss des seriellen Schreibaufrufs) und führt zu verifiziertem physischem Stillstand; Eingabe von Leerzeichen in `Scan-ID` oder Tab-Wechsel während der Fahrt löst keinen Stopp aus; Betätigung des physischen Hardware-Not-Aus stoppt den Antrieb sofort und lässt nachfolgende Software-Fahrbefehle wirkungslos.
    *   *Phase-2-Kalibriernachweis (`tracker_network.py`):* JAG3D-Ausgleichung + `tracker_network.py` erzeugen `<calibration_ref_id>.json` mit dokumentierten Teilunsicherheiten ($u_{\text{tracker}}, u_{\text{reg}}, u_{\text{flat}, k}, u_{\text{mount}}, u_{\text{home}}$, 2D-Abbe-Budget).
*   **Phase 3/4 – Gesamtnachweis (`tls_comparison.py`):** Verarbeitung realer `sequence.csv` + CloudCompare-XYZI-CSVs liefert `comparison_steps.csv` und `summary_gum.json` mit vollständig bilanziertem GUM-Budget ($k=2$, Zielwerte $U_{\text{rel}} \le 0{,}05\,\text{mm}$ und vorläufiges Budget-Ziel $U_{\text{abs}} \le 0{,}25\,\text{mm}$).

--------------------------------------------------------------------------------

*Drafted with EGM*
