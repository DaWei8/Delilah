"""Delilah Hub: ContactKBDialog, ContactsPage."""
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QFileDialog, QGridLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit,
)

import store
import ui_kit as ui
from ui_kit import C, EmptyState

from hub_pages import kit
from hub_pages.common import Page


# ---------------------------------------------------------------------- Contacts
class ContactKBDialog(ui.Sheet):
    """32+ parameter Contact Knowledge Base editor with dynamic custom fields."""

    def __init__(self, parent, contact: dict | None = None):
        import contacts_kb
        self._contacts_kb = contacts_kb
        self._contact = contact
        prof = contacts_kb.load_profile(contact) if contact else {"extra": {}}
        super().__init__(parent, prof.get("full_name") or (contact or {}).get("name") or "New contact",
                         "What Delilah knows about them. Fill in what's useful; it stays on this computer and is "
                         "indexed so she can use it.", ico="people", width=620, scroll=470,
                         confirm="Save" if contact else "Add contact")
        self._inputs: dict[str, QLineEdit] = {}
        for group, fields in contacts_kb.CONTACT_SCHEMA:
            self.add_group(group)
            grid = self._grid()
            for idx, (key, label, placeholder) in enumerate(fields):
                inp = QLineEdit(str(prof.get(key) or ""))
                inp.setPlaceholderText(placeholder)
                self._inputs[key] = inp
                if self._first is None:
                    self._first = inp
                grid.addWidget(self._lbl(label), idx, 0)
                grid.addWidget(inp, idx, 1)
            self.form.addLayout(grid)

        self.add_group("Notes")
        self._notes = QPlainTextEdit(str(prof.get("notes") or ""))
        self._notes.setFixedHeight(84)
        self._notes.setTabChangesFocus(True)
        self._notes.setPlaceholderText("Freeform context, memories, how you interact, etc.")
        self.form.addWidget(self._notes)

        add_field_btn = ui.button("Add field", "ghost", self._add_custom_field_prompt, ico="plus")
        add_field_btn.setAutoDefault(False)
        self.add_group("Custom fields", right=add_field_btn)
        self._extra_layout = self._grid()
        self._extra_inputs: dict[str, QLineEdit] = {}
        for k, v in (prof.get("extra") or {}).items():
            self._append_extra_row(k, str(v))
        self.form.addLayout(self._extra_layout)
        self.form.addStretch()

    @staticmethod
    def _grid() -> QGridLayout:
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        g.setColumnMinimumWidth(0, 150)
        g.setColumnStretch(1, 1)
        return g

    @staticmethod
    def _lbl(t: str) -> QLabel:
        lb = ui.text(t, "faint", wrap=True)
        lb.setMaximumWidth(150)
        return lb

    def _append_extra_row(self, key: str, value: str = ""):
        if key in self._extra_inputs:
            return
        r = len(self._extra_inputs)
        inp = QLineEdit(value)
        self._extra_inputs[key] = inp
        self._extra_layout.addWidget(self._lbl(key), r, 0)
        self._extra_layout.addWidget(inp, r, 1)
        inp.setFocus()

    def _add_custom_field_prompt(self):
        vals = ui.FormDialog.ask(self, "Add custom field", [
            ("key", "Field name", "e.g. Favorite food, Alma mater, Discord", False, ""),
            ("val", "Value", "", False, ""),
        ])
        if vals and vals["key"].strip():
            self._append_extra_row(vals["key"].strip(), vals["val"].strip())

    def result_profile(self) -> tuple[str, dict]:
        prof = {k: inp.text().strip() for k, inp in self._inputs.items() if inp.text().strip()}
        notes = self._notes.toPlainText().strip()
        if notes:
            prof["notes"] = notes
        extra = {k: inp.text().strip() for k, inp in self._extra_inputs.items() if inp.text().strip()}
        prof["extra"] = extra
        name = prof.get("full_name") or (self._contact.get("name") if self._contact else "")
        return name.strip(), prof


class ContactsPage(Page):
    title = "Contacts"
    subtitle = ("The people in your life and what Delilah knows about each: who they are to you, how to talk to "
                "them, their details. Kept on this computer.")

    def __init__(self):
        super().__init__()
        imp = ui.button("Import", "", ico="export")
        m = QMenu(imp)
        m.addAction(ui.icon("people", C["text"], 16), "From this computer's address book", self._import_system)
        m.addAction(ui.icon("file", C["text"], 16), "From a VCF or CSV file…", self._import_file)
        imp.setMenu(m)
        self.actions.addWidget(imp)
        self.actions.addWidget(ui.button("Add contact", "primary", self._add_dialog, ico="plus"))
        self.t_people = kit.StatTile("People", "people", "accent")
        self.t_bdays = kit.StatTile("Birthdays known", "calendar", "warn")
        self.t_rich = kit.StatTile("Detailed profiles", "memory", "good")
        self.body.addWidget(kit.tile_row(self.t_people, self.t_bdays, self.t_rich))
        self.search = ui.SearchField("Filter people")
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(lambda _: self.refresh(True))
        box, v, self.note = kit.panel("People", self.search)
        self.items = kit.ItemList(col_w=150)
        self.items.clicked.connect(self._edit)
        self.items.action.connect(lambda key, c: (self._edit if key == "edit" else self._delete)(c))
        v.addWidget(self.items)
        self.empty = EmptyState("people", "No contacts saved yet",
                                "Import them, click “Add contact”, or say “Delilah, save Sarah as my coworker”.")
        v.addWidget(self.empty)
        self.body.addWidget(box)
        self.body.addStretch()
        self._sig = None

    def _import_system(self):
        import contacts_kb
        n, srcs = contacts_kb.import_system_contacts()
        if n == 0:
            import paths
            self.toast(f"No system addressbook contacts found on {paths.os_label()}. Use Import VCF / CSV.")
        else:
            self.toast(f"Imported & indexed {n} contact(s) from {', '.join(srcs)}.")
        self.refresh(True)

    def _import_file(self):
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Import Contacts", str(Path.home()), "Contacts (*.vcf *.csv);;All Files (*)"
        )
        if not path_str:
            return
        import contacts_kb
        p = Path(path_str)
        n = contacts_kb.import_csv_file(p) if p.suffix.lower() == ".csv" else contacts_kb.import_vcf_file(p)
        self.toast(f"Imported & indexed {n} contact(s) from {p.name}.")
        self.refresh(True)

    def _add_dialog(self):
        dlg = ContactKBDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            name, prof = dlg.result_profile()
            if name:
                import contacts_kb
                saved = store.save_contact_profile(name, prof)
                contacts_kb.index_contact(saved)
                self.toast(f"Saved & indexed {name}.")
                self.refresh(True)

    def _edit(self, c):
        dlg = ContactKBDialog(self, c)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            name, prof = dlg.result_profile()
            if name:
                import contacts_kb
                saved = store.save_contact_profile(name, prof)
                contacts_kb.index_contact(saved)
                self.toast(f"Updated & re-indexed {name}.")
                self.refresh(True)

    def _delete(self, c):
        import contacts_kb
        if not ui.Confirm.ask(self, f"Remove {c['name']}?", "Everything Delilah knows about them is deleted.", "Remove"):
            return
        store.delete_contact(c["id"])
        contacts_kb.remove_contact_kb(c["name"])
        self.toast(f"Removed {c['name']}.")
        self.refresh(True)

    def refresh(self, force=False):
        import contacts_kb
        q = self.search.text().strip().lower()
        all_contacts = store.list_contacts(200)
        rows = all_contacts
        if q:
            rows = [
                r for r in rows
                if q in (r.get("name") or "").lower()
                or q in (r.get("relationship") or "").lower()
                or q in (r.get("profile_json") or "").lower()
                or q in (r.get("notes") or "").lower()
            ]
        sig = (q, tuple((r["id"], r["name"], r["relationship"], r["birthday"], r.get("profile_json", ""))
                        for r in all_contacts))
        if sig == self._sig and not force:
            return
        self._sig = sig
        profs = {c["id"]: contacts_kb.load_profile(c) for c in all_contacts}
        filled = {cid: sum(1 for k in contacts_kb.ALL_FIELD_KEYS if str(p.get(k) or "").strip()) + len(p.get("extra") or {})
                  for cid, p in profs.items()}
        bdays = sum(1 for p in profs.values() if str(p.get("birthday") or "").strip())
        rich = sum(1 for n in filled.values() if n >= 5)
        kinds = {str(p.get("relationship") or "").strip().lower() for p in profs.values()} - {""}
        self.t_people.set(str(len(all_contacts)), f"{len(kinds)} kinds of relationship" if kinds else "nobody saved yet")
        self.t_bdays.set(str(bdays), f"{len(all_contacts) - bdays} still to add" if all_contacts else "",
                         tip="Add a birthday to a contact and Delilah can remind you.")
        self.t_rich.set(str(rich), "with five or more details filled in")
        self.note.setText(f"{len(rows)} of {len(all_contacts)}" if q else str(len(all_contacts)) if all_contacts else "")
        self.empty.setVisible(not rows)
        if not rows and q:
            self.note.setText("no matches")
        out = []
        for c in rows:
            prof = profs[c["id"]]
            words = [w for w in "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in c["name"]).split() if w]
            sub = "  ·  ".join(p for p in (
                prof.get("job_title") or prof.get("company"), prof.get("city"),
                f"Birthday {prof['birthday']}" if prof.get("birthday") else "",
                f"{filled[c['id']]} detail{'' if filled[c['id']] == 1 else 's'}") if p)
            out.append({"title": c["name"], "sub": sub,
                        "initials": ("".join(w[0] for w in words[:2]) or "?").upper(),
                        "pill": (str(prof["relationship"]), "accent") if prof.get("relationship") else None,
                        "tip": "Click to see and edit everything Delilah knows about them.",
                        "actions": [("edit", "Edit", "edit"), ("trash", "Remove", "delete")], "data": c})
        self.items.set_rows(out)
