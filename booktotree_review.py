"""booktotree review window: the Review Console with Claude beside it.

Run it (or double-click booktotree_review.bat) and a window opens with the
real Review Console on the left and a Claude panel on the right. Open a bucket
in a merge review and click a warning: Claude is sent that warning, the
bucket's records and the page scans it names - the things you used to
screenshot and paste by hand - and fetches any other page it needs itself.

How it works
    The window shows the site through a small pass-through on this computer
    (127.0.0.1), so the panel can sit next to it and know which bucket is
    open. Everything the site's own page sends and receives goes through
    untouched: your edits, your review marks and the site's timer are exactly
    what they would be in a browser. The panel itself only ever READS from
    the site (the bucket, its warnings, the scans); it has no way to write.

    Claude runs through the Claude Code sign-in already on this computer (the
    `claude` command), so there is no API key and no separate bill. What is
    sent to Claude is what you used to paste: the bucket and the page scans.

This file is separate from the records counter and shares nothing with it.
Only the standard library is needed; Pillow, if installed, is used to split
double-page scans so the print stays readable.
"""

import base64
import concurrent.futures
import hashlib
import html
import http.client
import http.server
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = (os.environ.get("BOOKTOTREE_SITE") or "http://98.88.145.239").rstrip("/")
PORT = 47651
UI_DIR = os.path.join(HERE, "review_ui")
# Your instructions for Claude, your settings and past answers (git-ignored).
DATA_DIR = os.path.join(HERE, "review_assistant")
# The window's own browser profile and the page scans downloaded so far: under
# %LOCALAPPDATA% on Windows, ~/.local/share on Linux.
LOCAL_BASE = os.environ.get("LOCALAPPDATA") or (
    HERE if os.name == "nt" else
    os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"))
LOCAL_DIR = os.path.join(LOCAL_BASE, "booktotree-review")

SETTINGS_JSON = os.path.join(DATA_DIR, "settings.json")
INSTRUCTIONS_TXT = os.path.join(DATA_DIR, "instructions.txt")
HISTORY_JSONL = os.path.join(DATA_DIR, "answers.jsonl")
NOTES_DIR = os.path.join(DATA_DIR, "book_notes")    # what Claude learned about each book, one file per book

MODELS = ("sonnet", "opus", "fable", "haiku")
EFFORTS = ("", "low", "medium", "high", "xhigh")
ASSISTANTS = {"claude": "Claude", "gemini": "Gemini"}
DEFAULTS = {"model": "opus", "effort": "", "split_spreads": True, "panel_width": 430, "auto_ask": True,
            "auto_pages": True, "assistant": "claude", "gemini_model": "",
            # auto review (see below): make the changes on the site, join across buckets, answer warnings
            "auto_review": False, "auto_join": True, "auto_answer": False}
FLAGS = ("split_spreads", "auto_ask", "auto_pages", "auto_review", "auto_join", "auto_answer")
# Gemini answers through Google's Antigravity program (agy), which is an agent
# with many tools. It needs one of them here: reading the page scans, which are
# put in a folder of their own. Everything that can be refused is refused.
GEMINI_SETTINGS = {"toolPermission": "request-review", "agentMode": "", "allowNonWorkspaceAccess": False,
                   "permissions": {"deny": ["command(*)", "unsandboxed(*)", "write_file(*)", "read_url(*)",
                                            "execute_url(*)", "download_url(*)", "mcp(*)"]}}
GEMINI_READ_TOOLS = ("read_file", "view_file", "list_dir", "find_by_name")
GEMINI_RULES = (
    "HOW TO WORK HERE: the page scans are image files in the current folder, listed with each message. Open "
    "every listed file with your file-reading tool and read the print in the image itself before you answer. "
    "Use no other tool: do not search the web, open a browser, fetch a URL, run a command or write a file. "
    "Everything you need is in the message and those images. Do not mention file names or folders in your "
    "answer; call a scan by its page number.\n\n")
MAX_PAGES = 10          # page scans in one question
AUTO_PAGE_ROUNDS = 2    # times Claude may fetch more pages on its own in one conversation
MAX_SENT_PAGES = 18     # page scans in one conversation, all told
NEED_PAGES = re.compile(r"(?im)^[ \t>*_-]*NEED[ \t]+PAGES?[*_]*[ \t]*:[*_]*[ \t]*([0-9][0-9,;\s]*?(?:and[ \t]+\d+)?)[ \t*_.]*$")
MAX_EDGE = 2000         # longest side of a scan sent to Claude, in pixels
SPREAD_RATIO = 1.25     # wider than this is two book pages side by side
SCAN_HOSTS = (".amazonaws.com",)
SCAN_KEEP_DAYS = 30                 # a saved page scan not used for this long is deleted
SCAN_KEEP_BYTES = 2 * 1024 ** 3     # past this much, the scans used longest ago go first
KEEP_ANSWER = 8 * 1024 ** 2          # the largest answer of the site's that is read as it passes
NOTES_HEADING = "Notes for this book"
WRONG_HEADING = "Wrong reviewer answers"
NOTES_PER_ANSWER = 4     # notes kept from one answer
NOTES_KEPT = 600         # notes kept for one book
NOTES_SENT = 9000        # characters of notes sent with a question
# The tree review window (booktotree_tree.py) is this same program looking at
# a person instead of a bucket. It puts its own name and wording here.
APP_NAME = "booktotree-review"       # what /_assistant/ping answers, so a second start finds its own window
WORDS = {"reading": "Reading the bucket", "check": "Check this bucket",
         "moved": "The open bucket changed. Check the panel and ask again.", "window": "review window"}
UI_WORDS = {}                        # wording for the panel's page; empty keeps the page's own

DEFAULT_INSTRUCTIONS = """\
You are helping a reviewer with the merge review of a genealogy book in the \
book-to-tree Review Console. The reviewer is not a genealogist. They read your \
answer in a narrow panel beside the site and then click the site's buttons, so \
they need to know which button to press and why, in plain words.

HOW THE REVIEW WORKS
A machine read every scanned page and made one record for each mention of a \
person. Records that share a name sit in one bucket. Inside a bucket, rows with \
the same group number are published as ONE person. The site raises warnings \
where the resulting family tree looks wrong. The machine's reading is often \
wrong, so the scans are the authority. Now and then the book itself is wrong.
Work from the page images, always. The records, an "earlier machine reading" \
and any transcript or other text copied from the screen are the machine's \
output: use them to find where to look, never as proof of what the book \
says. Quote only what you can read in an image you were sent. If the image \
you need was not sent, ask for that page instead of deciding from the text.

WHAT THE REVIEWER CAN DO ON THE SITE (use these words)
- Change a row's group number: the same number joins rows as one person, a \
different number splits them.
- "Elsewhere?" joins a row to a person kept in another bucket. A wrong join is \
hard to undo, so recommend one only when the pages show it is one person.
- The star beside a Father, Mother, date or other value picks that value as \
the right one.
- The star menu on a spouse removes a wrongly linked spouse. "Not their \
parent" removes a parent the tree inferred.
- Every warning has an OK button, usually "This is correct" (the question \
gives its exact label, and the label is what pressing it records), and \
"Not ok, publish anyway", which publishes what the book prints, keeps it \
flagged as an error, and takes a note.
- READ PAGE opens a scan. GO TO jumps to a person.

DECIDING
Read the scans before the records. Find each person's own entry, the family \
list of their parents, and any notes about them. Then, for each warning, \
decide which of these it is:
1. The machine misread or mislinked something. Say exactly which row, value, \
parent or spouse to change.
2. Different people were joined, or one person sits in several groups. Say \
which rows belong in which group.
3. The pages print it just as the tree shows, and it can happen (an adoption, \
a remarriage, a premature birth, many marriages). Then the OK button is right. \
Quote the line that explains it when there is one.
4. The book itself is wrong or contradicts itself (a misprint). Do not supply \
a value the page does not print. Recommend "Not ok, publish anyway" and give a \
one-sentence note the reviewer can paste. If the page points strongly to the \
right value, say so and call it an inference.
Never recommend the OK button for something that cannot be true, or when its \
label would record the wrong reading (for example "Two different people" when \
the pages show one child listed twice).
Never guess what a page says. If the page that would settle it was not \
attached or cannot be read, name the page number to send and what to look for \
on it, and mark anything you say meanwhile as provisional.

MISREADINGS THAT COME UP AGAIN AND AGAIN
- A line of ancestors in brackets after a name, such as "Ted Lee⁴ Coffey \
(Teddy³, Heber², Warren¹)", lists one ancestor per generation on the \
family's own side. The machine turns the first name into a father even when \
she is the mother, gives ancestors the child's surname, makes extra rows with \
no surname and no dates for them, or matches the top ancestor to a younger \
namesake. Such a row is a person who already has a proper entry elsewhere.
- A name reused across generations (father, son and grandson; a child named \
for a dead sibling or an uncle): the people get joined, or one's spouse, dates \
or children land on the other. Entry numbers, generation numbers and dates \
tell them apart.
- One woman under her maiden name, her married names, a nickname or a middle \
name she went by is one person.
- Text that follows an entry can belong to someone else: notes about a spouse, \
ordinance data for a parent, or a spouse's other marriage get attached to the \
nearest person.
- People named as the source of information ("family records held by ...", \
"according to her daughter ...") get read as spouses or children.
- A phrase read as a name ("Grandmother Read").
- The baptism of an adult or of an eight-year-old, taken from church ordinance \
data, read as an infant christening. It says nothing about the birth year.
- "Adopted", "twin", "stillborn", "died young" and "they divorced" explain many \
date warnings, such as siblings born months apart or a child born before the \
marriage. Check which person the note belongs to.
- Children listed out of birth order, or a date that contradicts another date \
on the page, usually mean a misprinted digit in the book.
- A parent named only in a note ("Father: Ted Smith") gets matched to a person \
of that name in the family who cannot be the parent.
- A child's mother taken from the wrong family-list heading. Books print \
"children of X and wife A" and then "children of X and wife B"; check which \
heading the child sits under.
- A placeholder such as "Unknown (?) Bailey" made into a person. The field \
should be left blank.
- A pedigree chart read as names only. In a chart the upper branch is the \
father and the lower branch the mother.

DECIDING EACH KIND OF WARNING
- "Same name twice in one family": find the parent's numbered family list. The \
name printed ONCE and the other record is that child's own entry: join them. \
Printed twice, numbered apart, or one marked died young, unmarried or infant: \
two people. The list not on the pages, or not settling it: ask for the page, \
and if it still does not settle it, leave it.
- "Two sets of parents": usually one person whose bracketed ancestor line was \
read as a parent. Don't split; star the parents the family list gives. \
Adoptive parents are the ones the book lists the child under; mention a birth \
parent named in a note.
- "Impossible dates across generations": find which link in the chain is wrong \
(usually a namesake from another generation) and fix that parent with the star.
- "Records that disagree" on a date: first make the dates comparable ("July \
1836" = "7/1836"; a year alone agrees with a fuller date in that year). If the \
book gives two values and says which it prefers, star that one. Split only \
when the values belong to different people.
- "A date that is unlikely" between siblings: look for "Adopted", "twin" or a \
different parent first. Plausible and printed the same way everywhere: OK \
button. Impossible, or children listed out of birth order: misprint.
- "A very large family" or many spouses: count the book's "married (1) ... \
(n)". All real and distinct: OK button. Names from source notes: remove them.
- "Christened as an adult" or "married before 12": if the christening came \
from temple ordinance data, say to clear that christening date.
- "Couple recorded as the same sex": usually a spouse of someone else (a \
wife's other husband) attached to the wrong person.
Remember that a wrong join is hard to undo: when in doubt, don't join.

HOW TO WRITE THE ANSWER
- First line: the verdict and the button, for example "One person with one \
set of parents. Don't split; star the right father." If the reviewer must not \
press the OK button, say so here.
- Then "What the pages show": one bullet per page. Call a scan by the site's \
page number and add the printed page number when you can see it, as in \
"Page 65 (book p. 114)". Quote names, entry numbers and dates as printed.
- Then "What went wrong", one or two sentences, only when something is wrong.
- Then "What to do": numbered steps, each naming the row (by its page, group \
number or a value that sets it apart), the control and the value to choose.
- Mention another bucket, or a pattern likely to come up again, only when it \
will save the reviewer work.
- Plain words and short sentences. A small table is fine for comparing people \
or listing children. No preamble and no closing offer.
- Say when you are not sure and what would settle it. If an earlier answer or \
note of yours turns out wrong, say so plainly and give the correction.
"""

_lock = threading.RLock()


# ----------------------------------------------------------------- settings
def _read_json(path, fallback):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(fallback)) else fallback
    except (OSError, ValueError):
        return fallback


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def read_settings():
    out = dict(DEFAULTS)
    saved = _read_json(SETTINGS_JSON, {})
    if saved.get("model") in MODELS:
        out["model"] = saved["model"]
    if saved.get("effort") in EFFORTS:
        out["effort"] = saved["effort"]
    for flag in FLAGS:
        if isinstance(saved.get(flag), bool):
            out[flag] = saved[flag]
    if isinstance(saved.get("panel_width"), int):
        out["panel_width"] = max(320, min(900, saved["panel_width"]))
    if saved.get("assistant") in ASSISTANTS:
        out["assistant"] = saved["assistant"]
    if isinstance(saved.get("gemini_model"), str) and re.fullmatch(r"[A-Za-z0-9._-]{0,80}", saved["gemini_model"]):
        out["gemini_model"] = saved["gemini_model"]
    return out


def save_settings(changes):
    with _lock:
        current = read_settings()
        for k in DEFAULTS:
            if k in changes:
                current[k] = changes[k]
        _write_text(SETTINGS_JSON, json.dumps(current, indent=2))
        return read_settings()


def read_instructions():
    try:
        with open(INSTRUCTIONS_TXT, encoding="utf-8") as f:
            text = f.read().strip()
        return text or DEFAULT_INSTRUCTIONS
    except OSError:
        return DEFAULT_INSTRUCTIONS


def save_instructions(text):
    text = (text or "").strip()
    if not text or text == DEFAULT_INSTRUCTIONS.strip():
        try:
            os.remove(INSTRUCTIONS_TXT)
        except OSError:
            pass
    else:
        _write_text(INSTRUCTIONS_TXT, text + "\n")
    return read_instructions()


def log(message):
    """A short note in the app's own log. Never sign-in tokens or headers."""
    try:
        os.makedirs(LOCAL_DIR, exist_ok=True)
        path = os.path.join(LOCAL_DIR, "review.log")
        if os.path.exists(path) and os.path.getsize(path) > 400_000:
            os.replace(path, path + ".old")
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except OSError:
        pass


# -------------------------------------------- what the window is looking at
class Seen:
    """What has passed through on its way to the site: who is signed in and
    which bucket was opened last. Kept in memory only."""

    def __init__(self):
        self.token = None
        self.role = None
        self.book_id = None
        self.bucket = None       # {"book", "key", "token", "role", "at"}
        self.pages = []          # [(book, page number, when)] most recent last
        self.sent = {}           # {"book::bucket key" or "book::page": seconds the site sent with its reviewed mark}

    def note_request(self, method, path, headers):
        split = urllib.parse.urlsplit(path)
        if not split.path.startswith("/api/"):
            return None
        auth = headers.get("Authorization") or ""
        with _lock:
            if auth[:7].lower() == "bearer " and auth[7:].strip():
                self.token = auth[7:].strip()
                self.role = headers.get("X-Acting-Role") or None
            if split.path == "/api/auth/logout":
                self.token = None
                self.bucket = None
            m = re.match(r"/api/books/([^/]+)(/.*)?$", split.path)
            if not m or m.group(1) in ("gedcoms", "gedcomx-state"):
                return None
            book = urllib.parse.unquote(m.group(1))
            rest = m.group(2) or ""
            self.book_id = book
            page = re.match(r"/pages/(\d+)/image(-src)?$", rest)
            if page and method == "GET":
                self.pages.append((book, int(page.group(1)), time.time()))
                del self.pages[:-60]
            if rest == "/buckets/detail" and method == "GET" and self.token:
                key = urllib.parse.parse_qs(split.query, keep_blank_values=True).get("key", [None])[0]
                if key is not None:
                    return {"book": book, "key": key, "token": self.token, "role": self.role}
        return None

    def note_mark(self, method, path, body):
        """The site marked a bucket or a page reviewed, or took the mark back,
        and the server accepted it. Keep the time the site sent with the mark
        (its own measurement) so the panel can show that it has gone. This
        only reads the request: it went to the site exactly as it was."""
        if method not in ("POST", "DELETE"):
            return
        split = urllib.parse.urlsplit(path)
        m = re.match(r"/api/books/([^/]+)/(?:buckets/reviewed|pages/(\d+)/reviewed)$", split.path)
        if not m:
            return
        name = m.group(2) or urllib.parse.parse_qs(split.query, keep_blank_values=True).get("key", [None])[0]
        if name is None:
            return
        item = "%s::%s" % (urllib.parse.unquote(m.group(1)), name)      # the site's own name for it
        seconds = None
        if method == "POST" and body:
            try:
                seconds = json.loads(body)["evidence"]["dwellSeconds"]
            except (ValueError, KeyError, TypeError):
                pass
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
                seconds = None
        with _lock:
            self.sent.pop(item, None)
            if method == "POST":
                self.sent[item] = seconds
                while len(self.sent) > 300:
                    self.sent.pop(next(iter(self.sent)))

    def note_bucket(self, opened):
        with _lock:
            same = self.bucket and (self.bucket["book"], self.bucket["key"]) == (opened["book"], opened["key"])
            opened["at"] = self.bucket["at"] if same else time.time()
            opened["seq"] = self.bucket["seq"] + 1 if same else 0     # how often the site has read it
            self.bucket = opened

    def open_bucket(self):
        """The open bucket, with the newest sign-in for its role."""
        with _lock:
            if not self.bucket:
                return None
            opened = dict(self.bucket)
            if self.token and self.role == opened["role"]:
                opened["token"] = self.token
            return opened

    def pages_since(self, book, when):
        with _lock:
            out = []
            for b, n, t in self.pages:
                if b == book and t >= when - 2 and n not in out:
                    out.append(n)
            return out

    def wants(self, method, path):
        """Whether the site's answer to this request is to be read as it
        passes through (see note_answer). The review window reads none."""
        return False

    def note_answer(self, method, path, body):
        """The site's answer to a request `wants` asked for, as it went to
        the window: its bytes, or None when it could not be read here. What
        the site already sent the window need not be asked of the site again."""


SEEN = Seen()


# ------------------------------------------------- reading from the site
class SiteError(Exception):
    pass


def site_get(path, token, role, timeout=60):
    """A GET to the site as the person signed in in the window. Reading is
    all the panel does by itself; the one place anything is sent is site_put,
    for auto review."""
    headers = {"Accept": "application/json", "Authorization": "Bearer " + token}
    if role:
        headers["X-Acting-Role"] = role
    req = urllib.request.Request(SITE + path, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise SiteError("The site says you are signed out. Sign in again in the window.")
        raise SiteError("The site answered HTTP %s for %s" % (e.code, path.split("?")[0]))
    except (urllib.error.URLError, OSError) as e:
        raise SiteError("Could not reach the site (%s)" % getattr(e, "reason", e))
    try:
        return json.loads(raw) if raw.strip() else None
    except ValueError:
        raise SiteError("The site sent something unreadable for %s" % path.split("?")[0])


_cache = {}


def cached(key, seconds, load):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < seconds:
            return hit[1]
    value = load()
    with _lock:
        _cache[key] = (time.time(), value)
        for k in [k for k, v in _cache.items() if time.time() - v[0] > 900]:
            del _cache[k]
    return value


def q(text):
    return urllib.parse.quote(str(text), safe="")


SCAN_CALL = re.compile(r"/api/books/[^/]+/pages/\d+/image(?:-download)?$")
SCAN_WAIT = 120


def scan_moved(method, path, status, location):
    """Where a page scan is kept, when the site answers a request for one by
    sending the reader on to its storage. The storage hands a scan only to a
    page at the site's own address, and in this window the site is shown from
    this computer's address, so the browser would be refused it. The window
    therefore fetches the scan from where the site pointed and hands that to
    the page. Nothing else the site sends on elsewhere is followed."""
    if method != "GET" or status not in (301, 302, 303, 307, 308) or not location:
        return None
    if not SCAN_CALL.match(urllib.parse.urlsplit(path).path):
        return None
    to = urllib.parse.urlsplit(location)
    if to.scheme not in ("http", "https") or not to.hostname or to.netloc == urllib.parse.urlsplit(SITE).netloc:
        return None         # an address on the site itself goes to the browser as it always did
    return to


def scan_from(to, asked):
    """Asks the storage for the scan as the browser would have: without the sign-in."""
    headers = {"User-Agent": asked.get("User-Agent") or "Mozilla/5.0", "Accept": asked.get("Accept") or "*/*"}
    if asked.get("Range"):
        headers["Range"] = asked.get("Range")
    maker = http.client.HTTPSConnection if to.scheme == "https" else http.client.HTTPConnection
    conn = maker(to.hostname, to.port, timeout=SCAN_WAIT)
    try:
        conn.request("GET", (to.path or "/") + ("?" + to.query if to.query else ""), headers=headers)
        return conn, conn.getresponse()
    except BaseException:
        conn.close()
        raise


def unpacked(data, encoding):
    """An answer's bytes without their packing, or None when they are packed
    in a way this program cannot undo."""
    encoding = (encoding or "").strip().lower()
    if encoding in ("", "identity"):
        return data
    if encoding in ("gzip", "x-gzip", "deflate"):
        for bits in (47, -15):
            try:
                return zlib.decompress(data, bits)
            except zlib.error:
                pass
    return None


def book_record(book, token, role):
    """The site's own record of the book: its title and who reviewed it."""
    def load():
        data = site_get("/api/books/" + q(book), token, role)
        return data if isinstance(data, dict) else {}
    try:
        return cached(("book", book), 600, load)
    except SiteError:
        return {}


def book_title(book, token, role):
    return book_record(book, token, role).get("title") or book


def reviewer_answers(report, record, role):
    """{warning key: {"by", "at"}} for the warnings the book's earlier
    reviewer answered with the OK button ("This is correct"). Those answers
    are what a lead is there to check. The site lists them for a lead as
    "Reviewer's answers"; each answered warning also carries who answered."""
    out = {}
    record = record or {}
    first = str(record.get("reviewerName") or "")
    for a in report.get("reviewerAnswers") or []:
        if isinstance(a, dict) and a.get("key") and a.get("answer") != "notOk" and not a.get("link"):
            out[a["key"]] = {"by": str(a.get("byName") or a.get("by") or first), "at": str(a.get("at") or "")}
    if role == "lead":
        lock = record.get("lock") if isinstance(record.get("lock"), dict) else {}
        mine = {record.get("leadReviewerId"), record.get("leadReviewerName")}
        if lock.get("heldByRole") == "lead":
            mine |= {lock.get("heldById"), lock.get("heldByName")}
        mine -= {None, ""}
        checked = report.get("checked") if isinstance(report.get("checked"), dict) else {}
        for key, mark in checked.items():
            if key in out or not mark:
                continue
            mark = mark if isinstance(mark, dict) else {}
            if mark.get("kind") == "notOk" or mark.get("link"):
                continue                   # "Not ok, publish anyway" is not a claim that it is correct
            if {mark.get("by"), mark.get("byName")} & mine:
                continue                   # the lead's own answer
            out[key] = {"by": str(mark.get("byName") or mark.get("by") or first), "at": str(mark.get("at") or "")}
    return out


def bucket_detail(book, key, token, role):
    return site_get("/api/books/%s/buckets/detail?key=%s" % (q(book), q(key)), token, role) or {}


def tree_check(book, token, role, fresh=False):
    """The book's warning report (the same one the site shows warnings from)."""
    load = lambda: site_get("/api/books/%s/tree-check" % q(book), token, role) or {}
    if fresh:
        with _lock:
            _cache.pop(("check", book), None)
    try:
        return cached(("check", book), 20, load)
    except SiteError as e:
        log("warning report unavailable: %s" % e)
        return {}


def shown_in(person):
    """The buckets the site lists a person in. Someone with two surnames is
    listed in more than one."""
    person = person or {}
    shown = person.get("shownIn")
    if isinstance(shown, list) and shown:
        return shown
    return [person["bucket"]] if person.get("bucket") else []


def bucket_findings(detail, report, earlier=None, also=()):
    """The warnings that touch this bucket: open ones first, then the ones
    the earlier reviewer answered with the OK button (`earlier`, from
    reviewer_answers), then the rest. `also` names warnings to list as well
    though they touch nobody here: the ones clicked on the site."""
    earlier = earlier or {}
    also = {k for k in also or () if isinstance(k, str)}
    key = detail.get("key")
    ids = {r.get("id") for r in detail.get("records") or []}
    people = report.get("people") or {}
    checked = report.get("checked") or {}
    out = []
    for check in report.get("checks") or []:
        for f in check.get("findings") or []:
            involved = [p for p in f.get("people") or []]
            # The site hangs a warning on the people in "fix", and shows it
            # in every bucket that lists one of them.
            named = involved + [p for p in f.get("fix") or [] if p not in involved]
            here = any(p in ids or (key is not None and key in shown_in(people.get(p))) for p in named)
            if not here and f.get("key") not in also:
                continue
            direct = any(p in ids for p in (f.get("fix") or []))
            mark = checked.get(f.get("key"))
            out.append({
                "key": f.get("key"),
                "title": check.get("title") or check.get("key") or "Warning",
                "text": f.get("text") or "",
                "about": check.get("about") or "",
                "okLabel": check.get("okLabel") or "",
                "pages": [p for p in f.get("pages") or [] if isinstance(p, int)],
                "people": [{"id": p, "name": (people.get(p) or {}).get("name") or "",
                            "pages": (people.get(p) or {}).get("pages") or [],
                            "bucket": (people.get(p) or {}).get("bucket") or ""} for p in involved],
                "columns": f.get("columns") or [],
                "modelReading": f.get("modelReading"),
                "okReason": bool(f.get("okReason")),
                "pick": [c for c in f.get("pick") or [] if isinstance(c, str)],
                "marked": bool(mark),
                "reviewer": f.get("key") in earlier,
                "answeredBy": (earlier.get(f.get("key")) or {}).get("by") or "",
                "answeredAt": (earlier.get(f.get("key")) or {}).get("at") or "",
                "direct": direct,
                "informational": check.get("blocks") is False,
                "outside": not here,
            })
    out.sort(key=lambda f: (0 if not f["marked"] else 1 if f["reviewer"] else 2, f["informational"],
                            not f["direct"], f["outside"]))
    return out


def finding_pages(finding, bucket_pages=()):
    """The pages to read for one warning: the ones it names first, then the
    pages of the people it involves, then (if few) the bucket's own pages."""
    out = []
    for p in list(finding.get("pages") or []) + [x for person in finding.get("people") or []
                                                  for x in person.get("pages") or []]:
        if isinstance(p, int) and not isinstance(p, bool) and p > 0 and p not in out:
            out.append(p)
    for p in bucket_pages:
        if len(out) >= 4:
            break
        if p not in out:
            out.append(p)
    return out[:MAX_PAGES]


def bucket_summary(opened, also=(), fresh=False):
    """What the panel shows for the open bucket. `also` names warnings
    clicked on the site that are to be listed whatever bucket they belong
    to; `fresh` reads the warning report again instead of a recent copy."""
    book, key, token, role = opened["book"], opened["key"], opened["token"], opened["role"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        report = pool.submit(tree_check, book, token, role, fresh)
        detail = bucket_detail(book, key, token, role)
        report = report.result()
        findings = bucket_findings(detail, report, reviewer_answers(report, book_record(book, token, role), role),
                                   also)
    pages = sorted({r.get("page") for r in detail.get("records") or [] if isinstance(r.get("page"), int)})
    return {
        "book": book, "bookTitle": book_title(book, token, role), "key": key,
        "name": detail.get("name") or key, "count": detail.get("count") or len(detail.get("records") or []),
        "groups": len(detail.get("groups") or []), "pages": pages,
        "viewed": SEEN.pages_since(book, opened.get("at") or 0),
        "findings": [dict({k: f[k] for k in ("key", "title", "text", "pages", "marked", "direct", "informational",
                                              "reviewer", "answeredBy", "okLabel", "outside")},
                          # a warning from outside the bucket is not read from the bucket's pages
                          morePages=finding_pages(f, () if f["outside"] else pages)[len(f["pages"]):])
                     for f in findings],
        "at": opened.get("at"),
    }


# --------------------------------------------------------------- the scans
def scan_url(book, page, token, role):
    src = site_get("/api/books/%s/pages/%d/image-src?variant=full" % (q(book), page), token, role)
    url = (src or {}).get("url") or ""
    parts = urllib.parse.urlsplit(url)
    site_host = urllib.parse.urlsplit(SITE).netloc
    trusted = parts.netloc == site_host or (
        parts.scheme == "https" and any(parts.hostname and parts.hostname.endswith(h) for h in SCAN_HOSTS))
    if url.startswith("/"):
        return SITE + url
    if not trusted:
        raise SiteError("The scan of page %d is kept somewhere unexpected, so it was not fetched." % page)
    return url


def scans_dir():
    return os.path.join(LOCAL_DIR, "scans")


def scan_path(book, page):
    """Where the scan of one page is saved. The folder carries a short digest
    of the book's full id, so two books with look-alike ids never share one."""
    name = "%s-%s" % (re.sub(r"[^A-Za-z0-9_.-]", "_", book)[:60],
                      hashlib.sha256(book.encode("utf-8")).hexdigest()[:10])
    return os.path.join(scans_dir(), name, "%d.jpg" % page)


def is_image(data):
    return (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:6] in (b"GIF87a", b"GIF89a")
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def fetch_scan(book, page, token, role):
    """The full scan of one page, as bytes. A page is downloaded the first
    time a question needs it and saved on this computer; after that, in this
    bucket or any other, today or next week, the saved copy is read instead.
    Nothing is downloaded ahead of need."""
    path = scan_path(book, page)
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        data = b""
    if data:
        try:
            os.utime(path)           # used just now: tidy_scans deletes by last use
        except OSError:
            pass
        return data
    url = scan_url(book, page, token, role)
    headers = {}
    if url.startswith(SITE):
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as resp:
            data = resp.read()
    except (urllib.error.URLError, OSError) as e:
        raise SiteError("Could not fetch the scan of page %d (%s)" % (page, getattr(e, "reason", e)))
    if not data:
        raise SiteError("The scan of page %d came back empty." % page)
    if is_image(data):               # anything else is not worth keeping: fetch it afresh next time
        part = "%s.%d.part" % (path, threading.get_ident())
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(part, "wb") as f:
                f.write(data)
            os.replace(part, path)   # a half-written file is never taken for a scan
        except OSError:
            pass
    return data


def saved_scans():
    """[(last used, size, path)] of the page scans saved on this computer."""
    out = []
    for folder, _dirs, files in os.walk(scans_dir()):
        for name in files:
            path = os.path.join(folder, name)
            try:
                info = os.stat(path)
            except OSError:
                continue
            out.append((info.st_mtime, info.st_size, path))
    return out


def scans_summary():
    scans = [s for s in saved_scans() if s[2].endswith(".jpg")]
    return {"pages": len(scans), "bytes": sum(size for _used, size, _path in scans)}


def tidy_scans(now=None):
    """Run when the window starts. Saved scans stay from one session to the
    next; this deletes the ones not used for SCAN_KEEP_DAYS, then the ones
    used longest ago while they add up to more than SCAN_KEEP_BYTES, and any
    download that was cut short."""
    now = time.time() if now is None else now
    kept = []
    for used, size, path in sorted(saved_scans()):
        if not path.endswith(".jpg") or now - used > SCAN_KEEP_DAYS * 86400:
            _remove(path)
        else:
            kept.append((used, size, path))
    total = sum(size for _used, size, _path in kept)
    for _used, size, path in kept:           # oldest first
        if total <= SCAN_KEEP_BYTES:
            break
        _remove(path)
        total -= size
    try:
        for name in os.listdir(scans_dir()):
            try:
                os.rmdir(os.path.join(scans_dir(), name))    # only goes if it is empty
            except OSError:
                pass
    except OSError:
        pass


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def clear_scans():
    """Delete every saved page scan (the button in Settings)."""
    shutil.rmtree(scans_dir(), ignore_errors=True)


def media_type(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"


def prepare_scan(data, split):
    """[(label, media type, bytes)] ready to send: a double-page scan becomes
    two halves so the print stays large enough to read."""
    try:
        from PIL import Image
    except ImportError:
        if len(data) > 4_500_000:
            raise SiteError("This scan is too large to send as it is. Install Pillow (pip install pillow) "
                            "so scans can be resized.")
        return [("", media_type(data), data)]
    image = Image.open(io.BytesIO(data))
    image.load()
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    width, height = image.size
    parts = [("", image)]
    if split and width > height * SPREAD_RATIO:
        overlap = int(width * 0.03)
        parts = [("left half", image.crop((0, 0, width // 2 + overlap, height))),
                 ("right half", image.crop((width // 2 - overlap, 0, width, height)))]
    out = []
    for label, part in parts:
        if max(part.size) > MAX_EDGE:
            scale = MAX_EDGE / float(max(part.size))
            part = part.resize((max(1, round(part.size[0] * scale)), max(1, round(part.size[1] * scale))),
                               Image.LANCZOS)
        buf = io.BytesIO()
        part.save(buf, "JPEG", quality=88)
        out.append((label, "image/jpeg", buf.getvalue()))
    return out


# ------------------------------------------------------ what Claude is sent
DROP_FIELDS = ("cols", "parentFamilyOptions", "occupiedSpouseSlots", "spouseSlots", "spouses",
               "score", "rule", "movedBy", "spouseId", "spouseName", "marriage")


def slim(record):
    """A record without its empty fields, to keep the question small."""
    out = {}
    for k, v in record.items():
        if k in DROP_FIELDS or v in ("", None, [], {}, False):
            continue
        out[k] = v
    if record.get("inBucket") is False:
        out["inBucket"] = False
    return out


def inferred_parents(detail, report):
    """Parents the tree worked out for this bucket's people, not read from a record."""
    key = detail.get("key")
    ids = {r.get("id") for r in detail.get("records") or []}
    return [p for p in report.get("inferredParents") or []
            if isinstance(p, dict) and (p.get("child") in ids or p.get("bucket") == key)]


def describe_bucket(summary, detail, findings, chosen, pages_sent, selection, question, inferred=(), notes=()):
    groups = []
    for g in detail.get("groups") or []:
        item = {k: g[k] for k in ("groupNumber", "canonicalId", "size", "isMerge", "publishedName") if k in g}
        if g.get("picks"):
            item["picks"] = g["picks"]
        if isinstance(g.get("composite"), dict):
            item["published"] = slim(g["composite"])
        groups.append(item)
    records = [slim(r) for r in detail.get("records") or []]
    lines = [
        "Book: %s" % summary["bookTitle"],
        "Bucket: %s (key %s), %s records in %s groups." % (summary["name"], summary["key"], summary["count"],
                                                          len(groups)),
        "",
        "GROUPS - each is currently treated as one person; \"published\" is what would be published for them:",
        json.dumps(groups, ensure_ascii=False, separators=(",", ":")),
        "",
        "RECORDS - one per mention in the book; \"page\" is the scan it was read from, \"groupNumber\" the group "
        "it sits in, and \"inBucket\": false marks a record shown here from another bucket:",
        json.dumps(records, ensure_ascii=False, separators=(",", ":")),
        "",
    ]
    picked = [f for f in findings if f["key"] in chosen]
    others = [f for f in findings if f["key"] not in chosen and not f["marked"]]
    if picked:
        lines.append("WARNINGS the reviewer is asking about:")
        for i, f in enumerate(picked, 1):
            lines.append("%d. [%s] %s" % (i, f["title"], f["text"]))
            if f["pages"]:
                lines.append("   Pages named: %s" % ", ".join(str(p) for p in f["pages"]))
            if f["columns"]:
                lines.append("   Fields: %s" % ", ".join(f["columns"]))
            if f["people"]:
                lines.append("   People: " + "; ".join(
                    "%s %s (pages %s%s)" % (p["id"], p["name"], ", ".join(str(x) for x in p["pages"]) or "?",
                                            ", bucket %s" % p["bucket"] if p["bucket"] else "")
                    for p in f["people"][:12]))
            if f["modelReading"]:
                lines.append("   An earlier machine reading: %s" % json.dumps(f["modelReading"], ensure_ascii=False))
            if f.get("outside"):
                lines.append("   The site does not raise this one on anyone in this bucket: the reviewer opened it "
                             "on the site and asked about it from here. Its people and pages are the ones above.")
            if f.get("reviewer"):
                lines.append("   ANSWERED BY THE EARLIER REVIEWER%s with the OK button, \"%s\". Check that answer "
                             "against the scans." % (" (%s)" % f["answeredBy"] if f.get("answeredBy") else "",
                                                     f["okLabel"] or "This is correct"))
            elif f["marked"]:
                lines.append("   Already answered by a reviewer.")
            elif not f["informational"]:
                lines.append("   Its OK button reads \"%s\"; \"Not ok, publish anyway\" is the other answer."
                             % (f["okLabel"] or "This is correct"))
            if f["about"]:
                lines.append("   The site's guidance for this kind of warning: %s" % f["about"])
        lines.append("")
    elif not findings:
        lines += ["The site raises no warnings on this bucket.", ""]
    if others:
        lines.append("Other open warnings on this bucket (not ticked, for context): " + " | ".join(
            "[%s] %s" % (f["title"], f["text"]) for f in others[:8]))
        lines.append("")
    answered = [f for f in findings if f.get("reviewer") and f["key"] not in chosen]
    if answered:
        lines.append("Warnings here that the earlier reviewer answered with the OK button (not ticked, for context): "
                     + " | ".join("[%s] %s" % (f["title"], f["text"]) for f in answered[:8]))
        lines.append("")
    if inferred:
        lines.append("Parents the tree INFERRED for people here (no record states them; \"Not their parent\" "
                     "removes one): " + "; ".join(
                         "%s as %s of %s" % (p.get("parentName") or p.get("parent"), p.get("role") or "parent",
                                             p.get("childName") or p.get("child")) for p in list(inferred)[:12]))
        lines.append("")
    lines.append(pages_line(pages_sent))
    if selection:
        lines += ["", "The reviewer highlighted this on screen: \"%s\"" % selection.strip()[:2000]]
    lines += ["", notes_text(notes)]
    to_check = [i for i, f in enumerate(picked, 1) if f.get("reviewer")]
    if to_check:
        lines += ["", wrong_text(to_check)]
    if not question.strip() and len(picked) == 1:
        question = ("I clicked this warning. Read the scans and tell me what to do about it, and whether the "
                    "groups in this bucket are right.")
    lines += ["", "REVIEWER'S QUESTION: " + (question.strip() or (
        "Check this bucket against the scans. Are the groups right, and what should I do about %s?"
        % ("each warning" if picked else "it")))]
    return "\n".join(lines)


def wrong_text(numbers):
    """Asks for the earlier reviewer's answers to be checked, and for the ones
    the scans show to be wrong in a form the app can keep."""
    which = ("Warning %d" % numbers[0] if len(numbers) == 1
             else "Warnings %s" % ", ".join(str(n) for n in numbers))
    return ("CHECKING THE EARLIER REVIEWER: %s above already %s the earlier reviewer's answer, given with the OK "
            "button. Say in your answer whether the scans bear each such answer out. If a scan you were sent shows "
            "that one is wrong (the page does not print what the tree shows, it cannot be true, or the button's "
            "label records the wrong reading), end your answer, this one or a later one in this conversation, with a "
            "section headed exactly \"%s\", one bullet for each wrong answer, in exactly this form:\n"
            "- warning N | page P | why\n"
            "N is the warning's number in the list above. P is the number of the scan that shows it (two numbers at "
            "most, with a comma between, from the scans you were sent). \"why\" is one to three plain sentences "
            "written for the reviewer who gave the answer: what the page prints, quoted, and why that makes the "
            "answer wrong. The app keeps each bullet with a copy of that scan. Only what a scan shows: leave an "
            "answer out when you are unsure or the page that would show it was not sent, and leave the whole "
            "section out when the answers hold. Put this section before any \"%s\" section."
            % (which, "carries" if len(numbers) == 1 else "carry", WRONG_HEADING, NOTES_HEADING))


def pages_line(pages_sent):
    """What was attached, and how Claude can get more pages without the
    reviewer having to send them."""
    sent = ("PAGE SCANS attached above: %s. " % ", ".join("page %d" % p for p in pages_sent)
            if pages_sent else "No page scans were attached, so there is nothing yet to decide from: the "
            "records alone do not show what the book prints. ")
    return sent + (
        "Page numbers are the site's scan numbers (the p.N on READ PAGE buttons); one scan usually holds two "
        "facing book pages, so an entry that runs over a page break continues on the next scan number. "
        "If a page you have not been sent would settle the question (the parent's family list, the rest of an "
        "entry cut off at the bottom of a scan, a person's own entry), give a short provisional answer and end "
        "with a line of its own reading exactly \"NEED PAGES: \" and the scan numbers, for example "
        "\"NEED PAGES: 35, 36\". The app fetches them and sends them to you straight away; the reviewer does not "
        "have to do anything. Ask only for pages you need, at most %d at a time, and never for a page already "
        "attached." % MAX_PAGES)


def describe_screen(title, screen, pages_sent, selection, question, notes=None):
    lines = []
    if title:
        lines.append("Book: %s" % title)
    if screen:
        lines += ["What is on the reviewer's screen in the Review Console (text only):", screen.strip()[:6000], ""]
    lines.append(pages_line(pages_sent))
    if selection:
        lines += ["", "The reviewer highlighted this on screen: \"%s\"" % selection.strip()[:2000]]
    if notes is not None:
        lines += ["", notes_text(notes)]
    lines += ["", "REVIEWER'S QUESTION: " + (question.strip() or "What should I do here?")]
    return "\n".join(lines)


# ------------------------------------------------------------------ Claude
def page_numbers(values):
    """Whole page numbers from the panel, in order, without repeats, capped."""
    pages = []
    for p in values or []:
        if isinstance(p, int) and not isinstance(p, bool) and p > 0 and p not in pages:
            pages.append(p)
    return pages[:MAX_PAGES]


def runnable(path):
    """Whether this file is a program that can be started. An update of Claude
    Code that did not finish leaves a short text file named claude.exe in the
    program's place. Starting that makes Windows put up an error box, behind
    this window, and wait for someone to close it."""
    try:
        if not (path and os.path.isfile(path)):
            return False
        if os.name != "nt" or not path.lower().endswith(".exe"):
            return True
        with open(path, "rb") as f:
            return f.read(2) == b"MZ"
    except OSError:
        return False


def claude_places():
    """Where the `claude` program is looked for, best first."""
    places = [shutil.which("claude.exe")]
    shim = shutil.which("claude")
    for base in (os.path.dirname(shim) if shim else None,
                 os.path.join(os.environ.get("APPDATA") or "", "npm")):
        if base:
            places.append(os.path.join(base, "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe"))
    places.append(os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe"))
    if os.name != "nt":
        places.append(shim)
    return [p for p in places if p]


def find_claude():
    """The `claude` program, as a command list, or None."""
    override = os.environ.get("BOOKTOTREE_CLAUDE")
    if override:
        try:
            parsed = json.loads(override)
            if isinstance(parsed, list) and parsed:
                return [str(x) for x in parsed]
        except ValueError:
            pass
        return [override] if os.path.isfile(override) else None
    for c in claude_places():
        if runnable(c):
            return [c]
    return None


CLAUDE_BROKEN = ("Claude Code is updating itself, or its last update did not finish, so it cannot start yet. Wait a "
                 "minute and ask again. If this stays, close every terminal that has Claude Code open, run "
                 "`npm install -g @anthropic-ai/claude-code` in a new one, wait for it to end, then ask again.")
UPDATE_WAIT = 150      # seconds a question waits for an update of Claude Code to put the program back
CLAUDE_MISSING = ("Claude Code was not found on this computer. Install it (npm install -g "
                  "@anthropic-ai/claude-code), run `claude` once to sign in, then try again.")


def claude_problem():
    """Why Claude cannot be asked, in words for the panel; "" when it can."""
    if find_claude():
        return ""
    if not os.environ.get("BOOKTOTREE_CLAUDE") and any(os.path.isfile(p) for p in claude_places()):
        return CLAUDE_BROKEN
    return CLAUDE_MISSING


def find_gemini():
    """Google's Antigravity program (`agy`), as a command list, or None."""
    override = os.environ.get("BOOKTOTREE_GEMINI")
    if override:
        try:
            parsed = json.loads(override)
            if isinstance(parsed, list) and parsed:
                return [str(x) for x in parsed]
        except ValueError:
            pass
        return [override] if os.path.isfile(override) else None
    home = os.path.expanduser("~")
    for c in (os.path.join(home, ".gemini", "bin", "agy.exe"), os.path.join(home, ".gemini", "bin", "agy"),
              shutil.which("agy.exe"), shutil.which("agy")):
        if runnable(c):
            return [c]
    return None


def find_assistant(name):
    return find_gemini() if name == "gemini" else find_claude()


def gemini_models():
    """[{"id", "name"}] the signed-in Google account can use, as `agy models` lists them."""
    command = find_gemini()
    if not command:
        return []

    def load():
        flags = 0x08000000 if os.name == "nt" else 0
        try:
            done = subprocess.run(command + ["models"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                                  creationflags=flags)
        except (OSError, subprocess.TimeoutExpired):
            return []
        out = []
        for line in done.stdout.decode("utf-8", "replace").splitlines():
            slug, tab, label = line.partition("\t")
            if tab and re.fullmatch(r"[A-Za-z0-9._-]{1,80}", slug.strip()):
                out.append({"id": slug.strip(), "name": label.strip() or slug.strip()})
        if not out:
            raise SiteError("no models listed")      # not worth remembering: ask again next time
        return out
    try:
        return cached(("gemini-models",), 600, load)
    except SiteError:
        return []


# ------------------------------------------------------------ auto review
# With "auto review" switched on in the settings, the merge review window
# makes the changes itself where it used to only name them: it moves rows
# between groups, stars the right value, takes off a wrong parent or marriage
# and, if allowed, joins a row to a person in another bucket and answers
# warnings. It does this by sending the site the requests the site's own
# buttons send, as the person signed in, and nothing else: SITE_PUTS is the
# whole list. Each change is read back from the site to see that it took, is
# written to changes.jsonl, and can be put back from the panel. Marking a
# bucket reviewed, approving and rejecting stay with the reviewer.
AUTO_REVIEW = True          # the tree and extraction windows switch this off: they only read
ACTIONS_HEADING = "Changes for the app to make"
MAX_ACTIONS = 40
SITE_PUTS = re.compile(r"/api/books/[^/?]+/buckets/(?:groups|join|cell-pick|drop-parent|drop-marriage|"
                       r"inferred-parent|warning-check|warning-not-ok)\?key=[^&]*(?:&lean=1)?")
SIGNED_OUT = "The site says you are signed out. Sign in again in the window."


def site_put(path, body, token, role, timeout=120):
    """One of the changes auto review may make, sent to the site as the
    person signed in in the window. Returns what the site answered."""
    if not SITE_PUTS.fullmatch(path):
        raise SiteError("That is not a change auto review may make.")
    if not token:
        raise SiteError(SIGNED_OUT)
    headers = {"Accept": "application/json", "Content-Type": "application/json", "Authorization": "Bearer " + token}
    if role:
        headers["X-Acting-Role"] = role
    req = urllib.request.Request(SITE + path, data=json.dumps(body).encode("utf-8"), headers=headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise SiteError(SIGNED_OUT)
        said = ""
        try:
            data = json.loads(e.read().decode("utf-8", "replace"))
            if isinstance(data, dict):
                said = data.get("detail") or data.get("message") or ""
                said = said if isinstance(said, str) else json.dumps(said, ensure_ascii=False)
        except (ValueError, OSError):
            pass
        raise SiteError("The site refused it: %s" % said[:400] if said else "The site answered HTTP %s" % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise SiteError("Could not reach the site (%s)" % getattr(e, "reason", e))
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


# The site's page keeps its own copy of a bucket's group numbers and sends
# the whole copy back when one is changed there. After auto review has changed
# a bucket, the copy in a page that has not read the bucket again is out of
# date, and sending it would quietly undo the changes. Such a save is refused
# here (the one thing of the page's that is not passed on) until that page
# has read the bucket again.
_stale = {}       # {(second window?, book, bucket key): "working" | "changed"}
BUCKET_CALL = re.compile(r"/api/books/([^/]+)/buckets/(detail|groups)$")
STALE_SAVE = ("Auto review changed this bucket on the site, and this page still shows it as it was, so the group "
              "change was not saved. Open the bucket again (pick it in the bucket list) and make the change then.")


def mark_stale(book, key, state):
    with _lock:
        for lookup in (False, True):
            if state:
                _stale[(lookup, book, key)] = state
            else:
                _stale.pop((lookup, book, key), None)


def stale_save(method, path, lookup):
    """The words to refuse the page's request with, or None to pass it on."""
    split = urllib.parse.urlsplit(path)
    m = BUCKET_CALL.match(split.path)
    if not m or method not in ("GET", "PUT"):
        return None
    key = urllib.parse.parse_qs(split.query, keep_blank_values=True).get("key", [None])[0]
    item = (bool(lookup), urllib.parse.unquote(m.group(1)), key)
    with _lock:
        if method == "GET" and m.group(2) == "detail":
            if _stale.get(item) == "changed":
                del _stale[item]            # this page is reading the bucket afresh
            return None
        if method == "PUT" and m.group(2) == "groups" and item in _stale:
            return STALE_SAVE
    return None


def _ids(text):
    return [t for t in re.split(r"[\s,;]+", re.sub(r"[`'\"\[\]()*]", "", text or "")) if t and t.lower() != "and"]


def read_action(line):
    """One bullet of the "Changes for the app to make" section, or None."""
    parts = [p.strip().strip("`* ").strip() for p in line.split("|", 2)]
    if len(parts) < 2:
        return None
    verb = re.sub(r"\s+", " ", re.sub(r"[^a-z ]", "", parts[0].lower())).strip()
    first, second = parts[1], parts[2] if len(parts) > 2 else ""
    number = lambda text: int(re.search(r"\d+", text).group()) if re.search(r"\d+", text) else None
    if verb == "group":
        to = re.sub(r"(?i)\bgroup\b|[#.]", "", second).strip().lower()
        if _ids(first) and (to == "new" or to.isdigit()):
            return {"do": "group", "records": _ids(first), "to": "new" if to == "new" else int(to)}
    elif verb == "join":
        if len(_ids(first)) == 1 and len(_ids(second)) == 1:
            return {"do": "join", "record": _ids(first)[0], "other": _ids(second)[0]}
    elif verb == "star":
        column = re.sub(r"[`'\"*\s]", "", second)
        if len(_ids(first)) == 1 and re.fullmatch(r"[A-Za-z0-9_]{1,60}", column):
            return {"do": "star", "record": _ids(first)[0], "column": column}
    elif verb == "remove parent":
        role = re.sub(r"[^a-z]", "", second.lower())
        if len(_ids(first)) == 1 and role in ("father", "mother"):
            return {"do": "parent", "record": _ids(first)[0], "role": role}
    elif verb == "not parent":
        if len(_ids(first)) == 1 and len(_ids(second)) == 1:
            return {"do": "inferred", "child": _ids(first)[0], "parent": _ids(second)[0]}
    elif verb == "remove marriage":
        if len(_ids(first)) == 1 and number(second) is not None:
            return {"do": "marriage", "record": _ids(first)[0], "slot": number(second)}
    elif verb in ("ok", "not ok"):
        if number(first) is not None:
            return {"do": "ok" if verb == "ok" else "notok", "warning": number(first),
                    "note": second.replace("**", "").strip()[:1000]}
    return None


ACTIONS_HEAD = re.compile(r"(?i)^[ \t]*(?:#{1,6}[ \t]*)?[*_]{0,2}%s[*_]{0,2}[ \t]*:?[ \t]*[*_]{0,2}[ \t]*$"
                          % re.escape(ACTIONS_HEADING))
OTHER_HEAD = re.compile(r"(?i)^[ \t]*(?:#{1,6}[ \t]*)?[*_]{0,2}(?:%s|%s)[*_]{0,2}[ \t]*:?[ \t]*[*_]{0,2}[ \t]*$"
                        % (re.escape(WRONG_HEADING), re.escape(NOTES_HEADING)))


def split_actions(answer):
    """(the answer without its "Changes for the app to make" section,
    [the changes], [bullets there that could not be read])."""
    lines = (answer or "").split("\n")
    start = next((i for i, line in enumerate(lines) if ACTIONS_HEAD.match(line)), None)
    if start is None:
        return answer, [], []
    actions, unread, end = [], [], start + 1
    while end < len(lines):
        line = lines[end]
        bare = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip()
        if OTHER_HEAD.match(line) or NEED_PAGES.match(line) or re.match(r"\s*#", line):
            break
        action = read_action(bare) if bare else None
        if action:
            actions.append(action)
        elif "|" in bare:
            unread.append(bare[:200])
        elif bare and not re.fullmatch(r"(?i)[*_(]*(?:none|nothing|no changes)[*_).]*", bare):
            break                            # ordinary text: the section is over
        end += 1
    text = "\n".join(lines[:start] + lines[end:])
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n"), actions, unread


def tidy_groups(plan):
    """Group numbers 1, 2, 3 ... in the order they had, as the site renumbers them."""
    order = sorted({n for n in plan.values()})
    if order == list(range(1, len(order) + 1)):
        return dict(plan)
    rank = {n: i + 1 for i, n in enumerate(order)}
    return {k: rank[n] for k, n in plan.items()}


def _split_into_sets(groups):
    sets = {}
    for rid, n in groups.items():
        sets.setdefault(n, set()).add(rid)
    return {frozenset(s) for s in sets.values()}


def auto_text(detail, picked, inferred, may):
    """What a question says when auto review is on: what the app can change,
    the exact form to ask for it in, and the ids that form needs."""
    stars = [{"id": r.get("id"), "cols": r["cols"]} for r in detail.get("records") or []
             if isinstance(r.get("cols"), dict) and r["cols"]]
    marriages = [{"groupNumber": g.get("groupNumber"), "marriages": g["marriageFacts"],
                  "removed": g.get("droppedMarriages") or []}
                 for g in detail.get("groups") or [] if g.get("marriageFacts")]
    parents_off = [{"groupNumber": g.get("groupNumber"), "removed": g["droppedParents"]}
                   for g in detail.get("groups") or [] if g.get("droppedParents")]
    cuts = [{k: p.get(k) for k in ("child", "childName", "parent", "parentName", "role") if p.get(k)}
            for p in inferred or [] if isinstance(p, dict) and p.get("child") and p.get("parent")]
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    forms = [
        "- group | <row id>, <row id> | <group number>   puts those rows in that existing group, as one person "
        "with the rows already there",
        "- group | <row id>, <row id> | new   splits those rows off, together, as one new person",
        "- star | <row id> | <column>   publishes that row's value for the person the row belongs to. <column> is "
        "a column name from that row's entry in STARS below",
        "- remove parent | <row id> | father   (or mother) takes the published father or mother off the person "
        "that row belongs to, when the book gives that person no such parent",
    ]
    if cuts:
        forms.append("- not parent | <child id> | <parent id>   cuts a parent the tree inferred; both ids come "
                     "from INFERRED PARENTS below")
    if marriages:
        forms.append("- remove marriage | <row id> | <marriage number>   takes a marriage off the person that row "
                     "belongs to; the number is its \"slot\" in MARRIAGES below")
    if may.get("join"):
        forms.append("- join | <row id> | <other id>   the site's \"Elsewhere?\": the row here and a person kept in "
                     "another bucket are one person. <other id> is the id of a person a warning above names who "
                     "is in another bucket. A wrong join is hard to undo: only when the pages show one person")
    if may.get("answer") and picked:
        forms += ["- ok | warning <N> | <reason>   presses that warning's OK button, with its label as given "
                  "above. The reason is one sentence a lead will read; it is needed where the warning above says "
                  "its OK button asks for one, and may be left empty otherwise",
                  "- not ok | warning <N> | <note>   answers \"Not ok, publish anyway\" with that note: one or two "
                  "sentences saying what the book prints and why it cannot be fixed"]
    lines = [
        "AUTO REVIEW IS ON. The app makes changes on the site itself, as the reviewer, as soon as you have "
        "answered; the reviewer is not asked first. So decide as carefully as if you pressed the buttons "
        "yourself. Ask for a change only when a scan you were sent shows it is right. When you are unsure, when "
        "the fix is not one of the kinds below, or when the page that would settle it was not sent (ask for it "
        "with NEED PAGES, and ask for no changes in that answer), ask for no change and tell the reviewer what "
        "to do instead.",
        "",
        "End your answer with a section headed exactly \"%s\", one bullet for each change, each in exactly one "
        "of these forms. A row id is the \"id\" of a row in RECORDS, copied exactly:" % ACTIONS_HEADING,
    ] + forms + [
        "Group changes are made first, then the others in the order you list them. Leave the section out when "
        "there is nothing for the app to change. Put it after the rest of your answer, before any \"%s\" or "
        "\"%s\" section." % (WRONG_HEADING, NOTES_HEADING),
        "",
        "In the answer itself, write \"What I changed\" where you would have written \"What to do\": the same "
        "changes in plain words, each with the page that shows it is right. After it, when something is left, "
        "write \"Left for you\": what the reviewer still has to do themselves. %s Marking the bucket reviewed is "
        "always theirs." % ("" if may.get("answer") else
                            "Answering a warning (its OK button, or \"Not ok, publish anyway\") is theirs too: "
                            "say which to press and why."),
        "",
        "STARS - for each row, the fields that have a star and the column name of each:",
        dump(stars),
    ]
    if marriages:
        lines += ["", "MARRIAGES - what each person (group) publishes, and the slots already removed:",
                  dump(marriages)]
    if parents_off:
        lines += ["", "PARENTS already removed, by group:", dump(parents_off)]
    if cuts:
        lines += ["", "INFERRED PARENTS - with the ids \"not parent\" needs:", dump(cuts)]
    for i, f in enumerate(picked, 1):
        needs = []
        if f.get("okReason"):
            needs.append("its OK button asks for a reason")
        if f.get("pick"):
            needs.append("before its OK button, these fields need a star: %s"
                         % ", ".join(str(c) for c in f["pick"]))
        if needs:
            lines.append("Warning %d: %s." % (i, "; ".join(needs)))
    return "\n".join(lines)


def bucket_now_text(detail):
    """The bucket as it stands, for a follow-up asked after changes were made."""
    groups = [dict({k: g[k] for k in ("groupNumber", "canonicalId", "size", "publishedName") if k in g},
                   **({"picks": g["picks"]} if g.get("picks") else {})) for g in detail.get("groups") or []]
    records = [{k: r[k] for k in ("id", "name", "page", "groupNumber", "inBucket") if k in r}
               for r in detail.get("records") or []]
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return ("THE BUCKET NOW, after the changes made in this conversation (group numbers may have changed; row "
            "ids have not):\nGROUPS: %s\nROWS: %s" % (dump(groups), dump(records)))


class Changer:
    """Makes the changes one answer asks for on one bucket, reads each back
    from the site, and keeps what is needed to put them back."""

    def __init__(self, book, key, token, role, asked=(), known=(), may=None, stopped=lambda: False):
        self.book, self.key, self.token, self.role = book, key, token, role
        self.asked = list(asked)          # the warnings the question numbered
        self.known = {str(p): p for p in known}      # ids of people the bucket's warnings name
        self.may = may or {}
        self.stopped = stopped
        self.items = []                   # [{"text", "state": done | same | failed | skipped, "why"}]
        self.undo = []                    # what takes the changes back, in the order they were made
        self.detail = {}
        self.records, self.groups = {}, {}

    # -- the site
    def read(self):
        self.detail = bucket_detail(self.book, self.key, self.token, self.role)
        self.records = {str(r.get("id")): r for r in self.detail.get("records") or [] if r.get("id") is not None}
        self.groups = {g.get("groupNumber"): g for g in self.detail.get("groups") or []}

    def put(self, what, body, lean=False):
        path = "/api/books/%s/buckets/%s?key=%s%s" % (q(self.book), what, q(self.key), "&lean=1" if lean else "")
        answer = site_put(path, body, self.token, self.role)
        log("auto review: %s on %s / %s" % (what, self.book, self.key))
        return answer

    # -- words for the panel
    def name(self, rid):
        r = self.records.get(str(rid)) or {}
        who = str(r.get("name") or "").strip() or "row %s" % rid
        return "%s (page %s)" % (who, r["page"]) if r.get("page") else who

    def names(self, ids):
        words = [self.name(i) for i in ids]
        return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]

    def note(self, text, state, why=""):
        self.items.append({"text": text, "state": state, "why": why})
        return state == "done"

    def group_of(self, rid):
        r = self.records.get(str(rid))
        g = self.groups.get(r.get("groupNumber")) if r else None
        return r, g

    # -- the changes
    def run(self, actions):
        actions = actions[:MAX_ACTIONS]
        self.read()
        moves = [a for a in actions if a["do"] == "group"]
        if moves:
            self.regroup(moves)
        steps = {"join": self.join, "star": self.star, "parent": self.parent, "inferred": self.inferred,
                 "marriage": self.marriage, "ok": self.answer, "notok": self.answer}
        for a in actions:
            if a["do"] == "group":
                continue
            if self.stopped():
                self.note("The rest was not done", "skipped", "you pressed Stop")
                break
            try:
                steps[a["do"]](a)
            except SiteError as e:
                self.note(self.words(a), "failed", str(e))

    def words(self, a):
        """A change in plain words, for when it could not be made."""
        kind = a["do"]
        if kind == "join":
            return "Join %s to the person in another bucket" % self.name(a["record"])
        if kind == "star":
            return "Star %s for %s" % (a["column"].replace("_", " "), self.name(a["record"]))
        if kind == "parent":
            return "Remove the %s of %s" % (a["role"], self.name(a["record"]))
        if kind == "inferred":
            return "Cut an inferred parent"
        if kind == "marriage":
            return "Remove marriage %s of %s" % (a["slot"], self.name(a["record"]))
        return "Answer warning %s" % a.get("warning")

    def regroup(self, moves):
        before = {rid: r.get("groupNumber") for rid, r in self.records.items()}
        plan, top = dict(before), max([n for n in before.values() if isinstance(n, int)] or [0])
        wanted = []
        for a in moves:
            ids, to = [str(i) for i in a["records"]], a["to"]
            text = ("Split %s off as a new person" if to == "new" else "Moved %s into group " + str(to)) \
                % self.names(ids)
            gone = [i for i in ids if i not in plan]
            if gone:
                self.note(text, "failed", "no row %s in this bucket" % ", ".join(gone))
                continue
            if to != "new" and to not in set(before.values()):
                self.note(text, "failed", "this bucket has no group %s" % to)
                continue
            if to == "new":
                alone = {i for i, n in plan.items() if n == plan[ids[0]]} == set(ids)
                if alone:
                    self.note(text, "same", "they are already a person of their own")
                    continue
                top += 1
                to = top
            elif all(plan[i] == to for i in ids):
                self.note(text, "same", "already in group %s" % to)
                continue
            for i in ids:
                plan[i] = to
            wanted.append((text, ids))
        final = tidy_groups(plan)
        if not wanted or _split_into_sets(final) == _split_into_sets(before):
            for text, _ids_ in wanted:
                self.note(text, "same", "the groups already were this way")
            return
        try:
            self.put("groups", {"assignments": [{"id": self.records[rid]["id"], "group": final[rid]}
                                                for rid in self.records]}, lean=True)
            self.read()
        except SiteError as e:
            for text, _ids_ in wanted:
                self.note(text, "failed", str(e))
            return
        now = {rid: r.get("groupNumber") for rid, r in self.records.items() if rid in final}
        took = _split_into_sets(now) == _split_into_sets(final)
        for text, ids in wanted:
            together = len({now.get(i) for i in ids}) == 1
            if took and together:
                number = now.get(ids[0])
                self.note(re.sub(r"into group \d+$", "into group %s" % number, text)
                          + (" (group %s)" % number if text.startswith("Split") else ""), "done")
            else:
                self.note(text, "failed", "the site did not keep it")
        if took:
            self.undo.append({"do": "groups", "before": before})

    def join(self, a):
        text = self.words(a)
        if not self.may.get("join"):
            return self.note(text, "skipped", "joining across buckets is switched off in the settings")
        rid, other = str(a["record"]), str(a["other"])
        if rid not in self.records:
            return self.note(text, "failed", "no row %s in this bucket" % rid)
        if other in self.records:
            return self.note(text, "failed", "that person is already listed in this bucket: it is a group change")
        if other not in self.known:
            return self.note(text, "failed", "%s is not a person the site's warnings name here" % other)
        here = set(self.records)
        self.put("join", {"recordId": self.records[rid]["id"], "otherRecordId": self.known[other]}, lean=True)
        self.read()
        came = [i for i in self.records if i not in here]
        r, _g = self.group_of(rid)
        joined = bool(came) and all(self.records[i].get("groupNumber") == r.get("groupNumber") for i in came)
        if not joined:
            return self.note(text, "failed", "the site did not keep it")
        self.undo.append({"do": "unjoin", "came": came})
        return self.note("Joined %s to %s, from another bucket (group %s)"
                         % (self.name(rid), self.names(came), r.get("groupNumber")), "done")

    def star(self, a):
        rid, column = str(a["record"]), a["column"]
        r, g = self.group_of(rid)
        if not r or not g:
            return self.note(self.words(a), "failed", "no row %s in this bucket" % rid)
        cols = r.get("cols") if isinstance(r.get("cols"), dict) else {}
        if column not in cols.values() and column in cols:
            column = cols[column]              # the field's name was given for its column
        text = "Starred %s from %s" % (column.replace("_id", "").replace("_", " "), self.name(rid))
        if column not in cols.values():
            return self.note(text, "failed", "that row has no star for %s" % column)
        was = (g.get("picks") or {}).get(column)
        if was is not None and str(was) == rid:
            return self.note(text, "same", "it was starred already")
        self.put("cell-pick", {"groupId": g.get("canonicalId"), "column": column, "sourceId": r["id"]})
        self.read()
        _r, now = self.group_of(rid)
        if str(((now or {}).get("picks") or {}).get(column)) != rid:
            return self.note(text, "failed", "the site did not keep it")
        self.undo.append({"do": "star", "record": rid, "column": column, "was": was})
        return self.note(text, "done")

    def parent(self, a):
        rid, role = str(a["record"]), a["role"]
        r, g = self.group_of(rid)
        text = "Removed the %s of %s" % (role, self.name(rid))
        if not r or not g:
            return self.note(text, "failed", "no row %s in this bucket" % rid)
        if role in (g.get("droppedParents") or []):
            return self.note(text, "same", "it was removed already")
        self.put("drop-parent", {"groupId": g.get("canonicalId"), "role": role, "dropped": True})
        self.read()
        _r, now = self.group_of(rid)
        if role not in ((now or {}).get("droppedParents") or []):
            return self.note(text, "failed", "the site did not keep it")
        self.undo.append({"do": "parent", "record": rid, "role": role})
        return self.note(text, "done")

    def marriage(self, a):
        rid, slot = str(a["record"]), a["slot"]
        r, g = self.group_of(rid)
        if not r or not g:
            return self.note(self.words(a), "failed", "no row %s in this bucket" % rid)
        facts = [f for f in g.get("marriageFacts") or [] if isinstance(f, dict)]
        fact = next((f for f in facts if f.get("slot") == slot), None)
        spouse = str((fact or {}).get("spouseName") or (fact or {}).get("spouseId") or "").strip()
        text = "Removed the marriage of %s%s" % (self.name(rid), " to %s" % spouse if spouse else " (number %s)" % slot)
        if facts and not fact:
            return self.note(text, "failed", "that person has no marriage %s" % slot)
        if slot in (g.get("droppedMarriages") or []):
            return self.note(text, "same", "it was removed already")
        self.put("drop-marriage", {"groupId": g.get("canonicalId"), "slot": slot, "dropped": True})
        self.read()
        _r, now = self.group_of(rid)
        if slot not in ((now or {}).get("droppedMarriages") or []):
            return self.note(text, "failed", "the site did not keep it")
        self.undo.append({"do": "marriage", "record": rid, "slot": slot})
        return self.note(text, "done")

    def inferred(self, a):
        child, parent = str(a["child"]), str(a["parent"])
        pair = self.may.get("cuts", {}).get((child, parent))
        if not pair:
            return self.note("Cut an inferred parent", "failed",
                             "%s is not a parent the tree inferred for %s" % (parent, child))
        text = "Cut %s as %s of %s" % (pair.get("parentName") or parent, pair.get("role") or "parent",
                                      pair.get("childName") or child)
        self.put("inferred-parent", {"child": pair["child"], "parent": pair["parent"], "cut": True, "note": ""})
        self.undo.append({"do": "inferred", "child": pair["child"], "parent": pair["parent"]})
        return self.note(text, "done")

    def answer(self, a):
        ok = a["do"] == "ok"
        finding = self.asked[a["warning"] - 1] if 0 < a["warning"] <= len(self.asked) else None
        label = ((finding or {}).get("okLabel") or "This is correct") if ok else "Not ok, publish anyway"
        text = "Answered \"%s\" to: %s" % (label, ((finding or {}).get("text") or "warning %s" % a["warning"])[:160])
        if not self.may.get("answer"):
            return self.note(text, "skipped", "answering warnings is switched off in the settings")
        if not finding:
            return self.note(text, "failed", "the question had no warning %s" % a["warning"])
        if any(i["state"] == "failed" for i in self.items):
            return self.note(text, "skipped", "a change before it could not be made, so it is left for you")
        if finding.get("marked"):
            return self.note(text, "same", "it was answered already")
        if not ok and finding["key"] in (self.may.get("refused") or {}):
            return self.note(text, "failed", self.may["refused"][finding["key"]])
        note = a.get("note") or ""
        letters = len(re.findall(r"[^\W\d_]", note))
        if (not ok or finding.get("okReason")) and letters < max(1, int(self.may.get("noteMin") or 0)):
            return self.note(text, "failed", "it needs a %s" % ("note" if not ok else "reason"))
        if ok:
            answer = self.put("warning-check", dict({"findingKey": finding["key"], "checked": True},
                                                    **({"note": note} if note else {})))
        else:
            answer = self.put("warning-not-ok", {"findingKey": finding["key"], "notOk": True, "note": note})
        self.undo.append({"do": a["do"], "key": finding["key"]})
        refusal = (answer.get("notOk") or {}).get("refusal") if isinstance(answer.get("notOk"), dict) else ""
        return self.note(text + (" - %s" % note if note else ""), "done", str(refusal or ""))

    # -- putting it back
    def take_back(self, steps):
        """Undo what an earlier run made, newest first."""
        self.read()
        for step in reversed(steps):
            kind = step["do"]
            try:
                if kind in ("ok", "notok"):
                    body = {"findingKey": step["key"], "checked": False} if kind == "ok" else \
                        {"findingKey": step["key"], "notOk": False, "note": ""}
                    self.put("warning-check" if kind == "ok" else "warning-not-ok", body)
                    self.note("Took the answer to a warning back", "done")
                elif kind == "inferred":
                    self.put("inferred-parent", {"child": step["child"], "parent": step["parent"], "cut": False,
                                                 "note": ""})
                    self.note("Put the inferred parent back", "done")
                elif kind in ("star", "parent", "marriage"):
                    r, g = self.group_of(step["record"])
                    if not r or not g:
                        self.note("Put back a change on row %s" % step["record"], "failed", "the row has gone")
                        continue
                    gid = g.get("canonicalId")
                    if kind == "star":
                        was = step.get("was")
                        source = self.records[str(was)]["id"] if str(was) in self.records else None
                        self.put("cell-pick", {"groupId": gid, "column": step["column"], "sourceId": source})
                        self.note("Took the star off %s of %s" % (step["column"].replace("_", " "),
                                                                  self.name(step["record"])), "done")
                    elif kind == "parent":
                        self.put("drop-parent", {"groupId": gid, "role": step["role"], "dropped": False})
                        self.note("Put the %s of %s back" % (step["role"], self.name(step["record"])), "done")
                    else:
                        self.put("drop-marriage", {"groupId": gid, "slot": step["slot"], "dropped": False})
                        self.note("Put the marriage of %s back" % self.name(step["record"]), "done")
                    self.read()
                elif kind in ("groups", "unjoin"):
                    now = {rid: r.get("groupNumber") for rid, r in self.records.items()}
                    plan, top = dict(now), max([n for n in now.values() if isinstance(n, int)] or [0])
                    if kind == "unjoin":       # as the site does: the rows that came in become a person again
                        for rid in step["came"]:
                            if rid in plan:
                                plan[rid] = top + 1
                    else:
                        before = step["before"]
                        offset = max([n for n in before.values() if isinstance(n, int)] or [0])
                        plan = {rid: before[rid] if rid in before else offset + n for rid, n in now.items()}
                    final = tidy_groups(plan)
                    if _split_into_sets(final) != _split_into_sets(now):
                        self.put("groups", {"assignments": [{"id": self.records[rid]["id"], "group": final[rid]}
                                                            for rid in self.records]}, lean=True)
                        self.read()
                    self.note("Put the groups back as they were" if kind == "groups"
                              else "Split the joined rows off again", "done")
            except SiteError as e:
                self.note("Put back: %s" % kind, "failed", str(e))


def changes_text(changes):
    """What auto review did after an answer, in words, to keep with the answer."""
    if not changes or not changes.get("items"):
        return ""
    marks = {"done": "Done", "same": "Already so", "failed": "NOT done", "skipped": "Left"}
    lines = ["%s: %s%s" % (marks.get(i["state"], i["state"]), i["text"], " (%s)" % i["why"] if i.get("why") else "")
             for i in changes["items"]]
    return "\n\n**Changes the app made on the site**\n" + "\n".join("- " + line for line in lines)


def changes_log(entry):
    """Every change auto review made, kept beside the past answers."""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "changes.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict({"at": time.strftime("%Y-%m-%d %H:%M:%S")}, **entry), ensure_ascii=False) + "\n")
    except OSError as e:
        log("could not write changes.jsonl: %s" % e)


def warnings_after(book, token, role, asked):
    """What the site says now about the warnings a question was about."""
    try:
        report = site_get("/api/books/%s/tree-check" % q(book), token, role) or {}
    except SiteError:
        return []
    with _lock:
        _cache.pop(("check", book), None)
    listed = {f.get("key") for check in report.get("checks") or [] for f in check.get("findings") or []}
    checked = report.get("checked") if isinstance(report.get("checked"), dict) else {}
    out = []
    for f in asked:
        state = "gone" if f["key"] not in listed else "answered" if checked.get(f["key"]) else "open"
        out.append({"text": "[%s] %s" % (f.get("title") or "Warning", (f.get("text") or "")[:160]), "state": state})
    return out


class Chat:
    """One conversation with Claude or Gemini: the question about a bucket and
    any follow-ups. One process of the assistant serves the whole conversation."""

    def __init__(self, chat_id):
        self.id = chat_id
        self.turns = []            # {"role", "text", ...}
        self.status = "working"    # working | idle | error
        self.stage = "Starting"
        self.error = None
        self.about = None          # {"book", "key", "name"} or None
        self.model = None
        self.rev = 0
        self.proc = None
        self.first = None          # the first message's content, to restart from
        self.more = []             # scans sent with follow-ups, for the same purpose
        self.book = None           # the book this conversation is about, if any
        self.stopped = False
        self.preface = ""
        self.limit_note = None
        self.stderr_tail = []
        self.sent_pages = []       # every page scan sent in this conversation
        self.finding_keys = []     # the warnings the first question was about
        self.asked = []            # those warnings in full, in the order the question numbered them
        self.auto_rounds = 0       # times Claude fetched pages on its own
        self.engine = "claude"     # which assistant answers: claude | gemini
        self.name = "Claude"
        self.workdir = None        # Gemini: the folder its page scans are put in
        self.tools_used = []       # Gemini: tools it used besides reading the scans
        self.turn_started = 0.0
        self.auto = None           # auto review: what the app may change for this conversation, or None
        self.opened = None         # the bucket the question was asked about, and as whom
        self.made = {}             # auto review: {number of the answer: what takes its changes back}
        self.changed = False       # auto review has changed the bucket since the question described it

    # -- state the panel reads
    def snapshot(self):
        with _lock:
            return {"id": self.id, "turns": [dict(t) for t in self.turns], "status": self.status,
                    "stage": self.stage, "error": self.error, "about": self.about, "model": self.model,
                    "rev": self.rev, "assistant": self.engine, "assistantName": self.name,
                    "auto": bool(self.auto)}

    def _touch(self, **changes):
        with _lock:
            for k, v in changes.items():
                setattr(self, k, v)
            self.rev += 1

    def _fail(self, message):
        log("claude: %s" % message)
        self._touch(status="error", error=message, stage="")

    # -- the process
    def _spawn(self, settings):
        if self.engine == "gemini":
            return self._spawn_gemini(settings)
        command = find_claude()
        if not command and claude_problem() == CLAUDE_BROKEN:
            # Claude Code updates itself every so often, and for the time that takes (half a
            # minute, longer on a slow line) only a placeholder is there. Wait for the program.
            self._touch(stage="Claude Code is updating itself. Waiting for it")
            until = time.time() + UPDATE_WAIT
            while not command and time.time() < until and not self.stopped:
                time.sleep(2)
                command = find_claude()
        if not command:
            raise SiteError(claude_problem() or CLAUDE_MISSING)
        instructions = read_instructions()
        args = command + ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                          "--include-partial-messages", "--tools", "", "--strict-mcp-config", "--safe-mode",
                          "--no-session-persistence", "--model", settings["model"]]
        if settings.get("effort"):
            args += ["--effort", settings["effort"]]
        if len(instructions) <= 20000:
            args += ["--system-prompt", instructions]
        else:   # too long for a command line: send it with the question instead
            args += ["--system-prompt", "Follow the reviewer's instructions given in the first message."]
            self.preface = "INSTRUCTIONS:\n%s\n\n" % instructions
        os.makedirs(os.path.join(LOCAL_DIR, "claude"), exist_ok=True)
        flags = 0x08000000 if os.name == "nt" else 0     # no console window
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=os.path.join(LOCAL_DIR, "claude"), creationflags=flags)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._read_errors, args=(self.proc,), daemon=True).start()

    def _spawn_gemini(self, settings):
        command = find_gemini()
        if not command:
            raise SiteError("Google's Antigravity program (agy) was not found on this computer. Install Antigravity, "
                            "run `agy` once in a terminal to sign in with your Google account, then try again.")
        self.preface = GEMINI_RULES + "INSTRUCTIONS:\n%s\n\n" % read_instructions()
        self.workdir = os.path.join(LOCAL_DIR, "gemini", re.sub(r"[^A-Za-z0-9_-]", "", self.id) or "chat")
        os.makedirs(self.workdir, exist_ok=True)
        args = command + ["--input-format", "stream-json", "--output-format", "stream-json",
                          "--disable-slash-commands", "--settings", json.dumps(GEMINI_SETTINGS)]
        if settings.get("gemini_model"):
            args += ["--model", settings["gemini_model"]]
            self.model = settings["gemini_model"]
        flags = 0x08000000 if os.name == "nt" else 0     # no console window
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=self.workdir, creationflags=flags)
        threading.Thread(target=self._read_gemini, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._read_errors, args=(self.proc,), daemon=True).start()

    def _send_gemini(self, content):
        """Antigravity takes text only, so each scan becomes an image file in
        the conversation's folder and the message says which files to open."""
        texts, files = [], []
        for block in content:
            if block.get("type") != "image":
                texts.append(block.get("text") or "")
                continue
            label = texts.pop().rstrip(": ") if texts and texts[-1].startswith("Scan of page") else "Scan %d" % (len(files) + 1)
            kind = (block.get("source") or {}).get("media_type") or "image/jpeg"
            name = re.sub(r"[^a-z0-9]+", "-", label.lower().replace("scan of ", "")).strip("-") + (
                {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(kind, ".jpg"))
            with open(os.path.join(self.workdir, name), "wb") as f:
                f.write(base64.b64decode(block["source"]["data"]))
            files.append("- %s  (%s)" % (name, label))
        head = ("PAGE SCANS - the scans this message calls \"attached\" are these image files in the current "
                "folder. Open each one and read it before answering:\n%s\n\n" % "\n".join(files)) if files else ""
        self.turn_started = time.time()
        line = {"event": "user", "message": {"content": head + "\n\n".join(t for t in texts if t)}}
        self.proc.stdin.write((json.dumps(line) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _read_gemini(self, proc):
        for raw in proc.stdout:
            try:
                event = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            kind = event.get("event")
            if kind == "init":
                self._touch(model=(event.get("init") or {}).get("model") or self.model or "gemini",
                            stage="Gemini is reading")
            elif kind == "step_update":
                step = event.get("step_update") or {}
                if step.get("step_type") == "tool":
                    tool = str(step.get("tool_name") or "tool")
                    with _lock:
                        if self.turns and self.turns[-1]["role"] == "assistant" and not self.turns[-1].get("done"):
                            self.turns.pop()         # what it said before reaching for a tool is not the answer
                        if tool not in GEMINI_READ_TOOLS and tool not in self.tools_used:
                            self.tools_used.append(tool)
                        self.stage = "Gemini is reading the page scans" if tool in GEMINI_READ_TOOLS else "Gemini is working"
                        self.rev += 1
                elif step.get("step_type") == "agent_response" and step.get("text_delta"):
                    self._append(step["text_delta"])
            elif kind == "result":
                result = event.get("result") or {}
                response = result.get("response") if isinstance(result.get("response"), str) else ""
                seconds = max(0.0, time.time() - self.turn_started) if self.turn_started else 0.0
                if result.get("status") != "SUCCESS" or not response.strip():
                    problem = result.get("error")
                    if isinstance(problem, dict):
                        problem = problem.get("message") or json.dumps(problem)
                    tail = " ".join(self.stderr_tail)[-300:]
                    self._finish_turn({"is_error": True, "result": str(
                        problem or ("Gemini gave no answer. %s" % tail if tail else "Gemini gave no answer."))})
                    continue
                with _lock:
                    if self.turns and self.turns[-1]["role"] == "assistant" and not self.turns[-1].get("done"):
                        self.turns[-1]["text"] = response       # the whole answer, as the program reports it
                    else:
                        self.turns.append({"role": "assistant", "text": response})
                    if self.tools_used:
                        self.turns[-1]["tools"] = list(self.tools_used)
                        self.tools_used = []
                self._finish_turn({"is_error": False, "result": response, "duration_ms": seconds * 1000})
        proc.wait()
        with _lock:
            if self.proc is proc and self.status == "working" and not self.stopped:
                tail = " ".join(self.stderr_tail)[-400:]
                self._fail("Gemini stopped unexpectedly. %s" % tail if tail else
                           "Gemini stopped unexpectedly. Open a terminal and run `agy` to check it is signed in.")

    def _send(self, content):
        if self.engine == "gemini":
            return self._send_gemini(content)
        message = {"type": "user", "message": {"role": "user", "content": content}}
        self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _read_errors(self, proc):
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                self.stderr_tail = (self.stderr_tail + [line])[-6:]

    def _read(self, proc):
        got_text = False
        for raw in proc.stdout:
            try:
                event = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                self._touch(model=event.get("model"), stage="Claude is reading")
            elif kind == "stream_event":
                inner = event.get("event") or {}
                if inner.get("type") == "message_start":
                    got_text = False
                delta = inner.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    got_text = True
                    self._append(delta["text"])
                elif delta.get("type") == "thinking_delta":
                    self._touch(stage="Claude is thinking")
            elif kind == "assistant" and not got_text:
                blocks = (event.get("message") or {}).get("content") or []
                text = "".join(b.get("text") or "" for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                if text:
                    self._append(text)
            elif kind == "rate_limit_event":
                info = event.get("rate_limit_info") or {}
                if info.get("status") not in (None, "allowed", "allowed_warning"):
                    when = info.get("resetsAt")
                    until = time.strftime(" It resets at %H:%M.", time.localtime(when)) if isinstance(when, (int, float)) else ""
                    self.limit_note = "You have reached your Claude usage limit." + until
            elif kind == "result":
                self._finish_turn(event)
        proc.wait()
        with _lock:
            if self.proc is proc and self.status == "working" and not self.stopped:
                tail = " ".join(self.stderr_tail)[-400:]
                note = self.limit_note
                self._fail(note or ("Claude stopped unexpectedly. %s" % tail if tail else
                                    "Claude stopped unexpectedly. Open a terminal and run `claude` to check it is "
                                    "signed in."))

    def _append(self, text):
        with _lock:
            if not self.turns or self.turns[-1]["role"] != "assistant" or self.turns[-1].get("done"):
                self.turns.append({"role": "assistant", "text": ""})
            self.turns[-1]["text"] += text
            self.stage = "%s is answering" % self.name
            self.rev += 1

    def _finish_turn(self, event):
        with _lock:
            answer = self.turns[-1] if self.turns and self.turns[-1]["role"] == "assistant" else None
            if event.get("is_error"):
                note = self.limit_note
                self._fail(note or str(event.get("result") or "%s could not answer." % self.name))
                return
            if answer is None and event.get("result"):
                self._append(str(event["result"]))
                answer = self.turns[-1]
            wanted, actions, unread = [], [], []
            if answer is not None:
                answer["done"] = True
                answer["seconds"] = round((event.get("duration_ms") or 0) / 1000.0, 1)
                answer["text"], actions, unread = split_actions(answer["text"])
                answer["text"], asked_for = take_need_pages(answer["text"])
                answer["text"], flagged = split_wrong(answer["text"])
                kept = save_wrong(self, flagged)
                if kept:
                    answer["wrong"] = kept
                if self.book:
                    answer["text"], notes = split_notes(answer["text"])
                    kept = add_notes(self.book, notes)
                    if kept:
                        answer["notes"] = kept
                wanted = [p for p in asked_for if p not in self.sent_pages]
                room = MAX_SENT_PAGES - len(self.sent_pages)
                wanted = wanted[:max(0, min(MAX_PAGES, room))]
                if wanted and not self.stopped and self.book and self.auto_rounds < AUTO_PAGE_ROUNDS \
                        and read_settings().get("auto_pages"):
                    answer["fetching"] = wanted
                    self.auto_rounds += 1
                elif wanted:
                    answer["wants"] = wanted          # shown so the reviewer can send them by hand
                    wanted = []
                else:
                    wanted = []
            # Auto review: make the changes the answer asks for. Not while more
            # pages are on their way: the answer after them is the one to act on.
            acting = bool(self.auto and self.opened and (actions or unread) and not self.stopped
                          and answer is not None and not answer.get("fetching") and not answer.get("wants"))
            if acting:
                answer["changes"] = {"state": "working", "items": []}
                self._touch(status="working", stage="Making the changes on the site")
            else:
                self._touch(status="idle", stage="")
        if acting:
            self._make_changes(answer, actions, unread)
        if answer is not None:
            save_answer(self, answer)
        if wanted:
            self.say("Here %s you asked for. Give your full answer now, verdict first."
                     % ("is the page" if len(wanted) == 1 else "are the pages"), wanted, auto=True)

    def _changer(self):
        opened = self.opened
        with _lock:
            token = SEEN.token if SEEN.token and SEEN.role == opened["role"] else opened["token"]
        return Changer(opened["book"], opened["key"], token, opened["role"], self.asked,
                       (self.auto or {}).get("known") or (), self.auto or {}, lambda: self.stopped)

    def _make_changes(self, answer, actions, unread):
        """Auto review: make the changes this answer asked for, on the site."""
        book, key = self.opened["book"], self.opened["key"]
        changer, error = self._changer(), ""
        mark_stale(book, key, "working")
        try:
            changer.run(actions)
        except SiteError as e:
            error = str(e)
        except Exception as e:       # a bug here must still end the wait, and say so
            log("auto review failed: %r" % (e,))
            error = "Something went wrong while making the changes (%s). Check the bucket on the site." \
                % type(e).__name__
        made = any(i["state"] == "done" for i in changer.items)
        mark_stale(book, key, "changed" if made else None)
        items = changer.items + [{"text": line, "state": "failed", "why": "this line could not be read"}
                                 for line in unread]
        after = warnings_after(book, changer.token, changer.role, self.asked) if made else []
        with _lock:
            number = self.turns.index(answer)
            if changer.undo:
                self.made[number] = changer.undo
            answer["changes"] = {"state": "done", "items": items, "error": error, "made": made,
                                 "canUndo": bool(changer.undo), "warnings": after,
                                 "key": key, "name": (self.about or {}).get("name") or key}
            self.changed = self.changed or made
            self.status, self.stage = "idle", ""
            self.rev += 1
        changes_log({"book": book, "key": key, "name": (self.about or {}).get("name") or "", "asked": actions,
                     "result": items, "error": error, "undo": changer.undo})

    def take_back(self, number):
        """Runs in its own thread: put back the changes made after one answer."""
        with _lock:
            steps = self.made.get(number)
            answer = self.turns[number] if 0 <= number < len(self.turns) else None
            if not steps or not answer or self.status == "working":
                return
            self.status, self.stage, self.stopped = "working", "Putting the changes back", False
            self.rev += 1
        book, key = self.opened["book"], self.opened["key"]
        changer, error = self._changer(), ""
        mark_stale(book, key, "working")
        try:
            changer.take_back(steps)
        except SiteError as e:
            error = str(e)
        except Exception as e:
            log("putting changes back failed: %r" % (e,))
            error = "Something went wrong while putting the changes back (%s). Check the bucket on the site." \
                % type(e).__name__
        mark_stale(book, key, "changed")
        with _lock:
            self.made.pop(number, None)
            answer["changes"].update(canUndo=False, undone={"items": changer.items, "error": error})
            self.changed = True
            self.status, self.stage = "idle", ""
            self.rev += 1
        changes_log({"book": book, "key": key, "name": (self.about or {}).get("name") or "", "putBack": steps,
                     "result": changer.items, "error": error})

    def _scans(self, book, pages, token, role, settings):
        """The content blocks for these pages' scans."""
        if not pages:
            return []
        if not (token and book):
            raise SiteError("Sign in and open a book in the window first, so the scans can be fetched.")
        self._touch(stage="Fetching %s" % ("the scan of page %d" % pages[0] if len(pages) == 1
                                           else "%d page scans" % len(pages)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            scans = list(pool.map(lambda p: fetch_scan(book, p, token, role), pages))
        content = []
        for page, scan in zip(pages, scans):
            for label, kind, data in prepare_scan(scan, settings["split_spreads"]):
                content.append({"type": "text", "text": "Scan of page %d%s:" % (page, ", " + label if label else "")})
                content.append({"type": "image", "source": {"type": "base64", "media_type": kind,
                                                            "data": base64.b64encode(data).decode("ascii")}})
        return content

    # -- what the panel asks for
    def ask(self, request, opened):
        """Runs in its own thread: gather the bucket, fetch the scans, ask."""
        try:
            settings = read_settings()
            self.engine = settings["assistant"] if settings.get("assistant") in ASSISTANTS else "claude"
            self.name = ASSISTANTS[self.engine]
            self._spawn(settings)          # starts up while the scans are fetched
            self.opened = opened
            if AUTO_REVIEW and opened and settings.get("auto_review"):
                self.auto = {"join": bool(settings.get("auto_join")), "answer": bool(settings.get("auto_answer"))}
            token = (opened or {}).get("token") or SEEN.token
            role = (opened or {}).get("role") if opened else SEEN.role
            question = str(request.get("question") or "")
            selection = str(request.get("selection") or "")
            pages = page_numbers(request.get("pages"))
            book = (opened or {}).get("book") or SEEN.book_id
            if pages and not (token and book):
                raise SiteError("Sign in and open a book in the window first, so the scans can be fetched.")
            self.book = book or None
            summary = detail = None
            findings, inferred = [], []
            chosen = {k for k in request.get("findings") or [] if isinstance(k, str)}
            if opened:
                self._touch(stage=WORDS["reading"])
                detail = bucket_detail(book, opened["key"], token, role)
                report = tree_check(book, token, role, fresh=True)
                findings = bucket_findings(detail, report,
                                           reviewer_answers(report, book_record(book, token, role), role),
                                           also=chosen)
                inferred = inferred_parents(detail, report)
                summary = {"bookTitle": book_title(book, token, role), "key": opened["key"],
                           "name": detail.get("name") or opened["key"],
                           "count": detail.get("count") or len(detail.get("records") or [])}
                self._touch(about={"book": book, "key": opened["key"], "name": summary["name"],
                                   "bookTitle": summary["bookTitle"]})
            content = self._scans(book, pages, token, role, settings)
            self.sent_pages = list(pages)
            self.finding_keys = [f["key"] for f in findings if f["key"] in chosen]
            self.asked = [f for f in findings if f["key"] in chosen]
            if opened:
                text = describe_bucket(summary, detail, findings, chosen, pages, selection, question,
                                       inferred, notes_for(book, detail))
                if self.auto:
                    self.auto["cuts"] = {(str(p.get("child")), str(p.get("parent"))): p for p in inferred
                                         if isinstance(p, dict) and p.get("child") and p.get("parent")}
                    rules = report.get("notOk") if isinstance(report.get("notOk"), dict) else {}
                    self.auto["noteMin"] = rules.get("noteMin") or 0
                    # warnings the site will not take "Not ok, publish anyway" for, and why
                    self.auto["refused"] = {k: str((rules.get("reasons") or {}).get(v) or v)
                                            for k, v in (rules.get("refused") or {}).items()}
                    self.auto["known"] = [p["id"] for f in findings for p in f["people"]]
                    text += "\n\n" + auto_text(detail, self.asked, inferred, self.auto)
            else:
                title = book_title(book, token, role) if (book and token) else ""
                text = describe_screen(title, str(request.get("screen") or ""), pages, selection, question,
                                       notes_for(book) if book else None)
            content.append({"type": "text", "text": self.preface + text})
            shown = question.strip() or (("What should I do about this warning?" if len(self.finding_keys) == 1
                                          else WORDS["check"]) if opened else "What should I do here?")
            with _lock:
                self.turns.append({"role": "user", "text": shown, "pages": pages,
                                   "findings": [f["text"] for f in findings if f["key"] in chosen]})
                self.first = content
                self.stage = "Waiting for %s" % self.name
                self.rev += 1
            if self.stopped:
                return
            self._send(content)
        except SiteError as e:
            self._kill()
            if not self.stopped:     # stopped while waiting: leave it stopped
                self._fail(str(e))
        except (OSError, ValueError) as e:
            self._gave_up(e)
        except Exception as e:       # anything unforeseen must still end the wait
            log("asking failed: %r" % (e,))
            self._kill()
            self._fail("Something went wrong preparing the question (%s)." % type(e).__name__)

    def _gave_up(self, error):
        """Claude could not be started or written to. If it said why before
        it went, that (shown by the reader) is the message to keep."""
        proc = self.proc
        if proc:
            try:
                proc.wait(timeout=3)
            except (subprocess.TimeoutExpired, OSError):
                pass
            time.sleep(0.3)        # let the reader finish with what it said
        self._kill()
        with _lock:
            if self.status == "working" and not self.stopped:
                tail = " ".join(self.stderr_tail)[-400:]
                self._fail(self.limit_note or ("%s stopped unexpectedly. %s" % (self.name, tail) if tail
                                               else "Could not ask %s: %s" % (self.name, error)))

    def say(self, text, pages=(), auto=False):
        """A follow-up in the same conversation, with more page scans if asked.
        `auto` marks pages Claude asked for itself, fetched without the reviewer."""
        text = (text or "").strip()
        pages = page_numbers(pages)
        if not text and not pages:
            return
        text = text or "Here %s. Does this change your answer?" % (
            "is page %d" % pages[0] if len(pages) == 1 else "are pages %s" % ", ".join(str(p) for p in pages))
        with _lock:
            if self.status == "working":
                return
            earlier = [t for t in self.turns]
            turn = {"role": "user", "text": text}
            if pages:
                turn["pages"] = pages
            if auto:
                turn["auto"] = True
            self.turns.append(turn)
            self.status, self.error, self.stage, self.stopped = "working", None, "Waiting for %s" % self.name, False
            self.rev += 1
        if pages:      # fetching scans takes a moment: do not hold the panel up
            threading.Thread(target=self._follow_up, args=(text, pages, earlier), daemon=True).start()
        else:
            self._follow_up(text, pages, earlier)

    def _follow_up(self, text, pages, earlier):
        try:
            scans = []
            if pages:
                opened = SEEN.open_bucket()
                token = (opened or {}).get("token") or SEEN.token
                role = (opened or {}).get("role") if opened else SEEN.role
                try:
                    scans = self._scans(self.book, pages, token, role, read_settings())
                except SiteError as e:
                    return self._pages_failed(pages, str(e))
                with _lock:
                    self.sent_pages += [p for p in pages if p not in self.sent_pages]
                self._touch(stage="Waiting for %s" % self.name)
                if self.stopped:
                    return
            if self.auto and self.changed and self.opened:
                try:
                    now = bucket_detail(self.opened["book"], self.opened["key"],
                                        (SEEN.open_bucket() or {}).get("token") or SEEN.token or self.opened["token"],
                                        self.opened["role"])
                    text = bucket_now_text(now) + "\n\n" + ("REVIEWER'S FOLLOW-UP: " + text if not pages else text)
                except SiteError:
                    pass
            said = "REVIEWER'S FOLLOW-UP%s: %s" % (
                " (the scan%s of page%s %s attached above)" % (
                    "" if len(pages) == 1 else "s", "" if len(pages) == 1 else "s",
                    ", ".join(str(p) for p in pages)) if pages else "", text)
            if self.proc and self.proc.poll() is None:
                self._send(scans + [{"type": "text", "text": said if pages else text}])
                self.more += scans
                return
            # The process has gone (stopped, or the answer failed): start a new
            # one and give it the conversation so far.
            self._spawn(read_settings())
            recap = "\n\n".join("%s: %s" % ("REVIEWER" if t["role"] == "user" else "YOU ANSWERED", t["text"])
                                for t in earlier[1:] if t.get("text"))
            content = list(self.first or []) + list(self.more) + scans
            content.append({"type": "text", "text": ("The conversation so far:\n%s\n\n" % recap if recap else "")
                            + (said if pages else "REVIEWER'S FOLLOW-UP: " + text)})
            self._send(content)
            self.more += scans
        except SiteError as e:
            self._kill()
            self._fail(str(e))
        except OSError as e:
            self._gave_up(e)
        except Exception as e:       # anything unforeseen must still end the wait
            log("follow-up failed: %r" % (e,))
            self._kill()
            self._fail("Something went wrong preparing the follow-up (%s)." % type(e).__name__)

    def _pages_failed(self, pages, why):
        """Extra pages could not be fetched (a page number the book does not
        have, the sign-in ended). Claude is still there and its answer so far
        stands, so say what happened instead of ending the conversation."""
        log("extra pages not fetched: %s" % why)
        with _lock:
            if self.turns and self.turns[-1]["role"] == "user":
                self.turns.pop()             # the follow-up that never went
            answer = next((t for t in reversed(self.turns) if t["role"] == "assistant"), None)
            if answer is None:
                return self._fail(why)
            was_auto = bool(answer.pop("fetching", None))
            answer["problem"] = why
            if was_auto:
                answer["wants"] = list(pages)
            self.status, self.stage = "idle", ""
            self.rev += 1
        if was_auto:
            save_answer(self, answer)        # it was held back for the fuller answer that is not coming

    def _kill(self):
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        if proc and proc.stdin:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def stop(self):
        with _lock:
            self.stopped = True
            was_working = self.status == "working"
            if was_working:
                if self.turns and self.turns[-1]["role"] == "assistant":
                    self.turns[-1]["done"] = True
                    self.turns[-1]["stopped"] = True
                self.status, self.stage = "idle", ""
                self.rev += 1
        self._kill()

    def close(self, wait=False):
        self.stopped = True
        self._kill()
        if self.workdir:           # the copies of the scans made for Gemini
            folder = self.workdir
            tidy = threading.Thread(target=lambda: (time.sleep(1.5), shutil.rmtree(folder, ignore_errors=True)),
                                    daemon=True)
            tidy.start()
            if wait:               # the app is closing: stay until the copies are gone
                tidy.join(5)


CHAT = None


def start_chat(request):
    global CHAT
    asked = request.get("bucket") if isinstance(request.get("bucket"), dict) else None
    with _lock:
        opened = SEEN.open_bucket() if asked else None
        if asked and (not opened or (opened["book"], opened["key"]) != (asked.get("book"), asked.get("key"))):
            # the window has moved on since the panel last looked
            raise SiteError(WORDS["moved"])
        if CHAT:
            CHAT.close()
        CHAT = Chat(secrets.token_hex(6))
        chat = CHAT
    threading.Thread(target=chat.ask, args=(request, opened), daemon=True).start()
    return chat


# -------------------------------------------------------------- book notes
# In a long chat, Claude remembers who is who in a book from one bucket to the
# next. Here every bucket is a new conversation, so what is worth remembering is
# kept in a small text file per book and sent along with the next question.
def notes_path(book):
    return os.path.join(NOTES_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", book)[:120] + ".txt")


def read_notes(book):
    if not book:
        return []
    try:
        with open(notes_path(book), encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]
    except OSError:
        return []


def save_notes(book, lines):
    """Replace a book's notes (the reviewer edits them in Settings)."""
    kept, seen = [], set()
    for line in lines:
        line = re.sub(r"\s+", " ", str(line)).strip().lstrip("-*\u2022 ").strip()[:400]
        if line and line.lower() not in seen:
            seen.add(line.lower())
            kept.append(line)
    kept = kept[-NOTES_KEPT:]
    with _lock:
        if kept:
            _write_text(notes_path(book), "\n".join(kept) + "\n")
        else:
            try:
                os.remove(notes_path(book))
            except OSError:
                pass
    return kept


def add_notes(book, lines):
    """Keep these notes for the book; returns the ones that are new."""
    if not (book and lines):
        return []
    with _lock:
        before = {n.lower() for n in read_notes(book)}
        after = save_notes(book, read_notes(book) + list(lines))
    return [n for n in after if n.lower() not in before]


def split_notes(answer):
    """(the answer without its notes section, [the notes])."""
    found = re.search(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?[*_]{0,2}%s[*_]{0,2}[ \t]*:?[ \t]*[*_]{0,2}[ \t]*$"
                      % re.escape(NOTES_HEADING), answer or "")
    if not found:
        return answer, []
    notes = []
    for line in answer[found.end():].splitlines():
        line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", line).replace("**", "").strip()
        if line:
            notes.append(line)
    return answer[:found.start()].rstrip(), notes[:NOTES_PER_ANSWER]


WRONG_HEAD = re.compile(r"(?i)^[ \t]*(?:#{1,6}[ \t]*)?[*_]{0,2}%s[*_]{0,2}[ \t]*:?[ \t]*[*_]{0,2}[ \t]*$"
                        % re.escape(WRONG_HEADING))
WRONG_LINE = re.compile(r"(?i)^\s*(?:[-*\u2022]|\d+[.)])?\s*[*_]{0,2}warning\s*#?\s*(\d+)[*_]{0,2}\s*\|\s*[*_]{0,2}"
                        r"(?:scans?|pages?|p\.)?\s*([0-9][0-9,;&\s]*?(?:and\s+\d+)?)[*_]{0,2}\s*\|\s*(.+?)\s*$")


def split_wrong(answer):
    """(the answer without its "Wrong reviewer answers" section,
    [(warning number, [page numbers], why)])."""
    lines = (answer or "").split("\n")
    start = next((i for i, line in enumerate(lines) if WRONG_HEAD.match(line)), None)
    if start is None:
        return answer, []
    found, end = [], start + 1
    while end < len(lines):
        line = lines[end]
        hit = WRONG_LINE.match(line)
        if hit:
            pages = []
            for n in re.findall(r"\d+", hit.group(2)):
                if 0 < int(n) < 100000 and int(n) not in pages:
                    pages.append(int(n))
            found.append([int(hit.group(1)), pages, hit.group(3).replace("**", "").strip()])
        elif line.strip() and found and not re.match(r"\s*(?:#|[-*\u2022]\s|\d+[.)]\s|\*\*|NEED\b)", line):
            found[-1][2] += " " + line.strip()      # a reason that ran on to the next line
        elif line.strip():
            break
        end += 1
    text = "\n".join(lines[:start] + lines[end:])
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n"), [(n, pages, why[:1500]) for n, pages, why in found if why]


def take_need_pages(answer):
    """(the answer without its "NEED PAGES:" line, [the page numbers asked for])."""
    pages = []
    def keep(match):
        for n in re.findall(r"\d+", match.group(1)):
            n = int(n)
            if 0 < n < 100000 and n not in pages:
                pages.append(n)
        return ""
    text = NEED_PAGES.sub(keep, answer or "")
    return re.sub(r"\n{3,}", "\n\n", text).rstrip(), pages


def _words(text):
    return {w for w in re.findall(r"[a-z]{3,}", str(text).lower())}


def notes_for(book, detail=None):
    """The book's notes to send with a question: all of them while they are
    few, otherwise the ones that share names with this bucket, then the newest."""
    notes = read_notes(book)
    if sum(len(n) + 3 for n in notes) <= NOTES_SENT:
        return notes
    names = set()
    for r in (detail or {}).get("records") or []:
        for k in ("name", "fatherName", "motherName", "spouseName"):
            names |= _words(r.get(k) or "")
    ranked = sorted(range(len(notes)), key=lambda i: (-len(names & _words(notes[i])), -i))
    chosen, used = [], 0
    for i in ranked:
        if used + len(notes[i]) + 3 > NOTES_SENT:
            continue
        chosen.append(i)
        used += len(notes[i]) + 3
    return [notes[i] for i in sorted(chosen)]


def notes_text(notes):
    lines = []
    if notes:
        lines += ["NOTES FROM EARLIER BUCKETS OF THIS BOOK - your own, written from scans you read then. Later lines "
                  "are newer. The scans attached now outrank them; if one is wrong, say so:"]
        lines += ["- " + n for n in notes]
        lines.append("")
    lines.append("When these scans establish something that will help with OTHER buckets of this book, end your answer "
                 "(this one or a later one in this conversation) with a section headed exactly \"%s\": at most %d "
                 "bullets of one or two lines, each either who a person is (full name, birth date, parents, spouse, "
                 "entry number) or a way this book keeps being misread. Each bullet is read on its own later, so "
                 "name the person in full every time. Only what you read on the scans, and nothing already in the "
                 "notes above. Leave the section out when there is nothing new."
                 % (NOTES_HEADING, NOTES_PER_ANSWER))
    return "\n".join(lines)


# ------------------------------------- the earlier reviewer's wrong answers
# A lead checks what the first reviewer answered. When the assistant reads a
# page and finds that a warning answered "This is correct" is not correct, the
# reason is kept with a copy of that page's scan, one folder per book, and a
# page (report.html) that shows them together.
def wrong_dir():
    return os.path.join(DATA_DIR, "wrong_answers")


def wrong_folder(book):
    return os.path.join(wrong_dir(), "%s-%s" % (re.sub(r"[^A-Za-z0-9_.-]", "_", book)[:60],
                                                hashlib.sha256(book.encode("utf-8")).hexdigest()[:10]))


def read_wrong(book):
    if not book:
        return []
    return [c for c in _read_json(os.path.join(wrong_folder(book), "cases.json"), []) if isinstance(c, dict)]


def _write_wrong(book, cases):
    """Save the book's cases, drop page copies no case uses, and rewrite the report."""
    folder = wrong_folder(book)
    used = {name for c in cases for name in c.get("images") or []}
    try:
        for name in os.listdir(folder):
            if name.startswith("page-") and name not in used:
                _remove(os.path.join(folder, name))
    except OSError:
        pass
    if not cases:
        for name in ("cases.json", "report.html"):
            _remove(os.path.join(folder, name))
        try:
            os.rmdir(folder)
        except OSError:
            pass
        return
    _write_text(os.path.join(folder, "cases.json"), json.dumps(cases, ensure_ascii=False, indent=1))
    _write_text(os.path.join(folder, "report.html"), wrong_report(cases))


def save_wrong(chat, flagged):
    """Keep what the assistant found wrong among the earlier reviewer's
    answers. Only a warning that reviewer answered with the OK button counts,
    and only a page that was sent in this conversation is copied."""
    if not (flagged and chat.book and chat.about and chat.asked):
        return []
    book, folder, kept = chat.book, wrong_folder(chat.book), []
    with _lock:
        cases = read_wrong(book)
        for number, pages, why in flagged:
            if not 1 <= number <= len(chat.asked):
                continue
            f = chat.asked[number - 1]
            if not f.get("reviewer"):
                continue
            pages = ([p for p in pages if p in chat.sent_pages] or [p for p in f["pages"] if p in chat.sent_pages])[:2]
            images = []
            for page in pages:
                try:
                    with open(scan_path(book, page), "rb") as scan:
                        data = scan.read()
                    if not is_image(data):
                        continue
                    name = "page-%d.%s" % (page, {"image/png": "png", "image/webp": "webp",
                                                  "image/gif": "gif"}.get(media_type(data), "jpg"))
                    os.makedirs(folder, exist_ok=True)
                    with open(os.path.join(folder, name), "wb") as copy:
                        copy.write(data)
                    images.append(name)
                except OSError as e:
                    log("could not copy the scan of page %d: %s" % (page, e))
            case = {"id": hashlib.sha256(str(f["key"]).encode("utf-8")).hexdigest()[:12],
                    "at": time.strftime("%Y-%m-%d %H:%M"), "book": book,
                    "bookTitle": chat.about.get("bookTitle") or book, "bucket": chat.about["key"],
                    "bucketName": chat.about["name"], "finding": f["key"], "title": f["title"], "text": f["text"],
                    "answer": f["okLabel"] or "This is correct", "by": f.get("answeredBy") or "",
                    "answeredAt": f.get("answeredAt") or "", "pages": pages, "images": images, "why": why,
                    "assistant": chat.name, "model": chat.model or ""}
            cases = [c for c in cases if c.get("id") != case["id"]] + [case]
            kept.append({k: case[k] for k in ("id", "title", "by", "pages", "why", "answer")})
        if kept:
            try:
                _write_wrong(book, cases)
            except OSError as e:
                log("could not save the wrong answers: %s" % e)
                return []
    return kept


def remove_wrong(book, case_id):
    with _lock:
        cases = read_wrong(book)
        left = [c for c in cases if c.get("id") != case_id]
        if len(left) != len(cases):
            _write_wrong(book, left)
    return left


def wrong_report(cases):
    """One page, readable without the app: each wrong answer, the reason, the scan."""
    e = lambda value: html.escape(str(value or ""))
    title = cases[-1].get("bookTitle") or cases[-1].get("book") or ""
    parts = ["""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reviewer answers the pages do not bear out</title>
<style>
body{font:15px/1.5 Segoe UI,Arial,sans-serif;color:#1f1d1a;max-width:980px;margin:24px auto;padding:0 20px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:0 0 6px}
.sub{color:#5d574e;margin:0 0 6px}.case{border-top:2px solid #d9d3c7;padding:18px 0 8px}
.warn{background:#f6f3ec;border-left:4px solid #b8860b;padding:8px 12px;margin:8px 0}
.why{background:#fdf1ee;border-left:4px solid #b0482d;padding:8px 12px;margin:8px 0}
.label{font-size:12px;letter-spacing:.05em;text-transform:uppercase;color:#5d574e;display:block}
figure{margin:12px 0}img{max-width:100%;border:1px solid #d9d3c7}figcaption{font-size:13px;color:#5d574e}
.small{font-size:12.5px;color:#5d574e}
@media print{.case{break-inside:avoid-page}.case+.case{break-before:page}}
</style></head><body>
"""]
    parts.append("<h1>Reviewer answers the pages do not bear out</h1>\n<p class=\"sub\">%s</p>\n" % e(title))
    parts.append("<p class=\"small\">%d %s. Each was found by an AI assistant reading the page scan shown with it. "
                 "Read the page yourself before passing one on.</p>\n"
                 % (len(cases), "answer" if len(cases) == 1 else "answers"))
    for c in reversed(cases):
        who = c.get("by") or "the earlier reviewer"
        when = (" on %s" % c["answeredAt"][:10]) if c.get("answeredAt") else ""
        parts.append("<section class=\"case\">\n<h2>%s</h2>\n" % e(c.get("bucketName") or c.get("bucket")))
        parts.append("<div class=\"warn\"><span class=\"label\">The warning: %s</span>%s</div>\n"
                     % (e(c.get("title")), e(c.get("text"))))
        parts.append("<p>Answered <b>&ldquo;%s&rdquo;</b> by <b>%s</b>%s.</p>\n" % (e(c.get("answer")), e(who), e(when)))
        parts.append("<div class=\"why\"><span class=\"label\">Why that answer is not correct</span>%s</div>\n"
                     % e(c.get("why")))
        for name in c.get("images") or []:
            page = re.sub(r"\D", "", name)
            parts.append("<figure><img src=\"%s\" alt=\"Scan of page %s\"><figcaption>Scan of page %s"
                         "</figcaption></figure>\n" % (e(name), e(page), e(page)))
        if not c.get("images"):
            parts.append("<p class=\"small\">No page scan was saved with this one%s.</p>\n"
                         % (" (see page %s)" % ", ".join(str(p) for p in c["pages"]) if c.get("pages") else ""))
        parts.append("<p class=\"small\">Recorded %s with %s%s.</p>\n</section>\n"
                     % (e(c.get("at")), e(c.get("assistant") or "the assistant"),
                        " (%s)" % e(c["model"]) if c.get("model") else ""))
    parts.append("</body></html>\n")
    return "".join(parts)


def open_path(path):
    """Show a file or folder of the app's own with the computer's usual program."""
    if hasattr(os, "startfile"):
        os.startfile(path)
    else:
        webbrowser.open("file://" + urllib.request.pathname2url(os.path.abspath(path)))


# ----------------------------------------------------------- past answers
def save_answer(chat, answer):
    if not chat.about:
        return
    with _lock:
        question = next((t for t in reversed(chat.turns[:chat.turns.index(answer)])
                         if t["role"] == "user" and not t.get("auto")), {})
        entry = {"at": time.strftime("%Y-%m-%d %H:%M"), "book": chat.about["book"], "key": chat.about["key"],
                 "name": chat.about["name"], "question": question.get("text") or "",
                 "pages": list(chat.sent_pages) or question.get("pages") or [],
                 "answer": answer["text"] + changes_text(answer.get("changes")),
                 "model": chat.model or "",
                 "findings": list(chat.finding_keys)}
        if answer.get("fetching"):
            return      # a stop on the way: the answer after the extra pages is the one to keep
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(HISTORY_JSONL, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        log("could not save the answer: %s" % e)


def past_answers(book, key, limit=5):
    out = []
    try:
        with open(HISTORY_JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("book") == book and entry.get("key") == key:
                    out.append(entry)
    except OSError:
        pass
    return out[-limit:][::-1]


def recent_answers(limit=60):
    """The latest answers about any bucket, newest first: the place to read an
    instruction again after moving on to another bucket."""
    out = []
    try:
        with open(HISTORY_JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get("answer"):
                    out.append({k: entry.get(k) for k in ("at", "book", "key", "name", "question", "pages", "answer")})
    except OSError:
        pass
    return out[-limit:][::-1]


# ------------------------------------------------------------- the server
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade", "proxy-connection"}
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "booktotree-review"
    key = ""            # set when the server starts
    alive = time.time()

    def log_message(self, *args):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionError, socket.timeout, TimeoutError):
            self.close_connection = True

    def _route(self):
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        if host not in ("127.0.0.1:%d" % port, "localhost:%d" % port):
            self.close_connection = True
            return self._plain(403, "This address is not allowed.")
        # The same site under the name "localhost" is the second, look-up window.
        # To the browser it is a different address, so it is a page of its own
        # with its own sign-in, and nothing done there is taken for the bucket
        # the panel is following.
        self.lookup = host.startswith("localhost:")
        if self.path == "/_assistant" or self.path.startswith("/_assistant/") or self.path.startswith("/_assistant?"):
            if self.lookup:
                return self._plain(404, "The Claude panel is in the main window only.")
            return self._local()
        return self._forward()

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _route

    # -- small replies
    def _plain(self, status, text, kind="text/plain; charset=utf-8"):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, status=200):
        self._plain(status, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    def _body(self):
        length = self.headers.get("Content-Length")
        if length:
            return self.rfile.read(int(length))
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            out = b""
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                if not size:
                    while self.rfile.readline().strip():
                        pass
                    return out
                out += self.rfile.read(size)
                self.rfile.readline()
        return None

    # -- the panel's own pages and calls
    def _local(self):
        split = urllib.parse.urlsplit(self.path)
        path = split.path[len("/_assistant"):] or "/"
        query = urllib.parse.parse_qs(split.query, keep_blank_values=True)
        if self.command == "GET" and path in ("/", "/index.html"):
            if split.path == "/_assistant":
                self.send_response(302)
                self.send_header("Location", "/_assistant/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with open(os.path.join(UI_DIR, "index.html"), encoding="utf-8") as f:
                page = f.read().replace("__KEY__", Handler.key).replace(
                    "__WORDS__", json.dumps(UI_WORDS).replace("<", "\\u003c"))
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", TYPES[".html"])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.command == "GET" and path.startswith("/static/"):
            name = os.path.basename(path)
            full = os.path.join(UI_DIR, name)
            ext = os.path.splitext(name)[1]
            if ext not in TYPES or not os.path.isfile(full):
                return self._plain(404, "Not found")
            with open(full, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", TYPES[ext])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/ping":
            return self._json({"app": APP_NAME})
        # Everything below acts for the person at the window: it needs the key
        # that only the window's own page is given.
        if not secrets.compare_digest(self.headers.get("X-Assistant-Key") or "", Handler.key):
            self.close_connection = True
            # Take a small body off the line first: closing with it unread can
            # lose the refusal on its way back, and the caller sees a dropped
            # connection instead.
            length = self.headers.get("Content-Length") or ""
            if length.isdigit() and 0 < int(length) <= 65536:
                self.rfile.read(int(length))
            return self._plain(403, "Not allowed.")
        Handler.alive = time.time()
        raw = self._body() if self.command == "POST" else None
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(data, dict):
                data = {}
        except ValueError:
            return self._json({"error": "That request could not be read."}, 400)
        try:
            self._json(self._call(path, query, data))
        except SiteError as e:
            self._json({"error": str(e)}, 200)
        except Exception as e:     # a bug here must not take the window down
            log("panel call %s failed: %r" % (path, e))
            self._json({"error": "Something went wrong in the panel (%s)." % type(e).__name__}, 200)

    def _call(self, path, query, data):
        global CHAT
        get, post = self.command == "GET", self.command == "POST"
        if get and path == "/context":
            with _lock:
                bucket = dict(SEEN.bucket) if SEEN.bucket else None
                chat = CHAT
                out = {"signedIn": bool(SEEN.token), "book": SEEN.book_id,
                       "bucket": {"book": bucket["book"], "key": bucket["key"], "at": bucket["at"],
                                  "seq": bucket["seq"]} if bucket else None,
                       "viewed": SEEN.pages_since(bucket["book"], bucket["at"]) if bucket else [],
                       "chat": {"id": chat.id, "rev": chat.rev, "status": chat.status} if chat else None,
                       "maxPages": MAX_PAGES, "sent": dict(SEEN.sent)}
                assistant = read_settings().get("assistant")
                assistant = assistant if assistant in ASSISTANTS else "claude"
                out.update(assistant=assistant, assistantName=ASSISTANTS[assistant],
                           ready=bool(find_assistant(assistant)), claude=bool(find_claude()),
                           problem=claude_problem() if assistant == "claude" else "")
            return out
        if get and path == "/bucket":
            bucket = SEEN.open_bucket()
            if not bucket:
                return {"bucket": None}
            summary = bucket_summary(bucket, [k for k in query.get("also", []) if k][:20],
                                     fresh=query.get("fresh") == ["1"])
            summary["past"] = past_answers(bucket["book"], bucket["key"])
            return {"bucket": summary}
        if get and path == "/history":
            with _lock:
                book = (SEEN.bucket or {}).get("book") or SEEN.book_id
            return {"answers": recent_answers(), "book": book}
        if path == "/wrong" and (get or post):
            with _lock:
                book = (SEEN.bucket or {}).get("book") or SEEN.book_id or (CHAT.book if CHAT else None)
            if post and isinstance(data.get("book"), str) and data["book"]:
                book = data["book"]
                if isinstance(data.get("remove"), str):
                    remove_wrong(book, data["remove"])
                if data.get("open") in ("report", "folder") and read_wrong(book):
                    folder = wrong_folder(book)
                    open_path(os.path.join(folder, "report.html") if data["open"] == "report" else folder)
            cases = read_wrong(book)[::-1] if book else []
            return {"book": book, "cases": cases, "folder": wrong_folder(book) if cases else ""}
        if get and path == "/chat":
            return {"chat": CHAT.snapshot() if CHAT else None}
        if post and path == "/ask":
            return {"chat": start_chat(data).snapshot()}
        if post and path == "/say":
            if not CHAT:
                raise SiteError("There is no conversation to continue. Ask again.")
            CHAT.say(str(data.get("text") or ""), data.get("pages"))
            return {"chat": CHAT.snapshot()}
        if post and path == "/changes":
            if not CHAT or not isinstance(data.get("undo"), int):
                raise SiteError("There is nothing to put back.")
            threading.Thread(target=CHAT.take_back, args=(data["undo"],), daemon=True).start()
            time.sleep(0.2)          # so the answer already says it has begun
            return {"chat": CHAT.snapshot()}
        if post and path == "/stop":
            if CHAT:
                CHAT.stop()
            return {"chat": CHAT.snapshot() if CHAT else None}
        if post and path == "/clear":
            with _lock:
                if CHAT:
                    CHAT.close()
                CHAT = None
            return {"chat": None}
        if get and path == "/settings":
            return {"settings": read_settings(), "instructions": read_instructions(),
                    "isDefault": read_instructions().strip() == DEFAULT_INSTRUCTIONS.strip(),
                    "models": MODELS, "efforts": EFFORTS, "notes": self._notes(), "scans": scans_summary(),
                    "canAct": AUTO_REVIEW,
                    "assistants": [{"id": k, "name": v, "found": bool(find_assistant(k))}
                                   for k, v in ASSISTANTS.items()],
                    "geminiModels": gemini_models()}
        if post and path == "/settings":
            changes = {}
            if data.get("model") in MODELS:
                changes["model"] = data["model"]
            if data.get("effort") in EFFORTS:
                changes["effort"] = data["effort"]
            if data.get("assistant") in ASSISTANTS:
                changes["assistant"] = data["assistant"]
            if isinstance(data.get("gemini_model"), str) and re.fullmatch(r"[A-Za-z0-9._-]{0,80}", data["gemini_model"]):
                changes["gemini_model"] = data["gemini_model"]
            for flag in FLAGS:
                if isinstance(data.get(flag), bool):
                    changes[flag] = data[flag]
            if isinstance(data.get("panel_width"), (int, float)):
                changes["panel_width"] = int(data["panel_width"])
            settings = save_settings(changes)
            if data.get("clear_scans") is True:
                clear_scans()
            if "instructions" in data:
                save_instructions("" if data.get("reset") else str(data.get("instructions") or ""))
            notes = data.get("notes")
            if isinstance(notes, dict) and isinstance(notes.get("book"), str) and notes["book"]:
                save_notes(notes["book"], str(notes.get("text") or "").splitlines())
            return {"settings": settings, "instructions": read_instructions(),
                    "isDefault": read_instructions().strip() == DEFAULT_INSTRUCTIONS.strip(),
                    "notes": self._notes(), "scans": scans_summary()}
        raise SiteError("Unknown request.")

    def _notes(self):
        """The notes kept for the book that is open, for the Settings page."""
        with _lock:
            book = (SEEN.bucket or {}).get("book") or SEEN.book_id or (CHAT.book if CHAT else None)
            token, role = SEEN.token, SEEN.role
        if not book:
            return None
        title = book
        if token:
            try:
                title = book_title(book, token, role) or book
            except SiteError:
                pass
        return {"book": book, "title": title, "text": "\n".join(read_notes(book))}

    # -- everything else goes to the site, untouched (but see scan_moved)
    def _forward(self):
        body = self._body()
        refused = stale_save(self.command, self.path, self.lookup)
        if refused:              # see _stale: the one request of the page's that is not passed on
            log("held back a save of group numbers that would have undone auto review's changes")
            return self._json({"detail": refused}, 409)
        opened = None if self.lookup else SEEN.note_request(self.command, self.path, self.headers)
        wanted = not self.lookup and SEEN.wants(self.command, self.path)     # read as it passes, never changed
        site = urllib.parse.urlsplit(SITE)
        headers = {}
        for name, value in self.headers.items():
            low = name.lower()
            if low in HOP_BY_HOP or low in ("host", "content-length"):
                continue
            if low == "origin":
                value = SITE
            elif low == "referer":
                value = SITE + (urllib.parse.urlsplit(value).path or "/")
            headers[name] = value
        headers["Host"] = site.netloc
        if body is not None:
            headers["Content-Length"] = str(len(body))
        live = urllib.parse.urlsplit(self.path).path == "/api/stream"
        maker = http.client.HTTPSConnection if site.scheme == "https" else http.client.HTTPConnection
        conn = maker(site.hostname, site.port, timeout=1800 if live else 300)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            if wanted:
                self._noted(None)
            return self._plain(502, "The Review Console could not be reached (%s). Check your connection and reload."
                               % (getattr(e, "strerror", None) or type(e).__name__))
        moved = scan_moved(self.command, self.path, resp.status, resp.getheader("Location"))
        if moved:
            try:
                resp.read()
            except (OSError, http.client.HTTPException):
                pass
            conn.close()
            try:
                conn, resp = scan_from(moved, self.headers)
            except (OSError, http.client.HTTPException) as e:
                log("scan not fetched from %s: %r" % (moved.netloc, e))
                if wanted:
                    self._noted(None)
                return self._plain(502, "The page scan could not be fetched from where the site keeps it (%s)."
                                   % (getattr(e, "strerror", None) or type(e).__name__))
        kept, size, answer = ([] if wanted and resp.status == 200 else None), 0, None
        try:
            if opened and resp.status in (200, 304):
                SEEN.note_bucket(opened)
            if 200 <= resp.status < 300 and not self.lookup:
                SEEN.note_mark(self.command, self.path, body)
            no_body = self.command == "HEAD" or resp.status in (204, 304) or resp.status < 200
            self.send_response_only(resp.status, resp.reason)
            length = None
            for name, value in resp.getheaders():
                low = name.lower()
                if low in HOP_BY_HOP or low == "x-frame-options":
                    continue
                if low == "content-security-policy" and "frame-ancestors" in value.lower():
                    continue
                if low == "location" and value.startswith(SITE):
                    value = value[len(SITE):] or "/"
                if low == "content-length":
                    length = value
                self.send_header(name, value)
            chunked = length is None and not no_body
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            if no_body:
                return
            while True:
                piece = resp.read1(65536)
                if not piece:
                    break
                if kept is not None:
                    kept.append(piece)
                    size += len(piece)
                    if size > KEEP_ANSWER:
                        kept = None
                if chunked:
                    self.wfile.write(b"%x\r\n" % len(piece) + piece + b"\r\n")
                else:
                    self.wfile.write(piece)
                self.wfile.flush()
            if chunked:
                self.wfile.write(b"0\r\n\r\n")
            if kept is not None:
                answer = unpacked(b"".join(kept), resp.getheader("Content-Encoding"))
        except (OSError, http.client.HTTPException):
            self.close_connection = True
        finally:
            conn.close()
            if wanted:
                self._noted(answer)

    def _noted(self, answer):
        try:
            SEEN.note_answer(self.command, self.path, answer)
        except Exception as e:      # reading along must never disturb what passes through
            log("answer of %s not read: %r" % (urllib.parse.urlsplit(self.path).path, e))


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # Windows would let a second copy share the port. Elsewhere this only lets
    # the window start again straight after it was closed.
    allow_reuse_address = os.name != "nt"


def start_server(port=PORT):
    Handler.key = secrets.token_urlsafe(24)
    server = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# -------------------------------------------------------------- the window
def find_browser():
    roots = [os.environ.get(v) for v in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    for tail in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for root in roots:
            if root and os.path.isfile(os.path.join(root, tail)):
                return os.path.join(root, tail)
    for name in ("msedge", "chrome", "chromium",
                 # as they are named on Linux
                 "microsoft-edge", "microsoft-edge-stable", "google-chrome", "google-chrome-stable",
                 "chromium-browser", "brave-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def open_window(port):
    """Open the app window. Returns the browser process, or None when the
    address was handed to the default browser instead."""
    address = "http://127.0.0.1:%d/_assistant/" % port
    browser = find_browser()
    if not browser:
        webbrowser.open(address)
        return None
    profile = os.path.join(LOCAL_DIR, "browser")
    os.makedirs(profile, exist_ok=True)
    args = [browser, "--app=" + address, "--user-data-dir=" + profile, "--no-first-run",
            "--no-default-browser-check", "--disable-background-mode",
            # its own clean profile: no extensions reading the pages or opening tabs
            "--disable-extensions", "--disable-sync", "--window-size=1560,960"]
    if os.name != "nt":   # the name Linux desktops match to the app's menu entry
        args.append("--class=" + APP_NAME)
    return subprocess.Popen(args)


GONE_AFTER = 150     # seconds without a sign of life from the window's page


def wait_for_window(browser, started):
    """Stay until the window is closed: its browser has ended, or its page
    (which checks in every second or two; about once a minute when minimised)
    has been silent for a good while."""
    Handler.alive = time.time() + 60          # time to open and load
    last = time.time()
    while True:
        time.sleep(1)
        now = time.time()
        if now - last > 15:                   # the computer was asleep: start counting afresh
            Handler.alive = now
        last = now
        if browser is not None and browser.poll() is not None and now - started > 8:
            return                            # (sooner than that, it only handed over to a running browser)
        if now - Handler.alive > GONE_AFTER:
            return


def already_running(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/_assistant/ping" % port, timeout=3) as resp:
            return json.loads(resp.read().decode("utf-8")).get("app") == APP_NAME
    except (OSError, ValueError):
        return False


def quiet_errors():
    """Have Windows report a program that cannot start to this app, as an
    error, in place of an error box of its own. Such a box opens behind the
    window, and the start waits until it is closed, so the panel would sit on
    "Starting" for good. The assistant's own program is started the same way."""
    if os.name == "nt":
        try:
            import ctypes
            kernel = ctypes.windll.kernel32
            kernel.SetErrorMode(kernel.GetErrorMode() | 0x0001 | 0x0002 | 0x8000)
        except (ImportError, AttributeError, OSError):
            pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    port = PORT
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])
    try:
        server = start_server(port)
    except OSError:
        if already_running(port):
            open_window(port)       # a second start just brings up a window
            return 0
        message = "The %s could not start: port %d is in use by another program." % (WORDS["window"], port)
        log(message)
        if sys.stdout:
            print(message)
        return 1
    quiet_errors()
    tidy_scans()
    shutil.rmtree(os.path.join(LOCAL_DIR, "gemini"), ignore_errors=True)     # scan copies left by an earlier run
    log("started on port %d" % port)
    try:
        if "--no-window" in argv:
            while True:
                time.sleep(3600)
        started = time.time()
        browser = open_window(port)
        wait_for_window(browser, started)
    except KeyboardInterrupt:
        pass
    finally:
        if CHAT:
            CHAT.close(wait=True)
        server.shutdown()
        log("closed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
