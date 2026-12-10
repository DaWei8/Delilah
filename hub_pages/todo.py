"""Delilah Hub: TodoPage."""
import time

from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout

import store
import ui_kit as ui
from ui_kit import C, Chip, Composer, EmptyState, IconButton, Row, Section, Segmented

from hub_pages.common import BUCKETS, Page, _parse_task, _reveal_settings, bucket, fmt_ts, open_task_target, run_bg, task_link_chip


class TodoPage(Page):
    title = "To-Do"
    subtitle = "Your tasks, plus tasks from GNOME and Google. Say “Delilah, add buy bread to my list.”"

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.overflow_menu(self, [
            ("Connect Google account", self._connect_gnome),
            ("Sync Google Tasks", self._connect_google_tasks),
            None,
            ("Refresh", lambda: self.refresh(True)),
        ]))
        kpi_g = QHBoxLayout()
        kpi_g.setSpacing(12)
        self.k_open = ui.GradientHeroCard("Open Tasks", "0", "Pending to-dos", 0.0, "violet", "todo", compact=True)
        self.k_high = ui.GradientHeroCard("High Priority", "0", "Needs attention", 0.0, "amber", "spark", compact=True)
        self.k_done = ui.GradientHeroCard("Completed", "0", "Finished tasks", 0.0, "emerald", "check", compact=True)
        for c in (self.k_open, self.k_high, self.k_done):
            kpi_g.addWidget(c, 1)
        self.body.addLayout(kpi_g)
        self.composer = Composer("Add a task. Try “Send invoice to Ada tomorrow 5pm !high”",
                                 parse=lambda t: _parse_task(t)[3])
        self.composer.submitted.connect(self._add)
        self.body.addWidget(self.composer)

        bar = QHBoxLayout()
        self.view = Segmented([("open", "Open"), ("done", "Completed")])
        self.view.changed.connect(lambda _: self.refresh(True))
        bar.addWidget(self.view)
        bar.addStretch()
        self.search = ui.SearchField("Filter tasks")
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(lambda _: self.refresh(True))
        bar.addWidget(self.search)
        self.body.addLayout(bar)

        self.list = QVBoxLayout()
        self.list.setSpacing(18)
        self.body.addLayout(self.list)
        self.body.addStretch()
        self._remote, self._events, self._last_remote, self._sig = [], [], 0.0, None

    # remote sources -------------------------------------------------------
    def _connect_gnome(self):
        import gcal
        gcal.connect_google()
        self.toast("Settings → Online Accounts is opening: click Google, sign in, keep Calendar on.")
        _reveal_settings(self)

    def _connect_google_tasks(self):
        import google_sync
        self.toast("Opening Google sign-in…")
        run_bg(google_sync.connect_interactive, self._oauth_done)

    def _oauth_done(self, res):
        if isinstance(res, Exception):
            self.toast(f"Couldn't connect: {res}")
            return
        ok, msg = res
        self.toast(msg)
        if ok:
            self.refresh(True)

    # actions ---------------------------------------------------------------
    def _add(self, t):
        title, due, prio, _ = _parse_task(t)
        import google_sync
        remote_id = google_sync.push_google_task(title, due) if google_sync.is_connected() else ""
        store.add_todo(title, due, prio, source="Google Tasks" if remote_id else "local", remote_id=remote_id, url=store.extract_url(t))
        self.composer.clear()
        self.toast(f"Added “{title}”.")
        self.refresh(True)

    def _complete(self, r):
        done = store.complete_todo(todo_id=r["id"])
        if done and done.get("remote_id"):
            import google_sync
            google_sync.complete_google_task(done["remote_id"])
        self.toast(f"Completed “{r['title']}”.", "Undo", lambda: self._reopen(r))
        self.refresh(True)

    def _reopen(self, r):
        with store.db() as con:
            con.execute("UPDATE todos SET done=0, completed_at=0 WHERE id=?", (r["id"],))
        self.refresh(True)

    def _delete(self, r):
        store.delete_todo(r["id"])
        def undo():
            with store.db() as con:
                con.execute("INSERT INTO todos (id, title, due, priority, done, source, remote_id, created_at, completed_at)"
                            " VALUES (?,?,?,?,?,?,?,?,?)", (r["id"], r["title"], r["due"], r["priority"], r["done"],
                                                            r["source"], r.get("remote_id", ""), r["created_at"],
                                                            r.get("completed_at", 0)))
            self.refresh(True)
        self.toast(f"Deleted “{r['title']}”.", "Undo", undo)
        self.refresh(True)

    # render ----------------------------------------------------------------
    def refresh(self, force=False):
        if time.time() - self._last_remote > 60:
            self._last_remote = time.time()

            def fetch():
                import gcal
                import google_sync
                rem = gcal.list_eds_tasks()
                if google_sync.is_connected():
                    rem = rem + google_sync.fetch_google_tasks()
                now = time.time()
                return rem, gcal.list_events(now - 1800, now + 48 * 3600)
            run_bg(fetch, self._on_remote)
        q = self.search.text().strip().lower()
        if self.view.current == "done":
            with store.db() as con:
                rows = [dict(r) for r in con.execute("SELECT * FROM todos WHERE done=1 ORDER BY completed_at DESC LIMIT 200")]
        else:
            rows = store.list_todos(include_done=False)
        rows = [r for r in rows if q in r["title"].lower()]
        sig = (self.view.current, q, tuple((r["id"], r["done"], r["due"], r["priority"]) for r in rows),
               len(self._remote), len(self._events))
        if sig == self._sig and not force:
            return
        self._sig = sig
        ui.clear_layout(self.list)
        n_open_all = store.list_todos(include_done=False)
        n_open = len(n_open_all)
        n_high = sum(1 for r in n_open_all if r.get("priority") == "high")
        n_done = len(store.list_todos(include_done=True)) - n_open
        tot_all = max(1, n_open + n_done)
        self.k_open.set_data(str(n_open), "Pending to-dos", n_open / tot_all)
        self.k_high.set_data(str(n_high), "Marked !high", n_high / max(1, n_open))
        self.k_done.set_data(str(n_done), "All completed", n_done / tot_all)
        self.view.set_counts({"open": n_open})

        if self.view.current == "done":
            sec = Section("Completed", len(rows))
            for r in rows:
                sec.add(Row(r["title"], f"Completed {fmt_ts(r['completed_at'])}" if r.get("completed_at") else "Completed",
                            leading=ui.CheckCircle(True, lambda _=False, x=r: self._reopen(x)), dim_title=True,
                            actions=[IconButton("trash", "Delete", lambda _=False, x=r: self._delete(x))]))
            if rows:
                self.list.addWidget(sec)


            else:
                self.list.addWidget(EmptyState("todo", "Nothing completed yet", "Tasks you tick off appear here."))
            return

        local_titles = {r["title"].lower() for r in rows}
        remote = [t for t in self._remote if t["title"].lower() not in local_titles and q in t["title"].lower()]
        groups: dict[str, list] = {b: [] for b in BUCKETS + ["Anytime"]}
        for r in rows:
            groups[bucket(r["due"]) if r["due"] else "Anytime"].append(("local", r))
        for t in remote:
            groups[bucket(t["due"]) if t.get("due") else "Anytime"].append(("remote", t))
        any_rows = False
        for name, items in groups.items():
            if not items:
                continue
            any_rows = True
            sec = Section(name, len(items))
            for kind, r in sorted(items, key=lambda x: (x[1].get("priority") != "high", x[1].get("due") or 0)):
                meta = []
                if r.get("due"):
                    meta.append(fmt_ts(r["due"]))
                src = r.get("source", "local")
                if src and src != "local":
                    meta.append(src)
                trailing = [Chip("High", C["warn"], 44)] if r.get("priority") == "high" else []
                lc = task_link_chip(r)
                if lc:
                    btn = ui.button(lc[0], "ghost", lambda _=False, x=r: open_task_target(x, self), ico=lc[2])
                    btn.setToolTip(lc[1])
                    trailing.insert(0, btn)
                if kind == "local":
                    row = Row(r["title"], " · ".join(meta), leading=ui.CheckCircle(False, lambda _=False, x=r: self._complete(x)),
                              trailing=trailing,
                              actions=[IconButton("trash", "Delete", lambda _=False, x=r: self._delete(x))])
                else:
                    row = Row(r["title"], " · ".join(meta) or src, leading=ui.icon_label("todo", C["mute"], 18), trailing=trailing)
                if name == "Overdue":
                    row.meta.setStyleSheet(f"color: {C['bad']};")
                sec.add(row)
            self.list.addWidget(sec)


        if self._events:
            sec = Section("From your calendar · next 48 hours", len(self._events))
            for e in self._events:
                sec.add(Row(e["title"], f"{fmt_ts(e['start'])} · {e.get('calendar', 'Calendar')}",
                            leading=ui.icon_label("calendar", C["mute"], 18)))
            self.list.addWidget(sec)


        if not any_rows and not self._events:
            self.list.addWidget(EmptyState("todo", "You're all caught up",
                                           "Add a task above. Add a time like “tomorrow 5pm” and Delilah files it under the right day."))

    def _on_remote(self, res):
        if isinstance(res, Exception):
            return
        self._remote, self._events = res
        self.refresh(True)
