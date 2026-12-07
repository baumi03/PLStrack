# Projektregeln – PLStrack (`07_Interferometer_Pruefstrecke`)

- **Aktives Git-Repository:** Dieser Ordner ist direkt das Git-Repo (`https://github.com/baumi03/LK5Control`, Branch `main`).
- **Nur Desktop-Applikation relevant:** Alle Änderungen werden in `source/` umgesetzt, per `source\.venv\Scripts\python.exe -m pytest` geprüft und anschließend über `source\build_exe.ps1` in `PLStrack\PLStrack.exe` neu gebaut, damit die Desktop-Version stets aktuell bleibt.
- **Git-Workflow:** Nach abgeschlossenen Code-/App-Änderungen sauber committen und auf `origin/main` pushen (sofern nicht anders gewünscht).
- **Daten & Ausschlüsse:** Rohdaten unter `measurements/` niemals überschreiben; das lokale Archiv `win7-lab-pc/` sowie `.venv*` und `logs/` bleiben über `.gitignore` ausgeschlossen.
