"""Delilah Hub: NewsPage — the three daily editions, your topics, country and times."""
import datetime as dt
import subprocess
import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

import ui_kit as ui
from ui_kit import C, EmptyState, IconButton, Segmented, text

from hub_pages import kit
from hub_pages.common import Page, run_bg, send_to_delilah


class NewsPage(Page):
    title = "News"
    subtitle = ("Three editions a day, your country first, then the world. Free news feeds, no account needed.")

    def __init__(self):
        super().__init__()
        import news
        self.news = news
        self.actions.addWidget(ui.button("Read to me", "primary", self._read, ico="speak"))
        self.actions.addWidget(IconButton("refresh", "Get the latest headlines now", self._refresh_now))

        self.k_edition = kit.StatTile("This edition", "news", "accent")
        self.k_stories = kit.StatTile("Stories", "note", "info")
        self.k_topics = kit.StatTile("Your topics", "spark", "good")
        self.k_next = kit.StatTile("Next edition", "clock", "warn")
        self.body.addWidget(kit.tile_row(self.k_edition, self.k_stories, self.k_topics, self.k_next, min_col=170))

        # which edition you're looking at, and how the news is set up (Customize opens the settings)
        self.edition = Segmented([(k, news.EDITION_LABELS[k].replace(" news", "")) for k in news.EDITIONS],
                                 news.current_kind())
        self.edition.changed.connect(lambda _: self.refresh(True))
        self.custom_btn = ui.button("Customize", "ghost", self._toggle_custom, ico="settings")
        box, pv, self.status = kit.panel("Today's news", self.edition, self.custom_btn)
        self.summary = text("", "small", wrap=True)
        pv.addWidget(self.summary)
        self.custom = QWidget()
        cv = QVBoxLayout(self.custom)
        cv.setContentsMargins(0, 6, 0, 0)
        cv.setSpacing(10)
        cv.addWidget(ui.divider())
        cv.addWidget(text("Topics", "micro"))
        cv.addWidget(text("Tap to include or leave out. Your country's stories always come first.", "small"))
        self.topic_row = ui.FlowGrid(min_col=132, spacing=6)
        self.topic_btns = {}
        for t in news.TOPICS:
            if t == "top":
                continue
            b = QPushButton(news.TOPIC_LABELS[t].replace("&", "&&"))
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda on, k=t: self._toggle_topic(k, on))
            self.topic_btns[t] = b
            self.topic_row.add(b)
        cv.addWidget(self.topic_row)
        cv.addWidget(ui.divider())
        cv.addWidget(text("Schedule", "micro"))
        r1, r2 = QHBoxLayout(), QHBoxLayout()
        r1.setSpacing(10)
        r2.setSpacing(10)
        self.enabled = ui.ToggleSwitch(True)
        self.enabled.toggled.connect(lambda on: self._save(enabled=on))
        r1.addWidget(self.enabled)
        r1.addWidget(text("Read the news to me", "body"))
        r1.addStretch()
        self.times = {}
        for k in news.EDITIONS:
            te = ui.TimePicker()
            te.timeChanged.connect(lambda _t, kk=k: self._save_time(kk))
            self.times[k] = te
            r1.addWidget(text(k.title(), "small"))
            r1.addWidget(te)
        self.first_use = ui.ToggleSwitch(True)
        self.first_use.toggled.connect(lambda on: self._save(first_use=on))
        r2.addWidget(self.first_use)
        lbl = text("Start the morning news when I first use the laptop", "small", wrap=True)
        lbl.setMinimumWidth(120)
        r2.addWidget(lbl, 1)
        self.country = QComboBox()
        for code, c in news.COUNTRIES.items():
            self.country.addItem(c["name"].replace("the ", "").title() if c["name"].startswith("the ") else c["name"],
                                 code)
        self.country.currentIndexChanged.connect(
            lambda i: self._save(country=self.country.itemData(i), refetch=True))
        r2.addWidget(text("Home country", "small"))
        r2.addWidget(self.country)
        cv.addLayout(r1)
        cv.addLayout(r2)
        self.custom.setVisible(False)
        pv.addWidget(self.custom)
        self.body.addWidget(box)

        self.list = QVBoxLayout()
        self.list.setSpacing(14)
        self.body.addLayout(self.list)
        self.body.addStretch()
        self._sig = None
        self._loading = False
        self._preview: dict = {}
        self._load_settings()

    # ---- settings ------------------------------------------------------------------------
    def _load_settings(self):
        s = self.news.settings()
        for t, b in self.topic_btns.items():
            b.setChecked(t in s["topics"])
            self._style_topic(t)
        for k, te in self.times.items():
            te.set_time(s["times"][k])
        self.enabled.setChecked(s["enabled"])
        self.first_use.setChecked(s["first_use"])
        i = self.country.findData(s["country"])
        self.country.blockSignals(True)
        self.country.setCurrentIndex(max(0, i))
        self.country.blockSignals(False)
        self._update_summary()

    def _toggle_custom(self):
        show = not self.custom.isVisible()
        self.custom.setVisible(show)
        self.custom_btn.setText("Done" if show else "Customize")

    def _update_summary(self):
        s = self.news.settings()
        names = [self.news.TOPIC_LABELS[t] for t in s["topics"]] or ["Top stories only"]
        country = self.news.COUNTRIES[s["country"]]["name"].replace("the ", "")
        when = ("Read to you at " + ", ".join(s["times"][k] for k in self.news.EDITIONS)) if s["enabled"] else "Not read out loud"
        self.summary.setText(f"{country[:1].upper() + country[1:]} first, then the world  ·  {', '.join(names)}  ·  {when}")
        self._sig = None

    def _style_topic(self, t: str):
        b, col = self.topic_btns[t], self.news.TOPIC_COLORS[t]
        on = b.isChecked()
        b.setStyleSheet(
            f"QPushButton {{ border-radius: 16px; padding: 0 12px; font-size: 12.5px; min-height: 30px; "
            f"border: 1px solid {ui.rgba(col, 0.75) if on else C['line']}; "
            f"background: {ui.rgba(col, 0.18) if on else 'transparent'}; "
            f"color: {C['text'] if on else C['mute']}; font-weight: {600 if on else 400}; }}")

    def _toggle_topic(self, t: str, on: bool):
        topics = [k for k, b in self.topic_btns.items() if b.isChecked()]
        self._style_topic(t)
        self.news.save_settings(topics=topics)
        self._update_summary()
        self._preview.clear()
        self.toast(f"{'Added' if on else 'Removed'} {self.news.TOPIC_LABELS[t].lower()}. "
                   "The next edition uses your new topics.")
        self._refresh_now()

    def _save_time(self, kind: str):
        t = self.times[kind].time_str()
        self.news.save_settings(**{kind: t})
        self._update_summary()
        self.toast(f"{self.news.EDITION_LABELS[kind]} at {t}.")
        self.refresh(True)

    def _save(self, refetch: bool = False, **kw):
        self.news.save_settings(**kw)
        self._update_summary()
        if refetch:
            self._preview.clear()
            self._refresh_now()
        else:
            self.refresh(True)

    # ---- actions ---------------------------------------------------------------------------
    def _read(self):
        k = self.edition.current
        if send_to_delilah(f"read me the {k} news"):
            self.toast("Delilah is reading the news.")
        else:
            self.toast("Delilah isn't running. Start her, then try again.")

    def _refresh_now(self):
        if self._loading:
            return
        self._loading = True
        self.status.setText("Getting the latest headlines…")
        self.status.setStyleSheet("")
        kind = self.edition.current

        def work():
            self.news.refresh(force=True)
            return self.news.build(kind, save=False)

        def done(res):
            self._loading = False
            if isinstance(res, Exception):
                self.status.setText(f"Couldn't get the news: {res}")
                self.status.setStyleSheet(f"color: {C['bad']};")
                return
            self._preview[kind] = res
            self.refresh(True)

        run_bg(work, done)

    def _speak(self, s: dict):
        try:
            import voice
            voice.speak_async(self.news._speakable(s["title"]) + " " + self.news._first_sentence(s["descr"], s["title"]))
        except Exception:
            pass

    def _open(self, s: dict):
        if s and s.get("url"):
            subprocess.Popen(["xdg-open", s["url"]], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---- list --------------------------------------------------------------------------------
    def refresh(self, force: bool = False):
        news = self.news
        kind = self.edition.current
        ed = news.edition(kind)
        preview = False
        if not ed:
            ed = self._preview.get(kind)
            preview = True
            if ed is None and not self._loading:
                self._refresh_now()
        sig = (kind, ed.get("created") if ed else None, ed.get("delivered") if ed else None)
        if sig == self._sig and not force:
            return
        self._sig = sig
        s = news.settings()
        at = s["times"][kind]
        if not self._loading:
            self.status.setStyleSheet("")
            if ed is None:
                self.status.setText("")
            elif preview:
                self.status.setText("Preview of the latest headlines")
            else:
                self.status.setText(f"Put together at {dt.datetime.fromtimestamp(ed['created']).strftime('%H:%M')}")
        self._tiles(kind, ed, preview, s)
        ui.clear_layout(self.list)
        if ed is None:
            self.list.addWidget(EmptyState("news", "Getting the headlines…",
                                           "Delilah reads free news feeds from your country and around the world."))
            return

        if kind == "evening" and ed.get("recap"):
            box, v, _ = kit.panel("Your day in summary")
            v.addWidget(text(ed["recap"], "body", wrap=True))
            self.list.addWidget(box)

        # your country beside the world when there's room, stacked when there isn't
        pair = ui.AdaptiveBox(breakpoint=1040, spacing=14)
        pair.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        n_cols = 0
        for region, label in (("local", ed["country"].replace("the ", "").strip()), ("global", "World")):
            rows = ed.get(region) or []
            if rows:
                pair.box.addWidget(self._stories(label[:1].upper() + label[1:], rows, grow=True), 1)
                n_cols += 1
        if n_cols:
            self.list.addWidget(pair)

        # more from your topics, beyond what made the bulletin
        shown = {st["key"] for st in ed.get("local", []) + ed.get("global", [])}
        more = [st for st in news.stories(time.time() - 18 * 3600, None, s["topics"])
                if st["key"] not in shown and st["topic"] in s["topics"]][:12]
        if more:
            self.list.addWidget(self._stories("More from your topics", more))

    def _tiles(self, kind: str, ed, preview: bool, s: dict):
        news = self.news
        at = s["times"][kind]
        name = news.EDITION_LABELS[kind]
        if ed is None:
            self.k_edition.set(name, "Getting the headlines…")
        elif preview:
            self.k_edition.set(name, f"Reads at {at}" + (" or when you first use the laptop"
                                                         if kind == "morning" and s["first_use"] else "")
                               if s["enabled"] else "Not read out loud")
        elif ed.get("delivered"):
            self.k_edition.set(name, f"Read to you at {dt.datetime.fromtimestamp(ed['delivered']).strftime('%H:%M')}",
                               sub_color="good")
        else:
            self.k_edition.set(name, "Ready, not read yet")
        n_loc, n_glob = len((ed or {}).get("local") or []), len((ed or {}).get("global") or [])
        self.k_stories.set(str(n_loc + n_glob), f"{n_loc} from home · {n_glob} from the world" if ed else "—")
        names = [news.TOPIC_LABELS[t] for t in s["topics"]]
        self.k_topics.set(f"{len(names)} of {len(self.topic_btns)}", ", ".join(names) or "Top stories only",
                          tip=", ".join(names))
        now = dt.datetime.now().strftime("%H:%M")
        if not s["enabled"]:
            self.k_next.set("Off", "Delilah isn't reading the news out")
        else:
            nxt = next((k for k in news.EDITIONS if s["times"][k] > now), None)
            self.k_next.set(s["times"][nxt or news.EDITIONS[0]],
                            news.EDITION_LABELS[nxt] if nxt else f"Tomorrow · {news.EDITION_LABELS[news.EDITIONS[0]]}")

    def _stories(self, title: str, rows: list, grow: bool = False) -> QWidget:
        box, v, note = kit.panel(title, grow=grow)
        note.setText(str(len(rows)))
        lst = kit.ItemList(col_w=48)
        lst.set_rows([self._row(st) for st in rows])
        lst.clicked.connect(self._open)
        lst.action.connect(lambda key, st: (self._speak if key == "speak" else self._open)(st))
        v.addWidget(lst)
        if grow:
            v.addStretch()
        return box

    def _row(self, st: dict) -> dict:
        news = self.news
        col = news.TOPIC_COLORS.get(st["topic"], "#94a3b8")
        others = len(st["sources"]) - 1
        cover = f"{st['source']}" + (f" + {others} more" if others > 0 else "")
        descr = news._first_sentence(st.get("descr") or "", st["title"], 30)
        return {"title": st["title"], "sub": f"{cover}  ·  {descr}" if descr else cover,
                "icon": "news", "color": col, "pill": (news.TOPIC_LABELS[st["topic"]], col),
                "right": news.overlay_card(st)["when"], "data": st,
                "actions": [("speak", "Read it aloud", "speak"), ("open", "Open the story", "open")],
                "tip": st["title"] + "\nReported by: " + ", ".join(st["sources"]) + "\nClick to open the story"}
