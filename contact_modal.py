"""Identify Contact modal shown when Delilah sees an unknown sender on a social/messaging app.

Lets the user either:
  1. Create a new contact in the Contact KB (with relationship, tone, phone/email, notes), OR
  2. Link/import the display name as an alias to an existing contact (e.g. when someone changes
     their WhatsApp/Telegram display name), OR
  3. Ignore the sender (e.g. group chat or bot) so Delilah doesn't ask again.
"""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QStackedWidget, QVBoxLayout, QWidget,
)

import contacts_kb
import store
import ui_kit as ui

RELATIONSHIP_PRESETS = [
    "Friend", "Close Friend", "Colleague", "Boss", "Manager", "Client",
    "Family", "Mom", "Dad", "Brother", "Sister", "Wife", "Husband",
    "Girlfriend", "Boyfriend", "Partner", "Enemy", "Acquaintance",
]

TONE_PRESETS = [
    "Casual & friendly",
    "Warm & affectionate",
    "Professional & polite",
    "Formal & concise",
    "Direct & brief",
    "Guarded / distant",
]


class IdentifyContactDialog(ui.Sheet):
    """Non-blocking card to identify a new social sender or link them to an existing contact."""

    contact_saved = pyqtSignal(str, str)  # (canonical_name, relationship)

    def __init__(self, sender_name: str, platform: str = "whatsapp", snippet: str = "", parent=None):
        self.sender_name = sender_name.strip()
        self.platform = (platform or "social").strip().lower()
        plat_label = self.platform.capitalize()
        super().__init__(parent, self.sender_name or "Someone new",
                         f"Someone new on {plat_label}. Tell Delilah who they are so she knows how to treat them.",
                         ico="people", width=480, confirm="Save contact", cancel="Later", extra="Ignore sender",
                         modal=False, standalone=True)
        self.setWindowTitle(f"Delilah — Identify {self.sender_name}")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.extra_btn.setToolTip("Don't ask about this sender or group again")

        if snippet:
            snip_lbl = ui.text(f"“{' '.join(snippet.split())[:130]}”", "sheetquote", wrap=True)
            self.form.addWidget(snip_lbl)

        # new contact, or another name for someone Delilah already knows
        self.tabs = ui.Segmented([("new", "New contact"), ("link", "Someone I already have")], "new")
        for b in self.tabs.buttons.values():
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tabs.changed.connect(lambda k: self._set_tab(0 if k == "new" else 1))
        th = QHBoxLayout()
        th.addWidget(self.tabs)
        th.addStretch()
        self.form.addLayout(th)

        self.stack = QStackedWidget()
        self.form.addWidget(self.stack)

        # --- Page 0: new contact ---
        p_new = QWidget()
        v_new = QVBoxLayout(p_new)
        v_new.setContentsMargins(0, 0, 0, 0)
        v_new.setSpacing(14)

        self.in_name = QLineEdit(self.sender_name)
        self.in_name.setPlaceholderText("Full name (e.g. Ada Obi)")
        v_new.addLayout(self._col("Full name", self.in_name))

        self.in_rel = QComboBox()
        self.in_rel.setEditable(True)
        self.in_rel.addItems(RELATIONSHIP_PRESETS)
        self.in_rel.setCurrentText("")
        self.in_rel.lineEdit().setPlaceholderText("e.g. Boss, Friend, Client, Wife, Dad…")
        v_new.addLayout(self._col("Relationship", self.in_rel))

        demo_row = QHBoxLayout()
        demo_row.setSpacing(10)
        self.in_gender = QComboBox()
        self.in_gender.setEditable(True)
        self.in_gender.addItems(["", "Female", "Male", "Non-binary"])
        demo_row.addLayout(self._col("Gender", self.in_gender), 1)
        self.in_age = QLineEdit()
        self.in_age.setPlaceholderText("e.g. 26")
        demo_row.addLayout(self._col("Age", self.in_age), 1)
        self.in_location = QLineEdit()
        self.in_location.setPlaceholderText("e.g. Lagos")
        demo_row.addLayout(self._col("Location", self.in_location), 1)
        v_new.addLayout(demo_row)

        self.in_tone = QComboBox()
        self.in_tone.setEditable(True)
        self.in_tone.addItems(TONE_PRESETS)
        self.in_tone.setCurrentIndex(0)
        v_new.addLayout(self._col("How Delilah should write to them", self.in_tone))

        self.in_contact = QLineEdit()
        self.in_contact.setPlaceholderText("Phone, email or @handle")
        v_new.addLayout(self._col("Phone / email / handle", self.in_contact, optional=True))

        self.in_notes = QLineEdit()
        self.in_notes.setPlaceholderText("e.g. sends monthly invoices, hates late calls")
        v_new.addLayout(self._col("Notes", self.in_notes, optional=True))
        self.stack.addWidget(p_new)

        # --- Page 1: link to an existing contact ---
        p_link = QWidget()
        v_link = QVBoxLayout(p_link)
        v_link.setContentsMargins(0, 0, 0, 0)
        v_link.setSpacing(10)
        v_link.addWidget(ui.text(
            f"If {self.sender_name} is someone you already have who changed their display name or uses a "
            f"different handle on {plat_label}, pick them here.", "small", wrap=True))
        self.in_search = ui.SearchField("Search your contacts…")
        self.in_search.textChanged.connect(self._filter_contacts)
        v_link.addWidget(self.in_search)
        self.list_existing = QListWidget()
        self.list_existing.setMinimumHeight(220)
        self.list_existing.itemDoubleClicked.connect(lambda _: self._on_submit())
        v_link.addWidget(self.list_existing, 1)
        self._all_contacts = store.list_contacts(300)
        self._filter_contacts("")
        self.stack.addWidget(p_link)

        self._first = self.in_rel if self.sender_name else self.in_name
        self._set_tab(0)

    @staticmethod
    def _col(label: str, w, optional: bool = False) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(6)
        h = QHBoxLayout()
        h.setSpacing(6)
        h.addWidget(ui.text(label, "micro"))
        if optional:
            h.addWidget(ui.text("optional", "sheethint"))
        h.addStretch()
        col.addLayout(h)
        col.addWidget(w)
        return col

    def _set_tab(self, idx: int):
        self.stack.setCurrentIndex(idx)
        self.ok.setText("Save contact" if idx == 0 else "Link them")
        (self.in_rel if idx == 0 else self.in_search).setFocus()

    def _submit(self):          # the Save button, and Enter
        self._on_submit()

    def _extra(self):           # "Ignore sender"
        self._on_ignore()

    def _filter_contacts(self, q: str):
        self.list_existing.clear()
        ql = (q or "").strip().lower()
        for c in self._all_contacts:
            name = c.get("name") or ""
            rel = c.get("relationship") or ""
            if ql and ql not in name.lower() and ql not in rel.lower():
                continue
            label = f"{name}  ·  {rel}" if rel else name
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, name)
            self.list_existing.addItem(it)
        if self.list_existing.count() > 0:
            self.list_existing.setCurrentRow(0)

    def _on_ignore(self):
        contacts_kb.ignore_sender(self.sender_name)
        self.reject()

    def _on_submit(self):
        if self.stack.currentIndex() == 0:
            full_name = (self.in_name.text() or self.sender_name).strip()
            rel = (self.in_rel.currentText() or "").strip()
            gender = (self.in_gender.currentText() or "").strip()
            age_val = (self.in_age.text() or "").strip()
            loc_val = (self.in_location.text() or "").strip()
            tone = (self.in_tone.currentText() or "").strip()
            contact_val = (self.in_contact.text() or "").strip()
            notes = (self.in_notes.text() or "").strip()
            prof = {
                "full_name": full_name,
                "relationship": rel,
                "gender": gender,
                "age_group": age_val,
                "city": loc_val,
                "communication_style": tone,
                "aliases": [self.sender_name] if self.sender_name.lower() != full_name.lower() else [],
                "social_handles": {self.platform: self.sender_name},
                "notes": notes,
            }
            if self.sender_name.lower() != full_name.lower():
                prof["nickname"] = self.sender_name
            if contact_val:
                if "@" in contact_val and "." in contact_val:
                    prof["email"] = contact_val
                elif any(ch.isdigit() for ch in contact_val):
                    prof["phone"] = contact_val
                else:
                    prof["alt_phone"] = contact_val
            saved = store.save_contact_profile(full_name, prof, relationship=rel, notes=notes)
            contacts_kb.index_contact(saved)
            self.contact_saved.emit(full_name, rel)
            self.accept()
        else:
            cur = self.list_existing.currentItem()
            if not cur:
                return
            existing_name = cur.data(Qt.ItemDataRole.UserRole)
            saved = contacts_kb.link_alias(existing_name, self.sender_name, platform=self.platform)
            if saved:
                self.contact_saved.emit(saved["name"], saved.get("relationship") or "")
            self.accept()

