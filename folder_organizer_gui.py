"""
folder_organizer_gui.py
------------------------
The folder organizer's window (PySide6). All file work is in organizer_core.py.

Run:
    python folder_organizer_gui.py                     choose a folder in the window
    python folder_organizer_gui.py saved_list.json     open a saved list of moves

Nothing moves until you press the "Move" button, and "Undo last move" puts it back.
"""

import sys
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

import organizer_core as core

STYLE = """
* { font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 14px; color: #142B3A; }
QMainWindow, #page, #tabs, #tabsBody { background: #D5DFE3; }
#title { font-family: Bahnschrift; font-size: 28px; }
#folderTitle { font-family: Bahnschrift; font-size: 20px; }
#quiet { color: #38515F; }
#onFolder { color: #4A3B08; font-size: 13px; }
QPushButton { background: transparent; border: 1px solid #142B3A; border-radius: 6px; padding: 9px 14px; }
QPushButton:hover { background: #C3D0D6; }
QPushButton:focus { border: 2px solid #1F5FA8; padding: 8px 13px; }
QPushButton:disabled { color: #5B707C; border-color: #93A5AE; }
#move { background: #142B3A; color: white; padding: 10px 20px; }
#move:hover { background: #21455C; }
#move:focus { border: 2px solid #6FB1F2; padding: 9px 19px; }
#move:disabled { background: #93A5AE; color: #EDF2F4; border-color: #93A5AE; }
#tab { background: #BFCDD3; border: none; padding: 10px 12px; text-align: left; margin-right: 12px;
       border-top-left-radius: 8px; border-bottom-left-radius: 8px; }
#tab:hover { background: #CBD7DC; }
#tab:checked { background: #F2CF63; margin-right: 0; }
#tab:focus { border: 2px solid #1F5FA8; padding: 8px 10px; }
#folder { background: #F2CF63; border-radius: 8px; border-top-left-radius: 0; }
QListWidget { background: #F2CF63; border: none; outline: none; }
QListWidget::item { padding: 6px 2px; border-bottom: 1px solid #D9B548; }
QListWidget::indicator, QCheckBox::indicator { width: 16px; height: 16px; }
QListWidget::item:selected { background: #E3BC47; color: #142B3A; }
QScrollArea { border: none; }
QMessageBox { background: white; }
"""

STAYING, EMPTY, MOVED, FAILED = "Staying put", "Empty folders", "Moved", "Couldn't move"


def count(n, word="file"):
    return f"{n} {word}" + ("" if n == 1 else "s")


def count_moves(folder_flags):
    """'2 folders and 5 files', from one True (folder) or False (file) per item."""
    flags = list(folder_flags)
    folders, files = sum(flags), len(flags) - sum(flags)
    words = [count(folders, "folder")] if folders else []
    if files or not folders:
        words.append(count(files))
    return " and ".join(words)


def label(text="", name="", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setTextFormat(Qt.PlainText)      # file names are never treated as formatting
    return w


def breakable(path):
    """Lets a long path wrap at its folder names."""
    return str(path).replace("\\", "\\\u200b")


def prepare(app):
    """Same look whatever the Windows theme, with clearly drawn tick boxes."""
    app.setStyle("Fusion")
    palette = QPalette(QColor("#D5DFE3"))
    palette.setColor(QPalette.Base, QColor("white"))
    palette.setColor(QPalette.Text, QColor("#142B3A"))
    palette.setColor(QPalette.WindowText, QColor("#142B3A"))
    palette.setColor(QPalette.Highlight, QColor("#1F5FA8"))
    app.setPalette(palette)


class Organizer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Folder organizer")
        self.resize(980, 720)
        self.setMinimumSize(720, 520)
        self.setStyleSheet(STYLE)

        self.root = None
        self.list_path = None      # set when showing a saved list
        self.plan = core.Plan()
        self.groups = {}           # tab name -> list of (text, tooltip, key or None)
        self.skipped = set()       # files you unticked
        self.chosen_empty = set()  # empty folders you ticked

        self.stack = QStackedWidget()
        self.stack.addWidget(self._main_page())
        self.stack.addWidget(self._settings_page())
        self.setCentralWidget(self.stack)
        self._show_start()

    # ---- layout ----------------------------------------------------------
    def _button(self, text, action, name=""):
        b = QPushButton(text)
        b.setObjectName(name)
        b.clicked.connect(lambda: action())
        return b

    def _main_page(self):
        page = QWidget(objectName="page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(14)

        top = QHBoxLayout()
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(name="title", wrap=True)
        self.subtitle = label(name="quiet", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.subtitle)
        top.addLayout(words, 1)
        self.choose_button = self._button("Choose folder", self.choose_folder)
        top.addWidget(self.choose_button)
        top.addWidget(self._button("Open saved list", self.choose_list))
        self.settings_button = self._button("Sorting rules", lambda: self.stack.setCurrentIndex(1))
        top.addWidget(self.settings_button)
        outer.addLayout(top)

        self.start = QWidget()
        start = QVBoxLayout(self.start)
        start.setContentsMargins(0, 8, 0, 0)
        start.setSpacing(16)
        self.start_note = label(wrap=True)
        start.addWidget(self.start_note)
        start.addWidget(self._button("Choose folder", self.choose_folder, "move"), 0, Qt.AlignLeft)
        start.addStretch(1)
        outer.addWidget(self.start, 1)

        self.preview = QWidget()
        middle = QHBoxLayout(self.preview)
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        self.tabs_body = QWidget(objectName="tabsBody")
        self.tabs_layout = QVBoxLayout(self.tabs_body)
        self.tabs_layout.setContentsMargins(0, 0, 0, 0)
        self.tabs_layout.setSpacing(4)
        self.tab_buttons = QButtonGroup(self)
        self.tab_scroll = QScrollArea(objectName="tabs")
        self.tab_scroll.setWidgetResizable(True)
        self.tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tab_scroll.setWidget(self.tabs_body)
        self.tab_scroll.setFixedWidth(290)
        middle.addWidget(self.tab_scroll)

        folder = QFrame(objectName="folder")
        inside = QVBoxLayout(folder)
        inside.setContentsMargins(20, 16, 12, 12)
        self.folder_title = label(name="folderTitle", wrap=True)
        self.folder_note = label(name="onFolder", wrap=True)
        self.files = QListWidget()
        self.files.setTextElideMode(Qt.ElideMiddle)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.files.itemChanged.connect(self._ticked)
        for w in (self.folder_title, self.folder_note):
            inside.addWidget(w)
        inside.addWidget(self.files, 1)
        middle.addWidget(folder, 1)
        outer.addWidget(self.preview, 1)

        bottom = QHBoxLayout()
        self.move_button = self._button("Move files", self.move_files, "move")
        self.undo_button = self._button("Undo last move", self.undo)
        self.status = label(name="quiet", wrap=True)
        self.status.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        bottom.addWidget(self.move_button)
        bottom.addWidget(self.undo_button)
        bottom.addSpacing(8)
        bottom.addWidget(self.status, 1)
        outer.addLayout(bottom)
        return page

    def _settings_page(self):
        page = QWidget(objectName="page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(12)
        outer.addWidget(label("Sorting rules", "title"))
        outer.addWidget(label("These apply when you choose a folder. A saved list ignores them.", "quiet"))
        self.rules = {}
        for key, text, on in (
            ("extension_sort", "Sort by file type", True),
            ("screenshots", "Put screenshots together", True),
            ("finance", "Put invoices and receipts together", True),
            ("group_related", "Keep files with the same name together", True),
            ("large_files", "Put very large files together", True),
            ("age_archive", "Archive old files by month", False),
            ("catch_all_other", "Put everything else in Other", True),
        ):
            self.rules[key] = QCheckBox(text)
            self.rules[key].setChecked(on)
            outer.addWidget(self.rules[key])
        form = QFormLayout()
        self.large_mb, self.age_days = QDoubleSpinBox(), QDoubleSpinBox()
        for box, value, suffix in ((self.large_mb, 1024, " MB"), (self.age_days, 90, " days")):
            box.setDecimals(0)
            box.setRange(1, 1_000_000)
            box.setValue(value)
            box.setSuffix(suffix)
            box.setFixedWidth(140)
        form.addRow("Very large means at least", self.large_mb)
        form.addRow("Old means not changed for", self.age_days)
        outer.addLayout(form)
        outer.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self._button("Use these rules", self._rules_done, "move"))
        row.addStretch(1)
        outer.addLayout(row)
        return page

    def _rules_done(self):
        self.stack.setCurrentIndex(0)
        if self.root and not self.list_path:
            self.open_folder(self.root)      # a changed rule always means a new preview

    def current_rules(self):
        return {**{k: box.isChecked() for k, box in self.rules.items()},
                "large_file_mb": self.large_mb.value(), "age_days": self.age_days.value()}

    # ---- opening ---------------------------------------------------------
    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose a folder to tidy", str(self.root or ""))
        if path:
            self.open_folder(Path(path))

    def choose_list(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open a saved list", "", "Saved lists (*.json)")
        if path:
            self.open_list(Path(path))

    def open_folder(self, folder):
        self.root, self.list_path, self.plan = Path(folder).resolve(), None, core.Plan()
        try:
            self.plan = core.build_plan(self.root, self.current_rules())
        except (core.UnsafeFolder, OSError) as error:
            self._show_message("This folder can't be sorted", str(error), "Choose a different folder.")
            return
        self._show_preview(str(self.root))

    def open_list(self, path):
        self.root, self.list_path, self.plan = None, Path(path), core.Plan()
        try:
            self.root, self.plan = core.load_plan(self.list_path)
        except (OSError, ValueError, KeyError, TypeError):
            self._show_message("This list can't be opened", str(path), "Choose a list saved for this app.")
            return
        self._show_preview(f"{self.list_path.name}, for files in {self.root}")

    # ---- showing ---------------------------------------------------------
    def _show_start(self):
        self._show_message("Choose a folder to tidy", "You'll see where each file would go before anything moves.",
                           "Only loose files move. Folders, projects and hidden files stay where they are.")

    def _show_message(self, title, subtitle, note):
        self.title.setText(title)
        self.subtitle.setText(breakable(subtitle))
        self.groups = {}
        self._fill_tabs()
        self.start_note.setText(note)
        self.status.setText("")
        self._refresh_buttons()

    def _show_preview(self, where):
        self.skipped, self.chosen_empty = set(), set()
        parents = {m["source"].parent for m in self.plan.moves}
        groups = {}
        for m in sorted(self.plan.moves, key=lambda m: m["rule"].lower()):
            text = m["source"].name
            if m["renamed"]:
                text += f"   (will be named {m['dest'].name})"
            notes = ["folder"] if m.get("folder") else []
            if len(parents) > 1 and m["source"].parent != self.root:
                notes.append(f"from {m['source'].parent.relative_to(self.root)}")
            if notes:
                text += f"   ({', '.join(notes)})"
            groups.setdefault(m["rule"], []).append((text, f"{m['source']}\nto {m['dest']}", m["source"]))
        if self.plan.staying:
            groups[STAYING] = [(f"{p.name}: {why}", str(p), None) for p, why in self.plan.staying]
        if self.plan.empty_folders:
            groups[EMPTY] = [(str(p.relative_to(self.root)), str(p), p) for p in self.plan.empty_folders]
        self.groups = groups
        self.subtitle.setText(breakable(where))
        self._fill_tabs()
        self.status.setText("Preview only. Nothing has moved.")
        self._refresh_buttons()

    def _fill_tabs(self):
        for b in self.tab_buttons.buttons():
            self.tab_buttons.removeButton(b)
        while self.tabs_layout.count():
            item = self.tabs_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        short = Counter(Path(g).name for g in self.groups)
        for name in self.groups:
            b = QPushButton(objectName="tab")
            b.setCheckable(True)
            b.setProperty("group", name)
            b.setProperty("short", Path(name).name if short[Path(name).name] == 1 else name)
            b.setToolTip(name)
            b.setMinimumSize(QSize(0, 42))
            row = QHBoxLayout(b)
            row.setContentsMargins(12, 0, 24, 0)
            text = label(b.fontMetrics().elidedText(b.property("short"), Qt.ElideMiddle, 190))
            b.number = label()
            for part in (text, b.number):
                part.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.addWidget(text, 1)
            row.addWidget(b.number)
            b.clicked.connect(lambda _=False, n=name: self._open_tab(n))
            self.tab_buttons.addButton(b)
            self.tabs_layout.addWidget(b)
        self.tabs_layout.addStretch(1)
        self.files.clear()
        showing = bool(self.groups)
        self.preview.setVisible(showing)
        self.start.setVisible(not showing)
        for w in (self.choose_button, self.move_button):
            w.setVisible(showing)
        self._refresh_counts()
        if self.groups:
            self.tab_buttons.buttons()[0].setChecked(True)
            self._open_tab(next(iter(self.groups)))

    def _open_tab(self, name):
        notes = {
            STAYING: "These won't be touched.",
            EMPTY: "Tick the ones you want removed. Undo brings them back.",
            FAILED: "These are still where they were.",
            MOVED: "Undo last move puts these back.",
        }
        self.folder_title.setText(name if name in notes else Path(name).name)
        self.folder_note.setText(notes.get(name) or breakable(self.root / name))
        self.files.blockSignals(True)
        self.files.clear()
        for text, tip, key in self.groups[name]:
            item = QListWidgetItem(text)
            item.setToolTip(tip)
            if key is not None:
                item.setData(Qt.UserRole, str(key))
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                on = key in self.chosen_empty if name == EMPTY else key not in self.skipped
                item.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.files.addItem(item)
        self.files.blockSignals(False)

    def _ticked(self, item):
        key, on = Path(item.data(Qt.UserRole)), item.checkState() == Qt.Checked
        if key in self.plan.empty_folders:
            (self.chosen_empty.add if on else self.chosen_empty.discard)(key)
        else:
            (self.skipped.discard if on else self.skipped.add)(key)
        self._refresh_counts()
        self._refresh_buttons()

    def _refresh_counts(self):
        for b in self.tab_buttons.buttons():
            rows, name = self.groups[b.property("group")], b.property("group")
            n = sum(k in self.chosen_empty for *_, k in rows) if name == EMPTY else \
                sum(k is None or k not in self.skipped for *_, k in rows)
            b.number.setText(f"{n} of {len(rows)}" if n != len(rows) else str(n))
            b.setAccessibleName(f"{name}, {b.number.text()}")

    def _selected(self):
        return [m for m in self.plan.moves if m["source"] not in self.skipped]

    def _action_words(self):
        moves, folders = [bool(m.get("folder")) for m in self._selected()], len(self.chosen_empty)
        words = [f"Move {count_moves(moves)}"] if moves or not folders else []
        if folders:
            words.append(f"{'remove' if words else 'Remove'} {count(folders, 'empty folder')}")
        return " and ".join(words)

    def _refresh_buttons(self):
        ready = bool(self._selected() or self.chosen_empty)
        self.move_button.setEnabled(ready)
        self.move_button.setText(self._action_words() if ready else "Move files")
        if self.plan.moves or self.plan.staying or self.plan.empty_folders:
            chosen = [bool(m.get("folder")) for m in self._selected()]
            self.title.setText(f"{count_moves(chosen)} to put away" if chosen else "Nothing to put away")
        can_undo = bool(self.root and core.list_undo_logs(self.root))
        self.undo_button.setEnabled(can_undo)
        self.undo_button.setVisible(can_undo or bool(self.groups))

    # ---- doing -----------------------------------------------------------
    def _confirm(self, title, text, action):
        box = QMessageBox(QMessageBox.NoIcon, title, text, parent=self)
        box.setTextFormat(Qt.PlainText)
        yes = box.addButton(action, QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("Cancel", QMessageBox.RejectRole))
        box.exec()
        return box.clickedButton() is yes

    def move_files(self):
        words = self._action_words()
        if not self._confirm("Move files", f"{words} in {self.root}?", words):
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = core.execute_plan(self.root, self._selected(), self.chosen_empty)
        except OSError as error:
            self.status.setText(f"Stopped. The undo log couldn't be saved: {error.strerror or error}. "
                                "Check the folder, then undo if anything moved.")
            self._refresh_buttons()
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._show_result(result)

    def _show_result(self, result):
        self.plan, self.skipped, self.chosen_empty = core.Plan(), set(), set()
        self.groups = {}
        if result.failed:
            self.groups[FAILED] = [(f"{p.name}: {why}", str(p), None) for p, why in result.failed]
        if result.moved:
            self.groups[MOVED] = [(f"{d.name}   (now in {d.parent.relative_to(self.root)})",
                                   f"{s}\nto {d}", None) for s, d in result.moved]
        self.title.setText(f"{count_moves(d.is_dir() for _, d in result.moved)} moved")
        self._fill_tabs()
        parts = [f"Removed {count(len(result.removed_folders), 'empty folder')}."] if result.removed_folders else []
        if result.failed:
            parts.append(f"{len(result.failed)} couldn't be done. The reasons are listed.")
        self.status.setText(" ".join(parts) or "Everything moved.")
        self._refresh_buttons()

    def undo(self):
        logs = core.list_undo_logs(self.root) if self.root else []
        if not logs:
            self._refresh_buttons()
            return
        if not self._confirm("Undo last move", f"Put back the files from the last move in {self.root}?",
                             "Undo last move"):
            return
        try:
            result = core.undo_run(self.root, logs[0])
        except (OSError, ValueError, KeyError) as error:
            self.status.setText(f"The undo log can't be read: {error}")
            return
        self.open_list(self.list_path) if self.list_path else self.open_folder(self.root)
        message = f"{count_moves(p.is_dir() for p in result.restored)} put back."
        if result.problems:
            path, why = result.problems[0]
            message += f" {len(result.problems)} couldn't be, including {path.name}: {why}."
            if not result.complete:
                message += " Fix that, then undo again."
        self.status.setText(message)


def main():
    app = QApplication(sys.argv)
    prepare(app)
    window = Organizer()
    if len(sys.argv) > 1:
        target = Path(sys.argv[1])
        window.open_folder(target) if target.is_dir() else window.open_list(target)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
