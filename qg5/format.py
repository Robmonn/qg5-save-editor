"""The .QG5 savegame parser and writer -- the format core.

This is the same code that round-trips the whole savegame corpus byte-identically and whose edits
fourteen test saves proved the retail engine accepts.

Structure per the original savegame-format research notes ("QfG5: savegame format"), corrected on four
points against the corpus in the game's `Saved Games/`:

  1. An object record with data size 0 is 4 bytes total (the size word alone) - the `type`
     and `id` words are NOT written.  The notes' "unless object data size is zero" clause
     covers all three fields, not just the payload.  These size-0 records are not padding:
     they are the engine's **live-room marker** (2.92c-i), and `warp` moves them.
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
# Order on disk. Index 2 is ARMOUR and index 3 HELMET: every engine-written save with armour on
# holds it at index 2 (SOLVED-GAMEPLAY-SAVEGAME.md 2.15e); the old helmet/armour order made
# "equip armour" write into the helmet slot (invisible head, all helmets drawn in the preview).
EQUIP_SLOTS  = ["sword", "shield", "armour", "helmet", "amulet"]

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
HERO_SCALE   = 104       # f32  0.0833333358 = 1/12 in all 40 corpus saves (2.34c); the model has
                         # no fixed scale of its own, so this is what actually resizes the hero
SCALE_NORMAL = 1.0 / 12.0  # the raw value corresponding to "1x", ordinary human size

# Player-blob layout, from QfG5.exe's own clamp and derived-stat routines.
# 0x465520 clamps 16 u32 at +0x08 and 29 u32 at +0x1B4, both to 400; 0x465570 then computes the
# derived stats, and matching its arithmetic against the original stat-formula research notes names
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

# The ceilings that actually bind in play, which are NOT 400.
# Ordinary practice tops every ability and skill out at 500, except that each class
# has exactly one ability and one skill that train to 550.  Measured, not assumed: a Fighter's
# Strength set to 750 and to 900 both fell to exactly 550 the moment he attacked, and his Agility
# - the *Thief's* specialisation, so an ordinary stat for him - stopped at 500.
#
# This matters to an editor because the engine does not reject a higher number on load; it
# re-derives it downward during play, so a save edited to 900 Strength looks fine until the first
# punch.  Say so rather than letting the value quietly evaporate.
STAT_CEILING          = 500
STAT_CEILING_SPECIAL  = 550
#
# WIP-GAMEPLAY.md 2.103c then found the table itself, in the experience-award routine at
# 0x004C3B20: 500 and 550 are its literals 0x1F4 and 0x226, and the class test above them says the
# Paladin gets *three* 550s rather than two - Strength as well as Vitality and Honor.  The measured
# entries below are unchanged; Strength is the one thing measurement had no reason to look for.
CLASS_SPECIALIZATION  = {          # class -> the stats trained to 550 rather than 500
    "Fighter": ("Strength", "Offense"),
    "Wizard":  ("Intelligence", "Magic"),
    "Thief":   ("Agility", "Stealth"),
    "Paladin": ("Strength", "Vitality", "Honor"),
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
# Strength at N=8 through Swimming at N=23, so `stat index = N - 8`. The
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
CLASS_TABLE   = dict(CLASS_BITS)   # {bit: name}, for resolve.lookup


def class_name(bits):
    """-> the class name(s) for a raw class-nibble bitmask (0-15): `Save.char_class()`'s own
    reading, factored out so `set class=` can preview a value before writing it."""
    names = [n for bit, n in CLASS_BITS if bits & bit]
    if not names:
        return "Classless" if bits == 0 else "?%x" % bits
    return "+".join(names)

# The hidden practice tallies, one per stat and one per spell (2.103a).  Using a stat adds to its
# tally; when the tally reaches the stat's own current value it empties and the stat goes up by a
# random 1-5, capped at stat_ceiling().  The two arrays are one 0x2D-dword block, zeroed by a single
# `rep stosd` in the player's constructor that ends exactly on BLOB_STATS2 - so they are bounded on
# both sides by fields already identified.  A tally is always strictly below the value it climbs
# towards, in 150 of 150 corpus saves; an editor that raises a stat should leave these alone.
BLOB_STAT_XP  = 0x228   # 16 u32, parallel to BLOB_STATS
BLOB_SPELL_XP = 0x268   # 29 u32, parallel to BLOB_SPELLS
BLOB_SCORE    = 0x3A0   # the Deeds journal's Score, capped at 1000 (2.98b)
BLOB_SCORE_MP = 0x3A4   # its multiplayer counterpart (2.103d); 0 in every corpus save
BLOB_XP_TOTAL = 0x3A8   # lifetime experience accumulator, the journal's "Experience Points" (2.103e)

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
        self.installed = []          # objects `warp` had to add for the destination room (2.92c)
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
        # Not a length: the `u32` after the room id is the index of the *view* - the panorama
        # camera station - the hero is standing in.  The engine reads it here and hands it to
        # `Room::SetView` once the room is up (`WIP-GAMEPLAY-ENGINE.md` §2.121b).
        self.room_view = struct.unpack_from("<I", self.tail, ro + 4)[0]
        self._add("current_room", t + ro, 8, (self.room, self.room_view))
        self._add("trailer", t + ro + 8, len(self.tail) - ro - 8, self.tail[ro + 8:])

    # --- editing ---
    #
    # Everything below writes only fields whose meaning is established.
    # Nothing here touches the map state, the room data or the 32-36 byte trailer,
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

    def set_flag_index(self, i, on=True):
        """Set or clear flag `i` by bit index rather than by name."""
        byte = self.engine[i // 8]
        self.engine[i // 8] = (byte | (1 << (i % 8))) if on else (byte & ~(1 << (i % 8)))

    def rite(self):
        """-> (index, name) of the Rite state this save's story flags match, or None.

        The engine stores no Rite number: the Rite *is* the flag state (2.118c).  So this reads
        the save's `fRite*`/`pfRite*` flags and finds the preset whose own story flags are the
        same set.  A save mid-Rite matches exactly one; a save whose story flags match none - an
        edited one, or a state the presets do not cover - gets None rather than a guess.
        """
        have = {i for i in _names.RITE_FLAGS if self.engine[i // 8] >> (i % 8) & 1}
        for k, (name, ids) in enumerate(_names.RITES):
            if have == (set(ids) & _names.RITE_FLAGS):
                return k, name
        return None

    def rite_classes(self):
        """-> the class names whose Rite presets apply to this hero; Fighter for a classless one."""
        bits = self.blob[BLOB_CLASS] & 0xF
        return tuple(n for bit, n in CLASS_BITS if bits & bit) or ("Fighter",)

    def set_rite(self, k, classes=None):
        """Put the story into Rite state `k` (0 = Before Rite One .. 7 = In Rite Seven).

        Writes the developers' own preset for that state and the hero's class - the flag lists the
        dead cheat console's Rite buttons would have written (2.118c, 2.186bq; `names.rite_flags`)
        - under one rule, so that going *backwards* works without throwing away a player's other
        progress.  `classes` overrides the save's own class:

          * every `fRite*`/`pfRite*` story flag ends up exactly as the preset has it, set or
            clear, so the game's notion of where you are in the Rites is the preset's;
          * every other flag in the preset is turned **on**, and no other flag is ever turned off.

        -> (turned on, turned off, already right).
        """
        want = _names.rite_flags(k, classes or self.rite_classes())
        on, off, same = 0, 0, 0
        for i in sorted(want | _names.RITE_FLAGS):
            target = i in want
            now = bool(self.engine[i // 8] >> (i % 8) & 1)
            if now == target:
                same += 1
                continue
            self.set_flag_index(i, target)
            on, off = on + target, off + (not target)
        return on, off, same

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

    def live_room_slot(self):
        """-> the object slot that currently holds size-0 records, or None if no slot does.

        The engine writes these for the room it has loaded, and frees them on leaving, so in a
        save the game wrote itself this is always the slot of the room the hero is standing in:
        **84 of 84** engine-written saves in the corpus, against **0 of 28** built by this editor
        before the fix in `move_live_room` (SOLVED-GAMEPLAY.md 2.92c-i).
        """
        for i, room in enumerate(self.objects):
            if any(typ is None for typ, _oid, _payload in room):
                return i
        return None

    def move_live_room(self, room_id):
        """Move the size-0 object records into `room_id`'s slot - the live-room marker (2.92c-i).

        Setting the room id alone leaves them in the slot of the room the save was really taken
        in, which is what every editor-built save did until now.  This is a **fidelity fix, not a
        crash fix**: a save that says it is in room 200 while its marker still says room 420 is
        internally inconsistent with all 84 engine-written saves in the corpus, but the marker is
        demonstrably NOT what crashes a built room-200 save.  Measured in the real engine:

            crashing save + the marker in the right slot   ->  still CRASHES  (TS_G1, TS_G2)
            crashing save + one missing NPC record,
                            marker left stale               ->  LOADS         (TS_G3)

        A stale marker is survivable in most rooms anyway (TEST11 into 230, shop_before into 310
        and four FX probes all load with one).  See 2.92c for what the room-200 crash actually is.

        Returns (from_slot, to_slot, n_records), or None if the save has no marker to move.
        """
        dest = _names.slot(room_id)
        if dest is None:
            raise ValueError("room %d has no object slot - the engine's room table does not "
                             "know it" % room_id)
        src = self.live_room_slot()
        if src is None:
            return None
        moved = [r for r in self.objects[src] if r[0] is None]
        if src == dest:
            return (src, dest, len(moved))
        self.objects[src] = [r for r in self.objects[src] if r[0] is not None]
        self.objects[dest] = self.objects[dest] + moved
        return (src, dest, len(moved))

    def _trailer_off(self):
        """Offset within `self.tail` of the trailer - the room's own block, sized by the room."""
        return MAP_OFF + 4 + self.map_len + 8

    def install_room_entry(self, room_id):
        """Rebuild the room state a built save has to carry, for the rooms that need one (2.92c).

        Almost no room does.  A trailer is read but never validated, so a `warp` that leaves the
        source room's behind loads everywhere the corpus can attest - except room 200 Town
        Square, whose 92-byte trailer holds an **object handle** at offset 24: the id of the
        `Guard` its DLL spawns.  A save that names an object it does not contain crashes the
        engine on load, which is why every room-200 save this editor built crashed for five
        rounds of testing.  Measured in the real engine, changing one thing at a time:

            the guard record under id 572, trailer naming 572   ->  LOADS
            the same record under id 571, trailer naming 572    ->  CRASHES
            the same record under id 571, trailer naming 571    ->  LOADS
            the guard at 572, trailer naming a nonexistent 999  ->  CRASHES

        So the id is not magic and the record need not be the original: the **handle and the
        object have to agree**, and any free id will do.  This writes the room's trailer, adds
        each object the template names under a fresh id (or reuses one already in the slot with
        the same model), and patches the handle to match.

        Returns a list of (name, id) for the objects installed, `[]` if the room has an entry
        template that names **no** objects (room 762: its trailer is a monster roster and the
        roster is empty -- the trailer still gets written), or `None` if the room needs no entry
        state at all, which is every room but four.  Callers must tell `[]` from `None`: the first
        wrote a trailer and the second did not.

        Room 200 carries a day and a night template: its visible population is driven by this very
        trailer (2.122, confirmed by an isolating test in the real engine), so this reads the
        save's own clock and picks between them via `_names.room_entry`'s `clock` argument -- the
        save keeps whichever population its own hour implies rather than always the noon one.
        """
        clock = struct.unpack_from("<d", self.engine, ENGINE_CLOCK)[0]
        entry = _names.room_entry(room_id, clock=clock)
        if entry is None:
            return None

        t = bytearray(self.tail)
        off = self._trailer_off()
        trailer = bytearray(entry["trailer"])
        used = {oid for room in self.objects for _typ, oid, _p in room if oid is not None}
        installed = []

        claimed = set()
        for spec in entry["objects"]:
            slot, payload = spec["slot"], spec["payload"]
            model = struct.unpack_from("<I", payload, len(payload) - 36)[0]
            oid = None
            for typ, existing, p in self.objects[slot]:                 # already there?
                # `claimed` matters as soon as a template names two objects of the same model --
                # room 760's four Bearmen, room 761's two Dragonlings.  Without it the second
                # spec re-finds the object the first one just claimed, every handle ends up
                # pointing at one monster, and the room comes up with a single Bearman in it.
                if existing in claimed:
                    continue
                if typ == spec["type"] and len(p) >= 36 and \
                        struct.unpack_from("<I", p, len(p) - 36)[0] == model:
                    oid = existing
                    break
            if oid is None:
                oid = max(used) + 1
                used.add(oid)
                self.objects[slot] = self.objects[slot] + [(spec["type"], oid, payload)]
                self.obj_total = max(self.obj_total, oid + 1)
            claimed.add(oid)
            struct.pack_into("<I", trailer, spec["handle"], oid)
            installed.append((_names.CHARS.get(model, "model %d" % model), oid))

        self.tail = bytes(t[:off]) + bytes(trailer)
        return installed

    def warp(self, room_id):
        """Move the hero to another room, landing him on that room's entry point 0.

        A placement's vector/region/angle is a quad the engine itself arrives on (2.14). Entry
        point 0 is the one it uses when a room change names no other: the cheat picker and a new
        game both pass 0 as the arrival entry point (WIP-GAMEPLAY-ENGINE.md 2.121f), so `warp`
        lands where the picker does. It is not a crash fix - 2.92c settled room 200's crash as
        a dangling object handle. Setting the room id alone is NOT enough
        and strands the hero out of bounds - that is what TEST7 and TEST8 did in the real engine
        (2.26d).

        It also moves the **live-room marker** - the size-0 object records - into the destination
        room's slot, which every engine-written save does and no editor-built save did before
        (2.92c-i).  That is fidelity, not a fix for any known crash; see `move_live_room`.

        And it rebuilds the destination room's own entry state where the room needs one - today
        that is room 200 Town Square alone, whose trailer holds a handle to an NPC that has to
        exist in the file.  See `install_room_entry`; the objects it added are left on
        `self.installed` for the caller to report.

        The table is baked into the package ahead of time, so this needs no extracted corpus.
        """
        pl = _names.placement(room_id)
        if pl is None:
            raise ValueError("room %d has no placement - it ships no RGD (rooms 704/706/707 "
                             "are named but never shipped)" % room_id)
        x, y, z, angle, region = pl
        self.set_room(room_id)
        self.set_position(x, y, z, angle, region)
        self.move_live_room(room_id)
        self.installed = self.install_room_entry(room_id)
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

    def set_scale(self, scale):
        """Set the hero's scale at hero+104 (2.34c). 0.0833333358 = 1/12 is the ordinary size."""
        struct.pack_into("<f", self.hero, HERO_SCALE, scale)

    # --- writer ---
    def to_bytes(self):
        """Re-serialise from the parsed structures. Byte-identical to the input when nothing
        has been changed, which is the test that the parse is lossless.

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
        out += struct.pack("<2I", self.room, self.room_view)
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
        return class_name(self.blob[BLOB_CLASS] & 0xF)

    def set_class(self, bits):
        """Set the class bitmask nibble at blob+0x160 (2.39b). 1 Fighter, 2 Wizard, 4 Thief,
        8 Paladin, 0 Classless; the upper nibble is zeroed rather than preserved, since it carries
        no known meaning and every engine-written save has it clean (2.39b)."""
        self.blob[BLOB_CLASS] = bits & 0xF

    def derived(self):
        return {n: struct.unpack_from("<I", self.blob, o)[0] for n, o in
                (("health_rate", BLOB_HEALTH_RATE), ("max_stamina", BLOB_MAX_STAMINA),
                 ("max_mana", BLOB_MAX_MANA))}

    def set_score(self, points):
        """Set the Deeds journal's Score at blob+0x3A0 (2.98b). The journal screen caps its
        display at 1000, but that is a widget clamp, not a load-time one (2.104a) -- a higher
        value is written and read back untouched, it just cannot be *seen* to exceed 1000."""
        struct.pack_into("<I", self.blob, BLOB_SCORE, points)

    def set_xp(self, points):
        """Set the lifetime experience accumulator at blob+0x3A8, the journal's "Experience
        Points" (2.103e). No cap is known for this field."""
        struct.pack_into("<I", self.blob, BLOB_XP_TOTAL, points)

    @property
    def n_items(self):
        """The live inventory record count.  A property, not the parsed header value, so that a
        dump of an edited save reports what the writer will actually put in the header."""
        return len(self.items)
