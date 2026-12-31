"""What an edit is refused for, and what the user should be told about one that is not.

Plain sentences with no line breaks, so that any front end can wrap and present them its own way.
Refusals come back as a string, or None when the edit is fine; notes as a (possibly empty) string.
"""
from . import inventory as inv, names
from .format import SPELL_MAX, STAT_CEILING_SPECIAL, stat_ceiling

# --- warp --------------------------------------------------------------------------------------

# Rooms `warp` refuses because a save that arrives without the room's own saved state crashes the
# game on load, so there is no "leave and come back in" to suggest.  Value: (why, how to get there).
#
# A save ends with a block the room itself wrote (the trailer).  `warp` leaves the previous room's
# in place, and in most rooms that loads - including 791, whose own block names 40 objects
# (checked in game).  In these it does not:
#
#   200        the block names the Guard its DLL spawns.  A save naming an object it does not contain
#              crashes, and an all-zero block crashes too.
#   760-762    the block is a 16-slot list of the monsters on the beach - the same fault.
#   795        the block holds monster-group counts; leftovers send the setup past its memory.
#
# The editor used to rebuild the block for 200 and 760-762 from saves the game had written there.
# That was removed on purpose: it froze one captured population into every save, and walking
# in gives the real one.  The inland combat maps 700-703 need nothing and always loaded.
_TRAVEL = ("warp to \"Dryad Woods\" instead, leave to the travel map from there, and walk the "
           "coast until an encounter puts you on the beach")
_ROSTER = "its saved state lists the monsters on the beach, which warp cannot write"
UNENTERABLE = {
    200: ("its saved state names the guards on duty, which warp cannot write",
          "warp to \"Nob Hill\" instead and walk into Town Square from there"),
    760: (_ROSTER, _TRAVEL),
    761: (_ROSTER, _TRAVEL),
    762: (_ROSTER, _TRAVEL),
    795: ("its saved state counts its monster groups, which warp cannot write",
          "warp to \"Dryad Woods\" instead, leave to the travel map from there, and dive in from "
          "a beach encounter"),
}

WARP_NOTE = ("warp writes no saved state for this room, so props, doors and characters can be "
             "wrong on the first load, and talking or interacting can crash. Leave the room and "
             "walk back in before doing anything there. For a playtest, warp to a neighbouring "
             "room and walk in.")


def warp_refusal(room, current=None):
    """Why the hero cannot be warped to `room`, or None.  `current` is the room the save is in."""
    # The exe's room table has 132 entries and its *name* table only 116, so a real room can have
    # no name -- 765-767, the shoreline rooms that borrow another's geometry, are the case that
    # matters.  Engine saves name 766 and 767 with their own monster rosters, so "no such room"
    # would be flatly untrue.
    if room not in names.ROOMS:
        if names.slot(room) is None:
            return "no room has id %d" % room
        return ("room %d exists -- the engine's room table has a slot for it -- but it is unnamed "
                "and ships no files of its own, so it borrows another room's geometry and has no "
                "arrival point to place the hero on. Savegames DO name these: 766 and 767 have "
                "been captured from real shore encounters. They just cannot be warped into." % room)
    label = "room %d (%s)" % (room, names.room(room))
    # The name table and the room table disagree in both directions, so being named is not proof a
    # room exists.  707 "Combat Inland North" and 900 "Map" are in the exe's name table but have no
    # slot in its u16[133] room table, which is the authority -- the engine linear-scans that and
    # throws QG::BadRoomNumber on a miss.  A save naming one would be unloadable, so this outranks
    # the missing-RGD message below.
    if names.slot(room) is None:
        return ("%s is named in the exe's name table but has no slot in its room table, which is "
                "the authority on which rooms exist. The engine linear-scans that table and throws "
                "QG::BadRoomNumber when it misses, so a save naming this room could not be loaded "
                "at all. It is a name for a room that was never finished." % label)
    if names.placement(room) is None:
        return ("%s ships no RGD, so it has no arrival point and the hero cannot be safely placed "
                "there" % label)
    # A save already in the room carries that room's own state, so repositioning in it is safe.
    if room in UNENTERABLE and room != current:
        return ("%s cannot be warped into: %s, and the game crashes on load without it. "
                "To get there, %s." % ((label,) + UNENTERABLE[room]))
    return None


# --- inventory ---------------------------------------------------------------------------------

def count_refusal(n, force=False):
    """Why a count needs the front end's own "I meant it" switch, or None."""
    if n > inv.SANE_COUNT and not force:
        return ("%d is a lot - the engine itself never writes a row above %d (its merge clamps "
                "there), and what it does with a bigger one on load is untested."
                % (n, inv.ENGINE_MAX))
    return None


def count_note(n):
    if n > inv.ENGINE_MAX:
        return ("%d is above the engine's own ceiling of %d - Inventory::add clamps a merged row "
                "there, so this count may not survive a load." % (n, inv.ENGINE_MAX))
    return ""


def equip_note(save, sid):
    if sid and sid not in save.belt:
        return ("%s is not on the belt, and an item that is only equipped may not be selectable "
                "in play" % names.item(sid))
    return ""


# --- character ---------------------------------------------------------------------------------

def stat_note(char_class, stat, n):
    """The engine accepts a higher number on load and then re-derives it downward during play, so
    a silent write looks fine until the first fight."""
    ceiling = stat_ceiling(char_class, stat)
    if n <= ceiling:
        return ""
    why = ("%s is a %s's specialisation" % (stat, char_class)
           if ceiling == STAT_CEILING_SPECIAL else "500 is the general ceiling")
    return ("practice tops %s out at %d for a %s (%s). A stat above its ceiling has been seen to "
            "snap back to it on the first attack; written as asked, but do not expect %d to "
            "survive a fight." % (stat, ceiling, char_class, why, n))


def spell_note(spell, n):
    if n > SPELL_MAX:
        return ("casting trains %s no higher than %d, so expect a level above it to drop back in "
                "play" % (spell, SPELL_MAX))
    return ""


def model_note(mid):
    if mid == 25:
        return ("Magnum's animation table was never finished to match the Hero's -- he plays the "
                "wrong animation for almost everything past the basics")
    if mid not in names.PLAYABLE:
        who = list(names.PLAYABLE.values())
        return ("%s has no player-control animation set at all -- only %s and %s do"
                % (names.CHARS.get(mid, "?"), ", ".join(who[:-1]), who[-1]))
    return ""


def class_shape_note(bits):
    if bits in (1, 2, 4, 8):
        return ""
    return ("%s isn't one of the four single-bit classes -- the engine's own class dispatch only "
            "cleanly recognises Fighter/Wizard/Thief/Paladin alone"
            % ("Classless" if bits == 0 else "that combination"))


CLASS_NOTE = ("this does not raise stats or spells to the class's starting minimums -- set them "
              "directly if you want that. Whether the game treats items you already hold "
              "differently for the new class is untested.")

RITE_NOTE = ("the presets are *maximal* - everything available up to that point done, optional "
             "puzzle flags included - so this is further along than a player reaching that Rite "
             "normally is. It does not move the hero: warp separately if the room you are in "
             "belongs to an earlier Rite.")
