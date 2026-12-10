# booktotree records counter

Tracks the books I work on in the book-to-tree Review Console and the number
of individuals in each, grouped into half-month periods (1st-15th, 16th-end),
with time credited and time left against a target.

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
- `target_hours_per_period` - hours to reach in each period (default 40)
- `auto_claim` - grab the free book with the most individuals when not holding one (default true)

## Output

`records_log.csv`, `period_summary.txt` and one file per period in `periods/`.
These are personal records and are not committed.
