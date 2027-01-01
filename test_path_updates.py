import tempfile
import unittest
from pathlib import Path

from path_updates import apply_updates, restore, update_bytes

MOVES = [("F:/store/launcher", "F:/projects/Pokemon RL/launcher"),
         ("F:/store/launcher (3)", "F:/projects/Pokemon RL/launcher (3)"),
         ("F:/[04] IITTP/XTERRA", "F:/projects/xTerra/XTERRA"),
         ("F:/inter", "F:/projects/xTerra")]


class UpdateBytes(unittest.TestCase):
    def check(self, before, after, count=1):
        self.assertEqual(update_bytes(before, MOVES), (after, count))

    def test_keeps_each_way_of_writing_a_path(self):
        self.check(rb'x = r"F:\store\launcher\a.py"', rb'x = r"F:\projects\Pokemon RL\launcher\a.py"')
        self.check(rb'"F:\\store\\launcher\\a"', rb'"F:\\projects\\Pokemon RL\\launcher\\a"')
        self.check(b'"F:/store/launcher"', b'"F:/projects/Pokemon RL/launcher"')
        self.check(b"/mnt/f/inter/x", b"/mnt/f/projects/xTerra/x")

    def test_ignores_letter_case_but_keeps_the_rest(self):
        self.check(b"f:\\STORE\\Launcher\\Runs\r\n", b"f:\\projects\\Pokemon RL\\launcher\\Runs\r\n")

    def test_longest_name_wins(self):
        self.check(b"F:/store/launcher (3)/x", b"F:/projects/Pokemon RL/launcher (3)/x")

    def test_similar_names_are_left_alone(self):
        for text in (b"F:/store/launcher2/x", b"F:/internal/x", b"D:/inter/x", b"F:/store/other"):
            self.check(text, text, 0)

    def test_brackets_and_several_on_one_line(self):
        self.check(rb"F:\[04] IITTP\XTERRA\a;F:\inter", rb"F:\projects\xTerra\XTERRA\a;F:\projects\xTerra", 2)

    def test_new_paths_are_not_changed_again(self):
        once, _ = update_bytes(b"F:/inter/a", MOVES)
        self.assertEqual(update_bytes(once, MOVES), (once, 0))


class ApplyAndRestore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)

    def test_backs_up_then_restores_exactly(self):
        a, b = self.root / "a.json", self.root / "b.json"
        a.write_bytes(b'"F:/inter/a"\r\n')
        b.write_bytes(b"nothing here")
        done = apply_updates([a, b], MOVES, self.root / "backup")
        self.assertEqual(done, {a: 1})
        self.assertEqual(a.read_bytes(), b'"F:/projects/xTerra/a"\r\n')
        self.assertEqual(restore(self.root / "backup"), ([a], []))
        self.assertEqual(a.read_bytes(), b'"F:/inter/a"\r\n')

    def test_restore_leaves_files_edited_since(self):
        a = self.root / "a.json"
        a.write_bytes(b"F:/inter/a")
        apply_updates([a], MOVES, self.root / "backup")
        a.write_bytes(b"my own later edit")
        self.assertEqual(restore(self.root / "backup"), ([], [a]))
        self.assertEqual(a.read_bytes(), b"my own later edit")


class OtherDrive(unittest.TestCase):
    MOVES = [("F:/projects/Poke RL", "D:/01/Poke RL"),
             ("D:/01/New folder", "D:/01/Poke RL/Studio"),
             ("D:/old", "F:/Archives/old")]

    def check(self, before, after, count=1):
        self.assertEqual(update_bytes(before, self.MOVES), (after, count))

    def test_changes_the_drive_letter_and_keeps_its_case(self):
        self.check(rb'"F:\\projects\\Poke RL\\a.exe"', rb'"D:\\01\\Poke RL\\a.exe"')
        self.check(b"f:/projects/poke rl/a", b"d:/01/Poke RL/a")

    def test_changes_the_drive_in_linux_paths(self):
        self.check(b"/mnt/f/projects/Poke RL/a", b"/mnt/d/01/Poke RL/a")

    def test_handles_moves_from_both_drives(self):
        self.check(b"D:\\01\\New folder\\x", b"D:\\01\\Poke RL\\Studio\\x")
        self.check(b"D:/old/x F:/projects/Poke RL", b"F:/Archives/old/x D:/01/Poke RL", 2)

    def test_leaves_the_same_name_on_the_other_drive_alone(self):
        self.check(b"F:/old/x D:/projects/Poke RL", b"F:/old/x D:/projects/Poke RL", 0)


if __name__ == "__main__":
    unittest.main()
