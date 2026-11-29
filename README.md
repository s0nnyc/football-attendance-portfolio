# Football Attendance

A Flask and SQLite app for organizing weekly football: attendance, goalkeeper selection,
balanced teams, match results, payment tracking, and event history.

Licensed under the [MIT License](LICENSE). Third-party dependencies retain their own licenses.

This repository is a standalone portfolio edition of the redesigned application.
It starts with 20 fictional players and only previews team emails. It contains a new
Git history, independent of the operational repository.

## Run locally

Requires Python 3.11 or newer. Run these commands from this repository's root.

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

macOS / Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

Open <http://127.0.0.1:5000/>. The sample PIN for Admin, Finance, and adding players
is **`demo-only`**, also shown in the demo banner. The app binds to localhost.
No email account, PHP server, cloud service, or production configuration is needed.
The local `.env.example` provides defaults automatically; optional overrides belong
in an untracked `.env` file. OS environment variables take priority.

## Five-minute walkthrough

1. Explore the attendance board: 16 YES players, two waiting, one NO, one unanswered.
2. Open **Admin**, enter `demo-only`, click **Lock**, then **Generate teams**.
3. Review the DARK and WHITE teams, their score totals, and the goalkeeper split.
4. Open **Preview team email** to inspect the recipient list, HTML, and plain text.
   No emails are sent and no delivery status is recorded.
5. Record a match with a Friday date and result; open Match history to inspect it
   and apply the win/loss adjustment. Explore Finance and Manage roster from Admin.

Every player is named `Player 01` through `Player 20`; every sample address uses
`example.com`. The first launch generates the ignored `attendance.db` from
`fixtures/demo_players.csv`. Weekly resets and automatic unlocking are disabled
in this edition so the demo stays predictable between restarts.

To return to the original fixture, stop the app and remove the generated
`attendance.db` from this demo folder, then start it again. Runtime backups are
stored in the ignored `backup_db/` folder. Do not copy an operational database here.

## How it works

- `app.py`: Flask routes, attendance actions, admin workflow, team balancing,
  finances, match recording, and email preview.
- `src/football_attendance/`: configuration, SQLite schema and migrations,
  local-time scheduling, date helpers, and fictional demo seeding.
- `templates/` and `static/`: responsive Jinja templates and CSS.
- `fixtures/demo_players.csv`: reviewable, fictional starter data.
- `tests/`: date/timezone regression tests and demo integration tests.

The app uses CSRF tokens for state-changing requests and PIN-based admin sessions.
Team balancing uses player scores plus win/loss adjustments and attempts to divide
goalkeepers across the two teams. All data stays in the local SQLite database.

Roster admission and the displayed free places use the same saved capacity setting.
Attendance changes and W/L application use SQLite write transactions to protect
capacity and prevent duplicate point updates during simultaneous requests.
Flask closes its shared database connection at the end of each request, including
validation failures and exceptions; uncommitted changes are rolled back.

## Verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

On macOS / Linux use `.venv/bin/python` for the same command.
The tests use temporary databases and cover fictional data, protected previews,
team generation, CSRF, dates, reset boundaries, and blocked network access during
the email workflow. Regression tests also cover changed roster capacity, waiting
list promotion, roster locking, goalkeeper limits, repeated and simultaneous W/L
updates, concurrent signups, connection cleanup, and rollback after failures.

## Scope of this edition

This snapshot follows the `feature/visual-revamp` version, with portfolio-specific
sample data and email previews. Operational PHP landing pages, cron jobs, SMTP
transports, private integration endpoints, cloud deployment files, offline
redirects, personal configuration, mailing lists, databases, virtual environments,
and the previous Git history are excluded.

The sample session key and visible PIN are intended for a local demonstration.
This repository is not configured as an Internet-facing service. See
[SECURITY.md](SECURITY.md) for the credential-rotation boundary and sharing notes.
