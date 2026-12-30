"""The baked name tables: id <-> name for items, flags, containers, rooms and models.

These tables are generated ahead of time, from the game's own data files, and checked in as
`data/names.json` -- so the editor can name an item on a machine that has never seen the game.

`data/room_entry.json` is the third: the trailer bytes and object records a built save has to
carry for the handful of rooms that need them (room 200 today), so `warp` can rebuild both halves
of a room's entry state together rather than stranding a handle with nothing on the end of it.

`data/placements.json` is baked the same way: it is what lets `warp` put the hero on a real
arrival point without needing the game's extracted room files at runtime. Every row is the room's
entry point 0, which is where the engine itself lands the hero on a room change that names no
other spot -- the cheat picker and a new game both do (WIP-GAMEPLAY-ENGINE.md 2.121f).
"""
import json
import os, pkgutil


def _load(name):
    """Read a bundled table.

    `pkgutil.get_data` rather than `open()` because the shipped build is a zipapp -- a single
    executable zip -- and a plain file read inside one fails.  This works identically from the
    source tree and from `dist/qg5save`.
    """
    return json.loads(pkgutil.get_data("qg5", "data/" + name).decode("utf-8"))


_names = _load("names.json")

#: sprite id -> name, the 101xxx band: items, spells (101500+) and paladin abilities (101600+).
ITEMS = {int(k): v for k, v in _names["items"].items()}

#: flag index -> name; the list index IS the bit index in the 727-bit array at engine_state + 0.
FLAGS = list(_names["flags"])

#: container index 0-15 -> name; 0 is the hero's own inventory.
PLACES = {int(k): v for k, v in _names["places"].items()}

#: model id -> character name, from docs/CHARACTERS.md's master table.
CHARS = {int(k): v for k, v in _names["chars"].items()}

#: model id -> name for the playable models: the ones whose clip bank holds all 100 slots, a
#: player character's move set (CHARACTERS.md's Playable column; 10 Hero, 20 Elsa, 25 Magnum).
#: `.get` only so gen_qg5save_data.py, which imports this package, can bake a table that lacks it.
PLAYABLE = {m: CHARS[m] for m in _names.get("playable", [])}

#: room id -> name.
ROOMS = {int(k): v for k, v in _names["rooms"].items()}

#: room id -> the savegame object slot that room owns (its index in the engine's 133-entry room
#: table).  Slot 1 is room 200 Town Square; slot 0 is a sentinel no room uses.  `warp` needs this
#: to move the live-room marker with the hero -- see `Save.warp` and SOLVED-GAMEPLAY.md 2.92c-i.
SLOTS = {int(k): v for k, v in _names["slots"].items()}

#: The eight Rite states, in order: `[{"name": "In Rite Three", "flags": [flag index, ...]}]`.
#: These are the developers' own presets, lifted out of the dead cheat console in `QfG5.exe`: the
#: console's eight Rite buttons each wrote one complete flag state, and while the code that did it
#: was deleted, the lists were not (SOLVED-GAMEPLAY-ENGINE.md 2.118c).  These eight are the
#: Fighter's; `CLASS_RITES` has every class's, and `rite_flags` is what `Save.set_rite` writes.
RITES = [(r["name"], list(r["flags"])) for r in _names["rites"]]

#: class name -> its own eight lists, as shipped (WIP-GAMEPLAY-ENGINE-2.md 2.186bq).
CLASS_RITES = {c: [list(ids) for ids in rows] for c, rows in _names["class_rites"].items()}

#: The flags that say where in the story a save is - every `fRite*`/`pfRite*` name.  `set_rite`
#: makes these match its preset exactly, and adds (never removes) everything else in the preset.
RITE_FLAGS = {i for i, n in enumerate(FLAGS) if n.startswith(("fRite", "pfRite"))}


def rite_flags(k, classes=("Fighter",)):
    """The flag ids Rite state `k` means for a hero of `classes` (several: their union).

    Story progress comes from the Fighter's list whatever the class, and only the side content is
    the class's own.  The other three lists are untidy about progress - the Wizard's omit
    `pfRiteOneWon` and the Thief's Rite Three omits `pfRiteTwoWon`, which a played Thief save has -
    so writing them exactly would clear deeds the hero earned.
    """
    side = set().union(*(CLASS_RITES[c][k] for c in classes)) - RITE_FLAGS
    return side | (set(RITES[k][1]) & RITE_FLAGS)


#: Flag numbering by build.  The 1999 two-room Sifnos demo's exe (linked 1999-01-15) keeps one
#: flag retail deleted, `f280Grapnel`, at bit 6, so every flag from bit 6 up sits one bit higher in
#: a demo save (research SOLVED-GAMEPLAY-ENGINE.md 2.212: 729 of 729 retail names in order around it).
BUILDS = ("retail", "demo1999")
DEMO1999_EXTRA_FLAG = (6, "f280Grapnel")
BUILD = "retail"


def use_build(build):
    """Renumber FLAGS, RITES, CLASS_RITES and RITE_FLAGS in place for `build`; once per process, retail first."""
    global BUILD
    if build not in BUILDS:
        raise ValueError("unknown build %r (one of %s)" % (build, ", ".join(BUILDS)))
    if build == BUILD:
        return
    if BUILD != "retail":
        raise ValueError("flag tables already renumbered for %s" % BUILD)
    at, name = DEMO1999_EXTRA_FLAG
    FLAGS.insert(at, name)
    RITES[:] = [(n, [i + (i >= at) for i in ids]) for n, ids in RITES]
    for rows in CLASS_RITES.values():
        rows[:] = [[i + (i >= at) for i in ids] for ids in rows]
    RITE_FLAGS.clear()
    RITE_FLAGS.update(i for i, n in enumerate(FLAGS) if n.startswith(("fRite", "pfRite")))
    BUILD = build


def build_for_path(path):
    """-> "demo1999" for a save inside the 1999 demo's install (a `qfg5demo-1999-01-15` directory), else "retail"."""
    parts = os.path.normcase(os.path.abspath(path)).split(os.sep)
    return "demo1999" if "qfg5demo-1999-01-15" in parts else "retail"


#: the 29 spell sprite ids, in the order of the level array at blob + 0x1B4.
SPELL_IDS = [i for i in sorted(ITEMS) if 101500 <= i <= 101528]

#: the 8 paladin-ability sprite ids.
ABILITY_IDS = [i for i in sorted(ITEMS) if 101600 <= i <= 101607]

_room_entry = None


def _decode_room_entry(e):
    return {
        "trailer": bytes.fromhex(e["trailer"]),
        "source": e["source"],
        "objects": [{"handle": o["handle"], "slot": o["slot"], "type": o["type"],
                     "payload": bytes.fromhex(o["payload"])} for o in e["objects"]],
    }


def room_entry(room_id, clock=None):
    """-> the room state a built save has to carry for `room_id`, or None if it needs none.

    `{"trailer": bytes, "objects": [{"handle": off, "slot": n, "type": 0, "payload": bytes}]}`.

    Almost every room needs none: a room's trailer is read but never validated, so a `warp` that
    leaves the source room's behind loads fine.  Six rooms are the exception, in two families:

      200         Town Square, whose 92-byte trailer holds a handle to the `Guard`(s) its DLL
                  spawns among other room state (SOLVED-GAMEPLAY-EDITING.md 2.92c).
      760-767     the shoreline combat rooms, whose trailer is 64 bytes = a 16-slot u32 array of
                  the object ids of the monsters standing in the room, filled from the front and
                  zero in every remaining byte (2.93d, 2.93g).  Attested for 760, 761, 766 and
                  767; 762's is empty because no encounter has been captured there and an empty
                  roster is measured to load.

    In both families a save naming an object it does not contain crashes the engine on load, which
    is the whole reason this table exists.

    Room 200 additionally carries a `"day"`/`"night"` **pair** rather than one flat entry: an
    isolating test in the real engine confirmed Town Square's visible population is driven by this
    very trailer (SOLVED-GAMEPLAY-EDITING.md 2.122), so which one a built save should get depends on
    its own clock.  Pass `clock` (seconds since midnight, `qg5.format.ENGINE_CLOCK`) to pick between
    them; `clock=None` always resolves to `"day"`, matching every caller from before the split
    existed.  Rooms with a single flat entry ignore `clock` entirely.
    """
    global _room_entry
    if _room_entry is None:
        raw = _load("room_entry.json")
        _room_entry = {}
        for rid, e in raw.items():
            if "trailer" in e:
                _room_entry[int(rid)] = _decode_room_entry(e)
            else:
                _room_entry[int(rid)] = {variant: _decode_room_entry(v) for variant, v in e.items()}
    entry = _room_entry.get(room_id)
    if entry is None or "trailer" in entry:
        return entry
    is_night = clock is not None and not (6 * 3600 <= clock < 20 * 3600)
    return entry["night" if is_night and "night" in entry else "day"]


def _room_entry_ids():
    room_entry(0)                                   # force the lazy load
    return set(_room_entry)


_placements = None


def placement(room_id):
    """-> (x, y, z, angle, region), a room's baked arrival point, or None if it ships no RGD.

    The arrival point is the room's entry point 0 (WIP-GAMEPLAY-ENGINE.md 2.121f).
    Rooms 704/706/707 are named but never shipped, so None is a real answer.
    """
    global _placements
    if _placements is None:
        _placements = _load("placements.json")
    row = _placements.get(str(room_id))
    return tuple(row) if row is not None else None


def slot(room_id):
    """-> the objects-section slot a room owns, or None for a room id the engine does not know."""
    return SLOTS.get(room_id)


def flag_bits(engine_state):
    """-> [(index, name)] for every set bit of the 727-flag array (2.16b, 2.21a).

    LSB-first, index = the flags.dat line number.  Same signature as dat_tables.flag_bits.
    """
    out = []
    for i, name in enumerate(FLAGS):
        if engine_state[i // 8] >> (i % 8) & 1:
            out.append((i, name))
    return out


def item(sid):
    """Name an inventory sprite id; 0 is the empty slot."""
    if sid == 0:
        return "-"
    return ITEMS.get(sid, "?%d" % sid)


def place(idx):
    return PLACES.get(idx, "container %d" % idx)


def room(rid):
    return ROOMS.get(rid, "room %d" % rid)
