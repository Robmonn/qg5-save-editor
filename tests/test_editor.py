"""Tests for the savegame editor.  Standard library only, and no game files needed.

Every save here starts as the bundled blank template, in a temporary folder.

Run:  python3 -m unittest discover tests
"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from qg5 import cli, inventory, names                       # noqa: E402
from qg5.format import ENGINE_GOLD, STAT_NAMES, Save         # noqa: E402

POTION = 101133


class EditorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.path = os.path.join(self.dir, "hero.QG5")
        self.ok("new", "hero")

    def run_cli(self, *args):
        """-> (exit code, everything printed)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = cli.main(list(args) + ["--saves", self.dir])
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 2
        return code, out.getvalue()

    def ok(self, *args):
        code, out = self.run_cli(*args)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, *args):
        """The command must fail and leave the save byte-identical."""
        before = self.read()
        code, out = self.run_cli(*args)
        self.assertNotEqual(code, 0, out)
        self.assertEqual(self.read(), before)
        return out

    def read(self):
        with open(self.path, "rb") as f:
            return f.read()

    def save(self):
        return Save(self.path)

    def flag(self, name):
        i = names.FLAGS.index(name)
        return bool(self.save().engine[i // 8] >> (i % 8) & 1)

    def test_template_round_trips(self):
        s = self.save()
        self.assertEqual(s.to_bytes(), s.data)

    def test_set_stat_spell_and_bank(self):
        self.ok("edit", "hero", "set", "Strength=321", "Zap Spell=200", "bank=5000", "purse=900")
        s = self.save()
        self.assertEqual(s.stats()[STAT_NAMES.index("Strength")], 321)
        self.assertEqual(dict(s.spells())["Zap Spell"], 200)
        self.assertEqual(int.from_bytes(s.engine[ENGINE_GOLD:ENGINE_GOLD + 4], "little"), 5000)
        self.assertEqual(s.purse(), 900)

    def test_set_time_mentions_the_uptime_bug_only_at_night(self):
        for time, night in (("12:00", False), ("23:00", True), ("3:00", True)):
            with self.subTest(time=time):
                out = self.ok("edit", "hero", "set", "time=" + time)
                self.assertEqual("restart the computer" in out, night)
                self.assertIn(" at %s" % time.zfill(5), self.ok("show", "hero"))

    def test_spell_warns_only_above_its_ceiling(self):
        for level, warns in ((500, False), (501, True)):
            with self.subTest(level=level):
                out = self.ok("edit", "hero", "set", "Zap Spell=%d" % level)
                self.assertEqual("no higher than 500" in out, warns)
                self.assertEqual(dict(self.save().spells())["Zap Spell"], level)

    def test_set_flag_on_and_off(self):
        self.ok("edit", "hero", "set", "fBankGateOpen")
        self.assertTrue(self.flag("fBankGateOpen"))
        self.ok("edit", "hero", "set", "fBankGateOpen=off")
        self.assertFalse(self.flag("fBankGateOpen"))

    def test_add_stacks_and_remove(self):
        before = inventory.count_of(self.save(), POTION)
        self.ok("edit", "hero", "add", "health potion", "x100")
        self.assertEqual(inventory.count_of(self.save(), POTION), before + 100)
        self.assertEqual(sum(r[0] == POTION and r[2] == 0 for r in self.save().items), 1)
        self.ok("edit", "hero", "remove", "health potion")
        self.assertEqual(inventory.count_of(self.save(), POTION), 0)

    def test_every_rite_and_class_reads_back(self):
        for cls in ("Fighter", "Wizard", "Thief", "Paladin"):
            for k, (rite, _flags) in enumerate(names.RITES):
                with self.subTest(cls=cls, rite=rite):
                    self.ok("edit", "hero", "set", "class=" + cls, "rite=%d" % k)
                    self.assertEqual(self.save().char_class(), cls)
                    self.assertIn("story: " + rite, self.ok("show", "hero"))

    def test_warp_moves_room_and_position(self):
        room = next(r for r, n in names.ROOMS.items() if n == "Arena Grounds")
        self.ok("edit", "hero", "warp", "Arena Grounds")
        s = self.save()
        self.assertEqual(s.room, room)
        self.assertEqual(s.live_room_slot(), names.slot(room))

    def test_warp_refuses_rooms_that_crash(self):
        for room in cli.UNENTERABLE:
            with self.subTest(room=room):
                self.assertIn("instead", self.refused("edit", "hero", "warp", str(room)))

    def test_add_refuses_what_the_file_cannot_hold(self):
        self.assertIn("inventory records", self.refused(
            "edit", "hero", "add", "health potion", "x70000", "--separate", "--force"))
        self.assertIn("at most", self.refused(
            "edit", "hero", "add", "health potion", "x4294967296", "--force"))

    def test_scale_must_be_finite(self):
        for bad in ("nan", "inf", "0", "-1"):
            with self.subTest(bad=bad):
                self.refused("edit", "hero", "set", "scale=" + bad)

    def test_unknown_name_suggests_and_writes_nothing(self):
        self.assertIn("Health Potion", self.refused("edit", "hero", "add", "helth potion"))

    def test_undo(self):
        before = self.read()
        self.ok("edit", "hero", "set", "bank=1234")
        self.assertNotEqual(self.read(), before)
        self.ok("edit", "hero", "undo")
        self.assertEqual(self.read(), before)

    def test_dry_run_and_output_leave_the_save_alone(self):
        before = self.read()
        self.ok("edit", "hero", "set", "bank=1234", "--dry-run")
        self.assertEqual(self.read(), before)
        copy = os.path.join(self.dir, "copy.QG5")
        self.ok("edit", "hero", "set", "bank=1234", "-o", copy)
        self.assertEqual(self.read(), before)
        self.assertNotEqual(Save(copy).data, before)

    def test_built_file_runs_on_its_own(self):
        exe = os.path.join(self.dir, "qg5save")
        subprocess.run([sys.executable, os.path.join(ROOT, "build.py"), "--out", exe],
                       check=True, stdout=subprocess.DEVNULL)
        done = subprocess.run([sys.executable, exe, "new", "built", "--saves", self.dir],
                              cwd=self.dir, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "built.QG5")))


if __name__ == "__main__":
    unittest.main()
