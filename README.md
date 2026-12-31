# Event TRAINer

A local web app that reads your Garmin training data and builds a week-by-week plan
towards a race, or towards a focus of your choice when no race is coming up. It adapts when
life gets in the way: skip a day, swap a session or reshuffle the rest of the week.

Everything runs on your own computer. There is no account and no server.
The interface speaks English and German (switch it in the settings).

![Start page with today's session, the week, weekly volume, form and the last 12 weeks](docs/today.webp)

## What it does

- **Start**: the session of the day, the week at a glance, weekly volume, form and a 12-week calendar
- **Plan**: week by week up to a run, a triathlon or a ride, made in four steps: your goal, where you stand
  (read from your recorded training), your time per day, a preview. From the first 5 km with walking breaks
  to a fast marathon or a long-distance triathlon
- **An honest answer to your goal**: what your training points to today, what is realistic on race day, and what to
  aim for instead. Ambitious goals get a warning. Goals that are out of reach, like a marathon in 2:30 after a year
  of jogging or any marathon in four weeks from zero, are refused with a time, distance or date that works
- **What you really did counts**: every week is calculated from the weeks before it. Missed sessions are not caught
  up, and after a break or an injury training starts again short and easy
- **Paces that follow your form**, in both directions: the VO₂max of your watch, your pulse at the same pace, your
  training with its training effect and days without training go into one curve. The plan gets new paces every Monday.
  Up to five days off change nothing, after that they drop and come back when you train again. It works without a
  race, too. You see why a pace changed and can keep your paces as they are
- **Tells you how your goal is doing**: week by week you see which time is to be expected on race day, next to your goal,
  and which tempo it takes. The judgement only changes when two weeks in a row say the same
- **FTP over time**: every value Garmin has set, and what your plan uses
- **Planned towards the race**: tempo runs and intervals of the coming weeks get faster step by step, as much as your
  goal needs and as is realistic. A 5 km test run now and then shows where you stand, before a half marathon
  or marathon a 10 km test as well
- **No three very long runs in a row** before a marathon, the middle one is shorter
- **More from the build phase on**: start with three runs and add an easy one later, or leave out a rest day, if you like
- **Without an event**: pick a focus (raise bike FTP, run faster, all-round fitness). A session gets harder
  only after you have completed the last one
- **Strength**: a short list of exercises with sets and repeats, two programmes that take turns
- **Analysis**: VO₂max from Garmin, how far you can already hold your goal pace, easy pace at the same pulse,
  long run stability, power curve, hard blocks on the bike with their pulse, fitness and fatigue, race times, kilometres of your shoes and bikes
- **Recovery** (optional, off by default): sleep, resting heart rate and HRV with your usual range, for people
  who wear the watch at night. Switch it on in the settings. It only shows numbers, the plan does not use them
- **Map**: heat map of your routes
- **To the watch**: sends runs and rides to your Garmin calendar when you click, every step with a length
  and a target pace or power
- **To the indoor trainer** (optional): a button sends bike sessions to Indoor TRAINer, a separate program that steers a
  smart trainer. If it does not run on the same computer, the button says so

| Plan | Analysis |
| --- | --- |
| ![Training plan with phases and weeks up to the race](docs/plan.webp) | ![Running analysis in dark mode](docs/analysis.webp) |

All training data in these pictures is made up.

## Install and start

You need no programming knowledge and about ten minutes.

| Your computer | The way to go |
| --- | --- |
| Windows | Download one file and double-click it, see [Windows](#windows) |
| Mac | Download one file, unpack it and double-click it, see [macOS](#macos) |
| Linux | Install Python and download the folder, see [Linux](#linux) |

### Windows

1. **Download** [Event-TRAINer.exe](https://github.com/Chrizzle1507/event-trainer/releases/latest/download/Event-TRAINer.exe)
   and put it where it can stay, for example in your Documents folder.
2. **Double-click it.** The program is not signed, so Windows may show "Windows protected your PC". Click **More info**
   and **Run anyway**.
3. A black window opens, and after a few seconds your browser shows the app.

Your data is kept in `%LOCALAPPDATA%\Event TRAINer`.

<details>
<summary>Windows with Python, for the newest state of the code</summary>

1. Install Python 3.12 or newer from <https://www.python.org/downloads/>. Tick **Add python.exe to PATH** if you see it.
2. Click the green **Code** button on the [project page](https://github.com/Chrizzle1507/event-trainer), then
   **Download ZIP**. Right-click the file and choose **Extract All**.
3. Open the folder and double-click `start.bat`. The first start installs the packages and takes a minute or two.

Your data is kept in the `data` folder inside. It is separate from the data of the program above.

</details>

### macOS

1. **Download** the file for your Mac. The Apple menu, **About This Mac**, tells you which one you have:
   - "Chip Apple M1" or newer: [Event-TRAINer-Mac.zip](https://github.com/Chrizzle1507/event-trainer/releases/latest/download/Event-TRAINer-Mac.zip)
   - "Processor Intel": [Event-TRAINer-Mac-Intel.zip](https://github.com/Chrizzle1507/event-trainer/releases/latest/download/Event-TRAINer-Mac-Intel.zip)
2. **Unpack it** with a double-click, if Safari has not done that already, and move `Event-TRAINer` to a place where it
   can stay, for example your Documents folder.
3. **Double-click it.** The program is not signed, so macOS blocks it the first time. Close the message, open
   **System Settings, Privacy & Security**, scroll down, choose **Open Anyway** and confirm with your password.
4. A terminal window opens, and after a few seconds (longer the first time) your browser shows the app.

Your data is kept in `Library/Application Support/Event TRAINer` in your home folder.

<details>
<summary>Mac with Python, for the newest state of the code</summary>

1. **Install Python.** Download it from <https://www.python.org/downloads/> (version 3.12 or newer), open the file and
   click through the installation.
2. **Download the app.** On the [project page](https://github.com/Chrizzle1507/event-trainer) click the green
   **Code** button, then **Download ZIP**.
3. **Unpack it.** Double-click the ZIP file and move the folder to a place where it can stay, for example your home folder.
4. **Start it.** Open the folder and double-click `start.command`. macOS blocks it the first time because it comes from
   the internet. Close the message, open **System Settings, Privacy & Security**, scroll down, choose **Open Anyway**
   and double-click the file again.
5. A terminal window opens. The first start installs what the app needs and takes a minute or two. Then your browser
   opens <http://127.0.0.1:8771>.

Your data is kept in the `data` folder inside. It is separate from the data of the program above.

</details>

### Linux

Install Python 3.12 or newer, then run `bash start.command` in the folder of the app.

### Every day

- **Start**: double-click `Event-TRAINer`, `start.bat` or `start.command` again.
- **Stop**: close the black window (or the terminal window). The browser page alone does not run the app.
- **Update the program**: stop it and replace the file with the new one. Your data stays.
- **Update the folder**: download the ZIP again and unpack it into a new folder. Stop the app and copy the `data` folder
  from the old folder into the new one, it holds your training, your plan and the Garmin sign-in. If you use your own
  photos, copy those from `static` as well.
- **Remove**: delete the file or the folder, and for the program also the data folder named above.

### If it does not start

| What you see | What helps |
| --- | --- |
| "Python was not found" or "Python 3.12 or newer is needed" | Install the newest version from python.org and start again |
| "The packages could not be installed" | Check your internet connection and start again |
| The browser says the page cannot be reached | Wait ten seconds and reload. The black window (or the terminal window) has to stay open |
| "address already in use" or "only one usage of each socket address" | The app is already running in another window |

The app is developed on Windows. The Mac programs are built and started automatically on Macs at GitHub, but nobody has
clicked through them on a real Mac yet. If something breaks, please open an issue.

## First steps

You need a Garmin Connect account. Without one, see [below](#without-a-garmin-sign-in).

1. Open the **settings** (top right) and sign in to Garmin. If you use two-factor sign-in, the app asks for the code.
2. Use **Reload an older period** to load your history. More history makes the estimates better.
3. Go to **Plan** and add an event. The app reads your level from your recordings and recommends how many runs, rides,
   swims and strength sessions fit your goal and your days. You can change that week, also later.

### Where the app gets your level from

With at least six weeks of recordings and four sessions of a sport, your level comes from the data: how often, how much,
how long and how fast. You cannot enter a higher level by hand, and a race result only counts if it fits your runs. The
app asks only what a watch does not know, for example your time per day or an injury. If there is too little data, it asks
for your training of the last six weeks and switches to the recordings later.

New activities are loaded with the button at the top right.

Every page has its own address for bookmarks, for example <http://127.0.0.1:8771/plan>,
`/analysis/running` or `/map`.

### Your own photos

The start page and the end of the plan can show a photo. This works if you run the app from the folder with Python.
The downloaded program cannot show photos yet.

1. Save your photos in the folder `static` as `photo-start.jpg` (start page) and `photo-finish.jpg` (end of the plan).
   They have to be JPG files with exactly these names. Landscape format fits best.
2. Reload the page with Ctrl+F5 (Mac: Cmd+Shift+R).

To show no photo again, delete the two files. Photos are never uploaded, git leaves them out, too.

### Without a Garmin sign-in

Export your activity list as CSV in Garmin Connect and enter the folder under
**Settings, Import from files**. For `.fit` files, also install `fitparse`:

```bash
.venv/Scripts/python.exe -m pip install fitparse   # macOS/Linux: .venv/bin/python
```

## Privacy

- Your data is stored on your computer, in the file `trainer.db`. The folder depends on how you start the app:

  | You use | Folder |
  | --- | --- |
  | The program on Windows | `%LOCALAPPDATA%\Event TRAINer` |
  | The program on a Mac | `Library/Application Support/Event TRAINer` in your home folder |
  | The folder with Python | `data` inside the app folder, excluded from git |

- Sleep, resting heart rate and HRV are only loaded if you switch that on. After switching it off you can delete them.
- Your Garmin password is used once to sign in and is not stored. A session token is kept in `.garmin_token` in the same folder.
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
  trend.py         your form day by day, the paces of the plan come from it
  outlook.py       is the goal realistic, notes on weak points, recommended week, race day
  focus.py         training without an event
  recovery.py      the days after a race
  race.py          goal check and race-day plan
  analytics.py     training load, race predictions, zones, personal bests
  nights.py        optional: sleep, resting heart rate and HRV
  insights.py      analysis pages and the graphics on the start page
  garmin_sync.py   Garmin sign-in, sync and sending workouts
  indoor.py        hands bike sessions to Indoor TRAINer, if it runs
  resize.py        makes a session shorter or longer when you ask for it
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
