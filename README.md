# Garmin Event Trainer

Eine **lokale** Web-App, die deine Garmin-Trainingsdaten (Laufen & Rad) zieht und
dir hilft, gezielt auf Events hinzutrainieren — mit adaptivem Wochenplan statt
starrem Tagesplan.

Alles läuft auf deinem Rechner. Dein Garmin-Passwort wird **nur einmal** zum Login
benutzt und **nicht gespeichert** — es wird lediglich ein Sitzungs-Token lokal in
`data/.garmin_token/garmin_tokens.json` abgelegt.

## Starten

Doppelklick auf **`start.bat`** — oder manuell:

```bash
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8771
```

Dann im Browser: <http://127.0.0.1:8771>

## Ablauf

1. **Einstellungen** (Regler-Symbol oben rechts) → Garmin-E-Mail + Passwort eingeben (bei 2FA: Code eingeben).
2. **Älteren Zeitraum neu laden** → Zeitraum wählen (bis hin zu *„Alles / komplette Historie"*).
3. **Heute** → Einheit des Tages, Wochenplan, letzte Aktivitäten. Neue Aktivitäten lädt der Knopf oben rechts.
4. **Plan** → Event anlegen (Distanz, Datum, optional Zielzeit) →
   automatischer periodisierter Plan (Base → Build → Peak → Taper).

## Flexibilität

Der Plan gibt **Wochenziele** vor (Volumen + ein paar harte Reize), keinen starren
Tagesplan. Die Karte **„Diese Woche"** zeigt live dein Restvolumen aus den bereits
synchronisierten Aktivitäten:

- **Heute fällt aus?** Das Restvolumen verteilt sich automatisch auf die übrigen Tage.
- **Mehr Lust auf Intervalle statt Longrun?** Im Session-Menü frei tauschen — Hauptsache
  Wochenvolumen und ein paar Schlüssel-Einheiten stimmen.

## Fallback ohne Login (falls Garmin den Zugriff blockt)

In Garmin Connect die Aktivitätsliste als **CSV** exportieren (oder `.fit`-Dateien
sammeln), Ordnerpfad unter *„Einstellungen → Aus Dateien importieren"* angeben. Für `.fit` zusätzlich:

```bash
.venv/Scripts/python.exe -m pip install fitparse
```

## Technik

- **Backend:** FastAPI + SQLite (`data/trainer.db`)
- **Garmin:** `garminconnect` (curl_cffi TLS-Fingerprint-Rotation gegen WAF-Blocking)
- **Frontend:** Vanilla JS + Chart.js
- **Analytik:** Wochenvolumen, ACWR (Acute:Chronic Workload Ratio), Pace/Speed-Trends
- **Planer:** Periodisierung mit progressiver Steigerung, Entlastungswochen & Taper

## Projektstruktur

```
app/
  main.py          FastAPI-Routen (API + UI)
  db.py            SQLite-Schema & Zugriff
  garmin_sync.py   Login/Token, Sync (Zeitraum + komplette Historie)
  fit_import.py    CSV-/FIT-Import (Fallback ohne Login)
  analytics.py     Wochenvolumen, ACWR, Wochenfortschritt
  planner.py       Plan-Generator, Session-Menü, „Diese Woche"
templates/index.html
static/style.css, static/app.js
```
