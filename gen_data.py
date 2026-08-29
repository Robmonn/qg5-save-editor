#!/usr/bin/env python3
"""Bake the name and placement tables the standalone editor ships with.

The editor has to work on a fresh checkout, and on a machine that has never seen the game --
but every table it needs to turn "health potion" into 101133 lives somewhere gitignored:

    tools-and-docs/objects.dat   173 item names          (gitignored)
    tools-and-docs/flags.dat     727 flag names          (gitignored)
    tools-and-docs/places.dat    16 container names      (gitignored)
    tools-and-docs/chars.dat     model-id names          (gitignored)
    data-retail/rgd/*.rgd        room placement arrays   (gitignored)

So this script reads them once, here, on a machine that does have them, and writes two JSON
files into `qg5/data/` that ARE checked in.  `tests/run_tests.py` re-runs this and compares,
so the baked copies cannot drift from their sources without a test failing.

Rooms come from `docs/ROOMS.md` (tracked) rather than the exe, and the item names fall back to
`docs/ITEMS.md` (also tracked) when objects.dat is absent, so a partial regeneration still works.

The stackable set is *derived, not asserted*: it is every item id seen with `amount > 1` in a
savegame the engine itself wrote, with the witness save recorded beside it.  See
`docs/WIP-GAMEPLAY.md` for why that matters -- Health Potion is never above 1 anywhere in the
corpus, which is why the editor writes potions as separate records by default.

Run:  python3 projects/qg5-save-editor/gen_data.py [--saves DIR] [--check]
"""
import os, sys, json, glob, re, struct, fnmatch, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DATA = os.path.join(HERE, "qg5", "data")
sys.path.insert(0, os.path.join(REPO, "validate"))


def load_dat_tables():
    """objects.dat / flags.dat / places.dat / chars.dat, via validate/dat_tables.py."""
    import dat_tables
    return (dict(dat_tables.ITEMS), list(dat_tables.FLAGS),
            dict(dat_tables.PLACES), dict(dat_tables.CHARS))


def items_from_markdown():
    """Fallback: parse the 173-row master table out of docs/ITEMS.md (which IS tracked)."""
    out, path = {}, os.path.join(REPO, "docs", "ITEMS.md")
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^\|\s*(\d{6})\s*\|[^|]*\|[^|]*\|[^|]*\|\s*(.+?)\s*\|\s*$", line)
        if m:
            out[int(m.group(1))] = m.group(2)
    return out


def rooms_from_markdown():
    """room id -> name, from the master table in docs/ROOMS.md."""
    out, path = {}, os.path.join(REPO, "docs", "ROOMS.md")
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^\|\s*(\d{3})\s*\|[^|]*\|\s*(.+?)\s*\|", line)
        if not m:
            continue
        name = re.sub(r"[*_`]", "", m.group(2)).strip()
        if name and not name.startswith("("):          # skip "(reserved -- no resources)"
            out[int(m.group(1))] = name
    return out


def placements_from_rgd(rgd_dir):
    """room id -> [[x, y, z, angle, region], ...], the room's own arrival points (2.14, 2.26e).

    This is what makes `warp` safe: a placement's vector/region/angle is a quad the engine itself
    lands on when you walk through an exit, so writing it into the hero object puts him in bounds.
    Baking it is what frees the editor from needing data-retail/ at runtime.
    """
    import rgd_placements
    out = {}
    for path in sorted(glob.glob(os.path.join(rgd_dir, "*.rgd"))):
        stem = os.path.basename(path)[:-4]
        if not stem.isdigit():
            continue
        try:
            pl = rgd_placements.placements(open(path, "rb").read())
        except Exception:                              # noqa: BLE001 - a bad RGD is not fatal here
            continue
        rows = [[v[0], v[1], v[2], angle, region]
                for _i, region, angle, v in pl if v is not None]
        if rows:
            out[stem] = rows
    return out


def _inventory_of(path):
    """The inventory records of one save, read without importing the package.

    Deliberately standalone: `gen_data.py` writes the tables `qg5.format` needs to import,
    so it cannot import `qg5.format` to do it.  Only the front of the file is needed --
    header, noise, the fixed 1096-byte blob, then `n` records of four u32.
    """
    d = open(path, "rb").read()
    if d[:10] != b"QG5P1.000 " or struct.unpack_from("<H", d, 10)[0] != 0xDE89:
        raise ValueError("not a QG5 save")
    n_items = struct.unpack_from("<H", d, 12)[0] ^ 0xBEAD
    noise   = struct.unpack_from("<H", d, 14)[0] ^ 0xFACE
    off = 22 + noise + 1096
    return [struct.unpack_from("<4I", d, off + 16 * i) for i in range(n_items)]


#: Saves this repository wrote itself.  They must not be evidence for what the *engine* stacks:
#: `burt.QG5` carries a hand-made `Mana Pill x100`, and `make_test_saves.py` wrote `Arrow x99`.
#: Counting those would make the stackable set circular - it would attest our own guesses back
#: to us.  Everything else in `Saved Games/` is engine-written or was supplied with the game.
SELF_WRITTEN = ("TEST*", "test*", "burt*")


def stackable_from_corpus(saves_dir, exclude=SELF_WRITTEN):
    """item id -> [max amount seen, witness save] over saves THIS REPO DID NOT WRITE.

    Derived rather than hand-listed, and every entry names the save it came from, so the claim
    is auditable: if a save ever turns up with a Health Potion stack the engine wrote itself,
    regenerating moves potions into the set and the editor's default changes with the evidence.

    Five items qualify today - Arrow, Mana Pill, Fruit, Flower and Drachma.  Rock is a near miss
    worth knowing about: the corpus has no inventory stack of it, but a *floor* object record
    shows five rocks thrown as one stack of five (SOLVED-GAMEPLAY.md 2.46), so the engine does
    stack rocks somewhere.  It is left out because this sweep only looks at inventory records.
    """
    out = {}
    for path in sorted(glob.glob(os.path.join(saves_dir, "*.QG5"))):
        base = os.path.basename(path)
        if any(fnmatch.fnmatch(base, pat) for pat in exclude):
            continue
        try:
            recs = _inventory_of(path)
        except Exception:                              # noqa: BLE001 - skip unreadable saves
            continue
        for sid, amt, _place, _zap in recs:
            if amt > 1 and (sid not in out or amt > out[sid][0]):
                out[sid] = [amt, base]
    return out


def build(saves_dir, rgd_dir):
    try:
        items, flags, places, chars = load_dat_tables()
        source = "tools-and-docs/*.dat"
    except Exception as e:                             # noqa: BLE001
        print(f"    objects.dat unavailable ({e}); falling back to docs/ITEMS.md", file=sys.stderr)
        items, flags, places, chars = items_from_markdown(), [], {}, {}
        source = "docs/ITEMS.md"

    names = {
        "_source": source,
        "_stackable_excludes": list(SELF_WRITTEN),
        "items":  {str(k): v for k, v in sorted(items.items())},
        "flags":  flags,
        "places": {str(k): v for k, v in sorted(places.items())},
        "chars":  {str(k): v for k, v in sorted(chars.items())},
        "rooms":  {str(k): v for k, v in sorted(rooms_from_markdown().items())},
        "stackable": {str(k): v for k, v in sorted(stackable_from_corpus(saves_dir).items())},
    }
    placements = placements_from_rgd(rgd_dir)
    return names, placements


def write(obj, path, check):
    text = json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if check:
        old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        return "ok" if old == text else "STALE"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return "wrote"


def main():
    import gamepaths
    ap = argparse.ArgumentParser(description="bake qg5/data/*.json from the corpus")
    ap.add_argument("--saves", default=gamepaths.SAVES, help="savegame corpus (for the stack sweep)")
    ap.add_argument("--rgd", default=os.path.join(gamepaths.DATA, "rgd"), help="extracted .rgd dir")
    ap.add_argument("--check", action="store_true", help="compare instead of writing; exit 1 if stale")
    a = ap.parse_args()

    os.makedirs(DATA, exist_ok=True)
    names, placements = build(a.saves, a.rgd)
    r1 = write(names, os.path.join(DATA, "names.json"), a.check)
    r2 = write(placements, os.path.join(DATA, "placements.json"), a.check)

    print(f"  names.json       {r1}   {len(names['items'])} items, {len(names['flags'])} flags, "
          f"{len(names['places'])} containers, {len(names['rooms'])} rooms, "
          f"{len(names['stackable'])} stackable")
    print(f"  placements.json  {r2}   {len(placements)} rooms, "
          f"{sum(len(v) for v in placements.values())} placements")
    if a.check and "STALE" in (r1, r2):
        print("baked tables are stale - rerun without --check", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
