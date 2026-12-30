# Event TRAINer

A local web app that reads your Garmin training data and builds a week-by-week plan
towards a race, or towards a focus of your choice when no race is coming up. It adapts when
life gets in the way: skip a day, swap a session or reshuffle the rest of the week.

Everything runs on your own computer. There is no account and no server.
The interface speaks English and German (switch it in the settings).

![Start page with today's session, the week, weekly volume, form and the last 12 weeks](docs/today.webp)

## What it does

- **Today**: the session of the day, the week at a glance, weekly volume, form and a 12-week calendar
- **Plan**: week by week up to a run, a triathlon or a ride, made in four steps: your goal, where you stand
  (filled in from your recorded training), your time per day, a preview. From the first 5 km with walking breaks
  to a fast marathon or a long-distance triathlon
- **An honest answer to your goal**: what your training points to today, what is realistic on race day, and what to
  aim for instead if the time is too short or the goal too fast. The decision stays yours
- **What you really did counts**: every week is calculated from the weeks before it. Missed sessions are not caught
  up, and after a break or an injury training starts again short and easy
- **Without an event**: pick a focus (raise bike FTP, run faster, all-round fitness). A session gets harder
  only after you have completed the last one
- **Strength**: a short list of exercises with sets and repeats, two programmes that take turns
- **Analysis**: VO₂max from Garmin, how far you can already hold your goal pace, easy pace at the same pulse,
  long run stability, power curve, fitness and fatigue, race times, kilometres of your shoes and bikes
- **Recovery** (optional, off by default): sleep, resting heart rate and HRV with your usual range, for people
  who wear the watch at night. Switch it on in the settings. It only shows numbers, the plan does not use them
- **Map**: heat map of your routes
- **To the watch**: sends runs and rides to your Garmin calendar when you click, every step with a length
  and a target pace or power

| Plan | Analysis |
| --- | --- |
| ![Training plan with phases and weeks up to the race](docs/plan.webp) | ![Running analysis in dark mode](docs/analysis.webp) |

All training data in these pictures is made up.

## Requirements

- Python 3.12 or newer (not needed for the Windows program)
- A Garmin Connect account (or an exported activity list, see below)
- An internet connection for Garmin, fonts, charts and map tiles

## Install and start

### Windows, without Python

1. Download `Event-TRAINer.exe` from the [latest release](https://github.com/Chrizzle1507/event-trainer/releases/latest).
2. Double-click it. The first start takes a little longer, then your browser opens the app.

The program is not signed, so Windows may warn you at the first start. Choose **More info**, **Run anyway**.
Your data is kept in `%LOCALAPPDATA%\Event TRAINer`. To update, replace the file with the new one.

### Windows, with Python

1. Download the repository (green **Code** button, **Download ZIP**) and unzip it, or clone it.
2. Double-click `start.bat`. The first start creates a virtual environment and installs the
   packages, which takes a minute or two. Your browser then opens <http://127.0.0.1:8771>.

### macOS

1. Install Python 3.12 or newer from <https://www.python.org>, then download the repository and unzip it.
2. Double-click `start.command`. The first start creates a virtual environment and installs the
   packages, which takes a minute or two. Your browser then opens <http://127.0.0.1:8771>.

macOS may block the file at first because it comes from the internet. If so, open **System Settings,
Privacy & Security** and choose **Open Anyway**.

### Linux

Run `bash start.command` in the folder of the app.

The app is developed on Windows. macOS and Linux should work but have not been tested on a real machine.
If something breaks, please open an issue.

## First steps

1. Open the **settings** (top right) and sign in to Garmin. If you use two-factor sign-in, the app asks for the code.
2. Use **Reload an older period** to load your history. More history makes the estimates better.
3. Go to **Plan** and add an event. The app recommends how many runs, rides, swims and strength sessions fit your
   goal, your level and your days. You can change everything, also later.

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
- Sleep, resting heart rate and HRV are only loaded if you switch that on. After switching it off you can delete them.
- Your Garmin password is used once to sign in and is not stored. A session token is kept in `data/.garmin_token/`.
- The page loads fonts from Google, Chart.js from jsDelivr, Leaflet from unpkg and map tiles from
  OpenStreetMap. These services see your IP address, and the tile server sees which map area you look at.
- The app has no login of its own. Keep it on `127.0.0.1` and do not expose it to the internet. It only answers under
  `127.0.0.1` and `localhost`, and other websites cannot change anything. If you need another name in your own
  network, set `EVENT_TRAINER_HOSTS`, for example `EVENT_TRAINER_HOSTS=my-pc.local`.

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
  main.py          API and pages
  suggestions.py   today, the week and the full plan, reshuffling, hints
  workouts.py      the sessions themselves, with paces, watts and exercises
  comeback.py      long runs and breaks: what you really trained
  athlete.py       what your recorded sessions say about you: volume, breaks, fitness, watts
  coach.py         the season: how much each week, which sessions, on which day
  library.py       all sessions with their steps, used for the texts and for the watch
  outlook.py       is the goal realistic, notes on weak points, recommended week, race day
  focus.py         training without an event
  recovery.py      the days after a race
  race.py          goal check and race-day plan
  analytics.py     training load, race predictions, zones, personal bests
  nights.py        optional: sleep, resting heart rate and HRV
  insights.py      analysis pages and the graphics on the start page
  garmin_sync.py   Garmin sign-in, sync and sending workouts
  fit_import.py    CSV and FIT import
  i18n.py          languages, translations in locales/
  db.py            SQLite storage
templates/         index.html
static/            app.js, style.css, graphics
tests/             a made-up runner, run them with: python -m unittest
```

The tests use their own database and never touch your data. GitHub runs them on Windows, macOS and Linux after every push.

Built with FastAPI, SQLite and plain JavaScript, without a build step.

## License

[MIT](LICENSE). The base styles are adapted from scroll-craft by Nate Herk, also MIT.
