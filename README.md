# PLStrack – PLS-Prüfstrecken-Automation

Windows-Anwendung für die PLS-Prüfstrecke. Sie steuert den Motorschlitten, liest das Laserinterferometer (HP/Agilent/Keysight 5519A mit E1735A) und führt Messreihen mit einem Profillaserscanner (PLS) durch. Die PLS-Ansteuerung läuft derzeit nur simuliert.

| Ordner | Inhalt |
| :--- | :--- |
| `source/` | Quellcode, Tests und Build-Skript |
| `build/` | Fertige Anwendung: `PLStrack.exe`, `config.json`, `Start_Mock.bat` (die Keysight-DLLs legt jeder selbst dazu, siehe unten) |

Messdaten liegen außerhalb des Repositorys im Nachbarordner `measurements/` (`data_dir` in `config.json`).

---

## Verbindliches $8\,\text{m}$-Sicherheitsprotokoll

1. **Primäre Sicherheitsinstanz:** Der physische **Hardware-Not-Aus** am Antrieb muss vor jeder Software-Fahrt getestet sein und während aller Fahrten in Griffweite bleiben.
2. **Endschalter-Autonomie (`OQ3`):** Vor dem ersten automatisierten Fahrbefehl ist nachzuweisen, ob die Endschalter autonom im Motor-Controller greifen. Falls nicht: ausschließlich unter permanenter Sichtaufsicht fahren.
3. **Verbindlicher Bahnmitte-Stopp-Test ($\approx 2{,}2\,\text{m}$):** Vor der ersten vollständigen $0\text{–}4{,}5\,\text{m}$-Sequenz muss der Software-STOP (roter `STOP`-Knopf) in Bahnmitte ($\approx 2{,}2\,\text{m}$) bei ausreichend Bremsreserve verifiziert werden (Ziel-Auslösezeit $< 100\,\text{ms}$ ab HTTP-Eingang bis Abschluss des seriellen Schreibaufrufs).
4. **Software-Soft-Limits:** Der nutzbare Verfahrbereich ist auf **$0{,}0\text{–}4{,}5\,\text{m}$** (`soft_limits_mm: [0.0, 4500.0]`) begrenzt. Das ist die Grenze des Tisches.
5. **Aufwärmzeit & Strahlverlust-Sperre:** Der 5519A-HeNe-Laser benötigt mindestens **$15\,\text{min}$ Aufwärmzeit** (Pre-Run-Checkliste). Jeder Strahlverlust während einer aktiven Messreihe rastet `FAULT_LATCHED` (`BEAM_LOST`) ein und stoppt den Antrieb sofort. In `IDLE` bleibt manuelles Freifahren (`Home` / `Jog` / `Move`) ohne Strahl möglich; Nullung und Sequenzstart sind ohne gültigen Strahl gesperrt.
6. **Kein Stopp per Tastatur:** Weder `Esc` noch die Leertaste lösen einen Stopp aus. Den `STOP`-Knopf oder den Hardware-Not-Aus benutzen.
7. **Automatische Scans:** Vor jeder automatischen Messreihe und vor jedem Fortsetzen nach einer Pause bestätigen, dass die Kabel am drehenden Scankopf frei sind. Während der Reihe bleibt eine Person im Raum. PLS- und Kopierfehler pausieren die Reihe, alle anderen Fehler beenden sie.
8. **Scankopf ausrichten und Zeitplan:** Unter *PLS-Einstellungen → Manuelle Steuerung* dreht PLStrack den Scankopf horizontal (zuerst *Motor initialisieren*; dabei dreht sich der Kopf). Unter *Automatisierte Messreihe* lassen sich Messreihen mit Startzeit, Wiederholung und Gesamtdauer planen. STOP, Abbruch und Fehler beenden den Zeitplan. Verpasste Termine werden ausgelassen und nicht nachgeholt. Beides läuft derzeit nur mit dem simulierten PLS.
9. **Verbindungen einstellen:** Ein Klick auf *Interferometer*, *Schlitten* oder *PLS* oben links öffnet die Einstellungen des Geräts (z. B. COM-Port des Schlittens, Mock-Modus). Die Klima-Quelle öffnet sich über das Feld neben *RH*. Nach Änderungen an Interferometer, Schlitten oder Klima werden alle Geräte neu verbunden: neu referenzieren und nullen. Der PLS wird im selben Dialog verbunden und getrennt, die anderen Geräte bleiben dabei verbunden. Den Standort des PLS (Messpfeiler P1 bis P9) in der Grafik ziehen oder unter *PLS-Einstellungen → Manuelle Steuerung* wählen; er wird mit jeder Messreihe gespeichert.
10. **Nullstellung prüfen:** Unter *Motorschlitteneinstellungen → Nullstellung prüfen* fährt PLStrack den Schlitten mehrmals (1 bis 50) auf eine Startposition und wieder in die Referenzfahrt. Das Interferometer misst nach jeder Referenzfahrt die Abweichung zur ersten (Mittel, Standardabweichung, Spannweite in µm). Der Strahl muss am Nullpunkt und an der Startposition gültig sein; ein Strahlverlust rastet `BEAM_LOST` ein. STOP oder *Abbrechen* beenden die Prüfung, die bis dahin gefahrenen Fahrten bleiben gespeichert. Ergebnis: `raw/homing/homing_check_<Zeit>.csv` und `.json` im aktiven Projekt.

---

## Schnellstart (`PLStrack`)

### Standalone-Desktop-App (`PLStrack`, 32-Bit x86 für Windows 11)

Das fertige 32-Bit-Bundle liegt unter `build/` (`PLStrack.exe`, `config.json` und `Start_Mock.bat`) und wird bei Bedarf über `source/build_exe.ps1` neu gebaut.

#### Keysight-DLLs für das Interferometer

Für den Hardware-Betrieb des Interferometers braucht `PLStrack.exe` die 32-Bit-Treiber `E1735A.DLL` und `E1735ACORE.DLL` von Keysight im selben Ordner. Sie stehen unter Keysights Software-Lizenz (EULA), die nur die interne Nutzung erlaubt und keine Weitergabe vorsieht. Deshalb sind sie **nicht** in diesem Repository und nicht im Release-Zip enthalten:

1. Die kostenlose Software [E1733A Dimensional Metrology Software (5530 Series)](https://www.keysight.com/us/en/lib/software-detail/computer-software/e1733a-dimensional-metrology-software-5530-series-2957808.html) bei Keysight herunterladen und installieren.
2. Aus dem Installationsordner (z. B. `C:\Program Files (x86)\Agilent Technologies\E1733A`) `E1735A.dll` und `E1735ACore.dll` neben `PLStrack.exe` kopieren.

Liegen die DLLs schon lokal in `build/`, bleiben sie dort: `.gitignore` schließt sie aus, sie werden also weder committet noch beim Neubau gelöscht. Mock-Modus, Schlitten und Klimasensor laufen auch ohne DLLs.

#### Starten


*   **Hardware-Betrieb (Pfad A – Win11-Laptop mit Adapterkabel):** `PLStrack.exe` direkt starten. Vorher in `build/config.json` prüfen, ob `serial_port` auf den tatsächlichen COM-Port des USB-RS232-Adapterkabels zeigt (im Geräte-Manager prüfen, häufig `COM3`/`COM4` statt `COM1`).
*   **Mock-/Simulationstest:** `Start_Mock.bat` (oder `PLStrack.exe --mock`) starten.

### Entwicklungs- & CLI-Start (`uv`)

Voraussetzung auf Windows 11: installiertes [`uv`](https://docs.astral.sh/uv/).

```bash
cd source
uv sync --extra dev
uv run python -m ifm_bridge --config config.json --mock
```

Beim Start gibt die Bridge die gebundene URL (Standard: `http://127.0.0.1:8765/`) sowie einen zufälligen **Start-Session-Token** auf der Konsole aus:

*   Web-UI im Browser öffnen und den Session-Token oben im Feld **Session-Token** eintragen (`Authorization: Bearer <token>` schützt `/api/status` und alle schreibenden `POST`-Endpunkte gegen unbefugte LAN-Zugriffe und CSRF).
*   `GET /api/health` und die statische Web-UI sind ohne Token erreichbar; `/api/health` gibt keinen Token aus.

### Linting & automatisierte Tests

```bash
cd source
uv run ruff check src tests
uv run pytest -v
```

`ruff` prüft mit `target-version = "py38"`, damit derselbe Code nach Phase 0 ohne Anpassung sowohl auf Windows 11 (`uv`, **Pfad A**) als auch auf Windows 7 (**Pfad B**, `Python 3.8` 32-Bit über Offline-`pip` + `pyserial`, Tests mit `pytest<8.4`) lauffähig bleibt.

---

## Lizenz

PLStrack steht unter der [MIT-Lizenz](LICENSE): Nutzen, Ändern und Weitergeben sind frei, ohne Gewährleistung und Haftung. Die Verantwortung für den sicheren Betrieb der Prüfstrecke (siehe Sicherheitsprotokoll oben) liegt beim Betreiber.

Die Keysight-Treiber `E1735A.DLL` und `E1735ACORE.DLL` gehören Keysight, fallen nicht unter diese Lizenz und werden nicht mitgeliefert.
