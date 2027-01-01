"""Run with: python -m unittest -v     (uses made-up files in a temp folder)"""
import ctypes
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import organizer_core as core

RULES = dict(extension_sort=True, screenshots=True, finance=True, group_related=True,
             large_files=True, large_file_mb=1024, catch_all_other=True)


def snapshot(root):
    """Every file with its content, plus every folder; the app's own logs are left out."""
    return {str(p.relative_to(root)): p.read_text() if p.is_file() else None
            for p in Path(root).rglob("*") if core.LOG_DIR not in p.parts}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def make(self, *names):
        for n in names:
            p = self.root / n
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("content of " + n)

    def plan(self, **rules):
        return core.build_plan(self.root, {**RULES, **rules})

    def planned(self):
        return {i["source"].name for i in self.plan().moves}

    def failing_rename(self, name):
        real = os.rename

        def rename(src, dst):
            if Path(src).name == name:
                raise PermissionError(13, "in use")
            return real(src, dst)
        return mock.patch.object(core.os, "rename", rename)


class Preview(Base):
    def test_preview_changes_nothing(self):
        self.make("a.pdf", "b.txt", "keep/c.txt")
        before = snapshot(self.root)
        self.assertEqual(len(self.plan().moves), 2)
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse((self.root / core.LOG_DIR).exists())

    def test_protected_files_stay_with_a_reason(self):
        self.make(".env.local", "x.code-workspace", ".gitignore", "desktop.ini", "game.lnk",
                  "film.mkv.crdownload", "engine.dll", "AGENTS.md", "hidden.txt", "system.txt", "ok.txt")
        set_attrs = ctypes.windll.kernel32.SetFileAttributesW
        set_attrs(str(self.root / "hidden.txt"), 2)
        set_attrs(str(self.root / "system.txt"), 4)
        plan = self.plan()
        self.assertEqual({i["source"].name for i in plan.moves}, {"ok.txt"})
        self.assertEqual(len(plan.staying), 10)
        self.assertTrue(all(reason for _, reason in plan.staying))

    def test_links_stay(self):
        self.make("link.pdf", "real.pdf")
        with mock.patch.object(core.os.path, "islink", lambda p: Path(p).name == "link.pdf"):
            self.assertEqual(self.planned(), {"real.pdf"})

    def test_folder_links_are_not_followed(self):
        self.make("real/a.txt")
        (self.root / "box").mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "box/link"), str(self.root / "real")],
                       check=True, capture_output=True)
        self.addCleanup(os.rmdir, self.root / "box/link")
        plan = self.plan()
        self.assertEqual((plan.moves, plan.empty_folders), ([], []))
        self.assertTrue(core._is_link(self.root / "box/link"))

    def test_refuses_project_folders(self):
        for marker in (".git/HEAD", ".env", ".vscode/settings.json", "package.json", "requirements.txt",
                       "app.sln", "unins000.exe"):
            with self.subTest(marker), tempfile.TemporaryDirectory() as d:
                p = Path(d) / marker
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
                with self.assertRaises(core.UnsafeFolder):
                    core.build_plan(Path(d), RULES)

    def test_refuses_program_folder(self):
        self.make("tool.exe", "tool.dll")
        with self.assertRaises(core.UnsafeFolder):
            self.plan()

    def test_refuses_folder_deep_inside_a_git_repo(self):
        self.make("repo/.git/HEAD", "repo/docs/a.txt")
        with self.assertRaises(core.UnsafeFolder):
            core.build_plan(self.root / "repo/docs", RULES)

    def test_refuses_windows_folder(self):
        with self.assertRaises(core.UnsafeFolder):
            core.build_plan(Path(os.environ["SystemRoot"]), RULES)

    def test_preview_shows_the_new_name_on_a_clash(self):
        self.make("a.pdf", "Documents/PDFs/A.pdf")
        move, = self.plan().moves
        self.assertEqual(move["dest"].name, "a (1).pdf")
        self.assertTrue(move["renamed"])


class Moving(Base):
    def test_moves_exactly_what_the_preview_said(self):
        self.make("a.pdf", "b.jpg", "Documents/PDFs/a.pdf")
        plan = self.plan()
        result = core.execute_plan(self.root, plan.moves)
        self.assertEqual((len(result.moved), result.failed), (2, []))
        self.assertTrue(all(i["dest"].exists() and not i["source"].exists() for i in plan.moves))
        self.assertEqual((self.root / "Documents/PDFs/a.pdf").read_text(), "content of Documents/PDFs/a.pdf")

    def test_never_overwrites_a_file_that_appeared_after_the_preview(self):
        self.make("a.pdf")
        plan = self.plan()
        self.make("Documents/PDFs/a.pdf")
        result = core.execute_plan(self.root, plan.moves)
        self.assertEqual((len(result.moved), len(result.failed)), (0, 1))
        self.assertEqual((self.root / "a.pdf").read_text(), "content of a.pdf")
        self.assertEqual((self.root / "Documents/PDFs/a.pdf").read_text(), "content of Documents/PDFs/a.pdf")

    def test_one_failed_move_does_not_stop_the_rest_or_lose_undo(self):
        self.make("a.pdf", "b.pdf", "c.pdf")
        before = snapshot(self.root)
        with self.failing_rename("b.pdf"):
            result = core.execute_plan(self.root, self.plan().moves)
        self.assertEqual((len(result.moved), len(result.failed)), (2, 1))
        self.assertTrue(core.undo_run(self.root, result.log_path).complete)
        self.assertEqual(snapshot(self.root), before)

    def test_a_file_open_in_another_program_is_never_lost(self):
        self.make("a.pdf", "b.pdf")
        with open(self.root / "b.pdf"):
            result = core.execute_plan(self.root, self.plan().moves)
        self.assertEqual((len(result.moved), len(result.failed)), (1, 1))
        self.assertTrue((self.root / "b.pdf").exists())

    def test_crash_midway_can_be_undone(self):
        self.make("a.pdf", "b.pdf", "c.pdf")
        before = snapshot(self.root)
        real, calls = os.rename, []

        def crash(src, dst):
            calls.append(src)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(src, dst)
        with mock.patch.object(core.os, "rename", crash), self.assertRaises(KeyboardInterrupt):
            core.execute_plan(self.root, self.plan().moves)
        log, = core.list_undo_logs(self.root)
        self.assertTrue(core.undo_run(self.root, log).complete)
        self.assertEqual(snapshot(self.root), before)

    def test_nothing_moves_if_the_log_cannot_be_written(self):
        self.make("a.pdf", core.LOG_DIR)     # a file sits where the log folder should go
        plan = self.plan()
        with self.assertRaises(OSError):
            core.execute_plan(self.root, plan.moves)
        self.assertTrue((self.root / "a.pdf").exists())

    def test_ignores_anything_outside_the_root(self):
        self.make("in/a.txt", "out.txt")
        root = self.root / "in"
        result = core.execute_plan(root, [
            {"source": self.root / "out.txt", "dest": root / "out.txt"},
            {"source": root / "a.txt", "dest": self.root / "a.txt"}])
        self.assertEqual((len(result.moved), len(result.failed)), (0, 2))
        self.assertTrue((self.root / "out.txt").exists() and (root / "a.txt").exists())


class EmptyFolders(Base):
    def test_only_chosen_empty_folders_go_and_undo_brings_them_back(self):
        self.make("a.pdf")
        (self.root / "mine").mkdir()
        (self.root / "other").mkdir()
        before = snapshot(self.root)
        plan = self.plan()
        self.assertEqual({p.name for p in plan.empty_folders}, {"mine", "other"})
        result = core.execute_plan(self.root, plan.moves, [self.root / "mine"])
        self.assertFalse((self.root / "mine").exists())
        self.assertTrue((self.root / "other").exists())
        core.undo_run(self.root, result.log_path)
        self.assertEqual(snapshot(self.root), before)

    def test_a_folder_about_to_receive_files_is_not_offered_for_removal(self):
        self.make("a.pdf", "box/b.txt")
        (self.root / "Documents").mkdir()
        self.assertEqual(self.plan().empty_folders, [])
        path = self.root / "list.json"
        path.write_text(json.dumps({"root": str(self.root),
                                    "moves": [{"source": "box/b.txt", "dest": "box/new/b.txt"}]}))
        self.assertEqual(core.load_plan(path)[1].empty_folders, [])

    def test_a_folder_with_something_in_it_is_never_removed(self):
        self.make("full/a.txt")
        result = core.execute_plan(self.root, [], [self.root / "full"])
        self.assertEqual(len(result.failed), 1)
        self.assertTrue((self.root / "full/a.txt").exists())


class Undo(Base):
    def test_undo_restores_files_and_folders_exactly(self):
        self.make("a.pdf", "a.docx", "b.png", "Images/old.png", "note.txt")
        before = snapshot(self.root)
        result = core.execute_plan(self.root, self.plan().moves)
        self.assertNotEqual(snapshot(self.root), before)
        undone = core.undo_run(self.root, result.log_path)
        self.assertEqual((undone.complete, undone.problems), (True, []))
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(core.list_undo_logs(self.root), [])

    def test_undo_that_partly_fails_keeps_its_log_and_can_run_again(self):
        self.make("a.pdf", "b.pdf")
        before = snapshot(self.root)
        log = core.execute_plan(self.root, self.plan().moves).log_path
        with self.failing_rename("b.pdf"):
            first = core.undo_run(self.root, log)
        self.assertEqual((first.complete, len(first.problems)), (False, 1))
        self.assertEqual(core.list_undo_logs(self.root), [log])
        self.assertTrue(core.undo_run(self.root, log).complete)
        self.assertEqual(snapshot(self.root), before)

    def test_undo_never_overwrites_a_new_file(self):
        self.make("a.pdf")
        log = core.execute_plan(self.root, self.plan().moves).log_path
        (self.root / "a.pdf").write_text("newer")
        undone = core.undo_run(self.root, log)
        self.assertFalse(undone.complete)
        self.assertEqual((self.root / "a.pdf").read_text(), "newer")
        self.assertTrue((self.root / "Documents/PDFs/a.pdf").exists())

    def test_a_moved_file_since_deleted_is_reported(self):
        self.make("a.pdf", "b.pdf")
        result = core.execute_plan(self.root, self.plan().moves)
        (self.root / "Documents/PDFs/a.pdf").unlink()
        undone = core.undo_run(self.root, result.log_path)
        self.assertEqual((len(undone.restored), len(undone.problems)), (1, 1))

    def test_reads_logs_from_the_old_version(self):
        self.make("Other/a.py")
        logs = self.root / core.LOG_DIR
        logs.mkdir()
        old = logs / "run_1784744385.json"
        old.write_text(json.dumps([{"source": str(self.root / "a.py"), "dest": str(self.root / "Other/a.py")}]))
        self.assertTrue(core.undo_run(self.root, old).complete)
        self.assertTrue((self.root / "a.py").exists())

    def test_newest_run_is_undone_first(self):
        logs = []
        for name in ("a.pdf", "b.pdf", "c.pdf"):
            self.make(name)
            logs.append(core.execute_plan(self.root, self.plan().moves).log_path)
        self.assertEqual(core.list_undo_logs(self.root), logs[::-1])


class SavedLists(Base):
    def load(self, moves):
        path = self.root / "list.json"
        path.write_text(json.dumps({"root": str(self.root), "moves": moves}))
        return core.load_plan(path)

    def test_a_saved_list_moves_and_undoes(self):
        self.make("one/a.txt", "two/b.txt")
        root, plan = self.load([{"source": "one/a.txt", "dest": "docs/a.txt"},
                                {"source": "two/b.txt", "dest": "docs/b.txt"}])
        before = snapshot(self.root)
        self.assertEqual({p.name for p in plan.empty_folders}, {"one", "two"})
        result = core.execute_plan(root, plan.moves, plan.empty_folders)
        self.assertEqual(len(result.moved), 2)
        self.assertFalse((self.root / "one").exists())
        core.undo_run(root, result.log_path)
        self.assertEqual(snapshot(self.root), before)

    def test_a_saved_list_cannot_bypass_the_safety_rules(self):
        self.make(".env", "proj/.git/HEAD", "proj/src/main.py", "ok.txt", "b.txt", "x/y.txt")
        _, plan = self.load([
            {"source": ".env", "dest": "docs/.env"},
            {"source": "proj/src/main.py", "dest": "docs/main.py"},
            {"source": "ok.txt", "dest": "proj/new/ok.txt"},
            {"source": "b.txt", "dest": "../b.txt"},
            {"source": "gone.txt", "dest": "docs/gone.txt"},
            {"source": ".", "dest": "docs/x"}])
        self.assertEqual(plan.moves, [])
        self.assertEqual(len(plan.staying), 6)

    def test_two_files_with_one_name_both_survive(self):
        self.make("one/a.txt", "two/a.txt")
        root, plan = self.load([{"source": "one/a.txt", "dest": "docs/a.txt"},
                                {"source": "two/a.txt", "dest": "docs/a.txt"}])
        core.execute_plan(root, plan.moves)
        self.assertEqual({p.name for p in (self.root / "docs").iterdir()}, {"a.txt", "a (1).txt"})

    def test_whole_folders_move_and_undo(self):
        self.make("bots/a/one.txt", "bots/two.txt", "repo/.git/HEAD", "zips/x.zip")
        root, plan = self.load([{"source": "zips/x.zip", "dest": "Robotics/bots/x.zip"},
                                {"source": "bots", "dest": "Robotics/bots"},
                                {"source": "repo", "dest": "Robotics/repo"}])
        before = snapshot(self.root)
        self.assertEqual((len(plan.moves), plan.staying), (3, []))
        result = core.execute_plan(root, plan.moves)
        self.assertEqual((len(result.moved), result.failed), (3, []))
        for name in ("bots/a/one.txt", "bots/two.txt", "bots/x.zip", "repo/.git/HEAD"):
            self.assertTrue((self.root / "Robotics" / name).is_file(), name)
        self.assertTrue(core.undo_run(root, result.log_path).complete)
        self.assertEqual(snapshot(self.root), before)

    def test_folders_that_could_break_do_not_move(self):
        self.make("a/deep/.vscode/x.json", "b/venv/pyvenv.cfg", "c/w.code-workspace", "d/.env",
                  "Program Files/x.txt", ".secret/x.txt", "proj/package.json", "proj/src/x.js")
        names = ["a", "b", "c", "d", "Program Files", ".secret", "proj/src"]
        _, plan = self.load([{"source": n, "dest": f"new/{Path(n).name}"} for n in names])
        self.assertEqual(plan.moves, [])
        self.assertEqual(len(plan.staying), len(names))

    def test_a_folder_holding_a_link_does_not_move(self):
        self.make("real/a.txt")
        (self.root / "box").mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "box/link"), str(self.root / "real")],
                       check=True, capture_output=True)
        self.addCleanup(os.rmdir, self.root / "box/link")
        self.assertEqual(self.load([{"source": "box", "dest": "new/box"}])[1].moves, [])

    def test_a_folder_cannot_move_into_itself_or_twice(self):
        self.make("a/x.txt", "a/in/y.txt", "b/z.txt")
        self.assertEqual(self.load([{"source": "a", "dest": "a/sub/a"}])[1].moves, [])
        _, plan = self.load([{"source": "a", "dest": "new/a"}, {"source": "a/in/y.txt", "dest": "new/y.txt"},
                             {"source": "b/z.txt", "dest": "a/z.txt"}])
        self.assertEqual([m["source"].name for m in plan.moves], ["a"])

    def test_folder_name_clash_keeps_both(self):
        self.make("v1.2/x.txt", "new/v1.2/old.txt")
        root, plan = self.load([{"source": "v1.2", "dest": "new/v1.2"}])
        self.assertEqual(plan.moves[0]["dest"].name, "v1.2 (1)")
        core.execute_plan(root, plan.moves)
        self.assertTrue((self.root / "new/v1.2/old.txt").exists() and (self.root / "new/v1.2 (1)/x.txt").exists())

    def test_a_folder_in_use_stays_whole(self):
        self.make("busy/a.txt", "busy/b.txt", "free/c.txt")
        root, plan = self.load([{"source": "busy", "dest": "new/busy"}, {"source": "free", "dest": "new/free"}])
        with open(self.root / "busy/b.txt"):
            result = core.execute_plan(root, plan.moves)
        self.assertEqual((len(result.moved), len(result.failed)), (1, 1))
        self.assertTrue((self.root / "busy/a.txt").exists() and (self.root / "busy/b.txt").exists())


if __name__ == "__main__":
    unittest.main()
