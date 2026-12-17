#!/usr/bin/env python3
"""
booktotree records counter - window version
-------------------------------------------
Shows your progress for today and for a week or a pay period (time done, time
left, reviews done, the pace needed), every book you have worked on, and lets
you change the settings and check the server on demand. It keeps checking on
the timer for as long as it is running: closing the window leaves it running
as an icon by the clock (right-click the icon to quit).

A small panel that stays on top of other windows shows today's and this
week's progress at a glance, with how long the hold on your book has left and
your place on the leaderboard. Drag it anywhere; double-click it to open the
window; right-click it for a menu.

The "On the site" tab shows the book you hold and when its hold ends, the
books free to take, your place on the leaderboard and the follow-ups raised
on your work. With live updates on, the window follows the site's own live
feed and checks at once when a book you could take comes free or you finish
the one you hold, instead of waiting for the timer.

Run:  python booktotree_gui.py      (or double-click booktotree_autorun.bat)
Needs booktotree_counter.py in the same folder. The icon by the clock and the
notifications need the pystray package (pip install pystray); without it the
window still works, but it stops when it is closed.
"""

import contextlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import font as tkfont, messagebox, ttk

import booktotree_counter as core

try:  # the icon by the clock, and notifications
    import pystray
    from PIL import Image, ImageDraw, ImageFont, ImageTk
except Exception:  # not installed, or no desktop to show an icon on
    pystray = None

APP_NAME = "booktotree records counter"
WINDOWS = os.name == "nt"
LINUX = sys.platform.startswith("linux")
# Linux: notifications go through the desktop's own notify-send, which needs
# no icon by the clock.
NOTIFY_SEND = shutil.which("notify-send") if LINUX else None


# The window's fonts. Segoe UI is a Windows font: elsewhere the desktop's own
# sans-serif and monospace fonts are used.
def ui(size):
    return ("Segoe UI", size) if WINDOWS else ("sans-serif", size)


def ui_bold(size):
    return ("Segoe UI Semibold", size) if WINDOWS else ("sans-serif", size, "bold")


MONO = "Consolas" if WINDOWS else "monospace"

# Window colours. The green and blue of the meters were checked as a pair for
# colour-blind separation and contrast; change them together, not one at a time.
PAGE = "#f9f9f9"        # behind everything
SURFACE = "#ffffff"     # tiles, tables, fields
INK = "#191919"         # text
INK2 = "#666666"        # secondary text
LINE = "#e7e7e7"        # hairlines round tiles
EDGE = "#c2c2c2"        # borders of buttons and fields
GREEN = "#008a17"       # progress up to the target
GREEN_DARK = "#00740f"
BLUE = "#257de0"        # progress beyond the target
TRACK = "#dcefdf"       # the unfilled part of a meter: a pale step of the green
SELECT = "#dbeafe"
STATUS = {"ok": "#0aac23", "busy": "#fbb315", "bad": "#dc3c3d", "idle": EDGE}

# The floating panel is dark so it reads over any wallpaper or window.
W_SURFACE = "#191919"
W_INK = "#efefef"
W_INK2 = "#9c9c9c"
W_LINE = "#474747"
W_GREEN = "#0aac23"
W_BLUE = "#338ced"
W_TRACK = "#1f3a23"

FEED_GAP = 20            # seconds to leave between checks set off by the live feed
FEED_LIMIT = (10, 1800)  # at most this many of them in this many seconds

read_cfg = core.read_config
write_cfg = core.write_config

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
CODE_FILES = [os.path.join(CODE_DIR, name) for name in ("booktotree_gui.py", "booktotree_counter.py")]


def code_stamp():
    """When the app's own files were last changed. A copy that is running
    compares this with what it started from to tell when it is out of date."""
    newest = 0.0
    for path in CODE_FILES:
        try:
            newest = max(newest, os.path.getmtime(path))
        except OSError:
            pass
    return newest


def code_is_sound():
    """True if the files on disk would start: checked before switching to them."""
    try:
        for path in CODE_FILES:
            with open(path, encoding="utf-8") as f:
                compile(f.read(), path, "exec")
    except (OSError, SyntaxError, ValueError):
        return False
    return True


def read_log():
    try:
        with open(core.LOG_JSON, encoding="utf-8") as f:
            return json.load(f).get("books", {})
    except (OSError, ValueError):
        return {}


def span_label(span):
    """'1 - 15 Dec 2026'; a week may run over a month or year end."""
    start = datetime.strptime(span[0], "%Y-%m-%d")
    end = datetime.strptime(span[1], "%Y-%m-%d")
    if start.year != end.year:
        return "%d %s - %d %s" % (start.day, start.strftime("%b %Y"), end.day, end.strftime("%b %Y"))
    if start.month != end.month:
        return "%d %s - %d %s" % (start.day, start.strftime("%b"), end.day, end.strftime("%b %Y"))
    return "%d - %d %s" % (start.day, end.day, end.strftime("%b %Y"))


def fmt_hours(hours):
    """40 -> '40', 85.714 -> '85.71'."""
    return ("%.2f" % hours).rstrip("0").rstrip(".")


def fmt_spent(seconds):
    """Time the site clocked: '6 min', '1.58 hrs'."""
    minutes = seconds / 60.0
    return "%.2f hrs" % (minutes / 60) if minutes >= 60 else "%d min" % round(minutes)


def day_label(day):
    """'2026-12-25' -> 'Fri 25 Dec 2026'."""
    return datetime.strptime(day, "%Y-%m-%d").strftime("%a %d %b %Y")


def meter_parts(done, target):
    """The share of a meter that is green (up to the target) and blue (past
    it). Past the target the whole meter stands for the time done."""
    if target > 0 and done > target:
        return target / done, 1 - target / done
    if target > 0:
        return done / target, 0.0
    return (0.0, 1.0) if done > 0 else (0.0, 0.0)   # no target: any work is extra


def draw_meter(canvas, x0, x1, y, thick, parts, track, fill, over, tag="meter"):
    """A thin meter with rounded ends, centred on height y, from x0 to x1."""
    canvas.delete(tag)
    r = thick / 2.0

    def piece(a, b, colour):
        b = max(b, a + thick + 1)   # never thinner than a dot
        canvas.create_line(a + r, y, b - r, y, fill=colour, width=thick, capstyle="round", tags=tag)

    green, blue = parts
    width = x1 - x0
    if width <= thick:
        return
    if blue <= 0:
        piece(x0, x1, track)
        if green > 0:
            piece(x0, x0 + width * min(green, 1.0), fill)
    elif green <= 0:
        piece(x0, x1, over)
    else:   # two pieces with a small gap between them
        split = x0 + width * green
        piece(x0, max(x0 + thick + 1, split - 1), fill)
        piece(min(x1 - thick - 1, split + 1), x1, over)


def make_icon(size=64):
    """The app's icon: 'bt' in white on a green tile."""
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=GREEN)
    for name in ("segoeuib.ttf", "AdwaitaSans-Regular.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, int(size * 0.52))
            try:
                font.set_variation_by_name("Bold")   # a font that holds every weight in one file
            except (OSError, ValueError, AttributeError):
                pass
            draw.text((size / 2, size / 2 - size * 0.04), "bt", fill="white", font=font, anchor="mm")
            return image
        except (OSError, ValueError):
            pass
    # none of the fonts is on this computer: a plain white bar will do
    draw.rectangle((size * 0.25, size * 0.42, size * 0.75, size * 0.58), fill="white")
    return image


def tray_host():
    """Whether the desktop has a place for an icon by the clock. Windows
    always has. GNOME has one only with the "AppIndicator and
    KStatusNotifierItem Support" extension switched on: without it an icon
    would be made and never shown, and a window closed to it could not be
    opened again."""
    if not LINUX:
        return True
    try:
        done = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                               "--object-path", "/org/freedesktop/DBus",
                               "--method", "org.freedesktop.DBus.NameHasOwner", "org.kde.StatusNotifierWatcher"],
                              capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and b"true" in done.stdout


class QueueWriter:
    """File-like object that sends printed text to the window's log."""

    def __init__(self, q):
        self.q = q

    def write(self, text):
        if text:
            self.q.put(("log", text))

    def flush(self):
        pass


class Glance(tk.Toplevel):
    """The small panel that stays on top of other windows: today's and this
    week's progress, the hold on the book in hand and the leaderboard place.
    Drag to move, double-click to open the main window, right-click for a
    menu."""

    WIDTH, HEIGHT = 240, 180
    PAD = 14

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        if not WINDOWS:   # a Linux desktop keeps the panel's spot only if it is chosen while the panel is hidden
            self.withdraw()
        self.overrideredirect(True)          # no title bar, no taskbar button
        self.attributes("-topmost", True)
        c = self.canvas = tk.Canvas(self, width=self.WIDTH, height=self.HEIGHT, bg=W_SURFACE,
                                    highlightthickness=1, highlightbackground=W_LINE, cursor="fleur")
        c.pack()
        self.rows = {}
        for i, (key, name) in enumerate((("today", "Today"), ("week", "This week"))):
            y = 17 + i * 40
            c.create_text(self.PAD, y, anchor="w", text=name, fill=W_INK2, font=ui(9))
            value = c.create_text(self.WIDTH - self.PAD, y, anchor="e", fill=W_INK,
                                  font=ui_bold(10))
            self.rows[key] = (value, y + 17)
        c.create_line(self.PAD, 86, self.WIDTH - self.PAD, 86, fill=W_LINE)
        self.lines = {}
        for i, (key, name) in enumerate((("book", "Book"), ("rank", "Place"),
                                         ("site_week", "Site timer, week"),
                                         ("site_period", "Site timer, period"))):
            y = 103 + i * 21
            c.create_text(self.PAD, y, anchor="w", text=name, fill=W_INK2, font=ui(9))
            self.lines[key] = c.create_text(self.WIDTH - self.PAD, y, anchor="e", fill=W_INK,
                                            font=ui(9))
        c.bind("<ButtonPress-1>", self._grab)
        c.bind("<B1-Motion>", self._drag)
        c.bind("<ButtonRelease-1>", self._drop)
        c.bind("<Double-Button-1>", lambda e: app.show_window())
        c.bind("<Button-3>", self._menu)
        self._offset = (0, 0)
        self._moved = False
        self._place()
        if not WINDOWS:
            self.deiconify()

    def _place(self):
        """Where it was last dragged to, or the bottom right corner; always
        somewhere on the screen."""
        self.update_idletasks()
        w, h = self.WIDTH + 2, self.HEIGHT + 2
        pos = read_cfg().get("widget_pos")
        try:
            x, y = int(pos[0]), int(pos[1])
        except (TypeError, ValueError, IndexError, KeyError):
            x, y = self.winfo_screenwidth() - w - 24, self.winfo_screenheight() - h - 72
        left, top = self.winfo_vrootx(), self.winfo_vrooty()
        right = left + max(self.winfo_vrootwidth(), self.winfo_screenwidth())
        bottom = top + max(self.winfo_vrootheight(), self.winfo_screenheight())
        x = min(max(x, left), right - w)
        y = min(max(y, top), bottom - h)
        self.geometry("+%d+%d" % (x, y))

    def _grab(self, event):
        self._offset = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())
        self._moved = False

    def _drag(self, event):
        self.geometry("+%d+%d" % (event.x_root - self._offset[0], event.y_root - self._offset[1]))
        self._moved = True

    def _drop(self, _event):
        if self._moved:   # remember the spot for next time
            cfg = read_cfg()
            cfg["widget_pos"] = [self.winfo_x(), self.winfo_y()]
            write_cfg(cfg)

    def _menu(self, event):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Open booktotree", command=self.app.show_window)
        menu.add_command(label="Check now", command=self.app.check_now)
        menu.add_separator()
        menu.add_command(label="Hide this panel", command=lambda: self.app.set_widget(False))
        menu.add_command(label="Quit booktotree", command=lambda: self.app.after(10, self.app.destroy))
        menu.tk_popup(event.x_root, event.y_root)

    def show(self, glance):
        """glance: minutes done and targeted, for today and for this week."""
        for key in ("today", "week"):
            done, target = glance[key], glance[key + "_target"]
            value, y = self.rows[key]
            if target > 0:
                text = "%.2f / %s hrs" % (done / 60.0, fmt_hours(target / 60.0))
            else:
                text = "%.2f hrs  ·  day off" % (done / 60.0)
            self.canvas.itemconfigure(value, text=text)
            draw_meter(self.canvas, self.PAD, self.WIDTH - self.PAD, y, 6, meter_parts(done, target),
                       W_TRACK, W_GREEN, W_BLUE, tag="meter_" + key)
        c = self.canvas
        c.itemconfigure(self.lines["book"], text=glance.get("book_text") or "-")
        c.itemconfigure(self.lines["rank"], text=glance.get("rank_text") or "-")
        for key in ("site_week", "site_period"):   # what the site's own timer recorded
            c.itemconfigure(self.lines[key], text=glance.get(key) or "-")
        # A hold that is close to ending, or has ended, gets a dot beside the words.
        c.delete("hold_dot")
        colour = {"soon": STATUS["busy"], "expired": STATUS["bad"]}.get(glance.get("book_state"))
        box = c.bbox(self.lines["book"])
        if colour and box:
            y = (box[1] + box[3]) / 2.0
            c.create_oval(box[0] - 14, y - 4, box[0] - 6, y + 4, fill=colour, outline="", tags="hold_dot")


class App(tk.Tk):
    def __init__(self, lock=None):
        super().__init__(className="booktotree")   # the name Linux desktops match to the app's menu entry
        self.title(APP_NAME)
        self.geometry("960x680")
        self.minsize(920, 670)
        self.configure(bg=PAGE)

        self.q = queue.Queue()
        self.busy = False
        self.paused = False
        self.next_at = None
        self.last_msg = ""
        self.health = "idle"          # ok / busy / bad / idle: the dot beside the status
        self.password = None          # kept in memory only if not saved
        self.spans = {}               # "week" / "period" -> spans in the selector
        self.boxes = {}               # "week" / "period" -> its selector
        self.log = {}
        self.glance = {"today": 0.0, "today_target": 0.0, "week": 0.0, "week_target": 0.0}
        self.site = {}                # what the last check saved about the site
        self.site_shown_at = 0.0
        self.creds = None             # the sign-in the last check used, for the live feed
        self.live_on = core.flag("live_updates")
        self.feed_up = False          # the live feed is connected
        self.feed_pending = False
        self.feed_checks = []         # when the live feed last set off a check
        self.feed_lookups = []        # (book, when) the live feed last looked a book up
        self.grab_open = False        # a free book would be taken at the next check
        self.last_check_done = 0.0
        self.shown_day = ""           # the date the figures were last worked out for
        self.tray = None              # the icon by the clock, when available
        self.tray_hint_shown = False
        self.widget = None            # the floating panel, when switched on
        self.widget_on = False
        self.lock = lock              # held while running, so there is only one copy
        self.code_stamp = code_stamp()   # the version of the files this copy started from
        self.restart_wanted = False
        self.gone = False             # the window has been destroyed

        self._style()
        self._build()
        self._load_activity()
        self.refresh()
        self.apply_widget()
        # The icon goes last: it runs on a thread of its own that would keep a
        # half-started copy alive, unseen, if anything above had failed.
        self._start_tray()
        self._update_tray()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if lock:  # a second copy being started brings this window forward instead
            core.answer_other_copies(lock, lambda: self.q.put(("launched", None)))
        self.after(200, self._poll)
        self.after(1000, self._tick)
        self.after(400, self.check_now)
        threading.Thread(target=self._listen, daemon=True).start()

    # ------------------------------------------------------------- layout
    def _style(self):
        st = ttk.Style(self)
        if "clam" in st.theme_names():
            st.theme_use("clam")
        st.configure(".", background=PAGE, foreground=INK, font=ui(10),
                     bordercolor=EDGE, lightcolor=SURFACE, darkcolor=SURFACE, focuscolor=PAGE)
        st.configure("Head.TLabel", font=ui_bold(15))
        st.configure("Muted.TLabel", foreground=INK2)
        st.configure("Section.TLabel", font=ui_bold(10))

        # Tiles
        st.configure("Caption.TLabel", background=SURFACE, foreground=INK2, font=ui(9))
        st.configure("Hero.TLabel", background=SURFACE, font=ui_bold(22))
        st.configure("HeroOf.TLabel", background=SURFACE, foreground=INK2, font=ui(11))
        st.configure("Stat.TLabel", background=SURFACE, font=ui_bold(15))
        st.configure("Body.TLabel", background=SURFACE)

        # Tabs: flat, the selected one white with dark text
        st.configure("TNotebook", background=PAGE, bordercolor=LINE, lightcolor=PAGE, darkcolor=PAGE,
                     tabmargins=(0, 0, 0, 0))
        st.configure("TNotebook.Tab", background=PAGE, foreground=INK2, bordercolor=PAGE,
                     lightcolor=PAGE, darkcolor=PAGE, padding=(18, 8), font=ui(10))
        st.map("TNotebook.Tab",
               background=[("selected", SURFACE), ("active", "#f0f0f0")],
               foreground=[("selected", INK)],
               bordercolor=[("selected", LINE)],
               lightcolor=[("selected", SURFACE)],
               font=[("selected", ui_bold(10))])

        # Buttons: quiet by default, green for the main action
        st.configure("TButton", background=SURFACE, foreground=INK, bordercolor=EDGE,
                     lightcolor=SURFACE, darkcolor=SURFACE, padding=(12, 5))
        st.map("TButton", background=[("disabled", PAGE), ("pressed", "#e7e7e7"), ("active", "#f0f0f0")],
               foreground=[("disabled", EDGE)])
        st.configure("Accent.TButton", background=GREEN, foreground="#ffffff", bordercolor=GREEN,
                     lightcolor=GREEN, darkcolor=GREEN, font=ui_bold(10))
        st.map("Accent.TButton",
               background=[("disabled", "#9cc9a3"), ("pressed", GREEN_DARK), ("active", GREEN_DARK)],
               bordercolor=[("disabled", "#9cc9a3"), ("active", GREEN_DARK)],
               lightcolor=[("disabled", "#9cc9a3"), ("active", GREEN_DARK)],
               darkcolor=[("disabled", "#9cc9a3"), ("active", GREEN_DARK)],
               foreground=[("disabled", "#ffffff")])

        st.configure("TEntry", fieldbackground=SURFACE, bordercolor=EDGE, padding=4)
        st.configure("TCombobox", fieldbackground=SURFACE, background=SURFACE, bordercolor=EDGE,
                     arrowcolor=INK2, padding=4)
        st.map("TCombobox", fieldbackground=[("readonly", SURFACE)], background=[("readonly", SURFACE)],
               selectbackground=[("readonly", SURFACE)], selectforeground=[("readonly", INK)])
        st.map("TCheckbutton", background=[("active", PAGE)])
        st.map("TRadiobutton", background=[("active", PAGE)])

        st.configure("Treeview", rowheight=28, fieldbackground=SURFACE, background=SURFACE,
                     bordercolor=LINE, lightcolor=SURFACE, darkcolor=SURFACE)
        st.configure("Treeview.Heading", background=PAGE, foreground=INK2, bordercolor=LINE,
                     lightcolor=PAGE, darkcolor=PAGE, relief="flat", padding=(8, 6),
                     font=ui_bold(9))
        st.map("Treeview.Heading", background=[("active", PAGE)])
        st.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", INK)])
        st.configure("Vertical.TScrollbar", background="#dcdcdc", troughcolor=PAGE, bordercolor=PAGE,
                     lightcolor="#dcdcdc", darkcolor="#dcdcdc", arrowcolor=INK2, gripcount=0)
        st.map("Vertical.TScrollbar", background=[("active", EDGE)])

    def _build(self):
        top = ttk.Frame(self, padding=(18, 14, 18, 6))
        top.pack(fill="x")
        ttk.Label(top, text="booktotree", style="Head.TLabel").pack(side="left")
        ttk.Label(top, text="records counter", style="Muted.TLabel",
                  font=ui(11)).pack(side="left", padx=(8, 0), pady=(4, 0))
        # Closing the window only hides it, so stopping the app needs its own button.
        ttk.Button(top, text="Quit", command=self.destroy).pack(side="right", padx=(8, 0))
        self.check_btn = ttk.Button(top, text="Check now", style="Accent.TButton", command=self.check_now)
        self.check_btn.pack(side="right")
        self.status = ttk.Label(top, text="", style="Muted.TLabel")
        self.status.pack(side="right", padx=(6, 14))
        self.dot = tk.Canvas(top, width=10, height=10, bg=PAGE, highlightthickness=0)
        self.dot.pack(side="right")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=18, pady=(6, 16))
        self.nb = nb
        self.tab_period = ttk.Frame(nb, padding=16)
        self.tab_site = ttk.Frame(nb, padding=16)
        self.tab_all = ttk.Frame(nb, padding=16)
        self.tab_settings = ttk.Frame(nb, padding=(20, 16))
        self.tab_log = ttk.Frame(nb, padding=16)
        nb.add(self.tab_period, text="Progress")
        nb.add(self.tab_site, text="On the site")
        nb.add(self.tab_all, text="All books")
        nb.add(self.tab_settings, text="Settings")
        nb.add(self.tab_log, text="Activity")

        self._build_period()
        self._build_site()
        self._build_all()
        self._build_settings()
        self._build_log()

    def _tile(self, parent, col, pad=14):
        box = tk.Frame(parent, bg=SURFACE, highlightbackground=LINE, highlightthickness=1)
        box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 10, 0))
        inner = tk.Frame(box, bg=SURFACE)
        inner.pack(fill="both", expand=True, padx=pad, pady=12)
        return inner

    def _panel(self, parent, col):
        """A tile with a caption, a headline figure, a meter and a note."""
        inner = self._tile(parent, col, pad=16)
        caption = ttk.Label(inner, style="Caption.TLabel")
        caption.pack(anchor="w")
        line = tk.Frame(inner, bg=SURFACE)
        line.pack(anchor="w", pady=(0, 6))
        value = ttk.Label(line, text="-", style="Hero.TLabel")
        value.pack(side="left")
        of = ttk.Label(line, style="HeroOf.TLabel")
        of.pack(side="left", padx=(6, 0), pady=(9, 0))
        meter = tk.Canvas(inner, width=10, height=10, bg=SURFACE, highlightthickness=0)
        meter.pack(fill="x")
        note = ttk.Label(inner, style="Caption.TLabel")
        note.pack(anchor="w", pady=(7, 0))
        spent = ttk.Label(inner, style="Caption.TLabel")   # time the site itself clocked
        spent.pack(anchor="w")
        panel = {"caption": caption, "value": value, "of": of, "meter": meter, "note": note,
                 "spent": spent, "parts": (0.0, 0.0)}
        meter.bind("<Configure>", lambda e: self._draw_panel(panel))
        return panel

    def _draw_panel(self, panel):
        bar = panel["meter"]
        draw_meter(bar, 0, bar.winfo_width(), 5, 8, panel["parts"], TRACK, GREEN, BLUE)

    def _card(self, parent, title, col):
        """A small tile for one figure. Returns its (value, small print, title) labels."""
        inner = self._tile(parent, col)
        head = ttk.Label(inner, text=title, style="Caption.TLabel")
        head.pack(anchor="w")
        value = ttk.Label(inner, text="-", style="Stat.TLabel")
        value.pack(anchor="w", pady=(1, 0))
        sub = ttk.Label(inner, text="", style="Caption.TLabel")
        sub.pack(anchor="w")
        return value, sub, head

    def _build_period(self):
        t = self.tab_period
        row = ttk.Frame(t)
        row.pack(fill="x")
        # One selector for weeks and one for pay periods. The button beside
        # each says which of the two the figures below are for; picking from
        # a selector switches to it.
        self.view = tk.StringVar(value="week")
        for kind, text, width in (("week", "Week", 32), ("period", "Pay period", 24)):
            ttk.Radiobutton(row, text=text, value=kind, variable=self.view,
                            command=self.show_period).pack(side="left")
            box = ttk.Combobox(row, state="readonly", width=width)
            box.pack(side="left", padx=(6, 22))
            box.bind("<<ComboboxSelected>>", lambda e, k=kind: self.pick(k))
            self.boxes[kind] = box

        # Today on the left, the chosen week or pay period on the right.
        panels = ttk.Frame(t)
        panels.pack(fill="x", pady=(14, 10))
        panels.columnconfigure(0, weight=2, uniform="p")
        panels.columnconfigure(1, weight=3, uniform="p")
        self.p_today = self._panel(panels, 0)
        self.p_span = self._panel(panels, 1)

        cards = ttk.Frame(t)
        cards.pack(fill="x", pady=(0, 12))
        for c in range(5):
            cards.columnconfigure(c, weight=1, uniform="c")
        self.c_left = self._card(cards, "Time left", 0)
        self.c_pace = self._card(cards, "Needed a day", 1)
        self.c_names = self._card(cards, "Individuals done", 2)
        self.c_books = self._card(cards, "Reviews done", 3)
        self.c_site = self._card(cards, "Recorded by the site", 4)
        for card in (self.c_left, self.c_pace, self.c_names, self.c_books, self.c_site):
            card[1].configure(wraplength=128, justify="left")   # five across: small print may take two lines
        self.p_span["spent"].pack_forget()   # the week's or period's site time has a tile of its own

        self.period_tree = self._tree(t, [
            ("title", "Book", 230, "w"), ("names", "Individuals", 85, "e"),
            ("date", "Date done", 90, "center"), ("min", "Minutes", 70, "e"),
            ("hrs", "Hours", 60, "e"), ("stage", "Stage", 90, "center"),
            ("as", "Reviewed as", 90, "center"),
            ("site", "On the site", 80, "e"), ("state", "", 85, "center")])
        self.period_tree.tag_configure("progress", foreground=INK2)

    def _build_site(self):
        """What the site says right now: the book in hand, books free to take,
        the leaderboard, follow-ups on my work."""
        t = self.tab_site
        holds = ttk.Frame(t)
        holds.pack(fill="x")
        holds.columnconfigure(0, weight=1)
        inner = self._tile(holds, 0, pad=16)
        ttk.Label(inner, text="Holding now", style="Caption.TLabel").pack(anchor="w")
        self.hold_rows = tk.Frame(inner, bg=SURFACE)
        self.hold_rows.pack(fill="x", pady=(2, 0))

        cards = ttk.Frame(t)
        cards.pack(fill="x", pady=(10, 12))
        for c in range(4):
            cards.columnconfigure(c, weight=1, uniform="s")
        self.c_free = self._card(cards, "Free books", 0)
        self.c_place = {"today": self._card(cards, "Place today", 1),
                        "week": self._card(cards, "Place this week", 2),
                        "all_time": self._card(cards, "Place all-time", 3)}
        for card in [self.c_free] + list(self.c_place.values()):
            card[1].configure(wraplength=180, justify="left")

        row = ttk.Frame(t)
        row.pack(fill="x", pady=(0, 6))
        self.follow_head = ttk.Label(row, text="Follow-ups on your work", style="Section.TLabel")
        self.follow_head.pack(side="left")
        ttk.Label(row, text="Double-click one to read it in full", style="Muted.TLabel").pack(
            side="left", padx=(12, 0))
        self.site_note = ttk.Label(row, text="", style="Muted.TLabel")
        self.site_note.pack(side="right")
        self.follow_tree = self._tree(t, [
            ("date", "Date", 85, "center"), ("kind", "Kind", 120, "w"), ("title", "Book", 190, "w"),
            ("person", "Person", 130, "w"), ("problem", "Problem", 210, "w"), ("by", "Raised by", 80, "w")])
        self.follow_tree.bind("<Double-Button-1>", self.read_follow_up)

    def _build_all(self):
        t = self.tab_all
        row = ttk.Frame(t)
        row.pack(fill="x", pady=(0, 10))
        ttk.Label(row, text="Find").pack(side="left")
        self.find_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.find_var, width=34).pack(side="left", padx=(8, 14))
        self.find_var.trace_add("write", lambda *_: self.show_all())
        self.all_total = ttk.Label(row, text="", style="Muted.TLabel")
        self.all_total.pack(side="left")
        self.all_tree = self._tree(t, [
            ("title", "Book", 230, "w"), ("names", "Individuals", 85, "e"),
            ("status", "Status on site", 105, "center"), ("stage", "Stage", 120, "center"),
            ("as", "Reviewed as", 90, "center"), ("date", "Last reviewed", 90, "center"),
            ("checked", "Last checked", 115, "center")])

    def _tree(self, parent, cols):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=[c[0] for c in cols], show="headings")
        # The widths were set for Segoe UI. Other fonts are wider, so there a
        # column is widened when its heading would be cut short.
        fit = None if WINDOWS else tkfont.Font(font=ui_bold(9)).measure
        for key, text, width, anchor in cols:
            if fit:
                width = max(width, fit(text) + 24)   # the heading's own padding and border
            tree.heading(key, text=text, anchor=anchor)
            tree.column(key, width=width, anchor=anchor, stretch=(key in ("title", "problem")))
        tree.tag_configure("stripe", background="#fafafa")
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)

        def scrolled(first, last):   # show the bar only when there is something to scroll
            bar.set(first, last)
            needed = float(first) > 0.0 or float(last) < 1.0
            if needed and not bar.winfo_ismapped():
                bar.pack(side="right", fill="y")
            elif not needed and bar.winfo_ismapped():
                bar.pack_forget()

        tree.configure(yscrollcommand=scrolled)
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def _build_settings(self):
        t = self.tab_settings
        left = ttk.Frame(t)
        left.grid(row=0, column=0, sticky="nw")
        right = ttk.Frame(t)
        right.grid(row=0, column=1, sticky="nw", padx=(40, 0))

        # Left: the numbers and switches, saved together with one button.
        self.set_vars = {}
        self.flag_vars = {}
        self.autostart_var = tk.BooleanVar()
        needs_tray = "" if pystray else "  (needs: pip install pystray)"
        can_notify = bool(pystray or NOTIFY_SEND)
        needs_notify = "" if can_notify else needs_tray
        has_tray = bool(pystray) and tray_host()
        if pystray and not has_tray:
            needs_tray = "  (needs a system tray)"
        row = [0]

        def heading(text):
            ttk.Label(left, text=text, style="Section.TLabel").grid(
                row=row[0], column=0, columnspan=2, sticky="w", pady=(0 if row[0] == 0 else 16, 4))
            row[0] += 1

        def number(key, label):
            ttk.Label(left, text=label).grid(row=row[0], column=0, sticky="w", pady=3)
            var = tk.StringVar()
            ttk.Entry(left, textvariable=var, width=9).grid(row=row[0], column=1, sticky="w", padx=14)
            self.set_vars[key] = var
            row[0] += 1

        def switch(key, label, usable=True, var=None):
            var = var or tk.BooleanVar()
            box = ttk.Checkbutton(left, variable=var, text=label)
            box.grid(row=row[0], column=0, columnspan=2, sticky="w", pady=2)
            if not usable:
                box.state(["disabled"])
            if key:
                self.flag_vars[key] = var
            row[0] += 1

        heading("Checking and credit")
        number("check_interval_minutes", "Check the server every (minutes)")
        number("minutes_per_1000_names", "Minutes credited per 1000 individuals")
        number("target_hours_per_week", "Target hours per week")
        heading("Grabbing books")
        switch("auto_claim", "Grab a free book automatically when I am not holding one")
        switch("reviewer_fallback", "Keep a reviewer book too: sign in as reviewer and grab one when I hold none")
        number("min_book_individuals", "Smallest book to grab (individuals, 0 = any)")
        number("max_book_individuals", "Largest book to grab (individuals, 0 = any)")
        heading("Running")
        switch("show_widget", "Show the floating panel with today's and this week's progress")
        switch("notify_on_grab", "Notify me when a book is grabbed" + needs_notify, can_notify)
        switch("close_to_tray", "Keep running by the clock when I close the window" + needs_tray, has_tray)
        switch(None, "Start when I sign in to Windows" if WINDOWS else "Start when I sign in",
               bool(core.startup_file()), self.autostart_var)
        ttk.Button(left, text="Save settings", style="Accent.TButton", command=self.save_settings).grid(
            row=row[0], column=0, sticky="w", pady=(16, 0))

        # Right: sign-ins and days off, each changed through its own button.
        ttk.Label(right, text="Sign-in", style="Section.TLabel").pack(anchor="w")
        self.signin_label = ttk.Label(right, text="", wraplength=300, justify="left")
        self.signin_label.pack(anchor="w", pady=(6, 4))
        ttk.Button(right, text="Change sign-in",
                   command=lambda: self.ask_credentials(force=True)).pack(anchor="w")
        self.reviewer_label = ttk.Label(right, text="", wraplength=300, justify="left")
        self.reviewer_label.pack(anchor="w", pady=(14, 4))
        ttk.Button(right, text="Reviewer sign-in", command=self.ask_reviewer).pack(anchor="w")
        ttk.Label(right, text="Passwords are kept in %s." % core.password_store(),
                  style="Muted.TLabel", wraplength=300, justify="left").pack(anchor="w", pady=(10, 0))

        ttk.Label(right, text="Days off", style="Section.TLabel").pack(anchor="w", pady=(16, 0))
        self.days_off_label = ttk.Label(right, text="", wraplength=300, justify="left")
        self.days_off_label.pack(anchor="w", pady=(6, 4))
        ttk.Button(right, text="Days off", command=self.edit_days_off).pack(anchor="w")

        ttk.Label(right, text="Alerts and live updates", style="Section.TLabel").pack(anchor="w", pady=(16, 2))
        for key, label, usable in (
                ("notify_hold_expiry", "Warn me when a hold has under %d hours left" % core.HOLD_WARNING_HOURS,
                 can_notify),
                ("notify_free_books", "Tell me when a book I could take comes free", can_notify),
                ("notify_follow_ups", "Tell me about new follow-ups on my work", can_notify),
                ("live_updates", "Check at once when the site reports a change", True)):
            var = tk.BooleanVar()
            box = ttk.Checkbutton(right, variable=var, text=label)
            box.pack(anchor="w", pady=2)
            if not usable:
                box.state(["disabled"])
            self.flag_vars[key] = var

        ttk.Label(t, text="Files are saved in: " + core.HERE, style="Muted.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(12, 0))
        self.load_settings()

    def _build_log(self):
        ttk.Label(self.tab_log, text="Everything the checks report. Also kept in activity_log.txt.",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
        self.log_text = tk.Text(self.tab_log, wrap="word", state="disabled", bg=SURFACE, fg=INK,
                                relief="flat", highlightthickness=1, highlightbackground=LINE,
                                highlightcolor=LINE, padx=10, pady=8, font=(MONO, 9))
        self.log_text.pack(fill="both", expand=True)

    # ---------------------------- icon by the clock, floating panel, closing
    def _start_tray(self):
        if not pystray:
            return
        try:
            image = make_icon()
            self._window_icon = ImageTk.PhotoImage(image)   # same icon on the taskbar
            self.iconphoto(True, self._window_icon)
            if not tray_host():
                return
            # The icon lives on its own thread: it only ever leaves a note in
            # the queue, and the window acts on it.
            menu = pystray.Menu(
                pystray.MenuItem("Open booktotree", lambda *_: self.q.put(("show", None)), default=True),
                pystray.MenuItem("Check now", lambda *_: self.q.put(("check", None))),
                pystray.MenuItem("Floating panel", lambda *_: self.q.put(("widget", None)),
                                 checked=lambda item: self.widget_on),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", lambda *_: self.q.put(("quit", None))))
            self.tray = pystray.Icon("booktotree", image, APP_NAME, menu)
            if LINUX:   # there the icon needs a loop of its own kept turning
                threading.Thread(target=self.tray.run, daemon=True).start()
            else:
                self.tray.run_detached()
        except Exception:  # no icon is not a reason to fail to start
            self.tray = None

    def notify(self, title, message):
        """A notification: on Windows through the icon by the clock, on
        Linux through the desktop's own notifications."""
        if NOTIFY_SEND:
            try:
                subprocess.run([NOTIFY_SEND, "--app-name=booktotree", "--icon=booktotree", "--", title, message],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        elif self.tray:
            try:
                self.tray.notify(message, title)
            except Exception:
                pass

    def apply_widget(self):
        """Show or remove the floating panel to match the setting."""
        want = core.flag("show_widget")
        if want and not self.widget:
            self.widget = Glance(self)
            self.widget.show(self.glance)
        elif not want and self.widget:
            self.widget.destroy()
            self.widget = None
        self.widget_on = want
        if self.tray:   # keep the tick in the icon's menu in step
            try:
                self.tray.update_menu()
            except Exception:
                pass

    def set_widget(self, on):
        cfg = read_cfg()
        cfg["show_widget"] = bool(on)
        write_cfg(cfg)
        self.apply_widget()
        self.flag_vars["show_widget"].set(bool(on))

    def show_window(self):
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)   # come to the front, then behave normally
        self.after(300, lambda: self.attributes("-topmost", False))
        self.focus_force()

    def on_close(self):
        """The window's X: stay running by the clock if we can, else quit."""
        if self.tray and core.flag("close_to_tray"):
            self.withdraw()
            if not self.tray_hint_shown:
                self.tray_hint_shown = True
                self.notify("booktotree is still running",
                            "It keeps checking from the icon by the clock. "
                            "Right-click the icon and choose Quit to stop it.")
        else:
            self.destroy()

    def launched_again(self):
        """The app was started while this copy is running. Normally that just
        brings the window forward; if the files have been updated since this
        copy started, it makes way for the new version instead."""
        if code_stamp() == self.code_stamp:
            self.show_window()
        elif not code_is_sound():
            self.show_window()
            self._append_log("An update was found but it has an error in it, so this copy keeps running.\n\n")
        elif self.busy:   # let the check that is running finish first
            self.restart_wanted = True
            self.show_window()
            self._append_log("Updated version found: restarting when this check finishes.\n\n")
        else:
            self.restart()

    def restart(self):
        """Close this copy and start the app afresh from the files on disk."""
        self._append_log("Updated version found: restarting.\n\n")
        if self.lock:   # let go of the "already running" lock so the new copy can take it
            try:
                self.lock.close()
            except OSError:
                pass
            self.lock = None
        self.destroy()
        subprocess.Popen([sys.executable, CODE_FILES[0]], cwd=CODE_DIR)

    def destroy(self):
        self.gone = True
        if self.tray:
            tray, self.tray = self.tray, None
            try:
                tray.stop()
            except Exception:
                pass
        super().destroy()

    # ----------------------------------------------------------- settings
    def load_settings(self):
        cfg = read_cfg()
        for key, var in self.set_vars.items():
            var.set("%g" % float(cfg.get(key, core.DEFAULTS[key])))
        for key, var in self.flag_vars.items():
            var.set(bool(cfg.get(key, core.DEFAULTS[key])))
        self.autostart_var.set(core.autostart_enabled())

        user = cfg.get("username")
        self.signin_label.configure(
            text=("Signing in as: %s (%s)" % (user, cfg.get("role", "lead"))) if user else "Not signed in yet")
        if cfg.get("reviewer_username") and core.saved_password("reviewer_password"):
            text = "Reviewer sign-in: %s" % cfg["reviewer_username"]
            if cfg.get("role", "lead") != "lead":
                text += "  (only used when the main sign-in is a lead)"
            elif not self.flag_vars["reviewer_fallback"].get():
                text += "  (switched off)"
        else:
            text = "Reviewer sign-in: not set - needed to grab reviewer books"
        self.reviewer_label.configure(text=text)

        today = datetime.now().strftime("%Y-%m-%d")
        coming = sorted(d for d in core.days_off() if d >= today)
        if coming:
            text = "%d coming up, next %s" % (len(coming), day_label(coming[0]))
        else:
            text = "None coming up. Add public holidays and leave so they come off the target."
        self.days_off_label.configure(text=text)

    def save_settings(self):
        cfg = read_cfg()
        try:
            values = {k: float(v.get()) for k, v in self.set_vars.items()}
        except ValueError:
            messagebox.showerror("Settings", "Please enter numbers only.")
            return
        must_be_positive = ("check_interval_minutes", "minutes_per_1000_names", "target_hours_per_week")
        if any(values[k] <= 0 for k in must_be_positive) or values["check_interval_minutes"] < 1:
            messagebox.showerror("Settings", "Values must be above zero, and the timer at least 1 minute.")
            return
        smallest, largest = values["min_book_individuals"], values["max_book_individuals"]
        if smallest < 0 or largest < 0 or (largest and smallest > largest):
            messagebox.showerror("Settings", "The book sizes must be 0 or more, and the smallest "
                                             "no bigger than the largest. Use 0 for no limit.")
            return
        cfg.update({k: (int(v) if v == int(v) else v) for k, v in values.items()})
        for key, var in self.flag_vars.items():
            cfg[key] = bool(var.get())
        write_cfg(cfg)
        if self.autostart_var.get() != core.autostart_enabled():
            if not core.set_autostart(self.autostart_var.get()):
                messagebox.showerror("Settings", "Could not change the Windows Startup folder." if WINDOWS
                                     else "Could not change the desktop's autostart folder.")
        self.load_settings()
        if self.next_at:
            self.next_at = time.time() + values["check_interval_minutes"] * 60
        core.write_period_files(read_log(), datetime.now())
        self.live_on = core.flag("live_updates")
        self.refresh()
        self.apply_widget()
        self.status.configure(text="Settings saved")

    def ask_credentials(self, force=False):
        """Returns (username, password, role) or None if cancelled."""
        password = core.saved_password("password") or self.password
        cfg = read_cfg()
        if cfg.get("username") and password and not force:
            return cfg["username"], password, cfg.get("role", "lead")

        self.show_window()   # the question must not open behind a hidden window
        win = tk.Toplevel(self)
        win.title("Sign in to booktotree")
        win.configure(bg=PAGE)
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=20)
        body.pack()
        user_var = tk.StringVar(value=cfg.get("username", ""))
        pass_var = tk.StringVar()
        role_var = tk.StringVar(value=cfg.get("role", "lead"))
        save_var = tk.BooleanVar(value=True)
        ttk.Label(body, text="Username or email").grid(row=0, column=0, sticky="w", pady=4)
        user_entry = ttk.Entry(body, textvariable=user_var, width=28)
        user_entry.grid(row=0, column=1, padx=8)
        ttk.Label(body, text="Password").grid(row=1, column=0, sticky="w", pady=4)
        pass_entry = ttk.Entry(body, textvariable=pass_var, show="*", width=28)
        pass_entry.grid(row=1, column=1, padx=8)
        ttk.Label(body, text="Sign in as").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(body, textvariable=role_var, state="readonly", width=12,
                     values=["lead", "reviewer", "admin"]).grid(row=2, column=1, sticky="w", padx=8)
        ttk.Checkbutton(body, text="Remember on this laptop (kept in %s)" % core.password_store(),
                        variable=save_var).grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 12))
        result = {}

        def ok(*_):
            if not user_var.get().strip() or not pass_var.get():
                return
            result["v"] = (user_var.get().strip(), pass_var.get(), role_var.get())
            win.destroy()

        ttk.Button(body, text="Sign in", style="Accent.TButton", command=ok).grid(row=4, column=1, sticky="e")
        win.bind("<Return>", ok)
        (pass_entry if user_var.get() else user_entry).focus_set()
        self.wait_window(win)

        if "v" not in result:
            return None
        username, password, role = result["v"]
        cfg = read_cfg()
        cfg.update({"username": username, "role": role})
        write_cfg(cfg)
        if save_var.get():
            core.save_password("password", username, password)
            self.password = None
        else:
            core.forget_password("password")
            self.password = password
        self.load_settings()
        self.paused = False
        if force:
            self.after(100, self.check_now)
        return username, password, role

    def ask_reviewer(self):
        """Save, change or remove the second (reviewer) sign-in."""
        saved = bool(read_cfg().get("reviewer_username") and core.saved_password("reviewer_password"))
        cfg = read_cfg()
        win = tk.Toplevel(self)
        win.title("Reviewer sign-in")
        win.configure(bg=PAGE)
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=20)
        body.pack()
        ttk.Label(body, justify="left", style="Muted.TLabel", text=(
            "Your sign-in for the reviewer role. It is used only to grab a book:\n"
            "when you are not holding one as reviewer, it signs in as reviewer,\n"
            "takes a reviewer book and signs out again.")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        user_var = tk.StringVar(value=cfg.get("reviewer_username", ""))
        pass_var = tk.StringVar()
        ttk.Label(body, text="Reviewer username or email").grid(row=1, column=0, sticky="w", pady=4)
        user_entry = ttk.Entry(body, textvariable=user_var, width=28)
        user_entry.grid(row=1, column=1, padx=8)
        ttk.Label(body, text="Reviewer password").grid(row=2, column=0, sticky="w", pady=4)
        pass_entry = ttk.Entry(body, textvariable=pass_var, show="*", width=28)
        pass_entry.grid(row=2, column=1, padx=8)
        ttk.Label(body, text="The password is kept in %s on this laptop." % core.password_store(),
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 12))
        result = {}

        def ok(*_):
            if not user_var.get().strip() or not pass_var.get():
                return
            result["v"] = (user_var.get().strip(), pass_var.get())
            win.destroy()

        def remove():
            result["v"] = None
            win.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e")
        if saved:
            ttk.Button(buttons, text="Remove", command=remove).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Save", style="Accent.TButton", command=ok).pack(side="left")
        win.bind("<Return>", ok)
        (pass_entry if user_var.get() else user_entry).focus_set()
        self.wait_window(win)

        if "v" not in result:
            return
        cfg = read_cfg()
        if result["v"] is None:
            cfg.pop("reviewer_username", None)
            write_cfg(cfg)
            core.forget_password("reviewer_password")
            message = "Reviewer sign-in removed"
        else:
            username, password = result["v"]
            cfg["reviewer_username"] = username
            cfg["reviewer_fallback"] = True
            write_cfg(cfg)
            core.save_password("reviewer_password", username, password)
            message = "Reviewer sign-in saved"
        self.load_settings()
        self.status.configure(text=message)

    def edit_days_off(self):
        """Add and remove days off: public holidays and leave."""
        days = sorted(core.days_off())
        win = tk.Toplevel(self)
        win.title("Days off")
        win.configure(bg=PAGE)
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=20)
        body.pack()
        per_day = fmt_hours(core.get_setting("target_hours_per_week") / 5.0)
        ttk.Label(body, justify="left", style="Muted.TLabel", text=(
            "Public holidays and leave. Each weekday listed takes %s hours off\n"
            "the target of its week and its pay period." % per_day)).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        listbox = tk.Listbox(body, height=9, width=34, selectmode="extended", activestyle="none",
                             bg=SURFACE, fg=INK, relief="flat", highlightthickness=1,
                             highlightbackground=EDGE, highlightcolor=EDGE,
                             selectbackground=SELECT, selectforeground=INK, font=ui(10))
        listbox.grid(row=1, column=0, columnspan=2, sticky="ew")
        ttk.Label(body, text="Add a day (YYYY-MM-DD)").grid(row=2, column=0, sticky="w", pady=(10, 4))
        day_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        entry = ttk.Entry(body, textvariable=day_var, width=14)
        entry.grid(row=2, column=1, sticky="e", pady=(10, 4))

        def show():
            listbox.delete(0, "end")
            for d in days:
                weekend = datetime.strptime(d, "%Y-%m-%d").weekday() >= 5
                listbox.insert("end", day_label(d) + ("   (weekend: no effect)" if weekend else ""))

        def save():
            cfg = read_cfg()
            cfg["days_off"] = days
            write_cfg(cfg)
            show()

        def add(*_):
            text = day_var.get().strip()
            for form in ("%Y-%m-%d", "%d/%m/%Y"):
                try:
                    day = datetime.strptime(text, form).strftime("%Y-%m-%d")
                    break
                except ValueError:
                    continue
            else:
                messagebox.showerror("Days off", "Type the day as YYYY-MM-DD, for example 2026-12-25.",
                                     parent=win)
                return
            if day not in days:
                days.append(day)
                days.sort()
                save()

        def remove():
            for i in reversed(listbox.curselection()):
                del days[i]
            save()

        buttons = ttk.Frame(body)
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(buttons, text="Add", command=add).pack(side="left")
        ttk.Button(buttons, text="Remove selected", command=remove).pack(side="left", padx=8)
        ttk.Button(buttons, text="Close", command=win.destroy).pack(side="right")
        entry.bind("<Return>", add)
        show()
        entry.focus_set()
        self.wait_window(win)

        core.write_period_files(read_log(), datetime.now())   # targets may have changed
        self.load_settings()
        self.refresh()

    # ------------------------------------------------------------ checking
    def check_now(self):
        if self.busy:
            return
        creds = self.ask_credentials()
        if not creds:
            self.paused = True
            self.health = "idle"
            self.last_msg = "Not signed in - open Settings to sign in"
            self._show_status(self.last_msg)
            return
        self.creds = creds
        self.busy = True
        self.health = "busy"
        self.check_btn.configure(state="disabled")
        self._show_status("Checking the server...")
        self.q.put(("log", "=== Check at %s ===\n" % datetime.now().strftime("%Y-%m-%d %H:%M")))
        threading.Thread(target=self._worker, args=creds, daemon=True).start()

    def _worker(self, username, password, role):
        try:
            with contextlib.redirect_stdout(QueueWriter(self.q)):
                result = core.run_once(username, password, role)
            self.q.put(("done", result))
        except core.SignInRejected as e:
            self.q.put(("rejected", str(e)))
        except Exception as e:  # keep the window alive whatever happens
            self.q.put(("error", str(e)))

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "show":      # from the icon by the clock
                    self.show_window()
                elif kind == "launched":  # the app was started again
                    self.launched_again()
                elif kind == "check":
                    self.check_now()
                elif kind == "widget":    # the tick in the icon's menu
                    self.set_widget(not core.flag("show_widget"))
                elif kind == "quit":
                    self.destroy()
                elif kind == "feed_state":   # the live feed connected or dropped
                    self.feed_up = bool(payload)
                    self.show_site()
                elif kind == "feed_hold":    # progress on the book in hand
                    self.feed_hold(payload)
                elif kind == "feed_free":    # a book this account could take
                    self.feed_free(payload)
                elif kind == "feed":         # something else worth a check
                    self.feed_check(payload)
                else:
                    self._finished(kind, payload)
                    if self.restart_wanted and not self.gone:
                        self.restart()
                if self.gone:
                    return
        except queue.Empty:
            pass
        self.after(200, self._poll)

    # ----------------------------------------------------------- live feed
    def _listen(self):
        """In the background: follow the site's live feed (the one that keeps
        its own pages up to date) and leave a note in the queue when a book
        this account could take comes free, or the book in hand changes. It
        only ever reads; the check that follows does the rest."""
        wait = 5
        while not self.gone:
            time.sleep(wait)
            creds = self.creds
            if self.gone:
                return
            if not (self.live_on and creds and self.last_check_done) or self.paused:
                wait = 5
                continue
            username, password, role = creds
            token = None
            started = time.time()
            try:
                token, user = core.sign_in_once(username, password, role)
                self.q.put(("feed_state", True))
                for message in core.feed(token):
                    if self.gone or self.paused or not self.live_on or self.creds != creds:
                        break
                    self._feed_message(message, user, role, token)
            except core.SignInRejected:
                started = 0.0   # the next check tells the user; don't keep trying meanwhile
                wait = 450
            except Exception:
                pass
            finally:
                if token:
                    core.sign_out(token, role)
                if not self.gone:
                    self.q.put(("feed_state", False))
            # A feed that stayed up reconnects soon; one that keeps failing backs off.
            wait = 5 if time.time() - started > 120 else min(max(wait, 5) * 2, 900)

    def _feed_message(self, message, user, role, token):
        """One message from the live feed. Most only name the book that
        changed; that book is then looked up - but only when it could matter
        to me (it is the one I hold, or I am free to take a book), and never
        in a flurry."""
        book = core.feed_book(message)
        if not book:
            book_id = core.feed_book_id(message)
            if book_id is None:
                return
            mine = str(book_id) in {str(h.get("book_id")) for h in self.site.get("holds") or []}
            if not (mine or self.grab_open):
                return
            now = time.time()
            self.feed_lookups = [(b, t) for b, t in self.feed_lookups if now - t < 60]
            if len(self.feed_lookups) >= 12 or any(b == book_id and now - t < 10 for b, t in self.feed_lookups):
                return
            self.feed_lookups.append((book_id, now))
            book = core.fetch_book(book_id, token, role)
        if book:
            self._feed_book(book, user, role)

    def _feed_book(self, book, user, role):
        """One book changed on the site: is that of any interest to me?"""
        site = self.site
        ids = set(site.get("my_ids") or []) | {user.get("id")}
        holder = (book.get("lock") or {}).get("heldById")
        title = book.get("title") or "a book"
        if str(book.get("id")) in {str(h.get("book_id")) for h in site.get("holds") or []}:
            if holder in ids:
                self.q.put(("feed_hold", book))
            else:
                self.q.put(("feed", "you are no longer holding %s" % title))
        elif holder in ids:
            self.q.put(("feed", "you are now holding %s" % title))
        elif core.free_books([book], user, role):
            self.q.put(("feed_free", role))
        elif role == "lead" and core.free_books([book], user, "reviewer"):
            self.q.put(("feed_free", "reviewer"))

    def feed_hold(self, book):
        """The book in hand moved on: show the new progress without a check."""
        fresh = core.my_holds([book], set(self.site.get("my_ids") or []))
        if fresh:
            holds = [fresh[0] if str(h.get("book_id")) == str(fresh[0]["book_id"]) else h
                     for h in self.site.get("holds") or []]
            self.site = dict(self.site, holds=holds)
            self.show_site()

    def feed_free(self, role):
        """A book came free. Worth a check only if that check would take it."""
        if not core.auto_claim_enabled():
            return
        holds = self.site.get("holds") or []
        if role == (self.site.get("role") or read_cfg().get("role", "lead")):
            if any(h.get("role") == role for h in holds):
                return
        elif any(h.get("role") == "reviewer" for h in holds) or not core.reviewer_sign_in():
            return                                   # a reviewer book: only when holding none as reviewer
        self.feed_check("a %s book is free to take" % role)

    def feed_check(self, why):
        """Check now because of the live feed - but not in a flurry."""
        if self.busy or self.paused or self.gone:
            return
        now = time.time()
        wait = FEED_GAP - (now - self.last_check_done)
        if wait > 0:
            if not self.feed_pending:
                self.feed_pending = True
                self.after(int(wait * 1000) + 200, lambda: self._feed_later(why))
            return
        self.feed_checks = [t for t in self.feed_checks if now - t < FEED_LIMIT[1]]
        if len(self.feed_checks) >= FEED_LIMIT[0]:
            return   # the timer carries on as usual
        self.feed_checks.append(now)
        self._append_log("Live update: %s.\n" % why)
        self.check_now()

    def _feed_later(self, why):
        self.feed_pending = False
        self.feed_check(why)

    def _finished(self, kind, payload):
        self.busy = False
        self.last_check_done = time.time()
        self.check_btn.configure(state="normal")
        self.next_at = time.time() + core.get_interval() * 60
        stamp = datetime.now().strftime("%H:%M")
        if kind == "done":
            self.health = "ok"
            self.last_msg = "Last check %s" % stamp
            grabbed = (payload or {}).get("grabbed")
            every = (payload or {}).get("grabbed_all") or ([grabbed] if grabbed else [])
            notes = []
            if every:
                self.last_msg += " - grabbed a book" if len(every) == 1 else " - grabbed %d books" % len(every)
                if core.flag("notify_on_grab"):
                    for g in every:
                        notes.append(("booktotree grabbed a book for you", "%s\n%s individuals, as %s" % (
                            g["title"], "{:,}".format(g["individuals"]), g["role"])))
            notes += [(a["title"], a["message"]) for a in (payload or {}).get("alerts") or []]
            for i, (title, message) in enumerate(notes[:3]):   # one after another, not on top of each other
                self.after(i * 6000, lambda t=title, m=message: self.notify(t, m))
            self.refresh()
        elif kind == "rejected":
            self.paused = True
            self.health = "bad"
            self.last_msg = "Sign-in rejected"
            self._append_log("Sign-in was rejected: %s\n" % payload)
            self.show_window()
            messagebox.showerror("Sign-in rejected",
                                 "The server did not accept the username or password.\n"
                                 "Open Settings and choose Change sign-in.")
        else:
            self.health = "bad"
            self.last_msg = "Check failed at %s (will retry)" % stamp
            self._append_log("Error: %s\n" % payload)
        self._append_log("\n")
        self._show_status(self.last_msg)   # at once, not at the next tick of the clock

    def _show_status(self, text):
        self.status.configure(text=text)
        self.dot.delete("all")
        self.dot.create_oval(1, 1, 9, 9, fill=STATUS[self.health], outline="")

    def _tick(self):
        if not self.busy:
            if self.paused:
                self._show_status(self.last_msg or "Paused")
            elif self.next_at:
                left = int(self.next_at - time.time())
                if left <= 0:
                    self.check_now()
                else:
                    self._show_status("%s  |  next check in %d:%02d" % (self.last_msg, left // 60, left % 60))
        if datetime.now().strftime("%Y-%m-%d") != self.shown_day:   # midnight: "today" starts again
            self.refresh()
        elif time.time() - self.site_shown_at >= 30:   # the time left on a hold runs down
            self.show_site()
        self.after(1000, self._tick)

    # ------------------------------------------------------------ activity
    def _show_log(self, text):
        box = self.log_text
        box.configure(state="normal")
        box.insert("end", text)
        if int(box.index("end-1c").split(".")[0]) > 4000:   # don't grow for ever
            box.delete("1.0", "1000.0")
        box.see("end")
        box.configure(state="disabled")

    def _append_log(self, text):
        """Show a line on the Activity tab and keep it in activity_log.txt."""
        self._show_log(text)
        try:
            with open(core.ACTIVITY_LOG, "a", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass

    def _load_activity(self):
        """Put what happened before this start (overnight, say) on the tab,
        and stop the file growing without limit."""
        try:
            with open(core.ACTIVITY_LOG, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return
        if len(text) > 1000000:   # keep the most recent part
            text = text[-300000:]
            text = text[text.find("\n") + 1:]
            try:
                with open(core.ACTIVITY_LOG, "w", encoding="utf-8") as f:
                    f.write(text)
            except OSError:
                pass
        self._show_log("".join(text.splitlines(True)[-400:]))

    # ------------------------------------------------------------- display
    def refresh(self):
        self.log = read_log()
        now = datetime.now()
        self.shown_day = now.strftime("%Y-%m-%d")
        credits = core.credits_in(self.log)
        for kind, (span_of, _folder) in core.SPANS.items():
            current = span_of(now)
            found = {current} | {span_of(d) for d, _e, _r in credits}
            box = self.boxes[kind]
            shown = self.spans.get(kind, [])
            selected = box.current()
            keep = shown[selected] if 0 <= selected < len(shown) else current
            spans = sorted(found, reverse=True)
            self.spans[kind] = spans
            box.configure(values=[span_label(s) + ("  (current)" if s == current else "") for s in spans])
            box.current(spans.index(keep) if keep in spans else 0)

        # Today and this week: the Today tile, the floating panel and the icon.
        week = core.pace(self.log, core.week_of(now), now)
        self.glance = {"today": week["today"], "week": week["done"], "week_target": week["target"],
                       "today_target": core.target_minutes((self.shown_day, self.shown_day))}
        for key, span in (("site_week", core.week_of(now)), ("site_period", core.period_of(now))):
            seconds = core.site_seconds(self.log, *span)
            self.glance[key] = fmt_spent(seconds) if seconds else "-"
        self.site = core.read_status()
        self.show_today(now)
        self.show_period()
        self.show_all()
        self.show_site()
        self._update_tray()

    def _update_tray(self):
        """Hovering over the icon by the clock shows today and this week."""
        if self.tray:
            try:
                g = self.glance
                title = "booktotree - today %s hrs, this week %s of %s hrs" % (
                    fmt_hours(g["today"] / 60), fmt_hours(g["week"] / 60), fmt_hours(g["week_target"] / 60))
                if g.get("book_state") in ("soon", "expired"):
                    title += " - hold: " + g.get("book_text", "")
                self.tray.title = title[:120]   # Windows cuts a longer one short
            except Exception:
                pass

    def pick(self, kind):
        """A week or a pay period was chosen from its selector."""
        self.view.set(kind)
        self.show_period()

    def show_today(self, now):
        done, target = self.glance["today"], self.glance["today_target"]
        p = self.p_today
        p["caption"].configure(text="Today  ·  %s" % now.strftime("%a %d %b").replace(" 0", " "))
        p["value"].configure(text="%.2f hrs" % (done / 60))
        if target > 0:
            p["of"].configure(text="of %s" % fmt_hours(target / 60))
            if done > target:
                note = "Day's target reached, %s hrs over" % fmt_hours((done - target) / 60)
            else:
                note = "%s hrs to go for the day" % fmt_hours((target - done) / 60)
        else:
            p["of"].configure(text="")
            weekend = now.weekday() >= 5
            note = "No target today: %s" % ("weekend" if weekend else "day off")
        p["note"].configure(text=note)
        spent = core.site_seconds(self.log, self.shown_day, self.shown_day)
        p["spent"].configure(text="%s on the site, by its own timer" % fmt_spent(spent) if spent else "")
        p["parts"] = meter_parts(done, target)
        self._draw_panel(p)

    def show_period(self):
        kind = self.view.get()
        span_of = core.SPANS[kind][0]
        period = self.spans[kind][self.boxes[kind].current()]
        now = datetime.now()
        rate = core.get_setting("minutes_per_1000_names")
        target = core.target_minutes(period)
        entries = core.credits_in(self.log, period)   # one for each review dated in it
        names = sum(e.get("individuals", 0) for _d, e, _r in entries)
        done = names / 1000.0 * rate
        left = max(0.0, target - done)
        over = done - target if done > target > 0 else 0.0
        current = period == span_of(now)

        # The big tile for the chosen week or pay period.
        p = self.p_span
        p["caption"].configure(text="%s  ·  %s" % ("Week" if kind == "week" else "Pay period", span_label(period)))
        p["value"].configure(text="%.2f hrs" % (done / 60))
        p["of"].configure(text="of %s" % fmt_hours(target / 60) if target > 0 else "")
        off = core.span_days_off(period)
        if target <= 0:
            text = "No target: every working day here is a day off"
        else:
            text = "%.1f%% of the %s hour target" % (done / target * 100, fmt_hours(target / 60))
            if kind == "period" or off:
                working = core.span_weekdays(period)
                text += "  (%s hrs a day x %d working day%s%s)" % (
                    fmt_hours(core.get_setting("target_hours_per_week") / 5.0), working,
                    "" if working == 1 else "s",
                    ", %d day%s off" % (off, "" if off == 1 else "s") if off else "")
            if over:
                text += "  -  %s hrs over (blue)" % fmt_hours(over / 60)
        p["note"].configure(text=text)
        # What the site's own timer recorded in this week or pay period. It
        # only runs while a book's tab is in front, and nothing is credited from it.
        spent = core.site_seconds(self.log, period[0], period[1])
        self.c_site[0].configure(text=fmt_spent(spent) if spent else "-")
        if spent:
            note = "%.0f%% of the time credited" % (spent / 60.0 / done * 100) if done > 0 else "the site's own timer"
        else:
            note = "nothing timed yet" if period[1] >= self.shown_day else "no timings kept for this one"
        self.c_site[1].configure(text=note)
        p["parts"] = meter_parts(done, target)
        self._draw_panel(p)
        self.progress_label = p["note"]

        # The four small figures.
        if over:
            self.c_left[2].configure(text="Time over")
            self.c_left[0].configure(text="%.2f hrs" % (over / 60))
            self.c_left[1].configure(text="%d minutes past the target" % round(over))
            names_note = "target reached, {:,} extra".format(int(round(over / rate * 1000)))
        else:
            self.c_left[2].configure(text="Time left")
            self.c_left[0].configure(text="%.2f hrs" % (left / 60))
            self.c_left[1].configure(text="%d minutes" % round(left))
            names_note = "{:,} more to reach target".format(int(round(left / rate * 1000)))
        self.c_names[0].configure(text="{:,}".format(names))
        self.c_names[1].configure(text=names_note)
        self.c_books[0].configure(text=str(len(entries)))
        self.c_books[1].configure(text=(core.stage_counts(entries) or "%.2f hrs a review on average"
                                        % (done / 60 / len(entries))) if entries else "none yet")
        if not current:
            self.c_pace[0].configure(text="-")
            self.c_pace[1].configure(text="this one has ended" if period[1] < self.shown_day else "not started yet")
        else:
            pace = core.pace(self.log, period, now)
            if pace["target"] <= 0 or pace["left"] <= 0:
                self.c_pace[0].configure(text="0.00 hrs")
                self.c_pace[1].configure(text="target reached" if pace["target"] > 0 else "no target")
            else:
                self.c_pace[0].configure(text="%.2f hrs" % (pace["per_day"] / 60))
                self.c_pace[1].configure(text="over the %d %s%s left" % (
                    pace["days"], "working day" if pace["working"] else "day", "" if pace["days"] == 1 else "s"))

        tree = self.period_tree
        tree.delete(*tree.get_children())
        for i, (d, e, r) in enumerate(entries):
            m = e.get("individuals", 0) / 1000.0 * rate
            seconds = int(r.get("seconds") or 0)
            tree.insert("", "end", tags=("stripe",) if i % 2 else (), values=(
                e.get("title"), "{:,}".format(e.get("individuals", 0)),
                d.strftime("%Y-%m-%d"), "%.1f" % m, "%.2f" % (m / 60), r.get("stage") or "",
                r.get("tier") or "",                # lead or reviewer, from the review history
                fmt_spent(seconds) if seconds else "", "done"))
        if current:
            # A book in hand is held as lead or as reviewer: the site's list of holds says which.
            held_as = {str(h.get("book_id")): h.get("role") or "" for h in self.site.get("holds") or []}
            for e in self.log.values():
                if e.get("currently_working_on"):   # a book reviewed before counts again when reviewed again
                    m = e.get("individuals", 0) / 1000.0 * rate
                    tree.insert("", "end", tags=("progress",), values=(
                        e.get("title"), "{:,}".format(e.get("individuals", 0)), "",
                        "%.1f" % m, "%.2f" % (m / 60), "", held_as.get(str(e.get("book_id")), ""),
                        "", "in progress"))

    def show_all(self):
        tree = self.all_tree
        tree.delete(*tree.get_children())
        wanted = self.find_var.get().strip().lower()
        def last_review(e):   # a book reviewed again moves back to the top
            credits = core.entry_credits(e)
            return credits[-1][0].strftime("%Y-%m-%d %H:%M") if credits else ""

        last = {id(e): last_review(e) for e in self.log.values()}
        rows = sorted(self.log.values(), key=lambda e: (last[id(e)] or "9999"), reverse=True)
        shown = [e for e in rows if wanted in str(e.get("title", "")).lower()] if wanted else rows
        for i, e in enumerate(shown):
            status = "working on it" if e.get("currently_working_on") else (e.get("status") or "")
            tree.insert("", "end", tags=("stripe",) if i % 2 else (), values=(
                e.get("title"), "{:,}".format(e.get("individuals", 0)), status,
                core.entry_stages(e), core.entry_tiers(e),
                last[id(e)][:10], e.get("last_checked", "")))
        total = sum(e.get("individuals", 0) for e in shown)
        if wanted:
            text = "{} of {} books match, {:,} individuals".format(len(shown), len(rows), total)
        else:
            text = "{} books, {:,} individuals in total".format(len(rows), total)
        self.all_total.configure(text=text)

    # --------------------------------------------------------- on the site
    def _hold_state(self, hold, now):
        """(dot colour key, the full sentence, the few words for the panel)."""
        left = core.hold_seconds_left(hold, now)
        if left is None:
            return "idle", "The site did not say when this hold ends", "held"
        ends = core.parse_when(hold.get("expires_at"))
        when = "%s %d %s, %s" % (ends.strftime("%a"), ends.day, ends.strftime("%b"), ends.strftime("%H:%M"))
        if left <= 0:
            return "bad", "The hold expired on %s: someone else can take the book now" % when, "hold expired"
        text = "Hold ends in %s  (%s)" % (core.fmt_left(left), when)
        if left <= core.HOLD_WARNING_HOURS * 3600:
            return "busy", "%s  -  under %d hours left" % (text, core.HOLD_WARNING_HOURS), core.fmt_left(left) + " left"
        return "ok", text, core.fmt_left(left) + " left"

    def _site_glance(self):
        """The two lines the floating panel shows about the site."""
        site, now = self.site, datetime.now()
        holds = site.get("holds") or []
        state = "none"
        if not site:
            book = "-"
        elif holds:
            def left(h):
                seconds = core.hold_seconds_left(h, now)
                return float("inf") if seconds is None else seconds
            key, _full, short = self._hold_state(min(holds, key=left), now)
            state = {"busy": "soon", "bad": "expired"}.get(key, "ok")
            book = short if len(holds) == 1 else "%d held  ·  %s" % (len(holds), short)
        else:
            free = sum((f or {}).get("count") or 0 for f in (site.get("free") or {}).values())
            book = "none held  ·  %s free" % (free or "none")
        rank = site.get("rank") or {}
        places = ["%s %s" % (core.ordinal(rank[key]["place"]), label)
                  for key, label in (("today", "today"), ("week", "this week"))
                  if (rank.get(key) or {}).get("place")]
        return {"book_text": book, "book_state": state, "rank_text": "  ·  ".join(places) or "-"}

    def show_site(self):
        """The 'On the site' tab, and the same facts on the floating panel."""
        self.site_shown_at = time.time()
        site, now = self.site, datetime.now()
        rate = core.get_setting("minutes_per_1000_names")

        # The book, or books, in hand.
        for child in self.hold_rows.winfo_children():
            child.destroy()
        holds = site.get("holds") or []
        main_role = site.get("role") or read_cfg().get("role", "lead")
        self.grab_open = bool(site) and core.auto_claim_enabled() and (
            not any(h.get("role") == main_role for h in holds)
            or (main_role == "lead" and not any(h.get("role") == "reviewer" for h in holds)
                and bool(core.reviewer_sign_in())))
        if not holds:
            if not site:
                title, small = "-", "This fills in at the first check."
            else:
                title = "You are not holding a book"
                small = ("The next check grabs the biggest free book for you." if core.auto_claim_enabled()
                         else "Grabbing a book automatically is switched off.")
            ttk.Label(self.hold_rows, text=title, style="Stat.TLabel").pack(anchor="w")
            ttk.Label(self.hold_rows, text=small, style="Caption.TLabel").pack(anchor="w")
        for i, h in enumerate(holds):
            ttk.Label(self.hold_rows, text=h.get("title"), style="Stat.TLabel", wraplength=840,
                      justify="left").pack(anchor="w", pady=(10 if i else 0, 0))
            names = h.get("individuals") or 0
            facts = ["{:,} individuals".format(names),
                     "worth %s hrs" % fmt_hours(names / 1000.0 * rate / 60),
                     "%s stage" % h["stage"] if h.get("stage") else "",
                     "held as %s" % h["role"] if h.get("role") else "",
                     core.hold_progress(h)]
            ttk.Label(self.hold_rows, text="  ·  ".join(f for f in facts if f),
                      style="Caption.TLabel").pack(anchor="w")
            key, text, _short = self._hold_state(h, now)
            line = tk.Frame(self.hold_rows, bg=SURFACE)
            line.pack(anchor="w", pady=(5, 0))
            dot = tk.Canvas(line, width=10, height=10, bg=SURFACE, highlightthickness=0)
            dot.create_oval(1, 1, 9, 9, fill=STATUS[key], outline="")
            dot.pack(side="left", padx=(0, 7))
            ttk.Label(line, text=text, style="Body.TLabel").pack(side="left")

        # Books free to take: this sign-in's, with the reviewer's underneath.
        free = site.get("free") or {}
        role = site.get("role") or read_cfg().get("role", "lead")
        mine = free.get(role)
        self.c_free[2].configure(text="Free %s books" % role)
        if mine is None:
            self.c_free[0].configure(text="-")
            self.c_free[1].configure(text="")
        else:
            notes = []
            if mine.get("count"):
                notes.append("largest {:,} individuals".format(mine.get("largest") or 0))
            other = free.get("reviewer") if role != "reviewer" else None
            if other is not None:
                count = other.get("count") or 0
                notes.append("%d reviewer book%s free%s" % (
                    count, "" if count == 1 else "s",
                    ", largest {:,}".format(other.get("largest") or 0) if count else ""))
            self.c_free[0].configure(text=str(mine.get("count") or 0))
            self.c_free[1].configure(text="; ".join(notes))

        # Leaderboard: a book counts once for each stage it is reviewed at.
        rank = site.get("rank") or {}
        for key, card in self.c_place.items():
            r = rank.get(key)
            if not r:
                card[0].configure(text="-")
                card[1].configure(text="")
                continue
            count = r.get("count") or 0
            notes = ["%d review%s" % (count, "" if count == 1 else "s")]
            if key == "all_time" and r.get("active_days"):
                notes.append("%d active days" % r["active_days"])
            elif r.get("team") is not None:
                notes.append("team %d" % r["team"])
            card[0].configure(text=core.rank_text(rank, key) or "-")
            card[1].configure(text="  ·  ".join(notes))

        # Follow-ups raised on my work, newest first.
        tree = self.follow_tree
        tree.delete(*tree.get_children())
        follow_ups = [f for f in site.get("follow_ups") or [] if isinstance(f, dict)]
        for i, f in enumerate(follow_ups):
            when = core.parse_when(f.get("at"))
            tree.insert("", "end", iid=str(i), tags=("stripe",) if i % 2 else (), values=(
                when.strftime("%Y-%m-%d") if when else "", core.follow_up_kind(f.get("kind")).capitalize(),
                f.get("book"), f.get("person"), f.get("problem"), f.get("by")))
        self.follow_head.configure(text="Follow-ups on your work  ·  %d" % len(follow_ups))

        live = "connected" if self.feed_up else ("waiting to connect" if self.live_on else "switched off")
        seen = ("As of the check at %s.  " % site["updated"][-5:]) if site.get("updated") else ""
        self.site_note.configure(text="%sLive updates: %s" % (seen, live))

        self.glance.update(self._site_glance())
        if self.widget:
            self.widget.show(self.glance)

    def read_follow_up(self, _event=None):
        """Show the chosen follow-up in full."""
        chosen = self.follow_tree.selection()
        follow_ups = [f for f in self.site.get("follow_ups") or [] if isinstance(f, dict)]
        if not chosen or int(chosen[0]) >= len(follow_ups):
            return
        f = follow_ups[int(chosen[0])]
        when = core.parse_when(f.get("at"))
        lines = ["%s, raised by %s%s" % (core.follow_up_kind(f.get("kind")).capitalize(), f.get("by") or "a lead",
                                         when.strftime(" on %d %b %Y") if when else ""),
                 "", "Book: %s" % (f.get("book") or "-")]
        if f.get("person"):
            lines.append("Person: %s" % f["person"])
        lines += ["", "Problem: %s" % (f.get("problem") or "(no description)")]
        if f.get("note"):
            lines += ["", "Note: %s" % f["note"]]
        messagebox.showinfo("Follow-up", "\n".join(lines), parent=self)


def main():
    # Only one copy: a second would check the server and grab books as well.
    lock = core.single_instance()
    if lock is False:
        return   # already running; it has been asked to show its window
    app = App(lock)
    try:
        app.mainloop()
    finally:
        # However the window ended, take the icon down with it, so no unseen
        # copy is left behind holding the "already running" lock.
        tray, app.tray = app.tray, None
        if tray:
            try:
                tray.stop()
            except Exception:
                pass


if __name__ == "__main__":
    main()
