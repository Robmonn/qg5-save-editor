"""The command line.

Two deliberate design choices, both in service of the same goal --
that someone who has never read this repository can drive the tool from `--help` alone:

  * The top-level help is hand-written and short, rather than dumping a whole module docstring,
    because that is right for a research probe whose docstring IS its specification, and wrong
    for a tool whose first screen has to be scannable.  Per-command `--help` carries the detail.
  * Names, not numbers, everywhere.  Every id argument goes through `resolve.lookup`, so a miss
    produces a list of candidates instead of a traceback.  See `resolve.py`.

Safety, since this writes to files the game reads:

  * edits are in place, and the previous contents are kept as `SAVE.QG5.bak` (an existing backup
    rotates to `.bak.1` rather than being overwritten), so `edit SAVE undo` is always available;
  * a save is parsed and re-serialised before anything is changed, and refused if the round trip
    is not byte-identical - an incomplete parse would silently drop the bytes it did not model;
  * after writing, the file is re-read and the change confirmed, and the backup is restored if
    the confirmation fails.  The tool reports what actually happened, not what it intended.

Two top-level branches: `new` creates a save, `edit` changes an existing one -- `qg5save new ...`
or `qg5save edit ...`, always spelled out, never inferred from a bare verb.  `edit`'s own verb
(add/remove/set/belt/equip/warp/undo) nests one level inside it, via a second `add_subparsers` on
the `edit` sub-parser, so `qg5save edit SAVE add ...` parses as edit -> save -> add -> its own args
-- all levels share one `argparse.Namespace`, so `cmd_add` etc. read `a.save`/`a.saves` exactly as
before and never need to know they are nested.
"""
import os, sys, re, shutil, argparse, struct, collections, pkgutil

from . import names, inventory as inv, report, resolve
from .format import (Save, STAT_NAMES, EQUIP_SLOTS, ENGINE_GOLD, ENGINE_DAY, ENGINE_CLOCK,
                     SPELL_MAX, STAT_CEILING_SPECIAL, stat_ceiling, SCALE_NORMAL,
                     CLASS_TABLE, class_name)
from .resolve import ResolveError

#: The character models the game's own move-set data supports playably, baked from the clip count
#: (`names.PLAYABLE`: a full 100-clip bank, which only 10 Hero, 20 Elsa and 25 Magnum have). Elsa's
#: first 24 clips mirror the Hero's one-for-one, so she walks, runs, fights and blocks correctly
#: and can additionally fire a bow the Hero has no animation for; Magnum's table was never
#: finished to match and is missing moves (e.g. BLOCK03) that the other two carry, so he plays the
#: wrong animation for almost everything past the basics (docs/FACTS.md, "Elsa and Magnum were
#: meant to be playable...").  Every other model id is an NPC/monster mesh with no player-control
#: animation set at all, so `new ... as X` only offers these three.
PLAYABLE = names.PLAYABLE

HELP = """qg5save - Quest for Glory V savegame editor

USAGE
  qg5save new  SAVE [set FIELD=N ...] create a save, as the Hero      [set: same fields as below]
  qg5save edit SAVE <verb> [options]  change an existing save
  qg5save show SAVE                   show it                      [--json]

EDIT VERBS  (qg5save edit SAVE <verb> ...)
  add    ITEM [xN]        add an item, by name or id
  remove ITEM             remove an item
  set    FIELD=N          a stat, spell, flag, bank, purse, model, class, rite, time or name
  belt   SLOT ITEM        put an item on quick-use slot 0-8
  equip  SLOT ITEM        sword | shield | armour | helmet | amulet
  warp   ROOM             move the hero to another room, in bounds
  undo                    restore the .bak this tool wrote

OTHER
  ls                      list savegames
  find   TEXT             look up an item, flag, room or spell name

EXAMPLES
  qg5save new newguy                          # a fresh save, not built from any existing one
  qg5save new newguy set model=Elsa Strength=500  # ...same, but playing as Elsa and set up already
  qg5save edit newguy add "health potion" x100
  qg5save edit newguy add 101133 x5 --to "hydra chest"
  qg5save edit newguy set Strength=500 bank=5000
  qg5save edit newguy set fBankGateOpen
  qg5save edit newguy set rite=5              # jump the story to In Rite Five, the team's own preset
  qg5save edit newguy set name=Valeria        # renaming is a separate, ordinary edit
  qg5save show newguy                         # or `newguy show` -- SAVE may go either side
  qg5save ls                                  # the savegame names to use for SAVE
  qg5save find potion                         # the item, flag and room names to use

Edits SAVE in place and keeps SAVE.QG5.bak. Use --dry-run to preview.
Saves from the 1999 Sifnos demo number their flags one higher from bit 6: they are detected by
location (a qfg5demo-1999-01-15 install); elsewhere pass --build demo1999.
`qg5save edit SAVE <verb> --help` for one verb's full options."""


#: The install layout to look for when nothing points at one explicitly.
_SAVES_UNDER = os.path.join("Games", "Quest for Glory 5", "Saved Games")


def _walk_up(start):
    """Yield `start` and every directory above it."""
    d = os.path.abspath(start)
    while True:
        yield d
        parent = os.path.dirname(d)
        if parent == d:
            return
        d = parent


def default_saves():
    """Where the game keeps savegames.

    $QFG5_SAVES wins, then $QFG5_DATA, then a search upward from the working directory and from
    the binary itself for `Games/Quest for Glory 5/Saved Games`.

    The search matters because the shipped build is a zipapp: `__file__` inside one points at a
    path *within* the archive, so deriving the repository root by counting `dirname`s off it is
    wrong by exactly the depth of the archive - and would be meaningless anyway once the binary
    is copied somewhere else, which is the point of shipping a single file.
    """
    if os.environ.get("QFG5_SAVES"):
        return os.environ["QFG5_SAVES"]
    if os.environ.get("QFG5_DATA"):
        return os.path.join(os.environ["QFG5_DATA"], "Saved Games")

    starts = [os.getcwd()]
    exe = os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0] else __file__)
    starts.append(os.path.dirname(exe))
    for start in starts:
        for d in _walk_up(start):
            cand = os.path.join(d, _SAVES_UNDER)
            if os.path.isdir(cand):
                return cand
    return os.path.join(os.getcwd(), _SAVES_UNDER)


# --- opening, writing, verifying ---------------------------------------------------------------

def open_save(a):
    path = resolve.save_path(a.save, a.saves)
    s = Save(path)
    if s.to_bytes() != s.data:
        raise ResolveError(
            "%s does not survive a parse/rewrite unchanged, so this tool will not edit it.\n"
            "  Some of its bytes are not modelled and an edit would drop them." % os.path.basename(path))
    return s, path


def backup(path):
    """Keep the pre-edit contents as .bak, rotating any existing one rather than losing it."""
    bak = path + ".bak"
    if os.path.exists(bak):
        n = 1
        while os.path.exists("%s.%d" % (bak, n)):
            n += 1
        os.rename(bak, "%s.%d" % (bak, n))
    shutil.copy2(path, bak)
    return bak


def commit(s, path, a, lines, verify=None):
    """Write, then prove it. `verify(Save)` returns None on success or a message on failure."""
    for line in lines:
        print(line)
    if a.dry_run:
        print("  --dry-run: nothing written")
        return 0

    out = getattr(a, "output", None)
    if out:
        s.write(out)
        bak = None
        target = out
    else:
        # `new` writes a path that may not exist yet -- nothing to back up in that case.
        bak = backup(path) if os.path.exists(path) else None
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        s.write(path)
        target = path

    try:
        check = Save(target)
    except Exception as e:                             # noqa: BLE001
        check, problem = None, "the written file does not parse: %s" % e
    else:
        problem = verify(check) if verify else None

    if problem:
        if bak:
            shutil.copy2(bak, path)
            print("  FAILED: %s\n  restored %s from %s" % (problem, os.path.basename(path),
                                                           os.path.basename(bak)), file=sys.stderr)
        else:
            print("  FAILED: %s" % problem, file=sys.stderr)
        return 1

    print("  wrote %s (%d bytes)%s" % (os.path.basename(target), os.path.getsize(target),
                                       "   backup: %s" % os.path.basename(bak) if bak else ""))
    return 0


# --- helpers -----------------------------------------------------------------------------------

def item_id(text):
    return resolve.lookup(text, names.ITEMS, "item", "qg5save find %s" % str(text).split()[0])


def place_id(text):
    if text is None:
        return 0
    return resolve.lookup(text, names.PLACES, "container", "qg5save find --containers ''")


def parse_count(words, explicit):
    """Pull a trailing "x100" or "100" off the words, so `SAVE add health potion x100` works
    unquoted -- which is how a person, and a language model, actually types it."""
    if words and re.fullmatch(r"[xX]?\d+", words[-1]) and len(words) > 1:
        return " ".join(words[:-1]), int(words[-1].lstrip("xX"))
    return " ".join(words), (explicit if explicit is not None else 1)


def check_count(n, force):
    if n > inv.SANE_COUNT and not force:
        raise ResolveError(
            "%d is a lot - the engine itself never writes a row above %d (its merge clamps there,\n"
            "  SOLVED-GAMEPLAY.md 2.83e), and what it does with a bigger one on load is untested.\n"
            "  Use --force if you meant it." % (n, inv.ENGINE_MAX))
    if n > inv.ENGINE_MAX:
        print("warning: %d is above the engine's own ceiling of %d - Inventory::add clamps a merged\n"
              "  row there (SOLVED-GAMEPLAY.md 2.83e), so this count may not survive a load."
              % (n, inv.ENGINE_MAX), file=sys.stderr)


# --- commands ----------------------------------------------------------------------------------

def cmd_ls(a):
    import glob
    found = sorted(glob.glob(os.path.join(a.saves, "*.QG5")))
    if not found:
        print("no savegames in %s" % a.saves, file=sys.stderr)
        return 1
    print("%d savegames in %s" % (len(found), a.saves))
    for p in found:
        try:
            s = Save(p)
            d = report.summary(s)
            print("  %-40s %s the %s, day %d, %s"
                  % (os.path.basename(p)[:-4], d["character"] or "?", d["class"], d["day"],
                     d["room"]["name"]))
        except Exception:                              # noqa: BLE001
            print("  %-40s (unreadable)" % os.path.basename(p)[:-4])
    return 0


def cmd_show(a):
    s, _ = open_save(a)
    print(report.as_json(s) if a.json else report.render(s, a.verbose))
    return 0


def cmd_add(a):
    s, path = open_save(a)
    text, count = parse_count(a.item, a.count)
    sid = item_id(text)
    check_count(count, a.force)
    place = place_id(a.to)
    mode = inv.STACKED if a.stacked else inv.SEPARATE if a.separate else inv.AUTO

    before_records, before_held = len(s.items), inv.count_of(s, sid, place)
    n, each, why = inv.add(s, sid, count, place, mode)
    lines = ["%s  ->  %d x %s (%d) in %s"
             % (os.path.basename(path), count, names.item(sid), sid, names.place(place)),
             "  as %s" % ("one record of %d" % each if n == 1
                          else "%d separate records" % n),
             "  %s" % why,
             "  inventory %d -> %d records, holding %d -> %d"
             % (before_records, len(s.items), before_held, before_held + count)]

    def verify(chk):
        got = inv.count_of(chk, sid, place)
        if got != before_held + count:
            return "expected %d %s, the written save has %d" % (before_held + count,
                                                                names.item(sid), got)
        return None
    return commit(s, path, a, lines, verify)


def cmd_remove(a):
    s, path = open_save(a)
    sid = item_id(" ".join(a.item))
    place = None if (a.frm or "").lower() == "all" else place_id(a.frm)
    held = inv.count_of(s, sid, place)
    if not held:
        where = "any container" if place is None else names.place(place)
        print("%s holds no %s in %s" % (os.path.basename(path), names.item(sid), where),
              file=sys.stderr)
        return 1
    n = inv.remove(s, sid, place)
    lines = ["%s  ->  removed %d %s record%s (%d held) from %s"
             % (os.path.basename(path), n, names.item(sid), "" if n == 1 else "s", held,
                "every container" if place is None else names.place(place))]
    return commit(s, path, a, lines,
                  lambda chk: None if inv.count_of(chk, sid, place) == 0 else "items remain")


def resolve_field(text):
    """-> (kind, key).  Specials first, then stats, spells, flags -- most specific wins."""
    low = text.strip().lower()
    if low in ("bank",):
        return "bank", None
    if low in ("purse", "coin", "money"):
        return "purse", None
    if low in ("name", "character"):
        return "name", None
    if low in ("model", "appearance"):
        return "model", None
    if low in ("scale", "size", "height"):
        return "scale", None
    if low in ("class", "job"):
        return "class", None
    if low in ("day",):
        return "day", None
    if low in ("time", "clock", "hour"):
        return "time", None
    if low in ("score", "deeds", "puzzle points", "puzzlepoints"):
        return "score", None
    if low in ("xp", "experience", "experience points", "experiencepoints"):
        return "xp", None
    if low in ("rite", "rites", "chapter"):
        return "rite", None
    stats = {i: n for i, n in enumerate(STAT_NAMES)}
    try:
        return "stat", STAT_NAMES[resolve.lookup(text, stats, "stat")]
    except ResolveError:
        pass
    spells = {i: names.ITEMS[i] for i in names.SPELL_IDS}
    try:
        return "spell", names.ITEMS[resolve.lookup(text, spells, "spell")]
    except ResolveError:
        pass
    flags = {i: n for i, n in enumerate(names.FLAGS)}
    return "flag", resolve.lookup(
        text, flags, "field",
        "qg5save find %s   (fields are the 16 stats, 29 spells, 727 flags, "
        "bank, purse, name, model, scale, class, rite, day, time, score, experience)"
        % text.split()[0])


def parse_clock(text):
    """`23:00`, `23`, `11pm` or a bare second count -> seconds past midnight, 0 <= s < 86400."""
    t = (text or "").strip().lower()
    if not t:
        raise ResolveError("time needs a value, e.g. time=23:00")
    ampm = None
    if t.endswith("am") or t.endswith("pm"):
        ampm, t = t[-2:], t[:-2].strip()
    m = re.match(r"^(\d{1,2})(?::(\d{1,2}))?$", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if ampm:
            if not 1 <= h <= 12:
                raise ResolveError("a 12-hour time needs an hour 1-12, not %r" % text)
            h = (h % 12) + (12 if ampm == "pm" else 0)
        if not (0 <= h < 24 and 0 <= mi < 60):
            raise ResolveError("%r is not a time of day (00:00 to 23:59)" % text)
        return h * 3600 + mi * 60
    if re.match(r"^\d+$", t):
        n = int(t)
        if n >= 86400:
            raise ResolveError("%r is more than a day of seconds" % text)
        return n
    raise ResolveError("time wants HH:MM (or 11pm, or a second count), not %r" % text)


def parse_scale(text):
    """`1`, `2x`, `0.5`, `.5` or `150%` -> a multiplier of normal human size (1.0 = normal)."""
    t = (text or "").strip().lower()
    if not t:
        raise ResolveError("scale needs a value, e.g. scale=1 (normal), scale=2x (double), "
                            "scale=150%")
    pct = t.endswith("%")
    core = t[:-1] if pct else (t[:-1] if t.endswith("x") else t)
    try:
        n = float(core)
    except ValueError:
        raise ResolveError("scale wants a number, optionally with %% or x, not %r" % text)
    if pct:
        n /= 100.0
    if n <= 0:
        raise ResolveError("scale must be positive: %r" % text)
    return n


def parse_class(text):
    """`Fighter`, `Wizard`, `Thief`, `Paladin`, `Classless`, or a `+`-joined combination of the
    four (the shape a hacked/multi-class save carries, 2.39b) -> the raw bitmask nibble (0-15)."""
    t = (text or "").strip()
    if not t:
        raise ResolveError("class needs a value, e.g. class=Wizard")
    if t.lower() in ("classless", "none"):
        return 0
    bits = 0
    for part in t.split("+"):
        name = part.strip()
        if not name:
            raise ResolveError("%r is not a class -- Fighter, Wizard, Thief, Paladin or "
                               "Classless" % text)
        bits |= resolve.lookup(name, CLASS_TABLE, "class")
    return bits


#: The eight Rite states, as `set rite=` accepts them: by number (0-7, where 0 is Before Rite One
#: and 5 is In Rite Five) or by any unambiguous part of the name.
RITE_TABLE = {k: n for k, (n, _ids) in enumerate(names.RITES)}


def parse_rite(text):
    """`5`, `In Rite Five`, `five`, `before` -> the Rite state's index 0-7."""
    t = (text or "").strip()
    if not t:
        raise ResolveError("rite needs a value, e.g. rite=5   (0-7, or a name like 'In Rite Five')")
    if t.isdigit():
        if int(t) in RITE_TABLE:
            return int(t)
        raise ResolveError("rite=%s is not a Rite state - they are 0-7, where 0 is %s and 7 is %s"
                           % (t, RITE_TABLE[0], RITE_TABLE[7]))
    return resolve.lookup(t, RITE_TABLE, "Rite state")


def apply_set(s, assignments):
    """Apply FIELD=VALUE specs to an already-open `s`. Shared by `set` and `new`'s trailing
    assignments, so a fresh save can be built and populated in one call.  -> (lines, checks)."""
    lines, checks = [], []
    # A class goes first whatever order it was typed in: `rite=` writes that class's preset.
    parsed = [(spec, resolve_field(spec.partition("=")[0])) for spec in assignments]
    parsed.sort(key=lambda p: p[1][0] != "class")
    for spec, (kind, key) in parsed:
        value = spec.partition("=")[2]

        if kind == "flag":
            on = value.strip().lower() not in ("0", "off", "false", "no")
            s.set_flag(names.FLAGS[key], on)
            lines.append("  flag %s (bit %d) %s" % (names.FLAGS[key], key, "set" if on else "cleared"))
        elif kind == "stat":
            if not value:
                raise ResolveError("%s needs a value, e.g. %s=500" % (key, key))
            n = int(value)
            s.set_stat(key, n)
            lines.append("  %s = %d" % (key, n))
            # The engine accepts a higher number on load and then re-derives it downward during
            # play, so a silent write here looks fine until the first fight.  Say it up front.
            ceiling = stat_ceiling(s.char_class(), key)
            if n > ceiling:
                why = ("%s is a %s's specialisation" % (key, s.char_class())
                       if ceiling == STAT_CEILING_SPECIAL else "500 is the general ceiling")
                lines.append("    note: practice tops %s out at %d for a %s (%s)."
                             % (key, ceiling, s.char_class(), why))
                lines.append("    A stat above its ceiling has been seen to snap back to it on "
                             "the first attack (2.39g/h);")
                lines.append("    written as asked, but do not expect %d to survive a fight." % n)
            checks.append("stat")
        elif kind == "spell":
            if not value:
                raise ResolveError("%s needs a value, e.g. '%s'=200" % (key, key))
            n = int(value)
            s.set_spell(key, n)
            lines.append("  %s = %d   (and its inventory record kept in step)" % (key, n))
            if n > SPELL_MAX:
                lines.append("    note: the engine's spell clamp is intact in this exe, so a "
                             "level above %d is knocked back on load (2.39d)" % SPELL_MAX)
        elif kind == "bank":
            s.set_gold(int(value)); lines.append("  bank = %s" % value)
        elif kind == "purse":
            s.set_purse(int(value)); lines.append("  purse = %s" % value)
        elif kind == "name":
            model = struct.unpack_from("<I", s.hero, 76)[0]
            s.set_character(value, model); lines.append("  character name = %s" % value)
        elif kind == "model":
            mid = resolve.lookup(value, names.CHARS, "model")
            nm = s.hero[16:32].split(b"\0")[0].decode("latin1", "replace")
            s.set_character(nm, mid)
            lines.append("  model = %d (%s)" % (mid, names.CHARS.get(mid, "?")))
            if mid == 25:
                lines.append("    note: Magnum's animation table was never finished to match the "
                             "Hero's -- he plays the")
                lines.append("    wrong animation for almost everything past the basics "
                             "(FACTS.md, \"Elsa and Magnum...\")")
            elif mid not in PLAYABLE:
                who = list(PLAYABLE.values())
                lines.append("    note: %s has no player-control animation set at all -- only "
                             "%s and %s do" % (names.CHARS.get(mid, "?"), ", ".join(who[:-1]), who[-1]))
        elif kind == "scale":
            mult = parse_scale(value)
            s.set_scale(mult * SCALE_NORMAL)
            lines.append("  scale = %gx   (normal human size)" % mult)
        elif kind == "class":
            bits = parse_class(value)
            s.set_class(bits)
            lines.append("  class = %s (nibble %d)" % (class_name(bits), bits))
            if bits not in (1, 2, 4, 8):
                lines.append("    note: %s isn't one of the four single-bit classes -- the "
                             "engine's own class dispatch"
                             % ("Classless" if bits == 0 else "that combination"))
                lines.append("    (2.39b) only cleanly recognises Fighter/Wizard/Thief/Paladin "
                             "alone")
            if bits & 8:
                lines.append("    note: Paladins have a live Honor floor of 345 in this exe "
                             "(2.39b)")
            lines.append("    note: the class-specific stat/spell floors run on an in-game "
                         "character-change event,")
            lines.append("    not on load (2.39d) -- set stats/spells directly if you want them "
                         "raised too, and treat")
            lines.append("    any inventory class-restriction as unverified in the running game.")
        elif kind == "score":
            if not value:
                raise ResolveError("score needs a value, e.g. score=1000")
            n = int(value)
            s.set_score(n)
            lines.append("  score = %d   (the Deeds journal's Score / \"Puzzle Points\")" % n)
            if n > 1000:
                lines.append("    note: the journal screen's own display caps at 1000 (2.104a) "
                             "-- written as asked, but it")
                lines.append("    cannot be *seen* to exceed that on the journal page.")
        elif kind == "xp":
            if not value:
                raise ResolveError("experience needs a value, e.g. experience=5000")
            n = int(value)
            s.set_xp(n)
            lines.append("  experience = %d   (lifetime accumulator, the journal's \"Experience "
                         "Points\")" % n)
        elif kind == "rite":
            k = parse_rite(value)
            name, who = names.RITES[k][0], s.rite_classes()
            ids = names.rite_flags(k, who)
            on, off, same = s.set_rite(k)
            lines.append("  rite = %d (%s)   %d flag(s) set, %d cleared, %d already right"
                         % (k, name, on, off, same))
            lines.append("    This is the developers' own %s preset - the flags the cheat "
                         "console's own Rite button" % "+".join(who))
            lines.append("    would have written (SOLVED-GAMEPLAY-ENGINE.md 2.118c). The engine "
                         "stores no Rite number; the")
            lines.append("    Rite *is* the flag state, which is why this is %d flags and not one "
                         "field." % len(ids))
            lines.append("    Every fRite*/pfRite* flag now matches the preset exactly, so going "
                         "backwards works;")
            lines.append("    every other flag in it is turned on, and nothing else is turned "
                         "off - so a save keeps")
            lines.append("    side content this preset does not mention.")
            lines.append("    note: the presets are *maximal* - everything available up to that "
                         "point done, optional")
            lines.append("    puzzle flags included - so this is further along than a player "
                         "reaching that Rite normally is.")
            lines.append("    It does not move the hero: `warp` separately if the room you are "
                         "in belongs to an earlier Rite.")
        elif kind == "day":
            struct.pack_into("<I", s.engine, ENGINE_DAY, int(value))
            lines.append("  day = %s" % value)
        elif kind == "time":
            secs = parse_clock(value)
            struct.pack_into("<d", s.engine, ENGINE_CLOCK, float(secs))
            lines.append("  time = %02d:%02d   (clock = %g seconds past midnight)"
                         % (secs // 3600, secs % 3600 // 60, float(secs)))
            lines.append("    note: checked in game (2026-11-24, Town Square at 23:00, stock and rebuilt "
                         "room alike): the")
            lines.append("    room's night sounds play, but the palette stays daytime -- this does "
                         "not make a room dark.")

    return lines, checks


def cmd_set(a):
    s, path = open_save(a)
    lines = [os.path.basename(path) + "  ->"]
    field_lines, checks = apply_set(s, a.assignment)
    lines += field_lines
    if "stat" in checks and not a.no_heal:
        lines.append("  (health, stamina and mana refilled to match the new stats; --no-heal to"
                     " leave them)")
    if a.no_heal:
        lines.append("  --no-heal: derived maxima updated, current values left alone")
    return commit(s, path, a, lines)


def cmd_belt(a):
    s, path = open_save(a)
    slot = int(a.slot)
    if not 0 <= slot <= 8:
        raise ResolveError("belt slots are 0-8, not %d" % slot)
    sid = 0 if " ".join(a.item).lower() in ("none", "clear", "-", "0") else item_id(" ".join(a.item))
    s.set_belt(slot, sid)
    return commit(s, path, a,
                  ["%s  ->  belt slot %d = %s" % (os.path.basename(path), slot, names.item(sid))],
                  lambda chk: None if chk.belt[slot] == sid else "belt slot did not take")


def cmd_equip(a):
    s, path = open_save(a)
    slots = {i: n for i, n in enumerate(EQUIP_SLOTS)}
    k = resolve.lookup(a.slot, slots, "equipment slot")
    sid = 0 if " ".join(a.item).lower() in ("none", "clear", "-", "0") else item_id(" ".join(a.item))
    s.equipped[k] = sid
    lines = ["%s  ->  %s = %s" % (os.path.basename(path), EQUIP_SLOTS[k], names.item(sid))]
    if sid and not any(b == sid for b in s.belt):
        lines.append("  note: it is not on the belt, and an item that is only equipped may not be"
                     " selectable in play")
    return commit(s, path, a, lines,
                  lambda chk: None if chk.equipped[k] == sid else "equipment slot did not take")


# The combat encounter maps.  **Empty** -- all seven are built now, and the set is kept only for
# the history, which is the most instructive thing in this file (SOLVED-GAMEPLAY.md 2.93).
#
# It began as all seven geometry rooms, on two loads and five guesses.  Nineteen more loads later:
#
#   inland 700-703   a save never names these at all -- it names the *logical* room 704-707, which
#                    ships no geometry and borrows one.  Their trailer is 4 bytes with no handles,
#                    so a warp into one needs nothing built, and all four always loaded.  They were
#                    refused for a year on family resemblance alone.
#   shore 760-762    a save names the geometry room DIRECTLY, and its trailer is 64 bytes = a
#                    16-slot u32 handle array of the object ids of the monsters in the room, zero
#                    in every byte past the handles.  A built save carrying someone else's trailer
#                    names objects it does not contain -- 2.92c's dangling handle, four at a time
#                    instead of one -- which is the whole of what "the combat maps crash" ever was.
#
# `install_room_entry` builds all three shore rooms.  760 and 761 have templates scanned out of
# real encounters; 762 has never had one occur, and gets an **empty** 64-byte trailer, which is
# measured rather than assumed: `CM13_762_empty` loads and plays normally.
#
# What must NOT be done is borrow a neighbour's roster into a room it was not authored for.  That
# is measured too, and it is worse than useless: `CM14_762_dragonlings` (761's pair, fresh ids,
# consistent handles) loads, but the Dragonlings fly vertically out through the sky and never
# return and the hero's movement speed goes wildly wrong; `CM15_762_bearmen` (760's four) crashes
# outright.  The monster records are room-specific.  If a 762 encounter is ever captured,
# `gen_qg5save_data.py` will scan it and this room stops being the empty-roster case.
COMBAT_MAPS = set()

# Rooms `warp` refuses, with the reason.  Room 795 Underwater Shoreline is the one member
# (2026-10-31, SOLVED-GAMEPLAY-EDITING.md 2.93h): its DLL restores three monster groups from a
# 164-byte saved span that `install_room_entry` has no template for, so a warped save hands it
# the previous room's trailer as group counts and the stock Room795 setup writes past the end of
# memory on load (0x100025BA).  An empty 164-byte span would probably load, as 762's empty roster
# does (2.93f), but that is untested; until it is, refuse.  Room 200 Town Square was a member
# once, and the reason it crashed is now known and fixed rather than avoided (2.92c).
#
# The history is worth keeping, because it is a trap any future refusal should be tested against.
# Room 200 is an ordinary walkable city room with its own ROM, RGD and DLL, and eight rounds of
# testing said it was cursed: warping in crashed from two different source saves, on placement 0
# and on its real HUD-verified door (placement 39), with the real 92-byte trailer copied in
# byte-for-byte, with every `fRite*` flag forced on, and with the live-room marker relocated.  The
# cause was none of those.  Room 200's trailer holds an **object handle** at offset 24 - the id of
# the `Guard` its DLL spawns - and a save that names an object it does not contain crashes on
# load.  `Save.install_room_entry` now writes the trailer and the object together, so the room
# needs no refusal.  Measured, one variable at a time:
#
#   guard record id 572, trailer names 572   ->  LOADS
#   same record  id 571, trailer names 572   ->  crash
#   same record  id 571, trailer names 571   ->  LOADS      <- what the editor now writes
#   guard at 572, trailer names 999          ->  crash
#
# The corpus had said "no savegame names room 200" (0 of 91, against 31 in its three neighbours),
# which read as evidence the room was unenterable.  It was not: it is a hub nobody happens to save
# in, and the absence proved nothing.  Weigh a corpus absence accordingly next time.
UNENTERABLE = {
    795: "its DLL restores three monster groups from saved data that warp cannot write, and\n"
         "  reads the previous room's leftovers as counts: it crashes on load (2.93h).  Enter\n"
         "  the Underwater Shoreline in game, from a sea encounter, instead",
}


def cmd_warp(a):
    s, path = open_save(a)
    # The exe's room table has 132 entries and its *name* table only 116, so a real room can have
    # no name -- 765-767, the shoreline rooms that borrow another's geometry, are the case that
    # matters.  Engine saves name 766 and 767 with their own monster rosters (2.93g), so the
    # resolver's generic "no room has id 766" would be flatly untrue.  Say what is actually wrong.
    if str(a.room).strip().isdigit():
        rid = int(str(a.room).strip())
        if rid not in names.ROOMS and names.slot(rid) is not None:
            raise ResolveError(
                "room %d exists -- the engine's room table has a slot for it -- but it is unnamed\n"
                "  and ships no files of its own, so it borrows another room's geometry and has no\n"
                "  arrival point to place the hero on.  Savegames DO name these: 766 and 767 have\n"
                "  been captured from real shore encounters.  They just cannot be warped into."
                % rid)
    room = resolve.lookup(a.room, names.ROOMS, "room", "qg5save find --rooms silmaria")
    # The name table and the room table disagree in both directions, so being named is not proof a
    # room exists.  707 "Combat Inland North" and 900 "Map" are in the exe's name table but have no
    # slot in its u16[133] room table, which is the authority -- the engine linear-scans that and
    # throws QG::BadRoomNumber on a miss (2.46).  A save naming one would not merely be odd, it
    # would be unloadable, so this outranks the missing-RGD message below.
    if names.slot(room) is None:
        raise ResolveError(
            "room %d (%s) is named in the exe's name table but has no slot in its room table,\n"
            "  which is the authority on which rooms exist.  The engine linear-scans that table\n"
            "  and throws QG::BadRoomNumber when it misses, so a save naming this room could not\n"
            "  be loaded at all.  It is a name for a room that was never finished."
            % (room, names.room(room)))
    if names.placement(room) is None:
        raise ResolveError("room %d (%s) ships no RGD, so it has no arrival point and the hero\n"
                           "  cannot be safely placed there" % (room, names.room(room)))
    if room in UNENTERABLE:
        raise ResolveError("room %d (%s) cannot be warped into: %s"
                           % (room, names.room(room), UNENTERABLE[room]))
    v, ang, reg = s.warp(room)
    lines = ["%s  ->  %s (room %d)" % (os.path.basename(path), names.room(room), room),
             "  at (%.2f, %.2f, %.2f) facing %.3f rad, region %d" % (v[0], v[1], v[2], ang, reg),
             "  entry point 0, where the game itself lands you (as the cheat picker does)",
             "  note: warp writes no saved state for this room, so its first load runs the room's",
             "  restore path without it: props, doors and characters can be wrong, and talking or",
             "  interacting can crash (2.32ec).  For a playtest, warp to a neighbouring room and",
             "  walk in."]
    if s.installed == []:
        lines.append("  wrote this room's own trailer, an empty 16-slot monster roster -- no shore")
        lines.append("  encounter has ever been captured here, and an empty one loads (2.93f)")
    elif s.installed:
        by_name = collections.OrderedDict()
        for who, oid in s.installed:
            by_name.setdefault(who, []).append(oid)
        what = ", ".join("%d x %s as object%s %s" % (len(ids), who, "" if len(ids) == 1 else "s",
                                                    "-".join(str(i) for i in ids))
                         for who, ids in by_name.items())
        lines.append("  rebuilt this room's entry state: %s," % what)
        lines.append("  and the trailer handles that name them -- without those the engine")
        lines.append("  crashes on load (2.92c, 2.93)")
    return commit(s, path, a, lines,
                  lambda chk: None if chk.room == room else "room id did not take")


def cmd_find(a):
    text = " ".join(a.text)
    tables = []
    if a.items or not (a.flags or a.rooms or a.containers):
        tables.append(("item", names.ITEMS))
    if a.flags:
        tables.append(("flag", {i: n for i, n in enumerate(names.FLAGS)}))
    if a.rooms:
        tables.append(("room", names.ROOMS))
    if a.containers:
        tables.append(("container", names.PLACES))
    if not (a.flags or a.rooms or a.containers or a.items):
        tables += [("flag", {i: n for i, n in enumerate(names.FLAGS)}),
                   ("room", names.ROOMS), ("container", names.PLACES),
                   ("Rite state", RITE_TABLE)]
    total = 0
    for kind, table in tables:
        hits = resolve.search(text, table)
        if not hits:
            continue
        total += len(hits)
        print("%ss matching '%s'" % (kind.capitalize(), text))
        for k, v in hits:
            print("  %-8s %s" % (k, v))
        print()
    if not total:
        print("nothing matches '%s'" % text, file=sys.stderr)
        return 1
    return 0


def _blank_save():
    """The starting point for `new`: a Thief, standing on Nob Hill right after the Erasmus' House
    scene, at the very start of the game.  Bundled as package data (like the name tables) so it
    ships inside the zipapp and `new` works on a machine that has never had the game installed.

    `Save` only reads from a path, so the bundled bytes go through a throwaway temp file rather
    than a second code path for "load from memory" that nothing else would use.
    """
    data = pkgutil.get_data("qg5", "data/Blank_Save.QG5")
    if not data:
        raise ResolveError("no blank-save template is bundled with this build")
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".QG5")
    try:
        os.write(fd, data)
        os.close(fd)
        return Save(tmp)
    finally:
        os.remove(tmp)


def cmd_new(a):
    path = getattr(a, "output", None) or resolve.new_save_path(a.save, a.saves)
    s = _blank_save()
    lines = ["%s  ->  new save from the blank template (Thief, Nob Hill, right after Erasmus'"
             % os.path.basename(path),
             "  House, at the very start of the game)"]
    if os.path.exists(path):
        lines.append("  overwriting the existing save (kept as .bak, same as any other edit)")

    if a.assignment:
        field_lines, checks = apply_set(s, a.assignment)
        lines += field_lines
        if "stat" in checks and not a.no_heal:
            lines.append("  (health, stamina and mana refilled to match the new stats; "
                         "--no-heal to leave them)")
        if a.no_heal:
            lines.append("  --no-heal: derived maxima updated, current values left alone")
    return commit(s, path, a, lines)


def cmd_undo(a):
    path = resolve.save_path(a.save, a.saves)
    bak = path + ".bak"
    if not os.path.exists(bak):
        print("no backup at %s - nothing to undo" % os.path.basename(bak), file=sys.stderr)
        return 1
    shutil.copy2(bak, path)
    print("restored %s from %s (%d bytes)"
          % (os.path.basename(path), os.path.basename(bak), os.path.getsize(path)))
    return 0


# --- wiring ------------------------------------------------------------------------------------

class Parser(argparse.ArgumentParser):
    def format_help(self):
        return HELP + "\n"


def add_common(p, save=True, override=False):
    """override=True gives --saves/--dry-run/-o each a SUPPRESS default instead of a real one, so
    this parser's copy is absent from its own parsed namespace unless the user actually typed it
    here -- letting it sit alongside another parser's own add_common() (e.g. `new`'s outer parser
    and its nested `set`) without one's default silently overwriting what the other already read."""
    if save:
        p.add_argument("save", help="savegame name, without .QG5, or a path")
    p.add_argument("--saves", default=argparse.SUPPRESS if override else default_saves(),
                   metavar="DIR", help="where savegames live (default: the game's Saved Games)")
    p.add_argument("--dry-run", action="store_true",
                   default=argparse.SUPPRESS if override else False,
                   help="report the change, write nothing")
    p.add_argument("-o", "--output", metavar="FILE",
                   default=argparse.SUPPRESS if override else None,
                   help="write here instead of editing SAVE in place")
    p.add_argument("--build", choices=("auto",) + names.BUILDS,
                   default=argparse.SUPPRESS if override else "auto",
                   help="flag numbering: retail, or demo1999 (one extra flag at bit 6); "
                        "auto picks demo1999 for a save inside a qfg5demo-1999-01-15 install")


def build_parser():
    ap = Parser(prog="qg5save", add_help=False)
    ap.add_argument("-h", "--help", action="help")
    # parser_class matters: subparsers default to the parent's class, which would give every
    # `qg5save <cmd> --help` the short top-level help instead of that command's own options.
    sub = ap.add_subparsers(dest="cmd", parser_class=argparse.ArgumentParser)

    p = sub.add_parser("ls", help="list savegames")
    p.add_argument("--saves", default=default_saves(), metavar="DIR")
    p.set_defaults(fn=cmd_ls)

    p = sub.add_parser("show", help="print a save")
    add_common(p)
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--verbose", action="store_true", help="every container and every set flag")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("find", help="look up a name")
    p.add_argument("text", nargs="+", metavar="TEXT")
    # find needs no savegame, but accept --saves anyway: it is on every other command, and a
    # caller pasting it here should get results rather than a usage error.
    p.add_argument("--saves", default=None, metavar="DIR", help=argparse.SUPPRESS)
    p.add_argument("--items", action="store_true")
    p.add_argument("--flags", action="store_true")
    p.add_argument("--rooms", action="store_true")
    p.add_argument("--containers", action="store_true")
    p.set_defaults(fn=cmd_find)

    # `new SAVE [set FIELD=VALUE ...]` -- `set` is an optional nested verb, same shape as
    # `edit SAVE set ...`, purely for the two to read the same rather than `new` taking a bare
    # trailing FIELD=VALUE list of its own.  Unlike `edit`'s verbs (below), `--saves`/`--dry-run`/
    # `-o` live on *both* `p` and `p_newset` here, because a plain `new SAVE` with no `set` at all
    # is a normal path with no verb parser to carry them -- so `p` must keep its own copy.
    # `add_common(..., override=True)` on `p_newset` is what keeps that from clobbering: its three
    # flags default to SUPPRESS, so they're simply absent from `set`'s own parsed namespace unless
    # actually typed after `set`, and only then do they overwrite what `p` already read.  That
    # makes the flags legal either before or after `set`, unlike `edit`'s verbs which only take
    # them after.  Unset defaults for `assignment`/`no_heal` live on `p` so a plain `new SAVE`
    # still works; `p_newset`'s own parsed values override them when `set` is used.
    p = sub.add_parser("new", help="create a new save from the blank template")
    add_common(p)
    new_sub = p.add_subparsers(dest="newcmd", parser_class=argparse.ArgumentParser)
    p_newset = new_sub.add_parser("set", help="also set fields on the new save, same as `edit SAVE set`")
    add_common(p_newset, save=False, override=True)
    p_newset.add_argument("assignment", nargs="+", metavar="FIELD=VALUE",
                          help="Strength=500, model=Elsa, bank=5000, ...")
    p_newset.add_argument("--no-heal", action="store_true",
                          help="do not refill health/stamina/mana after a stat change")
    p.set_defaults(fn=cmd_new, assignment=[], no_heal=False)

    # `edit` is itself a dispatcher: `qg5save edit SAVE <verb> ...` consumes SAVE here, then hands
    # the remaining tokens to one of the verb parsers below.  All these parsers -- edit's own and
    # each nested verb's -- write into the *same* argparse.Namespace, so `a.save`/`a.saves` (set
    # here) and e.g. `a.item`/`a.to` (set by `add`, below) are equally visible to cmd_add et al.,
    # which is what lets those functions stay unchanged by this nesting.
    p_edit = sub.add_parser("edit", help="change something in an existing save")
    # Only `save` here, deliberately -- argparse's SubParsersAction parses each verb in a *fresh*
    # namespace and then copies every one of its attributes onto this one (see argparse.py,
    # _SubParsersAction.__call__), which means a --saves/--dry-run/-o defined on *both* this parser
    # and the nested verb parser would have the verb's default silently clobber whatever this
    # parser already read from argv.  So those three live only on the verb parsers below, via
    # `add_common(p, save=False)`, and must be typed after the verb (`edit SAVE add ITEM --saves
    # DIR`), not between SAVE and the verb.
    p_edit.add_argument("save", help="savegame name, without .QG5, or a path")
    edit_sub = p_edit.add_subparsers(dest="editcmd", parser_class=argparse.ArgumentParser)

    p = edit_sub.add_parser("add", help="add an item")
    add_common(p, save=False)
    p.add_argument("item", nargs="+", metavar="ITEM",
                   help='item name or id, optionally followed by a count: "health potion" x100')
    p.add_argument("--count", type=int, help="how many (same as a trailing xN)")
    p.add_argument("--to", metavar="CONTAINER",
                   help="container name or index 0-15 (default: the hero's inventory)")
    p.add_argument("--stacked", action="store_true", help="one record with a count (the default)")
    p.add_argument("--separate", action="store_true",
                   help="one record per copy instead (the engine folds these back together in the "
                        "hero's inventory at its next save; in a chest they survive)")
    p.add_argument("--force", action="store_true", help="allow counts above %d" % inv.SANE_COUNT)
    p.set_defaults(fn=cmd_add)

    p = edit_sub.add_parser("remove", help="remove an item")
    add_common(p, save=False)
    p.add_argument("item", nargs="+", metavar="ITEM")
    p.add_argument("--from", dest="frm", metavar="CONTAINER",
                   help="container name, index, or 'all' (default: the hero's inventory)")
    p.set_defaults(fn=cmd_remove)

    p = edit_sub.add_parser("set", help="set a stat, spell, flag, bank, purse, class, time or name")
    add_common(p, save=False)
    p.add_argument("assignment", nargs="+", metavar="FIELD=VALUE",
                   help="Strength=500, 'Zap Spell'=200, bank=5000, time=23:00, "
                        "fBankGateOpen, fDidTrap=off")
    p.add_argument("--no-heal", action="store_true",
                   help="do not refill health/stamina/mana after a stat change")
    p.set_defaults(fn=cmd_set)

    p = edit_sub.add_parser("belt", help="put an item on a quick-use slot")
    add_common(p, save=False)
    p.add_argument("slot", type=int, metavar="SLOT", help="0-8")
    p.add_argument("item", nargs="+", metavar="ITEM", help="item name or id, or 'none' to clear")
    p.set_defaults(fn=cmd_belt)

    p = edit_sub.add_parser("equip", help="equip an item")
    add_common(p, save=False)
    p.add_argument("slot", metavar="SLOT", help="sword | shield | armour | helmet | amulet")
    p.add_argument("item", nargs="+", metavar="ITEM", help="item name or id, or 'none' to clear")
    p.set_defaults(fn=cmd_equip)

    p = edit_sub.add_parser("warp", help="move the hero to another room")
    add_common(p, save=False)
    p.add_argument("room", metavar="ROOM", help="room name or id")
    p.set_defaults(fn=cmd_warp)

    p = edit_sub.add_parser("undo", help="restore the .bak this tool wrote")
    p.add_argument("--saves", default=default_saves(), metavar="DIR")
    p.set_defaults(fn=cmd_undo)

    return ap


#: Every top-level command name, used to tell a command apart from a savegame name in argv.  Only
#: five: mutating a save now always goes through `edit` (its own verb -- add/remove/set/belt/
#: equip/warp/undo -- is a second, nested level of subparser, not a top-level command any more),
#: so `qg5save add SAVE ...` is refused rather than accepted as a synonym for `qg5save edit SAVE
#: add ...`.  That refusal is deliberate, not an oversight: see cli.py's module docstring.
COMMANDS = ("ls", "show", "find", "new", "edit")


def reorder(argv):
    """Accept `qg5save SAVE edit ...` -- the save first, which is how people say it.

    The subcommand still comes first internally, because that is what argparse subparsers want,
    so this swaps the two.  The command-first spelling keeps working, and neither is ambiguous:
    a savegame name and a subcommand can never be the same word, and `ls`/`find` take no save.
    `edit`'s own verb (add/set/...) is unaffected -- it is consumed by a *nested* subparser after
    `edit SAVE` has already been resolved into the right order by this function.

    A bare save name on its own is no longer inferred as `show` -- `show` is required, same as
    `new` and `edit` -- so a bare `qg5save SAVE` is left alone and argparse refuses it as an
    unrecognised command.
    """
    argv = list(argv)
    if not argv or argv[0].startswith("-") or argv[0] in COMMANDS:
        return argv
    if len(argv) > 1 and argv[1] in COMMANDS:
        argv[0], argv[1] = argv[1], argv[0]
        return argv
    return argv


def main(argv=None):
    ap = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    a = ap.parse_args(reorder(argv))
    if not getattr(a, "fn", None):
        print(HELP)
        return 0
    try:
        build = getattr(a, "build", "auto")
        if build == "auto":
            build = "retail"
            if getattr(a, "save", None) and a.cmd != "new":
                build = names.build_for_path(resolve.save_path(a.save, a.saves))
        names.use_build(build)
        return a.fn(a)
    except ResolveError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    except (ValueError, OSError, struct.error) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
