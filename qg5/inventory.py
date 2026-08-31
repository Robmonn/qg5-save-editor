"""Adding and removing items -- and the question that used to be open here.

An inventory record is four u32: sprite id, amount, container index, zap flag.  So there are two
ways to give the hero a hundred of something, and **the corpus shows the engine using both**:

    one record with amount = 100      Drachma, Arrow, Health Potion, Mana Pill, Flower, ...
    a hundred records of amount = 1   everything else, as far as any save shows

Which is right for a given item **is settled, and the answer is "either"** (`WIP-GAMEPLAY.md`
2.83b).  Two saves built here -- `STACKALL_1.QG5`, seven never-attested items as one stacked
record each, and `STACKALL_2_control.QG5`, the same seven as separate rows -- were loaded in the
retail engine, and the inventory window showed **a stack in both cases**.  So `amount` is honoured
for every item, not just the thirteen the corpus happens to attest, and the window additionally
folds duplicate rows of the same item into one icon.  The thirteen were a sampling artefact: they
are what a player accumulates in bulk, not a class of item.

The default is therefore `stacked` for everything -- one record with a count.  That is not merely
accepted but *idiomatic*: 2.83d loaded the control save back into the engine and it wrote the seven
items out as counted records itself, folding 50 rows in container 0 down to 14 with the same 253
items.  So `--separate` is cosmetic and temporary for the hero's own inventory -- the engine folds
those rows back at its next save.  In a **chest** it survives: the fold is scoped to container 0,
and the world's containers came through the same round trip with their duplicate rows intact.

`names.STACKABLE` survives as **provenance, not policy**: item id -> the largest stack an
engine-written save is known to hold, which `find` prints and which is worth keeping because it is
real evidence about what the game itself does.  Nothing branches on it any more.
"""
from . import names

#: Above this, a single command is more likely a typo than an intent.  A speed bump, not a limit.
SANE_COUNT = 999

#: The engine's own ceiling on a merged row, from `Inventory::add`'s clamp (2.83e): it will never
#: *produce* a count above this.  What it does with a file that already holds one is untested.
ENGINE_MAX = 0xffff

AUTO, STACKED, SEPARATE = "auto", "stacked", "separate"


def stacks(sprite_id):
    """Is this item one the engine itself is *observed* to store as a counted record?

    Provenance only -- every item stacks (see the module docstring).  Kept for `find`'s readout.
    """
    return sprite_id in names.STACKABLE


def evidence(sprite_id):
    """-> "the engine is known to stack Arrow (seen up to x50)", or None if nothing attests it."""
    amt = names.STACKABLE.get(sprite_id)
    if not amt:
        return None
    return "the engine is known to stack %s (seen up to x%d)" % (names.item(sprite_id), amt)


def plan(sprite_id, count, mode=AUTO):
    """-> (n_records, amount_per_record, why).  Pure: decides nothing about a save."""
    if count < 1:
        raise ValueError("count must be at least 1")
    if mode != SEPARATE:
        why = ("forced with --stacked" if mode == STACKED else
               evidence(sprite_id) or "every item stacks in the inventory window (2.83b)")
        return 1, count, why
    return count, 1, "forced with --separate"


def add(save, sprite_id, count=1, place=0, mode=AUTO):
    """Add `count` of an item to a container.  -> (n_records, amount_each, why)."""
    n, each, why = plan(sprite_id, count, mode)
    if n == 1:
        save.add_item(sprite_id, each, place, merge=True)
    else:
        for _ in range(n):
            save.add_item(sprite_id, 1, place)
    return n, each, why


def remove(save, sprite_id, place=0):
    """Remove every record of an item from one container (or all, with place=None).

    Defaults to container 0 on purpose.  The old `--del-item` wiped the item out of all sixteen
    containers with no warning, which quietly emptied chests the player had never opened.
    """
    before = len(save.items)
    save.items = [r for r in save.items
                  if not (r[0] == sprite_id and (place is None or r[2] == place))]
    return before - len(save.items)


def count_of(save, sprite_id, place=0):
    """Total number held: the amounts summed, not the record count."""
    return sum(r[1] for r in save.items
               if r[0] == sprite_id and (place is None or r[2] == place))


def by_container(save):
    """-> {container index: [(sprite_id, amount), ...]}, in file order."""
    out = {}
    for sid, amt, place, _zap in save.items:
        out.setdefault(place, []).append((sid, amt))
    return out
