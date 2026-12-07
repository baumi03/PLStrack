# PLStrack – PLS-Prüfstrecken-Automation

Steuerungs-, Sicherheits- und Protokollierungs-Bridge (`ifm_bridge`) für das HeNe-Laserinterferometer (**HP/Agilent/Keysight 5519A** mit USB-Messmodul und Klimasensorik) und den motorisierten $8\,\text{m}$-Schiebemesstisch (**DeMag LKS V2**) sowie Dokumentation für die Lasertracker-Kalibrierung und TLS-Nahbereichsprüfstrecke.

> Weiterführende Architektur- und Messspezifikation: [interferometer_stage_tls_test_track.md](docs/designs/interferometer_stage_tls_test_track.md)

---

## Projektstruktur & Team-Aufteilung (8 Kalenderwochen / ca. 5–6 Netto-Arbeitswochen)

| Verantwortungsbereich | Kernaufgaben | Relevante Artefakte |
| :--- | :--- | :--- |
| **1. Hardware / REA** | Phase-0-Bestandsaufnahme, Win7-Image & Backup, USB/DLL-Inspektion (`OQ1`–`OQ3`), Wire-First-Mitschnitt & gezielte REA-Analyse von `DeMag LKS V2` | [phase0_inventory_checklist.md](docs/phase0_inventory_checklist.md), [wire_protocol_demag.md](docs/wire_protocol_demag.md) |
| **2. Bridge / Web-UI** | `ifm_bridge` (HAL, Ciddor-1996-Brechungsindex, Lock-getrennter Controller, Synchron-HTTP-Server, nicht überschreibbare Ablage, Browser-UI) | `bridge/` |
| **3. Mechanik / Lasertracker** | Abbe-minimierte Wechselhalterung (Holztafeln weiß, grau, grün, schwarz), Magnetnest-Netz, JAG3D-Ausgleichung, Stützstellen für Nicken/Gieren & Tafelebenen | `data/raw/tracker/`, `analysis/` (Checkpoint 2) |
| **4. TLS-Kampagne / Auswertung** | Nahbereichsscans ($\ge d_{\min}$), CloudCompare-ROI-Zuschnitt (`XYZI`), Vergleichsrechnung & GUM-Unsicherheitsbudget ($k = 2$) | `data/raw/runs/`, `analysis/` (Checkpoint 2) |

---

## Verbindliches $8\,\text{m}$-Sicherheitsprotokoll

1. **Primäre Sicherheitsinstanz:** Der physische **Hardware-Not-Aus** am Antrieb muss vor jeder Software-Fahrt getestet sein und während aller Fahrten in Griffweite bleiben.
2. **Endschalter-Autonomie (`OQ3`):** Vor dem ersten automatisierten Fahrbefehl ist nachzuweisen, ob die Endschalter autonom im Motor-Controller greifen. Falls nicht: ausschließlich unter permanenter Sichtaufsicht fahren.
3. **Verbindlicher Bahnmitte-Stopp-Test ($\approx 2{,}2\,\text{m}$):** Vor der ersten vollständigen $0\text{–}4{,}5\,\text{m}$-Sequenz muss der Software-STOP (roter `STOP`-Knopf) in Bahnmitte ($\approx 2{,}2\,\text{m}$) bei ausreichend Bremsreserve verifiziert werden (Ziel-Auslösezeit $< 100\,\text{ms}$ ab HTTP-Eingang bis Abschluss des seriellen Schreibaufrufs).
4. **Software-Soft-Limits:** Der nutzbare Verfahrbereich ist auf **$0{,}0\text{–}4{,}5\,\text{m}$** (`soft_limits_mm: [0.0, 4500.0]`) begrenzt. Das ist die Grenze des Tisches.
5. **Aufwärmzeit & Strahlverlust-Sperre:** Der 5519A-HeNe-Laser benötigt mindestens **$15\,\text{min}$ Aufwärmzeit** (Pre-Run-Checkliste). Jeder Strahlverlust während einer aktiven Messreihe rastet `FAULT_LATCHED` (`BEAM_LOST`) ein und stoppt den Antrieb sofort. In `IDLE` bleibt manuelles Freifahren (`Home` / `Jog` / `Move`) ohne Strahl möglich; Nullung und Sequenzstart sind ohne gültigen Strahl gesperrt.
6. **Kein Stopp per Tastatur:** Weder `Esc` noch die Leertaste lösen einen Stopp aus. Den `STOP`-Knopf oder den Hardware-Not-Aus benutzen.
7. **Automatische Scans:** Vor jeder automatischen Messreihe und vor jedem Fortsetzen nach einer Pause bestätigen, dass die Kabel am drehenden Scankopf frei sind. Während der Reihe bleibt eine Person im Raum. PLS- und Kopierfehler pausieren die Reihe, alle anderen Fehler beenden sie.
8. **Scankopf ausrichten und Zeitplan:** Unter *PLS-Einstellungen → Manuelle Steuerung* dreht PLStrack den Scankopf horizontal (Kabel bestätigen, dann *Motor initialisieren*; dabei dreht sich der Kopf). Unter *Automatisierte Messreihe* lassen sich Messreihen mit Startzeit, Wiederholung und Gesamtdauer planen. STOP, Abbruch und Fehler beenden den Zeitplan. Verpasste Termine werden ausgelassen und nicht nachgeholt. Beides läuft derzeit nur mit dem simulierten PLS.
9. **Verbindungen einstellen:** Ein Klick auf *Interferometer*, *Schlitten* oder *PLS* oben links öffnet die Einstellungen des Geräts (z. B. COM-Port des Schlittens, Mock-Modus). Die Klima-Quelle öffnet sich über das Feld neben *RH*. Nach Änderungen an Interferometer, Schlitten oder Klima werden alle Geräte neu verbunden: neu referenzieren und nullen. Der PLS wird im selben Dialog verbunden und getrennt, die anderen Geräte bleiben dabei verbunden. Den Standort des PLS (Messpfeiler P1 bis P9) in der Grafik ziehen oder unter *PLS-Einstellungen → Manuelle Steuerung* wählen; er wird mit jeder Messreihe gespeichert.

---

## Schnellstart (`PLStrack`)

### Standalone-Desktop-App (`PLStrack`, 32-Bit x86 für Windows 11)

Das fertige 32-Bit-Bundle liegt unter `PLStrack/` (`PLStrack.exe` inkl. `E1735A.DLL`, `E1735ACORE.DLL`, `config.json` und `Start_Mock.bat`) und wird bei Bedarf über `Quellcode/build_exe.ps1` neu gebaut:

*   **Hardware-Betrieb (Pfad A – Win11-Laptop mit Adapterkabel):** `PLStrack.exe` direkt starten. Vorher in `PLStrack/config.json` prüfen, ob `serial_port` auf den tatsächlichen COM-Port des USB-RS232-Adapterkabels zeigt (im Geräte-Manager prüfen, häufig `COM3`/`COM4` statt `COM1`).
*   **Mock-/Simulationstest:** `Start_Mock.bat` (oder `PLStrack.exe --mock`) starten.

### Entwicklungs- & CLI-Start (`uv`)

Voraussetzung auf Windows 11: installiertes [`uv`](https://docs.astral.sh/uv/).

```bash
cd Quellcode
uv sync --extra dev
uv run python -m ifm_bridge --config config.json --mock
```

Beim Start gibt die Bridge die gebundene URL (Standard: `http://127.0.0.1:8765/`) sowie einen zufälligen **Start-Session-Token** auf der Konsole aus:

*   Web-UI im Browser öffnen und den Session-Token oben im Feld **Session-Token** eintragen (`Authorization: Bearer <token>` schützt `/api/status` und alle schreibenden `POST`-Endpunkte gegen unbefugte LAN-Zugriffe und CSRF).
*   `GET /api/health` und die statische Web-UI sind ohne Token erreichbar; `/api/health` gibt keinen Token aus.

### Linting & automatisierte Tests

```bash
cd Quellcode
uv run ruff check src tests
uv run pytest -v
```

`ruff` prüft mit `target-version = "py38"`, damit derselbe Code nach Phase 0 ohne Anpassung sowohl auf Windows 11 (`uv`, **Pfad A**) als auch auf Windows 7 (**Pfad B**, `Python 3.8` 32-Bit über Offline-`pip` + `pyserial`, Tests mit `pytest<8.4`) lauffähig bleibt.

---

## Labor-Workflow (Phase 0 bis Phase 4)

1. **Phase 0 (Bestandsaufnahme):** Win7-System-Image sichern, [phase0_inventory_checklist.md](docs/phase0_inventory_checklist.md) abarbeiten, Win11-Treiber-/HVCI-Test durchführen und verbindlich zwischen **Pfad A (Win11-Host)** und **Pfad B (Win7-Bridge + Win11-Browser im Labor-LAN)** entscheiden.
2. **Phase 1 (Protokoll & Mock-Abnahme):** COM-/USB-Mitschnitte und gezielte REA-Analyse von `DeMag LKS V2` in [wire_protocol_demag.md](docs/wire_protocol_demag.md) festhalten (Woche-2-Gate beachten).
3. **Phase 2 (HIL & Lasertracker-Netz):** `< 1 µm`-Interferometer-Abgleich gegen die Original-Keysight-Anzeige an reproduzierbaren Relativfahrwegen; Lasertracker-Messung von Schiene, Stützstellen-Kippwinkeln (Nicken/Gieren), 6-DOF-TLS-Referenzkugeln und mittleren Tafelebenen inkl. Ausgleichung in **JAG3D** (HTML-Bericht + Kugelzentren `tls_spheres.csv`).
4. **Phase 3 & 4 (TLS-Kampagne & Auswertung):** Halbautomatische Messreihen mit Pre-/Post-Scan-Protokollierung in nicht überschreibbaren Ordnern unter `data/raw/runs/<YYYYMMDD_HHMMSS>_<target_color>/` (`sequence.csv`, `metadata.json`). Freistellen der Zieltafel-Ausschnitte in **CloudCompare** als 4-spaltige XYZI-CSV (`X,Y,Z,Intensity`) für die nachgelagerte Geometrie- und GUM-Auswertung (`analysis/`).
