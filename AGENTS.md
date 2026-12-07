# Projektregeln – LK5 Control (`07_Interferometer_Pruefstrecke`)

- **Aktives Git-Repository:** Dieser Ordner ist direkt das Git-Repo (`https://github.com/baumi03/LK5Control`, Branch `main`).
- **Nur Desktop-Applikation relevant:** Alle Änderungen werden in `Quellcode/` umgesetzt, per `Quellcode\.venv\Scripts\python.exe -m pytest` geprüft und anschließend über `Quellcode\build_exe.ps1` in `LK5_Control\LK5Control.exe` neu gebaut, damit die Desktop-Version stets aktuell bleibt.
- **Git-Workflow:** Nach abgeschlossenen Code-/App-Änderungen sauber committen und auf `origin/main` pushen (sofern nicht anders gewünscht).
- **Daten & Ausschlüsse:** Rohdaten unter `Messdaten/` niemals überschreiben; das lokale Archiv `win7-labor-pc/` sowie `.venv*` und `logs/` bleiben über `.gitignore` ausgeschlossen.
