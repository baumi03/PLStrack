# Changelog

Alle nennenswerten Änderungen an PLStrack. Versionsnummern folgen [Semantic Versioning](https://semver.org/lang/de/); die Version steht nur in `source/src/ifm_bridge/__init__.py`.

## [Unveröffentlicht]

### Geändert
- Die Oberflächen-Einstellungen heißen im `localStorage` jetzt `plstrack_…` statt `lk5_…`. Werte aus 0.1.0 werden beim ersten Start übernommen.

## [0.1.0] – 2026-12-09

Erste Version.

### Funktionen
- Desktop-Anwendung (Windows, 32 Bit) mit lokaler Weboberfläche für die PLS-Prüfstrecke.
- Laserinterferometer HP/Agilent/Keysight 5519A über E1735A (USB) mit Luftkorrektur nach Ciddor; Klima statisch oder über W&T-Sensor.
- Phytron-Motorschlitten über RS-232: Referenzfahrt, Jog, Zielfahrt, Soft-Limits 0–4,5 m, STOP.
- Messreihen mit Beruhigungs- und Driftkontrolle, Speicherung als `metadata.json` und `sequence.csv` (jede Zeile sofort auf die Platte).
- Automatische Messreihen mit Profillaserscanner (PLS), Pause/Fortsetzen, Zeitplan und Ausrichten des Scankopfs.
- Standort des PLS auf den Messpfeilern P1–P9 mit Abstandsprüfung.
- Nullstellung prüfen: wiederholte Referenzfahrten mit Auswertung (Mittel, Standardabweichung, Spannweite).
- Projekte, manuelle Messungen, Mock-Modus für alle Geräte.
- Softwareversion im Fenstertitel sowie in `metadata.json` und in der Zusammenfassung der Nullpunktprüfung.
- Theme, Layout, UI-Skalierung und Lautstärke bleiben über Neustarts erhalten (`%APPDATA%\PLStrack\webview`).

### Bekannte Einschränkungen
- Der PLS läuft nur simuliert; eine echte Ansteuerung fehlt noch.
- Die Keysight-DLLs `E1735A.DLL` und `E1735ACORE.DLL` werden nicht mitgeliefert und müssen aus der Treiberinstallation kopiert werden.
- Die EXE ist nicht signiert; Windows SmartScreen warnt beim ersten Start.
