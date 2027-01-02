# Event TRAINer: notes for Claude

A local web app that reads Garmin training data and plans week by week towards a race or a focus. FastAPI, SQLite and
plain JavaScript, no build step. What it does, how to install it and what each file is for: see [README.md](README.md),
section "Project layout".

## This repository is public

- Never commit personal data: names, email addresses, places, tokens, real activities, gear names or private photos.
  `data/`, `static/photo-*.jpg` and `static/local.css` are ignored by git and must stay that way. Read your diff before every push.
- The app shows no photos. If `static/local.css` exists, `main.py` loads it after `style.css`: changes to the look that the
  maintainer keeps on one computer. Do not offer or document it for others.
- Screenshots in `docs/` show invented training data only.
- Everything here is in English: code, comments, README, commit messages. In the chat, answer in the language the
  maintainer writes in, usually German.

## Run and test

```bash
python -m venv .venv && .venv/bin/python -m pip install -r requirements.txt     # Windows: .venv/Scripts/python.exe
.venv/bin/python -m unittest                                                    # all tests, about a minute
EVENT_TRAINER_DATA=/tmp/trainer .venv/bin/python packaging/start_app.py --no-browser    # http://127.0.0.1:8771, empty database
```

- Python 3.12 or newer. Run the whole test suite in one go before a push. Single files can hide problems with caches
  that are shared between tests.
- The tests use made-up runners and a calendar of their own (`tests/base.py`). After a change to the training logic also
  try it on unusual people: beginners, breaks, very short or very long preparation. `tests/test_people.py` is a start.
- There is no real Garmin account or training history in a fresh clone. Say so if something could not be tried. Tests
  never talk to Garmin.
- Look at changes of the page in a browser, on a wide screen and at phone width (390 px), in light and dark.

## Things that are easy to break

- **Texts and languages.** Code speaks English: `tr("Long run ({km} km)", km=12)` in Python, ``T`${n} days ago` `` in
  `app.js`. Every text needs its German line in `app/locales/de.json`, under `server` for Python and `ui` for the page
  (values in `ui` keys are `{0}`, `{1}`). The tests check only the Python texts, so check `app.js` yourself.
- **Titles are data.** Session titles are stored in the database and compared in the logic. If you rename one, add the
  old names to `RENAMED` in `app/i18n.py`.
- **The watch reads the texts.** `garmin_sync.py` takes repeats, minutes, watts and paces out of the texts in
  `workouts.py`. Sessions from `library.py` carry their own `blocks`. Every step on the watch needs a length and a target,
  only hill sprints have no target.
- **Browser cache.** After a change to `app.js` or `style.css`, raise `?v=` in `templates/index.html`.
- **Server cache.** Answers are cached in `main.py` (`@cached`) until the database changes. Python and locale changes
  need a restart.
- **Page addresses** are listed twice, in `static/app.js` and in `app/main.py`.
- **Access.** The app has no login. It must stay on `127.0.0.1`, and the host and origin check in `main.py` must stay.

## Training rules

These are decisions of the maintainer. Do not change them without asking.

- The plan follows what somebody really trained. With enough recordings (`athlete.recorded`) the data beats the
  questionnaire, and a higher level cannot be entered by hand.
- A goal out of reach is refused when the plan is made, always together with an offer that works. An ambitious goal only
  gets a warning. Existing plans are never refused or taken away.
- How often and how much somebody trains is their own decision. The app may point out weak spots once, without nagging.
  No "x % behind plan", no warnings about overtraining.
- One full-body strength session of at least 45 minutes a week, on a day of its own if possible and never shortened. Core
  strength is short, optional and a second session on a training day. Full-body strength on the day of hard intervals
  only if the athlete enters it.
- At most two hard endurance sessions a week. Rest days that were set stay free. Missed sessions are not caught up.
- Phases follow the calendar. After a break, training starts again short and easy.
- The running paces follow the form, up and down, with and without a race (`trend.py`): VO₂max of the watch, pulse at the
  same pace, training effect, days without training. New paces come on Mondays, only a break counts at once. A single
  run must never move them much. Races are one voice among others and lose their weight as the form changes.
- The form changes how fast, not what and when: kinds of sessions, training days and the goal stay. The user can hold the paces.
- Learn, but never jump: the plan takes over half of a change every Monday and ignores tiny ones. A gap of a week between two
  runs must hardly show. Before changing a constant in `trend.py`, replay old recordings week by week and count how
  often a change is taken back, how close the paces are to the threshold pace of the watch and to the best runs.
- The app says when the goal comes closer or moves away (`outlook.track`), once and only when two Mondays agree. It never
  changes the goal and never nags.
- A ride counts as hard if Garmin says so or if the watts do: 18 minutes in blocks at 86 % of the FTP of that time
  (`athlete.hard_watts`). A missing reading is not zero watts.
- The FTP follows Garmin with every sync (table `ftp`), unless the user enters an own value.
- Tempo runs and intervals of the coming weeks are planned faster towards the race, never faster than is realistic. A 5 km
  test run belongs into every second recovery week. Before a half marathon or marathon the last one is 10 km on the day
  of the long run (`trial10`), with only easy riding before it. Test changes here on real recordings and with several cycles of
  training and breaks, not only on one made-up runner.
- The maintainer's rule for every marathon plan: never 30 km (or two and a half hours) on three weekends in a row. The middle
  one is shorter (`breather`). No exceptions.
- Nights (sleep, resting heart rate, HRV): `nights.py` judges and explains them, always. `readiness.py` turns them into advice for
  today, only with the second switch in the settings. It never changes the plan without a click, never makes anything harder, offers
  one change a week (rest after three nights of high pulse excepted) and is silent in race weeks and after days without a night.
- `config["build"]` = {"run": 1, "rest": -1}: from the build phase to the peak an easy run more and a rest day less, the taper
  goes back. Nothing else changes: the same hard sessions on the same days. Each week carries its set-up in `counts`.
- VO₂max comes from Garmin only, no own estimate.
- Running and triathlon matter most, pure cycling events least.

## Design and wording

- Simple and calm. Rings, tiles and plain lines, no gauges with scales and needles. Ask before you remove something that
  is shown today.
- Short, plain sentences. No emojis, no slogans, no sentences glued together with dashes. This goes for the app, the
  README and commit messages.
- German dates are dd.mm. with a decimal comma. German texts say "du".
- The first page is called "Start". "Today" / "Heute" only stands for the current day.
- No paid services, no AI chat inside the app, no server that has to be rented.

## Git and releases

- More than one session may work on this repository. Run `git fetch` before you start and before you push. Never rewrite
  the history of `main` and never force push.
- Keep commits small and say in the message what changed for the user. Tests run on Windows, macOS and Linux after every
  push.
- A tag like `v1.2` builds the programs for Windows and Mac and publishes them for everybody. **Only push a tag when the
  maintainer clearly asked for a new version.** Changes in `packaging/` are built and tested without publishing.
- When something is new or works differently, update the README in the same commit.
