# Football Attendance

A web app that runs a weekly football match: players answer whether they're coming, a waiting
list fills free spots, and the organiser makes balanced teams and saves the result.
Built with Flask and SQLite, with plain JavaScript and CSS on the pages.

**[Try it in your browser](https://s0nnyc.github.io/football-attendance-portfolio/)**.
There is nothing to install and no account. The admin PIN is `demo-only`.

This is the public edition of an app used by a real group. It has the same pages, rules and
look, with made-up players, and no code that can send an email.

## What to try

1. Pick **Cora Boots** and drag the ball to "I'm in". She takes the last of 16 spots, so the
   floodlights come on.
2. Switch to **Max Matchday** and join the waiting list. Then take someone out and watch who
   moves up.
3. Open **Admin** and follow the week: close sign-up, make teams, drag players between them,
   send the teams and save the result.
4. Look at **Matches** and **Players** for the season so far.
5. After making teams, open **Preview the email** to see what players would receive.

## How the browser demo works

The demo is the real Flask app, not a copy written in JavaScript. [Pyodide](https://pyodide.org)
runs Python inside the page, and a service worker hands the app's requests to it. Changes
are saved in the visitor's own browser. "Start again" brings the sample back.

`scripts/build_browser_demo.py` puts everything into `_site/` as plain files. A merge to
`main` runs the tests, builds the demo and publishes it to GitHub Pages
(`.github/workflows/pages.yml`).

```sh
python scripts/build_browser_demo.py
python -m http.server --directory _site 8000
```

It also works on any other https host. The host must allow WebAssembly, so a
Content-Security-Policy needs `'wasm-unsafe-eval'` in `script-src`.

## Run it with Python

Requires Python 3.11 or newer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

On Windows use `.\.venv\Scripts\python.exe` instead of `.venv/bin/python`. Then open
<http://127.0.0.1:5000/>. To go back to the sample data, stop the app and delete
`attendance.db`. Settings and their defaults are in `.env.example`; put your own in `.env`.

## Where things are

- `app.py`: pages, sign-up, the organiser's week, team balancing and results.
- `src/football_attendance/`: settings, database, dates, PIN lockout, backups, season table
  and the sample data.
- `templates/`, `static/`: pages, styles and scripts.
- `browser/`: what the browser demo adds around the app.
- `tests/`: run with `pip install -r requirements-dev.txt` and `python -m pytest`.

## Rules worth a look

- The last spot can't be given away twice: answers take a database write lock first.
- The waiting list is first come, first served, and a freed spot is filled at once.
- Teams are balanced by rating plus 0.2 for each win and minus 0.2 for each loss, with one
  goalkeeper on each side.
- A saved result updates the scores once and can be undone.
- Forms carry CSRF tokens, and five wrong PINs lock that address out for 15 minutes.
- A failed request saves nothing.

## Left out of this edition

Email sending, the private endpoint behind it, hosting and deployment files, the offline
landing page, and all real data. The weekly reset is turned off so the sample stays put.
See [SECURITY.md](SECURITY.md).

Licensed under the [MIT License](LICENSE). The Barlow fonts are under the
[SIL Open Font License](static/fonts/OFL.txt). The published demo includes Pyodide (MPL 2.0)
and Python packages under their own licences.
