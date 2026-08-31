"""Adding and removing items.

An inventory record is four u32: sprite id, amount, container index, zap flag.  So there are two
ways to give the hero a hundred of something -- one record with amount = 100, or a hundred records
of amount = 1 -- and this module used to choose between them from a table of the items the corpus
had seen the engine stack.  **That question is closed and the table is gone.**

`SOLVED-GAMEPLAY.md` 2.83b: the inventory window renders a stack for *any* item, and merges
duplicate rows besides.  2.83e found the mechanism in `QfG5.exe`: the save loader does not build the
item chain itself, it hands every record to `Inventory::add` (`0x474a40`), which merges any two rows
sharing a sprite id and a container whenever that container is 0, summing the amounts and clamping
to 65535.  So the hero's own inventory is folded **on load**, whatever shape the file was in, and
there is no per-item property left to consult.

The default is therefore one counted record for everything, which is what the engine would have
written anyway.  `--separate` still writes one record per copy, for a chest, where the fold does not
run: the loader passes `merge_in_containers = 0`, so containers 1-15 are loaded verbatim.  In the
hero's inventory `--separate` is cosmetic and lasts until the next save.
"""
#: Above this, a single command is more likely a typo than an intent.  A speed bump, not a limit.
SANE_COUNT = 999

#: The engine's own ceiling on a merged row, from `Inventory::add`'s clamp (2.83e): it will never
#: *produce* a count above this.  What it does with a file that already holds one is untested.
ENGINE_MAX = 0xffff

AUTO, STACKED, SEPARATE = "auto", "stacked", "separate"


def plan(sprite_id, count, mode=AUTO):
    """-> (n_records, amount_per_record, why).  Pure: decides nothing about a save."""
    if count < 1:
        raise ValueError("count must be at least 1")
    if mode != SEPARATE:
        why = ("forced with --stacked" if mode == STACKED else
               "every item stacks, and the engine folds duplicate rows on load (2.83b, 2.83e)")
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
