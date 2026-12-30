# Event TRAINer

A local web app that reads your Garmin training data and builds a week-by-week plan
towards a race, or towards a focus of your choice when no race is coming up. It adapts when
life gets in the way: skip a day, swap a session or reshuffle the rest of the week.

Everything runs on your own computer. There is no account and no server.
The interface speaks English and German (switch it in the settings).

![Start page with today's session, the week, weekly volume, form and the last 12 weeks](docs/today.png)

## What it does

- **Today**: the session of the day, the week at a glance, weekly volume, form and a 12-week calendar
- **Plan**: periodised plan for a run, ride or triathlon (base, build, peak, taper) with recovery weeks,
  a realistic check of your goal time and a race-day plan with splits and fuelling
- **Training without an event**: pick a focus (raise bike FTP, run faster, all-round fitness). Blocks of three
  building weeks and one easier week. A session only gets harder once you have completed the last one,
  and goes back a step if you leave it out twice
- **Analysis**: VO₂max from Garmin with history, easy pace at the same pulse, long run stability,
  power curve, fitness and fatigue, estimated race times, personal bests, kilometres of your shoes and
  bikes (from the gear list in Garmin Connect)
- **Map**: heat map of your routes
- **To the watch**: sends planned runs and rides as structured workouts to your Garmin calendar, only when you click

## Screenshots

All training data in these pictures is made up.

| Plan | Analysis |
| --- | --- |
| ![Training plan with phases and weeks up to the race](docs/plan.png) | ![Running analysis with VO₂max and the road to the race](docs/analysis.png) |

Dark mode:

![Analysis overview in dark mode](docs/dark.png)

## Requirements

- Python 3.12 or newer
- A Garmin Connect account (or an exported activity list, see below)
- An internet connection for Garmin, fonts, charts and map tiles

## Install and start

### Windows

1. Download the repository (green **Code** button, **Download ZIP**) and unzip it, or clone it.
2. Double-click `start.bat`. The first start creates a virtual environment and installs the
   packages, which takes a minute or two. Your browser then opens <http://127.0.0.1:8771>.

### macOS and Linux

```bash
git clone https://github.com/Chrizzle1507/event-trainer.git
cd event-trainer
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8771
```

Then open <http://127.0.0.1:8771>. The app is developed on Windows. macOS and Linux should
work but have not been tested.

## First steps

1. Open the **settings** (top right) and sign in to Garmin. If you use two-factor sign-in, the app asks for the code.
2. Use **Reload an older period** to load your history. More history makes the estimates better.
3. Go to **Plan** and add an event with distance, date and, if you like, a goal time.
4. Set how many runs, rides, swims, strength sessions and rest days you want per week.

New activities are loaded with the button at the top right.

Every page has its own address for bookmarks, for example <http://127.0.0.1:8771/plan>,
`/analysis/running` or `/map`.

### Your own photos

The start page and the end of the plan can show a photo. Save yours as `static/photo-start.jpg`
and `static/photo-finish.jpg` and reload the page. Both files are excluded from git.

### Without a Garmin sign-in

Export your activity list as CSV in Garmin Connect and enter the folder under
**Settings, Import from files**. For `.fit` files, also install `fitparse`:

```bash
.venv/Scripts/python.exe -m pip install fitparse   # macOS/Linux: .venv/bin/python
```

## Privacy

- Your data is stored in `data/trainer.db` on your computer. The `data/` folder is excluded from git.
- Your Garmin password is used once to sign in and is not stored. A session token is kept in `data/.garmin_token/`.
- The page loads fonts from Google, Chart.js from jsDelivr, Leaflet from unpkg and map tiles from
  OpenStreetMap. These services see your IP address, and the tile server sees which map area you look at.
- The app has no login of its own. Keep it on `127.0.0.1` and do not expose it to the internet.

## Good to know

- The Garmin connection uses the unofficial [`garminconnect`](https://github.com/cyberjunky/python-garminconnect)
  library. Garmin can change its service at any time and break it.
- One installation is for one person.
- Some training rules are fixed in the code because they are the author's own: one strength session
  per week lasts at least 45 minutes, a second one is short and optional, and there are at most two
  hard endurance sessions per week.
- Plans and estimates are rules of thumb, not medical or coaching advice.

## Adding a language

The code is written in English. Copy `app/locales/de.json`, translate the right-hand side of each
line, save it as `<code>.json` and add the language to `NAMES` in `app/i18n.py`.

## Project layout

```
app/
  main.py          API and page
  suggestions.py   today, week and full plan: sessions, reshuffling, hints
  planner.py       phases, weekly volume, recovery weeks
  analytics.py     training load, race predictions, zones, personal bests
  insights.py      analysis pages and the graphics on the start page
  garmin_sync.py   Garmin sign-in, sync and sending workouts
  fit_import.py    CSV and FIT import
  i18n.py          languages
  locales/         translations
  db.py            SQLite storage
templates/index.html
static/            app.js, style.css, graphics
docs/              screenshots
```

Built with FastAPI, SQLite and plain JavaScript, without a build step.

## License

[MIT](LICENSE). The scroll engine in `static/vendor/scrollcraft` has its own [MIT license](static/vendor/scrollcraft/LICENSE).
