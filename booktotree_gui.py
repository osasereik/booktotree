#!/usr/bin/env python3
"""
booktotree records counter - window version
-------------------------------------------
Shows your progress for a week or a pay period (time done, time left, books
done), every book you have worked on, and lets you change the settings and
check the server on demand. It keeps checking on the timer while the window
is open.

Run:  python booktotree_gui.py      (or double-click booktotree_autorun.bat)
Needs booktotree_counter.py in the same folder. Standard library only.
"""

import contextlib
import json
import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import booktotree_counter as core

GREEN = "#2f6b4f"   # progress up to the target
BLUE = "#2563eb"    # progress beyond the target
TROUGH = "#e5e7eb"
MUTED = "#6b7280"
BG = "#f6f5f1"


def read_cfg():
    try:
        with open(core.CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_cfg(cfg):
    core.fill_defaults(cfg)
    with open(core.CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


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
    def __init__(self):
        super().__init__()
        self.title("booktotree records counter")
        self.geometry("920x620")
        self.minsize(760, 520)
        self.configure(bg=BG)

        self.q = queue.Queue()
        self.busy = False
        self.paused = False
        self.next_at = None
        self.password = None          # kept in memory only if not saved
        self.spans = {}               # "week" / "period" -> spans in the selector
        self.boxes = {}               # "week" / "period" -> its selector
        self.log = {}

        self._style()
        self._build()
        self.refresh()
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
        st.configure("Treeview", rowheight=26, fieldbackground="white", background="white")
        st.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

    def _build(self):
        top = ttk.Frame(self, padding=(14, 12, 14, 4))
        top.pack(fill="x")
        ttk.Label(top, text="booktotree records counter", style="Head.TLabel").pack(side="left")
        self.check_btn = ttk.Button(top, text="Check now", command=self.check_now)
        self.check_btn.pack(side="right")
        self.status = ttk.Label(top, text="", style="Muted.TLabel")
        self.status.pack(side="right", padx=12)

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=14, pady=(4, 12))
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
        card = ttk.Frame(parent, style="Card.TFrame", padding=(12, 10))
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
        ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
        value = ttk.Label(card, text="-", style="CardValue.TLabel")
        value.pack(anchor="w")
        sub = ttk.Label(card, text="", style="CardSub.TLabel")
        sub.pack(anchor="w")
        return value, sub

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
        self.progress_label.pack(anchor="w", pady=(2, 10))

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
        self.set_vars = {}
        fields = [
            ("check_interval_minutes", "Check the server every (minutes)"),
            ("minutes_per_1000_names", "Minutes credited per 1000 individuals"),
            ("target_hours_per_week", "Target hours per week"),
        ]
        for r, (key, label) in enumerate(fields):
            ttk.Label(t, text=label).grid(row=r, column=0, sticky="w", pady=6)
            var = tk.StringVar()
            ttk.Entry(t, textvariable=var, width=10).grid(row=r, column=1, sticky="w", padx=12)
            self.set_vars[key] = var
        r = len(fields)
        self.auto_claim_var = tk.BooleanVar()
        ttk.Checkbutton(t, variable=self.auto_claim_var,
                        text="Grab a free book automatically when I am not holding one").grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.reviewer_var = tk.BooleanVar()
        ttk.Checkbutton(t, variable=self.reviewer_var,
                        text="When no lead book is free, sign in as reviewer and grab a reviewer book").grid(
            row=r + 1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Button(t, text="Save settings", command=self.save_settings).grid(
            row=r + 2, column=0, sticky="w", pady=(12, 20))

        ttk.Separator(t).grid(row=r + 3, column=0, columnspan=3, sticky="ew")
        self.signin_label = ttk.Label(t, text="")
        self.signin_label.grid(row=r + 4, column=0, sticky="w", pady=(14, 6))
        ttk.Button(t, text="Change sign-in", command=lambda: self.ask_credentials(force=True)).grid(
            row=r + 5, column=0, sticky="w")
        self.reviewer_label = ttk.Label(t, text="")
        self.reviewer_label.grid(row=r + 6, column=0, columnspan=3, sticky="w", pady=(14, 6))
        ttk.Button(t, text="Reviewer sign-in", command=self.ask_reviewer).grid(
            row=r + 7, column=0, sticky="w")
        ttk.Label(t, text="Files are saved in: " + core.HERE, style="Muted.TLabel").grid(
            row=r + 8, column=0, columnspan=3, sticky="w", pady=(20, 0))
        self.load_settings()

    def _build_log(self):
        self.log_text = tk.Text(self.tab_log, wrap="word", state="disabled", bg="white",
                                relief="solid", borderwidth=1, font=("Consolas", 9))
        self.log_text.pack(fill="both", expand=True)

    # ----------------------------------------------------------- settings
    def load_settings(self):
        cfg = read_cfg()
        for key, var in self.set_vars.items():
            var.set("%g" % float(cfg.get(key, core.DEFAULTS[key])))
        self.auto_claim_var.set(bool(cfg.get("auto_claim", core.DEFAULTS["auto_claim"])))
        self.reviewer_var.set(bool(cfg.get("reviewer_fallback", core.DEFAULTS["reviewer_fallback"])))
        user = cfg.get("username")
        self.signin_label.configure(
            text=("Signing in as: %s (%s)" % (user, cfg.get("role", "lead"))) if user else "Not signed in yet")
        if cfg.get("reviewer_username") and cfg.get("reviewer_password"):
            text = "Reviewer sign-in: %s" % cfg["reviewer_username"]
            if cfg.get("role", "lead") != "lead":
                text += "  (only used when the main sign-in is a lead)"
            elif not self.reviewer_var.get():
                text += "  (switched off above)"
        else:
            text = "Reviewer sign-in: not set - needed to grab reviewer books"
        self.reviewer_label.configure(text=text)

    def save_settings(self):
        cfg = read_cfg()
        try:
            values = {k: float(v.get()) for k, v in self.set_vars.items()}
        except ValueError:
            messagebox.showerror("Settings", "Please enter numbers only.")
            return
        if any(v <= 0 for v in values.values()) or values["check_interval_minutes"] < 1:
            messagebox.showerror("Settings", "Values must be above zero, and the timer at least 1 minute.")
            return
        cfg.update({k: (int(v) if v == int(v) else v) for k, v in values.items()})
        cfg["auto_claim"] = bool(self.auto_claim_var.get())
        cfg["reviewer_fallback"] = bool(self.reviewer_var.get())
        write_cfg(cfg)
        self.load_settings()
        if self.next_at:
            self.next_at = time.time() + values["check_interval_minutes"] * 60
        core.write_period_files(read_log(), datetime.now())
        self.refresh()
        self.status.configure(text="Settings saved")

    def ask_credentials(self, force=False):
        """Returns (username, password, role) or None if cancelled."""
        cfg = read_cfg()
        password = cfg.get("password") or self.password
        if cfg.get("username") and password and not force:
            return cfg["username"], password, cfg.get("role", "lead")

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
        ttk.Checkbutton(body, text="Remember on this laptop (saved in config.json)",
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
        cfg.update({"username": username, "role": role})
        if save_var.get():
            cfg["password"] = password
            self.password = None
        else:
            cfg.pop("password", None)
            self.password = password
        write_cfg(cfg)
        self.load_settings()
        self.paused = False
        if force:
            self.after(100, self.check_now)
        return username, password, role

    def ask_reviewer(self):
        """Save, change or remove the second (reviewer) sign-in."""
        cfg = read_cfg()
        saved = bool(cfg.get("reviewer_username") and cfg.get("reviewer_password"))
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
        ttk.Label(body, text="Saved in config.json on this laptop.", style="Muted.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(8, 12))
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
            cfg.pop("reviewer_password", None)
            message = "Reviewer sign-in removed"
        else:
            cfg["reviewer_username"], cfg["reviewer_password"] = result["v"]
            cfg["reviewer_fallback"] = True
            message = "Reviewer sign-in saved"
        write_cfg(cfg)
        self.load_settings()
        self.status.configure(text=message)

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
                core.run_once(username, password, role)
            self.q.put(("done", None))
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
            self.refresh()
        elif kind == "rejected":
            self.paused = True
            self.last_msg = "Sign-in rejected"
            self._append_log("Sign-in was rejected: %s\n" % payload)
            messagebox.showerror("Sign-in rejected",
                                 "The server did not accept the username or password.\n"
                                 "Open Settings and choose Change sign-in.")
        else:
            self.last_msg = "Check failed at %s (will retry)" % stamp
            self._append_log("Error: %s\n" % payload)
        self._append_log("\n")

    def _tick(self):
        if not self.busy:
            msg = getattr(self, "last_msg", "")
            if self.paused:
                self.status.configure(text=msg or "Paused")
            elif self.next_at:
                left = int(self.next_at - time.time())
                if left <= 0:
                    self.check_now()
                else:
                    self.status.configure(text="%s  |  next check in %d:%02d" % (msg, left // 60, left % 60))
        self.after(1000, self._tick)

    def _append_log(self, text):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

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

    def pick(self, kind):
        """A week or a pay period was chosen from its selector."""
        self.view.set(kind)
        self.show_period()

    def show_period(self):
        kind = self.view.get()
        span_of = core.SPANS[kind][0]
        period = self.spans[kind][self.boxes[kind].current()]
        rate = core.get_setting("minutes_per_1000_names")
        target = core.target_minutes(period)
        entries = []
        for e in self.log.values():
            d = core.parse_when(e.get("done_at"))
            if d and span_of(d) == period:
                entries.append(e)
        entries.sort(key=lambda e: e.get("done_at") or "")
        names = sum(e.get("individuals", 0) for e in entries)
        done = names / 1000.0 * rate
        left = max(0.0, target - done)

        self.c_done[0].configure(text="%.2f hrs" % (done / 60))
        self.c_done[1].configure(text="%d minutes" % round(done))
        self.c_left[0].configure(text="%.2f hrs" % (left / 60))
        self.c_left[1].configure(text="%d minutes" % round(left))
        self.c_names[0].configure(text="{:,}".format(names))
        self.c_names[1].configure(text="{:,} more to reach target".format(int(round(left / rate * 1000))))
        self.c_books[0].configure(text=str(len(entries)))
        self.c_books[1].configure(text="target %s hrs" % fmt_hours(target / 60))
        pct = done / target * 100 if target else 0
        if done > target > 0:
            # Past the target the whole bar stands for the time done: green
            # is the target's share of it and blue is the extra.
            self.progress_parts = (target / done, 1 - target / done)
        else:
            self.progress_parts = (pct / 100, 0.0)
        self.draw_progress()
        note = ""
        if kind == "period":
            note = "  (%s hrs a day x %d weekdays)" % (
                fmt_hours(core.get_setting("target_hours_per_week") / 5.0), core.span_weekdays(period))
        over = ""
        if done > target:
            over = "  -  %s hrs over (blue)" % fmt_hours((done - target) / 60)
        self.progress_label.configure(
            text="%.1f%% of the %s hour target%s%s" % (pct, fmt_hours(target / 60), note, over))

        tree = self.period_tree
        tree.delete(*tree.get_children())
        for e in entries:
            m = e.get("individuals", 0) / 1000.0 * rate
            tree.insert("", "end", values=(e.get("title"), "{:,}".format(e.get("individuals", 0)),
                                           (e.get("done_at") or "")[:10], "%.1f" % m, "%.2f" % (m / 60), "done"))
        if period == span_of(datetime.now()):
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


if __name__ == "__main__":
    App().mainloop()
