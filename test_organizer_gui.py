"""Drives the real window on made-up files. Run with: python -m unittest -v"""
import json
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import folder_organizer_gui as gui
from test_organizer_core import Base, snapshot

app = QApplication.instance() or QApplication([])


class Window(Base):
    def setUp(self):
        super().setUp()
        self.window = gui.Organizer()
        self.window._confirm = lambda *a: True

    def tick(self, tab, text, on):
        self.window._open_tab(tab)
        item, = [i for i in map(self.window.files.item, range(self.window.files.count())) if text in i.text()]
        item.setCheckState(Qt.Checked if on else Qt.Unchecked)

    def test_preview_untick_move_undo(self):
        self.make("a.pdf", "b.pdf", "c.png")
        before = snapshot(self.root)
        self.window.open_folder(self.root)
        self.assertEqual(self.window.move_button.text(), "Move 3 files")
        self.assertFalse(self.window.undo_button.isEnabled())
        self.assertEqual(snapshot(self.root), before)
        self.tick("Documents/PDFs", "b.pdf", False)
        self.assertEqual(self.window.move_button.text(), "Move 2 files")
        self.window.move_button.click()
        self.assertTrue((self.root / "b.pdf").exists())
        self.assertTrue((self.root / "Documents/PDFs/a.pdf").exists())
        self.assertFalse(self.window.move_button.isEnabled())
        self.window.undo_button.click()
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.window.undo_button.isEnabled())

    def test_cancel_moves_nothing(self):
        self.make("a.pdf")
        self.window._confirm = lambda *a: False
        self.window.open_folder(self.root)
        self.window.move_button.click()
        self.assertTrue((self.root / "a.pdf").exists())

    def test_choosing_another_folder_replaces_the_old_preview(self):
        self.make("one/a.pdf", "two/b.pdf")
        self.window.open_folder(self.root / "one")
        self.window.open_folder(self.root / "two")
        self.window.move_button.click()
        self.assertTrue((self.root / "one/a.pdf").exists())
        self.assertTrue((self.root / "two/Documents/PDFs/b.pdf").exists())

    def test_changing_a_rule_makes_a_new_preview(self):
        self.make("a.pdf")
        self.window.open_folder(self.root)
        for box in self.window.rules.values():
            box.setChecked(False)
        self.window._rules_done()
        self.assertFalse(self.window.move_button.isEnabled())

    def test_project_folder_is_refused_with_a_reason(self):
        self.make(".git/HEAD", "main.py")
        self.window.open_folder(self.root)
        self.assertIn(".git", self.window.subtitle.text().replace("\u200b", ""))
        self.assertFalse(self.window.move_button.isEnabled())

    def test_empty_folders_stay_unless_ticked(self):
        self.make("a.pdf")
        (self.root / "mine").mkdir()
        self.window.open_folder(self.root)
        self.assertEqual(self.window.move_button.text(), "Move 1 file")
        self.tick(gui.EMPTY, "mine", True)
        self.assertEqual(self.window.move_button.text(), "Move 1 file and remove 1 empty folder")
        self.window.move_button.click()
        self.assertFalse((self.root / "mine").exists())
        self.window.undo_button.click()
        self.assertTrue((self.root / "mine").exists())

    def test_saved_list_moves_and_undoes(self):
        self.make("one/a.txt")
        path = self.root / "list.json"
        path.write_text(json.dumps({"root": str(self.root),
                                    "moves": [{"source": "one/a.txt", "dest": "docs/a.txt"}]}))
        before = snapshot(self.root)
        self.window.open_list(path)
        self.window.move_button.click()
        self.assertTrue((self.root / "docs/a.txt").exists())
        self.window.undo_button.click()
        self.assertEqual(snapshot(self.root), before)

    def test_folders_are_labelled_and_move(self):
        self.make("box/a.txt", "b.txt")
        path = self.root / "list.json"
        path.write_text(json.dumps({"root": str(self.root), "moves": [
            {"source": "box", "dest": "new/box"}, {"source": "b.txt", "dest": "new/b.txt"}]}))
        self.window.open_list(path)
        self.assertEqual(self.window.move_button.text(), "Move 1 folder and 1 file")
        self.assertIn("box   (folder", self.window.files.item(0).text())
        self.window.move_button.click()
        self.assertTrue((self.root / "new/box/a.txt").exists())
        self.assertEqual(self.window.title.text(), "1 folder and 1 file moved")

    def test_a_file_that_cannot_move_is_explained(self):
        self.make("a.pdf", "b.pdf")
        self.window.open_folder(self.root)
        with open(self.root / "b.pdf"):
            self.window.move_button.click()
        self.assertIn("b.pdf", self.window.groups[gui.FAILED][0][0])
        self.assertEqual(self.window.title.text(), "1 file moved")

    def test_a_broken_list_is_refused(self):
        self.make("bad.json", "worse.json")
        (self.root / "worse.json").write_text("[1]")
        for name in ("bad.json", "worse.json"):
            self.window.open_list(self.root / name)
            self.assertFalse(self.window.move_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
