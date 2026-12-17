"""booktotree extraction review: the Review Console's page review, with Claude beside it.

Extraction review is the first check of a book. A machine read every scanned
page and made one record for each person it found. You open pages, compare
the records with the scan, correct cells, delete rows that are not people of
the book, add the ones that were missed, and mark each page "Page review
done". This window shows the real site on the left and a panel on the right
that follows the page you have open: what the site flags on it, and an Ask
button that sends the page's records, the flags you tick and the page scan to
Claude (or Gemini) for a plain answer on what to change.

It is the review window (booktotree_review.py) looking at a page where that
one looks at a bucket. The pass-through, the panel, the conversation with the
assistant, the saved page scans and the notes kept for each book are that
program's own; this file adds what a page looks like. The same rules hold
here:

- Everything the site sends and receives passes through exactly as it is.
- The panel only reads from the site (GET). It cannot claim, edit, delete,
  mark, approve or reject anything: you make the changes on the site yourself.

Kept apart from the review window: its own address (port 47653), its own
window and sign-in, its own settings, instructions and earlier answers
(extract_assistant/, git-ignored). Shared with it: the page scans already
downloaded and the notes about each book.

Start it with booktotree_extract.bat, or:  pythonw booktotree_extract.py
"""
import concurrent.futures
import json
import os
import re
import shutil
import sys
import time
import urllib.parse

import booktotree_review as rv

PORT = 47653
DATA_DIR = os.path.join(rv.HERE, "extract_assistant")   # settings, instructions, earlier answers (git-ignored)
LOCAL_DIR = os.path.join(rv.LOCAL_BASE, "booktotree-extract")   # the window's own browser profile
REVIEW_DATA, REVIEW_LOCAL = rv.DATA_DIR, rv.LOCAL_DIR   # the review window's folders: scans and book notes are shared
MAX_ROWS = 90         # records of the page written out in one question
LINK_PAGES = 3        # other pages whose records are read because this page's records point at them
MAX_LINKED = 30       # records from those pages listed in one question
OCR_CHARS = 7000      # of the machine's transcript of the page
HELP_CHARS = 11000    # of the site's own help on the columns in use
ROW_KEY = "__row__"   # the site's name for "the whole row" among confirmed deletions


# --------------------------------------------------- what Claude is told
def _borrowed(start, end):
    """A section of the review window's instructions that holds here too."""
    text = rv.DEFAULT_INSTRUCTIONS
    a, b = text.find(start), text.find(end)
    return text[a:b].strip() + "\n" if 0 <= a < b else ""


INSTRUCTIONS = """\
You are helping a reviewer with the extraction review of a genealogy book in \
the book-to-tree Review Console. The reviewer is not a genealogist. They read \
your answer in a narrow panel beside the site and then make the changes on \
the site themselves, so they need to know exactly which cell of which record \
to change, to what, and why, in plain words.

HOW THE REVIEW WORKS
A machine transcribed every scanned page and then made one record (a row) for \
each person the page mentions, with the person's facts in columns and links \
to their parents and spouses. Extraction review is the first check of that \
work, before the records are merged into people and a family tree. The \
reviewer opens a page, compares its rows with the scan beside them, puts \
right what is wrong, and marks the page "✓ Page review done". They review a \
sample of the book's pages, not all of them: the site says how many, and its \
"Suggested" page list puts the flagged pages first.
There are two passes. A reviewer does the first pass and gives the book a \
verdict. A lead then re-reviews pages, checks the reviewer's corrections and \
deletions, and gives the final verdict. The question says which pass this is.
The machine's reading is often wrong, so the scan is the authority. Now and \
then the book itself is wrong.
Work from the page images, always. The rows, the machine transcript and any \
text copied from the screen are the machine's output: use them to find where \
to look, never as proof of what the book says. Quote only what you can read \
in an image you were sent. If the image you need was not sent, ask for that \
page instead of deciding from the text.

WHAT IS ON THE PAGE REVIEW SCREEN (use these words)
- Left, "Extracted records (editable)": one row per person, with a column for \
each fact. A cell is corrected by clicking it and typing. A cell that holds a \
record id (Father, Mother, Spouse 1...) offers the records to pick from.
- Beside a row: "Comment", "Delete" (it becomes "Undo") and a menu with \
"Insert row above", "Insert row below", "Move up" and "Move down". "✚ new \
row" adds a person the machine missed; "Remove new row" takes one back.
- In a cell: "⌖ find in text" shows where that value sits in the transcript, \
"↺ Restore" puts back a value that was cleared, and "🔗 Link surname source" \
names the relative an inferred surname comes from.
- Badges on a row: "⚑ date" (a date that needs checking) and "⚑ generation" \
(linked to someone who may be of another generation). They ask for a look at \
the scan. They have no button of their own: either the row is corrected or \
it is right as it stands.
- Right, "Original page": the scan ("Image") or the machine's transcript \
("Text").
- For the page: "✓ Page review done" saves the changes and marks the page \
reviewed, "Unmark" takes that back, "Developer note" reports a problem with \
the software, and "⚑ Index page" flags a page that is only an index so a lead \
can delete its entries.
- For the whole book the first-pass reviewer presses "👍 Approve" (it goes to \
a lead), "👎 Reject & send back" (the extraction is too poor to correct by \
hand) or "⚑ Flag wrong extractor". The lead has "↩ Return to reviewer", \
"👎 Lead reject" and "👍 Lead approve".
- A value cleared or a row deleted on the first pass shows "awaiting lead". \
The lead confirms it with "✓ Accept" (a cell) or "✓ Accept deletion" (a row), \
or puts it back with "↺ Restore" or "Undo".

WHAT BELONGS IN A ROW
- One row for each person the page names in a family: the person an entry is \
about, each spouse, each child, a parent named in passing. A person named \
only in a role (a witness, an executor, a minister) is kept, with the role in \
Notes.
- Every value is copied as the book prints it: its spelling, capitals, \
abbreviations and punctuation. Nothing is tidied, spelled out or worked out. \
"abt 1892", "17--" and a dash printed for an unknown are real values. A \
surname the page does not print is never added to a name.
- A blank cell is right when the page does not say. Never fill one from a \
guess, a sibling's line, or an age worked back to a year.
- Each fact in its own column: a baptism or christening is not a birth, a \
burial is not a death, a place the person lived in or was "of" is not where \
they died. "there" or "same place" should have been replaced by the place it \
points at.
- Sex is M or F only when the page shows it: son, daughter, wife, husband, \
he, she, Mr., Mrs., or the sex of the spouse. A first name alone is a guess.
- Father, Mother and Spouse cells hold the Record ID of another row, on this \
page or an earlier one. A child's parents are the couple whose list of \
children the child is printed under. An id that ends in -GEN was built by the \
machine from the page number and the position on the page.
- The question quotes the site's own help for the columns in use on this \
page. Where it is more exact than the lines above, follow it.

CHECKING A PAGE
Read the scan before the rows. Then:
1. People. Is every row a person this page names? Is anyone printed on the \
page missing, or entered twice? A heading, a place or a phrase read as a name \
is not a person. A row is deleted only when it is clearly not a person of \
the book (an index line, an author, a donor or someone thanked in the front \
matter) or is a second copy of a row from the same page. When unsure, say so \
and leave the row.
2. Each row against its own lines of print: the name, the sex, each date and \
place and the column it sits in. Check that a value belongs to this person \
and not to the person on the next line.
3. Links. Each child under the right couple, each spouse paired with the \
right person, the child number and generation number as printed. A family \
often starts on the page before: when the heading that names the parents is \
not on a scan you were sent, ask for that page.
4. What the site flags. For each flag say which it is: the machine misread \
something (give the correction), the page prints it just so and it can be \
true (nothing to change; quote the line), or the book itself is wrong (keep \
what is printed, and say the error is the book's).
Report what has to change, not every cell you checked. Thirty rows that match \
the scan are one line: "the other rows match the scan".
Never guess what a page says. If part of the scan cannot be read, or the page \
that would settle a link was not sent, name the page to send and what to look \
for on it, and mark anything you say meanwhile as provisional.

WHEN THE PAGE IS NOT THE PROBLEM
- The same mistake in row after row (a column shifted, every child under the \
wrong parents, most of the people on the page missed) is a fault of the \
extraction, not something to correct cell by cell. Say so plainly: that \
pattern is what "👎 Reject & send back" is for, and the reviewer decides it \
from all the pages they sample.
- The question says how the book was read: "structured" is for books that \
print a reference number beside each person, "catch-all" for narrative text \
and forms. If the scan shows the other kind of book, say so: that is what \
"⚑ Flag wrong extractor" is for.
- A page that is only an index, a table of contents or a list of names with \
page numbers has no people to record: "⚑ Index page".

ON THE LEAD PASS
The first reviewer's corrections, cleared values, deleted rows and added rows \
are what the lead is there to check; the question marks each one. Say whether \
the scan bears each of them out, and which control confirms or undoes it.

MISREADINGS OF A PAGE THAT COME UP AGAIN AND AGAIN
- A digit misread in a year (1 and 7, 3 and 8, 5 and 6, 0 and 9), or a year \
the book left as a dash filled in by the machine.
- A value in the neighbouring column: a christening date under Birth date, a \
burial under Death date, a residence under Death place.
- Two people printed on one line made into one row, or one person whose entry \
runs over two lines made into two.
- Children attached to the couple above when a new family heading starts in \
the middle of the page, or left with no parents because the heading is on the \
page before.
- A spouse's parents ("son of Elias and Sarah Strait") read as the parents of \
the person the entry is about, or the other way round.
- A wife entered twice, once as "Mrs. John Barnes" and once under her maiden \
name.

""" + _borrowed("MISREADINGS THAT COME UP AGAIN AND AGAIN", "DECIDING EACH KIND OF WARNING") + """
HOW TO WRITE THE ANSWER
- First line: the verdict, for example "Page 84: two cells to correct and one \
person to add; the rest matches the scan." or "Page 27 matches the scan: \
press Page review done."
- Then "What to change": numbered steps. Each names the row by its Record ID \
and the person's name, the column by the name the question uses for it, what \
the cell holds now and what to put there, quoted as printed, and the control \
when it is not just typing ("Delete", "✚ new row", pick the id). Give a row \
to add in full: every value the page prints for that person.
- Then "What the page shows", only for the changes and the flags: quote the \
line of print that proves each one. Call a scan by the site's page number and \
add the printed page number when you can see it, as in "Page 84 (book p. 68)".
- Then one line on the rest: which rows you checked and found right, and \
anything you could not read.
- Last line: whether "✓ Page review done" is right once the changes are made.
- Plain words and short sentences. A small table is fine for several changes \
to one row. No preamble and no closing offer.
- Say when you are not sure and what would settle it. If an earlier answer or \
note of yours turns out wrong, say so plainly and give the correction.
"""

WORDS = {"reading": "Reading the page", "check": "Check this page",
         "moved": "The page open on the site changed. Check the panel and ask again.",
         "window": "extraction review window"}
UI_WORDS = {
    "none": "No page open",
    "askAbout": "Ask about this page",
    "about": " about this page",
    "reading": "Reading the page…",
    "openOne": "open a book's extraction review and the page you are on appears here with what the site flags on it.",
    "noWarnings": "Nothing is flagged on this page",
    "openedHere": "you opened it while on this page",
    "outside": "flagged on another page",
    "past": "Earlier answers for this page",
    "onlySees": "will only see what the machine read.",
    "one": "Page",
    "scansKept": "for any page, and in the other review windows too",
    "notesWhen": "when the pages settle who someone is",
    "restart": "booktotree extraction review",
    "title": "book·to·tree Extraction review + Claude",
    "titles": {
        "btn-history": "Earlier answers: everything Claude has told you, newest first, for every page",
        "btn-lookup": "Open a second window of the Review Console to look something up. The page here stays "
                      "open. The second window asks you to sign in the first time.",
    },
    "sent": "Claude answers through the Claude Code sign-in on this computer; Gemini answers through Google's "
            "Antigravity program and the Google account signed in there. Whichever you choose is sent the open "
            "page's records, what the site flags on them, the machine's transcript of the page, the page scans "
            "you tick, and any further pages it asks for. The panel only reads from the Review Console; it "
            "cannot change anything there.",
}

KINDS = {       # what the site flags on a page: the title shown, and the site's own words about it
    "date": ("⚑ date: dates that need checking",
             "The book may have printed it this way, or a date may have been misread: check the scan."),
    "generation": ("⚑ generation: may be of another generation",
                   "Linked to a parent or spouse who may be of another generation. The link may point at the "
                   "wrong record (a namesake), or a year may have been misread."),
    "samesex": ("A couple recorded with the same sex",
                "One of the two has the wrong sex, or the spouse link points at the wrong record."),
    "twodigit": ("A date with a two-digit year",
                 "The century is not printed. Keep the date as printed unless the scan shows the full year."),
    "front": ("Before the book's family records begin",
              "With no date and no family link: perhaps a donor, an author or someone thanked rather than one "
              "of the families."),
    "comments": ("Comments on this page", "Comments left on rows in review that are not resolved yet."),
    "changes": ("The first reviewer's changes on this page",
                "On the lead pass these are checked against the scan: \"✓ Accept\" or \"✓ Accept deletion\" "
                "confirms one, \"↺ Restore\" or \"Undo\" puts the value or the row back."),
}


# ---------------------------------------------------------- small helpers
def text_of(value):
    return "" if value is None else str(value).strip()


def plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def hidden(col):
    """Columns the site keeps off the screen, and the two that only repeat the row's id and page."""
    return (col in ("image", "id", "source_images", "inferred_married_surname", "by_another_marriage")
            or col.startswith("decided_") or col.endswith("_std"))


LABELS = {"id": "Record ID", "gen_number": "Generation number", "num_children": "Number of children",
          "death_age": "Age at death", "baptized_date": "Baptism date", "first_child_id": "First child ID"}


def label(col, columns=None):
    """A column by the name the site shows for it, with its slot number: "Marriage 2 date"."""
    entry = (columns or {}).get(col)
    text = text_of(entry.get("label")) if isinstance(entry, dict) else ""
    if not text:                    # the site's help was not read: its names follow the columns' own closely
        text = LABELS.get(col) or re.sub(r"_id$", "", col).replace("_", " ").capitalize()
    slot = re.match(r"[a-z]+_(\d+)_", col)
    if slot and not re.search(r"\d", text):
        first, _, rest = text.partition(" ")
        text = "%s %s%s" % (first, slot.group(1), " " + rest if rest else "")
    return text


def cells(row):
    """(what the machine read, what review changed) for one row."""
    values = row.get("values") if isinstance(row.get("values"), dict) else {}
    edits = row.get("edits") if isinstance(row.get("edits"), dict) else {}
    return values, edits


def now(row, col):
    """A cell as it stands: the correction when there is one, else the machine's reading."""
    values, edits = cells(row)
    return text_of(edits[col] if col in edits else values.get(col))


def row_id(row):
    return text_of(row.get("id")) or now(row, "id")


def row_name(row):
    return now(row, "name") or "(no name)"


def who(row):
    return "%s (%s)" % (row_name(row), row_id(row) or "no id")


def page_rows(view):
    """The page's rows in the site's order: the machine's, then any added by hand."""
    rows = [r for r in view.get("rows") or [] if isinstance(r, dict)]
    added = [dict(r, added=True) for r in view.get("added") or [] if isinstance(r, dict)]
    out = rows + added
    order = view.get("order")
    if isinstance(order, list) and order:
        place = {text_of(k): n for n, k in enumerate(order)}
        out.sort(key=lambda r: place.get(row_id(r), len(place)))        # a stable sort: the rest keep their order
    return out


def link_columns(row):
    values, edits = cells(row)
    return [c for c in list(values) + [c for c in edits if c not in values]
            if c in ("father_id", "mother_id", "inferred_from_id") or re.fullmatch(r"spouse_\d+_id", c)]


def id_page(record, where=None):
    """The page a record is on: from the book's page list, or from an id the machine built from the page."""
    if where and record in where:
        return where[record]
    m = re.match(r"[A-Z]{1,3}(\d{3,5})-\d+-GEN", record)
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


# -------------------------------------------- what the window is looking at
PAGE_CALL = re.compile(r"/api/books/([^/]+)/pages/(\d+)/entries$")
PAGE_MARK = re.compile(r"/api/books/([^/]+)/pages/(\d+)/(save|reviewed)$")
PASSING = re.compile(r"/api/books/([^/]+)/(?:pages/(\d+)/(entries|ocr)|(pages|column-help))$")
PASSING_WAIT = 20     # seconds the panel waits for records the site is reading right now


class PageSeen(rv.Seen):
    """Follows the page open in the extraction review. The site reads a
    page's records each time the page on screen changes, so the page read
    last is the one that is open."""

    def __init__(self):
        super().__init__()
        self.sources = {}        # {(book, page): "extracted"} for a page open in the site's read-only "Extracted" view
        self.passed = {}         # {(what, book, page, source): the site's answer, read as it went to the window}
        self.coming = {}         # {the same: when the site was asked}, for answers still on their way

    def note_request(self, method, path, headers):
        super().note_request(method, path, headers)     # the sign-in, the book and the scans opened
        split = urllib.parse.urlsplit(path)
        m = PAGE_CALL.match(split.path)
        if not m or method != "GET":
            return None
        book, page = urllib.parse.unquote(m.group(1)), str(int(m.group(2)))
        source = urllib.parse.parse_qs(split.query, keep_blank_values=True).get("source", [""])[0]
        with rv._lock:
            if not self.token:
                return None
            self.sources.pop((book, page), None)
            if source == "extracted":
                self.sources[(book, page)] = source
                while len(self.sources) > 40:
                    self.sources.pop(next(iter(self.sources)))
            return {"book": book, "key": page, "token": self.token, "role": self.role}

    def source(self, book, page):
        with rv._lock:
            return self.sources.get((book, str(page)), "")

    # The site is slow, and it reads everything a page needs when the page
    # opens. Those answers are read here as they pass through to the window,
    # so the panel does not ask the site for the same things a second time.
    @staticmethod
    def _passing(method, path):
        split = urllib.parse.urlsplit(path)
        m = PASSING.match(split.path)
        if not m or method != "GET":
            return None
        source = urllib.parse.parse_qs(split.query, keep_blank_values=True).get("source", [""])[0]
        if source not in ("", "merged", "extracted") or (m.group(4) and source == "extracted"):
            return None
        return (m.group(3) or m.group(4), urllib.parse.unquote(m.group(1)), int(m.group(2) or 0),
                "extracted" if source == "extracted" and m.group(3) == "entries" else "")

    def wants(self, method, path):
        key = self._passing(method, path)
        if not key:
            return False
        with rv._lock:
            if key[0] == "entries":
                self.passed.pop(key, None)      # the site is reading the page again: the copy kept is old
            self.coming[key] = time.time()
        return True

    def note_answer(self, method, path, body):
        key = self._passing(method, path)
        if not key:
            return
        data = None
        if body:
            try:
                data = json.loads(body.decode("utf-8"))
            except ValueError:
                pass
        if key[0] == "pages" and isinstance(data, list):
            data = page_list(data)              # 30,000 record ids: keep what is used, not the whole list
        with rv._lock:
            self.coming.pop(key, None)
            if data is None or not isinstance(data, (dict, list)):
                return
            self.passed.pop(key, None)
            self.passed[key] = data
            if key[0] == "pages" and self.bucket and self.bucket["book"] == key[1]:
                self.bucket["seq"] = self.bucket.get("seq", 0) + 1      # the card can now show what the list flags
            for what, room in (("entries", 12), ("ocr", 12), ("pages", 3), ("column-help", 3)):
                mine = [k for k in self.passed if k[0] == what]
                for k in mine[:max(0, len(mine) - room)]:
                    del self.passed[k]

    def seen(self, what, book, page=0, source="", wait=0):
        """The site's own answer, read as it passed: a page's records
        ("entries"), its transcript ("ocr"), the book's page list ("pages")
        or its help on the columns ("column-help"). None when the window has
        not been sent it. With `wait`, an answer on its way is waited for."""
        key = (what, book, int(page or 0), source)
        end = time.time() + wait
        while True:
            with rv._lock:
                if key in self.passed:
                    return self.passed[key]
                on_its_way = time.time() - self.coming.get(key, 0) < 90
            if not on_its_way or time.time() >= end:
                return None
            time.sleep(0.15)

    def forget(self, book, page):
        """What is kept of a page's records no longer holds (it was marked, or unmarked)."""
        with rv._lock:
            for key in [k for k in self.passed if k[:3] == ("entries", book, int(page))]:
                del self.passed[key]

    def note_mark(self, method, path, body):
        """"Page review done" sends the page's changes and the mark in one
        request when there is anything to save, so that is read as a mark
        too. This only reads the request: it went to the site as it was."""
        super().note_mark(method, path, body)           # the mark alone, and "Unmark"
        m = PAGE_MARK.match(urllib.parse.urlsplit(path).path)
        if not m or method not in ("POST", "DELETE"):
            return
        book, page = urllib.parse.unquote(m.group(1)), str(int(m.group(2)))
        if m.group(3) == "save":
            try:
                sent = json.loads(body) if body else {}
            except ValueError:
                return
            if method != "POST" or not isinstance(sent, dict) or sent.get("draft"):
                return                                  # the site saving as you type: the page is not marked by it
            seconds = (sent.get("evidence") or {}).get("dwellSeconds") if isinstance(sent.get("evidence"), dict) else None
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
                seconds = None
            with rv._lock:
                self.sent.pop("%s::%s" % (book, m.group(2)), None)
                self.sent["%s::%s" % (book, m.group(2))] = seconds
        self.forget(book, page)
        with rv._lock:
            if self.bucket and (self.bucket["book"], self.bucket["key"]) == (book, page):
                self.bucket["seq"] = self.bucket.get("seq", 0) + 1      # the panel reads the page again


# ------------------------------------------------- reading from the site
_failed = {}        # {what: when} reads the panel can do without that failed lately


def spare(key, seconds, load, again=120):
    """rv.cached for something the panel can do without: when the site does
    not give it, the answer is None and it is not asked for again for a while."""
    with rv._lock:
        if time.time() - _failed.get(key, 0) < again:
            return None
    try:
        return rv.cached(key, seconds, load)
    except rv.SiteError as e:
        rv.log("%s not read: %s" % (" ".join(str(k) for k in key[:1] + key[2:]), e))
        with rv._lock:
            _failed[key] = time.time()
            for k in [k for k, t in _failed.items() if time.time() - t > 900]:
                del _failed[k]
        return None


def page_view(book, page, token, role, source=""):
    """What the site shows in the records pane for one page."""
    data = rv.site_get("/api/books/%s/pages/%d/entries%s" % (rv.q(book), page, "?source=extracted" if source else ""),
                       token, role)
    return data if isinstance(data, dict) else {}


def page_list(data):
    """The book's page list, cut down to what is used: what the site flags
    on each page, and which page each record is on."""
    risk, where = {}, {}
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("num"), int):
            continue
        if isinstance(item.get("risk"), dict) and item["risk"]:
            risk[item["num"]] = item["risk"]
        for record in item.get("ids") or []:
            if isinstance(record, str):
                where.setdefault(record, item["num"])
    return {"risk": risk, "where": where}


def passed(what, book, page=0, source="", wait=0):
    """What the site itself sent the window, if this is the extraction window and it was."""
    return rv.SEEN.seen(what, book, page, source, wait) if isinstance(rv.SEEN, PageSeen) else None


def book_pages(book):
    """The book's page list as the site sent it to the window when the book
    was opened. It is a large list that the site is slow to send, so the
    panel never asks for it itself: without it, a flag that only the list
    carries (a person before the family records begin) is not shown."""
    return passed("pages", book) or {"risk": {}, "where": {}}


def column_help(book, token, role):
    """The site's own help on each column, which differs with how the book was read."""
    def load():
        return rv.site_get("/api/books/%s/column-help" % rv.q(book), token, role, timeout=40) or {}
    data = passed("column-help", book) or spare(("column help", book), 900, load) or {}
    return data.get("columns") if isinstance(data.get("columns"), dict) else {}


def transcript(book, page, token, role):
    """The machine's transcript of the page, the text the records were made from."""
    def load():
        return rv.site_get("/api/books/%s/pages/%d/ocr" % (rv.q(book), page), token, role, timeout=40) or {}
    data = passed("ocr", book, page) or spare(("transcript", book, page), 300, load) or {}
    return text_of(data.get("text")) if isinstance(data, dict) else ""


def other_page(book, page, token, role):
    def load():
        return page_rows(page_view(book, page, token, role))
    return spare(("records of page", book, page), 120, load) or []


def linked(detail):
    """Records on other pages that this page's records point at (a father,
    a mother, a spouse), read from those pages: [(page, row)]. A row is None
    when the record was not found there."""
    book, token, role = detail.get("auth") or (None, None, None)
    rows = page_rows(detail.get("view") or {})
    here = {row_id(r) for r in rows}
    where = detail.get("where") or {}
    wanted = {}                                     # {page: [record ids]} in the order they come up
    for row in rows:
        if row.get("deleted"):
            continue
        for col in link_columns(row):
            target = now(row, col)
            page = id_page(target, where) if target and target not in here else None
            if page and page != detail.get("page") and target not in wanted.setdefault(page, []):
                wanted[page].append(target)
    pages = sorted(wanted, key=lambda p: (-len(wanted[p]), abs(p - (detail.get("page") or 0))))[:LINK_PAGES]
    if not (pages and book and token):
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        read = list(pool.map(lambda p: other_page(book, p, token, role), pages))
    out = []
    for page, theirs in sorted(zip(pages, read)):
        found = {row_id(r): r for r in theirs}
        out += [(page, found.get(record) or {"id": record, "missing": True}) for record in wanted[page]]
    return out[:MAX_LINKED]


def review_pass(record, role):
    """Which pass of the extraction review this is: "first", "lead" or ""."""
    if role in ("lead", "admin"):
        return "lead"
    if role == "reviewer":
        return "first"
    lock = record.get("lock") if isinstance(record.get("lock"), dict) else {}
    if lock.get("heldByRole") in ("lead", "reviewer"):
        return {"lead": "lead", "reviewer": "first"}[lock["heldByRole"]]
    return {"reviewer_approved": "lead", "approved": "lead", "not_started": "first", "in_review": "first"}.get(
        record.get("review"), "")


def is_done(view, lead):
    """Whether "Page review done" is ticked for whoever is looking, as the site works it out."""
    return bool(view.get("leadReviewed") if lead else view.get("reviewed"))


def page_detail(book, key, token, role, as_shown=False):
    """The open page, in the shape the review window keeps a bucket in. For
    a question the page's records are read from the site afresh, so that it
    carries what has been corrected since the page opened. `as_shown` is for
    the panel's card: the records as the site itself last read them, with no
    request of the panel's own."""
    if not str(key).isdigit():
        raise rv.SiteError("That is not a page of a book's extraction review.")
    page = int(key)
    source = rv.SEEN.source(book, page) if isinstance(rv.SEEN, PageSeen) else ""
    view = passed("entries", book, page, source, PASSING_WAIT) if as_shown else None
    if not isinstance(view, dict):
        view = page_view(book, page, token, role, source)
    listed = book_pages(book)
    rows = page_rows(view)
    return {"key": str(page), "page": page, "name": "Page %d" % page,
            "count": sum(1 for r in rows if not r.get("deleted")),
            "records": [{"name": row_name(r)} for r in rows][:120],          # to pick the book notes by
            "view": view, "risk": listed["risk"].get(page) or {}, "where": listed["where"],
            "source": source, "auth": (book, token, role)}


# ------------------------------------------------ what the site flags
def _dated(row):
    values, edits = cells(row)
    return [(c, now(row, c)) for c in values if c.endswith("_date") and now(row, c)]


def clip(text, limit):
    """Text cut to a length at the end of a sentence, when there is one to cut at."""
    text = text_of(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    return cut[:cut.rfind(". ") + 1] if cut.rfind(". ") > limit // 3 else cut.rstrip() + "…"


def _listing(items, limit=8):
    items = list(items)
    return "; ".join(items[:limit]) + ("; and %d more" % (len(items) - limit) if len(items) > limit else "")


def same_sex_couples(rows):
    """Two rows of this page linked as spouses and both recorded male, or both female."""
    by_id = {row_id(r): r for r in rows if not r.get("deleted")}
    out, seen = [], set()
    for row in by_id.values():
        for col in link_columns(row):
            other = by_id.get(now(row, col)) if col.startswith("spouse_") else None
            pair = frozenset((row_id(row), row_id(other))) if other else None
            if other and len(pair) == 2 and pair not in seen and now(row, "sex") in ("M", "F") \
                    and now(row, "sex") == now(other, "sex"):
                seen.add(pair)
                out.append((row, other))
    return out


def unplaced(rows):
    """Rows with no date and no family link, which nobody on the page points at."""
    live = [r for r in rows if not r.get("deleted")]
    named = {now(r, c) for r in live for c in link_columns(r)}
    return [r for r in live if not _dated(r) and not any(now(r, c) for c in link_columns(r))
            and row_id(r) not in named]


TWO_DIGIT = re.compile(r"(?:['’]\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2})$")


def review_changes(rows):
    """What review has changed on the page: [(row, what, by, confirmed)]."""
    out = []
    for row in rows:
        values, edits = cells(row)
        roles = row.get("editRoles") if isinstance(row.get("editRoles"), dict) else {}
        accepted = row.get("acceptedDeletions") if isinstance(row.get("acceptedDeletions"), dict) else {}
        if row.get("added"):
            out.append((row, "row added by hand", text_of(row.get("editorRole")), True))
            continue
        if row.get("deleted"):
            out.append((row, "row deleted", text_of(row.get("deletedRole") or row.get("editorRole")), ROW_KEY in accepted))
            continue
        for col, new in edits.items():
            old, new = text_of(values.get(col)), text_of(new)
            if new == old or hidden(col):
                continue
            by = text_of(roles.get(col) or row.get("editorRole"))
            if not new:
                out.append((row, "%s \"%s\" cleared" % (label(col), old), by, col in accepted))
            else:
                out.append((row, "%s %s\"%s\"" % (label(col), "\"%s\" changed to " % old if old else "set to ", new),
                            by, True))
    return out


def open_comments(rows):
    out = []
    for row in rows:
        for c in row.get("comments") or []:
            if isinstance(c, dict) and text_of(c.get("text")) and not c.get("resolved") and not c.get("deleted"):
                out.append((row, text_of(c["text"]), text_of(c.get("authorName") or c.get("byName") or c.get("author"))))
    return out


def page_findings(detail, report=None, earlier=None, also=()):
    """What the site flags on the open page, one entry for each kind of flag."""
    view, page = detail.get("view") or {}, detail.get("page")
    rows = page_rows(view)
    live = [r for r in rows if not r.get("deleted")]
    risk = detail.get("risk") or {}
    role = (detail.get("auth") or (None, None, None))[2]
    lead = role in ("lead", "admin")
    done = is_done(view, lead)
    found = []                                       # (kind, text, still waiting for the lead)

    dated = [(r, [text_of(i.get("text")) for i in r.get("dateIssues") or [] if isinstance(i, dict) and i.get("text")])
             for r in live]
    dated = [(r, texts) for r, texts in dated if texts]
    if dated or risk.get("dateInconsistent"):
        n = len(dated) or risk["dateInconsistent"]
        text = "%s dates that need checking" % plural(n, "record has", "records have")
        if dated:
            text += ": " + _listing("%s: %s%s" % (who(r), "; ".join(texts), " [%s]" % ", ".join(
                "%s \"%s\"" % (label(c), v) for c, v in _dated(r)[:4]) if _dated(r) else "")
                for r, texts in dated)
        found.append(("date", text + ".", False))

    aged = [(r, [text_of(i.get("text")) for i in r.get("generationIssues") or [] if isinstance(i, dict) and i.get("text")])
            for r in live]
    aged = [(r, texts) for r, texts in aged if texts]
    if aged or risk.get("generation"):
        n = len(aged) or risk["generation"]
        text = "%s linked to a parent or spouse who may be of another generation" % plural(n, "record is", "records are")
        if aged:
            text += ": " + _listing("%s: %s" % (who(r), "; ".join(texts)) for r, texts in aged)
        found.append(("generation", text + ".", False))

    couples = same_sex_couples(rows)
    if couples or risk.get("sameSexSpouse"):
        n = max(len(couples), risk.get("sameSexSpouse") or 0)
        text = "%s recorded with the same sex" % plural(n, "couple is", "couples are")
        if couples:
            text += ": " + _listing("%s and %s, both %s" % (who(a), who(b), {"M": "male", "F": "female"}[now(a, "sex")])
                                    for a, b in couples)
        found.append(("samesex", text + ".", False))

    if risk.get("twoDigitYear"):
        short = [(r, c, v) for r in live for c, v in _dated(r) if TWO_DIGIT.search(v)]
        text = "%s a two-digit year" % plural(risk["twoDigitYear"], "date has", "dates have")
        if short:
            text += ": " + _listing("%s: %s \"%s\"" % (who(r), label(c), v) for r, c, v in short)
        found.append(("twodigit", text + ".", False))

    if risk.get("frontMatter"):
        loose = unplaced(rows)
        text = ("%s before the book's family records begin, with no date and no family link — perhaps a donor, an "
                "author or someone thanked rather than one of the families"
                % plural(risk["frontMatter"], "person comes", "people come"))
        if loose:
            text += ": " + _listing((who(r) for r in loose), 12)
        found.append(("front", text + ".", False))

    said = open_comments(rows)
    if said:
        found.append(("comments", "%s not resolved: %s." % (plural(len(said), "comment"), _listing(
            "%s: \"%s\"%s" % (who(r), text[:300], " (%s)" % by if by else "") for r, text, by in said)), False))

    if lead:        # what the first reviewer changed is the lead's to check
        theirs = [c for c in review_changes(rows) if c[2] in ("reviewer", "")]
        if theirs:
            waiting = sum(1 for c in theirs if not c[3])
            found.append(("changes", "%s made in review%s: %s." % (
                plural(len(theirs), "change"), ", %d awaiting the lead" % waiting if waiting else "",
                _listing(("%s: %s%s" % (who(r), what, "" if ok else " (awaiting lead)") for r, what, by, ok in theirs), 12)),
                bool(waiting)))

    out = []
    for kind, text, waiting in found:
        title, about = KINDS[kind]
        marked = done and not waiting
        out.append({
            "key": "p%d:%s" % (page, kind), "kind": kind, "title": title, "text": text, "about": about,
            "okLabel": "", "pages": [page], "people": [], "columns": [], "modelReading": None,
            "marked": marked, "reviewer": False, "answeredBy": "", "answeredAt": "",
            "direct": True, "informational": False, "outside": False,
            "state": "the page is marked reviewed" if marked else "", "note": "", "needsFix": False, "on": str(page),
        })
    out.sort(key=lambda f: f["marked"])
    return out


def sub_line(detail, lead):
    """The line under the page number in the panel."""
    view = detail.get("view") or {}
    rows = page_rows(view)
    gone = sum(1 for r in rows if r.get("deleted"))
    added = sum(1 for r in rows if r.get("added"))
    bits = [plural(detail.get("count") or 0, "record")]
    if gone:
        bits.append("%d deleted" % gone)
    if added:
        bits.append("%d added" % added)
    if detail.get("source"):
        bits.append("as extracted, before any change")
    mine = is_done(view, lead)
    edited = view.get("leadEdited") if lead else view.get("edited")
    if lead and view.get("reviewerReviewed"):
        bits.append("reviewer: %s" % ("edited" if view.get("reviewerEdited", view.get("edited")) else "reviewed"))
    bits.append(("%sreview done ✓%s" % ("lead " if lead else "", " (edited)" if edited else "")) if mine
                else "not reviewed%s" % (" by the lead" if lead and view.get("reviewerReviewed") else ""))
    return " · ".join(bits)


def page_summary(opened, also=(), fresh=False):
    """What the panel shows for the open page."""
    book, key, token, role = opened["book"], opened["key"], opened["token"], opened["role"]
    detail = page_detail(book, key, token, role, as_shown=True)
    findings = page_findings(detail)
    page = detail["page"]
    return {
        "book": book, "bookTitle": rv.book_title(book, token, role), "key": detail["key"], "name": detail["name"],
        "count": detail["count"], "groups": 1, "sub": sub_line(detail, role in ("lead", "admin")),
        "pages": [page], "viewed": rv.SEEN.pages_since(book, opened.get("at") or 0),
        "findings": [dict({k: f[k] for k in ("key", "title", "text", "pages", "marked", "direct", "informational",
                                              "reviewer", "answeredBy", "okLabel", "outside", "state")}, morePages=[])
                     for f in findings],
        "at": opened.get("at"),
    }


# ------------------------------------------------------ what Claude is sent
def notes_text(notes):
    lines = []
    if notes:
        lines += ["NOTES FROM EARLIER QUESTIONS ABOUT THIS BOOK - your own, written from scans you read then. Later "
                  "lines are newer. The scans attached now outrank them; if one is wrong, say so:"]
        lines += ["- " + n for n in notes]
        lines.append("")
    lines.append("When these scans establish something that will help with OTHER pages of this book, end your answer "
                 "(this one or a later one in this conversation) with a section headed exactly \"%s\": at most %d "
                 "bullets of one or two lines, each either who a person is (full name, birth date, parents, spouse, "
                 "entry number) or a way this book is laid out or keeps being misread. Each bullet is read on its "
                 "own later, so name the person in full every time. Only what you read on the scans, and nothing "
                 "already in the notes above. Leave the section out when there is nothing new."
                 % (rv.NOTES_HEADING, rv.NOTES_PER_ANSWER))
    return "\n".join(lines)


def pages_line(page, pages_sent):
    """What was attached, and how the assistant can get more pages without
    the reviewer having to send them."""
    sent = ("PAGE SCANS attached above: %s. " % ", ".join("page %d" % p for p in pages_sent)
            if pages_sent else "No page scans were attached, so there is nothing yet to decide from: the records "
            "and the transcript do not show what the book prints. ")
    if page not in pages_sent:
        sent += ("The scan of page %d itself was not attached: ask for it before deciding anything about its "
                 "records. " % page)
    return sent + (
        "Page numbers are the site's own, the ones in its page list: a scan's place in the book, which usually "
        "differs from the number printed on the paper. An entry cut off at the bottom of a scan continues on the "
        "next number, and a family whose heading is not on this page usually starts on the one before. If a page "
        "you have not been sent would settle something (the heading that names a child's parents, the rest of an "
        "entry, the page a linked record is on), give a short provisional answer and end with a line of its own "
        "reading exactly \"NEED PAGES: \" and the page numbers, for example \"NEED PAGES: %d\". The app fetches "
        "them and sends them to you straight away; the reviewer does not have to do anything. Ask only for pages "
        "you need, at most %d at a time, and never for a page already attached."
        % (max(1, page - 1), rv.MAX_PAGES))


def by_text(role):
    return " by the %s" % role if role else ""


def row_lines(n, row, columns, order):
    """One row as the reviewer sees it: its cells, then what review did to it and what the site flags."""
    values, edits = cells(row)
    roles = row.get("editRoles") if isinstance(row.get("editRoles"), dict) else {}
    accepted = row.get("acceptedDeletions") if isinstance(row.get("acceptedDeletions"), dict) else {}
    names = [c for c in order if c in values or c in edits] + [c for c in list(values) + list(edits) if c not in order]
    shown, changed, done = [], [], set()
    for col in names:
        if col in done or hidden(col):
            continue
        done.add(col)
        old, new = text_of(values.get(col)), now(row, col)
        if new:
            shown.append("%s \"%s\"" % (label(col, columns), new))
        if col in edits and new != old and not row.get("added"):
            by = by_text(text_of(roles.get(col) or row.get("editorRole")))
            if not new:
                changed.append("%s \"%s\" was CLEARED in review%s (%s)" % (
                    label(col, columns), old, by, "deletion confirmed" if col in accepted else "awaiting lead"))
            else:
                changed.append("%s was CORRECTED in review%s; the machine read %s" % (
                    label(col, columns), by, "\"%s\"" % old if old else "nothing"))
    head = "%d. %s" % (n, row_id(row) or "(no id)")
    if row.get("added"):
        head += " [ROW ADDED BY HAND in review%s]" % by_text(text_of(row.get("editorRole")))
    if row.get("deleted"):
        head += " [ROW DELETED in review%s: %s]" % (
            by_text(text_of(row.get("deletedRole") or row.get("editorRole"))),
            "deletion confirmed" if ROW_KEY in accepted else "awaiting lead")
    lines = [head + " | " + " | ".join(shown) if shown else head + " | (every cell is empty)"]
    lines += ["   " + c for c in changed]
    for badge, key in (("⚑ date", "dateIssues"), ("⚑ generation", "generationIssues")):
        texts = [text_of(i.get("text")) for i in row.get(key) or [] if isinstance(i, dict) and i.get("text")]
        if texts:
            lines.append("   %s: %s" % (badge, "; ".join(texts)))
    for c in row.get("comments") or []:
        if isinstance(c, dict) and text_of(c.get("text")) and not c.get("deleted"):
            lines.append("   Comment%s%s: \"%s\"" % (
                " (%s)" % text_of(c.get("authorName") or c.get("byName")) if c.get("authorName") or c.get("byName") else "",
                ", resolved" if c.get("resolved") else "", text_of(c["text"])[:500]))
    return lines


def brief_row(row, columns):
    """A record on another page, in a few words: enough to tell whether a link points at the right person."""
    keep = ("name", "inferred_surname", "sex", "gen_number", "child_number", "birth_date", "death_date",
            "marriage_1_date", "spouse_1_id", "father_id", "mother_id")
    return " | ".join("%s \"%s\"" % (label(c, columns), now(row, c)) for c in keep if now(row, c)) or "(every cell is empty)"


def help_lines(columns, used):
    """The site's help for the columns in use on this page, as much as there is room for."""
    lines, size, seen = [], 0, set()
    for col in used:
        entry = columns.get(col)
        family = re.sub(r"_\d+_", "_N_", col)             # the four marriage slots share one explanation
        if not isinstance(entry, dict) or hidden(col) or entry.get("hidden") or family in seen:
            continue
        seen.add(family)
        said = " ".join(t for t in (clip(entry.get("definition"), 320), clip(entry.get("note"), 480)) if t)
        if not said:
            continue
        line = "- %s: %s" % (label(col, columns), said)
        if size + len(line) > HELP_CHARS:
            break
        lines.append(line)
        size += len(line)
    return lines


def flag_lines(findings, chosen):
    picked = [f for f in findings if f["key"] in chosen]
    others = [f for f in findings if f["key"] not in chosen]
    lines = []
    if picked:
        lines.append("WHAT THE SITE FLAGS on this page, which the reviewer is asking about:")
        for i, f in enumerate(picked, 1):
            lines.append("%d. [%s] %s" % (i, f["title"], f["text"]))
            if f["about"]:
                lines.append("   The site's words on this kind: %s" % f["about"])
            if f["marked"]:
                lines.append("   The page is already marked reviewed.")
        lines.append("")
    elif not findings:
        lines += ["The site flags nothing on this page.", ""]
    if others:
        lines.append("%s on this page (not ticked, for context): " % ("The site also flags" if picked else "The site flags")
                     + " | ".join("[%s] %s" % (f["title"], f["text"]) for f in others[:8]))
        lines.append("")
    return lines


def describe_page(summary, detail, findings, chosen, pages_sent, selection, question, inferred=(), notes=()):
    """The question about the open page, as text."""
    view, page = detail.get("view") or {}, detail.get("page")
    book, token, role = detail.get("auth") or (None, None, None)
    rows = page_rows(view)
    ready = bool(book and token)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        columns = pool.submit(column_help, book, token, role) if ready else None
        text = pool.submit(transcript, book, page, token, role) if ready else None
        others = pool.submit(linked, detail)
        record = rv.book_record(book, token, role) if ready else {}
        columns, text, others = columns.result() if columns else {}, text.result() if text else "", others.result()
    which = review_pass(record, role)
    lead = which == "lead"
    order = [c for c in view.get("columns") or [] if isinstance(c, str)]

    lines = ["Book: %s" % summary["bookTitle"]]
    lines.append({"first": "Extraction review, FIRST PASS: the reviewer corrects the records of the pages they "
                           "sample and marks each \"✓ Page review done\"; a cleared value or a deleted row then "
                           "waits for the lead.",
                  "lead": "Extraction review, LEAD PASS: the reviewer is the lead, who re-reviews pages and "
                          "confirms or undoes the first reviewer's changes."}.get(which, "Extraction review."))
    if record.get("stage") and record["stage"] != "extraction":
        lines.append("The book has moved on from extraction review (its stage is now \"%s\"), so this page may be "
                     "open only to look at." % record["stage"])
    kind = text_of(record.get("extractor"))
    if kind:
        lines.append("How the book was read: \"%s\"%s." % (kind, {
            "structured": ", the reading for books that print a reference number beside each person",
            "catch-all": ", the reading for narrative text and forms"}.get(kind, "")))
    live = [r for r in rows if not r.get("deleted")]
    state = "ticked" if is_done(view, lead) else "not ticked"
    if view.get("reviewedBy"):
        state += "; the page was marked reviewed by %s%s" % (view["reviewedBy"], " and edited" if view.get("edited") else "")
    lines += ["", "PAGE OPEN ON THE SITE: page %d, %s. \"✓ Page review done\" is %s." % (
        page, plural(len(live), "record"), state)]
    if detail.get("source"):
        lines.append("The reviewer has the site's read-only \"Extracted\" view open: the records as the machine "
                     "first made them, before any later step or correction. Nothing can be changed in that view.")
    lines += ["", "RECORDS THE MACHINE MADE FROM THIS PAGE, in the site's order. First the Record ID, then each "
                  "filled cell under the column name the site shows. Empty cells are left out. Father, Mother and "
                  "Spouse cells hold the Record ID of another row:"]
    for n, row in enumerate(rows[:MAX_ROWS], 1):
        lines += row_lines(n, row, columns, order)
    if len(rows) > MAX_ROWS:
        lines.append("... and %d more rows on this page, not written out here." % (len(rows) - MAX_ROWS))
    if not rows:
        lines.append("(No records were made from this page.)")
    if others:
        lines += ["", "RECORDS ON OTHER PAGES that rows above point at, as the machine read them there (in brief):"]
        for where, row in others:
            lines.append("- %s, page %d: %s" % (row_id(row), where, "not found among that page's records"
                                                if row.get("missing") else brief_row(row, columns)))
    lines.append("")
    lines += flag_lines(findings, chosen)
    if text:
        lines += ["THE MACHINE'S TRANSCRIPT of page %d, which the records were made from. It is a reading of the "
                  "scan and can be wrong; use it to find your place, not as proof:" % page,
                  text[:OCR_CHARS] + (" [cut short here]" if len(text) > OCR_CHARS else ""), ""]
    used = [c for c in order if any(now(r, c) for r in rows)]
    helped = help_lines(columns, used)
    if helped:
        lines += ["THE SITE'S OWN HELP for the columns in use on this page (it is written for this kind of book):"]
        lines += helped + [""]
    lines.append(pages_line(page, pages_sent))
    if selection:
        lines += ["", "The reviewer highlighted this on screen: \"%s\"" % selection.strip()[:2000]]
    lines += ["", notes_text(notes)]
    picked = [f for f in findings if f["key"] in chosen]
    if not question.strip() and len(picked) == 1:
        question = ("The site flags this on page %d. Read the scan and tell me whether the records are right as "
                    "they stand, or exactly what to change." % page)
    lines += ["", "REVIEWER'S QUESTION: " + (question.strip() or (
        "Check page %d against its scan. Is every row a person this page names, is anyone on the page missing, and "
        "are the names, sexes, dates, places and the links to parents and spouses what the page prints? Tell me "
        "exactly what to change%s, and whether I can press \"✓ Page review done\"."
        % (page, ", what to do about each flag" if picked else "")))]
    return "\n".join(lines)


# ----------------------------------------------------------------- set up
def install():
    """Point the review window's program at extraction review. Everything it does
    stays as it is; only what it follows, says and where it keeps things changes."""
    rv.PORT = PORT
    rv.AUTO_REVIEW = False            # auto review is the merge review window's alone
    rv.APP_NAME = "booktotree-extract"
    rv.DATA_DIR, rv.LOCAL_DIR = DATA_DIR, LOCAL_DIR
    rv.SETTINGS_JSON = os.path.join(DATA_DIR, "settings.json")
    rv.INSTRUCTIONS_TXT = os.path.join(DATA_DIR, "instructions.txt")
    rv.HISTORY_JSONL = os.path.join(DATA_DIR, "answers.jsonl")
    rv.NOTES_DIR = os.path.join(REVIEW_DATA, "book_notes")          # one set of notes per book, for every window
    rv.scans_dir = lambda: os.path.join(REVIEW_LOCAL, "scans")      # and one copy of each page scan
    rv.DEFAULT_INSTRUCTIONS = INSTRUCTIONS
    rv.WORDS.update(WORDS)
    rv.UI_WORDS = UI_WORDS
    rv.SEEN = PageSeen()
    rv.bucket_detail = page_detail
    rv.bucket_findings = page_findings
    rv.bucket_summary = page_summary
    rv.describe_bucket = describe_page
    rv.notes_text = notes_text
    rv.inferred_parents = lambda detail, report=None: []            # a page has rows, not a tree
    rv.reviewer_answers = lambda report, record, role: {}           # and its flags carry no answers
    rv.tree_check = lambda book, token, role, fresh=False: {}       # they are read with the page, not from a report


install()


def first_run():
    """Start with the assistant and model chosen in the review window."""
    theirs = os.path.join(REVIEW_DATA, "settings.json")
    if not os.path.exists(rv.SETTINGS_JSON) and os.path.isfile(theirs):
        try:
            os.makedirs(rv.DATA_DIR, exist_ok=True)
            shutil.copyfile(theirs, rv.SETTINGS_JSON)
        except OSError as e:
            rv.log("settings not copied: %s" % e)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--port" not in argv:
        argv += ["--port", str(PORT)]
    first_run()
    return rv.main(argv)


if __name__ == "__main__":
    sys.exit(main())
