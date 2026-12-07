# Protokollspezifikation: Motorsteuerung `DeMag LKS V2` (Phytron Schrittmotor)

*   **Status:** `☐ Entwurf aus Mitschnitt` | `☑ Verifiziert per REA` (`De.Mag.Motor.dll` + Produktions-Logs 2019–2022) | `☐ Am Laboraufbau getestet` *(Ansteuerungstest über Adapterkabel + `LK5 Control` steht bevor)* | `☐ Woche-2-Gate ausgelöst`
*   **Letzte Aktualisierung:** `2026-12-02`
*   **Bearbeiter:** Pascal Baumann

---

## 1. Serielle Schnittstellenparameter & Framing

| Parameter | Ermittelter Wert | Quelle (REA / Produktions-Logs) |
| :--- | :--- | :--- |
| Schnittstelle / Chipsatz | **`COM1`** (Onboard RS-232 `ACPI\PNP0501\1`; Fallback-Default in DLL: `COM3` Oxford PCI) | `De.Mag.LK5_04.2014/log/2020..2022/LK5.All.log` |
| Baudrate (`baudrate`) | **`28800`** bps | `LK5.All.log`: `Port: 'COM1', Baudrate: 28800, Parität: None, Databits: 8` |
| Datenbits / Parität / Stoppbits | **`8N1`** (8 Datenbits, Parität `None`, 1 Stoppbit) | `De.Mag.Motor.dll` & `LK5.All.log` |
| Flusskontrolle (*Flow Control*) | ☑ Keine | `De.Mag.Motor.dll` |
| Framing-Typ | ☑ STX/ETX-geklammertes ASCII-Telegramm (`\x02 ... :\xXX\x03`) | `MotorPhytron.ComposeTelegram` / `Telegram.CheckFormat` |
| Lese-/Schreib-Timeout (`serial_timeout_ms`) | **`<= 50 ms`** (Pflichtobergrenze für blockierungsfreien STOP) | Design-Invariante |

---

## 2. Einheiten, Skalierung & Prüfsummen

*   **Positions-/Inkrement-Einheit:** Motor-Schritte (*Steps*, ganzzahlig). Aus den Produktions-Logs (`20191118-111157/LK5.Debug.log`):
    *   `40 mm` $\rightarrow$ `-7275 steps`
    *   `400 mm` $\rightarrow$ `-72745 steps`
    *   `-1400 mm` $\rightarrow$ `+254609 steps`
    *   **Umrechnungsfaktor (`mm_per_step`):** $\approx 0{,}00549863\,\text{mm/step}$ ($\approx 181{,}8635\,\text{steps/mm}$), konfigurierbar in `config.json`.
*   **Vorzeichenkonvention (`MotorPreferences.DistanceToSteps`):**
    *   `steps = -round(distance_mm / mm_per_step)` (Multiplikation mit `-1.0` im Originalcode!)
    *   `position_mm = -steps * mm_per_step`
    *   *(Richtungsabgleich zur TLS-Distanz über `sign_relative_to_tls` in `config.json` und Phase-2-Test verifizieren.)*
*   **Geschwindigkeits-Einheit:** Schrittfrequenz `f` in **Hz** (`0PF<freq>`). Im Original-Log: `f=700` (langsam, $\approx 3{,}85\,\text{mm/s}$), `f=2000` (schnell, $\approx 11{,}0\,\text{mm/s}$). Umrechnung: `freq_hz = round(speed_mm_s / mm_per_step)`.
*   **Prüfsummen-Algorithmus (`MotorPhytron.CalculateMessageCheckSum` / `Telegram.CalculateCheckSum`):**
    *   **TX-Frame:** `\x02<CMD><PARAM>:<CS>\x03`
        *   `CS` = **byteweises XOR** über alle ASCII-Bytes von `<CMD><PARAM>:` (**ohne** `\x02`, **inklusive** `:`), formatiert als 2-stelliges Großbuchstaben-Hex (`{cs:02X}`).
    *   **RX-Frame:** `\x02<Addr:1><ShortStatus:2>:<OptData>:<CS>\x03` (bzw. bei leerem `<OptData>`: `\x02<Addr:1><ShortStatus:2>:<CS>\x03` — `raw[0]==0x02`, `raw[-1]==0x03`, `raw[4]==0x3A`).
        *   `CS` = **byteweises XOR** über `raw[1:-3]` (alle Bytes nach `\x02` bis einschließlich des `:` unmittelbar vor den 2 Checksum-Hex-Zeichen).

---

## 3. Telegramm-Spezifikation (Kernkommandos)

Geräteadresse ist fest `'0'` (im Befehlspräfix enthalten).

| Kommando | TX-Frame (ASCII, mit `<CS>` = XOR-Hex2) | Erwartete Antwort (RX) | Hinweise / Parameterformat |
| :--- | :--- | :--- | :--- |
| **`STATUS` / `POSITION`** | `\x020PC?:<CS>\x03` | `\x020<SS>:<steps>:<CS>\x03` | Standard-Poll-Telegramm (`MotorPolling` alle 250 ms im Original); liefert `ShortStatus` + aktuelle Schrittposition |
| **`EXTENDED_STATUS`** | `\x020IS?:<CS>\x03` | `\x020<SS>:<IF:2><ES:2><EI:2>:<CS>\x03` | Liefert zusätzlich InterfaceStatus, ExtendedStatus und ExtendedInformation (u. a. `InitSuccess`, `HWDisable`) |
| **`SET_SPEED`** | `\x020PF<freq_hz>:<CS>\x03` | `\x020<SS>::<CS>\x03` | Schrittfrequenz in Hz (z. B. `700` oder `2000`; vor jeder Bewegung gesendet) |
| **`HOME` (Init Minus)** | `\x020GI-?:<CS>\x03` | `\x020<SS>::<CS>\x03` | Referenzfahrt Richtung Minus-Endschalter (alternativ `0GI+?` für Plus; konfigurierbar über `phytron_home_direction`) |
| **`MOVE_ABS`** | `\x020GA<steps>:<CS>\x03` | `\x020<SS>::<CS>\x03` | Absolutposition in Steps (`steps = -round(target_mm / mm_per_step)`) |
| **`JOG` (Relativ)** | `\x020GR<steps>:<CS>\x03` | `\x020<SS>::<CS>\x03` | Relativfahrt in Steps (`steps = -round(delta_mm / mm_per_step)`) |
| **`FREERUN`** | `\x020GF+?:<CS>\x03` / `\x020GF-?:<CS>\x03` | `\x020<SS>::<CS>\x03` | Dauerlauf Plus/Minus bis `STOP` (im Original für manuelle Tipp-Buttons genutzt) |
| **`CLEAR_INITIATOR`** | `\x020CI?:<CS>\x03` | `\x020<SS>::<CS>\x03` | Löscht gerasteten Endschalter-/Initiator-Zustand nach Freifahren |
| **`STOP`** | `\x020H?:<CS>\x03` | `\x020<SS>::<CS>\x03` | **Prioritärer Software-Halt** (bricht Bewegung sofort ab; `0x02 30 48 3F 3A 7D 03`, CS=`7D`) |

---

## 4. Status-Flags, Endschalter & Fehlercodes (`De.Mag.LK5.EnumShortStatus`)

`ShortStatus` wird als 2-stelliger Hex-Wert (`00`–`FF`) in jedem RX-Telegramm an Position `raw[2:4]` mitgeliefert:

| Bitmaske (Hex) | Enum-Name (`De.Mag.Motor.dll`) | Bedeutung | Verhalten in `ifm_bridge` |
| :---: | :--- | :--- | :--- |
| `0x01` | `Coldstart` | Controller-Kaltstart / noch nicht referenziert | `is_homed = False` (bis erfolgreiche Referenzfahrt) |
| `0x02` | `AnyError` | Allgemeiner Controller-Fehler | `fault_code |= 0x02` $\rightarrow$ `FAULT_LATCHED` (`COMM_ERROR`) |
| `0x04` | `RXError` | Empfangs-/Telegrammfehler | `fault_code |= 0x04` |
| `0x08` | `Step_Faliure_Indcation` | Schrittfehler / Schrittverlust | `fault_code |= 0x08` $\rightarrow$ `FAULT_LATCHED` |
| `0x10` | `Electricfailure_Endphase` | Endstufen-/Elektrikfehler (inkl. Not-Aus-Abschaltung) | `fault_code |= 0x10` $\rightarrow$ `FAULT_LATCHED` |
| `0x20` | `InitiatorMinus` | Hardware-Endschalter Minus ausgelöst | `limit_min_hit = True` $\rightarrow$ `FAULT_LATCHED` (`LIMIT_HIT`) |
| `0x40` | `InitiatorPlus` | Hardware-Endschalter Plus ausgelöst | `limit_max_hit = True` $\rightarrow$ `FAULT_LATCHED` (`LIMIT_HIT`) |
| `0x80` | `Running` | Motor / Achse in Bewegung | `is_moving = True` (blockiert Übergang nach `SETTLING`) |

---

## 5. Nachweise (REA-Analyse & Produktions-Logs)

| Artefakt / Log-Datei | Methode | Ablageort | Abgedeckte Aktionen |
| :--- | :--- | :--- | :--- |
| `De.Mag.Motor.dll` (`SHA-256: 0abec553...53854`) | Statische REA-Analyse (`inspect_managed_members` + CIL-Disassembly) | `interferometer/De.Mag.LK5_04.2014/De.Mag.Motor.dll` | Framing, XOR-Prüfsumme, alle Kommandos (`0H`, `0GA`, `0GR`, `0GI±`, `0GF±`, `0PF`, `0PC`, `0IS`, `0CI`), alle `EnumShortStatus`-Bitmasken, `DistanceToSteps` (`-1.0`) |
| `LK5.All.log` & `LK5.Debug.log` (2019–2022) | Auswertung realer Labor-Betriebslogs | `interferometer/De.Mag.LK5_04.2014/log/20191118-111157/` & `20220601-134605/` | Verifikation von `COM1`, `28800 8N1`, `f=700`/`f=2000`, `40 mm = -7275 steps`, `400 mm = -72745 steps`, `-1400 mm = +254609 steps` |

*   **Entscheidung Woche-2-Gate:** **NICHT ausgelöst** — das komplette Motorprotokoll ist vorzeitig und vollständig dekodiert; kein manueller Rückfallmodus nötig!
