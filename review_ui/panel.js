/* The Claude panel beside the Review Console. It watches which bucket is open
   (the app on this computer tells it), lets you tick warnings and page scans,
   and shows the answer from Claude or Gemini. It changes nothing on the site
   itself; with auto review switched on, the app behind it does (see below). */
(function () {
  "use strict";
  const KEY = window.ASSISTANT_KEY;
  const $ = (id) => document.getElementById(id);
  const site = $("site");
  const LAST_PATH = "b2tReview.lastPath", COLLAPSED = "b2tReview.collapsed", CTX_HEIGHT = "b2tReview.contextHeight";
  const SHOWN_CHIPS = 16;
  // The words for what is open on the site. The tree review window shows a
  // person where this one shows a bucket, and sends its own words with the page.
  const W = Object.assign({
    none: "No bucket open",
    askAbout: "Ask about this bucket",
    about: " about this bucket",
    reading: "Reading the bucket\u2026",
    openOne: "open a bucket in a merge review and it appears here with its warnings and pages.",
    noWarnings: "No warnings on this bucket",
    openedHere: "you opened it in this bucket",
    outside: "clicked on the site, raised outside this bucket",
    past: "Earlier answers for this bucket",
    onlySees: "will only see the records.",
    one: "Bucket",
    scansKept: "in any bucket",
    notesWhen: "when a bucket settles who someone is",
    restart: "booktotree review",
  }, window.ASSISTANT_WORDS || {});

  const S = {
    ctx: null,            // what the app last reported
    bucket: null,         // summary of the open bucket
    bucketId: "",         // book + key + when it was opened
    bucketSeq: -1,
    bucketError: "",
    bucketLoading: false,
    ticks: { findings: new Set(), pages: new Set(), added: new Set(), touched: false, allChips: false },
    note: "",
    chat: null, chatSig: "",
    expanded: true,       // the bucket card, once a conversation is on screen
    settings: null,
    lastAsk: null,
    asking: false,
    pastNotice: null,     // {keys, at}: a clicked warning that was answered before
    autoAsked: new Set(), // warning sets already asked about by a click in this bucket
    clicked: null,        // {sig, who, items}: the warnings in the box last opened on the site
    also: [],             // clicked warnings this bucket does not list itself, to be listed with it
    tried: new Set(),     // clicked boxes the bucket has been read again for
    switching: false,     // another bucket is being read
    canAct: false,        // this window has auto review (the merge review window)
    reread: new Set(),    // changes of auto review the site's page has been asked to read
    stalePage: "",        // the bucket the site's page still shows as it was before auto review's changes
  };

  async function api(path, body) {
    const options = { headers: { "X-Assistant-Key": KEY }, cache: "no-store" };
    if (body !== undefined) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const reply = await fetch("/_assistant" + path, options);
    if (!reply.ok) throw new Error("The app on this computer answered " + reply.status);
    return reply.json();
  }

  // ---------------------------------------------------------- small helpers
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k === "html") node.innerHTML = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v !== false && v != null) node.setAttribute(k, v === true ? "" : v);
    }
    for (const child of [].concat(children || [])) if (child) node.append(child);
    return node;
  }

  // Markdown, as far as an answer needs it. Everything is escaped first.
  function inline(text) {
    let s = esc(text);
    s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
    s = s.replace(/\*\*([^*]+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[\s(])\*([^*\s][^*]*?)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
    s = s.replace(/(^|[\s(])_([^_\s][^_]*?)_(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
    return s;
  }
  function markdown(text) {
    const lines = String(text).replace(/\r/g, "").split("\n");
    const out = [];
    let para = [], list = null;
    const endPara = () => { if (para.length) { out.push("<p>" + para.map(inline).join("<br>") + "</p>"); para = []; } };
    const endList = () => { if (list) { out.push("</" + list + ">"); list = null; } };
    const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (/^\s*```/.test(line)) {
        endPara(); endList();
        const code = [];
        for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) code.push(lines[i]);
        out.push("<pre><code>" + esc(code.join("\n")) + "</code></pre>");
        continue;
      }
      if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1]) && lines[i + 1].includes("-")) {
        endPara(); endList();
        let html = '<div class="table-wrap"><table><thead><tr>' + cells(line).map((c) => "<th>" + inline(c) + "</th>").join("") + "</tr></thead><tbody>";
        for (i += 2; i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i]); i++) html += "<tr>" + cells(lines[i]).map((c) => "<td>" + inline(c) + "</td>").join("") + "</tr>";
        i--;
        out.push(html + "</tbody></table></div>");
        continue;
      }
      const heading = /^\s{0,3}(#{1,6})\s+(.*)$/.exec(line);
      if (heading) { endPara(); endList(); out.push((heading[1].length <= 2 ? "<h3>" : "<h4>") + inline(heading[2].replace(/\s*#+\s*$/, "")) + (heading[1].length <= 2 ? "</h3>" : "</h4>")); continue; }
      if (/^\s*([-*_])\s*(\1\s*){2,}$/.test(line)) { endPara(); endList(); out.push("<hr>"); continue; }
      const item = /^(\s*)([-*•]|\d+[.)])\s+(.*)$/.exec(line);
      if (item) {
        endPara();
        const ordered = /\d/.test(item[2]);
        const depth = Math.min(2, Math.floor(item[1].replace(/\t/g, "  ").length / 2));
        const kind = list || (ordered ? "ol" : "ul");
        if (!list) { out.push("<" + kind + ">"); list = kind; }
        const value = ordered && kind === "ol" && depth === 0 ? ' value="' + parseInt(item[2], 10) + '"' : "";
        const cls = depth ? ' class="sub' + (depth > 1 ? "2" : "") + '"' : "";
        out.push("<li" + cls + value + ">" + inline(item[3]) + "</li>");
        continue;
      }
      if (/^\s*>\s?/.test(line)) { endPara(); endList(); out.push("<blockquote>" + inline(line.replace(/^\s*>\s?/, "")) + "</blockquote>"); continue; }
      if (!line.trim()) { endPara(); endList(); continue; }
      if (list && /^\s{2,}\S/.test(line)) { out[out.length - 1] = out[out.length - 1].replace(/<\/li>$/, " " + inline(line.trim()) + "</li>"); continue; }
      endList();
      para.push(line);
    }
    endPara(); endList();
    return out.join("");
  }

  // ------------------------------------------------------------- the site
  function siteDoc() { try { return site.contentDocument; } catch (e) { return null; } }
  function siteSelection() { try { return String(site.contentWindow.getSelection() || "").trim().slice(0, 2000); } catch (e) { return ""; } }
  function siteText() { try { return (siteDoc().body.innerText || "").replace(/\n{3,}/g, "\n\n").slice(0, 6000); } catch (e) { return ""; } }

  function startSite() {
    let path = "/";
    try { path = localStorage.getItem(LAST_PATH) || "/"; } catch (e) {}
    if (!path.startsWith("/") || path.startsWith("/_assistant")) path = "/";
    let retried = false;
    site.addEventListener("load", () => {
      const doc = siteDoc();
      if (doc && !doc.getElementById("app") && !retried) { retried = true; site.src = "/"; return; }   // a page that is not the console
      try { site.contentWindow.addEventListener("keydown", onKey); site.contentWindow.addEventListener("keydown", onReloadKey, true); } catch (e) {}
      watchSite(); watchNav();
    });
    site.src = path;
    setInterval(() => {
      watchSite(); syncClicked(); watchNav();          // in case a change to the site's page went unnoticed
      try {
        const where = site.contentWindow.location;
        if (where.origin === location.origin && !where.pathname.startsWith("/_assistant")) localStorage.setItem(LAST_PATH, where.pathname + where.search + where.hash);
      } catch (e) {}
      let dark = false;
      try { dark = localStorage.getItem("b2t.reviewTheme.v1") === "dark"; } catch (e) {}
      document.documentElement.dataset.theme = dark ? "dark" : "light";
    }, 1500);
  }

  // ------------------------------------------------------ back and forward
  // The window has no browser toolbar, so the panel carries the two buttons.
  // They step through the pages the Review Console has shown in this window,
  // as a browser's own buttons do. Nothing is sent to the site by them.
  function siteNav() { try { return site.contentWindow.navigation || null; } catch (e) { return null; } }
  function canGo(step) {
    const nav = siteNav();
    if (nav) return step < 0 ? nav.canGoBack : nav.canGoForward;
    try { return step > 0 || site.contentWindow.history.length > 1; } catch (e) { return false; }
  }
  function go(step) {
    if (!canGo(step)) return;
    const nav = siteNav();
    try {
      if (nav) { const moved = step < 0 ? nav.back() : nav.forward(); moved.committed.catch(() => {}); moved.finished.catch(() => {}); }
      else site.contentWindow.history.go(step);
    } catch (e) {}
    [120, 600].forEach((ms) => setTimeout(renderNav, ms));
  }
  function renderNav() {
    document.querySelectorAll(".nav-back").forEach((b) => { b.disabled = !canGo(-1); });
    document.querySelectorAll(".nav-forward").forEach((b) => { b.disabled = !canGo(1); });
  }
  function watchNav() {
    const nav = siteNav();
    if (nav && !nav.b2tWatched) { nav.b2tWatched = true; try { nav.addEventListener("currententrychange", () => setTimeout(renderNav, 0)); } catch (e) {} }
    renderNav();
  }

  // ------------------------------------------------- the site's own timer
  // The site times each bucket (or page) inside its own page and sends the
  // figure only when you mark it reviewed; a reload throws it away. The panel
  // READS that timer, to show it and to ask before a reload. It never sets
  // it, and nothing here is sent to the site.
  const TIMER_PARTS = ["focus", "setVisible", "scanShown", "evidence"];
  function isSiteTimer(x) {
    return !!x && typeof x === "object" && Object.keys(x).length === TIMER_PARTS.length && TIMER_PARTS.every((k) => typeof x[k] === "function");
  }
  // { item: "book::bucket key" or "book::page", seconds } for what is open, or null.
  function siteTimer() {
    try {
      const doc = siteDoc(), root = doc && doc.getElementById("app");
      const name = root && Object.keys(root).find((k) => k.startsWith("__reactContainer$"));
      let top = name ? root[name] : null;
      if (top && top.stateNode && top.stateNode.current) top = top.stateNode.current;
      let node = top;
      for (let visited = 0; node && visited < 300000; visited++) {
        let hook = node.memoizedState;
        for (let n = 0; hook && typeof hook === "object" && "memoizedState" in hook && n < 500; n++, hook = hook.next) {
          if (!isSiteTimer(hook.memoizedState)) continue;
          const effect = hook.next && hook.next.memoizedState;      // the effect that tells the timer what is open
          const deps = effect && Array.isArray(effect.deps) ? effect.deps : [];
          if (deps[0] !== hook.memoizedState || typeof deps[1] !== "string") continue;
          const evidence = hook.memoizedState.evidence(deps[1]);    // the same read the site makes when you mark it
          if (evidence && typeof evidence.dwellSeconds === "number") return { item: deps[1], seconds: evidence.dwellSeconds };
        }
        if (node.child) { node = node.child; continue; }
        while (node && node !== top && !node.sibling) node = node.return;
        node = node && node !== top ? node.sibling : null;
      }
    } catch (e) {}
    return null;
  }
  function clock(seconds) {
    const s = Math.max(0, Math.round(seconds)), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s % 60).padStart(2, "0");
  }
  function timedThing(item) { return /::\d+$/.test(item) ? "page" : "bucket"; }
  function wasSent(item) { return !!(S.ctx && S.ctx.sent && Object.prototype.hasOwnProperty.call(S.ctx.sent, item)); }
  function renderTimer() {
    const box = $("site-timer"), timer = siteTimer();
    box.hidden = !timer;
    if (!timer) return;
    const thing = timedThing(timer.item), sent = wasSent(timer.item);
    const figure = sent ? S.ctx.sent[timer.item] : timer.seconds;
    box.className = sent ? "sent" : "";
    box.textContent = "";
    if (sent) box.append("\u23F1 ", figure === null ? "Marked reviewed" : el("b", { text: clock(figure) }), figure === null ? " \u2713" : " sent to the site for this " + thing + " \u2713");
    else box.append("\u23F1 ", el("b", { text: clock(figure) }), " on this " + thing + " \u00B7 sent to the site when you mark it reviewed");
  }
  // Time the site has counted and not been sent: what a reload would lose.
  function unsentTime() {
    const timer = siteTimer();
    return timer && timer.seconds >= 5 && !wasSent(timer.item) ? timer : null;
  }
  function okToReload() {
    const timer = unsentTime();
    if (!timer) return true;
    const thing = timedThing(timer.item);
    return window.confirm("Reload?\n\nThe site has timed " + clock(timer.seconds) + " on this " + thing + " and has not been sent it yet. It is sent only when you mark the " + thing + " reviewed, and a reload starts the count again from zero.");
  }
  function onReloadKey(e) {
    const k = (e.key || "").toLowerCase();
    if (!(k === "f5" || ((e.ctrlKey || e.metaKey) && !e.altKey && k === "r"))) return;
    if (!unsentTime()) return;             // nothing to lose: reload as usual
    e.preventDefault(); e.stopPropagation();
    if (e.repeat) return;
    if (okToReload()) location.reload();
  }

  // ------------------------------------------- warnings clicked on the site
  // A click on a person's warning sign opens a box on the site that lists every
  // warning on that person. The panel reads that box each time the site's page
  // changes and shows the same warnings in a box of its own, each with an Ask
  // button, for as long as you stay in the bucket. If Settings says so it also
  // asks straight away. Nothing on the site is changed: the panel only reads
  // what is on screen.
  const norm = (s) => String(s || "").toLowerCase().replace(/\s+/g, " ").trim();
  const clean = (s) => String(s || "").replace(/\s+/g, " ").trim();
  // The site keeps each warning in its box under the warning's own name.
  function siteKey(node) {
    try {
      const name = Object.keys(node).find((k) => k.startsWith("__reactFiber$"));
      const key = name && node[name] ? node[name].key : null;
      return typeof key === "string" ? key : "";
    } catch (e) { return ""; }
  }
  function pagesIn(node) {
    const out = [];
    try {
      node.querySelectorAll(".mr-warn-page").forEach((b) => {
        const m = /p\.\s*(\d+)/.exec(b.textContent || "");
        if (m && !out.includes(+m[1])) out.push(+m[1]);
      });
    } catch (e) {}
    return out;
  }
  // { who, items: [{ key, title, text, pages, marked }] } for the box that is open, or null.
  function readPopup() {
    const doc = siteDoc();
    if (!doc || !doc.body) return null;
    try {
      const pops = doc.querySelectorAll(".mr-warn-pop");
      if (!pops.length) return readDialogs(doc);
      const pop = pops[pops.length - 1];
      const head = pop.querySelector(".mr-warn-head span");
      const who = clean(head ? head.textContent : (pop.getAttribute("aria-label") || "").replace(/^Problems with\s*/, "")).replace(/^[^\p{L}\p{N}(]+/u, "");
      const items = [...pop.querySelectorAll(".mr-warn-item")].map((node) => {
        const text = node.querySelector(".mr-warn-text"), title = node.querySelector(".mr-warn-title");
        return { key: siteKey(node), title: clean(node.getAttribute("aria-label") || (title ? title.textContent : "")) || "Warning",
          text: clean(text ? text.textContent : node.textContent).slice(0, 1500), pages: pagesIn(node), marked: node.classList.contains("is-checked") };
      });
      if (!items.length) {     // the site draws its box some new way: take the whole box as one warning
        const text = clean(pop.innerText || pop.textContent);
        if (text) items.push({ key: "", title: "Warning", text: text.slice(0, 1500), pages: pagesIn(pop), marked: false });
      }
      return items.length ? { who, items } : null;
    } catch (e) { return null; }
  }
  // No box of that kind: a dialog that carries the text of one of this bucket's
  // warnings still counts, so a change to the site's page does not stop this.
  function readDialogs(doc) {
    const b = S.bucket;
    if (!b) return null;
    const boxes = doc.querySelectorAll('[role="dialog"]');
    if (!boxes.length) return null;
    const text = norm([...boxes].map((box) => box.innerText || box.textContent || "").join("\n"));
    let found = b.findings.filter((f) => { const cut = norm(f.text).slice(0, 70); return cut.length >= 16 && text.includes(cut); });
    if (!found.length) {     // no text match: fall back on a warning title that only one open warning has
      const open = b.findings.filter((f) => !f.marked || f.reviewer);
      found = open.filter((f) => f.title.length >= 8 && text.includes(norm(f.title)) && open.filter((g) => g.title === f.title).length === 1);
    }
    return found.length ? { who: "", items: found.map((f) => ({ key: f.key, title: f.title, text: f.text, pages: [], marked: f.marked })) } : null;
  }
  // The panel's own entry for a warning read off the site, when this bucket lists it.
  function findingFor(item) {
    const b = S.bucket;
    if (!b) return null;
    const named = item.key ? b.findings.find((f) => f.key === item.key) : null;
    if (named) return named;
    const text = norm(item.text);
    if (text.length < 8) return null;
    const same = b.findings.filter((f) => norm(f.text) === text);
    if (same.length) return same.find((f) => f.title === item.title) || same[0];
    const part = b.findings.filter((f) => { const cut = norm(f.text).slice(0, 70); return cut.length >= 16 && text.includes(cut); });
    return part.length === 1 ? part[0] : null;
  }

  let watchedDoc = null, lookTimer = null;
  function lookSoon() { if (!lookTimer) lookTimer = setTimeout(() => { lookTimer = null; syncClicked(); }, 80); }
  function watchSite() {
    const doc = siteDoc();
    if (!doc || !doc.body || doc === watchedDoc) return;
    watchedDoc = doc;
    try {                    // told of every change to the site's page, however the box was opened
      const Observer = site.contentWindow.MutationObserver || MutationObserver;
      new Observer(lookSoon).observe(doc.body, { childList: true, subtree: true });
    } catch (e) {}
    doc.addEventListener("click", () => [120, 500, 1200].forEach((ms) => setTimeout(syncClicked, ms)), true);
    lookSoon();
  }
  let boxSig = "";           // what the site's warning box held at the last look; "" when it is shut
  function forgetClicked() { S.clicked = null; S.also = []; S.tried = new Set(); boxSig = ""; }
  function syncClicked() {
    if (S.switching) return;                 // another bucket is being read: looked at again once it is in
    const pop = readPopup();
    if (!pop) { boxSig = ""; return; }       // shut: what was clicked last stays in the panel
    const sig = S.bucketId + "\n" + pop.who + "\n" + pop.items.map((i) => i.key || norm(i.text).slice(0, 80)).join("\n");
    const opened = sig !== boxSig;
    boxSig = sig;
    const detail = JSON.stringify(pop.items);
    if (!opened) {                           // still open: keep up with a warning answered meanwhile
      if (S.clicked && S.clicked.sig === sig && S.clicked.detail !== detail) { S.clicked.items = pop.items; S.clicked.detail = detail; renderClicked(); }
      return;
    }
    const c = S.clicked = { sig, who: pop.who, items: pop.items, detail };
    S.pastNotice = null;
    if (document.body.classList.contains("collapsed")) setCollapsed(false);
    if ($("view-main").hidden) showView("main");
    renderClicked();
    warningOpened(c);
  }
  async function warningOpened(c) {
    try { await refresh(); } catch (e) {}    // the site may have opened another bucket a moment ago
    if (S.clicked !== c) return;
    if (S.bucket && !S.tried.has(c.sig) && c.items.some((i) => !findingFor(i))) {
      // Not in the panel's list for this bucket (a person listed under another
      // name, or a list read before the last change): read it again, asking
      // for these warnings by name.
      S.tried.add(c.sig);
      c.items.forEach((i) => { if (i.key && !S.also.includes(i.key)) S.also.push(i.key); });
      S.also = S.also.slice(-20);
      await loadBucket(true, true);
      if (S.clicked !== c) return;
    }
    renderClicked();
    const keys = c.items.map(findingFor).filter(Boolean).map((f) => f.key);
    if (keys.length) askFindings(keys, true);
  }
  // Ask about warnings in the clicked box: one of them, or all.
  function askClicked(items) {
    const b = S.bucket, c = S.clicked, max = (S.ctx && S.ctx.maxPages) || 10;
    const found = items.map(findingFor);
    if (b && found.every(Boolean)) { askFindings(found.map((f) => f.key), false); return; }
    // The panel has no entry of its own for it (or no bucket is open): ask from what the site shows.
    const pages = [];
    items.forEach((item, n) => (found[n] ? found[n].pages.concat(found[n].morePages || []) : item.pages).forEach((p) => { if (!pages.includes(p)) pages.push(p); }));
    const keys = found.filter(Boolean).map((f) => f.key), many = items.length > 1;
    const question = "I clicked " + (many ? "these warnings" : "this warning") + " on the site" + (c && c.who ? ", raised on " + c.who : "") + ":\n"
      + items.map((item) => "[" + item.title + "] " + item.text).join("\n")
      + "\nRead the scans and tell me what to do about " + (many ? "each of them" : "it") + ".";
    if (b) { S.ticks.findings = new Set(keys); S.ticks.pages = new Set(pages.slice(0, max)); S.ticks.touched = true; }
    S.pastNotice = null;
    sendAsk({ bucket: b ? { book: b.book, key: b.key } : null, findings: keys, pages: pages.slice(0, max).sort((x, y) => x - y), question, selection: "", screen: "" }, true);
  }
  function renderClicked() {
    const box = $("clicked"), c = S.clicked, b = S.bucket;
    box.textContent = "";
    box.hidden = !c;
    if (!c) return;
    const ready = !!(S.ctx && S.ctx.ready), working = !!(S.chat && S.chat.status === "working");
    const last = b && chatIsAbout(b) && S.lastAsk ? S.lastAsk.findings || [] : null;
    const state = (keys) => (last && keys.length && sameKeys(last, keys) ? (working ? "busy" : "again") : "");
    const all = c.items.map(findingFor), allKeys = all.every(Boolean) ? all.map((f) => f.key) : [];
    box.append(el("div", { class: "clicked-head" }, [
      el("span", { class: "clicked-label", text: "You clicked", title: c.items.length > 1 ? "The warnings in the box you last opened on the site" : "The warning you last opened on the site" }),
      c.who ? el("b", { text: c.who, title: c.who }) : null,
      el("span", { class: "spacer" }),
      c.items.length > 1 ? el("button", { class: "clicked-all", text: state(allKeys) === "busy" ? "Asking\u2026" : "Ask about all " + c.items.length, disabled: S.asking || !ready || state(allKeys) === "busy",
        title: "Ask " + ai() + " about every warning in this box together", onclick: () => askClicked(c.items) }) : null,
      el("button", { class: "icon clicked-away", text: "\u2715", title: "Put this away. It comes back the next time you click a warning.", onclick: () => { S.clicked = null; renderClicked(); } }),
    ]));
    c.items.forEach((item, n) => {
      const f = all[n], pages = f ? f.pages : item.pages, is = state(f ? [f.key] : []);
      const past = f && b ? (b.past || []).find((p) => (p.findings || []).includes(f.key)) : null;
      const meta = [pages.length ? "Pages " + pages.join(", ") : "",
        f && f.reviewer ? "marked correct by " + (f.answeredBy || "the earlier reviewer") + " \u00B7 to check" : (f ? f.marked : item.marked) ? "already answered" : "",
        past ? "asked before, " + past.at : ""].filter(Boolean).join(" \u00B7 ");
      box.append(el("div", { class: "clicked-item" }, [
        el("div", {}, [
          el("div", { class: "f-title", text: item.title }),
          el("div", { class: "f-text", text: item.text, title: item.text }),
          meta ? el("div", { class: "f-meta", text: meta }) : null,
        ]),
        el("button", { class: "primary", text: is === "busy" ? "Asking\u2026" : is === "again" ? "Ask again" : "Ask " + ai(), disabled: S.asking || !ready || is === "busy",
          title: ready ? "Ask " + ai() + " about just this warning, with its pages" : ai() + " is not set up on this computer", onclick: () => askClicked([item]) }),
      ]));
    });
  }

  function sameKeys(a, b) { return a.length === b.length && a.every((k) => b.includes(k)); }
  function askFindings(keys, fromClick) {
    const b = S.bucket, t = S.ticks, max = (S.ctx && S.ctx.maxPages) || 10;
    if (!b) return;
    const found = b.findings.filter((f) => keys.includes(f.key));
    if (!found.length) return;
    keys = found.map((f) => f.key);
    const pages = [];
    found.forEach((f) => f.pages.concat(f.morePages || []).forEach((p) => { if (!pages.includes(p)) pages.push(p); }));
    t.findings = new Set(keys); t.pages = new Set(pages.slice(0, max)); t.touched = true;
    S.pastNotice = null;
    const auto = !S.settings || S.settings.auto_ask !== false;
    if (fromClick) {
      if (document.body.classList.contains("collapsed")) setCollapsed(false);
      const sig = keys.slice().sort().join(",");
      const busy = S.chat && S.chat.status === "working" && chatIsAbout(b) && S.lastAsk && sameKeys(S.lastAsk.findings || [], keys);
      if (busy || S.autoAsked.has(sig)) { renderContext(); return; }
      const past = (b.past || []).find((p) => (p.findings || []).some((k) => keys.includes(k)));
      if (past || !auto) {
        S.pastNotice = past ? { keys, at: past.at } : null;
        S.expanded = true; renderContext(); return;
      }
      S.autoAsked.add(sig);
    }
    sendAsk({ bucket: { book: b.book, key: b.key }, findings: keys, pages: [...t.pages].sort((a, c) => a - c),
      question: fromClick ? "" : ($("note") ? $("note").value : S.note), selection: siteSelection(), screen: "" }, true);
  }

  // ------------------------------------------------------ the bucket card
  function defaultTicks() {
    const b = S.bucket, t = S.ticks;
    t.findings = new Set(); t.pages = new Set(); t.added = new Set(); t.touched = false; t.allChips = false;
    if (!b) return;
    let open = b.findings.filter((f) => !f.marked && !f.informational && f.direct);
    if (!open.length) open = b.findings.filter((f) => !f.marked && !f.informational);
    open.filter((f) => !f.outside).slice(0, 4).forEach((f) => t.findings.add(f.key));
    // What the earlier reviewer marked correct is there to be checked too.
    b.findings.filter((f) => f.reviewer && !f.informational).slice(0, 4).forEach((f) => t.findings.add(f.key));
    defaultPages();
  }
  function defaultPages() {
    const b = S.bucket, t = S.ticks, max = (S.ctx && S.ctx.maxPages) || 10;
    if (!b || t.touched) return;
    let pages = [];
    b.findings.filter((f) => t.findings.has(f.key)).forEach((f) => f.pages.forEach((p) => { if (!pages.includes(p)) pages.push(p); }));
    if (!pages.length) pages = b.pages.length <= 4 ? b.pages.slice() : (b.viewed || []).slice();
    t.pages = new Set(pages.slice(0, max));
  }
  function candidatePages() {
    const b = S.bucket, all = new Set(S.ticks.added);
    if (b) { b.pages.forEach((p) => all.add(p)); b.findings.forEach((f) => f.pages.forEach((p) => all.add(p))); (b.viewed || []).forEach((p) => all.add(p)); }
    S.ticks.pages.forEach((p) => all.add(p));
    return [...all].sort((a, b2) => a - b2);
  }
  // Who answers: Claude or Gemini, as chosen in Settings. A conversation keeps
  // the one it was started with.
  function ai() { return (S.ctx && S.ctx.assistantName) || "Claude"; }
  function chatAi() { return (S.chat && S.chat.assistantName) || ai(); }
  function chatIsAbout(b) { return !!(S.chat && S.chat.about && b && S.chat.about.book === b.book && S.chat.about.key === b.key); }

  function renderContext() {
    const box = $("ctx-scroll"), foot = $("ctx-foot"), b = S.bucket, t = S.ticks, max = (S.ctx && S.ctx.maxPages) || 10;
    const old = $("note");
    renderClicked();
    const typing = old && document.activeElement === old ? [old.selectionStart, old.selectionEnd] : null;
    if (old) S.note = old.value;
    box.textContent = ""; foot.textContent = "";
    const hasThread = !!(S.chat && (S.chat.turns.length || S.chat.status !== "idle"));
    document.body.classList.toggle("has-thread", hasThread);
    $("context").classList.toggle("compact", hasThread && !S.expanded);
    if (hasThread && !S.expanded) {
      const label = b ? b.name + " · " + plural(t.findings.size, "warning") + ", " + plural(t.pages.size, "page") : W.none;
      foot.append(el("div", { class: "compact-line" }, [
        el("span", { class: "grow", text: label, title: label }),
        el("button", { text: b && !chatIsAbout(b) ? W.askAbout : "Ask again", onclick: () => { S.expanded = true; renderContext(); } }),
      ]));
      return;
    }
    if (S.bucketError) box.append(el("div", { class: "error", text: S.bucketError }));
    if (!b) {
      const signedIn = S.ctx && S.ctx.signedIn;
      box.append(el("div", { class: "ctx-empty", text: S.bucketLoading ? W.reading : signedIn
        ? W.openOne.charAt(0).toUpperCase() + W.openOne.slice(1) + " You can also ask about whatever is on screen: type a question and add the page numbers " + ai() + " should see."
        : "Sign in on the left. Then " + W.openOne }));
    } else {
      box.append(el("div", { class: "ctx-title" }, [el("b", { text: b.name }), el("span", { class: "ctx-sub", text: b.sub || plural(b.count, "record") + " in " + plural(b.groups, "group") })]));
      box.append(el("div", { class: "ctx-sub", text: b.bookTitle }));
      if (S.pastNotice) {
        box.append(el("div", { class: "notice" }, [
          el("span", { text: "You asked about this warning on " + S.pastNotice.at + ". The answer is under Earlier answers below." }),
          el("button", { text: "Ask again", onclick: () => askFindings(S.pastNotice.keys, false) }),
        ]));
      }
      if (b.findings.length) {
        box.append(el("div", { class: "ctx-label" }, ["Warnings", el("span", { class: "count", text: t.findings.size + " of " + b.findings.length + " ticked" })]));
        b.findings.forEach((f) => {
          const on = t.findings.has(f.key);
          const answered = f.reviewer ? (f.okLabel && f.okLabel !== "This is correct" ? "answered \u201C" + f.okLabel + "\u201D" : "marked correct") + " by " + (f.answeredBy || "the earlier reviewer") + " \u00B7 to check" : "";
          const row = el("label", { class: "finding" + (on ? " on" : "") + (f.marked && !f.reviewer ? " done" : "") + (f.reviewer ? " theirs" : "") }, [
            el("input", { type: "checkbox", checked: on, onchange: (e) => { e.target.checked ? t.findings.add(f.key) : t.findings.delete(f.key); defaultPages(); renderContext(); } }),
            el("div", {}, [
              el("div", { class: "f-title", text: f.title }),
              el("div", { class: "f-text", text: f.text }),
              el("div", { class: "f-meta", text: [f.pages.length ? "Pages " + f.pages.join(", ") : "", answered || f.state || (f.marked ? "already marked" : ""), f.informational ? "for information" : "", f.outside ? W.outside : !f.direct ? "raised on a related person" : ""].filter(Boolean).join(" · ") }),
            ]),
            el("button", { class: "f-ask", text: "Ask", title: "Ask " + ai() + " about just this warning, with its pages", disabled: !(S.ctx && S.ctx.ready),
              onclick: (e) => { e.preventDefault(); e.stopPropagation(); askFindings([f.key], false); } }),
          ]);
          box.append(row);
        });
      } else {
        box.append(el("div", { class: "ctx-label", text: W.noWarnings }));
      }
    }
    // page scans
    const pages = candidatePages();
    if (b || (S.ctx && S.ctx.book)) {
      box.append(el("div", { class: "ctx-label" }, ["Page scans to send", el("span", { class: "count", text: t.pages.size + " ticked" + (t.pages.size > max ? " (at most " + max + ")" : "") })]));
      const chips = el("div", { class: "chips" });
      const viewed = new Set((b && b.viewed) || []);
      let shown = pages;
      if (!t.allChips && pages.length > SHOWN_CHIPS) shown = pages.filter((p, i) => t.pages.has(p) || viewed.has(p) || i < SHOWN_CHIPS - t.pages.size);
      shown.forEach((p) => chips.append(el("span", {
        class: "chip" + (t.pages.has(p) ? " on" : "") + (viewed.has(p) ? " viewed" : ""), text: String(p), role: "button", tabindex: "0",
        title: viewed.has(p) ? "Page " + p + " (" + W.openedHere + ")" : "Page " + p,
        onclick: () => { t.pages.has(p) ? t.pages.delete(p) : t.pages.add(p); t.touched = true; renderContext(); },
        onkeydown: (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); e.target.click(); } },
      })));
      if (shown.length < pages.length) chips.append(el("span", { class: "chip-more", text: "+" + (pages.length - shown.length) + " more", onclick: () => { t.allChips = true; renderContext(); } }));
      chips.append(el("input", { class: "chip-add", type: "number", min: "1", placeholder: "+ page", title: "Add a page number and press Enter",
        onkeydown: (e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          const n = parseInt(e.target.value, 10);
          if (n > 0) { t.added.add(n); t.pages.add(n); t.touched = true; renderContext(); const add = document.querySelector(".chip-add"); if (add) add.focus(); }
        } }));
      box.append(chips);
    }
    const note = el("textarea", { id: "note", rows: "1", placeholder: b ? "Add a question or note for " + ai() + " (optional)" : "What do you want to ask?" });
    note.value = S.note;
    note.addEventListener("input", () => { S.note = note.value; });
    note.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || !e.shiftKey && !b)) { e.preventDefault(); ask(); } });
    foot.append(note);
    if (typing) { note.focus(); try { note.setSelectionRange(typing[0], typing[1]); } catch (e) {} }
    const working = S.asking || (S.chat && S.chat.status === "working");
    const tooMany = t.pages.size > max;
    const nothing = !b && !S.note.trim() && !t.pages.size;
    const button = el("button", { class: "primary", id: "ask", text: b ? "Ask " + ai() + W.about : "Ask " + ai() + "", disabled: working || tooMany || !(S.ctx && S.ctx.ready), title: "Alt+A", onclick: ask });
    const why = tooMany ? "Untick some pages: at most " + max + " go in one question." : working ? "" + ai() + " is working…" : b && !t.pages.size ? "No pages ticked: " + ai() + " " + W.onlySees : nothing ? "" : "";
    foot.append(el("div", { class: "ask-row" }, [button, el("span", { class: "why", text: why })]));
    if (b && b.past && b.past.length) {
      const past = el("details", { class: "past", open: !!S.pastNotice }, [el("summary", { text: W.past + " (" + b.past.length + ")" })]);
      b.past.forEach((p) => past.append(el("div", { class: "past-item" + (S.pastNotice && (p.findings || []).some((k) => S.pastNotice.keys.includes(k)) ? " hit" : "") }, [
        el("div", { class: "past-when", text: p.at + (p.pages && p.pages.length ? " · pages " + p.pages.join(", ") : "") + (p.question ? " · " + p.question : "") }),
        el("div", { class: "answer", html: markdown(p.answer) }),
      ])));
      box.append(past);
    }
  }

  async function loadBucket(keepTicks, fresh) {
    S.bucketLoading = !S.bucket;
    if (S.bucketLoading) renderContext();
    try {
      const ask = S.also.map((k) => "also=" + encodeURIComponent(k)).concat(fresh ? ["fresh=1"] : []);
      const reply = await api("/bucket" + (ask.length ? "?" + ask.join("&") : ""));
      S.bucketLoading = false;
      if (reply.error) { S.bucketError = reply.error; if (!keepTicks) S.bucket = null; renderContext(); return; }
      S.bucketError = "";
      S.bucket = reply.bucket;
      if (keepTicks && S.bucket) {
        const keys = new Set(S.bucket.findings.map((f) => f.key));
        S.ticks.findings.forEach((k) => { if (!keys.has(k)) S.ticks.findings.delete(k); });
      } else {
        defaultTicks();
        S.pastNotice = null; S.autoAsked = new Set();
        S.expanded = !(chatIsAbout(S.bucket) && S.chat.turns.length);
      }
      renderContext();
    } catch (e) { S.bucketLoading = false; S.bucketError = String(e.message || e); renderContext(); }
  }

  // ---------------------------------------------------- the conversation
  function renderThread() {
    const box = $("thread"), chat = S.chat;
    const pinned = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    box.textContent = "";
    $("followup").hidden = !(chat && chat.turns.some((t) => t.role === "assistant"));
    if (!chat) return;
    if (chat.about) box.append(el("div", { class: "thread-about", text: "About " + chat.about.name }));
    chat.turns.forEach((turn) => {
      if (turn.role === "user" && turn.auto) {
        box.append(el("div", { class: "turn auto", text: "Fetched " + (turn.pages && turn.pages.length > 1 ? "pages " : "page ") + (turn.pages || []).join(", ") + " for " + chatAi() + "" }));
        return;
      }
      if (turn.role === "user") {
        const meta = [turn.findings && turn.findings.length ? plural(turn.findings.length, "warning") : "", turn.pages && turn.pages.length ? "pages " + turn.pages.join(", ") : ""].filter(Boolean).join(" · ");
        box.append(el("div", { class: "turn user" }, [el("div", { class: "bubble", text: turn.text }), meta ? el("div", { class: "meta", text: meta }) : null]));
      } else {
        const copy = el("button", { class: "link", text: "Copy", onclick: () => { navigator.clipboard.writeText(turn.text).then(() => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 1200); }); } });
        box.append(el("div", { class: "turn assistant" }, [
          el("div", { class: "answer", html: markdown(turn.text) }),
          turn.notes && turn.notes.length ? el("div", { class: "kept", title: "Sent along with later questions about this book. Edit them in Settings." }, [
            el("div", { class: "kept-label", text: "Remembered for this book" }),
            el("ul", {}, turn.notes.map((n) => el("li", { text: n }))),
          ]) : null,
          turn.wrong && turn.wrong.length ? el("div", { class: "kept wrong", title: "Kept with a copy of the page scan. The flag button at the top lists them all." }, [
            el("div", { class: "kept-label", text: "Saved: marked correct, but the page says otherwise" }),
            el("ul", {}, turn.wrong.map((w) => el("li", {}, [el("b", { text: w.title + (w.by ? " (" + w.by + ")" : "") + (w.pages && w.pages.length ? ", page " + w.pages.join(", ") : "") + ": " }), el("span", { text: w.why })]))),
            el("button", { class: "link", text: "See all saved for this book", onclick: openWrong }),
          ]) : null,
          changesBox(chat, turn, chat.turns.indexOf(turn)),
          turn.problem ? el("div", { class: "wants", text: turn.problem }) : null,
          turn.tools && turn.tools.length ? el("div", { class: "wants", text: chatAi() + " also used: " + turn.tools.join(", ") + ". It was told to use only the page scans, so check this answer against the pages." }) : null,
          turn.wants && turn.wants.length ? el("div", { class: "wants" }, [
            el("span", { text: "" + chatAi() + " wants " + (turn.wants.length > 1 ? "pages " : "page ") + turn.wants.join(", ") + ". " }),
            el("button", { text: "Send " + (turn.wants.length > 1 ? "them" : "it"), disabled: chat.status === "working", onclick: async () => {
              const reply = await api("/say", { text: "", pages: turn.wants });
              if (reply.chat) { S.chatSig = ""; setChat(reply.chat); }
            } }),
          ]) : null,
          turn.done ? el("div", { class: "meta" }, [copy, el("span", { text: [turn.stopped ? "stopped" : "", turn.fetching ? "asked for " + (turn.fetching.length > 1 ? "pages " : "page ") + turn.fetching.join(", ") : "", turn.seconds ? turn.seconds + " s" : ""].filter(Boolean).join(" · ") })]) : null,
        ]));
      }
    });
    if (chat.status === "working") {
      box.append(el("div", { class: "working" }, [
        el("span", { class: "dots", html: "<span></span><span></span><span></span>" }),
        el("span", { text: (chat.stage || "Working") + "…" }),
        el("button", { class: "link", text: "Stop", onclick: async () => { const r = await api("/stop", {}); setChat(r.chat); } }),
      ]));
    }
    if (chat.status === "error") {
      box.append(el("div", { class: "error" }, [
        el("div", { text: chat.error || "Something went wrong." }),
        S.lastAsk ? el("button", { text: "Try again", onclick: () => sendAsk(S.lastAsk) }) : null,
      ]));
    }
    if (pinned) box.scrollTop = box.scrollHeight;
    $("followup-send").disabled = chat.status === "working";
    $("model-tag").textContent = modelName();
  }
  function modelName() {
    const live = S.chat && S.chat.model;
    if (live) return live.replace(/^claude-/, "").replace(/-(\d+)-(\d+)$/, " $1.$2").replace(/-(\d+)$/, " $1");
    if (!S.settings) return "";
    return S.ctx && S.ctx.assistant === "gemini" ? (S.settings.gemini_model || "default model") : S.settings.model;
  }

  // ------------------------------------------------------- auto review
  // With auto review on, the app makes the changes an answer asks for on the
  // site and lists them under the answer. The site's page keeps its own copy
  // of the bucket, so it is then asked to read the bucket again, through its
  // own bucket picker: the same as picking the bucket in its list.
  const MARK = { done: "\u2713", same: "=", failed: "\u2717", skipped: "\u2013" };
  function changeItems(items) {
    return el("ul", { class: "changes" }, (items || []).map((i) => el("li", { class: "change " + i.state }, [
      el("span", { class: "mark", text: MARK[i.state] || "" }),
      el("span", { text: i.text + (i.state === "same" ? " (no change needed" + (i.why ? ": " + i.why : "") + ")" : i.state === "failed" ? " \u2014 NOT done" + (i.why ? ": " + i.why : "") : i.why ? " \u2014 " + i.why : "") }),
    ])));
  }
  function changesBox(chat, turn, index) {
    const c = turn.changes;
    if (!c) return null;
    if (c.state === "working") return el("div", { class: "kept acted" }, [el("div", { class: "kept-label", text: "Making the changes on the site\u2026" })]);
    const failed = (c.items || []).some((i) => i.state === "failed") || !!c.error;
    const gone = (c.warnings || []).filter((w) => w.state !== "open").length;
    return el("div", { class: "kept acted" + (failed ? " failed" : ""), title: "What auto review did on the site after this answer. Everything is also written to changes.jsonl." }, [
      el("div", { class: "kept-label", text: (c.made ? "Done on the site" : "Nothing was changed on the site") + (c.name ? " \u00b7 " + c.name : "") }),
      changeItems(c.items),
      c.error ? el("div", { class: "change-error", text: c.error }) : null,
      c.warnings && c.warnings.length ? el("div", { class: "change-after", text: gone === c.warnings.length
        ? (gone === 1 ? "The site no longer lists this warning as open." : "The site no longer lists these " + gone + " warnings as open.")
        : gone ? gone + " of " + c.warnings.length + " warnings are no longer open on the site; the rest still are." : (c.warnings.length === 1 ? "The site still lists this warning." : "The site still lists these warnings.") }) : null,
      S.stalePage && S.stalePage === c.key && c.made ? el("div", { class: "change-error", text: "The site's page still shows this bucket as it was. Pick the bucket again in the site's bucket list to see the changes; until then the site will not save a group change made there." }) : null,
      c.undone ? el("div", {}, [el("div", { class: "kept-label", text: "Put back" }), changeItems(c.undone.items), c.undone.error ? el("div", { class: "change-error", text: c.undone.error }) : null]) : null,
      c.canUndo ? el("button", { class: "link", text: "Put these changes back", disabled: chat.status === "working", onclick: async () => {
        if (!window.confirm("Put back the changes made after this answer?\n\nThe groups, stars and answers go back to what they were before it.")) return;
        const reply = await api("/changes", { undo: index });
        if (reply.error) window.alert(reply.error);
        if (reply.chat) { S.chatSig = ""; setChat(reply.chat); }
      } }) : null,
    ]);
  }
  function sitePicker() {
    const doc = siteDoc(), node = doc && doc.querySelector(".mr-bucketsel");
    if (!node) return null;
    const name = Object.keys(node).find((k) => k.indexOf("__reactFiber$") === 0);
    let fiber = name ? node[name] : null;
    for (let i = 0; fiber && i < 12; i += 1, fiber = fiber.return) {
      const props = fiber.memoizedProps;
      if (props && typeof props.onSelect === "function" && Array.isArray(props.buckets)) return props;
    }
    return null;
  }
  function rereadBucket(key) {
    // Only when the site is showing that bucket: any other it reads afresh when it is opened.
    if (!S.ctx || !S.ctx.bucket || S.ctx.bucket.key !== key) return;
    const seq = S.ctx.bucket.seq;
    try { const picker = sitePicker(); if (picker) picker.onSelect(key); } catch (e) {}
    setTimeout(() => {        // the site has read it again when its count of reads has gone up
      const now = S.ctx && S.ctx.bucket;
      const stale = !!(now && now.key === key && now.seq === seq);
      if ((S.stalePage === key) !== stale) { S.stalePage = stale ? key : ""; renderThread(); }
      if (stale) loadBucket(true, true);
    }, 9000);
  }
  function afterChanges(chat) {
    if (!chat || chat.status === "working") return;
    chat.turns.forEach((turn, i) => {
      const c = turn.changes;
      if (!c || c.state !== "done" || !(c.made || c.undone)) return;
      const id = chat.id + ":" + i + (c.undone ? ":back" : "");
      if (S.reread.has(id)) return;
      S.reread.add(id);
      rereadBucket(c.key);
    });
  }
  function showAutoTag() {
    const on = !!(S.canAct && S.settings && S.settings.auto_review);
    $("auto-tag").hidden = !S.canAct;          // only the merge review window has it
    $("auto-tag").textContent = on ? "Auto: on" : "Auto: off";
    $("auto-tag").classList.toggle("on", on);
    document.body.classList.toggle("auto-review", on);
  }
  async function switchAuto() {
    const on = !(S.settings && S.settings.auto_review);
    if (on && !window.confirm("Switch auto review on?\n\nFrom the next question, the app makes the changes an answer asks for on the site itself, as you, without asking first: moving rows between groups, starring values, removing a wrong parent or marriage. Each change is listed under the answer with a way to put it back.\n\nSettings (the gear) has two more choices: joining across buckets, and answering warnings for you.")) return;
    const reply = await api("/settings", { auto_review: on });
    if (reply.settings) { S.settings = reply.settings; showAutoTag(); if ($("set-autoreview")) { $("set-autoreview").checked = on; showAutoRows(); } }
  }

  let chatTimer = null;
  function setChat(chat) {
    const sig = chat ? chat.id + ":" + chat.rev : "";
    const changed = sig !== S.chatSig;
    const wasWorking = S.chat && S.chat.status === "working";
    S.chat = chat || null; S.chatSig = sig;
    if (changed) renderThread();
    if (changed) afterChanges(chat);
    const working = chat && chat.status === "working";
    const threadNow = !!(chat && (chat.turns.length || chat.status !== "idle"));
    if (wasWorking !== working || (changed && !chat) || threadNow !== document.body.classList.contains("has-thread")) renderContext();
    clearTimeout(chatTimer);
    if (working) chatTimer = setTimeout(pollChat, 350);
  }
  async function pollChat() { try { setChat((await api("/chat")).chat); } catch (e) { chatTimer = setTimeout(pollChat, 1500); } }

  async function sendAsk(request, replace) {
    if (S.asking) return;
    if (replace && S.chat && S.chat.status === "working") { try { await api("/stop", {}); } catch (e) {} }
    S.asking = true; S.lastAsk = request; S.expanded = false;
    renderContext();
    try {
      const reply = await api("/ask", request);
      if (reply.error) { S.bucketError = reply.error; S.expanded = true; }
      else { S.bucketError = ""; S.note = ""; S.chatSig = ""; setChat(reply.chat); }
    } catch (e) { S.bucketError = String(e.message || e); S.expanded = true; }
    S.asking = false;
    renderContext();
    $("thread").scrollTop = $("thread").scrollHeight;
  }
  function ask() {
    const b = S.bucket, t = S.ticks, max = (S.ctx && S.ctx.maxPages) || 10;
    if (S.asking || (S.chat && S.chat.status === "working") || t.pages.size > max || !(S.ctx && S.ctx.ready)) return;
    const note = $("note") ? $("note").value : S.note;
    if (!b && !note.trim() && !t.pages.size) { if ($("note")) $("note").focus(); return; }
    sendAsk({
      bucket: b ? { book: b.book, key: b.key } : null,
      findings: [...t.findings], pages: [...t.pages].sort((a, c) => a - c), question: note,
      selection: siteSelection(), screen: b ? "" : siteText(),
    });
  }

  // ---------------------------------------------------- earlier answers
  // Every answer is kept. This lists them newest first, whatever bucket is
  // open now, so an instruction can be read again after moving on.
  function showView(name) {
    ["main", "settings", "history", "wrong"].forEach((v) => { $("view-" + v).hidden = v !== name; });
  }
  function firstLine(text) {
    const line = String(text || "").split("\n").map((l) => l.replace(/[*_#>`]/g, "").trim()).find(Boolean) || "";
    return line.length > 140 ? line.slice(0, 139) + "\u2026" : line;
  }
  function renderHistory() {
    const box = $("hist-list"), h = S.history;
    box.textContent = "";
    if (!h) return;
    const only = $("hist-book").checked && h.book;
    const list = h.answers.filter((a) => !only || a.book === h.book);
    if (!list.length) { box.append(el("div", { class: "hist-empty", text: only && h.answers.length ? "No answers for this book yet. Untick \u201CThis book only\u201D to see the others." : "No answers yet. They appear here as Claude gives them." })); return; }
    list.forEach((a, i) => {
      const copy = el("button", { class: "link", text: "Copy", onclick: () => { navigator.clipboard.writeText(a.answer).then(() => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 1200); }); } });
      box.append(el("details", { class: "hist-item", open: i === 0 }, [
        el("summary", null, [
          el("b", { text: a.name || a.key || W.one }),
          el("span", { class: "hist-when", text: [a.at, a.pages && a.pages.length ? "pages " + a.pages.join(", ") : "", a.question].filter(Boolean).join(" \u00B7 ") }),
          el("span", { class: "hist-first", text: firstLine(a.answer) }),
        ]),
        el("div", { class: "answer", html: markdown(a.answer) }),
        el("div", { class: "meta" }, [copy]),
      ]));
    });
  }
  async function openHistory() {
    showView("history");
    try { S.history = await api("/history"); } catch (e) { S.history = { answers: [], book: null }; }
    renderHistory();
    $("hist-list").scrollTop = 0;
  }

  // ------------------------------- the earlier reviewer's wrong answers
  // Warnings the earlier reviewer marked correct that the assistant found the
  // page does not bear out: the reason, kept with a copy of the page scan.
  function renderWrong() {
    const box = $("wrong-list"), w = S.wrong;
    box.textContent = "";
    $("wrong-report").disabled = $("wrong-folder").disabled = !(w && w.cases.length);
    if (!w) return;
    if (w.error) box.append(el("div", { class: "error", text: w.error }));
    if (!w.cases.length) {
      box.append(el("div", { class: "hist-empty", text: w.book
        ? "Nothing saved for this book. When you ask about a warning the earlier reviewer marked correct and the page shows it is not, the reason and a copy of the page are kept here."
        : "Open a book first. What is saved is listed for the book that is open." }));
      return;
    }
    w.cases.forEach((c, i) => {
      box.append(el("details", { class: "hist-item", open: i === 0 }, [
        el("summary", null, [
          el("b", { text: c.bucketName || c.bucket || W.one }),
          el("span", { class: "hist-when", text: [c.title, "marked \u201C" + (c.answer || "This is correct") + "\u201D by " + (c.by || "the earlier reviewer"), c.pages && c.pages.length ? "page " + c.pages.join(", ") : ""].filter(Boolean).join(" \u00B7 ") }),
          el("span", { class: "hist-first", text: firstLine(c.why) }),
        ]),
        el("div", { class: "answer" }, [
          el("div", { class: "wrong-warning", text: c.text }),
          el("div", { class: "wrong-why" }, [el("b", { text: "Why it is not correct: " }), el("span", { text: c.why })]),
        ]),
        el("div", { class: "meta" }, [
          el("span", { text: "Saved " + c.at + (c.images && c.images.length ? " with the scan of page " + c.pages.join(", ") : " (no page copy)") }),
          el("button", { class: "link", text: "Remove", title: "Remove this one, for example when you have read the page and the reviewer was right", onclick: async () => {
            if (!window.confirm("Remove this saved answer and its page copy?")) return;
            S.wrong = await api("/wrong", { book: c.book, remove: c.id }); renderWrong();
          } }),
        ]),
      ]));
    });
  }
  async function openWrong() {
    showView("wrong");
    try { S.wrong = await api("/wrong"); } catch (e) { S.wrong = { cases: [], book: null, error: String(e.message || e) }; }
    renderWrong();
    $("wrong-list").scrollTop = 0;
  }
  async function showWrong(what) {
    if (!S.wrong || !S.wrong.book) return;
    try { const r = await api("/wrong", { book: S.wrong.book, open: what }); if (r.error) throw new Error(r.error); }
    catch (e) { S.wrong.error = "Could not open it: " + String(e.message || e); renderWrong(); }
  }

  // --------------------------------------------------------- the settings
  async function openSettings() {
    const reply = await api("/settings");
    S.settings = reply.settings; S.canAct = !!reply.canAct;
    $("auto-box").hidden = !S.canAct;
    $("set-autoreview").checked = !!reply.settings.auto_review;
    $("set-autojoin").checked = reply.settings.auto_join !== false;
    $("set-autoanswer").checked = !!reply.settings.auto_answer;
    showAutoRows();
    const fill = (select, values, current, names) => { select.textContent = ""; values.forEach((v) => select.append(el("option", { value: v, text: (names && names[v]) || v, selected: v === current }))); };
    fill($("set-model"), reply.models, reply.settings.model, { sonnet: "Sonnet (faster)", opus: "Opus (recommended)", fable: "Fable (most capable, uses more of your limit)", haiku: "Haiku (fastest)" });
    fill($("set-effort"), reply.efforts, reply.settings.effort, { "": "Default", low: "Low (quicker)", medium: "Medium", high: "High", xhigh: "Extra high (slower)" });
    $("set-assistant").textContent = "";
    (reply.assistants || []).forEach((a) => $("set-assistant").append(el("option", { value: a.id, text: a.name + (a.id === "gemini" ? " (Google, through Antigravity)" : " (through Claude Code)") + (a.found ? "" : " \u2014 not installed"), selected: a.id === reply.settings.assistant })));
    const gm = [{ id: "", name: "Default" }].concat(reply.geminiModels || []);
    if (reply.settings.gemini_model && !gm.some((m) => m.id === reply.settings.gemini_model)) gm.push({ id: reply.settings.gemini_model, name: reply.settings.gemini_model });
    $("set-gemini-model").textContent = "";
    gm.forEach((m) => $("set-gemini-model").append(el("option", { value: m.id, text: m.name, selected: m.id === reply.settings.gemini_model })));
    showAssistantRows();
    $("set-split").checked = reply.settings.split_spreads;
    $("set-auto").checked = reply.settings.auto_ask !== false;
    $("set-autopages").checked = reply.settings.auto_pages !== false;
    $("set-instructions").value = reply.instructions;
    $("set-note").textContent = reply.isDefault ? "These are the built-in instructions." : "These are your own instructions.";
    showNotes(reply.notes);
    showScans(reply.scans);
    showView("settings");
  }
  function showScans(scans) {
    const pages = scans ? scans.pages : 0;
    const size = scans ? scans.bytes / 1048576 : 0;
    $("set-scans").textContent = (pages ? pages + (pages === 1 ? " page, " : " pages, ") + (size < 10 ? size.toFixed(1) : Math.round(size)) + " MB. " : "None yet. ")
      + "A page is downloaded the first time a question needs it and read from this computer after that, " + W.scansKept + ". Pages not used for 30 days are deleted.";
    $("set-scans-clear").disabled = !pages;
  }
  async function clearScans() {
    const reply = await api("/settings", { clear_scans: true });
    showScans(reply.scans);
  }
  function showAutoRows() {
    const on = $("set-autoreview").checked;
    $("set-autojoin").disabled = !on; $("set-autoanswer").disabled = !on;
  }
  function showAssistantRows() {
    const gemini = $("set-assistant").value === "gemini";
    $("row-model").hidden = gemini; $("row-effort").hidden = gemini; $("row-gemini-model").hidden = !gemini;
  }
  function showNotes(notes) {
    S.notesBook = notes ? notes.book : "";
    $("set-notes-box").hidden = !notes;
    if (!notes) return;
    $("set-notes").value = notes.text;
    $("set-notes-hint").textContent = "For " + notes.title + ". The assistant adds a line here " + W.notesWhen + " or shows a way this book keeps being misread, and gets these lines with every later question about the book. One note per line. Correct or delete any that are wrong, then Save.";
  }
  async function saveSettings(reset) {
    const body = { assistant: $("set-assistant").value, gemini_model: $("set-gemini-model").value, model: $("set-model").value, effort: $("set-effort").value, split_spreads: $("set-split").checked, auto_ask: $("set-auto").checked, auto_pages: $("set-autopages").checked, auto_review: $("set-autoreview").checked, auto_join: $("set-autojoin").checked, auto_answer: $("set-autoanswer").checked, instructions: $("set-instructions").value, reset: !!reset };
    if (S.notesBook) body.notes = { book: S.notesBook, text: $("set-notes").value };
    const reply = await api("/settings", body);
    S.settings = reply.settings;
    $("set-instructions").value = reply.instructions;
    showNotes(reply.notes);
    showScans(reply.scans);
    $("set-note").textContent = "Saved. " + (reply.isDefault ? "Using the built-in instructions." : "Using your own instructions.") + " It applies from the next question.";
    $("model-tag").textContent = modelName();
    showAutoTag();
  }
  function closeSettings() { showView("main"); }

  // ------------------------------------------------------- panel chrome
  function setCollapsed(on) {
    document.body.classList.toggle("collapsed", on);
    $("reopen").hidden = !on;
    try { localStorage.setItem(COLLAPSED, on ? "1" : ""); } catch (e) {}
  }
  function setWidth(px) {
    const width = Math.max(320, Math.min(Math.round(window.innerWidth * 0.62), Math.round(px)));
    $("panel").style.flexBasis = width + "px"; $("panel").style.width = width + "px";
    return width;
  }
  // The bar between the warnings and Claude's answer: drag it to share the height.
  function setContextHeight(px) {
    const box = $("context");
    if (!px) { box.classList.remove("sized"); box.style.removeProperty("--ctx-h"); return 0; }
    const height = Math.max(90, Math.min($("view-main").clientHeight - 150, Math.round(px)));
    box.style.setProperty("--ctx-h", height + "px"); box.classList.add("sized");
    return height;
  }
  function wireSplit() {
    const split = $("split");
    const keep = (height) => { try { if (height) localStorage.setItem(CTX_HEIGHT, String(height)); else localStorage.removeItem(CTX_HEIGHT); } catch (e) {} };
    try { setContextHeight(parseInt(localStorage.getItem(CTX_HEIGHT), 10) || 0); } catch (e) {}
    split.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      document.body.classList.add("dragging-y"); $("drag-cover").hidden = false;
      const at = (ev) => ev.clientY - $("context").getBoundingClientRect().top;
      const move = (ev) => setContextHeight(at(ev));
      const up = (ev) => {
        document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", up);
        document.body.classList.remove("dragging-y"); $("drag-cover").hidden = true;
        keep(setContextHeight(at(ev)));
      };
      document.addEventListener("pointermove", move); document.addEventListener("pointerup", up);
    });
    split.addEventListener("dblclick", () => keep(setContextHeight(0)));
  }
  // A second window of the site, for looking something up without leaving the
  // bucket: this window's page stays as it is, so the site's timer keeps its count.
  function openLookup() {
    let path = "/";
    try { const where = site.contentWindow.location; if (where.origin === location.origin && !where.pathname.startsWith("/_assistant")) path = where.pathname + where.search; } catch (e) {}
    window.open("http://localhost:" + location.port + path, "b2tLookup", "popup,width=1200,height=900");
  }
  function onKey(e) {
    if (!e.altKey || e.ctrlKey || e.metaKey) return;
    const k = (e.key || "").toLowerCase();
    if (k === "a") { e.preventDefault(); if (document.body.classList.contains("collapsed")) setCollapsed(false); S.expanded = true; renderContext(); ask(); }
    if (k === "c") { e.preventDefault(); setCollapsed(!document.body.classList.contains("collapsed")); }
    if (k === "arrowleft" || k === "arrowright") { e.preventDefault(); if (!e.repeat) go(k === "arrowleft" ? -1 : 1); }
  }
  function wire() {
    $("btn-hide").onclick = () => setCollapsed(true);
    $("reopen").onclick = () => setCollapsed(false);
    $("btn-lookup").onclick = openLookup;
    document.querySelectorAll(".nav-back").forEach((b) => { b.onclick = () => go(-1); });
    document.querySelectorAll(".nav-forward").forEach((b) => { b.onclick = () => go(1); });
    $("btn-history").onclick = () => ($("view-history").hidden ? openHistory() : showView("main"));
    $("hist-back").onclick = () => showView("main");
    $("hist-book").onchange = renderHistory;
    $("btn-wrong").onclick = () => ($("view-wrong").hidden ? openWrong() : showView("main"));
    $("wrong-back").onclick = () => showView("main");
    $("wrong-report").onclick = () => showWrong("report");
    $("wrong-folder").onclick = () => showWrong("folder");
    wireSplit();
    $("btn-reload").onclick = () => { if (!okToReload()) return; try { site.contentWindow.location.reload(); } catch (e) { site.src = "/"; } };
    $("btn-new").onclick = async () => { await api("/clear", {}); S.chatSig = "x"; setChat(null); S.expanded = true; renderContext(); };
    $("btn-settings").onclick = () => ($("view-settings").hidden ? openSettings() : closeSettings());
    $("set-back").onclick = closeSettings;
    $("set-save").onclick = () => saveSettings(false);
    $("set-reset").onclick = () => saveSettings(true);
    $("set-scans-clear").onclick = () => clearScans().catch(() => {});
    $("set-assistant").onchange = showAssistantRows;
    $("set-autoreview").onchange = showAutoRows;
    $("auto-tag").onclick = switchAuto;
    $("followup").addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = $("followup-text").value.trim();
      const max = (S.ctx && S.ctx.maxPages) || 10;
      const pages = [...new Set(($("followup-pages").value.match(/\d+/g) || []).map(Number).filter((n) => n > 0))].slice(0, max);
      if ((!text && !pages.length) || (S.chat && S.chat.status === "working")) return;
      $("followup-text").value = ""; $("followup-pages").value = "";
      const reply = await api("/say", { text, pages });
      if (reply.error) { S.bucketError = reply.error; renderContext(); }
      if (reply.chat) { S.chatSig = ""; setChat(reply.chat); $("thread").scrollTop = $("thread").scrollHeight; }
    });
    $("followup-pages").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("followup").requestSubmit(); } });
    $("followup-text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("followup").requestSubmit(); } });
    document.addEventListener("keydown", onKey);
    document.addEventListener("keydown", onReloadKey, true);
    setInterval(renderTimer, 1000);
    const grip = $("grip");
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      document.body.classList.add("dragging"); $("drag-cover").hidden = false;
      const move = (ev) => setWidth(window.innerWidth - ev.clientX);
      const up = (ev) => {
        document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", up);
        document.body.classList.remove("dragging"); $("drag-cover").hidden = true;
        api("/settings", { panel_width: setWidth(window.innerWidth - ev.clientX) }).catch(() => {});
      };
      document.addEventListener("pointermove", move); document.addEventListener("pointerup", up);
    });
  }

  // ------------------------------------------------------------ the loop
  let lastBucketLoad = 0, reading = null;
  // One look at what the app reports: who is signed in, which bucket is open,
  // how the conversation stands. One at a time, whoever asks.
  function refresh() {
    if (!reading) reading = readContext().finally(() => { reading = null; });
    return reading;
  }
  async function readContext() {
    const ctx = await api("/context");
    const shape = [ctx.signedIn, ctx.ready, ctx.book, ctx.assistant, ctx.problem || ""].join("|");
    $("ai-name").textContent = chatAi();
    if (ctx.assistant !== (S.ctx || {}).assistant) setTimeout(() => { $("model-tag").textContent = modelName(); }, 0);
    const reshaped = shape !== S.ctxShape;
    S.ctx = ctx; S.ctxShape = shape;
    const sig = ctx.chat ? ctx.chat.id + ":" + ctx.chat.rev : "";
    if (sig !== S.chatSig && !(S.chat && S.chat.status === "working")) setChat((await api("/chat")).chat);
    $("banner").hidden = ctx.ready;
    if (!ctx.ready) $("banner").textContent = ctx.assistant === "gemini"
      ? "Google’s Antigravity program (agy) was not found on this computer. Install Antigravity and run “agy” once in a terminal to sign in with your Google account, or choose Claude in Settings."
      : (ctx.problem || "Claude Code was not found on this computer. Install it, run “claude” once in a terminal to sign in, then reopen this window.").replace(/`/g, "");
    const id = ctx.bucket ? ctx.bucket.book + "\n" + ctx.bucket.key + "\n" + ctx.bucket.at : "";
    if (id !== S.bucketId) {
      S.bucketId = id; S.bucketSeq = ctx.bucket ? ctx.bucket.seq : -1; lastBucketLoad = Date.now();
      forgetClicked(); S.switching = true;
      try { if (id) await loadBucket(false); else { S.bucket = null; renderContext(); } }
      finally { S.switching = false; }
      syncClicked();       // a warning already open when the bucket came in
    } else if (ctx.bucket && ctx.bucket.seq !== S.bucketSeq && Date.now() - lastBucketLoad > 3000) {
      S.bucketSeq = ctx.bucket.seq; lastBucketLoad = Date.now();
      await loadBucket(true);      // the site read the bucket again: pick up what changed
    } else if (S.bucket && JSON.stringify(ctx.viewed) !== JSON.stringify(S.bucket.viewed)) {
      S.bucket.viewed = ctx.viewed; defaultPages(); renderContext();
    } else if (reshaped) renderContext();
  }
  async function tick() {
    try { await refresh(); }
    catch (e) {
      $("banner").hidden = false;
      $("banner").textContent = "The app behind this window has stopped. Close the window and start " + W.restart + " again.";
    }
    setTimeout(tick, 1300);
  }

  async function start() {
    wire();
    // Wording another window sent for the page itself: hover texts and the note under Settings.
    Object.entries(W.titles || {}).forEach(([id, text]) => { if ($(id)) $(id).title = text; });
    if (W.sent && $("set-sent")) $("set-sent").textContent = W.sent;
    if (W.title) document.title = W.title;
    let collapsed = false;
    try { collapsed = localStorage.getItem(COLLAPSED) === "1"; } catch (e) {}
    setCollapsed(collapsed);
    try {
      const reply = await api("/settings");
      S.settings = reply.settings; S.canAct = !!reply.canAct;
      setWidth(reply.settings.panel_width);
      $("model-tag").textContent = modelName();
      showAutoTag();
    } catch (e) {}
    startSite();
    renderContext();
    if (location.hash === "#settings") openSettings();
    if (location.hash === "#history") openHistory();
    if (location.hash === "#wrong") openWrong();
    tick();
  }
  start();
})();
