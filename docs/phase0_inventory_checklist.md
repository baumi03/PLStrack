# Phase-0-Bestandsaufnahme & Hardware-Checkliste (Tage 1–3)

*   **Datum / Uhrzeit:** `2026-12-01` (Snapshot & REA) / Update `2026-12-02` (Adapterkabel & `LK5 Control` x86-Bundle bereit)
*   **Durchgeführt von:** Pascal Baumann (Snapshot + statische REA-Analyse)
*   **Ziel:** Zerstörungsfreie Bestandsaufnahme des produktiven Windows-7-Labor-PCs (`GV-C-LK5`), Überprüfung der Windows-11-Kompatibilität sowie verbindliche Klärung von **`OQ1`–`OQ4`** und der OS-Pfad-Entscheidung (**Pfad A** vs. **Pfad B**).

> **Wichtige Grundregel:** Keine Software-, Treiber- oder Kernel-Filter-Installation (`USBPcap`) am Windows-7-PC **vor** Abschluss von Abschnitt 1 (System-Image & Read-only-Sicherung)!

---

## 1. Datensicherung & Wiederherstellbarkeit (Pflicht vor allen Änderungen)

| Schritt | Status | Speicherort / Zielmedium | SHA-256-Prüfsumme / Notiz |
| :--- | :---: | :--- | :--- |
| [ ] Vollständiges Win7-System-Image (bzw. geprüfter Systemwiederherstellungspunkt + Clone) erstellt | ☐ | `____________________` | Vor jeglicher Installation auf `GV-C-LK5` prüfen/bestätigen |
| [x] Read-only-Kopie des Keysight/Agilent-Installationsordners (inkl. `E1735A.dll`, Treiber & Konfigs) | ☑ | `interferometer/Agilent Technologies/E1733A/` | Enthält `E1735A.dll` (x86), `E1736A.dll`, `Drivers/32Bit` & `64Bit`, `E1733A.cfg` |
| [x] Read-only-Kopie des `DeMag LKS V2`-Installationsordners (`.exe`, `.dll`, `.config`, Logs, C++-SDK) | ☑ | `interferometer/De.Mag.LK5_04.2014/` & `interferometer/LK5_Werkzeuge/` | Enthält `De.Mag.Motor.dll`, `De.Mag.WeatherStation.dll`, `De.Mag.LaserInterferometerAgilentent.dll`, `E1735AAPI.h`, `E1735APub.H`, Produktions-Logs |
| [x] Windows-7-Inventar-Snapshot erstellt | ☑ | `interferometer/Win7_Snapshot/inventory.txt` | 109.578 Bytes (`systeminfo`, `ipconfig`, `wmic` PnP/COM, `ucrtbase.dll`) |
| [ ] Prüffunktion nach Sicherung: Originalprogramme starten und lesen weiterhin regulär aus | ☐ | — | Im Labor vor dem ersten eigenen Schreibbefehl bestätigen |

---

## 2. Windows-7-Voraussetzungen für Rückfallpfad **Pfad B**

Auswertung aus `interferometer/Win7_Snapshot/inventory.txt` (Rechner `GV-C-LK5`, Dell Precision WorkStation T3400):

| Prüfung | Befehl / Fundort | Befund | Status |
| :--- | :--- | :--- | :---: |
| Windows-Version & Service Pack 1 | `systeminfo` | **Microsoft Windows 7 Professional 6.1.7601 Service Pack 1 Build 7601** (SP1 vorhanden: **Ja**) | ☑ |
| System-Architektur | `PROCESSOR_ARCHITECTURE` | **`x86` (32-Bit)** (`Systemtyp: X86-based PC`, 2 GB RAM) | ☑ |
| Universal C Runtime (**KB2999226**) installiert | `C:\Windows\System32\ucrtbase.dll` | **Ja** (`12.04.2019`, 914.584 Bytes bereits vorhanden — kein Windows-Update nötig!) | ☑ |
| Netzwerk / Labor-LAN-Anbindung & Firewall | `ipconfig /all` | 2 NICs: **1.** `Intel(R) PRO/1000 PT Server Adapter` („LK5 Hardware“, für W&T Webthermograph `169.254.10.11:80`); **2.** `Broadcom NetXtreme 57xx Gigabit Controller` („Internet“ / `intern.hs-mainz.de` — nutzbar für Labor-LAN-Verbindung zum Win11-Browser!) | ☑ |
| Offline-Python-3.8-Bundle (32-Bit + Wheels: `pyserial`, `pytest<8.4`, `setuptools`) vorbereitet | USB-Stick / Staging-Ordner | Noch auf USB-Stick vorzubereiten & offline auf `GV-C-LK5` zu installieren | ☐ |

---

## 3. USB-Geräte, Hub-Topologie & COM-Ports (`OQ1`)

Auswertung aus `interferometer/Win7_Snapshot/inventory.txt` und `De.Mag.LK5_04.2014/log/`:

| Gerät | Gerätename im Geräte-Manager | `VID` / `PID` bzw. Hardware-ID | COM-Port / Bus | Chipsatz / Treiber-Provider & Version |
| :--- | :--- | :--- | :--- | :--- |
| **Interferometer (5519A / USB-Modul)** | `E1735A USB Axis Card for Calibrator` | `USB\VID_0957&PID_3518\1313D-08TA49` | USB (direkt / Generic USB Hub `VID_05E3&PID_0608`) | Agilent Technologies (`PTComDrv.sys` 32-Bit / `ComDrv64.sys` v3.0.1.2 von 10/09/2011) |
| **Motorsteuerung (`Phytron Schrittmotor`)** | `Kommunikationsanschluss (COM1)` (bzw. Oxford PCI-Karte `COM3`/`COM4`) | `ACPI\PNP0501\1` (Onboard RS-232) / `PCI\VEN_1415&DEV_9521` (`OXMF\*PNP0501`) | **`COM1`** (aktiv in allen Logs 2019–2022; Default in DLL: `COM3`) | Native RS-232 (`COM1` onboard) bzw. Oxford Semiconductor PCI Serial Card — **kein** USB-Seriell-Adapter nötig auf Win7! |
| **Umgebungssensorik – Temperatur (8x)** | `W&T Webthermograph 8x` | Ethernet / TCP-IP | `169.254.10.11:80` (über 2. NIC „LK5 Hardware“) | HTTP/TCP `GET /Single` (5 Luftsensoren + 3 Materialsensoren) |
| **Umgebungssensorik – Klima ($T, p, RH$)** | `Lufft Opus` (in `De.Mag.LK5` zuletzt mit `-d WeatherStationOpus` als Dummy gestartet!) | RS-232 (`COM1` / `COM3` / `COM4` – im Labor prüfen ob vorhanden) | Optional seriell (`?V\r`) | Falls nicht angeschlossen: Temperatur von W&T Webthermograph + manuelle Eingabe/Konfig für $p$ und $RH$ |

*   **Wichtige Erkenntnis zu `OQ1`:** Der Motor hängt am Win7-PC über **echtes RS-232 (`COM1`)** (nicht über einen problematischen USB-Seriell-Adapter), und der W&T Webthermograph hängt über die zweite Ethernet-Karte (`169.254.10.11:80`). Der Win11-Treiber für `E1735A` (`ComDrv64.sys`) stammt aus dem Jahr **2011** (hohes Risiko für HVCI-/Signatur-Blockade unter Win11), während die zugehörige `E1735A.dll` **32-Bit (x86)** ist.

---

## 4. Interferometer-DLL & Umgebungssensorik (`OQ2`)

Vollständig geklärt durch statische PE-Analyse, offizielle Agilent-Header (`LK5_Werkzeuge/msvc/LK5HardwareAPI/API/E1735AAPI.h`, `E1735APub.H`) und `E1735AHelper.cpp` / `threads.cpp`:

| Prüfpunkt (`OQ2`) | Ergebnis / Befund |
| :--- | :--- |
| Pfad & exakter Dateiname der verwendeten DLL | `E1735A.dll` (abhängig von `E1735ACore.dll` im selben Verzeichnis; beide in `Agilent Technologies/E1733A/` und `De.Mag.LK5_04.2014/`) |
| **Architektur (Bitness)** | ☑ **32-Bit (x86)** (`PE Machine = 0x014C`) — erfordert **32-Bit Python** (`ctypes.WinDLL`, `__stdcall`)! |
| **Exportierte C-Symbole (`__stdcall`)** | Verifiziert über `E1735AAPI.h` & `E1735AHelper.cpp`: `E1735A_ReadDeviceCount()`, `E1735A_SelectDevice(int)`, `E1735A_ResetDevice()`, `E1735A_ReadLastError()`, `E1735A_ReadSample()`, `E1735A_ReadBeamStrength()`, `E1735A_SetSampleTriggers(int)` (`TB_SOFTWARE = 0x02`), `E1735A_SetOptics(int)` (`OT_LINEAR = 0`), `E1735A_SetParameter(int, double)`, `E1735A_GetParameter(int)` |
| **Ausgabeeinheit & Luftkompensation der DLL** (`dll_returns_compensated_air`) | `E1735A_ReadSample()` liefert Distanz in **mm** (bei `OP_UNITSCALE = 0.001` Standard) und nutzt intern die über `OP_AIRTEMP`, `OP_AIRPRES` (**in kPa**, Default `101.325 kPa`!), `OP_RELHUMI`, `OP_WAVELENGTH` (`632.991374 nm`), `OP_DEADPATH` (`50 mm`), `OP_MATEXPN` (`0.0`), `OP_LASERSENSE` (`-1` in `De.Mag.LK5`) gesetzten Parameter zur internen Kompensation (`dll_returns_compensated_air: true`). Im Phase-2-HIL-Abgleich gegen die originale `E1733A.exe` auf `< 1 µm` verifizieren! |
| **Klima-Auslesung ($T, p, RH, n_{\text{air}}$)** | ☑ **W&T Webthermograph 8x** über TCP `169.254.10.11:80` (`GET /Single`, 5 Luftsensoren gemittelt) + konfigurierbare/manuelle Werte für $p, RH$ (sowie optional Lufft Opus falls im Labor angeschlossen) |
| **Minimal erforderliche Python-Bitness** auf dem Bridge-Host | ☑ **32-Bit (x86)** (zwingend wegen 32-Bit `E1735A.dll`!) |

---

## 5. Motor-Sicherheitscheck & Wire-First-Mitschnitt (`OQ3`)

1.  **Physischer Hardware-Not-Aus:** Betätigung bei aktiver Ansteuerung stoppt den Antrieb unmittelbar und verhindert jede Weiterfahrt?
    *   ☐ **Im Labor vor dem ersten Software-Fahrbefehl zu verifizieren!**
2.  **Autonomie der Hardware-Endschalter (`OQ3`):**
    *   In `De.Mag.Motor.dll` existieren Hardware-Initiator-Flags (`InitiatorMinus = 0x20`, `InitiatorPlus = 0x40`) sowie der Befehl `0CI?` (`ClearInitiator`). Das spricht stark dafür, dass der Phytron-Controller die Endschalter autonom erkennt und rastet.
    *   ☐ **Dennoch im Labor bei langsamer Tippfahrt (`Jog`) mit Hand am Hardware-Not-Aus physisch verifizieren!**
3.  **Protokollanalyse (`DeMag LKS V2` / Phytron):**
    *   ☑ **Vollständig per REA aus `De.Mag.Motor.dll` und echten Produktions-Logs (`2019–2022`) entschlüsselt!** Siehe [wire_protocol_demag.md](wire_protocol_demag.md). Ein zusätzlicher Kernel-Sniffer (`USBPcap`) ist **nicht** erforderlich!

---

## 6. Windows-11-Kompatibilitäts- & HVCI-Test (`OQ1`)

| Prüfpunkt | Ergebnis |
| :--- | :--- |
| `E1735A` 64-Bit-Treiber (`ComDrv64.sys`) | Treiber im Backup ist von **2011** (`v3.0.1.2`), `E1735A.dll` ist **32-Bit x86**. |
| `Phytron Motor` Schnittstelle | Hängt auf dem Win7-PC an internem **RS-232 `COM1`** (Win11-Laptop hat keinen RS-232-Port ohne zusätzlichen USB-RS232-Adapter). |
| `W&T Webthermograph` | Hängt an der zweiten Netzwerkkarte (`169.254.10.11:80`, Link-Local). |

---

## 7. Verbindliche Pfad-Entscheidung (`OQ1`) & TLS-Mindestabstand (`OQ4`)

### OS-Pfad-Entscheidung

*   ☑ **Pfad A (Windows 11 nativ mit `LK5 Control` x86 + Adapterkabel) — AKTIVER TESTPFAD (Update `2026-12-02`):**
    *   USB-RS232-Adapterkabel für den Phytron-Motor ist beschafft; die neue Software steht als eigenständiges 32-Bit-Bundle (`bridge/dist/LK5_Control/LK5Control.exe` inkl. `E1735A.DLL` & `E1735ACORE.DLL`).
    *   Vor dem ersten Hardware-Test auf dem Win11-Laptop: COM-Port des Adapterkabels im Geräte-Manager ablesen und in `bridge/dist/LK5_Control/config.json` unter `serial_port` eintragen, sowie E1735A-USB-Treiberverbindung und Endschalter-/Not-Aus-Check durchführen.
*   ☑ **Pfad B (Windows-7-Bridge + Windows-11-LAN-Browser) — VERIFIZIERTER RÜCKFALLPFAD:**
    *   `GV-C-LK5` hat bereits **Windows 7 Professional SP1 (32-Bit)** + **`ucrtbase.dll` (KB2999226)** installiert.
    *   Alle drei Hardware-Komponenten (`E1735A` USB 32-Bit-DLL, `Phytron` auf `COM1`, `W&T Webthermograph` auf 2. NIC `169.254.10.11`) funktionieren dort bereits unverändert.
    *   **Gewählte Python-Zielarchitektur:** **Python 3.8 (32-Bit / x86)** offline auf `GV-C-LK5` (Bridge gebunden an Labor-LAN-NIC); Bedienung komfortabel per Browser vom Windows-11-Laptop am TLS-Pfeiler!

### TLS-Spezifikation (`OQ4`) — noch im Labor einzutragen

| Parameter | Wert | Quelle / Handbuch |
| :--- | :--- | :--- |
| Eingesetzter terrestrischer Laserscanner (Modell / Seriennummer) | `____________________` | `____________________` |
| Spezifizierte minimale Messdistanz $d_{\min}$ ohne Nahfeld-Verzerrung (`min_tls_distance_mm`) | `________ mm` | `____________________` |
| Vorläufiger Abstand TLS-Ursprung $\leftrightarrow$ Motor-Nullstellung (`tls_origin_to_stage_zero_mm`) | `________ mm` | `____________________` |
