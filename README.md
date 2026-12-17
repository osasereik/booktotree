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

## On Linux

The programs were written on Windows. They also run on Linux (set up and
tried on Fedora with GNOME).

- Once, in a terminal in this folder: `./setup_linux.sh`. It installs what
  the counter window needs (it asks for your password), makes the folder's
  own Python in `.venv`, and adds the four programs to the applications menu.
  Run it again if the folder is moved.
- Start them from the applications menu (search for "booktotree"), or in a
  terminal: `./booktotree.sh` for the counter window, `./booktotree.sh review`,
  `./booktotree.sh tree`, `./booktotree.sh extract`, and
  `./booktotree.sh console` for the counter without a window (add `--once`
  for one check). `python booktotree_gui.py` on its own does not work there:
  the system's Python does not have the window's packages, `.venv` does.
- Passwords are kept in the desktop keyring (the "Passwords and Keys" app
  shows them, as "booktotree: sign-in"), where Windows uses Credential
  Manager.
- GNOME has no place for an icon by the clock until its "AppIndicator and
  KStatusNotifierItem Support" extension is on. The setup installs it and
  switches it on, and it shows from the next log-in. Clicking the icon opens
  its menu; "Open booktotree" is the first line. Without the icon, closing
  the window stops the counter, so minimise it instead.
- Notifications are the desktop's own, and work with or without the icon.
- "Start when I sign in" on the Settings tab puts the counter in the
  desktop's autostart folder (`~/.config/autostart/booktotree.desktop`).
- The review windows open in Edge, Chrome or Chromium, and keep their
  browser profile, page scans and log in `~/.local/share/booktotree-review`
  (`-tree`, `-extract`) where Windows uses `%LOCALAPPDATA%`.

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
  book: when a lead holds no book as reviewer and one is free, it signs in as
  reviewer, takes the free reviewer book with the most individuals and signs
  out again. It does this whether or not a lead book is held, so a lead keeps
  one book of each kind. Everything else, counting included, uses the main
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
  `minutes_per_1000_names`. Every review is credited, on its own date: a book
  reviewed at extraction and later at merge counts twice, each time on the day
  of that review, and so does a book that was sent back and reviewed again.
  This is how the site's leaderboard counts too. The site's official
  review-hours page is for admins only, so the app cannot read it to compare.
- **Reviews done** on the Progress tab, and the list under it, have one line
  for each review in the chosen week or pay period, so a book can be there
  more than once. A book you are holding is listed as in progress whether or
  not you have reviewed it before.
- **Stage** and **Reviewed as** come from your review history: extraction,
  merge or tree, and lead or reviewer. The list on the Progress tab shows both
  for each review, and for a book in progress whether you hold it as lead or
  as reviewer. On the All books tab a book reviewed at two stages lists both,
  with the date of its latest review.
- **On the site** is the site's own timer for each review. It only runs while
  the book's tab is in front, so it is a rough figure and usually well under
  the credited time. It is shown for interest; nothing is credited from it.
  The Progress tab has a tile, "Recorded by the site", with the total for the
  chosen week or pay period, and each book's own figure is in the list under
  it. The site only gives back the latest 500 reviews, so weeks from before
  the app started keeping these have none.
- **Place** is your position on the site's leaderboard, which counts reviews:
  a book counts each time it is reviewed.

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

# booktotree review window (the Review Console with Claude or Gemini beside it)

A second, separate app. It opens the real Review Console in its own window
with a Claude panel on the right, so a merge review no longer means taking
screenshots of a bucket's warning and of the pages and pasting them into
Claude by hand.

## Run

- `python booktotree_review.py` (or double-click `booktotree_review.bat`)
- Sign in to the Review Console in the window as usual. The window keeps its
  own sign-in, separate from your browser.

Needs Python 3.8+, Microsoft Edge (or Chrome), and Claude Code installed and
signed in on this computer (`npm install -g @anthropic-ai/claude-code`, then
run `claude` once). Claude answers through that sign-in: there is no API key
and no separate bill; questions count against your normal Claude usage.
Gemini can answer instead of Claude; see "Using Gemini instead of Claude"
below for what that needs.
Pillow (`pip install pillow`) is optional but recommended: with it, a scan of
two facing pages is sent as two halves so small print stays readable.

## Using it

- **Click a warning on the site (the ⚠ in a bucket) and Claude starts on it
  by itself.** The panel recognises the warning that opened, sends Claude
  that warning with the site's guidance for it, the bucket's groups and
  records, and the scans of the pages the warning names and the pages of the
  people it involves. No screenshots, no button to press. Clicking a warning
  that already has an answer shows that earlier answer instead of asking
  again (press **Ask again** for a fresh look).
- **Every click on a ⚠ also brings up a "You clicked" box at the top of the
  panel**, whatever else the panel is showing. The site's box lists every
  warning on that person, and the panel's box lists the same ones, each with
  its own **Ask** button for asking about that warning alone, and **Ask about
  all** when there is more than one. It stays there after the site's box
  shuts, until you click another ⚠, leave the bucket, or put it away with ✕.
  It comes up for a warning you asked about before, for one clicked a second
  time, and for one on a person this bucket does not list itself (someone
  listed under another name, or in the site's "No name group"); such a
  warning is asked about with its own pages.
- If those pages do not settle it (a family list on the page before, an entry
  cut off at the bottom of a scan), Claude asks for the page it needs and the
  app fetches and sends it straight away, up to twice per question. The panel
  shows "Fetched page 13 for Claude" when this happens.
- Each warning in the panel also has its own **Ask** button, for asking about
  one warning without clicking it on the site.
- Both can be switched off in the settings ("Ask Claude as soon as I click a
  warning on the site", "Let Claude fetch the other pages it needs without
  asking me"). With the first off, clicking a warning ticks it and its pages
  in the panel and shows the "You clicked" box, ready for you to press Ask.
- Open a bucket in a merge review. The panel shows the bucket, the warnings
  the site raises on it, and the pages its records come from. Warnings that
  are still open are ticked, and so are the pages they name; a green dot marks
  a page you have opened while in this bucket. Tick or untick, add any other
  page number, add a note if you like, and press **Ask Claude about this
  bucket** (Alt+A).
- Claude is sent the bucket's groups and records, the ticked warnings with the
  site's own guidance for them, the ticked page scans at full size, and any
  text you have highlighted on the site. The answer appears as it is written;
  ask follow-ups underneath, or press Stop.
- The answer starts with the verdict and the button to press, then what each
  page prints, what went wrong, and the steps to take on the site.
- To send another page yourself, type its number in **+ pages** beside the
  follow-up box and press Send: the scan goes into the same conversation.
  When Claude has already asked twice for more pages, a **Send** button
  appears under its answer for the pages it still wants.
- Claude keeps short notes about each book (who a person is, a way the book
  keeps being misread) and gets them back with every later question about that
  book, so it does not start from nothing in the next bucket. New notes show
  under the answer as "Remembered for this book". Read, correct or delete them
  in the settings.
- Earlier answers for a bucket are kept and shown when you come back to it.
- The three-lines button lists **every earlier answer**, newest first, whatever
  bucket is open now. Use it when an answer told you to go to another bucket,
  do something there and come back: the instruction is still there to read.
  "This book only" narrows the list to the book you are in.
- Away from a bucket (an extraction page, tree review) you can still type a
  question and add page numbers; Claude is sent the text on screen instead.
- The gear opens the settings: which assistant answers (Claude or Gemini),
  the model, how hard it thinks, and the
  **instructions for Claude**, which are sent with every question. Paste your
  own review rules there (for example the instructions from your Claude
  project) to replace the built-in ones.
- Drag the bar between the site and the panel to resize it; Alt+C hides and
  shows the panel; the round arrow reloads the site.
- A line under the panel's title shows **the site's own timer** for the bucket
  or page that is open, for example "3:12 on this bucket". The site sends
  that figure only when you mark the bucket reviewed; the line then reads
  "3:40 sent to the site for this bucket". The panel only reads the timer; it
  cannot set it. The count starts again from zero if the site is reloaded or
  you leave the review screen, so when time has been counted and not yet
  sent, F5, Ctrl+R and the round arrow ask before reloading. Closing the
  window does not ask.
- The two-squares button opens **a second window** of the Review Console, for
  looking something up without leaving the bucket. The first window's page
  stays as it is, so the site's timer keeps its count; the site may pause it
  while the first window is completely covered. The second window is a
  separate address (`localhost` instead of `127.0.0.1`), so it asks you to
  sign in the first time, and nothing you open there changes what the panel
  is showing.
- With an answer on screen, drag the bar between the warnings and the answer
  to give either more room; double-click it to go back to the automatic size.

## Auto review: the changes made for you

Off until you switch it on, and only in this window (`./booktotree.sh review`,
"booktotree merge review" in the applications menu): the tree and extraction
windows still only read. The switch is the **Auto: off** button at the top of
the panel, beside the model's name; click it and it turns blue and reads
**Auto: on**. The settings (the gear) have the same switch and its two extra
choices. With it on, an answer is acted on at once, as you, without asking
first.

- **What it does on the site.** Moves rows to another group or splits them
  off as a new person; stars the right value (a father, a mother, a date, a
  place); takes off a parent the book does not give ("Remove"), a parent the
  tree inferred ("Not their parent") or a marriage that is not theirs. With
  its own tick, on to begin with: joins a row to a person in another bucket
  ("Elsewhere?"). With its own tick, off to begin with: answers a warning,
  with its OK button or with "Not ok, publish anyway" and a note. Those
  answers are recorded on the site under your name, as if you had pressed
  the button.
- **What it leaves to you.** Marking a bucket reviewed, approving, rejecting,
  correcting a page, and anything the assistant is not sure of: that it
  still tells you, under "Left for you".
- **Under the answer** a box lists each change: done, not needed, or NOT
  done and why. Each one is read back from the site before it counts as
  done. The box also says whether the site still lists the warning, and has
  **Put these changes back**, which returns the groups, stars and answers to
  what they were before that answer.
- A warning is only answered when every change before it in the same answer
  went through, and never for a kind the site refuses "Not ok" for.
- The site's page then reads the bucket again by itself. If it cannot, the
  box says so: pick the bucket again in the site's bucket list. Until the
  page has read it, a group change made on the page is refused instead of
  saved, because the page would send its old group numbers and undo the
  changes.
- Everything it did is kept in `review_assistant/changes.jsonl`, and with the
  answer in the list of earlier answers.
- It sends the site the same requests the site's own buttons send, and only
  those eight kinds; nothing else can be sent.
- It is the assistant's reading of the page, acted on. Look at the box after
  each answer, and at the bucket before you mark it reviewed.

## When the earlier reviewer marked something correct that is not

For a lead checking a first reviewer's work. On the site such a warning reads
"Marked correct by Jared".

- In the panel, a warning the earlier reviewer answered with the OK button
  shows "marked correct by Jared · to check" and is ticked like an open
  warning, so **Ask about this bucket** covers it. Clicking that warning on
  the site asks about it by itself, as with any other warning.
- Claude (or Gemini) is told who gave the answer and asked whether the page
  scans bear it out. When a scan shows the answer is wrong, the reason is
  saved with a copy of that page's scan (two pages at most), and a box under
  the answer says so. Nothing is saved when the assistant is unsure, when the
  page was not sent, or when the answer holds.
- The flag button lists what is saved for the book that is open: the bucket,
  the warning, who marked it, the page and the reason. **Open the report**
  shows them on one page with the page scans, which can be printed or saved
  as a PDF; **Open the folder** shows the files. **Remove** deletes one, for
  when you have read the page and the reviewer was right after all.
- This is the assistant's reading, not a finding of the site: read the page
  before you pass one on. Nothing is sent to the site or to the reviewer; the
  mark on the site stays as it is until you change it there yourself.
- A warning answered "Not ok, publish anyway" is not treated this way, and
  neither is your own answer. As a first reviewer (not a lead) nothing is
  saved.

## Using Gemini instead of Claude

- In the settings, **Assistant** chooses who answers. The choice takes
  effect with the next question you ask; follow-ups in a conversation stay
  with the assistant that started it. Everything above that says "Claude"
  works the same way with Gemini: clicked warnings, fetching further pages,
  the notes kept for each book, earlier answers. The panel's title shows who
  is answering.
- Gemini answers through Google's Antigravity program (`agy`), which must be
  installed on this computer and signed in with your Google account (run
  `agy` once in a terminal to sign in). There is no API key; questions count
  against that account's Gemini allowance, which `agy usage` shows. The app
  runs Antigravity as it is and reads its answer; it does not take or use the
  Google sign-in itself.
- **Gemini model** lists the models your account offers, as `agy models`
  reports them.
- Antigravity accepts text only, so for each conversation the app puts copies
  of the page scans being sent in a folder of their own under
  `%LOCALAPPDATA%\booktotree-review\gemini`, and Gemini opens them from
  there. The folder is deleted when the conversation is cleared or the window
  closes, and anything left behind is deleted at the next start.
- Gemini is started with running commands, writing files, opening web
  addresses and add-on servers all refused, and with no access outside that
  folder. Antigravity has no switch for its web search, so Gemini is told not
  to use it; if it uses anything other than reading the scans, a line under
  the answer names what it used, and that answer should be checked against
  the pages.
- Antigravity keeps its own record of each conversation under
  `%USERPROFILE%\.gemini\antigravity-cli`. The app cannot turn that off; the
  record holds the bucket's records and the answer, like any conversation you
  have in Antigravity yourself.

## What it does and does not do

- The window shows the site through a small pass-through on this computer
  (`127.0.0.1:47651`). Everything the site's own page sends and receives goes
  through unchanged: your edits, your review marks and the site's timer are
  exactly what they would be in a browser.
- One thing is fetched on the page's behalf: a page scan. The site answers a
  request for a scan by pointing to its storage, and the storage hands scans
  only to a page at the site's own address, which a page shown in this window
  is not. So the window fetches the scan from where the site pointed and
  gives the page that picture. It is the same picture, and nothing is sent
  to the site that would not be sent otherwise.
- Unless auto review is switched on (see above), the panel only ever reads
  from the site (the bucket, the warning report, the scans). It cannot
  change anything there; you act on Claude's advice yourself, in the site.
- Your sign-in is held in memory while the window is open and never written
  to disk.
- A page scan is downloaded the first time a question needs it and saved in
  `%LOCALAPPDATA%\booktotree-review\scans`. After that it is read from there,
  in the same bucket or any other, also after the window has been closed and
  opened again. Pages no question has needed are never downloaded. A saved
  page not used for 30 days is deleted, the settings show how much is saved,
  and "Delete the saved pages" there removes them all.
- Claude decides from the page images. The records and any text on screen
  only tell it where to look; it is told never to treat them as proof of what
  the book prints.
- What goes to Claude (or Gemini, when it is chosen) is what you used to
  paste by hand: the bucket and the page scans. To recognise a clicked
  warning, the panel reads the box the site opens for it; it does not click
  or type anything there.

## Files

- `booktotree_review.py`, `review_ui/` - the app and its panel.
- `review_assistant/` (not committed) - your settings, your own instructions
  for Claude (`instructions.txt`), past answers (`answers.jsonl`), the
  notes kept for each book (`book_notes/`), and the earlier reviewer's wrong
  answers (`wrong_answers/`, one folder per book: `report.html`, the page
  copies and `cases.json`).

# booktotree tree review window (tree review with Claude or Gemini beside it)

A third app, for the last check of a book: tree review, where you go through
the family tree person by person. It is the review window above looking at a
person where that one looks at a bucket: the same pass-through, the same
panel, the same assistants.

## Run

- `python booktotree_tree.py` (or double-click `booktotree_tree.bat`)
- Sign in to the Review Console in the window and open a book from the Tree
  review tab. The window keeps its own sign-in, separate from your browser
  and from the review window, and both windows can be open at once.

It needs what the review window needs, and `booktotree_review.py` and
`review_ui/` beside it. The first time it starts it takes the assistant and
model you chose in the review window.

## Using it

- **Open a person and the panel follows.** It shows their name, sex, years,
  how many records they are built from and how big their family is, the
  warnings on them, and their pages.
- **Click the ⚠ beside the name and the assistant starts on that warning**,
  with the pages the warning names. Clicking a relative's ⚠ on the same page
  lists that warning under "You clicked" without leaving the person.
- **Ask about this person** with nothing ticked asks for the whole check: are
  the records all this one person, are the facts, parents, spouses and
  children what the pages print, and can "Person review done" be pressed.
- The assistant is sent what the person's page shows: the facts as printed
  and as sent to FamilySearch, the parents with brothers and sisters, the
  spouses with marriages and children, who was left out, changes already made
  on the person, the people listed under "Same person elsewhere?", the
  person's own records on the pages you tick, and those page scans. Its
  answer names the site's own controls ("split off…", "Same person — join…",
  "Change X's father…", "Needs a fix…").
- **First pass or lead pass.** The question says which one the book is in. On
  the first pass a real mistake gets a note to paste into "Needs a fix…". On
  the lead pass the first reviewer's answers are marked "to check", their
  "Needs a fix" notes are shown with the warning, and an answer the page does
  not bear out is kept under the flag button with a copy of the page, as in
  the review window.
- Everything else (follow-up questions, more pages, earlier answers, your own
  instructions, Gemini) works as in the review window.

## What it does and does not do

- The same rules as the review window. The site's own traffic goes through
  unchanged on `127.0.0.1:47652`, and the panel only reads: it cannot answer
  a warning, mark a person, join, split, approve or reject. You press the
  site's buttons yourself.
- The page scans already downloaded and the notes kept for each book are
  shared with the review window, so a page read in merge review is not
  downloaded again. Settings, instructions and earlier answers are kept
  apart.

## Files

- `booktotree_tree.py`, `booktotree_tree.bat` - the app. The panel is
  `review_ui/`, shared with the review window.
- `tree_assistant/` (not committed) - its settings, your own tree review
  instructions (`instructions.txt`), past answers (`answers.jsonl`) and the
  earlier reviewer's wrong answers (`wrong_answers/`).

# booktotree extraction review window (extraction review with Claude or Gemini beside it)

A fourth app, for the first check of a book: extraction review, where you go
through the records page by page beside the scan. It is the review window
above looking at a page where that one looks at a bucket: the same
pass-through, the same panel, the same assistants.

## Run

- `python booktotree_extract.py` (or double-click `booktotree_extract.bat`)
- Sign in to the Review Console in the window and open a book from the
  Extraction review tab. The window keeps its own sign-in, separate from
  your browser and from the other two windows, and all three can be open at
  once.

It needs what the review window needs, and `booktotree_review.py` and
`review_ui/` beside it. The first time it starts it takes the assistant and
model you chose in the review window.

## Using it

- **Open a page and the panel follows.** It shows the page number, how many
  records are on it and whether it is reviewed, and what the site flags on
  it: dates that need checking, a parent or spouse who may be of another
  generation, a same-sex couple, two-digit years, a person before the family
  records begin, and comments still open.
- **Ask about this page** with nothing ticked asks for the whole check: is
  every person on the scan in a row, is each row what the page prints, are
  parents and spouses linked to the right records, and can "Page review
  done" be pressed. Ticking a flag asks about that flag.
- The assistant is sent what the page shows: every row as it stands now
  (with your changes, deleted rows, added rows and comments), the records on
  other pages that these rows point at, the machine's transcript of the
  page, the site's own help on the columns in use, and the page scans you
  tick. Its answer names the site's own controls ("Delete", "Insert row
  below", "Comment", "Page review done").
- **First pass or lead pass.** The question says which one the book is in.
  On the lead pass the panel also lists what the reviewer changed on the
  page, so those changes are what gets checked.
- Everything else (follow-up questions, more pages, earlier answers, your own
  instructions, Gemini, the back and forward buttons) works as in the review
  window.

## What it does and does not do

- The same rules as the review window. The site's own traffic goes through
  unchanged on `127.0.0.1:47653`, and the panel only reads: it cannot edit a
  row, save, mark a page, approve or reject. You press the site's buttons
  yourself.
- The site is slow, so the panel asks it for as little as it can. What the
  site sends the window when a page opens (the records, the transcript, the
  book's page list, the column help) is read as it passes through and used
  again, instead of being asked for a second time.
- The page scans already downloaded and the notes kept for each book are
  shared with the other two windows. Settings, instructions and earlier
  answers are kept apart.

## Files

- `booktotree_extract.py`, `booktotree_extract.bat` - the app. The panel is
  `review_ui/`, shared with the review window.
- `extract_assistant/` (not committed) - its settings, your own extraction
  review instructions (`instructions.txt`) and past answers
  (`answers.jsonl`).
