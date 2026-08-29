#!/usr/bin/env python3
"""Test suite for the savegame editor.  Plain python3, no dependencies, no test framework.

The suite exists mainly to protect two things that are easy to break silently:

  1. **the format move** -- `format.py` was lifted out of `validate/qg5save.py`, and the only
     proof that lift was faithful is that every save in the corpus still re-serialises
     byte-identically.  A parse that reproduces its input exactly has no unaccounted bytes, so an
     edit changes only what was asked for.  That is the gate on everything else here.
  2. **the shim** -- a dozen research scripts import `qg5save` by name.  If the re-export drifts,
     they break at a distance, in scripts nobody runs that day.

Tests that need the game's savegame corpus skip cleanly without it, and say so, so this is still
runnable on a checkout with no game installed.

Run:  python3 projects/qg5-save-editor/tests/run_tests.py [--saves DIR] [-v]
"""
import os, sys, glob, json, shutil, struct, subprocess, tempfile, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(PROJ))
sys.path.insert(0, PROJ)

from qg5 import names, inventory as inv, resolve            # noqa: E402
from qg5.format import Save                                 # noqa: E402
from qg5.resolve import ResolveError                        # noqa: E402

PASS, FAIL, SKIP = [], [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("  %-4s %s%s" % ("ok" if cond else "FAIL", name, ("   " + detail) if detail else ""))
    return cond


def skip(name, why):
    SKIP.append(name)
    print("  skip %s   (%s)" % (name, why))


def run(*args, saves=None):
    """Invoke the CLI in-process and capture what a user would see."""
    from qg5 import cli
    import io, contextlib
    argv = list(args) + (["--saves", saves] if saves else [])
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as e:                             # argparse's own exits
            code = e.code if isinstance(e.code, int) else 2
    return code, out.getvalue(), err.getvalue()


# --- 1. the format move -------------------------------------------------------------------------

def test_roundtrip(saves):
    files = sorted(glob.glob(os.path.join(saves, "*.QG5")))
    if not files:
        return skip("roundtrip", "no corpus at %s" % saves)
    bad = []
    for p in files:
        try:
            s = Save(p)
            if s.to_bytes() != s.data:
                bad.append(os.path.basename(p))
        except Exception as e:                              # noqa: BLE001
            bad.append("%s (%s)" % (os.path.basename(p), e))
    check("roundtrip: every save re-serialises byte-identically", not bad,
          "%d/%d%s" % (len(files) - len(bad), len(files),
                       "  failed: " + ", ".join(bad[:4]) if bad else ""))


# --- 2. the shim --------------------------------------------------------------------------------

def test_shim():
    val = os.path.join(REPO, "validate")
    if not os.path.exists(os.path.join(val, "qg5save.py")):
        return skip("shim", "no validate/qg5save.py")
    code = ("import sys; sys.path.insert(0, %r); import qg5save as q; "
            "assert q.Save and q.ENGINE_LEN == 1536 and q.HERO_POS == 80 and q.HERO_REGION == 72 "
            "and q.HERO_ORIENT == 92 and len(q.STAT_NAMES) == 16; print('ok')" % val)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO)
    check("shim: validate/qg5save.py still exports Save and the constants",
          r.returncode == 0, r.stderr.strip().splitlines()[-1] if r.returncode else "")

    importers = ["deeds", "room_slots", "engine_fields", "adventure_hud", "qg5_trailer",
                 "dat_tables", "engine_init", "blob_fields", "save_positions", "class_map",
                 "qg5edit_offsets", "make_test_saves"]
    broken = []
    for m in importers:
        r = subprocess.run([sys.executable, "-c",
                            "import sys; sys.path.insert(0, %r); import %s" % (val, m)],
                           capture_output=True, text=True, cwd=REPO)
        if r.returncode:
            broken.append(m)
    check("shim: all %d dependent research scripts still import" % len(importers), not broken,
          ", ".join(broken))


# --- 3. the baked tables ------------------------------------------------------------------------

def test_tables():
    check("tables: 173 item names loaded", len(names.ITEMS) == 173, "%d" % len(names.ITEMS))
    check("tables: 727 flag names loaded", len(names.FLAGS) == 727, "%d" % len(names.FLAGS))
    check("tables: 16 containers, 0 is the hero's inventory",
          len(names.PLACES) == 16 and names.place(0) == "Inventory")
    check("tables: 29 spell ids in the 101500 band", len(names.SPELL_IDS) == 29)
    check("tables: placements cover the rooms that ship an RGD",
          len(names.placements(355)) == 8 and names.placements(704) == [])
    check("tables: the stackable set excludes items only our own edits stack",
          101133 not in names.STACKABLE and 101116 in names.STACKABLE,
          "Health Potion out, Arrow in")

    gen = os.path.join(REPO, "validate", "gen_qg5save_data.py")
    if not os.path.exists(gen):
        return skip("tables: baked copies match a live regeneration", "no research repo checkout")
    r = subprocess.run([sys.executable, gen, "--check"], capture_output=True, text=True, cwd=REPO)
    if "objects.dat unavailable" in r.stderr or "No such file" in r.stderr:
        return skip("tables: baked copies match a live regeneration", "no corpus/.dat tables")
    check("tables: baked copies match a live regeneration", r.returncode == 0,
          r.stdout.strip().replace("\n", " | "))


# --- 4/5. the flagship case, and the container bug ----------------------------------------------

def sections_equal(a, b, exclude=("inventory", "header")):
    for name in [s[0] for s in a.sections]:
        if name in exclude:
            continue
        x = [s for s in a.sections if s[0] == name][0][3]
        y = [s for s in b.sections if s[0] == name][0][3]
        if bytes(x) != bytes(y) if isinstance(x, (bytes, bytearray)) else x != y:
            return name
    return None


def test_add(saves):
    src = os.path.join(saves, "StartNoChange_1.QG5")
    if not os.path.exists(src):
        cands = sorted(glob.glob(os.path.join(saves, "*.QG5")))
        if not cands:
            return skip("add", "no corpus")
        src = cands[0]
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "testsave.QG5")
        shutil.copy2(src, p)
        before = Save(p)
        held = inv.count_of(before, 101133, 0)

        code, out, err = run("add", "testsave", "health potion", "x100", saves=tmp)
        after = Save(p)
        check("add: exits 0", code == 0, err.strip())
        check("add: 100 separate records, matching the corpus evidence",
              "100 separate records" in out)
        check("add: the save now holds exactly %d Health Potions" % (held + 100),
              inv.count_of(after, 101133, 0) == held + 100,
              "%d" % inv.count_of(after, 101133, 0))
        check("add: lands in container 0, not the Inn Room Chest (the old --add-item bug)",
              all(r[2] == 0 for r in after.items if r[0] == 101133 and r not in before.items))
        bad = sections_equal(before, after)
        check("add: every section but the inventory is byte-identical", bad is None, bad or "")
        check("add: the written save still round-trips", after.to_bytes() == after.data)
        check("add: a backup was made", os.path.exists(p + ".bak"))

        # stacking overrides
        run("add", "testsave", "health potion", "x5", "--stacked", saves=tmp)
        s = Save(p)
        check("add --stacked: folds into a counted record rather than 5 more rows",
              inv.count_of(s, 101133, 0) == held + 105
              and any(r[0] == 101133 and r[1] > 1 for r in s.items),
              "holds %d" % inv.count_of(s, 101133, 0))
        code, out, _ = run("add", "testsave", "arrow", "x50", saves=tmp)
        check("add: an engine-attested stackable becomes one record",
              "one record of 50" in out, out.strip().splitlines()[1] if out else "")


def test_dry_run_and_undo(saves):
    cands = sorted(glob.glob(os.path.join(saves, "*.QG5")))
    if not cands:
        return skip("dry-run/undo", "no corpus")
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "testsave.QG5")
        shutil.copy2(cands[0], p)
        original = open(p, "rb").read()

        run("add", "testsave", "rock", "x5", "--dry-run", saves=tmp)
        check("--dry-run writes nothing", open(p, "rb").read() == original)
        check("--dry-run leaves no backup", not os.path.exists(p + ".bak"))

        run("add", "testsave", "rock", "x5", saves=tmp)
        changed = open(p, "rb").read()
        check("an edit does change the file", changed != original)
        run("add", "testsave", "flower", "x2", saves=tmp)
        check("a second edit rotates the first backup, never clobbering it",
              os.path.exists(p + ".bak.1") and open(p + ".bak.1", "rb").read() == original)

        run("undo", "testsave", saves=tmp)
        check("undo restores the previous state byte-for-byte",
              open(p, "rb").read() == changed)

        out = os.path.join(tmp, "elsewhere.QG5")
        run("add", "testsave", "rock", "x1", "-o", out, saves=tmp)
        check("-o writes elsewhere and leaves the original alone",
              os.path.exists(out) and open(p, "rb").read() == changed)


def test_refuses_bad_save(saves):
    cands = sorted(glob.glob(os.path.join(saves, "*.QG5")))
    if not cands:
        return skip("truncation guard", "no corpus")
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "testsave.QG5")
        d = open(cands[0], "rb").read()
        open(p, "wb").write(d[:-40])                        # eat the trailer
        code, _out, err = run("add", "testsave", "rock", "x1", saves=tmp)
        check("a save that will not round-trip is refused, not written",
              code == 2 and open(p, "rb").read() == d[:-40], err.strip().splitlines()[0]
              if err else "")


# --- 6. resolution ------------------------------------------------------------------------------

def test_resolution():
    for text in ("health potion", "Health Potion", "HEALTH POTION", "101133", "potion health"):
        check("resolve %-16r -> Health Potion" % text,
              resolve.lookup(text, names.ITEMS) == 101133)

    try:
        resolve.lookup("helth potion", names.ITEMS)
        check("resolve: a typo is an error with suggestions", False)
    except ResolveError as e:
        check("resolve: a typo is an error naming Health Potion", "Health Potion" in str(e))

    try:
        resolve.lookup("potion", names.ITEMS)
        check("resolve: an ambiguous name is an error", False)
    except ResolveError as e:
        check("resolve: an ambiguous name lists the candidates",
              "be more specific" in str(e) and "Vitality Potion" in str(e))

    for args in (("add", "testsave", "helth potion"), ("add", "testsave", "potion"),
                 ("show", "nosuchsave")):
        code, _out, err = run(*args, saves=os.path.join(REPO, "nonexistent"))
        check("cli %-32s exits 2 with no traceback" % (" ".join(args[1:])),
              code == 2 and "Traceback" not in err)


# --- 7/8. warp, and the CLI surface --------------------------------------------------------------

def test_warp(saves):
    cands = sorted(glob.glob(os.path.join(saves, "*.QG5")))
    if not cands:
        return skip("warp", "no corpus")
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "testsave.QG5")
        shutil.copy2(cands[0], p)
        code, out, err = run("warp", "testsave", "Arena Grounds", saves=tmp)
        s = Save(p)
        check("warp: moves the room id", code == 0 and s.room == 355, err.strip())
        x, y, z = struct.unpack_from("<3f", s.hero, 80)
        region = struct.unpack_from("<I", s.hero, 72)[0]
        pl = names.placements(355)[0]
        check("warp: writes the room's own arrival vector, angle and region",
              abs(x - pl[0]) < 1e-4 and abs(y - pl[1]) < 1e-4 and region == pl[4])
        code, _o, err = run("warp", "testsave", "704", saves=tmp)
        check("warp: a room with no RGD is refused with a reason",
              code == 2 and "no RGD" in err)


def test_argument_order(saves):
    """`SAVE add ...` is the documented order; `add SAVE ...` still works."""
    from qg5.cli import reorder
    check("order: `SAVE add x` becomes `add SAVE x`",
          reorder(["testsave", "add", "rock"]) == ["add", "testsave", "rock"])
    check("order: `add SAVE x` is left alone",
          reorder(["add", "testsave", "rock"]) == ["add", "testsave", "rock"])
    check("order: a bare save name means `show`", reorder(["testsave"]) == ["show", "testsave"])
    check("order: `SAVE --json` means `show SAVE --json`",
          reorder(["testsave", "--json"]) == ["show", "testsave", "--json"])
    check("order: commands that take no save are untouched",
          reorder(["find", "potion"]) == ["find", "potion"] and reorder(["ls"]) == ["ls"])

    cands = sorted(glob.glob(os.path.join(saves, "*.QG5")))
    if not cands:
        return skip("order: end to end", "no corpus")
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "testsave.QG5")
        shutil.copy2(cands[0], p)
        held = inv.count_of(Save(p), 101133, 0)
        code, out, err = run("testsave", "add", "health potion", "x100", saves=tmp)
        check("order: `SAVE add \"health potion\" x100` works end to end",
              code == 0 and inv.count_of(Save(p), 101133, 0) == held + 100, err.strip())
        code, out, _e = run("testsave", saves=tmp)
        check("order: a bare save name prints the save", code == 0 and "inventory" in out)


def test_stat_ceilings(saves):
    """The binding ceiling is 500, or 550 for a class's own ability and skill -- never 400."""
    from qg5.format import stat_ceiling, STAT_CEILING, STAT_CEILING_SPECIAL
    check("ceiling: a Fighter's Strength is 550", stat_ceiling("Fighter", "Strength") == 550)
    check("ceiling: a Fighter's Agility is 500 (it is the Thief's specialisation)",
          stat_ceiling("Fighter", "Agility") == 500)
    check("ceiling: a Thief's Agility is 550", stat_ceiling("Thief", "Agility") == 550)
    check("ceiling: a Paladin's Honor is 550", stat_ceiling("Paladin", "Honor") == 550)
    check("ceiling: a Wizard's Magic is 550, Intelligence 550, Stealth 500",
          stat_ceiling("Wizard", "Magic") == 550 and stat_ceiling("Wizard", "Intelligence") == 550
          and stat_ceiling("Wizard", "Stealth") == 500)
    check("ceiling: the generic and special values are 500 and 550",
          (STAT_CEILING, STAT_CEILING_SPECIAL) == (500, 550))

    cands = sorted(glob.glob(os.path.join(saves, "*.QG5")))
    if not cands:
        return skip("ceiling: the advisory", "no corpus")
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "testsave.QG5")
        shutil.copy2(cands[0], p)
        code, out, _e = run("testsave", "set", "Strength=900", saves=tmp)
        check("ceiling: setting a stat over the ceiling warns but still writes",
              code == 0 and "550" in out and Save(p).stats()[0] == 900)
        code, out, _e = run("testsave", "set", "Strength=500", saves=tmp)
        check("ceiling: a value at or under the ceiling gets no warning",
              code == 0 and "snap back" not in out)
        code, out, _e = run("testsave", "set", "Zap Spell=500", saves=tmp)
        check("ceiling: a spell over 400 warns - that clamp IS live", "knocked back" in out)


def test_cli_surface(saves):
    from qg5.cli import HELP
    lines = HELP.splitlines()
    check("help: the top-level help is short enough to read", len(lines) < 40,
          "%d lines" % len(lines))
    check("help: it shows the flagship example",
          any('SAVE add "health potion" x100' in l for l in lines))
    check("help: it uses a SAVE placeholder, not a real savegame name",
          "burt" not in HELP)

    import subprocess as sp
    r = sp.run([sys.executable, "-c",
                "import sys; sys.path.insert(0, %r); from qg5.cli import main; main(['add','--help'])"
                % PROJ], capture_output=True, text=True)
    check("help: `add --help` shows the command's own options, not the top-level help",
          "--stacked" in r.stdout and "COMMANDS" not in r.stdout)

    code, out, _e = run("find", "potion")
    check("find: reports the potions", code == 0 and "101133" in out)
    code, out, _e = run("find", "--rooms", "arena")
    check("find --rooms: reports the arena rooms", code == 0 and "355" in out)

    cands = sorted(glob.glob(os.path.join(saves, "*.QG5")))
    if not cands:
        return skip("cli: show/ls/set", "no corpus")
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "testsave.QG5")
        shutil.copy2(cands[0], p)
        code, out, _e = run("ls", saves=tmp)
        check("ls: lists the save", code == 0 and "testsave" in out)
        code, out, _e = run("show", "testsave", "--json", saves=tmp)
        check("show --json: parses as JSON with the expected keys",
              code == 0 and set(json.loads(out)) >= {"character", "stats", "inventory", "room"})
        code, out, err = run("set", "testsave", "Strength=500", "gold=5000", saves=tmp)
        s = Save(p)
        check("set: writes the stat and the bank",
              code == 0 and s.stats()[0] == 500
              and struct.unpack_from("<I", s.engine, 1232)[0] == 5000, err.strip())
        check("set: writes both copies of the character sheet",
              struct.unpack_from("<I", s.blob, 0x2DC)[0] == 500)
        code, _o, err = run("set", "testsave", "fBankGateOpen", saves=tmp)
        check("set: a bare flag name sets the flag",
              code == 0 and any(n == "fBankGateOpen" for _i, n in names.flag_bits(Save(p).engine)))
        code, _o, err = run("belt", "testsave", "3", "blackjack", saves=tmp)
        check("belt: puts the item on the slot", code == 0 and Save(p).belt[3] == 101159,
              err.strip())
        code, out, err = run("remove", "testsave", "rock", "--from", "all", saves=tmp)
        check("remove --from all: clears every container",
              code in (0, 1) and inv.count_of(Save(p), 101197, None) == 0, err.strip())


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saves", default=os.path.join(REPO, "Games", "Quest for Glory 5",
                                                    "Saved Games"))
    a = ap.parse_args()

    print("qg5-save-editor tests")
    print("\n1. the format move")
    test_roundtrip(a.saves)
    print("\n2. the shim over validate/qg5save.py")
    test_shim()
    print("\n3. the baked tables")
    test_tables()
    print("\n4. adding items")
    test_add(a.saves)
    print("\n5. safety")
    test_dry_run_and_undo(a.saves)
    test_refuses_bad_save(a.saves)
    print("\n6. name resolution")
    test_resolution()
    print("\n7. warp")
    test_warp(a.saves)
    print("\n8. the CLI surface")
    test_cli_surface(a.saves)
    print("\n9. argument order")
    test_argument_order(a.saves)
    print("\n10. stat ceilings")
    test_stat_ceilings(a.saves)

    print("\n%d passed, %d failed, %d skipped" % (len(PASS), len(FAIL), len(SKIP)))
    if FAIL:
        print("failed: " + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
