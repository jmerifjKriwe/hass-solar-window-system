# Acceptance - Replay-Kalibrierbericht (Task 9)

Keine vorab festgelegten Sollentscheidungen: Dieser Bericht zeigt nur, was `evaluate`/`run_series`/`diff_runs` aus den archivierten Stundenwerten der Referenzfenster ableiten. Die importierten Schwellen sind Startwerte; der unten gezeigte Entwurf bleibt Entwurf, bis der Owner ihn freigibt oder ändert.

## Quellen und Methode

- Archiv-Fixtures: `tests/fixtures/archive_<datum>.json`, erzeugt von `scripts/generate_acceptance_fixtures.py` (stdlib urllib) mit denselben Parametern wie `archive.py` (Open-Meteo Archive API, 50.29/8.87, `timezone=UTC`, Wind km/h, stündliche `shortwave_radiation`, `diffuse_radiation`, `direct_radiation`, `temperature_2m`, `wind_speed_10m`, `wind_gusts_10m`). Stempel sind UTC-Stundenintervalle; `parse_archive_response` bildet daraus Midpoint-Snapshots (Stempel + 30 min).
- Referenzfenster: `tests/fixtures/acceptance_windows.json` (sechs Fenster, wertgetreu aus dem Legacy-`FENSTER` im Backup `/home/kiesow/projects/homeassistant/backups/sun.yaml.2026-12-15.bak`; Quellzeilen stehen in der Fixture-Metadaten). Vertikale Geometrie (tilt 90), Glas-g über den Engine-Default der `window_load`.
- Läufe: `run_series` mit `Policy.REPLAY` über die archivierten Snapshots, Baseline-Schwellen und ein Entwurf mit allen POA-Schwellen x 0,85 (`draft_config`); Vergleich ausschließlich über `diff_runs`. Beschattungsstunden sind Held-Dauern (Eintrag gilt bis zum nächsten Eintrag; der letzte Eintrag trägt keine Dauer).
- Gate-Annahme (keine Archivdaten): Das Archiv liefert weder Maintenance- noch Weather-Warning-Werte. Ohne diese Signale hält das Engine-Early-Gate jede Entscheidung auf UNKNOWN (per Test gepinnt). Für die Replay-Kalibrierung werden daher explizite EXTERNAL-Gates `maintenance=False`, `weather_warning=False` an jeden Snapshot angehängt (`with_external_gates_off`). Das ist eine dokumentierte Annahme des Berichts, keine archivierte Messung.
- Fehlende Innentemperatur/Prognose/Daily-High im Archiv: Modi 2, 3, 5, 6 und 7 bleiben UNKNOWN (Wärmemodell füllt nichts); eine Beschattung im Replay kommt ausschließlich aus Modus 4 (`solar_direct`, per Test gepinnt).
- Flags aller Läufe: not_live_equivalent=true, resolution_limited=true.
- Auflösung: Stundendaten, Medianabstand 1 h. Die 10-min-Stabilität ist aus Stundendaten nicht auflösbar (`resolution_limited=True`); Debounce-Entscheidungen werden erst am nächsten Stunden-Eintrag sichtbar.

## Datenlücken

- 'today' ist im Archiv noch nicht vorhanden: nicht archivierte Stunden erzeugen keinen Snapshot (keine Interpolation, keine erfundenen Werte). Die Fixture-Tage selbst sind vollständige UTC-Tage mit 24 Stundenstempeln.
- Indoor-Temperaturen, 1 h-/2 h-Prognosen, Daily-High/Peak-Zeit, Weather-Warning und Maintenance fehlen im Archiv vollständig: Modi 2/3/5/6/7 bleiben roh UNKNOWN, Ventilate ist roh UNKNOWN (bestätigt wird der Nacht-OFF-Stand gehalten), und die Beschattung wird von Modus 4 getrieben. UNKNOWN-Einträge halten die zuletzt bestätigte Entscheidung (Held-Semantik) - lange Ost-Beschattungszeiten am Abend sind genau dieser Halte-Effekt und beim Owner-Review zu prüfen.
- Der Entwurf x 0,85 senkt alle POA-Schwellen; auf dem Stundenraster ändert er an den Fixture-Tagen keine Beschattungsstunde (neu/entfallend = 0,00 in der Tabelle, aus `diff_runs`): Die Stundenwerte liegen entweder deutlich über beiden Schwellen oder Modus 4 scheitert vorher an anderen Kriterien (z. B. Cooling-Release). Sub-Stunden-Effekte sind mit `resolution_limited` nicht sichtbar.

## Ergebnisse je Tag (Baseline)

| Datum | Max-Temp (°C) | Max-GHI (W/m²) | eg_wz_sued1 | eg_atelier_west | og_buero_ost | eg_wz_nord | og_kind1_sued | og_allrum_west | UNKNOWN-Anteil (Shading) | Entwurf neu (h) | Entwurf entfallend (h) | Modus-4-TRUE-Einträge |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-04-30 | 16.9 | 848 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 4.2 % | 0.00 | 0.00 | 0 |
| 2026-06-26 | 36.5 | 877 | 8.00 | 5.00 | 13.00 | 0.00 | 8.00 | 4.00 | 4.2 % | 0.00 | 0.00 | 25 |
| 2026-06-27 | 37.6 | 839 | 8.00 | 5.00 | 13.00 | 0.00 | 8.00 | 4.00 | 4.2 % | 0.00 | 0.00 | 23 |
| 2026-06-28 | 35.2 | 863 | 8.00 | 5.00 | 12.00 | 0.00 | 8.00 | 4.00 | 4.2 % | 0.00 | 0.00 | 24 |
| 2026-07-30 | 37.5 | 844 | 8.00 | 5.00 | 12.00 | 0.00 | 8.00 | 4.00 | 4.2 % | 0.00 | 0.00 | 18 |
| 2026-08-03 | 34.7 | 816 | 7.00 | 4.00 | 11.00 | 0.00 | 7.00 | 3.00 | 4.2 % | 0.00 | 0.00 | 26 |
| 2026-08-15 | 36.1 | 806 | 8.00 | 4.00 | 11.00 | 0.00 | 8.00 | 3.00 | 4.2 % | 0.00 | 0.00 | 26 |

Beschattungsstunden je Referenzfenster (Baseline, Held-Dauern aus `diff_runs`). UNKNOWN-Anteil bezieht sich auf die Shading-Entscheidungen aller Fenster; Entwurf neu/entfallend summiert die `diff_runs`-Intervalle der Shading-Kanäle (before != ON -> after == ON bzw. umgekehrt). Der UNKNOWN-Anteil zählt Einträge ohne bestätigten Stand; rohe UNKNOWN-Modi halten den letzten bestätigten Stand.

### Entwurf im Detail (alle POA-Schwellen x 0,85)

| Datum | Fenster | Baseline (h) | Entwurf (h) | Delta (h) |
| --- | --- | --- | --- | --- |
| 2026-04-30 | eg_wz_sued1 | 0.00 | 0.00 | 0.00 |
| 2026-04-30 | eg_atelier_west | 0.00 | 0.00 | 0.00 |
| 2026-04-30 | og_buero_ost | 0.00 | 0.00 | 0.00 |
| 2026-04-30 | eg_wz_nord | 0.00 | 0.00 | 0.00 |
| 2026-04-30 | og_kind1_sued | 0.00 | 0.00 | 0.00 |
| 2026-04-30 | og_allrum_west | 0.00 | 0.00 | 0.00 |
| 2026-06-26 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 |
| 2026-06-26 | eg_atelier_west | 5.00 | 5.00 | 0.00 |
| 2026-06-26 | og_buero_ost | 13.00 | 13.00 | 0.00 |
| 2026-06-26 | eg_wz_nord | 0.00 | 0.00 | 0.00 |
| 2026-06-26 | og_kind1_sued | 8.00 | 8.00 | 0.00 |
| 2026-06-26 | og_allrum_west | 4.00 | 4.00 | 0.00 |
| 2026-06-27 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 |
| 2026-06-27 | eg_atelier_west | 5.00 | 5.00 | 0.00 |
| 2026-06-27 | og_buero_ost | 13.00 | 13.00 | 0.00 |
| 2026-06-27 | eg_wz_nord | 0.00 | 0.00 | 0.00 |
| 2026-06-27 | og_kind1_sued | 8.00 | 8.00 | 0.00 |
| 2026-06-27 | og_allrum_west | 4.00 | 4.00 | 0.00 |
| 2026-06-28 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 |
| 2026-06-28 | eg_atelier_west | 5.00 | 5.00 | 0.00 |
| 2026-06-28 | og_buero_ost | 12.00 | 12.00 | 0.00 |
| 2026-06-28 | eg_wz_nord | 0.00 | 0.00 | 0.00 |
| 2026-06-28 | og_kind1_sued | 8.00 | 8.00 | 0.00 |
| 2026-06-28 | og_allrum_west | 4.00 | 4.00 | 0.00 |
| 2026-07-30 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 |
| 2026-07-30 | eg_atelier_west | 5.00 | 5.00 | 0.00 |
| 2026-07-30 | og_buero_ost | 12.00 | 12.00 | 0.00 |
| 2026-07-30 | eg_wz_nord | 0.00 | 0.00 | 0.00 |
| 2026-07-30 | og_kind1_sued | 8.00 | 8.00 | 0.00 |
| 2026-07-30 | og_allrum_west | 4.00 | 4.00 | 0.00 |
| 2026-08-03 | eg_wz_sued1 | 7.00 | 7.00 | 0.00 |
| 2026-08-03 | eg_atelier_west | 4.00 | 4.00 | 0.00 |
| 2026-08-03 | og_buero_ost | 11.00 | 11.00 | 0.00 |
| 2026-08-03 | eg_wz_nord | 0.00 | 0.00 | 0.00 |
| 2026-08-03 | og_kind1_sued | 7.00 | 7.00 | 0.00 |
| 2026-08-03 | og_allrum_west | 3.00 | 3.00 | 0.00 |
| 2026-08-15 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 |
| 2026-08-15 | eg_atelier_west | 4.00 | 4.00 | 0.00 |
| 2026-08-15 | og_buero_ost | 11.00 | 11.00 | 0.00 |
| 2026-08-15 | eg_wz_nord | 0.00 | 0.00 | 0.00 |
| 2026-08-15 | og_kind1_sued | 8.00 | 8.00 | 0.00 |
| 2026-08-15 | og_allrum_west | 3.00 | 3.00 | 0.00 |

## Kühler Sonnentag

- 2026-04-30: Auswahl aus Apr-Sep 2026 (UTC-Tage) mit max `temperature_2m` <= 20.0 °C und max `shortwave_radiation` >= 650.0 W/m² (36 qualifizierende Tage; Regel: highest daily shortwave maximum among qualifying UTC days; earliest date on ties; Grenzen erweitert: false).
- Gefetchte Maxima dieses Tages: 16.9 °C, 848 W/m². Ohne thermisches Kriterium (Außen <= 20 °C, keine Innentemperatur im Archiv) gibt es für kein Referenzfenster eine Beschattungsentscheidung ON (Baseline-Stunden 0,00; per Test gepinnt, inkl. synthetischem Hoch-GHI-/Kaltaußen-Fall).

## Abend mit fallender Temperatur (2026-06-27, 17:00-23:00 lokal)

Heißester Fixture-Tag nach gefetchtem Stunden-Maximum der sechs Hitzetage: 2026-06-27 (37.6 °C). Segment in Europe/Berlin. Ventilate ist tagsüber im Segment roh UNKNOWN, weil Indoor-Temperatur und Prognose im Archiv fehlen (Modi 2/3 UNKNOWN); die bestätigte Entscheidung bleibt OFF (aus der Nacht gehalten); nachts ist auch der rohe Wert OFF (Masterregel). Die Temperaturen fallen im Segment stetig; ohne Forecast/Indoor bleibt der Lüftungs-Outcome UNKNOWN.

| Zeit (Europe/Berlin) | Außen (°C) | GHI (W/m²) | Ventilate bestätigt (roh) | Shading (alle Fenster) |
| --- | --- | --- | --- | --- |
| 17:30 | 36.9 | 525 | off (raw: unknown) | off, on |
| 18:30 | 36.2 | 424 | off (raw: unknown) | off, on |
| 19:30 | 35.6 | 332 | off (raw: unknown) | off, on |
| 20:30 | 34.3 | 208 | off (raw: unknown) | off, on |
| 21:30 | 33.0 | 79 | off (raw: off) | off, on |
| 22:30 | 32.0 | 8 | off (raw: off) | off |

## Owner-Freigabe

Der Owner prüft diesen Bericht (Beschattungsintervalle je Tag und Fenster, UNKNOWN-Anteile, Datenlücken, Entwurf-Diff) und gibt den Entwurf frei oder ändert ihn. Bis dahin bleibt der Entwurf unverbindlich.

- [ ] Bericht geprüft (Beschattungsstunden je Tag/Fenster plausibel, Ost-Abend-Haltezeiten angesehen)
- [ ] Gate-Annahme akzeptiert (EXTERNAL maintenance/weather-warning=False im Replay) oder als Lücke vermerkt
- [ ] Entwurf (alle POA-Schwellen x 0,85) freigegeben oder mit Änderungswerten zurückgegeben
- [ ] Datenlücken akzeptiert (Indoor/Prognose/Daily-High fehlen im Archiv; Modi 2/3/5/6/7 UNKNOWN) und nächste Schritte vermerkt
- [ ] Freigabe im Panel dokumentiert (Datum/Name im Panel vermerken)
