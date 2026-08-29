"""The baked name tables: id <-> name for items, flags, containers, rooms and models.

These tables are generated ahead of time, from the game's own data files, and checked in as
`data/names.json` -- so the editor can name an item on a machine that has never seen the game.

`data/placements.json` is baked the same way: it is what lets `warp` put the hero on a real
arrival point without needing the game's extracted room files at runtime. A room can define
several arrival points -- one per exit that leads into it -- but only its default one (placement
0, what the debug HUD confirms a fresh start actually lands on) is baked; `warp` never needs to
put the hero anywhere else.
"""
import json, pkgutil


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

#: model id -> character name (10 Hero, 20 Elsa, 25 Magnum are the playable ones).
CHARS = {int(k): v for k, v in _names["chars"].items()}

#: room id -> name.
ROOMS = {int(k): v for k, v in _names["rooms"].items()}

#: item id -> largest stack amount seen.  Derived from real saves, not asserted: these are the
#: items the engine itself is known to store as one record with a count.
STACKABLE = {int(k): v for k, v in _names["stackable"].items()}

#: the 29 spell sprite ids, in the order of the level array at blob + 0x1B4.
SPELL_IDS = [i for i in sorted(ITEMS) if 101500 <= i <= 101528]

#: the 8 paladin-ability sprite ids.
ABILITY_IDS = [i for i in sorted(ITEMS) if 101600 <= i <= 101607]

_placements = None


def placement(room_id):
    """-> (x, y, z, angle, region), a room's default arrival point, or None if it ships no RGD.

    Rooms 704/706/707 are named but never shipped, so None is a real answer.
    """
    global _placements
    if _placements is None:
        _placements = _load("placements.json")
    row = _placements.get(str(room_id))
    return tuple(row) if row is not None else None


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
