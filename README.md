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
  towards the target, blue is anything past it. Under those it shows how long
  the hold on the book in hand has left (an amber dot under 4 hours, a red one
  once it has expired), your place on the leaderboard today and this week, and
  the time the site's own timer has recorded for you this week and this pay
  period.
  Drag it anywhere (the spot is remembered), double-click it to open the
  window, right-click it for a menu. Switch it off on the Settings tab or from
  the icon's menu.
- The "On the site" tab shows what the site said at the last check: the book
  you hold (under either sign-in), how far through it you are and when its
  hold ends (a hold lasts 24 hours from opening the book); how many books are
  free to take; your place on the leaderboard today, this week and all-time;
  and the follow-ups leads have raised on your work (double-click one to read
  it in full).
- With live updates on, the window follows the site's own live feed - the one
  that keeps its pages up to date - and checks at once when a book you could
  take comes free, or when you finish or put back the one you hold, instead of
  waiting for the timer. It only reads the feed; at most ten checks in half
  an hour are set off this way.
- Closing the window leaves it running as a green "bt" icon by the clock.
  Click the icon to open the window; right-click it to check now, to show or
  hide the panel, or to quit. Hover over it for today's and this week's hours.
- Only one copy runs at a time. Starting it again brings up the window of the
  copy that is already running.
- A Windows notification appears when a book is grabbed for you, when a hold
  has under 4 hours left, when a book you could take comes free while you are
  holding one, and when a new follow-up is raised on your work. Each can be
  switched off on the Settings tab.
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
- `notify_hold_expiry` - notify when a hold has under 4 hours left (default
  true)
- `notify_free_books` - notify when a book you could take comes free and was
  not grabbed for you: you are holding one, or `auto_claim` is off (default
  true)
- `notify_follow_ups` - notify when a new follow-up is raised on your work
  (default true)
- `live_updates` - follow the site's live feed and check at once when it
  matters (default true)

## What the figures mean

- **Credited time** is the app's own sum: individuals in each book, at
  `minutes_per_1000_names`. A book is credited once, on the date of your first
  review of it. The site's official review-hours page is for admins only, so
  the app cannot read it to compare.
- **Stage** and **Reviewed as** come from your review history: extraction,
  merge or tree, and lead or reviewer. A book reviewed at two stages lists
  both (and is still credited once).
- **On the site** is the site's own timer for each review. It only runs while
  the book's tab is in front, so it is a rough figure and usually well under
  the credited time. It is shown for interest; nothing is credited from it.
  The Progress tab has a tile, "Recorded by the site", with the total for the
  chosen week or pay period, and each book's own figure is in the list under
  it. The site only gives back the latest 500 reviews, so weeks from before
  the app started keeping these have none.
- **Place** is your position on the site's leaderboard, which counts reviews:
  a book counts once for each stage it is reviewed at.

## Output

`records_log.csv`, `period_summary.txt`, one file per week in `weeks/` and one
per pay period in `periods/`. The window also keeps what it shows on its
Activity tab in `activity_log.txt`, and each check saves what the site said
(holds, free books, leaderboard, follow-ups) in `site_status.json`. These are
personal records and are not committed.

The site only gives back your latest 500 reviews, so `records_log.json` is the
one full record of your work. Once a week, before it is next written, a dated
copy is kept in `backups/` (the newest 12 are kept). If the log is ever
damaged, the next check carries on from the newest backup and keeps the
damaged file beside it.
