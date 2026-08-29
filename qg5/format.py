"""The .QG5 savegame parser and writer -- the format core, moved out of validate/qg5save.py.

This is the same code that round-trips the whole savegame corpus byte-identically and whose edits
fourteen test saves proved the retail engine accepts (docs/savegame-tests.md).  It moved here so
the standalone editor can ship it without the research repo; `validate/qg5save.py` is now a shim
that re-exports everything below, so every script that imported it still works.

Structure per `tools-and-docs/kostyas findings.txt` ("QfG5: savegame format"), corrected on four
points against the corpus in the game's `Saved Games/` (see docs/SOLVED-GAMEPLAY.md 2.15):

  1. An object record with data size 0 is 4 bytes total (the size word alone) - the `type`
     and `id` words are NOT written.  The notes' "unless object data size is zero" clause
     covers all three fields, not just the payload.
  2. The player blob's obfuscation is a *running* XOR applied forwards over the buffer, so
     the inverse is `plain[i] = stored[i] ^ stored[i-1]`, not a backward carry.  Getting this
     wrong smears every one-byte change across the whole blob.
  3. The u32 after the header is not a "player type" - it is a monotonically increasing
     object-id allocator.
  4. The hero object and equipment block sit at fixed offsets in the tail; the hero object's
     leading u32 size is 0 in every observed save and 108 bytes of hero state follow anyway.

There is no checksum over the file (2.25b, 2.73), so a well-formed edit has nothing to defeat.

Three things changed in the move, all of them fixes; the format handling itself is untouched:

  * `warp()` reads the baked placement table instead of `data-retail/rgd` by a path relative to
    the current working directory, so it works from anywhere and without the extracted corpus.
  * `n_items` is a property over `self.items`, so it cannot go stale after an edit.  It used to
    be the parsed count, which meant a dump of an edited save printed the old number.
  * `add_item()` takes `merge=`, so N copies of a stackable item can become one record with
    `amount = N` rather than always appending a new record.  See `inventory.py` for the policy.
"""
import struct

from . import names as _names

ITEMS, PLACES, FLAGS = _names.ITEMS, _names.PLACES, _names.FLAGS
flag_bits = _names.flag_bits

MAGIC = b"QG5P1.000 "
ENGINE_LEN   = 1536      # engine state, tail+0
HERO_OFF     = 1536      # hero object (u32 size, then hero state); name "Hero" at tail+1552
EQUIP_OFF    = 1648      # belt[9], selected, selected_flag, equipped[5]
MAP_OFF      = 1712      # u32 size + data
N_OBJ_ROOMS  = 133
EQUIP_SLOTS  = ["sword", "shield", "helmet", "armour", "amulet"]

# offsets confirmed by controlled save pairs
ENGINE_GOLD  = 1232      # u32 - the BANK balance.  500 -> 999 across the 999-coins pair, and TEST1
                         # (set to 4321) showed up in the *bank*, not the purse.  Settled outright
                         # by `hero_deposits_100.QG5` (2.38a), the engine's own save after a
                         # 100-drachma deposit: this field goes 500 -> 600 while the container-0
                         # `Drachma` record goes 200 -> 100.
DRACHMA_ID   = 101191    # coin in hand is that record's *amount* field, in container 0 (2.38a).

# A type-2, 40-byte object record is a thing lying on a room's floor, and it comes in two forms
# that field 5 tells apart (2.46g): the authored ones the game ships write exactly 128.0 there
# and carry a *placement index* in field 2 (449 of 449), while the ones a player dropped carry a
# real facing and a world x/y/z (12 of 12).  Field 1 is the stack count and field 0 + ITEM_BIAS
# is the objects.dat item id.
PLACED     = 128.0       # field 5 of an authored record; a dropped one holds its facing here
ITEM_BIAS  = 100900      # record field 1 + this = the objects.dat id (Rock 297 -> 101197)

# The calendar, and it takes both fields to read it (2.45a, 2.45b).  The clock is seconds since
# midnight - the initialiser writes 43200.0 = noon (2.29b) - and it *rolls over*: the two saves
# made after a night's sleep read 07:07 and 08:22 with the day at 2 and 3.  Sleeping sets the
# clock to early morning and steps the day rather than adding hours, and game time runs at about
# 25x real time (2.45c), so a game day costs about 58 real minutes of play.
ENGINE_CLOCK = 104       # f64
ENGINE_DAY   = 116       # u32, starts at 1

# The hero's position in the room, all confirmed against the room's own RGD placement array
# (2.26e): 14 of the 19 saves sit exactly on a placement, matching its vector, region and angle.
HERO_REGION  = 72        # u32  index into the room's RGD region array
HERO_POS     = 80        # 3 x f32  world x, y, z (z drifts - the hero settles onto the point)
HERO_ORIENT  = 92        # f32  facing, radians, same convention as the placement angle

# Player-blob layout, from QfG5.exe's own clamp and derived-stat routines (DISCOVERIES.md 2.22e).
# 0x465520 clamps 16 u32 at +0x08 and 29 u32 at +0x1B4, both to 400; 0x465570 then computes the
# derived stats, and matching its arithmetic against the formulae in `kostyas findings.txt` names
# five of the sixteen outright.
BLOB_STATS      = 0x08   # 16 u32, each capped at 400
BLOB_NUM_STATS  = 16
BLOB_SPELLS     = 0x1B4  # 29 u32, each capped at 400; same order as sprite ids 101500-101528
BLOB_NUM_SPELLS = 29
STAT_MAX        = 400    # the clamp in the exe's own routine - but see STAT_CEILING below:
                         # this install's exe has that store NOPed out for the *stat* array, so
                         # 400 does not bind on stats.  It is still live for the spell array.
SPELL_MAX       = 400    # the spell clamp store is intact, so a level above 400 is knocked back
                         # the first time the clamp runs (2.39d)

# The ceilings that actually bind in play, which are NOT 400 (SOLVED-GAMEPLAY.md 2.39g, 2.39h;
# FACTS.md).  Ordinary practice tops every ability and skill out at 500, except that each class
# has exactly one ability and one skill that train to 550.  Measured, not assumed: a Fighter's
# Strength set to 750 and to 900 both fell to exactly 550 the moment he attacked, and his Agility
# - the *Thief's* specialisation, so an ordinary stat for him - stopped at 500.
#
# This matters to an editor because the engine does not reject a higher number on load; it
# re-derives it downward during play, so a save edited to 900 Strength looks fine until the first
# punch.  Say so rather than letting the value quietly evaporate.
STAT_CEILING          = 500
STAT_CEILING_SPECIAL  = 550
CLASS_SPECIALIZATION  = {          # class -> (ability trained to 550, skill trained to 550)
    "Fighter": ("Strength", "Offense"),
    "Wizard":  ("Intelligence", "Magic"),
    "Thief":   ("Agility", "Stealth"),
    "Paladin": ("Vitality", "Honor"),
}


def stat_ceiling(char_class, stat_name):
    """-> the value ordinary practice tops this stat out at, for this class (2.39h).

    `char_class` is what `Save.char_class()` returns.  A multi-class or classless save gets the
    generic 500 unless one of its classes specialises in the stat.
    """
    for cls in str(char_class).split("+"):
        if stat_name in CLASS_SPECIALIZATION.get(cls.strip(), ()):
            return STAT_CEILING_SPECIAL
    return STAT_CEILING

# All sixteen, from the character sheet's own labels in 160.QGM: messages (101, 0, N, 1) run
# Strength at N=8 through Swimming at N=23, so `stat index = N - 8` (DISCOVERIES.md 2.23b). The
# five the engine's derived-stat formulae independently identify - 0, 1, 2, 3, 8 - land exactly
# where this list puts them, and N=24/25/26 are Health/Stamina/Mana, the three derived values.
STAT_NAMES = ["Strength", "Intelligence", "Agility", "Vitality", "Luck", "Honor", "Offense",
              "Defense", "Magic", "Climbing", "Acrobatics", "Throwing", "Stealth", "Lock Picking",
              "Pickpocket", "Swimming"]

# The blob carries a **second, packed copy** of the whole character sheet at +0x2DC (2.28c):
# 16 stats, then health/stamina/mana, then 29 spell levels, contiguous through +0x39B.  It agrees
# with the block above in 20 of 20 corpus saves, so every edit has to write both or the save
# disagrees with itself.
BLOB_CLASS    = 0x160   # class bitmask in the low nibble (2.39b); the engine dispatches on
                        # (blob[0x160] & 0xF) at 0x4653E0 to pick a starting-minimum table
CLASS_BITS    = [(1, "Fighter"), (2, "Wizard"), (4, "Thief"), (8, "Paladin")]

BLOB_STATS2   = 0x2DC   # 16 u32, mirrors BLOB_STATS
BLOB_DERIVED2 = 0x31C   # health, stamina, mana - mirrors 0x48 / 0x50 / 0x54
BLOB_SPELLS2  = 0x328   # 29 u32, mirrors BLOB_SPELLS

# The three derived values, computed by 0x465570 from the stats (2.22e) - but the blob stores a
# *current* and a *maximum* of each, and which is which was only settled by two played save pairs
# (2.28f, 2.28g):
#
#   damage taken    -> +0x4C fell 330 -> 299, everything else held  => +0x4C is current health
#   stamina spent   -> +0x50 fell 320 -> 314, everything else held  => +0x50 is current stamina
#
# so the maxima live at +0x48 and in the mirror block, and the first block holds the currents.
BLOB_MAX_HEALTH  = 0x48  # (Strength + 2*Vitality) / 3   - 23/23 saves
BLOB_CUR_HEALTH  = 0x4C
BLOB_CUR_STAMINA = 0x50
BLOB_CUR_MANA    = 0x54
BLOB_MAX2        = 0x31C  # the mirror's maxima: health, stamina, mana (2.28c)

# kept as the old names so nothing outside this file breaks
BLOB_HEALTH_RATE = BLOB_MAX_HEALTH
BLOB_MAX_STAMINA = BLOB_CUR_STAMINA
BLOB_MAX_MANA    = BLOB_CUR_MANA


def deobfuscate(buf):
    """Undo the player-blob obfuscation: a forward running XOR over the buffer."""
    return bytes([buf[0]] + [buf[i] ^ buf[i - 1] for i in range(1, len(buf))])


def obfuscate(buf):
    """The inverse: stored[i] = plain[i] ^ stored[i-1], exactly as QfG5.exe writes it (2.21b)."""
    out = bytearray([buf[0]])
    for i in range(1, len(buf)):
        out.append(buf[i] ^ out[i - 1])
    return bytes(out)


class Save:
    def __init__(self, path):
        self.path = path
        self.data = d = open(path, "rb").read()
        if d[:10] != MAGIC:
            raise ValueError(f"{path}: not a QG5 save")
        self.sections = []
        try:
            self._parse()
        except (struct.error, IndexError) as e:
            # A truncated or corrupt save runs off the end of a section rather than failing a
            # magic check, because every length in the file is self-declared.  Report that as a
            # bad file instead of letting a struct.error escape into a caller's traceback.
            raise ValueError("%s: truncated or corrupt (%s)" % (path, e)) from e

    def _add(self, name, off, length, payload=None):
        self.sections.append([name, off, length, payload])

    def _parse(self):
        d = self.data
        self.p = 10
        if self.u16() != 0xDE89:
            raise ValueError("bad constant 1")
        self._n_items_parsed = self.u16() ^ 0xBEAD
        self.noise_len = self.u16() ^ 0xFACE
        if self.u16() != 0xA8A5:
            raise ValueError("bad constant 2")
        self._add("header", 0, 18)

        o = self.p
        self.next_object_id = self.u32()          # NOT a player type
        self._add("next_object_id", o, 4, self.next_object_id)

        o = self.p
        self.noise = d[o:o + self.noise_len]
        self.p += self.noise_len
        self._add("noise", o, self.noise_len)

        o = self.p
        self.blob = bytearray(deobfuscate(d[o:o + 1096]))
        self.p += 1096
        self._add("player_blob", o, 1096, self.blob)

        o = self.p
        self.items = [self.u32x(4) for _ in range(self._n_items_parsed)]
        self._add("inventory", o, self.p - o, self.items)

        o = self.p
        self.dialogue = []
        for _ in range(self.u32()):
            room, n = self.u32(), self.u32()
            self.dialogue.append((room, [self.u32x(2) for _ in range(n)]))
        self._add("dialogue", o, self.p - o, self.dialogue)

        o = self.p
        self.obj_total = self.u32()
        self.objects = []
        for _ in range(N_OBJ_ROOMS):
            room = []
            for _ in range(self.u32()):
                size = self.u32()
                if size == 0:
                    room.append((None, None, b""))     # size-0 record: no type/id written
                else:
                    typ, oid = self.u32(), self.u32()
                    room.append((typ, oid, self.raw(size)))
            self.objects.append(room)
        self._add("objects", o, self.p - o, self.objects)

        # ---- tail: fixed-offset region ----
        self.tail_off = t = self.p
        self.tail = d[t:]
        self.engine = bytearray(self.tail[:ENGINE_LEN])
        self._add("engine_state", t, ENGINE_LEN, self.tail[:ENGINE_LEN])
        self.gold = struct.unpack_from("<I", self.tail, ENGINE_GOLD)[0]

        self.hero = bytearray(self.tail[HERO_OFF:EQUIP_OFF])
        self._add("hero_object", t + HERO_OFF, EQUIP_OFF - HERO_OFF,
                  self.tail[HERO_OFF:EQUIP_OFF])
        eq = struct.unpack_from("<16I", self.tail, EQUIP_OFF)
        self.belt, self.belt_selected, self.belt_sel_flag, self.equipped = \
            list(eq[:9]), eq[9], eq[10], list(eq[11:])
        self._add("equipment", t + EQUIP_OFF, 64, eq)

        self.map_len = struct.unpack_from("<I", self.tail, MAP_OFF)[0]
        mo = MAP_OFF + 4
        self._add("map_state", t + mo, self.map_len, self.tail[mo:mo + self.map_len])

        ro = mo + self.map_len
        self.room = struct.unpack_from("<I", self.tail, ro)[0]
        self.room_len = struct.unpack_from("<I", self.tail, ro + 4)[0]
        self._add("current_room", t + ro, 8, (self.room, self.room_len))
        self._add("trailer", t + ro + 8, len(self.tail) - ro - 8, self.tail[ro + 8:])

    # --- editing ---
    #
    # Everything below writes only fields whose meaning is established (DISCOVERIES.md 2.16,
    # 2.21-2.24). Nothing here touches the map state, the room data or the 32-36 byte trailer,
    # which are carried through verbatim - so an edited save keeps whatever those held.

    def set_stat(self, name, value):
        """Set one of the 16 named stats. The engine clamps to 400 on load (2.22d)."""
        i = STAT_NAMES.index(name)
        struct.pack_into("<I", self.blob, BLOB_STATS + 4 * i, value)
        struct.pack_into("<I", self.blob, BLOB_STATS2 + 4 * i, value)
        self._refresh_derived()

    def _refresh_derived(self):
        """Recompute health rate, max stamina and max mana the way 0x465570 does (2.22e).

        The engine recalculates these itself, but a save that disagrees with its own stats is a
        save that looks wrong in any tool that reads it, so keep them consistent.
        """
        st = self.stats()
        mx = ((st[0] + 2 * st[3]) // 3,                          # max health
              (st[2] + st[3]) // 2,                              # max stamina
              (st[1] + 2 * st[8]) // 3 if st[8] else 0)          # max mana
        # the maxima: +0x48 for health, and all three in the mirror block
        struct.pack_into("<I", self.blob, BLOB_MAX_HEALTH, mx[0])
        for k, v in enumerate(mx):
            struct.pack_into("<I", self.blob, BLOB_MAX2 + 4 * k, v)
        # the currents, set to full - an edited character arrives healed rather than
        # carrying a current value that its new stats can no longer justify
        for off, v in zip((BLOB_CUR_HEALTH, BLOB_CUR_STAMINA, BLOB_CUR_MANA), mx):
            struct.pack_into("<I", self.blob, off, v)

    def set_spell(self, name, level):
        """Set a spell's skill level *and* keep the inventory record in step.

        The two are redundant views of the same thing (2.23c): a Wizard save carries a level in
        the array at +0x1B4 and an inventory record for the same sprite id. Writing only one of
        them produces a state the game never generates.
        """
        ids = [i for i in sorted(ITEMS) if 101500 <= i <= 101528]
        names = [ITEMS[i] for i in ids]
        k = names.index(name)
        struct.pack_into("<I", self.blob, BLOB_SPELLS + 4 * k, level)
        struct.pack_into("<I", self.blob, BLOB_SPELLS2 + 4 * k, level)
        held = [r for r in self.items if r[0] == ids[k]]
        if level and not held:
            self.items.append((ids[k], 1, 0, 0))
        elif not level and held:
            self.items = [r for r in self.items if r[0] != ids[k]]

    def set_flag(self, name, on=True):
        """Set or clear one of the 727 named flags (2.16b)."""
        i = FLAGS.index(name)
        byte = self.engine[i // 8]
        self.engine[i // 8] = (byte | (1 << (i % 8))) if on else (byte & ~(1 << (i % 8)))

    def set_gold(self, amount):
        """Set the *bank* balance (engine_state + 1232).  See set_purse for coin in hand."""
        struct.pack_into("<I", self.engine, ENGINE_GOLD, amount)

    def purse(self):
        """Coin in hand: the amount on the `Drachma` record in container 0 (2.38a)."""
        for sid, amt, place, _zap in self.items:
            if sid == DRACHMA_ID and place == 0:
                return amt
        return 0

    def set_purse(self, amount):
        """Set coin in hand.  Adds the record if the hero somehow has none."""
        for i, (sid, _amt, place, zap) in enumerate(self.items):
            if sid == DRACHMA_ID and place == 0:
                self.items[i] = (sid, amount, place, zap)
                return
        self.add_item(DRACHMA_ID, amount, 0)

    def add_item(self, sprite_id, amount=1, place=0, zap=0, merge=False):
        """Add an inventory record. `place` indexes places.dat: 0 is the hero's own inventory.

        With `merge`, fold the amount into an existing record for the same item in the same
        container instead of appending a second one - which is how the engine itself stores the
        items it stacks (`Drachma`, `Arrow`, `Fruit`...).  The caller decides which items those
        are; see `inventory.py`, because the corpus, not this module, is the evidence for it.
        """
        if merge:
            for i, (sid, amt, pl, z) in enumerate(self.items):
                if sid == sprite_id and pl == place:
                    self.items[i] = (sid, amt + amount, pl, z)
                    return
        self.items.append((sprite_id, amount, place, zap))

    def remove_item(self, sprite_id, place=None):
        self.items = [r for r in self.items
                      if not (r[0] == sprite_id and (place is None or r[2] == place))]

    def set_room(self, room_id):
        """Set the current-room id *only*.

        This is not enough to move the hero: his coordinates live in the hero object and stay
        where they were, so he arrives at the old room's position and lands out of bounds -
        exactly what TEST7 and TEST8 did in the real engine (2.26d).  Use `warp` instead."""
        self.room = room_id

    def set_position(self, x, y, z, orient, region):
        """Place the hero at a world point (2.26e)."""
        struct.pack_into("<3f", self.hero, HERO_POS, x, y, z)
        struct.pack_into("<f", self.hero, HERO_ORIENT, orient)
        struct.pack_into("<I", self.hero, HERO_REGION, region)

    def warp(self, room_id, placement=0):
        """Move the hero to another room, landing him on one of that room's own RGD placements.

        The placement array is what the engine itself arrives on when you walk through an exit
        (2.14), so its vector/region/angle are known-good values for the destination.  Placement
        0 is the room's default entry point.  Setting the room id alone is NOT enough and strands
        the hero out of bounds - that is what TEST7 and TEST8 did in the real engine (2.26d).

        The table is baked into the package by `gen_data.py`, so this needs no extracted corpus.
        """
        pl = _names.placements(room_id)
        if not pl:
            raise ValueError("room %d has no placements - it ships no RGD (rooms 704/706/707 "
                             "are named but never shipped)" % room_id)
        if placement >= len(pl):
            raise ValueError("room %d has %d placements (0-%d), not %d"
                             % (room_id, len(pl), len(pl) - 1, placement))
        x, y, z, angle, region = pl[placement]
        self.set_room(room_id)
        self.set_position(x, y, z, angle, region)
        return ((x, y, z), angle, region)

    def set_belt(self, slot, sprite_id):
        """Put an item on the quick-use belt (0-8), or 0 to clear the slot.

        The belt is how a weapon is selected in play - Elsa's bow saves carry `Bow` and `Arrow`
        on belt slots 1 and 2, not merely in the inventory container - so an item added with
        `add_item` alone may be unreachable in the UI."""
        self.belt[slot] = sprite_id

    def set_character(self, name, model_id):
        """Set the name at hero+16 and the model id at hero+76 (2.24c)."""
        raw = name.encode("latin1")[:15]
        self.hero[16:16 + 16] = raw + b"\0" * (16 - len(raw))
        struct.pack_into("<I", self.hero, 76, model_id)

    # --- writer ---
    def to_bytes(self):
        """Re-serialise from the parsed structures. Byte-identical to the input when nothing
        has been changed, which is the test that the parse is lossless (DISCOVERIES.md 2.25).

        The sections this rebuilds field by field are the ones whose layout is understood; the
        map state, the room data and the trailer are carried through verbatim, because they are
        not.
        """
        out = bytearray()
        out += MAGIC
        out += struct.pack("<4H", 0xDE89, len(self.items) ^ 0xBEAD,
                           self.noise_len ^ 0xFACE, 0xA8A5)
        out += struct.pack("<I", self.next_object_id)
        out += self.noise                                    # kept verbatim: it is random padding
        out += obfuscate(self.blob)
        for rec in self.items:
            out += struct.pack("<4I", *rec)
        out += struct.pack("<I", len(self.dialogue))
        for room, msgs in self.dialogue:
            out += struct.pack("<2I", room, len(msgs))
            for pair in msgs:
                out += struct.pack("<2I", *pair)
        out += struct.pack("<I", self.obj_total)
        for room in self.objects:
            out += struct.pack("<I", len(room))
            for typ, oid, payload in room:
                if typ is None:                              # size-0 record is the size word alone
                    out += struct.pack("<I", 0)
                else:
                    out += struct.pack("<3I", len(payload), typ, oid) + payload
        out += self.engine
        out += self.hero
        out += struct.pack("<16I", *(self.belt + [self.belt_selected, self.belt_sel_flag]
                                     + self.equipped))
        # Map state is carried verbatim - its 1854 bytes are undecoded and can hold uninitialised
        # host memory (2.15i). The room id is rebuilt so it can be edited; the room-data block and
        # the 32-36 byte trailer that follow are copied as-is, both still unidentified.
        mo = MAP_OFF + 4
        out += self.tail[MAP_OFF:mo + self.map_len]
        ro = mo + self.map_len
        out += struct.pack("<2I", self.room, self.room_len)
        out += self.tail[ro + 8:]
        return bytes(out)

    def write(self, path):
        with open(path, "wb") as f:
            f.write(self.to_bytes())

    # --- readers ---
    def u16(self):
        v = struct.unpack_from("<H", self.data, self.p)[0]; self.p += 2; return v
    def u32(self):
        v = struct.unpack_from("<I", self.data, self.p)[0]; self.p += 4; return v
    def u32x(self, n):
        v = struct.unpack_from(f"<{n}I", self.data, self.p); self.p += 4 * n; return v
    def raw(self, n):
        v = self.data[self.p:self.p + n]; self.p += n; return v

    def stats(self, n=BLOB_NUM_STATS):
        return [struct.unpack_from("<I", self.blob, BLOB_STATS + 4 * k)[0] for k in range(n)]

    def spells(self):
        """-> [(name, level)] for the 29 spell slots at blob+0x1B4, named via objects.dat."""
        names = [ITEMS[i] for i in sorted(ITEMS) if 101500 <= i <= 101528]
        return [(names[k] if k < len(names) else f"slot {k}",
                 struct.unpack_from("<I", self.blob, BLOB_SPELLS + 4 * k)[0])
                for k in range(BLOB_NUM_SPELLS)]

    def char_class(self):
        """-> class name from blob+0x160's low nibble (2.39b).

        A bitmask, not an enum: 1 Fighter, 2 Wizard, 4 Thief, 8 Paladin, 0 classless.  Exact in
        17 of 17 engine-written saves; the hacked Elsa/Magnum saves carry junk above the nibble
        and two of them have lost the bit as well, so report what is there rather than guessing.
        """
        nib = self.blob[BLOB_CLASS] & 0xF
        names = [n for bit, n in CLASS_BITS if nib & bit]
        if not names:
            return "Classless" if nib == 0 else "?%x" % nib
        return "+".join(names) if len(names) > 1 else names[0]

    def derived(self):
        return {n: struct.unpack_from("<I", self.blob, o)[0] for n, o in
                (("health_rate", BLOB_HEALTH_RATE), ("max_stamina", BLOB_MAX_STAMINA),
                 ("max_mana", BLOB_MAX_MANA))}

    @property
    def n_items(self):
        """The live inventory record count.  A property, not the parsed header value, so that a
        dump of an edited save reports what the writer will actually put in the header."""
        return len(self.items)
