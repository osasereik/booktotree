# booktotree records counter

Tracks the books I work on in the book-to-tree Review Console and the number
of individuals in each, grouped by week (Monday-Sunday) and by half-month pay
period (1st-15th, 16th-end), with time credited, time left against a target,
and the pace needed to reach it. The window has a selector for each.

## Run

- Window: `python booktotree_gui.py` (or double-click `booktotree_autorun.bat`)
- Console, on a timer: `python booktotree_counter.py`
- Console, one check: `python booktotree_counter.py --once`

Needs Python 3.8+. The window's icon by the clock and its notifications need
one package, `pip install pystray`; without it the window still works, but it
stops checking when it is closed.

## While it is running

- A small dark panel stays on top of other windows and shows today's hours
  against the day's 8 and this week's against the week's 40. Green is progress
  towards the target, blue is anything past it. Drag it anywhere (the spot is
  remembered), double-click it to open the window, right-click it for a menu.
  Switch it off on the Settings tab or from the icon's menu.
- Closing the window leaves it running as a green "bt" icon by the clock.
  Click the icon to open the window; right-click it to check now, to show or
  hide the panel, or to quit. Hover over it for today's and this week's hours.
- Only one copy runs at a time. Starting it again brings up the window of the
  copy that is already running.
- A Windows notification appears when a book is grabbed for you.
- In Task Manager it shows as **Python** (Details tab: `pythonw.exe`), with
  the window name "booktotree records counter".
- To have it open each time you sign in to Windows, tick "Start when I sign in
  to Windows" on the Settings tab.

## Settings

Settings and usernames are kept in `config.json`, which is created on first
run and is not committed. Passwords are not in that file: they are kept in
Windows Credential Manager (Control Panel > Credential Manager > Windows
Credentials, under "booktotree"). A password left in `config.json` by an older
version is moved there the first time it is needed.

- `check_interval_minutes` - how often to check the server (default 30)
- `minutes_per_1000_names` - time credited per 1000 individuals (default 30)
- `target_hours_per_week` - hours to reach in each week (default 40), taken as
  five working days, Monday to Friday (8 hours a day). A pay period's target
  is 8 hours for each weekday in it, so 1-15 Dec 2026 (11 weekdays) is 88
  hours. Work done on any day counts, weekends included
- `days_off` - public holidays and leave, as dates (`["2026-12-25"]`). Each
  one that falls on a weekday takes 8 hours off the target of its week and
  its pay period. Edit them with the Days off button on the Settings tab
- `auto_claim` - grab the free book with the most individuals when not
  holding one (default true)
- `min_book_individuals`, `max_book_individuals` - the smallest and largest
  book to grab, counted in individuals (default 0 = no limit)
- `reviewer_username` - your sign-in for the reviewer role (set it with the
  Reviewer sign-in button on the Settings tab). It is used only to grab a
  book: when a lead is not holding a book and no lead book can be taken, it
  signs in as reviewer, takes the free reviewer book with the most individuals
  and signs out again. Everything else, counting included, uses the main
  sign-in
- `reviewer_fallback` - grab a reviewer book that way (default true; does
  nothing until the reviewer details are saved)
- `notify_on_grab` - show a notification when a book is grabbed (default true)
- `close_to_tray` - closing the window keeps it running by the clock (default
  true)
- `show_widget` - show the floating panel (default true); `widget_pos` is
  where it was last dragged to

## Output

`records_log.csv`, `period_summary.txt`, one file per week in `weeks/` and one
per pay period in `periods/`. The window also keeps what it shows on its
Activity tab in `activity_log.txt`. These are personal records and are not
committed.
