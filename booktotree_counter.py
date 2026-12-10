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
    weeks/            one file per week (Monday-Sunday) listing the books done
                      in it, with minutes and hours credited and how much is
                      left to reach the target
    periods/          the same, one file per pay period (1st-15th, 16th-end
                      of month)
    period_summary.txt  the current week's and period's totals at a glance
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
    reviewer_password        only to grab a book: when a lead is not holding
                             a book and no lead book can be taken, the
                             script signs in as reviewer, takes a free
                             reviewer book and signs out again. Everything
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

Only one copy runs on a timer at a time: starting a second one brings up the
first instead. Uses only the Python standard library (Python 3.8+).
"""

import calendar
import csv
import getpass
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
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
# Manager > Windows Credentials), not in config.json. A password that an
# older version left in config.json is moved across the first time it is
# needed. On a computer without Credential Manager they stay in config.json.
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


def _cred_target(key):
    return "%s: %s" % (CRED_PREFIX, CRED_LABELS[key])


def _cred_write(key, username, secret):
    found = _cred_api()
    if not found or not secret:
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
    found = _cred_api()
    if found:
        found[1].CredDeleteW(_cred_target(key), 1, 0)


def password_store():
    """Where passwords are kept on this computer, for showing to the user."""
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
    else:  # no Credential Manager here: keep it in config.json as before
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
    """The file in the Windows Startup folder that opens the window at
    sign-in, or None on a computer that has no such folder."""
    appdata = os.environ.get("APPDATA")
    if os.name != "nt" or not appdata:
        return None
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs",
                        "Startup", "booktotree.cmd")


def autostart_enabled():
    path = startup_file()
    return bool(path and os.path.exists(path))


def set_autostart(on):
    """Add or remove the Startup file. Returns True if it is now as asked."""
    path = startup_file()
    if not path:
        return not on
    try:
        if on:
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


def entries_in(log, span):
    """The books credited inside a (start, end) span, oldest first."""
    out = []
    for e in log.values():
        d = parse_when(e.get("done_at"))
        if d and span[0] <= d.strftime("%Y-%m-%d") <= span[1]:
            out.append(e)
    out.sort(key=lambda e: e.get("done_at") or "")
    return out


def pace(log, span, now):
    """For a span that contains today: the time done today and the time
    needed each day from here to reach the target. Minutes throughout."""
    rate = get_setting("minutes_per_1000_names")
    target = target_minutes(span)
    today = now.strftime("%Y-%m-%d")
    done = today_done = 0.0
    for e in entries_in(log, span):
        m = e.get("individuals", 0) / 1000.0 * rate
        done += m
        if parse_when(e.get("done_at")).strftime("%Y-%m-%d") == today:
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


def write_period_files(log, now):
    """One CSV per week and per pay period; returns the summary text for the
    current week and period."""
    rate = get_setting("minutes_per_1000_names")
    lines = []
    for kind, (span_of, folder) in SPANS.items():
        groups = {}
        for e in log.values():
            d = parse_when(e.get("done_at"))
            if d:
                groups.setdefault(span_of(d), []).append(e)
        current = span_of(now)
        groups.setdefault(current, [])

        os.makedirs(folder, exist_ok=True)
        for span, entries in groups.items():
            start, end = span
            target_min = target_minutes(span)
            entries.sort(key=lambda e: e.get("done_at") or "")
            names = sum(e.get("individuals", 0) for e in entries)
            done_min = names / 1000.0 * rate
            left_min = max(0.0, target_min - done_min)
            names_left = int(round(left_min / rate * 1000))

            with open(os.path.join(folder, "%s_to_%s.csv" % (start, end)),
                      "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["Book ID", "Title", "Individuals", "Date done", "Minutes credited", "Hours credited"])
                for e in entries:
                    m = e.get("individuals", 0) / 1000.0 * rate
                    w.writerow([e.get("book_id"), e.get("title"), e.get("individuals"),
                                (e.get("done_at") or "")[:10], round(m, 1), round(m / 60.0, 2)])
                w.writerow([])
                w.writerow(["", kind.capitalize(), "%s to %s" % (start, end)])
                w.writerow(["", "Books done", len(entries)])
                w.writerow(["", "Individuals", names])
                w.writerow(["", "Minutes done", round(done_min, 1)])
                w.writerow(["", "Hours done", round(done_min / 60.0, 2)])
                w.writerow(["", "Working days", span_weekdays(span)])
                w.writerow(["", "Target hours", round(target_min / 60.0, 2)])
                w.writerow(["", "Minutes left", round(left_min, 1)])
                w.writerow(["", "Hours left", round(left_min / 60.0, 2)])
                w.writerow(["", "Individuals left to reach target", names_left])

            if span == current:
                lines += [
                    "%s %s to %s" % (kind.capitalize(), start, end),
                    "  Books done:   %d (%d individuals)" % (len(entries), names),
                    "  Time done:    %s" % fmt_time(done_min),
                    "  Target:       %s" % fmt_time(target_min),
                    "  Time left:    %s  = about %d more individuals" % (fmt_time(left_min), names_left),
                    "  Pace:         %s" % pace_text(pace(log, span, now)),
                ]

    for e in log.values():
        if e.get("currently_working_on") and not e.get("done_at"):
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


def sign_in(username, password, role):
    """Returns (token, user). Raises SignInRejected on a wrong password."""
    # At laptop start-up the Wi-Fi may not be connected yet: retry for ~5 minutes.
    for attempt in range(20):
        try:
            login = api("/api/auth/login", body={
                "identifier": username, "password": password, "role": role, "remember": False})
            return login["token"], login["user"]
        except RuntimeError as e:
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                raise SignInRejected(str(e))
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
        try:
            api("/api/auth/logout", token, body={}, role="reviewer")
        except RuntimeError:
            pass


def run_once(username, password, role):
    """One check. Returns {"grabbed": the book taken for you, or None}."""
    token, user = sign_in(username, password, role)
    uid = user["id"]
    print("Signed in as %s (%s)" % (user.get("name") or username, role))

    books = fetch_books(token, role)

    # Not holding anything: take a lead book, and only if none can be taken,
    # sign in as reviewer for a moment and take a reviewer book instead.
    grabbed = None
    if auto_claim_enabled() and not any(is_holding(b, uid) for b in books):
        grabbed = grab_free_book(books, user, token, role)
        if not grabbed and role == "lead":
            grabbed = grab_as_reviewer()
        if grabbed:
            books = fetch_books(token, role)
    by_id = {b.get("id"): b for b in books}

    # Books I have touched before, from my review history.
    # done_dates: the first time each book shows up in my history, which
    # decides the period the book is credited to (each book is credited once).
    history_ids = set()
    done_dates = {}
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
            # A finished book may have left the main list; keep it countable.
            if bid not in by_id:
                by_id[bid] = {"id": bid, "title": ev.get("title")}
    except RuntimeError as e:
        print("Note: review history not available (%s)" % e)

    # Load the existing log so books that later leave the site stay counted.
    log = {}
    if os.path.exists(LOG_JSON):
        with open(LOG_JSON, encoding="utf-8") as f:
            log = json.load(f).get("books", {})

    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M")
    current_titles = []
    for bid, book in by_id.items():
        current = is_current(book, uid)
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
            entry["done_at"] = done_dates[bid].strftime("%Y-%m-%d %H:%M")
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
        w.writerow(["Book ID", "Title", "Individuals", "Status", "Currently working on", "First seen", "Last checked"])
        for e in rows:
            w.writerow([e.get("book_id"), e.get("title"), e.get("individuals"), e.get("status"),
                        "yes" if e.get("currently_working_on") else "", e.get("first_seen"), e.get("last_checked")])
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

    try:
        api("/api/auth/logout", token, body={}, role=role)
    except RuntimeError:
        pass
    return {"grabbed": grabbed}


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
