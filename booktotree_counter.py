#!/usr/bin/env python3
"""
booktotree records counter
--------------------------
Signs in to the book-to-tree Review Console, finds the book(s) you are
currently working on plus the books in your review history, reads the number
of individuals (people) in each one, and keeps a running log.

Run:      python booktotree_counter.py          keeps running, checks on a timer
          python booktotree_counter.py --once   checks one time and exits

The timer is "check_interval_minutes" in config.json (default 30). Edit the
number and save; the new value is picked up after the next check, no restart.
Outputs (next to this script):
    records_log.csv   one row per book you have worked on, with a TOTAL row
    records_log.json  the same data, used to remember books between runs
    weeks/            one file per week (Monday-Sunday) listing the reviews
                      done in it (a book counts each time it is reviewed),
                      with minutes and hours credited and how much is left to
                      reach the target
    periods/          the same, one file per pay period (1st-15th, 16th-end
                      of month)
    period_summary.txt  the current week's and period's totals at a glance
    site_status.json  what the site said at the last check: the books you
                      hold and when each hold ends, the books free to take,
                      your place on the leaderboard, follow-ups on your work
    backups/          a dated copy of records_log.json, one a week (the site
                      only gives back your latest 500 reviews, so the log is
                      the one full record); the newest 12 are kept
    config.json       your settings and usernames (created on first run).
                      Passwords are not in it: they are kept in Windows
                      Credential Manager.

Settings in config.json:
    check_interval_minutes   how often to check the server (default 30)
    minutes_per_1000_names   time credited per 1000 individuals (default 30)
    target_hours_per_week    hours to reach in each week (default 40), taken
                             as five working days, Monday to Friday (8 hrs
                             a day). A pay period's target is one day's
                             share for each weekday in it. Work done on any
                             day counts, weekends included.
    auto_claim               true/false: when a check finds you are not
                             holding a book, grab the free book with the
                             most individuals (default true)
    reviewer_username        your sign-in for the reviewer role. It is used
    reviewer_password        only to grab a book: when a lead holds no book
                             as reviewer and one is free (whether or not a
                             lead book is held), the script signs in as
                             reviewer, takes it and signs out again. Everything
                             else, counting included, uses the main sign-in.
                             Set them in the window's Settings tab; the
                             password is kept in Windows Credential Manager.
    reviewer_fallback        true/false: grab a reviewer book that way
                             (default true; does nothing until the reviewer
                             details are saved)
    min_book_individuals     smallest and largest book to grab, counted in
    max_book_individuals     individuals (default 0 = no limit)
    days_off                 dates, as ["2026-12-25", ...], that are holidays
                             or leave: they take 8 hrs each off the target
    notify_on_grab           window only: show a Windows notification when a
                             book is grabbed (default true)
    close_to_tray            window only: closing the window keeps it running
                             as an icon by the clock (default true)
    show_widget              window only: show the small always-on-top panel
                             with today's and this week's progress (default
                             true); widget_pos is where you last dragged it
    notify_hold_expiry       window only: notify when a hold on a book has
                             under 4 hours left (default true)
    notify_free_books        window only: notify when a book you could take
                             becomes free while you are holding one, or while
                             auto_claim is off (default true)
    notify_follow_ups        window only: notify when a new follow-up is
                             raised on your work (default true)
    live_updates             window only: follow the site's live feed and
                             check at once when a book you could take comes
                             free or you finish the one you hold, instead of
                             waiting for the timer (default true)

Only one copy runs on a timer at a time: starting a second one brings up the
first instead. Uses only the Python standard library (Python 3.8+).
"""

import calendar
import csv
import getpass
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

BASE_URL = "http://98.88.145.239"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
LOG_JSON = os.path.join(HERE, "records_log.json")
LOG_CSV = os.path.join(HERE, "records_log.csv")
PERIOD_DIR = os.path.join(HERE, "periods")
WEEK_DIR = os.path.join(HERE, "weeks")
SUMMARY_TXT = os.path.join(HERE, "period_summary.txt")
ACTIVITY_LOG = os.path.join(HERE, "activity_log.txt")
STATUS_JSON = os.path.join(HERE, "site_status.json")
BACKUP_DIR = os.path.join(HERE, "backups")
BACKUPS_KEPT = 12
HOLD_WARNING_HOURS = 4     # the site marks a hold "expires soon" at the same point
SITE_EXTRAS_MINUTES = 10   # the leaderboard and follow-ups are re-read no more often
STAGES = ("extraction", "merge", "tree")
INSTANCE_PORT = 47631  # this computer only; shows whether a copy is already running
DEFAULT_INTERVAL_MINUTES = 30
DEFAULTS = {
    "check_interval_minutes": DEFAULT_INTERVAL_MINUTES,
    "minutes_per_1000_names": 30,
    "target_hours_per_week": 40,
    "auto_claim": True,
    "reviewer_fallback": True,
    "min_book_individuals": 0,  # 0 = no limit
    "max_book_individuals": 0,  # 0 = no limit
    "notify_on_grab": True,
    "close_to_tray": True,
    "show_widget": True,
    "notify_hold_expiry": True,
    "notify_free_books": True,
    "notify_follow_ups": True,
    "live_updates": True,
}
RETIRED_SETTINGS = ("target_hours_per_period",)  # the target is per week now


def fill_defaults(cfg):
    """Add any missing settings and drop ones that are no longer used."""
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    cfg.setdefault("days_off", [])
    for k in RETIRED_SETTINGS:
        cfg.pop(k, None)
    return cfg


# ---------------------------------------------------------------- settings
def read_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def write_json(path, data):
    """Write through a temporary file, so a crash can't leave half a file."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def write_config(cfg):
    write_json(CONFIG_PATH, fill_defaults(cfg))


def load_config():
    """Username / password / role from env vars, the saved sign-in, or a prompt."""
    saved = saved_password("password")  # first: it may tidy config.json
    cfg = read_config()

    username = os.environ.get("BOOKTOTREE_USERNAME") or cfg.get("username")
    password = os.environ.get("BOOKTOTREE_PASSWORD") or saved
    role = os.environ.get("BOOKTOTREE_ROLE") or cfg.get("role") or "lead"

    asked = False
    if not username:
        username = input("book-to-tree username: ").strip()
        asked = True
    if not password:
        password = getpass.getpass("book-to-tree password (hidden): ")
        asked = True

    if asked:
        answer = input("Save these so you aren't asked again (password goes in %s)? [y/N] "
                       % password_store())
        if answer.strip().lower().startswith("y"):
            cfg.update({"username": username, "role": role})
            write_config(cfg)
            save_password("password", username, password)
            cfg = read_config()
            print("Saved.")

    # Make sure every setting is there to edit.
    if any(k not in cfg for k in DEFAULTS):
        write_config(cfg)

    return username, password, role


def get_interval():
    """Minutes between checks, re-read from config.json before every wait."""
    try:
        minutes = float(read_config().get("check_interval_minutes", DEFAULT_INTERVAL_MINUTES))
    except (ValueError, TypeError):
        return DEFAULT_INTERVAL_MINUTES
    return minutes if minutes >= 1 else 1  # never faster than once a minute


def get_setting(key):
    try:
        value = float(read_config().get(key, DEFAULTS[key]))
    except (ValueError, TypeError):
        return DEFAULTS[key]
    return value if value > 0 else DEFAULTS[key]


def flag(key):
    """An on/off setting."""
    return bool(read_config().get(key, DEFAULTS[key]))


def auto_claim_enabled():
    return flag("auto_claim")


def reviewer_sign_in():
    """(username, password) of the reviewer sign-in, or None when it is
    switched off or the details have not been saved."""
    if not flag("reviewer_fallback"):
        return None
    saved = saved_password("reviewer_password")
    username = os.environ.get("BOOKTOTREE_REVIEWER_USERNAME") or read_config().get("reviewer_username")
    password = os.environ.get("BOOKTOTREE_REVIEWER_PASSWORD") or saved
    return (username, password) if username and password else None


def days_off():
    """The dates (YYYY-MM-DD) marked as days off: holidays, leave."""
    out = set()
    for d in read_config().get("days_off") or []:
        try:
            out.add(datetime.strptime(str(d), "%Y-%m-%d").strftime("%Y-%m-%d"))
        except ValueError:
            pass
    return out


# --------------------------------------------------------------- passwords
# Passwords are kept in Windows Credential Manager (Control Panel > Credential
# Manager > Windows Credentials), not in config.json. On Linux they are kept
# in the desktop's keyring (the "Passwords and Keys" app shows it), through
# the secret-tool program. A password that an older version left in
# config.json is moved across the first time it is needed. On a computer with
# neither they stay in config.json.
CRED_PREFIX = "booktotree"
CRED_LABELS = {"password": "sign-in", "reviewer_password": "reviewer sign-in"}
CRED_USER_KEYS = {"password": "username", "reviewer_password": "reviewer_username"}
_cred_cache = {}


def _cred_api():
    """(ctypes, advapi32, CREDENTIAL) ready to use, or None off Windows."""
    if "api" not in _cred_cache:
        found = None
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                class CREDENTIAL(ctypes.Structure):
                    _fields_ = [
                        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                        ("LastWritten", wintypes.FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD),
                        ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                        ("Attributes", ctypes.c_void_p),
                        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

                lib = ctypes.WinDLL("advapi32", use_last_error=True)
                lib.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
                lib.CredWriteW.restype = wintypes.BOOL
                lib.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                          ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
                lib.CredReadW.restype = wintypes.BOOL
                lib.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
                lib.CredDeleteW.restype = wintypes.BOOL
                lib.CredFree.argtypes = [ctypes.c_void_p]
                lib.CredFree.restype = None
                found = (ctypes, lib, CREDENTIAL)
            except (OSError, AttributeError, ImportError):
                found = None
        _cred_cache["api"] = found
    return _cred_cache["api"]


def _keyring_tool():
    """The secret-tool program, which reads and writes the desktop's keyring
    on Linux, or None when there is none (and on Windows)."""
    if "tool" not in _cred_cache:
        _cred_cache["tool"] = None if os.name == "nt" else shutil.which("secret-tool")
    return _cred_cache["tool"]


def _keyring(action, key, secret=None):
    """Run secret-tool for one password. Returns what it printed, or None
    when it failed: no keyring on this computer, or nothing saved."""
    args = [_keyring_tool(), action]
    if action == "store":
        args.append("--label=" + _cred_target(key))
    args += ["service", CRED_PREFIX, "account", key]
    try:
        done = subprocess.run(args, input=(secret or "").encode("utf-8"), capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def _cred_target(key):
    return "%s: %s" % (CRED_PREFIX, CRED_LABELS[key])


def _cred_write(key, username, secret):
    if not secret:
        return False
    if _keyring_tool():
        return _keyring("store", key, secret) is not None
    found = _cred_api()
    if not found:
        return False
    ctypes, lib, CREDENTIAL = found
    blob = secret.encode("utf-16-le")
    buf = ctypes.create_string_buffer(blob, len(blob))
    cred = CREDENTIAL()
    cred.Type = 1  # CRED_TYPE_GENERIC
    cred.TargetName = _cred_target(key)
    cred.Comment = "Saved by the booktotree records counter"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
    cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE: this Windows user, this computer
    cred.UserName = username or ""
    return bool(lib.CredWriteW(ctypes.byref(cred), 0))


def _cred_read(key):
    if _keyring_tool():
        return _keyring("lookup", key) or None
    found = _cred_api()
    if not found:
        return None
    ctypes, lib, CREDENTIAL = found
    ptr = ctypes.POINTER(CREDENTIAL)()
    if not lib.CredReadW(_cred_target(key), 1, 0, ctypes.byref(ptr)):
        return None
    try:
        cred = ptr.contents
        return ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode("utf-16-le")
    except UnicodeDecodeError:
        return None
    finally:
        lib.CredFree(ptr)


def _cred_delete(key):
    if _keyring_tool():
        _keyring("clear", key)
        return
    found = _cred_api()
    if found:
        found[1].CredDeleteW(_cred_target(key), 1, 0)


def password_store():
    """Where passwords are kept on this computer, for showing to the user."""
    if _keyring_tool():
        return "the desktop keyring"
    return "Windows Credential Manager" if _cred_api() else "config.json"


def saved_password(key):
    """The saved "password" or "reviewer_password", or None."""
    cfg = read_config()
    old = cfg.get(key)
    if old:
        # Left in config.json by an older version: move it across, and take it
        # out of the file only once it reads back correctly.
        if _cred_write(key, cfg.get(CRED_USER_KEYS[key]), old) and _cred_read(key) == old:
            del cfg[key]
            write_config(cfg)
        return old
    return _cred_read(key)


def save_password(key, username, value):
    cfg = read_config()
    if _cred_write(key, username, value) and _cred_read(key) == value:
        if key in cfg:
            del cfg[key]
            write_config(cfg)
    else:  # no Credential Manager or keyring here: keep it in config.json as before
        cfg[key] = value
        write_config(cfg)


def forget_password(key):
    _cred_delete(key)
    cfg = read_config()
    if key in cfg:
        del cfg[key]
        write_config(cfg)


# ------------------------------------------------------ one copy at a time
def single_instance():
    """Makes sure only one copy checks the server. Returns a lock (keep hold
    of it) when this is the only copy running; False when another copy
    already is, which has now been asked to show its window; None when that
    could not be worked out, in which case carry on without a lock."""
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: no sharing the port
            lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        lock.bind(("127.0.0.1", INSTANCE_PORT))
        lock.listen(4)
        return lock
    except OSError:
        lock.close()
    try:
        with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=3) as other:
            other.settimeout(3)
            other.sendall(b"booktotree show\n")
            if other.recv(64).startswith(b"booktotree"):
                return False
    except OSError:
        pass
    return None  # the port is busy with some other program


def answer_other_copies(lock, on_show=None):
    """In the background: tell any later copy that this one is running, and
    call on_show so the window can come forward."""
    def serve():
        while True:
            try:
                conn, _addr = lock.accept()
            except OSError:
                return
            try:
                with conn:
                    conn.settimeout(3)
                    if conn.recv(64).startswith(b"booktotree"):
                        conn.sendall(b"booktotree running\n")
                        if on_show:
                            on_show()
            except OSError:
                pass
    threading.Thread(target=serve, daemon=True).start()


# ------------------------------------------------------- start at sign-in
def startup_file():
    """The file that opens the window at sign-in: in the Windows Startup
    folder, or on Linux in the desktop's autostart folder. None on a computer
    that has neither."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return None
        return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs",
                            "Startup", "booktotree.cmd")
    if sys.platform.startswith("linux"):
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        return os.path.join(base, "autostart", "booktotree.desktop")
    return None


def _desktop_quote(text):
    """One argument of the Exec line of a .desktop file."""
    return '"%s"' % re.sub(r'(["`$\\])', r"\\\1", text).replace("%", "%%")


def autostart_enabled():
    path = startup_file()
    return bool(path and os.path.exists(path))


def set_autostart(on):
    """Add or remove the Startup file. Returns True if it is now as asked."""
    path = startup_file()
    if not path:
        return not on
    try:
        if on and os.name != "nt":
            # Started with the Python that is running now: the one that has
            # the window's packages.
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\n"
                        "Type=Application\n"
                        "Name=booktotree records counter\n"
                        "Comment=Made by the booktotree records counter (Settings tab, \"Start when I sign in\"). "
                        "Untick that box, or delete this file, to stop it.\n"
                        "Exec=%s %s\n"
                        "Path=%s\n"
                        "Icon=booktotree\n"
                        "Terminal=false\n"
                        % (_desktop_quote(sys.executable),
                           _desktop_quote(os.path.join(HERE, "booktotree_gui.py")), HERE))
        elif on:
            with open(path, "w", encoding="utf-8", newline="\r\n") as f:
                f.write("@echo off\n"
                        "rem Made by the booktotree records counter (Settings tab, \"Start when I\n"
                        "rem sign in to Windows\"). Untick that box, or delete this file, to stop it.\n"
                        "chcp 65001 >nul\n"
                        "call \"%s\"\n" % os.path.join(HERE, "booktotree_autorun.bat"))
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        return False
    return True


# ----------------------------------------------------------------- periods
def parse_when(value):
    """Server timestamp (or our own 'YYYY-MM-DD HH:MM') -> local datetime."""
    if not value:
        return None
    text = re.sub(r"\.\d+", "", str(value)).replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(text)
    except ValueError:
        return None
    if d.tzinfo:
        d = d.astimezone().replace(tzinfo=None)
    return d


def period_of(d):
    """(start, end) dates of the half-month period containing d."""
    if d.day <= 15:
        first, last = 1, 15
    else:
        first, last = 16, calendar.monthrange(d.year, d.month)[1]
    return (d.strftime("%Y-%m-") + "%02d" % first, d.strftime("%Y-%m-") + "%02d" % last)


def week_of(d):
    """(start, end) dates of the Monday-Sunday week containing d."""
    monday = d - timedelta(days=d.weekday())
    return (monday.strftime("%Y-%m-%d"), (monday + timedelta(days=6)).strftime("%Y-%m-%d"))


# The two ways the work is grouped: name -> (span containing a date, folder).
SPANS = {"week": (week_of, WEEK_DIR), "period": (period_of, PERIOD_DIR)}


def working_days(start, end):
    """The Monday-Friday dates from start to end (YYYY-MM-DD, both included),
    leaving out any marked as days off."""
    off = days_off()
    day = datetime.strptime(start, "%Y-%m-%d")
    last = datetime.strptime(end, "%Y-%m-%d")
    out = []
    while day <= last:
        if day.weekday() < 5 and day.strftime("%Y-%m-%d") not in off:
            out.append(day)
        day += timedelta(days=1)
    return out


def span_weekdays(span):
    """How many working days (Monday-Friday, less days off) fall in a span."""
    return len(working_days(*span))


def span_days_off(span):
    """How many weekdays in a span are marked as days off."""
    count = 0
    for d in days_off():
        if span[0] <= d <= span[1] and datetime.strptime(d, "%Y-%m-%d").weekday() < 5:
            count += 1
    return count


def target_minutes(span):
    """Target for a (start, end) span. The weekly target is five working
    days, Monday to Friday (40 hrs = 8 hrs a day), so a span's target is one
    day's share for each weekday in it that is not a day off. The work itself
    can be done on any day; weekends just don't add to the target."""
    return get_setting("target_hours_per_week") * 60 * span_weekdays(span) / 5.0


def credits_in(log, span=None):
    """What is credited inside a (start, end) span, oldest first, or in the
    whole log: one (time, book, review) for each review dated in it."""
    out = []
    for e in log.values():
        for d, r in entry_credits(e):
            if span is None or span[0] <= d.strftime("%Y-%m-%d") <= span[1]:
                out.append((d, e, r))
    out.sort(key=lambda c: c[0])
    return out


def pace(log, span, now):
    """For a span that contains today: the time done today and the time
    needed each day from here to reach the target. Minutes throughout."""
    rate = get_setting("minutes_per_1000_names")
    target = target_minutes(span)
    today = now.strftime("%Y-%m-%d")
    done = today_done = 0.0
    for d, e, _review in credits_in(log, span):
        m = e.get("individuals", 0) / 1000.0 * rate
        done += m
        if d.strftime("%Y-%m-%d") == today:
            today_done += m
    left = max(0.0, target - done)

    days = working_days(today, span[1])
    working = bool(days)
    if days:
        today_counts = days[0].strftime("%Y-%m-%d") == today
        count = len(days)
    else:  # only a weekend or days off remain: share it over what is left
        today_counts = True
        count = (datetime.strptime(span[1], "%Y-%m-%d") - datetime.strptime(today, "%Y-%m-%d")).days + 1
    # Today's work is already inside "done"; put it back so that today is
    # measured against a full day's share.
    per_day = (left + (today_done if today_counts else 0.0)) / count
    return {"target": target, "done": done, "left": left, "today": today_done,
            "days": count, "working": working, "per_day": per_day,
            "today_to_go": max(0.0, per_day - today_done) if today_counts else None}


def pace_text(p):
    hrs = lambda minutes: "%.2f" % (minutes / 60.0)
    today = "Today: %s hrs done" % hrs(p["today"])
    if p["target"] <= 0:
        return today + "  |  no target, every working day is a day off"
    if p["left"] <= 0:
        return today + "  |  target reached"
    days = "%d %s%s left" % (p["days"], "working day" if p["working"] else "day",
                             "" if p["days"] == 1 else "s")
    if p["today_to_go"] is None:
        return "%s  |  %s hrs a day needed over the %s" % (today, hrs(p["per_day"]), days)
    return "%s, %s to go  |  %s hrs a day needed over the %s (today included)" % (
        today, hrs(p["today_to_go"]), hrs(p["per_day"]), days)


def fmt_time(minutes):
    return "%d min (%.2f hrs)" % (round(minutes), minutes / 60.0)


# What the review history says about each book is kept on its log entry as
# "reviews": {time of the review: {"stage", "tier", "outcome", "seconds"}}.
# The site only returns the latest 500 reviews, so they are added to, never
# replaced.
def entry_reviews(entry):
    """A book's reviews, oldest first, as (time, details) pairs."""
    reviews = entry.get("reviews")
    if not isinstance(reviews, dict):
        return []
    return sorted((k, v) for k, v in reviews.items() if isinstance(v, dict))


def entry_credits(entry):
    """Each time this book counts, oldest first, as (time, review) pairs: once
    for every review of it, on the day of that review. So a book reviewed at
    two stages, or reviewed again after it was sent back, counts each time,
    which is also how the site's leaderboard counts. A first review from
    before the reviews were kept is known only by its date, "done_at", and
    counts on that date."""
    out = []
    for at, review in entry_reviews(entry):
        d = parse_when(at)
        if d:
            out.append((d, review))
    out.sort(key=lambda c: c[0])
    first = parse_when(entry.get("done_at"))
    # "done_at" is normally the first kept review itself, to the minute. A
    # day's margin, so that a change of time zone cannot make it look like
    # a review of its own.
    if first and (not out or first < out[0][0] - timedelta(days=1)):
        out.insert(0, (first, {}))
    return out


def entry_stages(entry):
    """'extraction, merge': the stages I reviewed this book at."""
    found = {r.get("stage") for _at, r in entry_reviews(entry)}
    known = [s for s in STAGES if s in found]
    return ", ".join(known + sorted(s for s in found if s and s not in STAGES))


def entry_tiers(entry):
    """'lead', 'reviewer' or 'lead, reviewer': what I reviewed it as."""
    return ", ".join(sorted({r.get("tier") for _at, r in entry_reviews(entry) if r.get("tier")}))


def entry_outcome(entry):
    """How the latest review of the book ended: 'approved' or 'rejected'."""
    reviews = entry_reviews(entry)
    return (reviews[-1][1].get("outcome") or "") if reviews else ""


def entry_seconds(entry):
    """Seconds the site timed me on this book (only while its tab was in front)."""
    return sum(int(r.get("seconds") or 0) for _at, r in entry_reviews(entry))


def site_seconds(log, start, end):
    """Seconds the site timed me, over the reviews dated start to end
    (YYYY-MM-DD, both included). It is the site's own timer, which only runs
    while a book's tab is in front: a rough figure, and not what is credited."""
    total = 0
    for e in log.values():
        for at, r in entry_reviews(e):
            d = parse_when(at)
            if d and start <= d.strftime("%Y-%m-%d") <= end:
                total += int(r.get("seconds") or 0)
    return total


def stage_counts(credits):
    """'2 extraction, 1 merge' for a list of credits (as credits_in gives
    them); '' when nothing is known."""
    counts = {}
    for _when, _entry, review in credits:
        s = review.get("stage")
        if s:
            counts[s] = counts.get(s, 0) + 1
    order = [s for s in STAGES if s in counts] + sorted(s for s in counts if s not in STAGES)
    return ", ".join("%d %s" % (counts[s], s) for s in order)


def write_period_files(log, now):
    """One CSV per week and per pay period; returns the summary text for the
    current week and period."""
    rate = get_setting("minutes_per_1000_names")
    lines = []
    credits = credits_in(log)
    for kind, (span_of, folder) in SPANS.items():
        groups = {}
        for credit in credits:   # oldest first, so each group is too
            groups.setdefault(span_of(credit[0]), []).append(credit)
        current = span_of(now)
        groups.setdefault(current, [])

        os.makedirs(folder, exist_ok=True)
        for span, entries in groups.items():
            start, end = span
            target_min = target_minutes(span)
            names = sum(e.get("individuals", 0) for _d, e, _r in entries)
            done_min = names / 1000.0 * rate
            left_min = max(0.0, target_min - done_min)
            names_left = int(round(left_min / rate * 1000))

            with open(os.path.join(folder, "%s_to_%s.csv" % (start, end)),
                      "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["Book ID", "Title", "Individuals", "Date done", "Minutes credited", "Hours credited",
                            "Stage", "Reviewed as", "Outcome", "Minutes on the site"])
                for d, e, r in entries:   # one row for each review
                    m = e.get("individuals", 0) / 1000.0 * rate
                    w.writerow([e.get("book_id"), e.get("title"), e.get("individuals"),
                                d.strftime("%Y-%m-%d"), round(m, 1), round(m / 60.0, 2),
                                r.get("stage") or "", r.get("tier") or "", r.get("outcome") or "",
                                round(int(r.get("seconds") or 0) / 60.0, 1)])
                w.writerow([])
                w.writerow(["", kind.capitalize(), "%s to %s" % (start, end)])
                w.writerow(["", "Reviews done", len(entries)])
                w.writerow(["", "Individuals", names])
                w.writerow(["", "Minutes done", round(done_min, 1)])
                w.writerow(["", "Hours done", round(done_min / 60.0, 2)])
                w.writerow(["", "Working days", span_weekdays(span)])
                w.writerow(["", "Target hours", round(target_min / 60.0, 2)])
                w.writerow(["", "Minutes left", round(left_min, 1)])
                w.writerow(["", "Hours left", round(left_min / 60.0, 2)])
                w.writerow(["", "Individuals left to reach target", names_left])
                w.writerow(["", "Minutes on the site (site's own timer)",
                            round(site_seconds(log, start, end) / 60.0, 1)])

            if span == current:
                lines += [
                    "%s %s to %s" % (kind.capitalize(), start, end),
                    "  Reviews done: %d (%d individuals)" % (len(entries), names),
                    "  Time done:    %s" % fmt_time(done_min),
                    "  Target:       %s" % fmt_time(target_min),
                    "  Time left:    %s  = about %d more individuals" % (fmt_time(left_min), names_left),
                    "  Pace:         %s" % pace_text(pace(log, span, now)),
                ]
                if stage_counts(entries):
                    lines.append("  By stage:     %s" % stage_counts(entries))
                on_site = site_seconds(log, start, end)
                if on_site:
                    lines.append("  On the site:  %s by the site's own timer" % fmt_time(on_site / 60.0))

    for e in log.values():
        if e.get("currently_working_on"):   # also a book reviewed before: its next review counts
            m = e.get("individuals", 0) / 1000.0 * rate
            lines.append("In progress (not counted yet): %s, %d individuals, worth %s"
                         % (e.get("title"), e.get("individuals", 0), fmt_time(m)))
    summary = "\n".join(lines)
    with open(SUMMARY_TXT, "w", encoding="utf-8") as f:
        f.write("Updated %s\n%s\n" % (now.strftime("%Y-%m-%d %H:%M"), summary))
    return summary


# -------------------------------------------------------------------- http
def api(path, token=None, body=None, role=None):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if role:
        headers["X-Acting-Role"] = role
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError("%s -> HTTP %s: %s" % (path, e.code, detail))
    except urllib.error.URLError as e:
        raise RuntimeError("Could not reach %s (%s)" % (BASE_URL, e.reason))
    return json.loads(raw) if raw.strip() else None


def as_list(payload, *keys):
    """The API may return a bare list or wrap it in an object."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in keys:
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


# ------------------------------------------------------------------- logic
def is_current(book, uid):
    """True when I hold this book right now (mirrors the site's own rules)."""
    lock = book.get("lock") or {}
    tree = book.get("tree") or {}
    if lock.get("heldById") == uid:
        return True
    if book.get("review") == "in_review" and book.get("reviewerId") == uid:
        return True
    if tree.get("verdict") == "rejected" and tree.get("leadId") == uid:
        return True
    return False


def is_holding(book, uid):
    """Current, or handed back to me to fix - either way I have work."""
    returned = book.get("returned") or {}
    return is_current(book, uid) or returned.get("toReviewerId") == uid


def book_size(book):
    """Individuals in a book as the book list reports it (0 if it doesn't)."""
    n = book.get("people")
    return len(n) if isinstance(n, list) else (int(n) if isinstance(n, (int, float)) else 0)


def free_books(books, user, role):
    """Books nobody holds that this account may take and that fit the size
    limits, biggest first.

    Lead: volumes a reviewer has finished that are awaiting a lead (and that
    I did not review myself). Reviewer: volumes nobody has started.
    """
    uid = user.get("id")
    out = []
    for b in books:
        if b.get("lock") or b.get("skipped") is True:
            continue
        if ((b.get("extractorFlag") or {}).get("state") or "none") != "none":
            continue
        if role == "lead":
            if b.get("review") not in ("reviewer_approved", "reviewer_rejected"):
                continue
            if b.get("reviewerId") == uid:
                continue
            if user.get("person") and b.get("reviewerPerson") == user.get("person"):
                continue
        elif b.get("review") != "not_started":
            continue
        out.append(b)

    # Keep to the size limits from the settings (0 = no limit).
    smallest = get_setting("min_book_individuals")
    largest = get_setting("max_book_individuals")
    if smallest:
        out = [b for b in out if book_size(b) >= smallest]
    if largest:
        out = [b for b in out if book_size(b) <= largest]

    # Most individuals first; ties go to the one that has waited longest.
    out.sort(key=lambda b: (-book_size(b), b.get("reviewerAt") or "9999", str(b.get("title"))))
    return out


def grab_free_book(books, user, token, role):
    """Claim one free book. Returns what was taken ({"title", "individuals",
    "role"}), or None."""
    candidates = free_books(books, user, role)
    if not candidates:
        limited = get_setting("min_book_individuals") or get_setting("max_book_individuals")
        print("Not holding a book, and no free book%s is available as %s right now."
              % (" within your size limits" if limited else "", role))
        return None
    for b in candidates[:3]:  # someone may take one a moment before us
        try:
            api("/api/books/%s/claim" % b["id"], token, body={}, role=role)
        except RuntimeError as e:
            print("  could not take %r: %s" % (b.get("title"), e))
            continue
        taken = {"title": b.get("title") or str(b["id"]), "individuals": book_size(b), "role": role}
        print("Grabbed a free book for you as %s: %s (%d individuals)"
              % (role, taken["title"], taken["individuals"]))
        return taken
    print("Not holding a book, and the free %s books could not be taken." % role)
    return None


def is_mine(book, uid):
    """True when my user id is attached to the book in any working role."""
    tree = book.get("tree") or {}
    return uid in (book.get("reviewerId"), book.get("leadReviewerId"), tree.get("leadId"))


def people_count(book, token, role):
    n = book.get("people")
    if isinstance(n, (int, float)):
        return int(n)
    if isinstance(n, list):
        return len(n)
    # Fall back to counting the people list for the book.
    payload = api("/api/books/%s/people-lite" % book["id"], token, role=role)
    return len(as_list(payload, "people", "items", "data"))


class SignInRejected(Exception):
    pass


_reviewer_rejected = set()  # reviewer sign-in details the server has refused
_other_ids = set()          # my ids under other sign-ins (the reviewer one)


def sign_in_once(username, password, role):
    """One try, no waiting and nothing printed. Returns (token, user)."""
    try:
        login = api("/api/auth/login", body={
            "identifier": username, "password": password, "role": role, "remember": False})
    except RuntimeError as e:
        if "HTTP 401" in str(e) or "HTTP 403" in str(e):
            raise SignInRejected(str(e))
        raise
    return login["token"], login["user"]


def sign_out(token, role):
    try:
        api("/api/auth/logout", token, body={}, role=role)
    except RuntimeError:
        pass


def sign_in(username, password, role):
    """Returns (token, user). Raises SignInRejected on a wrong password."""
    # At laptop start-up the Wi-Fi may not be connected yet: retry for ~5 minutes.
    for attempt in range(20):
        try:
            return sign_in_once(username, password, role)
        except RuntimeError as e:
            if "Could not reach" not in str(e) or attempt == 19:
                raise
            print("No connection yet, retrying in 15s...")
            time.sleep(15)


def fetch_books(token, role):
    books = as_list(api("/api/books", token, role=role), "books", "items", "data")
    return [b for b in books if isinstance(b, dict)]


def grab_as_reviewer():
    """Sign in as reviewer just long enough to take a free reviewer book, then
    sign out again. Returns what was taken, or None. Nothing is tracked from
    this sign-in: a book taken here shows up under the lead sign-in."""
    details = reviewer_sign_in()
    if not details:
        return None
    if details in _reviewer_rejected:
        print("Reviewer sign-in was rejected earlier; not trying it again until it is changed.")
        return None
    try:
        token, user = sign_in(details[0], details[1], "reviewer")
    except SignInRejected as e:
        _reviewer_rejected.add(details)  # don't keep hammering with a wrong password
        print("Reviewer sign-in was rejected, so no reviewer book was taken. "
              "Set the reviewer sign-in again in Settings. (%s)" % e)
        return None
    except (RuntimeError, KeyError) as e:
        print("Note: could not sign in as reviewer this time (%s)" % e)
        return None
    print("Signed in as %s (reviewer) to look for a book" % (user.get("name") or details[0]))
    if user.get("id"):
        _other_ids.add(user["id"])  # so a book held under this sign-in is known as mine
    try:
        books = fetch_books(token, "reviewer")
        if any(is_holding(b, user.get("id")) for b in books):
            print("Already holding a book as reviewer; not taking another.")
            return None
        return grab_free_book(books, user, token, "reviewer")
    except RuntimeError as e:
        print("Note: could not look for a reviewer book this time (%s)" % e)
        return None
    finally:
        sign_out(token, "reviewer")


def wants_reviewer_book(books, user, ids):
    """True when a lead who holds a lead book should look for a reviewer book
    as well: the reviewer sign-in is set up, none of my other sign-ins holds
    a book, and the list shows a reviewer book free to take. Worked out from
    the lead's own book list, so the reviewer sign-in is used only when there
    is something to take."""
    if not reviewer_sign_in():
        return False
    others = {i for i in ids if i} - {user.get("id")}
    if any(is_holding(b, i) for b in books for i in others):
        return False
    return bool(free_books(books, user, "reviewer"))


# ------------------------------------------------------- what the site says
def read_status():
    """What the last check saved about the site (see site_check)."""
    try:
        with open(STATUS_JSON, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def site_tz():
    """This computer's time zone in a form the site accepts, so that its
    "today" and "this week" are mine."""
    offset = datetime.now().astimezone().utcoffset()
    hours = offset.total_seconds() / 3600.0 if offset is not None else 0
    if hours and hours == int(hours):
        return "Etc/GMT%+d" % -int(hours)  # the sign really is the other way round
    return "UTC"


def ordinal(n):
    """1 -> '1st', 22 -> '22nd', 113 -> '113th'."""
    if 10 <= n % 100 <= 20:
        return "%dth" % n
    return "%d%s" % (n, {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def fmt_left(seconds):
    """'21 h 14 min', '48 min' or 'expired'."""
    if seconds <= 0:
        return "expired"
    minutes = int(seconds // 60)
    if minutes >= 60:
        return "%d h %02d min" % (minutes // 60, minutes % 60)
    return "%d min" % max(minutes, 1)


def my_ids(user, books, known=()):
    """Every id the site knows me by. The lead and the reviewer sign-ins are
    separate accounts for one person, so a book grabbed as reviewer is held
    under another id than the one the checks sign in with."""
    ids = {user.get("id")} | _other_ids
    ids.update(i for i in (known or ()) if isinstance(i, str))
    person = user.get("person")
    if person:
        for b in books:
            if b.get("reviewerPerson") == person and b.get("reviewerId"):
                ids.add(b["reviewerId"])
    ids.discard(None)
    return ids


def my_holds(books, ids):
    """The books I hold right now, each with how far through it I am and when
    the hold ends (a hold lasts 24 hours from opening the book)."""
    out = []
    for b in books:
        lock = b.get("lock") or {}
        if lock.get("heldById") not in ids:
            continue
        stage = lock.get("stage") or b.get("lockStage") or b.get("stage") or ""
        reviewed, total = lock.get("pagesReviewed"), lock.get("pagesTotal")
        if stage == "tree":
            reviewed, total = (b.get("tree") or {}).get("peopleReviewed"), None
        out.append({
            "book_id": b.get("id"),
            "title": b.get("title") or "(untitled)",
            "individuals": book_size(b),
            "role": lock.get("heldByRole") or "",
            "stage": stage,
            "since": lock.get("since"),
            "expires_at": lock.get("expiresAt"),
            "reviewed": reviewed if isinstance(reviewed, (int, float)) else None,
            "total": total if isinstance(total, (int, float)) else None,
            "unit": "people" if stage == "tree" else ("pages" if stage == "extraction" else "buckets"),
        })
    out.sort(key=lambda h: h.get("expires_at") or "9999")
    return out


def hold_seconds_left(hold, now=None):
    """Seconds until a hold ends (negative once it has), or None if unknown."""
    ends = parse_when(hold.get("expires_at"))
    return (ends - (now or datetime.now())).total_seconds() if ends else None


def hold_progress(hold):
    """'120 of 5,787 buckets reviewed', or '' when the site doesn't say."""
    if hold.get("reviewed") is None:
        return ""
    if hold.get("total"):
        return "{:,} of {:,} {} reviewed".format(int(hold["reviewed"]), int(hold["total"]), hold.get("unit") or "")
    return "{:,} {} reviewed".format(int(hold["reviewed"]), hold.get("unit") or "")


def _place(people, mine, count_of):
    """My place among the people on a leaderboard: None until I have done
    something, as "24th of 24" would say nothing."""
    if not mine:
        return None
    return 1 + sum(1 for p in people if count_of(p) > mine)


def fetch_rank(token, role):
    """My books and my place on the site's leaderboard: today, this week and
    all-time. A book counts once for each stage it is reviewed at."""
    tz = urllib.parse.quote(site_tz(), safe="")
    out = {}

    board = api("/api/leaderboard?tz=" + tz, token, role=role) or {}
    people = [p for p in as_list(board, "people") if isinstance(p, dict)]
    me = next((p for p in people if p.get("you")), None)
    for key in ("today", "week"):
        if not me:
            break
        total_of = lambda p: (p.get(key) or {}).get("total") or 0
        counts = me.get(key) or {}
        out[key] = {
            "count": total_of(me), "place": _place(people, total_of(me), total_of), "of": len(people),
            "stages": {s: counts.get(s) or 0 for s in STAGES},
            "team": (((board.get("team") or {}).get(key)) or {}).get("total"),
        }

    board = api("/api/leaderboard/all-time?tz=" + tz, token, role=role) or {}
    people = [p for p in as_list(board, "people") if isinstance(p, dict)]
    me = next((p for p in people if p.get("you")), None)
    if me:
        total_of = lambda p: (p.get("range") or {}).get("total") or 0
        counts = me.get("range") or {}
        out["all_time"] = {
            "count": total_of(me), "place": _place(people, total_of(me), total_of), "of": len(people),
            "stages": {s: counts.get(s) or 0 for s in STAGES},
            "team": ((board.get("team") or {}).get("range") or {}).get("total"),
            "since": board.get("from"), "active_days": me.get("activeDays"),
        }
    return out


def rank_text(rank, key):
    """'1st of 24' for today, week or all_time; '' when not known or nothing done."""
    r = (rank or {}).get(key) or {}
    return "%s of %d" % (ordinal(r["place"]), r["of"]) if r.get("place") and r.get("of") else ""


def fetch_follow_ups(token, role, ids):
    """The follow-ups leads have raised on my work (warnings left open, fixes
    made), newest first."""
    out = []
    for e in as_list(api("/api/follow-ups", token, role=role), "entries"):
        if not isinstance(e, dict) or (e.get("reviewer") or {}).get("id") not in ids:
            continue
        where, book, lead = e.get("where") or {}, e.get("book") or {}, e.get("lead") or {}
        out.append({
            "id": str(e.get("id")), "at": e.get("at") or "", "kind": e.get("kind") or "",
            "book": book.get("title") or str(where.get("book") or ""),
            "person": where.get("personName") or "", "problem": e.get("problem") or "",
            "note": e.get("note") or "", "by": lead.get("byName") or "",
        })
    out.sort(key=lambda f: f["at"], reverse=True)
    return out


def follow_up_kind(kind):
    return {"open-warning": "warning left open", "fix": "fix made"}.get(kind, str(kind).replace("-", " "))


def site_check(books, user, token, role, ids, grabbed, now, old):
    """Works out what the window shows about the site besides the counting -
    the books I hold and when each hold ends, the books free to take, my place
    on the leaderboard, follow-ups on my work - and saves it. Returns the
    things worth a notification, as [{"title", "message"}, ...]."""
    same_user = old.get("user_id") == user.get("id")
    status = {"updated": now.strftime("%Y-%m-%d %H:%M"), "user_id": user.get("id"), "role": role,
              "my_ids": sorted(ids)}
    alerts = []

    # The books I hold. One warning for each hold once it is close to ending.
    holds = status["holds"] = my_holds(books, ids)
    warned = old.get("warned_holds") if isinstance(old.get("warned_holds"), dict) else {}
    status["warned_holds"] = {}
    for h in holds:
        left = hold_seconds_left(h, now)
        if left is None:
            continue
        details = [d for d in ("as " + h["role"] if h["role"] else "", hold_progress(h)) if d]
        print("Hold on %s: %s%s" % (h["title"], "has expired" if left <= 0 else "ends in " + fmt_left(left),
                                    "  (%s)" % ", ".join(details) if details else ""))
        if left <= HOLD_WARNING_HOURS * 3600:
            key = str(h["book_id"])
            status["warned_holds"][key] = h["expires_at"]
            if warned.get(key) != h["expires_at"] and flag("notify_hold_expiry"):
                if left <= 0:
                    alerts.append({"title": "Your hold on a book has expired",
                                   "message": "%s\nSomeone else can take it now." % h["title"]})
                else:
                    alerts.append({"title": "Your hold ends in %s" % fmt_left(left),
                                   "message": "%s\n%s" % (h["title"], hold_progress(h) or "Open it to keep working.")})

    # Books free to take, within the size limits: for this sign-in and, for a
    # lead, for the reviewer sign-in as well.
    free = status["free"] = {}
    for r in [role] + (["reviewer"] if role == "lead" else []):
        found = free_books(books, user, r)
        free[r] = {"count": len(found), "largest": book_size(found[0]) if found else 0,
                   "title": (found[0].get("title") or "") if found else ""}
    print("Free right now: " + ", ".join(
        "%d %s book%s%s" % (f["count"], r, "" if f["count"] == 1 else "s",
                            " (largest {:,} individuals)".format(f["largest"]) if f["count"] else "")
        for r, f in free.items()))
    before = ((old.get("free") or {}).get(role) or {}).get("count") if same_user else None
    if free[role]["count"] and before == 0 and not grabbed and flag("notify_free_books"):
        more = free[role]["count"] - 1
        alerts.append({"title": "A %s book is free to take" % role,
                       "message": "{}\n{:,} individuals{}".format(
                           free[role]["title"], free[role]["largest"],
                           ", and %d more free" % more if more else "")})

    # The leaderboard and the follow-ups change slowly and are bigger to
    # fetch: keep the last answer for a few minutes.
    status["rank"] = old.get("rank") if same_user and isinstance(old.get("rank"), dict) else {}
    status["follow_ups"] = old.get("follow_ups") if same_user and isinstance(old.get("follow_ups"), list) else []
    seen = old.get("follow_ups_seen") if same_user and isinstance(old.get("follow_ups_seen"), list) else None
    status["extras_at"] = old.get("extras_at") if same_user else 0
    try:
        recent = 0 <= time.time() - float(status["extras_at"] or 0) < SITE_EXTRAS_MINUTES * 60
    except (TypeError, ValueError):
        recent = False
    if not recent:
        fetched = True
        try:
            status["rank"] = fetch_rank(token, role)
        except (RuntimeError, TypeError, AttributeError, KeyError, ValueError) as e:
            print("Note: leaderboard not available (%s)" % e)
            fetched = False
        try:
            mine = fetch_follow_ups(token, role, ids)
            new = [f for f in mine if f["id"] not in (seen or [])]
            # The first time, everything is "new": say nothing, just remember it.
            if new and seen is not None and flag("notify_follow_ups"):
                first = new[0]
                alerts.append({"title": "New follow-up on your work" if len(new) == 1
                               else "%d new follow-ups on your work" % len(new),
                               "message": "%s: %s\n%s" % (follow_up_kind(first["kind"]).capitalize(),
                                                          first["problem"] or "(no description)", first["book"])})
            status["follow_ups"] = mine
            seen = sorted(set(seen or []) | {f["id"] for f in mine})[-3000:]
        except (RuntimeError, TypeError, AttributeError, KeyError, ValueError) as e:
            print("Note: follow-ups not available (%s)" % e)
            fetched = False
        if fetched:
            status["extras_at"] = time.time()
    status["follow_ups_seen"] = seen

    places = [(label, rank_text(status["rank"], key), ((status["rank"].get(key) or {}).get("count")))
              for key, label in (("today", "today"), ("week", "this week"), ("all_time", "all-time"))]
    if any(text for _l, text, _c in places):
        print("Leaderboard: " + ", ".join(
            "%s %s (%s book%s)" % (label, text, count, "" if count == 1 else "s")
            for label, text, count in places if text))
    if status["follow_ups"]:
        print("Follow-ups on your work: %d" % len(status["follow_ups"]))

    for a in alerts:
        print("! %s - %s" % (a["title"], a["message"].replace("\n", " / ")))
    write_json(STATUS_JSON, status)
    return alerts


def feed(token, timeout=1800):
    """The site's live feed, the one that keeps its own pages up to date.
    Yields each message as it arrives (a dict, such as {"type": "book",
    "book": {...}}) and None for the lines in between. Ends, or raises
    RuntimeError or OSError, when the connection does. The site sends
    nothing at all while nothing is happening, so the wait for the next line
    has to be a long one."""
    req = urllib.request.Request(BASE_URL + "/api/stream?token=" + urllib.parse.quote(token, safe=""),
                                 headers={"Accept": "text/event-stream", "Cache-Control": "no-cache"})
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise RuntimeError("/api/stream -> HTTP %s" % e.code)
    except urllib.error.URLError as e:
        raise RuntimeError("Could not reach %s (%s)" % (BASE_URL, e.reason))
    with resp:
        data = []
        for raw in resp:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
                continue
            message = None
            if not line and data:  # a blank line ends a message
                try:
                    message = json.loads("\n".join(data))
                except ValueError:
                    message = None
                data = []
            yield message if isinstance(message, dict) else None


def feed_book(message):
    """The book a live-feed message is about, when it carries the whole book."""
    if not isinstance(message, dict) or message.get("type") != "book":
        return None
    book = message.get("book")
    return book if isinstance(book, dict) and "review" in book else None


def feed_book_id(message):
    """The id of the book a live-feed message is about. Most messages only
    name the book that changed (its id and title, or a line of the site's
    activity record) without saying what it is like now."""
    if not isinstance(message, dict):
        return None
    if message.get("type") == "book" and isinstance(message.get("book"), dict):
        return message["book"].get("id")
    if message.get("type") == "audit" and isinstance(message.get("entry"), dict):
        return message["entry"].get("bookId")
    return None


def fetch_book(book_id, token, role):
    """One book as the site has it now, or None if it can't be read."""
    try:
        book = api("/api/books/%s" % urllib.parse.quote(str(book_id), safe=""), token, role=role)
    except RuntimeError as e:
        if "HTTP 401" in str(e):  # signed out: let the caller sign in again
            raise
        return None
    return book if isinstance(book, dict) and "review" in book else None


# ---------------------------------------------------------------- the log
def load_log():
    """The books logged so far. If the file has been damaged, the newest
    weekly backup that still reads is used instead."""
    if not os.path.exists(LOG_JSON):
        return {}
    try:
        with open(LOG_JSON, encoding="utf-8") as f:
            return json.load(f).get("books", {})
    except (ValueError, AttributeError):
        pass
    for name in reversed(backup_files()):
        try:
            with open(os.path.join(BACKUP_DIR, name), encoding="utf-8") as f:
                books = json.load(f).get("books", {})
        except (OSError, ValueError, AttributeError):
            continue
        damaged = LOG_JSON + ".damaged"
        shutil.copyfile(LOG_JSON, damaged)
        print("records_log.json could not be read: carrying on from the backup %s. "
              "The damaged file is kept as %s." % (name, os.path.basename(damaged)))
        return books
    raise ValueError("records_log.json could not be read and there is no backup of it. "
                     "Nothing has been changed; fix or remove the file.")


def backup_files():
    try:
        names = os.listdir(BACKUP_DIR)
    except OSError:
        return []
    return sorted(n for n in names if re.fullmatch(r"records_log_\d{4}-\d{2}-\d{2}\.json", n))


def backup_log(now):
    """Once a week, before the log is next written, keep a dated copy of it.
    Returns the copy's path when one was made."""
    target = os.path.join(BACKUP_DIR, "records_log_%s.json" % week_of(now)[0])
    if os.path.exists(target) or not os.path.exists(LOG_JSON):
        return None
    try:
        with open(LOG_JSON, encoding="utf-8") as f:  # never keep a copy of a damaged file
            if not json.load(f).get("books"):
                return None
        os.makedirs(BACKUP_DIR, exist_ok=True)
        shutil.copyfile(LOG_JSON, target + ".tmp")
        os.replace(target + ".tmp", target)
        for name in backup_files()[:-BACKUPS_KEPT]:
            os.remove(os.path.join(BACKUP_DIR, name))
    except (OSError, ValueError, AttributeError):
        return None
    return target


def run_once(username, password, role):
    """One check. Returns {"grabbed": the book taken for you, or None,
    "grabbed_all": every book taken (a lead book and a reviewer book can be
    taken in one check), "alerts": things worth a notification, as
    [{"title", "message"}, ...]}."""
    token, user = sign_in(username, password, role)
    uid = user["id"]
    print("Signed in as %s (%s)" % (user.get("name") or username, role))

    books = fetch_books(token, role)
    old_status = read_status()
    known_ids = old_status.get("my_ids") if old_status.get("user_id") == uid else ()

    # Not holding anything under this sign-in: take a book. A lead also keeps
    # a reviewer book: when the reviewer sign-in holds none, sign in as
    # reviewer for a moment and take one, whether or not a lead book is held.
    taken = []
    if auto_claim_enabled():
        holding = any(is_holding(b, uid) for b in books)
        if not holding:
            taken.append(grab_free_book(books, user, token, role))
        if role == "lead":
            if not holding and not taken[0]:
                taken.append(grab_as_reviewer())  # nothing in hand and nothing to take as lead
            elif wants_reviewer_book(books, user, my_ids(user, books, known_ids)):
                taken.append(grab_as_reviewer())
        taken = [t for t in taken if t]
        if taken:
            books = fetch_books(token, role)
    grabbed = taken[0] if taken else None
    by_id = {b.get("id"): b for b in books}
    ids = my_ids(user, books, known_ids)

    # Books I have touched before, from my review history.
    # done_dates: the first time each book shows up in my history.
    # reviews: what the history says about each review (stage, outcome, time).
    # Every review is credited on its own date (see entry_credits).
    history_ids = set()
    done_dates = {}
    reviews = {}
    try:
        history = api("/api/me/review-history", token, role=role) or {}
        for ev in as_list(history, "events"):
            bid = ev.get("bookId")
            if bid is None:
                continue
            history_ids.add(bid)
            when = parse_when(ev.get("at"))
            if when and (bid not in done_dates or when < done_dates[bid]):
                done_dates[bid] = when
            if when:
                timed = ev.get("pace") if isinstance(ev.get("pace"), dict) else {}
                seconds = timed.get("dwellSeconds")
                reviews.setdefault(bid, {})[str(ev.get("at"))] = {
                    "stage": ev.get("stage") or "", "tier": ev.get("tier") or "",
                    "outcome": ev.get("outcome") or ev.get("verdict") or "",
                    "seconds": int(seconds) if isinstance(seconds, (int, float)) else 0}
            # A finished book may have left the main list; keep it countable.
            if bid not in by_id:
                by_id[bid] = {"id": bid, "title": ev.get("title")}
    except RuntimeError as e:
        print("Note: review history not available (%s)" % e)

    # Load the existing log so books that later leave the site stay counted.
    log = load_log()

    now_dt = datetime.now()
    backup = backup_log(now_dt)
    now = now_dt.strftime("%Y-%m-%d %H:%M")
    current_titles = []
    for bid, book in by_id.items():
        current = any(is_current(book, i) for i in ids)  # under either sign-in
        if not (current or is_mine(book, uid) or bid in history_ids):
            continue
        try:
            count = people_count(book, token, role)
        except RuntimeError as e:
            print("  ! could not count %r: %s" % (book.get("title"), e))
            continue
        key = str(bid)
        entry = log.get(key, {"first_seen": now})
        entry.update({
            "book_id": bid,
            "title": book.get("title") or "(untitled)",
            "individuals": count,
            "status": book.get("review") or "",
            "currently_working_on": current,
            "last_checked": now,
        })
        if bid in done_dates:
            # The site only gives back the latest 500 reviews: once a book's
            # first review has dropped out of them, a later one must not
            # take its place.
            first = done_dates[bid].strftime("%Y-%m-%d %H:%M")
            if not entry.get("done_at") or first < entry["done_at"]:
                entry["done_at"] = first
        if bid in reviews:
            if not isinstance(entry.get("reviews"), dict):
                entry["reviews"] = {}
            entry["reviews"].update(reviews[bid])
        log[key] = entry
        if current:
            current_titles.append("%s — %d individuals" % (entry["title"], count))

    # Anything in the log that I no longer hold is no longer "current".
    for key, entry in log.items():
        if entry.get("last_checked") != now:
            entry["currently_working_on"] = False

    total = sum(e.get("individuals", 0) for e in log.values())

    write_json(LOG_JSON, {"updated": now, "total_individuals": total, "books": log})

    rows = sorted(log.values(), key=lambda e: (not e.get("currently_working_on"), e.get("title", "").lower()))
    with open(LOG_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Book ID", "Title", "Individuals", "Status", "Currently working on", "First seen", "Last checked",
                    "Stage", "Reviewed as", "Outcome", "Minutes on the site"])
        for e in rows:
            w.writerow([e.get("book_id"), e.get("title"), e.get("individuals"), e.get("status"),
                        "yes" if e.get("currently_working_on") else "", e.get("first_seen"), e.get("last_checked"),
                        entry_stages(e), entry_tiers(e), entry_outcome(e), round(entry_seconds(e) / 60.0, 1)])
        w.writerow([])
        w.writerow(["", "TOTAL (%d books)" % len(rows), total])

    print()
    if current_titles:
        print("Currently working on:")
        for t in current_titles:
            print("  -", t)
    else:
        print("No book is currently held by you.")
    print("Books worked on: %d" % len(rows))
    print("Total individuals: %d" % total)
    print()
    print(write_period_files(log, now_dt))
    print("Saved to", LOG_CSV)
    if backup:
        print("Weekly backup of the log kept as", backup)

    # The rest of what the window shows. None of it is allowed to spoil the
    # counting above, whatever the site sends back.
    alerts = []
    try:
        alerts = site_check(books, user, token, role, ids, grabbed, now_dt, old_status)
    except (RuntimeError, OSError, TypeError, AttributeError, KeyError, ValueError) as e:
        print("Note: could not read the rest of the site's figures this time (%s)" % e)

    sign_out(token, role)
    return {"grabbed": grabbed, "grabbed_all": taken, "alerts": alerts}


def main():
    for stream in (sys.stdout, sys.stderr):
        try:  # book titles may contain characters the Windows console can't show
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError):
            pass

    once = "--once" in sys.argv
    if not once:  # two copies on a timer would both check, and both grab books
        lock = single_instance()
        if lock is False:
            print("booktotree is already running (its window, or another console). "
                  "Not starting a second copy.")
            sys.exit(0)
        if lock:
            answer_other_copies(lock)
    try:
        username, password, role = load_config()
    except EOFError:
        print("No saved sign-in details. Run 'python booktotree_counter.py --once' "
              "in a terminal first and answer y to save them, or use the window.")
        sys.exit(1)

    while True:
        print("=== Check at %s ===" % datetime.now().strftime("%Y-%m-%d %H:%M"))
        try:
            run_once(username, password, role)
        except SignInRejected as e:
            # Don't keep hammering the server with a wrong password.
            print("Sign-in was rejected, stopping:", e)
            sys.exit(1)
        except (RuntimeError, KeyError, ValueError) as e:
            print("Error (will try again next check):", e)
        if once:
            break
        minutes = get_interval()
        print("Next check in %g minutes. Press Ctrl+C to stop.\n" % minutes)
        time.sleep(minutes * 60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
