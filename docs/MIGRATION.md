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
  Diese Defaults stammen aus dem Config Flow (`DEFAULT_ENTITY_IDS`) und sind
  für diese Instanz verifiziert (Ruling I2); das Panel bietet **keine**
  Binding-Bearbeitung (bekannte Einschränkung, §11) — Bindings werden
  aus der aktuellen Config in jeden Draft übernommen. Für `dhi` existiert
  **kein** Default-Binding (`const.py` führt keinen `dhi`-Schlüssel): ohne
  gebundene `dhi`-Entität schätzt die Engine den diffusen Anteil per
  Erbs-Modell (§10.2).

## 3. Installation (manueller Owner-Schritt)

Es gibt zwei Wege. Wähle **einen**. Der Ordnername ist in beiden Fällen
`custom_components/solar_window_system` — nur dieser Ordner wird kopiert,
inklusive `frontend/`, `engine/` und `manifest.json`. YAML-Konfiguration
ist für die Integration nicht nötig und nicht vorgesehen.

### 3.1 Weg A: Marketplace

1. **Einstellungen → Marketplace** öffnen.
2. Oben rechts **Add from link** wählen.
3. Unter **GitHub link** die Repository-URL eintragen:
   `https://github.com/jmerifjKriwe/hass-solar-window-system`
   (die `documentation`-URL aus `manifest.json`; auch
   `jmerifjKriwe/hass-solar-window-system` wird akzeptiert).
4. Falls der Marketplace den Typ nicht selbst erkennt: **Integration**
   wählen und erneut **Add**.
5. „Solar Window System“ im Marketplace öffnen und installieren (das
   Release-ZIP `solar_window_system.zip` stammt aus dem GitHub-Release,
   siehe `hacs.json`).
6. Weiter mit §4 (Neustart).

Aufnahme in den Marketplace-Katalog (damit alle es ohne Link sehen): Das
Repository ist öffentlich, hat `hacs.json` und grüne HACS-Action +
Hassfest; nach einem vollständigen GitHub-Release wird es per PR gegen
[hacs/default](https://github.com/hacs/default) (Datei `integration`,
alphabetisch einsortiert) eingetragen.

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

### 3.3 Gesamtablauf (lineare Reihenfolge)

Dateien installieren (§3.1/§3.2) → **ein** Neustart (§4) → Config Flow (§5.1) → Fenster übernehmen (§5.2) → Entwurf übernehmen/`apply_draft` (§5.3; bei struktureller Änderung danach **Entry-Reload**, kein zweiter HA-Neustart) → Smoke-Check (§5.4). Die Schritte nach dem Neustart stehen in §5 im Detail; die Einrichtung ist unten zusammengefasst.

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen →
   „Solar Window System“** (§5.1). Der Config Flow ist ein Singleton-Formular
   (Name, Breite, Länge, `elevation_m`, Zeitzone; Defaults aus der
   HA-Konfiguration) und legt **einen** Eintrag mit leerer Fensterliste,
   Default-Bindings und Revision 0 an.
2. Fenster per **Panel** übernehmen (§5.2): Der frische Eintrag hat null
   Fenster — die Panel-Liveansicht zeigt dann die Sektion **„Fenster
   importieren“** (Legacy-JSON einfügen → „Import in Entwurf übernehmen“;
   kein automatisches Übernehmen). Danach **Übernehmen** klicken
   (`apply_draft`, Revision-CAS). Fenster hinzufügen ist strukturell:
   `apply_draft` meldet `reload_required: true` — dann im Panel
   **„Integration neu laden“** (`reload_integration`, Entry-Reload, **kein**
   zweiter HA-Neustart) klicken, bis die `solar_*`-Entitäten erscheinen.
   „Ohne Reload“ gilt nur für nicht-strukturelle Applies (z. B. reine
   Schwellenänderungen an bestehenden Fenstern).
3. **Legacy-Import** aus der alten `sun.yaml` (JSON für Schritt 2): Der Owner führt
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
4. Direkt danach Einrichtung (§5.1–§5.3: Config Flow, Fenster-Import,
   ggf. Entry-Reload) und anschließend Smoke-Check (§5.4) durchführen;
   Blueprint **unangetastet** lassen (weiter auf alten `beschattung_*`-IDs).

## 5. Einrichtung nach dem Neustart und Smoke-Check

Die Reihenfolge ist linear und nicht vertauschbar: Dateien (§3) → **ein**
Neustart (§4) → Config Flow (§5.1) → Fenster übernehmen (§5.2) → Entwurf
übernehmen, ggf. Entry-Reload (§5.3) → Smoke-Check (§5.4). Erst nach
§5.1–§5.3 existieren Eintrag, Fenster und `solar_*`-Entitäten.

### 5.1 Config Flow einrichten

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen →
   „Solar Window System“**. Der Singleton-Config-Flow (Name, Breite,
   Länge, `elevation_m`, Zeitzone; Defaults aus der HA-Konfiguration)
   legt **einen** Eintrag mit leerer Fensterliste, den Default-Bindings
   aus `const.py` (`DEFAULT_ENTITY_IDS`, §2) und Revision 0 an.
2. Danach registriert das Entry-Setup das Sidebar-Panel; die
   Live-Ansicht zeigt noch „Keine Fenster vorhanden.“ — erwartet, kein
   Fehler. Fenster und Entitäten entstehen erst mit §5.2/§5.3.

### 5.2 Fenster übernehmen (Null-Fenster-Import)

Der frische Eintrag hat **null Fenster**; ein manuelles Fenster-Formular
existiert nicht (Backlog, §11). Die Übernahme läuft über den Import:

1. Optional zuerst das Legacy-JSON erzeugen (Owner-Maschine mit Repo):

   ```bash
   python scripts/import_legacy_sun.py <pfad/zur/sun.yaml> [--output draft.json]
   ```

   Die CLI validiert strikt alle 21 Fenster-IDs, ändert die Eingabedatei
   nie und gibt eine JSON-Teilmenge aus (`windows`,
   `indoor_entity_ids`, `legacy_reference`, `source`). Alte
   `azimuth_leeway_*`/`elevation_*`-Werte steuern in der neuen Engine
   nichts und landen nur in `legacy_reference`. Details in
   [README.md](../README.md#legacy-import-per-cli).
2. Im Panel (Sidebar **„Solar Window System“**, *admin-only*) zeigt die
   Live-Ansicht bei null Fenstern die Sektion **„Fenster importieren“**.
   Dort das JSON einfügen und **„Import in Entwurf übernehmen“** klicken:
   Das Panel merged (entfernt `legacy_reference`/`source`, injiziert
   `name`/`site`/`engine`/`entity_ids`/`thermal` aus der aktuellen
   Config) und speichert den Entwurf (`save_draft`). Es erfolgt
   **kein automatisches Übernehmen** — der Entwurf wird angezeigt und
   erst mit „Übernehmen“ (§5.3) aktiv. Das wörtliche CLI-JSON wird ohne
   diesen Merge fail-closed abgelehnt.
3. Die Sensor-Entity-Bindings (`entity_ids` aus `DEFAULT_ENTITY_IDS`, §2)
   sind im Panel **nicht** editierbar: Sie kommen aus den
   Config-Flow-Defaults und werden in jeden Draft aus der aktuellen
   Config übernommen. Der Per-Windows-Editor („Bearbeiten“) editiert
   Schwellen/Temperaturwerte/Overrides, Geometrie und die
   Fenster-Innentemperatur; globale Defaults, Raum-Overrides und
   Raum-Innentemperatur liegen in der Sektion „Einstellungen“ (§5.2a).

### 5.2a Räume, globale Defaults und Fenster-Overrides

Die Konfiguration ist geschichtet: globale `defaults` → optionale `rooms` (mit `overrides` je Raum) → Overrides am einzelnen Fenster. Jedes Feld wird in dieser Reihenfolge aufgelöst (Fenster > Raum > Global); fehlt ein Regelwert auf allen Ebenen, lehnt das Backend die Konfiguration mit Feld- und Fensterpfad ab. Eine fehlende Innentemperatur-Bindung auf allen Ebenen ist dagegen gültig und ergibt keine Innentemperatur für das Fenster (Modi bleiben `UNKNOWN`). `kinderschutz` (alter Schlüssel `schutzraum` wird beim Parsen als Alias akzeptiert, serialisiert wird nur `kinderschutz`) und `start_hour` bleiben fensterspezifisch; Geometrie und `window_id` sind Pflicht. Grenzen: höchstens 64 Räume, 512 Fenster.

Bearbeitung im Panel (Sidebar **„Solar Window System“**, Sektion **„Einstellungen“**):

- **Globale Standardwerte**: Regelwerte als Zahlen und Innentemperatur (Entity-ID) editieren. Ein leeres Feld löscht den Default (wird er dadurch für ein Fenster unauflösbar, meldet das Backend den Fehler und der Wert bleibt erhalten); „Einstellungen bearbeiten“ öffnet den Draft, „Übernehmen“ wendet ihn an, „Verwerfen“ verwirft ihn.
- **Räume**: Raum anlegen („Raum hinzufügen“) und über „Bearbeiten“ Name, Raum-Innentemperatur sowie Raum-Overrides pflegen. Die Raumliste zeigt Fensterzahl und Anzahl Overrides; Fenster ohne Raumzuordnung werden gezählt. Das Panel bietet **keine** UI zur Raumzuordnung eines Fensters; die Zuordnung erfolgt über `room_id` in den Fensterdaten und muss auf eine vorhandene Raum-ID zeigen.
- **Fenster-Overrides**: Im Fenster-Editor („Bearbeiten“ eines Fensters) zeigt jeder Regelwert den effektiven Wert samt Herkunfts-Badge (`Fenster`/`Raum`/`Global`); das Override-Feld setzt einen Fensterwert. Die Innentemperatur zeigt alle drei Ebenen (Global, Raum, Fenster) mit effektivem Wert und Herkunft. Leeren eines Override-/Indoor-Feldes heißt **„erben“** — der Eintrag wird aus dem Draft entfernt, die nächste Ebene greift. Herkunft und effektive Innentemperatur werden vom Backend aus der aktuellen Konfiguration abgeleitet und nie gespeichert.

Die Shadow-Mode-Regeln bleiben unverändert: Empfehlungsentitäten bleiben `solar_*`, der Blueprint zeigt weiter auf die alten `beschattung_*`-IDs, und nichts wird automatisch übernommen oder umgeschaltet. Änderungen an Defaults, Räumen, Innentemperatur oder Fenster-Overrides sind **nicht-strukturell** und werden per `apply_draft` **ohne Reload** live ersetzt; `reload_required` erscheint nur bei strukturellen Änderungen am Fenster-Set (Fenster hinzugefügt/entfernt, inklusive Erst-Import).

### 5.3 Übernehmen und ggf. Entry-Reload (kein zweiter Neustart)

- **`apply_draft`** (Button „Übernehmen“, Revision-CAS) persistiert den
  Entwurf zuerst und ersetzt dann die Live-Config synchron.
- **Nicht-strukturelle** Änderung (z. B. nur Schwellen, Raum-/Default-Werte, Innentemperatur oder Overrides an bestehenden Fenstern): Live-Swap **ohne Reload**, Entitäten aktualisieren sich an Ort.
- **Strukturelle** Änderung (Fenster hinzugefügt/entfernt — gilt auch für
  den Erst-Import in §5.2): `apply_draft` meldet `reload_required: true`.
  Das Panel zeigt dann den Banner plus Button **„Integration neu laden“**
  (`reload_integration`). Dieser **Entry-Reload** lädt nur die
  Integration neu (Plattformen werden beim Setup geforwarded) — er ist
  **kein zweiter HA-Neustart**; der Neustart in §4 bleibt der einzige.
  Erst nach dem Entry-Reload existieren die neuen `solar_*`-Entitäten.
- UI-Fehlerpfade (Revisionkonflikt, Validierung) bleiben im Panel sichtbar;
  bei Konflikt „Konfiguration neu laden“ und Schritt wiederholen.

### 5.4 Smoke-Checkliste

Erst nach §5.1–§5.3 abarbeiten. Alle Punkte dokumentieren
(Datum/Uhrzeit, Auffälligkeiten). Bei einem Fehler: nicht weiterschalten —
Log prüfen, ggf. Rollback (§7.3) bzw. Installation entfernen und Zustand
wie vor §3 wiederherstellen.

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
2. REST-Sensoren (4× Open-Meteo GTI, 15 min): entfernen, sobald das neue
   `ghi`-Binding (Default aus dem Config Flow, §2) im Panel live verifiziert
   ist — vorher als Vergleichsquelle behalten. Für `dhi` gibt es **kein**
   Default-Binding: ohne gebundene `dhi`-Entität schätzt die Engine den
   diffusen Horizontalanteil per Erbs-Modell aus `ghi` (kein Fehler, nur
   Modellschätzung); eine `dhi`-Bindung ist im Panel nicht einstellbar (§11).
3. `input_*`-Helfer: entfernen, sobald keine Automation/ein Template mehr
   darauf zeigt (Verbraucher vorher per Suche nachweisen).
4. Alte Fenster-schließen-Automation: entfernen/abschalten, sobald §9
   abgeschlossen und beobachtet ist.

Bis dahin bleibt `sun.yaml` unverändert aktiv (außer dem bereits
deaktivierten Template-Block). Jede Teiländerung einzeln testen.

## 11. Bekannte Einschränkungen

- **`elevation_m` wirkt auf die Clear-Sky-Plausibilität**: Das Feld geht in
  `SiteConfig.elevation_m` ein und skaliert in der GHI-Clear-Sky-Prüfung die
  relative Luftmasse mit dem einfachen Standardatmosphären-Druckverhältnis
  `p/1013.25 = exp(-elevation_m/8434.5)` (höhere Lage → kleinere absolute
  Luftmasse → höhere Clear-Sky-Grenze). Die Sonnenstandsberechnung bleibt
  unverändert; es ist keine Refraktions- oder Strahlungstransportmodellierung.
- **Keine Bearbeitung der Sensor-Bindings und kein Add-Window-/Raumzuordnungs-Formular im Panel**:
  Sensor-Entity-Bindings (`entity_ids` aus `DEFAULT_ENTITY_IDS`, §2) kommen
  ausschließlich aus den Config-Flow-Defaults und werden in jeden Draft aus
  der aktuellen Config übernommen. Das Panel editiert Schwellen, Overrides,
  Innentemperatur (global/Raum/Fenster) und Geometrie sowie globale Defaults
  und Räume in den Einstellungen, bietet aber **kein** Formular zum
  Hinzufügen/Entfernen von Fenstern und **keine** UI zur Raumzuordnung eines
  Fensters (`room_id` nur über Fensterdaten/Import). Die Erstübernahme läuft
  über den Null-Fenster-Import (§5.2). Beides ist vertagter Backlog, kein
  Blocker für diese Instanz (Defaults verifiziert).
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
| 1 | Installation der Dateien (Marketplace **oder** Kopie nach `<HA-config-dir>/custom_components/solar_window_system`, §3) | ⏳ ausstehend — Owner |
| 2 | **Ein** HA-Neustart mit ausdrücklichem OK (§4) | ⏳ ausstehend — Owner-OK nötig |
| 3 | Config Flow ausführen (Singleton-Eintrag, null Fenster, §5.1) | ⏳ ausstehend — nach #2 |
| 4 | Fenster per Null-Fenster-Import übernehmen + `apply_draft` (§5.2) | ⏳ ausstehend — nach #3 |
| 5 | Entry-Reload falls `reload_required` (§5.3) — Entry-Reload, **kein** HA-Neustart | ⏳ ausstehend — nach #4, falls strukturell |
| 6 | Smoke-Checkliste (§5.4) | ⏳ ausstehend — nach #5 |
| 7 | Schattenbetrieb beobachten (§6) | ⏳ ausstehend — nach #6 |
| 8 | Pilot-Umschaltung eines Fensters + Beobachtung (§7) | ⏳ ausstehend — nach #7 |
| 9 | Übrige Fenster einzeln umschalten (§8) | ⏳ ausstehend — nach #8 |
| 10 | Fenster-schließen-Benachrichtigung auf `close_window` umstellen (§9) | ⏳ ausstehend — erst nach #9 |
| 11 | `sun.yaml`-Cleanup (§10) | ⏳ ausstehend — spätere separate Änderung |

Nichts davon wurde in der Vorbereitung ausgeführt. Nach #2 (dem einen
HA-Neustart) sind Python-Änderungen nur mit neuem Antrag erlaubt;
JS-Fixes und der Entry-Reload in #5 (§5.3) brauchen keinen Neustart.
