# Acceptance - Replay-Kalibrierbericht (Task 9)

Keine vorab festgelegten Sollentscheidungen: Dieser Bericht zeigt nur, was `evaluate`/`run_series`/`diff_runs` aus den archivierten Stundenwerten der Referenzfenster ableiten. Die importierten Schwellen sind Startwerte; die unten gezeigten Entwürfe bleiben Entwurf, bis der Owner sie freigibt oder ändert.

## Quellen und Methode

- Archiv-Fixtures: `tests/fixtures/archive_<datum>.json`, erzeugt von `scripts/generate_acceptance_fixtures.py` (stdlib urllib) mit denselben Parametern wie `archive.py` (Open-Meteo Archive API, 50.29/8.87, `timezone=UTC`, Wind km/h, stündliche `shortwave_radiation`, `diffuse_radiation`, `direct_radiation`, `temperature_2m`, `wind_speed_10m`, `wind_gusts_10m`). Stempel sind UTC-Stundenintervalle; `parse_archive_response` bildet daraus Midpoint-Snapshots (Stempel + 30 min).
- Referenzfenster: `tests/fixtures/acceptance_windows.json` (sechs Fenster, wertgetreu aus dem Legacy-`FENSTER` im Backup `/home/kiesow/projects/homeassistant/backups/sun.yaml.2026-12-15.bak`; Quellzeilen stehen in der Fixture-Metadaten). Vertikale Geometrie (tilt 90), Glas-g über den Engine-Default der `window_load`.
- Läufe: `run_series` mit `Policy.REPLAY` über die archivierten Snapshots, Baseline-Schwellen sowie zwei Entwürfe (alle POA-Schwellen x 0,85 über `draft_config` und temp_aussen_a - 2 K über `effective_draft_config`); Vergleich ausschließlich über `diff_runs`. Beschattungsstunden und Intervalle sind Held-Dauern (Eintrag gilt bis zum nächsten Eintrag; der letzte Eintrag trägt keine Dauer).
- Abgeleitete Archiv-Prognosen: `parse_archive_response` leitet aus derselben Archivantwort rückblickend forecast_1h/forecast_2h (Temperatur bei Stempel +1 h/+2 h) und daily_high/daily_high_peak_at (Maximum und Zeitpunkt im Site-lokalen Tag Europe/Berlin) ab; Quelle FORECAST, `observed_at` = Snapshot-Stempel, Warnungen `archive_derived_forecast` und `archive_derived_daily_high`. Das sind keine Messungen und keine echten Prognosen; fehlende künftige Stunden bleiben MISSING.
- Gate-Annahme (keine Archivdaten): Das Archiv liefert weder Maintenance- noch Weather-Warning-Werte. Ohne diese Signale hält das Engine-Early-Gate jede Entscheidung auf UNKNOWN (per Test gepinnt). Für die Replay-Kalibrierung werden daher explizite EXTERNAL-Gates `maintenance=False`, `weather_warning=False` an jeden Snapshot angehängt (`with_external_gates_off`). Das ist eine dokumentierte Annahme des Berichts, keine archivierte Messung.
- Fehlende reale Innentemperatur (O4): Das Wärmemodell ist in keiner Policy ein Regeleingang und füllt nichts. Modi 2, 3, 5, 6 und 7 bleiben deshalb roh UNKNOWN, auch wenn ihre Prognose-Bedingungen jetzt aus den abgeleiteten Werten ausgewertet werden; eine Beschattung im Replay kommt ausschließlich aus Modus 4 (`solar_direct`, per Test gepinnt).
- Flags aller Läufe: not_live_equivalent=true, resolution_limited=true.
- Auflösung: Stundendaten, Medianabstand 1 h. Die 10-min-Stabilität ist aus Stundendaten nicht auflösbar (`resolution_limited=True`); Debounce-Entscheidungen werden erst am nächsten Stunden-Eintrag sichtbar.

## Datenlücken

- 'today' ist im Archiv noch nicht vorhanden: nicht archivierte Stunden erzeugen keinen Snapshot (keine Interpolation, keine erfundenen Werte). Die Fixture-Tage selbst sind vollständige UTC-Tage mit 24 Stundenstempeln.
- Reale Indoor-Temperaturen, Weather-Warning und Maintenance fehlen im Archiv vollständig. Abgeleitete Prognosen/Daily-High sind Rückblick auf dieselbe Archivantwort (Warnungen, FORECAST) und keine Messung. Die letzten Stunden des geladenen Zeitraums haben keine künftige Stunde mehr und damit fehlende `forecast_1h/2h`. Modi 2/3/5/6/7 bleiben roh UNKNOWN, Ventilate ist roh UNKNOWN (bestätigt wird der Nacht-OFF-Stand gehalten), und die Beschattung wird von Modus 4 getrieben. UNKNOWN-Einträge halten die zuletzt bestätigte Entscheidung (Held-Semantik) - lange Ost-Beschattungszeiten am Abend sind genau dieser Halte-Effekt und beim Owner-Review zu prüfen.

## Entwürfe

- POA-Entwurf x 0,85 (`draft_config`): 6.00 h neu, 0.00 h entfallend über alle Fixture-Tage (aus `diff_runs`). Vor der Prognose-Ableitung ergab er 0,00 h, weil Modus 4 an den übrigen Kriterien bzw. fehlenden Prognosen (Cooling-Release UNKNOWN) hing. Mit den jetzt aus dem Archiv abgeleiteten Prognosen werden die Prognose-/Cooling-Release-Bedingungen ausgewertet: Modus 4 wird an den Randstunden von den übrigen Kriterien (Sichtbarkeit, Klarheit, Thermik) freigegeben und die gesenkten POA-Schwellen kippen dort die Branch-Kriterien; an Tagen ohne Schwellengrenzgang bleibt das Delta 0,00 h.
- Wirksamer Entwurf: temp_aussen_a - 2 K (alle Fenster): 2.00 h neu, 0.00 h entfallend über alle Fixture-Tage (aus `diff_runs`). Senkt temp_aussen_a um 2 K (alle Fenster); wirkt ausschließlich über das Aussen-Kriterium in Modus 4 und ändert die gemessenen Intervalle. Die vorgeschlagenen reinen Indoor-Entwürfe (temp_innen_a -2 K bzw. preheat_margin +1 K) wären ohne reale Innentemperatur wirkungslos, weil die Indoor-Bedingung UNKNOWN bleibt (O4).

## Ergebnisse je Tag (Baseline)

| Datum | Max-Temp (°C) | Max-GHI (W/m²) | eg_wz_sued1 Held-ON (h) | eg_atelier_west Held-ON (h) | og_buero_ost Held-ON (h) | eg_wz_nord Held-ON (h) | og_kind1_sued Held-ON (h) | og_allrum_west Held-ON (h) | Raw-ON gesamt (h) | UNKNOWN (bestätigt) | Raw-UNKNOWN | Entwurf POA neu (h) | Entwurf POA entfallend (h) | Modus-4-TRUE-Einträge |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-04-30 | 16.9 | 848 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 4.2 % | 54.2 % | 0.00 | 0.00 | 0 |
| 2026-06-26 | 36.5 | 877 | 8.00 | 5.00 | 13.00 | 0.00 | 9.00 | 4.00 | 26.00 | 4.2 % | 44.4 % | 1.00 | 0.00 | 26 |
| 2026-06-27 | 37.6 | 839 | 8.00 | 5.00 | 13.00 | 0.00 | 9.00 | 4.00 | 24.00 | 4.2 % | 45.8 % | 1.00 | 0.00 | 24 |
| 2026-06-28 | 35.2 | 863 | 8.00 | 5.00 | 13.00 | 0.00 | 9.00 | 4.00 | 26.00 | 4.2 % | 44.4 % | 3.00 | 0.00 | 26 |
| 2026-07-30 | 37.5 | 844 | 9.00 | 5.00 | 12.00 | 0.00 | 9.00 | 4.00 | 20.00 | 4.2 % | 44.4 % | 0.00 | 0.00 | 20 |
| 2026-08-03 | 34.7 | 816 | 8.00 | 4.00 | 12.00 | 0.00 | 8.00 | 3.00 | 27.00 | 4.2 % | 35.4 % | 0.00 | 0.00 | 29 |
| 2026-08-15 | 36.1 | 806 | 8.00 | 4.00 | 11.00 | 0.00 | 8.00 | 4.00 | 28.00 | 4.2 % | 34.7 % | 1.00 | 0.00 | 28 |

Held-ON-Stunden je Referenzfenster (Baseline, Held-Dauern aus `diff_runs`). Raw-ON gesamt summiert die Held-Dauern mit roher Shading-Entscheidung ON über alle Fenster (vor Debounce/Halte-Semantik). UNKNOWN (bestätigt) ist der Anteil der Einträge ohne bestätigten Stand, Raw-UNKNOWN der Anteil mit roher UNKNOWN-Entscheidung (jeweils über alle Fenster); rohe UNKNOWN-Modi halten den letzten bestätigten Stand. Entwurf POA neu/entfallend summiert die `diff_runs`-Intervalle der Shading-Kanäle (before != ON -> after == ON bzw. umgekehrt).

## Beschattungsintervalle (Baseline)

Bestätigte Shading-Intervalle je Tag und Fenster aus `diff_runs`-Intervalldaten (Start/Ende in Europe/Berlin) neben Held-ON- und Raw-ON-Stunden.

| Datum | Fenster | Held-ON (h) | Raw-ON (h) | Beschattungsintervalle (Europe/Berlin) |
| --- | --- | --- | --- | --- |
| 2026-04-30 | eg_wz_sued1 | 0.00 | 0.00 | — |
| 2026-04-30 | eg_atelier_west | 0.00 | 0.00 | — |
| 2026-04-30 | og_buero_ost | 0.00 | 0.00 | — |
| 2026-04-30 | eg_wz_nord | 0.00 | 0.00 | — |
| 2026-04-30 | og_kind1_sued | 0.00 | 0.00 | — |
| 2026-04-30 | og_allrum_west | 0.00 | 0.00 | — |
| 2026-06-26 | eg_wz_sued1 | 8.00 | 6.00 | 14:30–22:30 |
| 2026-06-26 | eg_atelier_west | 5.00 | 5.00 | 17:30–22:30 |
| 2026-06-26 | og_buero_ost | 13.00 | 4.00 | 09:30–22:30 |
| 2026-06-26 | eg_wz_nord | 0.00 | 0.00 | — |
| 2026-06-26 | og_kind1_sued | 9.00 | 7.00 | 13:30–22:30 |
| 2026-06-26 | og_allrum_west | 4.00 | 4.00 | 18:30–22:30 |
| 2026-06-27 | eg_wz_sued1 | 8.00 | 5.00 | 14:30–22:30 |
| 2026-06-27 | eg_atelier_west | 5.00 | 5.00 | 17:30–22:30 |
| 2026-06-27 | og_buero_ost | 13.00 | 4.00 | 09:30–22:30 |
| 2026-06-27 | eg_wz_nord | 0.00 | 0.00 | — |
| 2026-06-27 | og_kind1_sued | 9.00 | 6.00 | 13:30–22:30 |
| 2026-06-27 | og_allrum_west | 4.00 | 4.00 | 18:30–22:30 |
| 2026-06-28 | eg_wz_sued1 | 8.00 | 6.00 | 14:30–22:30 |
| 2026-06-28 | eg_atelier_west | 5.00 | 5.00 | 17:30–22:30 |
| 2026-06-28 | og_buero_ost | 13.00 | 4.00 | 09:30–22:30 |
| 2026-06-28 | eg_wz_nord | 0.00 | 0.00 | — |
| 2026-06-28 | og_kind1_sued | 9.00 | 7.00 | 13:30–22:30 |
| 2026-06-28 | og_allrum_west | 4.00 | 4.00 | 18:30–22:30 |
| 2026-07-30 | eg_wz_sued1 | 9.00 | 6.00 | 13:30–22:30 |
| 2026-07-30 | eg_atelier_west | 5.00 | 3.00 | 17:30–22:30 |
| 2026-07-30 | og_buero_ost | 12.00 | 3.00 | 10:30–22:30 |
| 2026-07-30 | eg_wz_nord | 0.00 | 0.00 | — |
| 2026-07-30 | og_kind1_sued | 9.00 | 6.00 | 13:30–22:30 |
| 2026-07-30 | og_allrum_west | 4.00 | 2.00 | 18:30–22:30 |
| 2026-08-03 | eg_wz_sued1 | 8.00 | 8.00 | 13:30–21:30 |
| 2026-08-03 | eg_atelier_west | 4.00 | 4.00 | 17:30–21:30 |
| 2026-08-03 | og_buero_ost | 12.00 | 4.00 | 09:30–21:30 |
| 2026-08-03 | eg_wz_nord | 0.00 | 0.00 | — |
| 2026-08-03 | og_kind1_sued | 8.00 | 8.00 | 13:30–21:30 |
| 2026-08-03 | og_allrum_west | 3.00 | 3.00 | 18:30–21:30 |
| 2026-08-15 | eg_wz_sued1 | 8.00 | 8.00 | 13:30–21:30 |
| 2026-08-15 | eg_atelier_west | 4.00 | 4.00 | 17:30–21:30 |
| 2026-08-15 | og_buero_ost | 11.00 | 4.00 | 10:30–21:30 |
| 2026-08-15 | eg_wz_nord | 0.00 | 0.00 | — |
| 2026-08-15 | og_kind1_sued | 8.00 | 8.00 | 13:30–21:30 |
| 2026-08-15 | og_allrum_west | 4.00 | 4.00 | 17:30–21:30 |

### Entwurf im Detail (alle POA-Schwellen x 0,85)

| Datum | Fenster | Baseline (h) | Entwurf (h) | Delta (h) | Geänderte Intervalle (lokal) |
| --- | --- | --- | --- | --- | --- |
| 2026-04-30 | eg_wz_sued1 | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | eg_atelier_west | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | og_buero_ost | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | og_kind1_sued | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | og_allrum_west | 0.00 | 0.00 | 0.00 | — |
| 2026-06-26 | eg_wz_sued1 | 8.00 | 9.00 | 1.00 | 13:30–14:30 (off→on) |
| 2026-06-26 | eg_atelier_west | 5.00 | 5.00 | 0.00 | — |
| 2026-06-26 | og_buero_ost | 13.00 | 13.00 | 0.00 | — |
| 2026-06-26 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-06-26 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-06-26 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |
| 2026-06-27 | eg_wz_sued1 | 8.00 | 9.00 | 1.00 | 13:30–14:30 (off→on) |
| 2026-06-27 | eg_atelier_west | 5.00 | 5.00 | 0.00 | — |
| 2026-06-27 | og_buero_ost | 13.00 | 13.00 | 0.00 | — |
| 2026-06-27 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-06-27 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-06-27 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |
| 2026-06-28 | eg_wz_sued1 | 8.00 | 9.00 | 1.00 | 13:30–14:30 (off→on) |
| 2026-06-28 | eg_atelier_west | 5.00 | 6.00 | 1.00 | 16:30–17:30 (off→on) |
| 2026-06-28 | og_buero_ost | 13.00 | 13.00 | 0.00 | — |
| 2026-06-28 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-06-28 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-06-28 | og_allrum_west | 4.00 | 5.00 | 1.00 | 17:30–18:30 (off→on) |
| 2026-07-30 | eg_wz_sued1 | 9.00 | 9.00 | 0.00 | — |
| 2026-07-30 | eg_atelier_west | 5.00 | 5.00 | 0.00 | — |
| 2026-07-30 | og_buero_ost | 12.00 | 12.00 | 0.00 | — |
| 2026-07-30 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-07-30 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-07-30 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |
| 2026-08-03 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 | — |
| 2026-08-03 | eg_atelier_west | 4.00 | 4.00 | 0.00 | — |
| 2026-08-03 | og_buero_ost | 12.00 | 12.00 | 0.00 | — |
| 2026-08-03 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-08-03 | og_kind1_sued | 8.00 | 8.00 | 0.00 | — |
| 2026-08-03 | og_allrum_west | 3.00 | 3.00 | 0.00 | — |
| 2026-08-15 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 | — |
| 2026-08-15 | eg_atelier_west | 4.00 | 4.00 | 0.00 | — |
| 2026-08-15 | og_buero_ost | 11.00 | 11.00 | 0.00 | — |
| 2026-08-15 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-08-15 | og_kind1_sued | 8.00 | 9.00 | 1.00 | 12:30–13:30 (off→on) |
| 2026-08-15 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |

### Wirksamer Entwurf: temp_aussen_a - 2 K (alle Fenster)

| Datum | Fenster | Baseline (h) | Wirksamer Entwurf (h) | Delta (h) | Geänderte Intervalle (lokal) |
| --- | --- | --- | --- | --- | --- |
| 2026-04-30 | eg_wz_sued1 | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | eg_atelier_west | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | og_buero_ost | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | og_kind1_sued | 0.00 | 0.00 | 0.00 | — |
| 2026-04-30 | og_allrum_west | 0.00 | 0.00 | 0.00 | — |
| 2026-06-26 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 | — |
| 2026-06-26 | eg_atelier_west | 5.00 | 5.00 | 0.00 | — |
| 2026-06-26 | og_buero_ost | 13.00 | 13.00 | 0.00 | — |
| 2026-06-26 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-06-26 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-06-26 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |
| 2026-06-27 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 | — |
| 2026-06-27 | eg_atelier_west | 5.00 | 5.00 | 0.00 | — |
| 2026-06-27 | og_buero_ost | 13.00 | 13.00 | 0.00 | — |
| 2026-06-27 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-06-27 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-06-27 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |
| 2026-06-28 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 | — |
| 2026-06-28 | eg_atelier_west | 5.00 | 5.00 | 0.00 | — |
| 2026-06-28 | og_buero_ost | 13.00 | 13.00 | 0.00 | — |
| 2026-06-28 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-06-28 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-06-28 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |
| 2026-07-30 | eg_wz_sued1 | 9.00 | 9.00 | 0.00 | — |
| 2026-07-30 | eg_atelier_west | 5.00 | 5.00 | 0.00 | — |
| 2026-07-30 | og_buero_ost | 12.00 | 13.00 | 1.00 | 09:30–10:30 (off→on) |
| 2026-07-30 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-07-30 | og_kind1_sued | 9.00 | 9.00 | 0.00 | — |
| 2026-07-30 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |
| 2026-08-03 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 | — |
| 2026-08-03 | eg_atelier_west | 4.00 | 4.00 | 0.00 | — |
| 2026-08-03 | og_buero_ost | 12.00 | 12.00 | 0.00 | — |
| 2026-08-03 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-08-03 | og_kind1_sued | 8.00 | 8.00 | 0.00 | — |
| 2026-08-03 | og_allrum_west | 3.00 | 3.00 | 0.00 | — |
| 2026-08-15 | eg_wz_sued1 | 8.00 | 8.00 | 0.00 | — |
| 2026-08-15 | eg_atelier_west | 4.00 | 4.00 | 0.00 | — |
| 2026-08-15 | og_buero_ost | 11.00 | 12.00 | 1.00 | 09:30–10:30 (off→on) |
| 2026-08-15 | eg_wz_nord | 0.00 | 0.00 | 0.00 | — |
| 2026-08-15 | og_kind1_sued | 8.00 | 8.00 | 0.00 | — |
| 2026-08-15 | og_allrum_west | 4.00 | 4.00 | 0.00 | — |

## Kühler Sonnentag

- 2026-04-30: Auswahl aus Apr-Sep 2026 (UTC-Tage) mit max `temperature_2m` <= 20.0 °C und max `shortwave_radiation` >= 650.0 W/m² (36 qualifizierende Tage; Regel: highest daily shortwave maximum among qualifying UTC days; earliest date on ties; Grenzen erweitert: false).
- Gefetchte Maxima dieses Tages: 16.9 °C, 848 W/m². Ohne thermisches Kriterium (Außen <= 20 °C, keine reale Innentemperatur im Archiv) gibt es für kein Referenzfenster eine Beschattungsentscheidung ON (Baseline-Stunden 0,00; per Test gepinnt, inkl. synthetischem Hoch-GHI-/Kaltaußen-Fall).

## Abend mit fallender Temperatur (2026-06-27, 17:00-23:00 lokal)

Heißester Fixture-Tag nach gefetchtem Stunden-Maximum der sechs Hitzetage: 2026-06-27 (37.6 °C). Segment in Europe/Berlin. Ventilate ist tagsüber im Segment roh UNKNOWN, weil die reale Innentemperatur im Archiv fehlt (O4: Wärmemodell ist kein Regeleingang, Modi 2/3 UNKNOWN); die bestätigte Entscheidung bleibt OFF (aus der Nacht gehalten); nachts ist auch der rohe Wert OFF (Masterregel). Die Temperaturen fallen im Segment stetig; ohne reale Innentemperatur bleibt der Lüftungs-Outcome UNKNOWN.

| Zeit (Europe/Berlin) | Außen (°C) | GHI (W/m²) | Ventilate bestätigt (roh) | Shading (alle Fenster) |
| --- | --- | --- | --- | --- |
| 17:30 | 36.9 | 525 | off (raw: unknown) | off, on |
| 18:30 | 36.2 | 424 | off (raw: unknown) | off, on |
| 19:30 | 35.6 | 332 | off (raw: unknown) | off, on |
| 20:30 | 34.3 | 208 | off (raw: unknown) | off, on |
| 21:30 | 33.0 | 79 | off (raw: off) | off, on |
| 22:30 | 32.0 | 8 | off (raw: off) | off |

## Owner-Freigabe

Der Owner prüft diesen Bericht (Beschattungsintervalle je Tag und Fenster, Held-/Raw-ON-Stunden, UNKNOWN-Anteile, Datenlücken, Entwurf-Diffs) und gibt die Entwürfe frei oder ändert sie. Bis dahin bleiben die Entwürfe unverbindlich.

- [ ] Bericht geprüft (Held-/Raw-ON-Stunden und Intervalle je Tag/Fenster plausibel, Ost-Abend-Haltezeiten angesehen)
- [ ] Gate-Annahme akzeptiert (EXTERNAL maintenance/weather-warning=False im Replay) oder als Lücke vermerkt
- [ ] Entwürfe (POA-Schwellen x 0,85 und temp_aussen_a - 2 K) freigegeben oder mit Änderungswerten zurückgegeben
- [ ] Datenlücken akzeptiert (reale Innentemperatur/Weather-Warning/Maintenance fehlen; Prognosen/Daily-High nur aus Archiv abgeleitet; Modi 2/3/5/6/7 UNKNOWN) und nächste Schritte vermerkt
- [ ] Freigabe im Panel dokumentiert (Datum/Name im Panel vermerken)
