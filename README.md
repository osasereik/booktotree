# booktotree records counter

Tracks the books I work on in the book-to-tree Review Console and the number
of individuals in each, grouped by week (Monday-Sunday) and by half-month pay
period (1st-15th, 16th-end), with time credited and time left against a
target. The window has a selector for each.

## Run

- Window: `python booktotree_gui.py` (or double-click `booktotree_autorun.bat`)
- Console, on a timer: `python booktotree_counter.py`
- Console, one check: `python booktotree_counter.py --once`

Needs Python 3.8+ with no extra packages.

## Settings

Sign-in details and settings are kept in `config.json`, which is created on
first run and is not committed:

- `check_interval_minutes` - how often to check the server (default 30)
- `minutes_per_1000_names` - time credited per 1000 individuals (default 30)
- `target_hours_per_week` - hours to reach in each week (default 40), taken as
  five working days, Monday to Friday (8 hours a day). A pay period's target
  is 8 hours for each weekday in it, so 1-15 Dec 2026 (11 weekdays) is 88
  hours. Work done on any day counts, weekends included
- `auto_claim` - grab the free book with the most individuals when not holding one (default true)

- `reviewer_username`, `reviewer_password` - your sign-in for the reviewer
  role (set it with the Reviewer sign-in button on the Settings tab). It is
  used only to grab a book: when a lead is not holding a book and no lead book
  can be taken, it signs in as reviewer, takes the free reviewer book with the
  most individuals and signs out again. Everything else, counting included,
  uses the main sign-in
- `reviewer_fallback` - grab a reviewer book that way (default true; does
  nothing until the reviewer details are saved)

## Output

`records_log.csv`, `period_summary.txt`, one file per week in `weeks/` and one
per pay period in `periods/`. These are personal records and are not committed.
