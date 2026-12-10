#!/usr/bin/env python3
"""
booktotree records counter - window version
-------------------------------------------
Shows your progress for a week or a pay period (time done, time left, books
done, the pace needed), every book you have worked on, and lets you change
the settings and check the server on demand. It keeps checking on the timer
for as long as it is running: closing the window leaves it running as an
icon by the clock (right-click the icon to quit).

Run:  python booktotree_gui.py      (or double-click booktotree_autorun.bat)
Needs booktotree_counter.py in the same folder. The icon by the clock and the
notifications need the pystray package (pip install pystray); without it the
window still works, but it stops when it is closed.
"""

import contextlib
import json
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import booktotree_counter as core

try:  # the icon by the clock, and notifications
    import pystray
    from PIL import Image, ImageDraw, ImageFont, ImageTk
except Exception:  # not installed, or no desktop to show an icon on
    pystray = None

GREEN = "#2f6b4f"   # progress up to the target
BLUE = "#2563eb"    # progress beyond the target
TROUGH = "#e5e7eb"
MUTED = "#6b7280"
BG = "#f6f5f1"
APP_NAME = "booktotree records counter"

read_cfg = core.read_config
write_cfg = core.write_config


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


def day_label(day):
    """'2026-12-25' -> 'Fri 25 Dec 2026'."""
    return datetime.strptime(day, "%Y-%m-%d").strftime("%a %d %b %Y")


def make_icon(size=64):
    """The app's icon: 'bt' in white on a green tile."""
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=GREEN)
    try:
        font = ImageFont.truetype("segoeuib.ttf", int(size * 0.52))
        draw.text((size / 2, size / 2 - size * 0.04), "bt", fill="white", font=font, anchor="mm")
    except (OSError, ValueError):  # font not on this computer: a plain white bar will do
        draw.rectangle((size * 0.25, size * 0.42, size * 0.75, size * 0.58), fill="white")
    return image


class QueueWriter:
    """File-like object that sends printed text to the window's log."""

    def __init__(self, q):
        self.q = q

    def write(self, text):
        if text:
            self.q.put(("log", text))

    def flush(self):
        pass


class App(tk.Tk):
    def __init__(self, lock=None):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("920x620")
        self.minsize(900, 600)
        self.configure(bg=BG)

        self.q = queue.Queue()
        self.busy = False
        self.paused = False
        self.next_at = None
        self.last_msg = ""
        self.password = None          # kept in memory only if not saved
        self.spans = {}               # "week" / "period" -> spans in the selector
        self.boxes = {}               # "week" / "period" -> its selector
        self.log = {}
        self.tray = None              # the icon by the clock, when available
        self.tray_hint_shown = False

        self._style()
        self._build()
        self._load_activity()
        self._start_tray()
        self.refresh()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if lock:  # a second copy being started brings this window forward instead
            core.answer_other_copies(lock, lambda: self.q.put(("show", None)))
        self.after(200, self._poll)
        self.after(1000, self._tick)
        self.after(400, self.check_now)

    # ------------------------------------------------------------- layout
    def _style(self):
        st = ttk.Style(self)
        if "clam" in st.theme_names():
            st.theme_use("clam")
        st.configure(".", background=BG, font=("Segoe UI", 10))
        st.configure("TNotebook", background=BG)
        st.configure("Card.TFrame", background="white", relief="solid", borderwidth=1)
        st.configure("CardTitle.TLabel", background="white", foreground=MUTED, font=("Segoe UI", 9))
        st.configure("CardValue.TLabel", background="white", font=("Segoe UI", 18, "bold"))
        st.configure("CardSub.TLabel", background="white", foreground=MUTED, font=("Segoe UI", 9))
        st.configure("Muted.TLabel", foreground=MUTED)
        st.configure("Head.TLabel", font=("Segoe UI", 14, "bold"))
        st.configure("Section.TLabel", font=("Segoe UI", 10, "bold"))
        st.configure("Treeview", rowheight=26, fieldbackground="white", background="white")
        st.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

    def _build(self):
        top = ttk.Frame(self, padding=(14, 12, 14, 4))
        top.pack(fill="x")
        ttk.Label(top, text=APP_NAME, style="Head.TLabel").pack(side="left")
        self.check_btn = ttk.Button(top, text="Check now", command=self.check_now)
        self.check_btn.pack(side="right")
        self.status = ttk.Label(top, text="", style="Muted.TLabel")
        self.status.pack(side="right", padx=12)

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=14, pady=(4, 12))
        self.nb = nb
        self.tab_period = ttk.Frame(nb, padding=12)
        self.tab_all = ttk.Frame(nb, padding=12)
        self.tab_settings = ttk.Frame(nb, padding=16)
        self.tab_log = ttk.Frame(nb, padding=12)
        nb.add(self.tab_period, text="  Progress  ")
        nb.add(self.tab_all, text="  All books  ")
        nb.add(self.tab_settings, text="  Settings  ")
        nb.add(self.tab_log, text="  Activity  ")

        self._build_period()
        self._build_all()
        self._build_settings()
        self._build_log()

    def _card(self, parent, title, col):
        """Returns the card's (value, small print, title) labels."""
        card = ttk.Frame(parent, style="Card.TFrame", padding=(12, 10))
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
        head = ttk.Label(card, text=title, style="CardTitle.TLabel")
        head.pack(anchor="w")
        value = ttk.Label(card, text="-", style="CardValue.TLabel")
        value.pack(anchor="w")
        sub = ttk.Label(card, text="", style="CardSub.TLabel")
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
            box.pack(side="left", padx=(6, 20))
            box.bind("<<ComboboxSelected>>", lambda e, k=kind: self.pick(k))
            self.boxes[kind] = box

        cards = ttk.Frame(t)
        cards.pack(fill="x", pady=(12, 8))
        for c in range(4):
            cards.columnconfigure(c, weight=1, uniform="c")
        self.c_done = self._card(cards, "Time done", 0)
        self.c_left = self._card(cards, "Time left", 1)
        self.c_names = self._card(cards, "Individuals done", 2)
        self.c_books = self._card(cards, "Books done", 3)

        # Drawn by hand so one bar can carry two colours: green up to the
        # target, blue for anything done beyond it.
        self.progress_parts = (0.0, 0.0)   # share of the bar that is green, blue
        self.progress = tk.Canvas(t, height=18, bg=TROUGH, highlightthickness=1,
                                  highlightbackground="#c4c7cc")
        self.progress.pack(fill="x")
        self.progress.bind("<Configure>", lambda e: self.draw_progress())
        self.progress_label = ttk.Label(t, text="", style="Muted.TLabel")
        self.progress_label.pack(anchor="w", pady=(2, 0))
        self.pace_label = ttk.Label(t, text="")
        self.pace_label.pack(anchor="w", pady=(2, 10))

        self.period_tree = self._tree(t, [
            ("title", "Book", 330, "w"), ("names", "Individuals", 90, "e"),
            ("date", "Date done", 100, "center"), ("min", "Minutes", 80, "e"),
            ("hrs", "Hours", 70, "e"), ("state", "", 110, "center")])
        self.period_tree.tag_configure("progress", foreground=MUTED)

    def _build_all(self):
        t = self.tab_all
        self.all_total = ttk.Label(t, text="", style="Muted.TLabel")
        self.all_total.pack(anchor="w", pady=(0, 8))
        self.all_tree = self._tree(t, [
            ("title", "Book", 330, "w"), ("names", "Individuals", 90, "e"),
            ("status", "Status on site", 120, "center"), ("date", "Date done", 100, "center"),
            ("checked", "Last checked", 130, "center")])

    def _tree(self, parent, cols):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=[c[0] for c in cols], show="headings")
        for key, text, width, anchor in cols:
            tree.heading(key, text=text)
            tree.column(key, width=width, anchor=anchor, stretch=(key == "title"))
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        return tree

    def _build_settings(self):
        t = self.tab_settings
        left = ttk.Frame(t)
        left.grid(row=0, column=0, sticky="nw")
        right = ttk.Frame(t)
        right.grid(row=0, column=1, sticky="nw", padx=(32, 0))

        # Left: the numbers and switches, saved together with one button.
        self.set_vars = {}
        fields = [
            ("check_interval_minutes", "Check the server every (minutes)"),
            ("minutes_per_1000_names", "Minutes credited per 1000 individuals"),
            ("target_hours_per_week", "Target hours per week"),
            ("min_book_individuals", "Smallest book to grab (individuals, 0 = any)"),
            ("max_book_individuals", "Largest book to grab (individuals, 0 = any)"),
        ]
        for r, (key, label) in enumerate(fields):
            ttk.Label(left, text=label).grid(row=r, column=0, sticky="w", pady=5)
            var = tk.StringVar()
            ttk.Entry(left, textvariable=var, width=10).grid(row=r, column=1, sticky="w", padx=12)
            self.set_vars[key] = var

        needs_tray = "" if pystray else "  (needs: pip install pystray)"
        switches = [
            ("auto_claim", "Grab a free book automatically when I am not holding one", True),
            ("reviewer_fallback", "When no lead book is free, sign in as reviewer and grab a reviewer book", True),
            ("notify_on_grab", "Notify me when a book is grabbed" + needs_tray, bool(pystray)),
            ("close_to_tray", "Keep running by the clock when I close the window" + needs_tray, bool(pystray)),
        ]
        self.flag_vars = {}
        r = len(fields)
        for key, label, usable in switches:
            var = tk.BooleanVar()
            box = ttk.Checkbutton(left, variable=var, text=label)
            box.grid(row=r, column=0, columnspan=2, sticky="w", pady=(10 if r == len(fields) else 3, 0))
            if not usable:
                box.state(["disabled"])
            self.flag_vars[key] = var
            r += 1
        self.autostart_var = tk.BooleanVar()
        box = ttk.Checkbutton(left, variable=self.autostart_var, text="Start when I sign in to Windows")
        box.grid(row=r, column=0, columnspan=2, sticky="w", pady=(3, 0))
        if not core.startup_file():
            box.state(["disabled"])
        ttk.Button(left, text="Save settings", command=self.save_settings).grid(
            row=r + 1, column=0, sticky="w", pady=(14, 0))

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

        ttk.Label(right, text="Days off", style="Section.TLabel").pack(anchor="w", pady=(24, 0))
        self.days_off_label = ttk.Label(right, text="", wraplength=300, justify="left")
        self.days_off_label.pack(anchor="w", pady=(6, 4))
        ttk.Button(right, text="Days off", command=self.edit_days_off).pack(anchor="w")

        ttk.Label(t, text="Files are saved in: " + core.HERE, style="Muted.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(24, 0))
        self.load_settings()

    def _build_log(self):
        self.log_text = tk.Text(self.tab_log, wrap="word", state="disabled", bg="white",
                                relief="solid", borderwidth=1, font=("Consolas", 9))
        self.log_text.pack(fill="both", expand=True)

    # ------------------------------------------- icon by the clock, closing
    def _start_tray(self):
        if not pystray:
            return
        try:
            image = make_icon()
            self._window_icon = ImageTk.PhotoImage(image)   # same icon on the taskbar
            self.iconphoto(True, self._window_icon)
            # The icon lives on its own thread: it only ever leaves a note in
            # the queue, and the window acts on it.
            menu = pystray.Menu(
                pystray.MenuItem("Open booktotree", lambda *_: self.q.put(("show", None)), default=True),
                pystray.MenuItem("Check now", lambda *_: self.q.put(("check", None))),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", lambda *_: self.q.put(("quit", None))))
            self.tray = pystray.Icon("booktotree", image, APP_NAME, menu)
            self.tray.run_detached()
        except Exception:  # no icon is not a reason to fail to start
            self.tray = None

    def notify(self, title, message):
        """A Windows notification, shown through the icon by the clock."""
        if self.tray:
            try:
                self.tray.notify(message, title)
            except Exception:
                pass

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

    def destroy(self):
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
                messagebox.showerror("Settings", "Could not change the Windows Startup folder.")
        self.load_settings()
        if self.next_at:
            self.next_at = time.time() + values["check_interval_minutes"] * 60
        core.write_period_files(read_log(), datetime.now())
        self.refresh()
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
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=18)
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

        ttk.Button(body, text="Sign in", command=ok).grid(row=4, column=1, sticky="e")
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
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=18)
        body.pack()
        ttk.Label(body, justify="left", style="Muted.TLabel", text=(
            "Your sign-in for the reviewer role. It is used only to grab a book:\n"
            "when you are not holding one and no lead book is free, it signs in\n"
            "as reviewer, takes a reviewer book and signs out again.")).grid(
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
        ttk.Button(buttons, text="Save", command=ok).pack(side="left")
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
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)
        body = ttk.Frame(win, padding=18)
        body.pack()
        per_day = fmt_hours(core.get_setting("target_hours_per_week") / 5.0)
        ttk.Label(body, justify="left", style="Muted.TLabel", text=(
            "Public holidays and leave. Each weekday listed takes %s hours off\n"
            "the target of its week and its pay period." % per_day)).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        listbox = tk.Listbox(body, height=9, width=34, selectmode="extended", activestyle="none")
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
            self.status.configure(text="Not signed in - open Settings to sign in")
            return
        self.busy = True
        self.check_btn.configure(state="disabled")
        self.status.configure(text="Checking the server...")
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
                elif kind == "show":      # from the icon, or a second copy being started
                    self.show_window()
                elif kind == "check":
                    self.check_now()
                elif kind == "quit":
                    self.destroy()
                    return
                else:
                    self._finished(kind, payload)
        except queue.Empty:
            pass
        self.after(200, self._poll)

    def _finished(self, kind, payload):
        self.busy = False
        self.check_btn.configure(state="normal")
        self.next_at = time.time() + core.get_interval() * 60
        stamp = datetime.now().strftime("%H:%M")
        if kind == "done":
            self.last_msg = "Last check %s" % stamp
            grabbed = (payload or {}).get("grabbed")
            if grabbed:
                self.last_msg += " - grabbed a book"
                if core.flag("notify_on_grab"):
                    self.notify("booktotree grabbed a book for you", "%s\n%s individuals, as %s" % (
                        grabbed["title"], "{:,}".format(grabbed["individuals"]), grabbed["role"]))
            self.refresh()
        elif kind == "rejected":
            self.paused = True
            self.last_msg = "Sign-in rejected"
            self._append_log("Sign-in was rejected: %s\n" % payload)
            self.show_window()
            messagebox.showerror("Sign-in rejected",
                                 "The server did not accept the username or password.\n"
                                 "Open Settings and choose Change sign-in.")
        else:
            self.last_msg = "Check failed at %s (will retry)" % stamp
            self._append_log("Error: %s\n" % payload)
        self._append_log("\n")

    def _tick(self):
        if not self.busy:
            if self.paused:
                self.status.configure(text=self.last_msg or "Paused")
            elif self.next_at:
                left = int(self.next_at - time.time())
                if left <= 0:
                    self.check_now()
                else:
                    self.status.configure(
                        text="%s  |  next check in %d:%02d" % (self.last_msg, left // 60, left % 60))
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
        for kind, (span_of, _folder) in core.SPANS.items():
            current = span_of(now)
            found = {current}
            for e in self.log.values():
                d = core.parse_when(e.get("done_at"))
                if d:
                    found.add(span_of(d))
            box = self.boxes[kind]
            shown = self.spans.get(kind, [])
            selected = box.current()
            keep = shown[selected] if 0 <= selected < len(shown) else current
            spans = sorted(found, reverse=True)
            self.spans[kind] = spans
            box.configure(values=[span_label(s) + ("  (current)" if s == current else "") for s in spans])
            box.current(spans.index(keep) if keep in spans else 0)
        self.show_period()
        self.show_all()
        if self.tray:   # hovering over the icon shows this week at a glance
            try:
                week = core.pace(self.log, core.week_of(now), now)
                self.tray.title = "booktotree - this week %s of %s hrs" % (
                    fmt_hours(week["done"] / 60), fmt_hours(week["target"] / 60))
            except Exception:
                pass

    def pick(self, kind):
        """A week or a pay period was chosen from its selector."""
        self.view.set(kind)
        self.show_period()

    def show_period(self):
        kind = self.view.get()
        span_of = core.SPANS[kind][0]
        period = self.spans[kind][self.boxes[kind].current()]
        now = datetime.now()
        rate = core.get_setting("minutes_per_1000_names")
        target = core.target_minutes(period)
        entries = core.entries_in(self.log, period)
        names = sum(e.get("individuals", 0) for e in entries)
        done = names / 1000.0 * rate
        left = max(0.0, target - done)
        over = done - target if done > target > 0 else 0.0

        self.c_done[0].configure(text="%.2f hrs" % (done / 60))
        self.c_done[1].configure(text="%d minutes" % round(done))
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
        self.c_books[1].configure(text="target %s hrs" % fmt_hours(target / 60))

        pct = done / target * 100 if target else 0
        if over:
            # Past the target the whole bar stands for the time done: green
            # is the target's share of it and blue is the extra.
            self.progress_parts = (target / done, 1 - target / done)
        else:
            self.progress_parts = (pct / 100, 0.0)
        self.draw_progress()

        off = core.span_days_off(period)
        if target <= 0:
            text = "No target: every working day here is a day off"
        else:
            text = "%.1f%% of the %s hour target" % (pct, fmt_hours(target / 60))
            if kind == "period" or off:
                working = core.span_weekdays(period)
                text += "  (%s hrs a day x %d working day%s%s)" % (
                    fmt_hours(core.get_setting("target_hours_per_week") / 5.0), working,
                    "" if working == 1 else "s",
                    ", %d day%s off" % (off, "" if off == 1 else "s") if off else "")
            if over:
                text += "  -  %s hrs over (blue)" % fmt_hours(over / 60)
        self.progress_label.configure(text=text)

        current = period == span_of(now)
        self.pace_label.configure(text=core.pace_text(core.pace(self.log, period, now)) if current else "")

        tree = self.period_tree
        tree.delete(*tree.get_children())
        for e in entries:
            m = e.get("individuals", 0) / 1000.0 * rate
            tree.insert("", "end", values=(e.get("title"), "{:,}".format(e.get("individuals", 0)),
                                           (e.get("done_at") or "")[:10], "%.1f" % m, "%.2f" % (m / 60), "done"))
        if current:
            for e in self.log.values():
                if e.get("currently_working_on") and not e.get("done_at"):
                    m = e.get("individuals", 0) / 1000.0 * rate
                    tree.insert("", "end", tags=("progress",), values=(
                        e.get("title"), "{:,}".format(e.get("individuals", 0)), "",
                        "%.1f" % m, "%.2f" % (m / 60), "in progress"))

    def draw_progress(self):
        bar = self.progress
        bar.delete("all")
        width, height = bar.winfo_width(), bar.winfo_height()
        green, blue = self.progress_parts
        split = int(round(width * green))
        if split > 0:
            bar.create_rectangle(0, 0, split, height, fill=GREEN, width=0)
        if blue > 0:
            bar.create_rectangle(split, 0, width, height, fill=BLUE, width=0)

    def show_all(self):
        tree = self.all_tree
        tree.delete(*tree.get_children())
        rows = sorted(self.log.values(), key=lambda e: (e.get("done_at") or "9999"), reverse=True)
        for e in rows:
            status = "working on it" if e.get("currently_working_on") else (e.get("status") or "")
            tree.insert("", "end", values=(e.get("title"), "{:,}".format(e.get("individuals", 0)), status,
                                           (e.get("done_at") or "")[:10], e.get("last_checked", "")))
        total = sum(e.get("individuals", 0) for e in rows)
        self.all_total.configure(text="{} books, {:,} individuals in total".format(len(rows), total))


def main():
    # Only one copy: a second would check the server and grab books as well.
    lock = core.single_instance()
    if lock is False:
        return   # already running; it has been asked to show its window
    App(lock).mainloop()


if __name__ == "__main__":
    main()
