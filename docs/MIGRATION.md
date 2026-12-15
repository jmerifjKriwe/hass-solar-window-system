# Migration & Deployment — Solar Window System (Neubau)

**Status: Vorbereitung abgeschlossen, Deployment ausstehend (Owner-Gate).**
Dieses Runbook beschreibt den Live-Einsatz. Kein Schritt dieses Dokuments
wurde in der Vorbereitungsphase ausgeführt: nichts wurde auf der
Live-Instanz installiert, Home Assistant wurde nicht neu gestartet, keine
Blueprint-Automation und keine `sun.yaml` wurde verändert. Jeder
Deployment-Schritt unten ist ein expliziter Owner-Schritt und braucht dein
OK.

Zurück zum Überblick: [README.md](../README.md) ·
Kalibrierbericht: [ACCEPTANCE.md](ACCEPTANCE.md)

---

## 1. Alter Zustand (Ist-Zustand, verifiziert 15.12.2026)

| Baustein | Zustand |
|---|---|
| Instanz | Home Assistant **2026.12.2** auf Raspberry Pi 4 (4 GB, RAM am Limit — jeder Neustart ist ein Risiko) |
| `packages/sun.yaml` — Template-Block | **Auskommentiert / inaktiv** seit 15.12.2026 (die alten `beschattung_*`-Template-Sensoren liefern nichts mehr) |
| `packages/sun.yaml` — REST-Sensoren | **Aktiv**: 4× Open-Meteo Global Tilted Irradiance (GTI), 15-min-Takt |
| `packages/sun.yaml` — `input_*`-Helfer | **Aktiv** (u. a. Schwellen-/Szenario-Helfer, Fenster-liste) |
| `packages/sun.yaml` — Fenster-schließen-Automation | **Aktiv** (separate Benachrichtigungs-Automation, siehe §9) |
| Blueprint `th_cover_control` | Automationen zeigen auf die alten Entitäten `binary_sensor.beschattung_*` — aktuell **unavailable**, solange der Template-Block aus ist |
| Alte Integration (`solar_window_system` v2.1.4) | **Nicht installiert** auf der Instanz — es gibt keine bestehenden Config-Einträge zu migrieren, ein Upgrade-Pfad existiert nicht (Breaking Change, frische Einrichtung) |
| Neue Integration (dieses Repo) | Entitäten unter `solar_*`-IDs im **Schattenbetrieb**: sichtbar, aber von keiner Automation gelesen, bis du ein Fenster bewusst umschaltest (§7) |

Wichtig: Die alten `beschattung_*`-Entitäten und die neuen `solar_*`-Entitäten
kollidieren nicht. Der Blueprint bleibt bis zu deiner ausdrücklichen
Umschaltung auf den alten IDs.

## 2. Voraussetzungen

- Home Assistant **2026.12.2** (die Integration ist gegen genau diese
  Version gebaut und getestet; `manifest.json`: `"homeassistant": "2026.12.2"`).
- Admin-Zugang zur Instanz (die Integration ist eine Singleton-Instanz,
  das Sidebar-Panel ist admin-only).
- Aktuelles **Backup** der Instanz (vor Installation und vor dem Neustart).
- Zeitfenster für **genau einen** Neustart (Pi 4, RAM-Limit: Neustart nur
  nach ausdrücklichem Owner-OK, siehe §4).
- Zugriff auf das Home-Assistant-Log (Einstellungen → System → Protokolle)
  für den Smoke-Check in §5.
- Die zu nutzenden Sensor-Bindings sind bekannt. Die Defaults stehen in
  `custom_components/solar_window_system/const.py`
  (`DEFAULT_ENTITY_IDS`: `ghi`, `temp_outdoor`, `wind_kmh`, `gust_kmh`,
  `daily_high`, `daily_high_peak_at`, `forecast_1h`, `forecast_2h` als
  Attribut `in_2h` desselben Sensors, `weather_warning`, `maintenance`).
  Abweichende Bindings stellst du im Panel-Draft ein (§3.3), nicht per YAML.

## 3. Installation (manueller Owner-Schritt)

Es gibt zwei Wege. Wähle **einen**. Der Ordnername ist in beiden Fällen
`custom_components/solar_window_system` — nur dieser Ordner wird kopiert,
inklusive `frontend/`, `engine/` und `manifest.json`. YAML-Konfiguration
ist für die Integration nicht nötig und nicht vorgesehen.

### 3.1 Weg A: HACS Custom Repository

1. HACS öffnen → **Integrationen**.
2. Menü (⋮ oben rechts) → **Benutzerdefinierte Repositories**.
3. Repository-URL eintragen: `https://github.com/jmerifjKriwe/solar-window-system`
   (die `documentation`-URL aus `manifest.json`), Kategorie **Integration**,
   **Hinzufügen**.
4. Nach „Solar Window System“ suchen und installieren (HACS liefert das
   Release-ZIP `solar_window_system.zip`, siehe `hacs.json`).
5. Weiter mit §4 (Neustart). HACS meldet die Installation erst nach dem
   Neustart als aktiv.

### 3.2 Weg B: Manueller Kopierweg

1. Den Ordner `custom_components/solar_window_system/` aus diesem Repo
   **vollständig** in das Home-Assistant-Konfigurationsverzeichnis kopieren,
   sodass gilt:

   ```
   <HA-config-dir>/custom_components/solar_window_system/manifest.json
   <HA-config-dir>/custom_components/solar_window_system/__init__.py
   <HA-config-dir>/custom_components/solar_window_system/frontend/panel.js
   <HA-config-dir>/custom_components/solar_window_system/engine/…
   ```

   (`<HA-config-dir>` ist das `config`-Verzeichnis deiner Instanz, z. B.
   `/config` in der Container-/Supervisor-Installation.)
2. Sicherstellen, dass keine alten Dateien einer früheren Version daneben
   liegen (überschreibende Kopie des ganzen Ordners verwenden).
3. Weiter mit §4 (Neustart).

### 3.3 Integration einrichten und Fenster übernehmen

Erst nach dem Neustart (§4):

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen →
   „Solar Window System“**. Der Config Flow ist ein Singleton-Formular
   (Name, Breite, Länge, `elevation_m`, Zeitzone; Defaults aus der
   HA-Konfiguration) und legt **einen** Eintrag mit leerer Fensterliste,
   Default-Bindings und Revision 0 an.
2. Fenster per **Panel** ergänzen: Sidebar-Eintrag **„Solar Window System“**
   (*admin-only*) öffnen → Draft bearbeiten (Fenster-Geometrie, Schwellen,
   Sensor-Bindings) → Vorschau (`preview_current`) → **Übernehmen**
   (`apply_draft`, Revision-CAS, ohne Reload).
3. Alternativ **Legacy-Import** aus der alten `sun.yaml`: Der Owner führt
   auf einer Maschine mit diesem Repo aus:

   ```bash
   python scripts/import_legacy_sun.py <pfad/zur/sun.yaml> [--output draft.json]
   ```

   Die CLI validiert strikt alle 21 Fenster-IDs, ändert die Eingabedatei
   nie und gibt ein JSON-Teilmenge aus (`windows`, `indoor_entity_ids`,
   `legacy_reference`, `source`). Dieses JSON wird **nicht wörtlich**
   übernommen: Das Panel merged es (entfernt `legacy_reference`/`source`,
   injiziert `name`/`site`/`engine` aus der aktuellen Config) und speichert
   es als Draft. Details in [README.md](../README.md#legacy-import-per-cli).
   Alte `azimuth_leeway_*`/`elevation_*`-Werte steuern in der neuen Engine
   nichts und landen nur in `legacy_reference`.

## 4. Der eine Neustart (Owner-OK Pflicht)

> **Warnung:** Die Instanz läuft auf einem Pi 4 mit 4 GB RAM am Limit.
> Der Neustart ist der einzige geplante Neustart dieses Deployments und
> darf **nur mit deinem ausdrücklichen OK** erfolgen. Vorher Backup (§2)
> prüfen. Nach diesem Neustart sind **keine Python-Änderungen** ohne
> neuen Antrag erlaubt; JS-Fixes sind ohne Neustart möglich (die
> Panel-Assets werden mit `cache_headers=False` und `?v=<Manifest-Version>`
> ausgeliefert, Cache-Busting beim Reload prüfen).

Ablauf:

1. Backup verifizieren.
2. Installation nach §3.1 oder §3.2 abschließen.
3. **Home Assistant genau einmal neu starten** (Einstellungen → System →
   Neu starten) — mit deinem OK.
4. Direkt danach Smoke-Check (§5) durchführen, Blueprint **unangetastet**
   lassen (weiter auf alten `beschattung_*`-IDs).

## 5. Smoke-Checkliste nach dem Neustart

Alle Punkte dokumentieren (Datum/Uhrzeit, Auffälligkeiten). Bei einem
Fehler: nicht weiterschalten — Log prüfen, ggf. Rollback (§7.3) bzw.
Installation entfernen und Zustand wie vor §3 wiederherstellen.

- [ ] Sidebar zeigt den Eintrag **„Solar Window System“** (Panel
  `solar-window-system`, admin-only, Icon `mdi:window-maximize`).
- [ ] Panel öffnet ohne Fehler; Live-Ansicht zeigt plausible Werte
  (WebSocket `solar_window_system/get_state`: Sonnenstand
  `sun.elevation_deg`/`sun.azimuth_deg`, je Fenster×Regel
  `on`/`off`/`unknown`, Datenqualität).
- [ ] Schatten-Entitäten vorhanden, je Fenster × Regel (4 Regeln):
  `binary_sensor.solar_<fenster>_shading`,
  `binary_sensor.solar_<fenster>_close_window`,
  `binary_sensor.solar_<fenster>_ventilate`,
  `binary_sensor.solar_<fenster>_wind_cooling`
  (Anzeigenamen deutsch: „… Beschattung“, „… Fenster schließen“,
  „… Lüften“, „… Windkühlung“; Attribute nur `window_id` + `rule`).
- [ ] Qualitäts-Entitäten vorhanden:
  `binary_sensor.solar_data_problem` (on = letztes Ergebnis enthielt
  UNKNOWN) und `sensor.solar_data_status` (`ok`/`degraded`/`unknown`).
- [ ] Blueprint-Automationen (`th_cover_control`) **unverändert** auf den
  alten `binary_sensor.beschattung_*`-IDs (keine Umschaltung im Smoke-Check).
- [ ] Keine Fehler im Log von `custom_components.solar_window_system`
  (kein Traceback bei Setup, Panel-Registrierung oder erstem Refresh).
- [ ] Panel-Funktionen stichprobenartig: Draft bearbeiten → Vorschau →
  verwerfen (kein Apply nötig); Tagesdiagramm rendert (Backend rechnet,
  Browser rendert nur); Simulation: 30-Tage-Zeitraum → Statistik-Pfad
  mit Warnhinweisen, kleines Zeitfenster → Rohdaten-Pfad, Abbrechen
  beendet den Job.

## 6. Schattenbetrieb

Nach erfolgreichem Smoke-Check läuft die neue Integration **inert**:
Empfehlungen werden berechnet und sind im Panel bzw. als `solar_*`-Entitäten
sichtbar, aber **keine Automation liest sie**. Der Blueprint bleibt auf den
alten IDs.

In dieser Phase beobachten (Tage, nicht Minuten):

- Passen die neuen Empfehlungen zum alten Verhalten / zur Lage vor Ort
  (Beschattung nur bei aktueller Strahlung, nachts aus, bei
  UNKNOWN wird kein neues Ereignis erzeugt — der letzte bestätigte Stand
  wird gehalten)?
- `sensor.solar_data_status` überwiegend `ok` (nicht dauerhaft `degraded`)?
- Keine Log-Fehler, kein auffälliges RAM-/CPU-Verhalten auf dem Pi?

Erst wenn das Bild stimmt: Pilot-Umschaltung (§7). Schwellenänderungen
testest du vorher als Draft/Simulation im Panel — kein YAML nötig.

## 7. Pilot: EIN Fenster im Blueprint umschalten

### 7.1 Umschaltung

1. Ein unauffälliges Fenster wählen (Wetterfenster mit gutem Vergleich).
2. In der `th_cover_control`-Automation genau dieses Fenster von
   `binary_sensor.beschattung_<fenster>` auf
   `binary_sensor.solar_<fenster>_shading` umstellen. Die exakte neue
   Entity-ID aus Geräte & Dienste übernehmen — nicht erraten.
3. Automation speichern/neu laden (kein HA-Neustart nötig).

### 7.2 Beobachtungskriterien (mindestens ein Sonnentag)

- [ ] Rollo-Verhalten plausibel und zeitgleich zur neuen Empfehlung.
- [ ] Kein Flattern (wiederholtes Ein/Aus ohne Strahlungsänderung);
  Debounce/Hysterese greifen.
- [ ] Nachts kein Schließen-Ereignis.
- [ ] Bekannte Restore-Semantik: Nach einem HA-Neustart stellt Restore den
  letzten Stand wieder her; die Blueprint-Bedingung (`last_changed > 5s`
  beim Timer-Ende) ist dann trivial erfüllt — das ist gewollt und kein
  Fehler (im Schattenbetrieb irrelevant, beim Cutover §8 einplanen).

### 7.3 Rollback (jederzeit, ohne Neustart)

Blueprint für das Pilotfenster zurück auf `binary_sensor.beschattung_<fenster>`
stellen, Automation neu laden. Die Integration bleibt im Schattenbetrieb
weiterlaufen; am alten Zustand ändert sich nichts. (Hinweis: Die alten
IDs sind unavailable, solange der Template-Block in `sun.yaml` aus ist —
der Rollback stellt die Konfiguration wieder her, nicht die Verfügbarkeit;
die Verfügbarkeit hängt am Template-Block, nicht am Blueprint.)

## 8. Restliche Fenster

Nach erfolgreichem Pilot (§7.2) die übrigen Fenster **einzeln** und mit
denselben Beobachtungskriterien auf ihre `solar_*_shading`-Entität
umstellen. Kein Sammel-Umschalten. Erst wenn alle Fenster auf den neuen
IDs laufen, gilt der Cutover als abgeschlossen.

## 9. Fenster-schließen-Benachrichtigung — danach, separat

Die bestehende Fenster-schließen-**Benachrichtigungs**-Automation ist
**kein Teil der Integration** und bleibt zunächst unverändert. **Erst nach
dem vollständigen Cutover (§8)** stellst du sie — als separate Änderung —
von der alten Logik auf die neue Entität
`binary_sensor.solar_<fenster>_close_window` um (je Fenster,Entity-ID aus
Geräte & Dienste). Vorher nicht antasten.

## 10. `sun.yaml`-Aufräumliste (spätere, separate Änderung)

**Nicht jetzt ausführen.** Erst nach abgeschlossenem Cutover (§8) und
umgestellter Benachrichtigung (§9), als eigene Änderung mit eigener
Verifikation je Schritt:

1. Template-Block: bleibt auskommentiert bzw. wird entfernt (liefert
   nichts mehr, Blueprint läuft auf `solar_*`).
2. REST-Sensoren (4× Open-Meteo GTI, 15 min): entfernen, sobald die neuen
   Bindings (`ghi`/`dhi`) im Panel live verifiziert sind — vorher als
   Vergleichsquelle behalten.
3. `input_*`-Helfer: entfernen, sobald keine Automation/ein Template mehr
   darauf zeigt (Verbraucher vorher per Suche nachweisen).
4. Alte Fenster-schließen-Automation: entfernen/abschalten, sobald §9
   abgeschlossen und beobachtet ist.

Bis dahin bleibt `sun.yaml` unverändert aktiv (außer dem bereits
deaktivierten Template-Block). Jede Teiländerung einzeln testen.

## 11. Bekannte Einschränkungen

- **`elevation_m` ist inert**: Das Feld wird im Config Flow erhoben und
  serialisiert, aber nirgends in die Berechnung einbezogen (kein
  Höhen-Effekt im Sonnen-/Clear-Sky-Modell). Als rein informative Angabe
  behandeln; Final Review entscheidet über Durchziehen oder Kennzeichnung.
- **Archiv-Loader ohne Gesamt-Akkumulationsgrenze**: Der Handler-Preflight
  lehnt > 20.000 Punkte vor dem Laden ab (Recorder: Range/15-min-Grid;
  Archiv: Range-Stunden), der Loader selbst akkumuliert darüber hinaus
  ohne eigenes Gesamt-Cap (z. B. Jahresranges werden erst durch den
  Preflight gebremst). Simulationen klein halten.
- **Echter Recorder-Live-Pfad erst mit diesem Deployment verifiziert**:
  Bisher nur Stub + Quellcode-Prüfung gegen HA 2026.12.2. Der Smoke-Check
  (§5, Simulation Rohdaten + Statistik) ist der erste Live-Nachweis.
- **Panel-/Entitätennamen (Stand wie implementiert)**: Empfehlungs-Entitäten
  deutsch („Beschattung“, „Fenster schließen“, „Lüften“, „Windkühlung“),
  Qualitäts-Entitäten englisch (`Data problem`, `Data status`),
  Sidebar-Titel englisch („Solar Window System“). i18n-Angleichung ist
  ein bekannter, vertagter Minor — keine Funktionsauswirkung.
- **Weitere vertagte Minors** (Ledger, Final Review triagiert, hier nur
  zusammengefasst): u. a. Editor-Hinweis-Details (Band-Legende,
  Threshold-Highlights), Simulations-Darstellungsdetails (Interval-Beschriftung,
  leere Zustände), Testabdeckungs-Lücken (u. a. thermische Hysterese im
  Archiv, 5/5-Debounce für Ventilate/Wind-Cooling). Keine davon blockt
  den Schattenbetrieb; sie werden im Final Review priorisiert.

## 12. Ausstehende Owner-Schritte (Deployment-Gate)

| # | Schritt | Status |
|---|---|---|
| 1 | Installation (HACS Custom Repository **oder** Kopie nach `<HA-config-dir>/custom_components/solar_window_system`, §3) | ⏳ ausstehend — Owner |
| 2 | Integration einrichten + Fenster als Draft übernehmen (§3.3) | ⏳ ausstehend — Owner |
| 3 | **Ein** Neustart mit ausdrücklichem OK (§4) | ⏳ ausstehend — Owner-OK nötig |
| 4 | Smoke-Checkliste (§5) | ⏳ ausstehend — nach #3 |
| 5 | Schattenbetrieb beobachten (§6) | ⏳ ausstehend — nach #4 |
| 6 | Pilot-Umschaltung eines Fensters + Beobachtung (§7) | ⏳ ausstehend — nach #5 |
| 7 | Übrige Fenster einzeln umschalten (§8) | ⏳ ausstehend — nach #6 |
| 8 | Fenster-schließen-Benachrichtigung auf `close_window` umstellen (§9) | ⏳ ausstehend — erst nach #7 |
| 9 | `sun.yaml`-Cleanup (§10) | ⏳ ausstehend — spätere separate Änderung |

Nichts davon wurde in der Vorbereitung ausgeführt. Nach #3 sind
Python-Änderungen nur mit neuem Antrag erlaubt; JS-Fixes ohne Neustart
(§4) ausgenommen.
