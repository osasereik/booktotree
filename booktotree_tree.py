"""booktotree tree review: the Review Console's tree review, with Claude beside it.

Tree review is the last check of a book before its family tree is published.
It goes person by person: you open a person on the site, compare their facts,
parents, spouses and children with the pages, answer the warnings on them and
mark them "Person review done". This window shows the real site on the left
and a panel on the right that follows the person you have open: their
warnings, their pages, and an Ask button that sends the person, the warnings
you tick and the page scans to Claude (or Gemini) for a plain answer on what
to press.

It is the review window (booktotree_review.py) looking at a person where
that one looks at a bucket. The pass-through, the panel, the conversation
with the assistant, the saved page scans and the notes kept for each book are
that program's own; this file adds what a person looks like. The same rules
hold here:

- Everything the site sends and receives passes through exactly as it is.
- The panel only reads from the site (GET). It cannot claim, answer, join,
  split, approve or change anything: you press the site's buttons yourself.

Kept apart from the review window: its own address (port 47652), its own
window and sign-in, its own settings, instructions and earlier answers
(tree_assistant/, git-ignored). Shared with it: the page scans already
downloaded and the notes about each book.

Start it with booktotree_tree.bat, or:  pythonw booktotree_tree.py
"""
import concurrent.futures
import json
import os
import re
import shutil
import sys
import urllib.parse

import booktotree_review as rv

PORT = 47652
DATA_DIR = os.path.join(rv.HERE, "tree_assistant")      # settings, instructions, earlier answers (git-ignored)
LOCAL_DIR = os.path.join(rv.LOCAL_BASE, "booktotree-tree")   # the window's own browser profile
REVIEW_DATA, REVIEW_LOCAL = rv.DATA_DIR, rv.LOCAL_DIR   # the review window's folders: scans and book notes are shared
ROW_PAGES = 4        # pages whose records are read for one question
MAX_RELATIVES = 40   # relatives listed in full in one question

_site_report = rv.tree_check            # the book's whole warning report: read only when a clicked warning needs it
_site_findings = rv.bucket_findings


# --------------------------------------------------- what Claude is told
def _borrowed(start, end):
    """A section of the review window's instructions that holds here too."""
    text = rv.DEFAULT_INSTRUCTIONS
    a, b = text.find(start), text.find(end)
    return text[a:b].strip() + "\n" if 0 <= a < b else ""


INSTRUCTIONS = """\
You are helping a reviewer with the tree review of a genealogy book in the \
book-to-tree Review Console. The reviewer is not a genealogist. They read your \
answer in a narrow panel beside the site and then click the site's buttons, so \
they need to know which button to press and why, in plain words.

HOW THE REVIEW WORKS
A machine read every scanned page and made one record for each mention of a \
person. Merge review then joined the records that are one person. The tree is \
the result: each person with their facts, parents, brothers and sisters, \
spouses and children, as it will be sent to FamilySearch. Tree review is the \
last check before that. It goes person by person: the reviewer opens a person, \
compares what the tree says about them with the pages, answers the warnings \
on them, and marks them "Person review done".
There are two passes. A reviewer does the first pass and approves or rejects \
the tree. A lead then checks that reviewer's decisions and gives the final \
verdict. The question says which pass this is.
The machine's reading is often wrong, so the scans are the authority. Now and \
then the book itself is wrong.
Work from the page images, always. The person's facts, family and records, an \
"earlier machine reading" and any text copied from the screen are the \
machine's output: use them to find where to look, never as proof of what the \
book says. Quote only what you can read in an image you were sent. If the \
image you need was not sent, ask for that page instead of deciding from the \
text.

WHAT IS ON A PERSON'S PAGE (use these words)
- Under the name, "From N records", each with its page. "split off…" beside a \
record makes that record a person of its own; "split all…" does it for every \
other record.
- "Facts": each date and place as printed, "Sent to FamilySearch" when what \
is sent differs, and the source pages. "Not published" marks a value that is \
held back.
- "Parents" (Family 1 and Family 2 when two sets are recorded), "Brothers and \
sisters", "Spouses and children", "Children with no other parent recorded", \
and "Named in this person's records, left out of the tree".
- Beside a relative: "Change X's father…", "Not X's father: remove…", "Not \
X's spouse: remove the marriage…", "Not X's child: remove…", "Split & join…" \
(takes them out of this family and joins them into another person) and "Same \
person as…" (the relative is someone recorded twice). "Add father…" and "Add \
mother…" appear when one is missing, and "Same parents as Family 1 — join…" \
when the same parents are recorded twice.
- A parent the tree inferred, which no record states, carries "✓ The book \
supports this" and "✗ Not their father" (or mother).
- "Same person elsewhere?" lists people in the book who may be this same \
person, each with "Same person — join…", and a search box for one not listed.
- "Leave out of the tree…" is for someone who is not one of this family's.
- A source page number opens the scan with the records read off it. On the \
lead pass those records can be corrected there.
- Every warning has an OK button. The question gives its exact label, such as \
"This is correct" or "Two different people", and the label is what pressing \
it records. On the first pass the other answer is "Needs a fix…", which takes \
a note for the lead.
- "Person review done" marks the person reviewed. "Add a note…" leaves a note \
on them.
- For the whole book the first-pass reviewer presses "Approve" or "Reject & \
send back…". The lead has "Return to reviewer…", Reject and Approve.

WHO CHANGES WHAT
Changing the tree itself (split off, join, change or remove a parent, spouse \
or child, leave out, correct a page's records) is the lead's work. On the \
first pass a real mistake is answered "Needs a fix…" with a note that tells \
the lead exactly what to change; with no warning to hang it on, "Add a note…" \
does the same. If the reviewer's own screen shows a control, they may use it. \
So when you recommend a change, name the control, and for a first-pass \
reviewer also give the one-sentence note to paste.
A wrong join cannot be undone. Recommend a join only when the pages show one \
person; when in doubt, don't join.

CHECKING A PERSON
Read the scans before the tree. Find the person's own entry, the family list \
of their parents, and their own family list if they have one. Then check:
1. Is every record here this person? A record from a page where someone else \
of the same name appears (a parent, a child, a cousin, a namesake) is the \
usual mistake, and its dates, spouse or children then sit on the wrong \
person. Such a record is split off.
2. The facts: each date and place against the print. Say which value the page \
does not print, or prints differently.
3. Parents: the family list the person sits under names them. Two sets of \
parents usually mean a namesake's record was joined in, or a bracketed line \
of ancestors was read as a parent.
4. Spouses and children: count the book's "married (1) ... (2)" and the \
children it lists under this person. A namesake's spouse or child, a person \
named only as the source of information, and one child listed under two \
spellings are the usual mistakes.
5. Possible duplicates: someone with the same parents, spouse or dates on \
another page is often this person written up twice.
Then decide, for each warning, which of these it is:
1. The machine misread or mislinked something. Say exactly which record, \
value, parent, spouse or child to change, and with which control.
2. The pages print it just as the tree shows, and it can happen (an adoption, \
a remarriage, a premature birth, many marriages). Then the OK button is \
right. Quote the line that explains it when there is one.
3. The book itself is wrong or contradicts itself (a misprint). Do not supply \
a value the page does not print. Say what the page prints and that the error \
is the book's. If the page points strongly to the right value, say so and \
call it an inference.
Never recommend the OK button for something that cannot be true, or when its \
label would record the wrong reading (for example "Two different people" when \
the pages show one child listed twice).
Never guess what a page says. If the page that would settle it was not \
attached or cannot be read, name the page number to send and what to look for \
on it, and mark anything you say meanwhile as provisional.
With no warning and nothing wrong, say so in one line: the person matches the \
pages and "Person review done" is right.

ON THE LEAD PASS
The first reviewer's answers are what the lead is there to check. For each \
answer the question marks as the earlier reviewer's, say whether the scans \
bear it out. A "Needs a fix" note is a request to the lead: say whether the \
fix it asks for is right, and which control makes it.

""" + _borrowed("MISREADINGS THAT COME UP AGAIN AND AGAIN", "DECIDING EACH KIND OF WARNING") + """
HOW TO WRITE THE ANSWER
- First line: the verdict and the button, for example "These two are one \
person. Don't press Two different people; join them." If the reviewer must \
not press the OK button, say so here.
- Then "What the pages show": one bullet per page. Call a scan by the site's \
page number and add the printed page number when you can see it, as in \
"Page 65 (book p. 114)". Quote names, entry numbers and dates as printed.
- Then "What went wrong", one or two sentences, only when something is wrong.
- Then "What to do": numbered steps, each naming the person or record (by its \
id and page), the control and the value to choose. For a first-pass reviewer, \
the note to paste goes here in quotation marks.
- Mention another person, or a pattern likely to come up again, only when it \
will save the reviewer work.
- Plain words and short sentences. A small table is fine for comparing people \
or listing children. No preamble and no closing offer.
- Say when you are not sure and what would settle it. If an earlier answer or \
note of yours turns out wrong, say so plainly and give the correction.
"""

WORDS = {"reading": "Reading the person", "check": "Check this person",
         "moved": "The person open on the site changed. Check the panel and ask again.",
         "window": "tree review window"}
UI_WORDS = {
    "none": "No person open",
    "askAbout": "Ask about this person",
    "about": " about this person",
    "reading": "Reading the person…",
    "openOne": "open a person in a tree review and they appear here with their warnings and pages.",
    "noWarnings": "No warnings on this person",
    "openedHere": "you opened it while on this person",
    "outside": "clicked on the site, raised on someone else",
    "past": "Earlier answers for this person",
    "onlySees": "will only see what the tree says.",
    "one": "Person",
    "scansKept": "for any person, and in the review window too",
    "notesWhen": "when the pages settle who someone is",
    "restart": "booktotree tree review",
    "title": "book·to·tree Tree review + Claude",
    "titles": {
        "btn-history": "Earlier answers: everything Claude has told you, newest first, for every person",
        "btn-lookup": "Open a second window of the Review Console to look something up. The person here stays "
                      "open. The second window asks you to sign in the first time.",
    },
    "sent": "Claude answers through the Claude Code sign-in on this computer; Gemini answers through Google's "
            "Antigravity program and the Google account signed in there. Whichever you choose is sent the open "
            "person's facts, family and warnings, the page scans you tick, and any further pages it asks for. "
            "The panel only reads from the Review Console; it cannot change anything there.",
}


# ---------------------------------------------------------- small helpers
def plain_name(name):
    """A person's name as the site shows it."""
    if isinstance(name, str):
        return name.strip()
    if not isinstance(name, dict):
        return ""
    return " ".join(str(name[k]).strip() for k in ("given", "surname", "suffix") if name.get(k) and str(name[k]).strip())


def full_name(name):
    """The name with what else the tree holds about it, for the assistant."""
    out = plain_name(name)
    if isinstance(name, dict):
        extra = ['"%s"' % name["nickname"]] if name.get("nickname") else []
        if name.get("married"):
            extra.append("married name %s" % name["married"])
        if extra:
            out = "%s (%s)" % (out or "?", ", ".join(extra))
    return out or "(no name)"


def years_text(years):
    if isinstance(years, dict):
        born, died = years.get("born"), years.get("died")
        if born or died:
            return "%s–%s" % (born or "", died or "")
        return ""
    return str(years or "").strip()


def int_pages(values):
    out = []
    for p in values or []:
        if isinstance(p, int) and not isinstance(p, bool) and p > 0 and p not in out:
            out.append(p)
    return out


def pages_text(values, limit=14):
    pages = int_pages(values)
    if not pages:
        return ""
    shown = ", ".join(str(p) for p in pages[:limit])
    return "p. %s%s" % (shown, " and %d more" % (len(pages) - limit) if len(pages) > limit else "")


def brief(node, tag=""):
    """One relative on one line: who, their id, sex, years and pages."""
    if not isinstance(node, dict):
        return "?"
    bits = [str(node.get("id") or "no id")]
    if node.get("sex") in ("M", "F"):
        bits.append(node["sex"])
    if years_text(node.get("years")):
        bits.append(years_text(node.get("years")))
    if pages_text(node.get("pages"), 8):
        bits.append(pages_text(node.get("pages"), 8))
    if tag:
        bits.append(tag)
    if node.get("half"):
        bits.append("same %s only" % node["half"])
    if node.get("placeholder"):
        bits.append("no record of their own")
    if node.get("inferred"):
        bits.append("an inferred link")
    if node.get("sexDisagrees"):
        bits.append("the records disagree on their sex")
    if isinstance(node.get("warnings"), int) and node["warnings"] > 0:
        bits.append("%d open warning%s" % (node["warnings"], "" if node["warnings"] == 1 else "s"))
    return "%s (%s)" % (full_name(node.get("name")), ", ".join(bits))


def brief_list(nodes, room):
    """Relatives one after another, as many as there is room for."""
    nodes = [n for n in nodes or [] if isinstance(n, dict)]
    shown = nodes[:max(0, room[0])]
    room[0] -= len(shown)
    out = "; ".join(brief(n) for n in shown)
    if len(nodes) > len(shown):
        out += "%s%d more not listed" % ("; and " if shown else "", len(nodes) - len(shown))
    return out


def event_text(event):
    """A date and place as the tree holds them: printed, and sent when that differs."""
    if not isinstance(event, dict):
        return ""
    date = event.get("date") if isinstance(event.get("date"), dict) else {}
    place = event.get("place") if isinstance(event.get("place"), dict) else {}
    bits = []
    if date.get("printed"):
        text = 'printed "%s"' % date["printed"]
        if date.get("sent") and date["sent"] != date["printed"]:
            text += ', sent as "%s"' % date["sent"]
        if date.get("published") is False:
            text += " (not published)"
        bits.append(text)
    if place.get("printed"):
        text = 'place printed "%s"' % place["printed"]
        if place.get("standard") and place["standard"] != place["printed"]:
            text += ', FamilySearch place "%s"' % place["standard"]
        bits.append(text)
    if event.get("age") not in (None, ""):
        bits.append("age %s" % event["age"])
    if event.get("livingDeath"):
        bits.append("not a death: the book says living")
    if event.get("refused"):
        bits.append("FamilySearch refuses this type")
    if pages_text(event.get("pages")):
        bits.append("source " + pages_text(event.get("pages")))
    return "; ".join(bits)


def fact_label(fact):
    return str(fact.get("uploadsAs") or fact.get("type") or fact.get("tag") or fact.get("word") or "Fact")


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def slim(value):
    """The same data without its empty parts."""
    if isinstance(value, dict):
        out = {k: slim(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in ("", None, [], {}, False)}
    if isinstance(value, list):
        return [slim(v) for v in value]
    return value


# -------------------------------------------- what the window is looking at
PERSON_CALL = re.compile(r"/api/books/([^/]+)/tree/people/([^/]+)$")
PERSON_PAGE = re.compile(r"/review/([^/]+)/tree/([^/]+)(?:/family)?/?$")


class TreeSeen(rv.Seen):
    """Follows the person open in the tree review. The site reads a person
    when their page opens, and also when you click a relative's warning sign
    on someone else's page; the page's own address tells the two apart."""

    def __init__(self):
        super().__init__()
        self.others = []         # [(book, person)] relatives read while another person's page was open

    def note_request(self, method, path, headers):
        super().note_request(method, path, headers)     # the sign-in, the book and the pages opened
        m = PERSON_CALL.match(urllib.parse.urlsplit(path).path)
        if not m or method != "GET":
            return None
        book, person = urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))
        page = PERSON_PAGE.match(urllib.parse.urlsplit(headers.get("Referer") or "").path)
        with rv._lock:
            if not self.token:
                return None
            if page and (urllib.parse.unquote(page.group(1)), urllib.parse.unquote(page.group(2))) != (book, person):
                self.others = [o for o in self.others if o != (book, person)][-7:] + [(book, person)]
                return None                 # a relative's warnings, read on the open person's page
            return {"book": book, "key": person, "token": self.token, "role": self.role}

    def relatives(self, book):
        with rv._lock:
            return [p for b, p in reversed(self.others) if b == book]


# ------------------------------------------------- reading from the site
def person_view(book, person, token, role):
    """What the site shows on a person's tree review page."""
    data = rv.site_get("/api/books/%s/tree/people/%s" % (rv.q(book), rv.q(person)), token, role)
    return data if isinstance(data, dict) else {}


def elsewhere(book, person, token, role):
    """The people the site lists under "Same person elsewhere?", or None."""
    def load():
        return rv.site_get("/api/books/%s/tree/people/%s/elsewhere" % (rv.q(book), rv.q(person)), token, role) or {}
    try:
        return rv.cached(("elsewhere", book, person), 60, load)
    except rv.SiteError as e:
        rv.log("possible duplicates not read: %s" % e)
        return None


def page_rows(book, page, person, token, role):
    """The records the machine read off one page, for the lines that are this person's."""
    def load():
        data = rv.site_get("/api/books/%s/tree/pages/%d/records?person=%s" % (rv.q(book), page, rv.q(person)),
                           token, role, timeout=40) or {}
        return data.get("rows") if isinstance(data.get("rows"), list) else []
    try:
        return rv.cached(("rows", book, page), 120, load)
    except rv.SiteError as e:
        rv.log("records of page %d not read: %s" % (page, e))
        return []


def own_rows(detail, pages):
    """This person's own records on the pages being read, as the machine read them."""
    book, token, role = detail.get("auth") or (None, None, None)
    person = (detail.get("view") or {}).get("person") or {}
    ids = {r.get("id") for r in person.get("records") or [] if isinstance(r, dict)}
    on = {r.get("page") for r in person.get("records") or [] if isinstance(r, dict)}
    wanted = [p for p in pages if p in on][:ROW_PAGES]
    if not (book and token and wanted and ids):
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        read = list(pool.map(lambda p: page_rows(book, p, detail["key"], token, role), wanted))
    out = []
    for page, rows in zip(wanted, read):
        for row in rows:
            if not isinstance(row, dict) or row.get("id") not in ids or row.get("deleted"):
                continue
            values = {k: v for k, v in (row.get("values") or {}).items()
                      if v not in ("", None) and k not in ("image", "id", "source_images") and not k.endswith("_std")}
            item = {"record": row.get("id"), "page": page, "read": values}
            if row.get("edits"):
                item["corrected"] = row["edits"]
            out.append(item)
    return out


def names_in(view):
    """{id: {"name", "pages"}} for everyone the person's page names."""
    out = {}

    def add(node):
        if isinstance(node, dict) and node.get("id") and node["id"] not in out:
            out[node["id"]] = {"name": plain_name(node.get("name")), "pages": int_pages(node.get("pages"))}
    person = view.get("person") or {}
    add(person)
    for family in view.get("parentFamilies") or []:
        if isinstance(family, dict):
            add(family.get("father"))
            add(family.get("mother"))
            for sibling in family.get("siblings") or []:
                add(sibling)
    for couple in view.get("couples") or []:
        if isinstance(couple, dict):
            add(couple.get("person"))
            for child in couple.get("children") or []:
                add(child)
    for child in view.get("otherChildren") or []:
        add(child)
    named = view.get("warningPeople")
    for key, other in (named.items() if isinstance(named, dict) else []):
        if isinstance(other, dict) and key not in out:
            out[key] = {"name": plain_name(other.get("name")), "pages": int_pages(other.get("pages"))}
    return out


def tree_pass(record, role):
    """Which pass the book's tree review is in: "first", "lead" or ""."""
    tree = record.get("tree") if isinstance(record.get("tree"), dict) else {}
    status = tree.get("status")
    if status in ("not_started", "first_pass", "returned"):
        return "first"
    if status in ("awaiting_lead", "lead_pass", "fixing"):
        return "lead"
    return {"reviewer": "first", "lead": "lead"}.get(role, "")


def my_names(record):
    """The ids and names the lead holding this tree review goes by."""
    tree = record.get("tree") if isinstance(record.get("tree"), dict) else {}
    lock = record.get("lock") if isinstance(record.get("lock"), dict) else {}
    mine = {tree.get("leadId"), tree.get("leadName")}
    if lock.get("heldByRole") == "lead" or record.get("lockStage") == "tree":
        mine |= {lock.get("heldById"), lock.get("heldByName")}
    return mine - {None, ""}


def person_detail(book, key, token, role):
    """The open person, in the shape the review window keeps a bucket in."""
    view = person_view(book, key, token, role)
    person = view.get("person") if isinstance(view.get("person"), dict) else {}
    view["person"] = person
    names = [{"name": n["name"]} for n in names_in(view).values() if n["name"]]     # to pick the book notes by
    return {"key": key, "name": plain_name(person.get("name")) or key,
            "count": len(person.get("records") or []), "records": names[:60],
            "view": view, "auth": (book, token, role)}


def finding(warning, person, names, role, mine):
    """One of the site's warnings on a person, as the panel and the question use it."""
    answer = warning.get("answer") if isinstance(warning.get("answer"), dict) else None
    kind = (answer or {}).get("kind")
    needs_fix = kind in ("needsFix", "needs-fix")
    theirs = bool(answer) and role == "lead" and not ({answer.get("by"), answer.get("byName")} & mine)
    who = str((answer or {}).get("byName") or (answer or {}).get("by") or "")
    people = [p for p in warning.get("people") or [] if isinstance(p, str)]
    on = [p for p in warning.get("fix") or [] if isinstance(p, str)] or people[:1]
    state = ""
    if needs_fix:
        state = "Needs a fix%s%s" % (" (%s)" % who if who else "", ": " + str(answer["note"]) if answer.get("note") else "")
    elif kind == "notOk":
        state = "Not ok, publish anyway%s" % (" (%s)" % who if who else "")
    return {
        "key": warning.get("key"),
        "title": warning.get("title") or warning.get("check") or "Warning",
        "text": warning.get("text") or "",
        "about": warning.get("about") or "",
        "okLabel": warning.get("okLabel") or "",
        "pages": int_pages(warning.get("pages")),
        "people": [{"id": p, "name": (names.get(p) or {}).get("name") or "",
                    "pages": (names.get(p) or {}).get("pages") or [], "bucket": ""} for p in people],
        "columns": warning.get("columns") or [],
        "modelReading": warning.get("modelReading"),
        # a lead acts on the first reviewer's "Needs a fix", so for the lead it is still open
        "marked": bool(answer) and not (needs_fix and theirs),
        "reviewer": theirs and kind == "correct",
        "answeredBy": who, "answeredAt": str((answer or {}).get("at") or ""),
        "direct": person in on,
        "informational": warning.get("blocks") is False,
        "outside": False,
        "state": state,
        "note": str((answer or {}).get("note") or ""),
        "needsFix": needs_fix,
        "on": person,
    }


def person_findings(detail, report=None, earlier=None, also=()):
    """The warnings on the open person: open ones first, then the first
    reviewer's answers (for a lead), then the rest. `also` names warnings
    clicked on the site that belong to someone else, usually a relative whose
    warning sign was clicked on this page; they are listed as well."""
    view = detail.get("view") or {}
    person = (view.get("person") or {}).get("id") or detail.get("key")
    book, token, role = detail.get("auth") or (None, None, None)
    mine = my_names(rv.book_record(book, token, role)) if (role == "lead" and book and token) else set()
    out = [finding(w, person, names_in(view), role, mine)
           for w in (view.get("person") or {}).get("warnings") or [] if isinstance(w, dict) and w.get("key")]
    wanted = {k for k in also or () if isinstance(k, str)} - {f["key"] for f in out}
    if wanted and book and token:
        for other in rv.SEEN.relatives(book)[:4] if isinstance(rv.SEEN, TreeSeen) else []:
            try:
                theirs = rv.cached(("person", book, other), 20, lambda: person_view(book, other, token, role))
            except rv.SiteError:
                continue
            for w in (theirs.get("person") or {}).get("warnings") or []:
                if isinstance(w, dict) and w.get("key") in wanted:
                    wanted.discard(w["key"])
                    out.append(dict(finding(w, other, names_in(theirs), role, mine), outside=True, direct=False))
            if not wanted:
                break
    if wanted and book and token:           # not on anyone read lately: look in the book's whole report
        for f in _site_findings({"records": []}, _site_report(book, token, role), {}, wanted):
            out.append(dict(f, state="", note="", needsFix=False, on=""))
    out.sort(key=lambda f: (0 if not f["marked"] else 1 if f["reviewer"] else 2, f["informational"],
                            not f["direct"], f["outside"]))
    return out


def sub_line(view):
    """The line under the person's name in the panel."""
    person = view.get("person") or {}
    families = [f for f in view.get("parentFamilies") or [] if isinstance(f, dict)]
    couples = [c for c in view.get("couples") or [] if isinstance(c, dict)]
    parents = sum(1 for f in families for k in ("father", "mother") if f.get(k))
    children = sum(len(c.get("children") or []) for c in couples) + len(view.get("otherChildren") or [])
    records = len(person.get("records") or [])
    bits = [{"M": "Male", "F": "Female"}.get(person.get("sex"), ""), years_text(person.get("years")),
            "%d record%s" % (records, "" if records == 1 else "s"),
            "%d parent%s, %d spouse%s, %d child%s" % (parents, "" if parents == 1 else "s", len(couples),
                                                      "" if len(couples) == 1 else "s", children,
                                                      "" if children == 1 else "ren")]
    if (person.get("reviewed") or {}).get("treePass") if isinstance(person.get("reviewed"), dict) else False:
        bits.append("review done ✓")
    return " · ".join(b for b in bits if b)


def person_summary(opened, also=(), fresh=False):
    """What the panel shows for the open person."""
    book, key, token, role = opened["book"], opened["key"], opened["token"], opened["role"]
    detail = person_detail(book, key, token, role)
    findings = person_findings(detail, None, None, also)
    view = detail["view"]
    person = view["person"]
    pages = sorted(int_pages(person.get("pages")) or
                   int_pages(r.get("page") for r in person.get("records") or [] if isinstance(r, dict)))
    return {
        "book": book, "bookTitle": (view.get("book") or {}).get("title") or rv.book_title(book, token, role),
        "key": key, "name": detail["name"], "count": detail["count"], "groups": 1, "sub": sub_line(view),
        "pages": pages, "viewed": rv.SEEN.pages_since(book, opened.get("at") or 0),
        "findings": [dict({k: f[k] for k in ("key", "title", "text", "pages", "marked", "direct", "informational",
                                              "reviewer", "answeredBy", "okLabel", "outside", "state")},
                          morePages=rv.finding_pages(f, () if f["outside"] else pages)[len(f["pages"]):])
                     for f in findings],
        "at": opened.get("at"),
    }


def inferred_parents(detail, report=None):
    """Parents the tree worked out for the open person, which no record states."""
    out = []
    for family in (detail.get("view") or {}).get("parentFamilies") or []:
        for slot in ("father", "mother"):
            parent = family.get(slot) if isinstance(family, dict) else None
            if isinstance(parent, dict) and parent.get("inferred"):
                out.append({"role": slot, "parent": parent.get("id"), "parentName": plain_name(parent.get("name"))})
    return out


# ------------------------------------------------------ what Claude is sent
def notes_text(notes):
    lines = []
    if notes:
        lines += ["NOTES FROM EARLIER QUESTIONS ABOUT THIS BOOK - your own, written from scans you read then. Later "
                  "lines are newer. The scans attached now outrank them; if one is wrong, say so:"]
        lines += ["- " + n for n in notes]
        lines.append("")
    lines.append("When these scans establish something that will help with OTHER people of this book, end your answer "
                 "(this one or a later one in this conversation) with a section headed exactly \"%s\": at most %d "
                 "bullets of one or two lines, each either who a person is (full name, birth date, parents, spouse, "
                 "entry number) or a way this book keeps being misread. Each bullet is read on its own later, so "
                 "name the person in full every time. Only what you read on the scans, and nothing already in the "
                 "notes above. Leave the section out when there is nothing new."
                 % (rv.NOTES_HEADING, rv.NOTES_PER_ANSWER))
    return "\n".join(lines)


def family_lines(view, who):
    room = [MAX_RELATIVES]
    lines = []
    families = [f for f in view.get("parentFamilies") or [] if isinstance(f, dict)]
    lines.append("PARENTS%s:" % (" - TWO SETS are recorded, and the tree publishes both" if len(families) > 1 else ""))
    if not families:
        lines.append("- No parents are recorded.")
    for n, family in enumerate(families, 1):
        head = "- Family %d: " % n if len(families) > 1 else "- "
        parents = ["%s %s" % (slot, brief(family[slot])) for slot in ("father", "mother") if family.get(slot)]
        lines.append(head + ("; ".join(parents) or "no parent named"))
        siblings = [s for s in family.get("siblings") or [] if isinstance(s, dict)]
        if siblings:
            lines.append("  Brothers and sisters (%d): %s" % (len(siblings), brief_list(siblings, room)))
    couples = [c for c in view.get("couples") or [] if isinstance(c, dict)]
    lines += ["", "SPOUSES AND CHILDREN:"]
    if not couples:
        lines.append("- No spouse or partner is recorded.")
    for couple in couples:
        partner = "Partner, named together as parents" if couple.get("kind") == "parents" else "Spouse"
        lines.append("- %s: %s" % (partner, brief(couple.get("person"))))
        if event_text(couple.get("marriage")):
            lines.append("  Married: %s" % event_text(couple.get("marriage")))
        if event_text(couple.get("ownRecordSays")):
            lines.append("  %s's own record says: %s" % (who, event_text(couple.get("ownRecordSays"))))
        children = [c for c in couple.get("children") or [] if isinstance(c, dict)]
        lines.append("  Children (%d): %s" % (len(children), brief_list(children, room)) if children
                     else "  No children recorded with them.")
    others = [c for c in view.get("otherChildren") or [] if isinstance(c, dict)]
    if others:
        lines.append("- Children with no other parent recorded (%d): %s" % (len(others), brief_list(others, room)))
    left = [p for p in view.get("leftOut") or [] if isinstance(p, dict)]
    if left:
        lines += ["", "NAMED IN THIS PERSON'S RECORDS, LEFT OUT OF THE TREE: " + "; ".join(
            "%s \"%s\"%s%s" % (p.get("relation") or "named", p.get("name") or "Unknown",
                                " (%s)" % (p.get("reasonText") or p.get("reason")) if p.get("reasonText") or p.get("reason") else "",
                                ", page %s" % p["page"] if p.get("page") else "") for p in left[:12])]
    return lines


def decisions_lines(view):
    """What review has already changed on this person: for a lead, the first reviewer's decisions."""
    person = view.get("person") or {}
    parts = [("Joins and splits made in tree review", person.get("corrections")),
             ("Links corrected in tree review", view.get("links")),
             ("Added to the tree", person.get("addedToTree")),
             ("Inferred parents refused", person.get("refusedGuesses")),
             ("Parents cut in merge review", person.get("parentCuts"))]
    lines = ["%s: %s" % (label, compact(slim(value))[:1500]) for label, value in parts if slim(value)]
    marks = [m for m in person.get("bucketReviewedBy") or [] if isinstance(m, dict)]
    if marks:
        lines.append("Name group marked done in merge review by " + "; ".join(
            "%s%s" % ("lead " if m.get("layer") == "lead" else "", m.get("byName") or m.get("by") or "?")
            for m in marks[:6]))
    return ["", "CHANGES AND MARKS ALREADY ON THIS PERSON:"] + ["- " + line for line in lines] if lines else []


def warning_lines(findings, chosen, first_pass):
    lines = []
    picked = [f for f in findings if f["key"] in chosen]
    others = [f for f in findings if f["key"] not in chosen and not f["marked"]]
    if picked:
        lines.append("WARNINGS the reviewer is asking about:")
        for i, f in enumerate(picked, 1):
            lines.append("%d. [%s] %s" % (i, f["title"], f["text"]))
            if f["pages"]:
                lines.append("   Pages named: %s" % ", ".join(str(p) for p in f["pages"]))
            if f["columns"]:
                lines.append("   Fields: %s" % ", ".join(str(c) for c in f["columns"]))
            if f["people"]:
                lines.append("   People: " + "; ".join(
                    "%s %s%s" % (p["id"], p["name"] or "(not on this person's page)",
                                 " (%s)" % pages_text(p["pages"], 8) if p["pages"] else "") for p in f["people"][:12]))
            if f["modelReading"]:
                lines.append("   An earlier machine reading: %s" % json.dumps(f["modelReading"], ensure_ascii=False))
            if f.get("outside"):
                lines.append("   This one is raised on someone else, not on the open person: the reviewer opened it "
                             "on the site and asked about it from here. Its people and pages are the ones above.")
            elif not f.get("direct"):
                lines.append("   The open person is only named in this one; it is raised on someone else.")
            ok = f["okLabel"] or "This is correct"
            if f.get("reviewer"):
                lines.append("   ANSWERED BY THE EARLIER REVIEWER%s with the OK button, \"%s\"%s. Check that answer "
                             "against the scans." % (" (%s)" % f["answeredBy"] if f.get("answeredBy") else "", ok,
                                                     ", giving the reason \"%s\"" % f["note"][:600] if f.get("note") else ""))
            elif f.get("needsFix"):
                lines.append("   MARKED \"Needs a fix\"%s%s. That is a request to the lead: say whether the fix is "
                             "right and which control makes it."
                             % (" by %s" % f["answeredBy"] if f.get("answeredBy") else "",
                                ", with the note \"%s\"" % f["note"] if f.get("note") else ""))
            elif f["marked"]:
                lines.append("   Already answered%s." % (": " + f["state"] if f.get("state") else ""))
            elif not f["informational"]:
                lines.append("   Its OK button reads \"%s\". %s" % (ok, (
                    "\"Needs a fix…\", with a note for the lead, is the other answer." if first_pass else
                    "On the lead pass a real mistake is put right on the person's page, or the tree is rejected.")))
            if f["about"]:
                lines.append("   The site's guidance for this kind of warning: %s" % f["about"])
        lines.append("")
    elif not findings:
        lines += ["The site raises no warnings on this person.", ""]
    if others:
        lines.append("Other open warnings on this person (not ticked, for context): " + " | ".join(
            "[%s] %s" % (f["title"], f["text"]) for f in others[:8]))
        lines.append("")
    answered = [f for f in findings if f.get("reviewer") and f["key"] not in chosen]
    if answered:
        lines.append("Warnings here that the earlier reviewer answered with the OK button (not ticked, for context): "
                     + " | ".join("[%s] %s" % (f["title"], f["text"]) for f in answered[:8]))
        lines.append("")
    return lines


def describe_person(summary, detail, findings, chosen, pages_sent, selection, question, inferred=(), notes=()):
    """The question about the open person, as text."""
    view = detail.get("view") or {}
    person = view.get("person") or {}
    book, token, role = detail.get("auth") or (None, None, None)
    which = tree_pass(rv.book_record(book, token, role) if book and token else {}, role)
    who = summary["name"]
    lines = ["Book: %s" % summary["bookTitle"]]
    lines.append({"first": "Tree review, FIRST PASS: the reviewer answers warnings and marks people done; a real "
                           "mistake is noted for the lead with \"Needs a fix…\".",
                  "lead": "Tree review, LEAD PASS: the reviewer is the lead, checks the first reviewer's decisions "
                          "and can change the tree."}.get(which, "Tree review."))
    living = person.get("living") if isinstance(person.get("living"), dict) else {}
    lines += ["", "PERSON OPEN ON THE SITE: %s (id %s)" % (full_name(person.get("name")), person.get("id") or summary["key"])]
    about = ["Sex as recorded: %s" % {"M": "male", "F": "female"}.get(person.get("sex"), person.get("sex") or "not recorded")]
    if years_text(person.get("years")):
        about.append("years %s" % years_text(person.get("years")))
    if living:
        about.append("%s%s" % ("living" if living.get("value") else "not living",
                               " (inferred: %s)" % living["inferred"] if living.get("inferred") else ""))
    if isinstance(person.get("reviewed"), dict):
        about.append("\"Person review done\" is %s" % ("ticked" if person["reviewed"].get("treePass") else "not ticked"))
    lines.append("; ".join(about) + ".")
    records = [r for r in person.get("records") or [] if isinstance(r, dict)]
    if records:
        lines.append("From %d record%s (one per mention in the book; a record that is someone else's can be split "
                     "off): %s" % (len(records), "" if len(records) == 1 else "s", ", ".join(
                         "%s%s" % (r.get("id"), " p.%s" % r["page"] if r.get("page") is not None else "")
                         for r in records[:40]) + (" and %d more" % (len(records) - 40) if len(records) > 40 else "")))
    lines += ["", "FACTS as the tree holds them (\"printed\" is the machine's reading of the page; \"sent\" is what "
                  "goes to FamilySearch when it differs):"]
    facts = [f for f in person.get("facts") or [] if isinstance(f, dict)]
    lines += ["- %s: %s" % (fact_label(f), event_text(f) or "no date or place") for f in facts[:30]] \
        or ["- No facts are recorded for this person."]
    stated = person.get("notes") if isinstance(person.get("notes"), dict) else {}
    if stated.get("published"):
        lines.append("- Note (published): \"%s\"" % str(stated["published"])[:1200])
    for other in [o for o in stated.get("others") or [] if isinstance(o, dict) and o.get("text")][:6]:
        lines.append("- Note from another record, not published%s: \"%s\""
                     % (", page %s" % other["page"] if other.get("page") else "", str(other["text"])[:600]))
    for label in [i for i in person.get("inferred") or [] if isinstance(i, dict) and i.get("text")][:8]:
        lines.append("- Inferred, not printed (%s): %s" % (label.get("field") or "value", label["text"]))
    lines += [""] + family_lines(view, who)
    if inferred:
        lines += ["", "Parents the tree INFERRED for this person (no record states them; \"✗ Not their "
                      "father/mother\" removes one): " + "; ".join(
                          "%s as %s" % (p.get("parentName") or p.get("parent"), p.get("role") or "parent")
                          for p in list(inferred)[:6])]
    lines += decisions_lines(view)
    rows = own_rows(detail, pages_sent)
    if rows:
        lines += ["", "THIS PERSON'S OWN RECORDS on the pages attached, as the machine read them (ids ending in "
                      "_id point at other records):", compact(rows)[:9000]]
    found = elsewhere(book, summary["key"], token, role) if book and token else None
    if found is not None:
        candidates = [c for c in found.get("candidates") or [] if isinstance(c, dict)]
        lines += ["", "POSSIBLE DUPLICATES the site lists under \"Same person elsewhere?\":"]
        for c in candidates[:10]:
            why = ", ".join(
                "%s%s" % (e.get("kind") or "", " (%s)" % ", ".join(str(v) for v in e["values"][:4])
                          if isinstance(e.get("values"), list) and e["values"] else "")
                for e in c.get("evidence") or [] if isinstance(e, dict))
            lines.append("- %s%s%s" % (brief(c.get("person") or {"id": c.get("canonicalId"), "name": c.get("name")}),
                                      ", from %s records" % c["size"] if c.get("size") else "",
                                      "; shares: %s" % why if why.strip(", ") else ""))
        if not candidates:
            lines.append("- None: no one else in this book looks like the same person.")
        if found.get("outsideTree"):
            lines.append("- %s more matched but are left out of the tree." % found["outsideTree"])
    lines.append("")
    lines += warning_lines(findings, chosen, which != "lead")
    picked = [f for f in findings if f["key"] in chosen]
    lines.append(rv.pages_line(pages_sent))
    if selection:
        lines += ["", "The reviewer highlighted this on screen: \"%s\"" % selection.strip()[:2000]]
    lines += ["", notes_text(notes)]
    to_check = [i for i, f in enumerate(picked, 1) if f.get("reviewer")]
    if to_check:
        lines += ["", rv.wrong_text(to_check)]
    if not question.strip() and len(picked) == 1:
        question = ("I clicked this warning. Read the scans and tell me what to do about it, and whether what the "
                    "tree says about %s is right." % who)
    lines += ["", "REVIEWER'S QUESTION: " + (question.strip() or (
        "Check %s against the scans. Are the records all this one person, and are the facts, parents, spouses and "
        "children right? What should I do about %s, and can I mark \"Person review done\"?"
        % (who, "each warning" if picked else "them")))]
    return "\n".join(lines)


# ----------------------------------------------------------------- set up
def install():
    """Point the review window's program at tree review. Everything it does
    stays as it is; only what it follows, says and where it keeps things changes."""
    rv.PORT = PORT
    rv.AUTO_REVIEW = False            # auto review is the merge review window's alone
    rv.APP_NAME = "booktotree-tree"
    rv.DATA_DIR, rv.LOCAL_DIR = DATA_DIR, LOCAL_DIR
    rv.SETTINGS_JSON = os.path.join(DATA_DIR, "settings.json")
    rv.INSTRUCTIONS_TXT = os.path.join(DATA_DIR, "instructions.txt")
    rv.HISTORY_JSONL = os.path.join(DATA_DIR, "answers.jsonl")
    rv.NOTES_DIR = os.path.join(REVIEW_DATA, "book_notes")          # one set of notes per book, for both windows
    rv.scans_dir = lambda: os.path.join(REVIEW_LOCAL, "scans")      # and one copy of each page scan
    rv.DEFAULT_INSTRUCTIONS = INSTRUCTIONS
    rv.WORDS.update(WORDS)
    rv.UI_WORDS = UI_WORDS
    rv.SEEN = TreeSeen()
    rv.bucket_detail = person_detail
    rv.bucket_findings = person_findings
    rv.bucket_summary = person_summary
    rv.describe_bucket = describe_person
    rv.inferred_parents = inferred_parents
    rv.notes_text = notes_text
    rv.reviewer_answers = lambda report, record, role: {}           # a person's warnings carry their own answers
    rv.tree_check = lambda book, token, role, fresh=False: {}       # and are read with the person, not from the report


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
