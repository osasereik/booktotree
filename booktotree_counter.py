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
    config.json       your sign-in details and settings (created on first run)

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
                             Set them in the window's Settings tab.
    reviewer_fallback        true/false: grab a reviewer book that way
                             (default true; does nothing until the reviewer
                             details are saved)

Uses only the Python standard library (Python 3.8+).
"""

import calendar
import csv
import getpass
import json
import os
import re
import sys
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
DEFAULT_INTERVAL_MINUTES = 30
DEFAULTS = {
    "check_interval_minutes": DEFAULT_INTERVAL_MINUTES,
    "minutes_per_1000_names": 30,
    "target_hours_per_week": 40,
    "auto_claim": True,
    "reviewer_fallback": True,
}
RETIRED_SETTINGS = ("target_hours_per_period",)  # the target is per week now


def fill_defaults(cfg):
    """Add any missing settings and drop ones that are no longer used."""
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    for k in RETIRED_SETTINGS:
        cfg.pop(k, None)
    return cfg


# ---------------------------------------------------------------- settings
def load_config():
    """Username / password / role from env vars, config.json, or a prompt."""
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)

    username = os.environ.get("BOOKTOTREE_USERNAME") or cfg.get("username")
    password = os.environ.get("BOOKTOTREE_PASSWORD") or cfg.get("password")
    role = os.environ.get("BOOKTOTREE_ROLE") or cfg.get("role") or "lead"

    asked = False
    if not username:
        username = input("book-to-tree username: ").strip()
        asked = True
    if not password:
        password = getpass.getpass("book-to-tree password (hidden): ")
        asked = True

    if asked:
        answer = input("Save these in config.json so you aren't asked again? [y/N] ")
        if answer.strip().lower().startswith("y"):
            cfg.update({"username": username, "password": password, "role": role})
            print("Saving to", CONFIG_PATH)

    # Make sure the timer setting is always there to edit.
    if asked or any(k not in cfg for k in DEFAULTS):
        fill_defaults(cfg)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)

    return username, password, role


def get_interval():
    """Minutes between checks, re-read from config.json before every wait."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            minutes = float(json.load(f).get("check_interval_minutes", DEFAULT_INTERVAL_MINUTES))
    except (OSError, ValueError, TypeError):
        return DEFAULT_INTERVAL_MINUTES
    return minutes if minutes >= 1 else 1  # never faster than once a minute


def get_setting(key):
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            value = float(json.load(f).get(key, DEFAULTS[key]))
    except (OSError, ValueError, TypeError):
        return DEFAULTS[key]
    return value if value > 0 else DEFAULTS[key]


def auto_claim_enabled():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return bool(json.load(f).get("auto_claim", DEFAULTS["auto_claim"]))
    except (OSError, ValueError):
        return DEFAULTS["auto_claim"]


def reviewer_sign_in():
    """(username, password) of the reviewer sign-in, or None when it is
    switched off or the details have not been saved."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    if not cfg.get("reviewer_fallback", DEFAULTS["reviewer_fallback"]):
        return None
    username = os.environ.get("BOOKTOTREE_REVIEWER_USERNAME") or cfg.get("reviewer_username")
    password = os.environ.get("BOOKTOTREE_REVIEWER_PASSWORD") or cfg.get("reviewer_password")
    return (username, password) if username and password else None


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


def span_weekdays(span):
    """How many Monday-Friday days fall in a (start, end) span."""
    start, end = (datetime.strptime(s, "%Y-%m-%d") for s in span)
    days = (end - start).days + 1
    return sum(1 for i in range(days) if (start + timedelta(days=i)).weekday() < 5)


def target_minutes(span):
    """Target for a (start, end) span. The weekly target is five working
    days, Monday to Friday (40 hrs = 8 hrs a day), so a span's target is one
    day's share for each weekday in it. The work itself can be done on any
    day; weekends just don't add to the target."""
    return get_setting("target_hours_per_week") * 60 * span_weekdays(span) / 5.0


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


def free_books(books, user, role):
    """Books nobody holds that this account may take, biggest first.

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
    def size(b):
        n = b.get("people")
        return len(n) if isinstance(n, list) else (n if isinstance(n, (int, float)) else 0)

    # Most individuals first; ties go to the one that has waited longest.
    out.sort(key=lambda b: (-size(b), b.get("reviewerAt") or "9999", str(b.get("title"))))
    return out


def grab_free_book(books, user, token, role):
    """Claim one free book. Returns True if a book was taken."""
    candidates = free_books(books, user, role)
    if not candidates:
        print("Not holding a book, and no free book is available as %s right now." % role)
        return False
    for b in candidates[:3]:  # someone may take one a moment before us
        try:
            api("/api/books/%s/claim" % b["id"], token, body={}, role=role)
        except RuntimeError as e:
            print("  could not take %r: %s" % (b.get("title"), e))
            continue
        print("Grabbed a free book for you as %s: %s (%s individuals)"
              % (role, b.get("title") or b["id"], b.get("people", "?")))
        return True
    print("Not holding a book, and the free %s books could not be taken." % role)
    return False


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
    sign out again. Returns True if a book was taken. Nothing is tracked from
    this sign-in: a book taken here shows up under the lead sign-in."""
    details = reviewer_sign_in()
    if not details:
        return False
    if details in _reviewer_rejected:
        print("Reviewer sign-in was rejected earlier; not trying it again until it is changed.")
        return False
    try:
        token, user = sign_in(details[0], details[1], "reviewer")
    except SignInRejected as e:
        _reviewer_rejected.add(details)  # don't keep hammering with a wrong password
        print("Reviewer sign-in was rejected, so no reviewer book was taken. "
              "Set the reviewer sign-in again in Settings. (%s)" % e)
        return False
    except (RuntimeError, KeyError) as e:
        print("Note: could not sign in as reviewer this time (%s)" % e)
        return False
    print("Signed in as %s (reviewer) to look for a book" % (user.get("name") or details[0]))
    try:
        books = fetch_books(token, "reviewer")
        if any(is_holding(b, user.get("id")) for b in books):
            print("Already holding a book as reviewer; not taking another.")
            return False
        return grab_free_book(books, user, token, "reviewer")
    except RuntimeError as e:
        print("Note: could not look for a reviewer book this time (%s)" % e)
        return False
    finally:
        try:
            api("/api/auth/logout", token, body={}, role="reviewer")
        except RuntimeError:
            pass


def run_once(username, password, role):
    token, user = sign_in(username, password, role)
    uid = user["id"]
    print("Signed in as %s (%s)" % (user.get("name") or username, role))

    books = fetch_books(token, role)

    # Not holding anything: take a lead book, and only if none can be taken,
    # sign in as reviewer for a moment and take a reviewer book instead.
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

    with open(LOG_JSON, "w", encoding="utf-8") as f:
        json.dump({"updated": now, "total_individuals": total, "books": log}, f, indent=2)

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


def main():
    for stream in (sys.stdout, sys.stderr):
        try:  # book titles may contain characters the Windows console can't show
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError):
            pass

    once = "--once" in sys.argv
    try:
        username, password, role = load_config()
    except EOFError:
        print("No saved sign-in details. Run 'python booktotree_counter.py --once' "
              "in a terminal first and answer y to save them.")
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
