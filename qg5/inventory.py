"""Adding and removing items -- and the one genuinely open question in this tool.

An inventory record is four u32: sprite id, amount, container index, zap flag.  So there are two
ways to give the hero a hundred of something, and **the corpus shows the engine using both**:

    one record with amount = 100      Drachma, Arrow, Fruit, Flower, Mana Pill
    a hundred records of amount = 1   everything else, as far as any save shows

Which is right for a given item is *not settled*.  No save the engine wrote has a Health Potion
stack above 1, so writing `Health Potion x100` as a single record is an untested guess -- it might
show up in the inventory window as one potion, or not at all.  A hundred separate records is
known to work, because that is what the hand-edited save in this repo's corpus does.

So the default is `auto`: stack what the corpus proves the engine stacks, and write separate
records for everything else.  `--stacked` / `--separate` override.  The evidence itself is baked
into `data/names.json` ahead of time, from real saves this tool did not write itself, so when a
save finally settles the open question, regenerating that table changes the default with it
rather than a hardcoded opinion.
"""
from . import names

#: Above this, a single command is more likely a typo than an intent.  Nothing in the docs
#: establishes a maximum stack or record count, so this is a speed bump, not a known limit.
SANE_COUNT = 999

AUTO, STACKED, SEPARATE = "auto", "stacked", "separate"


def stacks(sprite_id):
    """Does the engine itself store this item as one record with a count?"""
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
    if mode == STACKED or (mode == AUTO and stacks(sprite_id)):
        why = (evidence(sprite_id) or "forced with --stacked") if mode != STACKED \
            else "forced with --stacked"
        return 1, count, why
    why = ("forced with --separate" if mode == SEPARATE else
           "no save the engine wrote stacks this item; --stacked to force one record")
    return count, 1, why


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
