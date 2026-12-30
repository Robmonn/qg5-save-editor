---
name: qg5-save-editor
description: Edit a Quest for Glory V savegame (.QG5) - add or remove items, set stats, spells, story flags, gold, class or equipment, jump to a Rite, move the hero to another room, or create a save from nothing. Use whenever the user asks to change, cheat, inspect or fix a QFG5 save ("add 100 health potions to my save", "give me 5000 gold", "max my Strength", "what's in my save?").
---

# Editing a Quest for Glory V savegame

Always use the `qg5save` tool. Never edit the bytes yourself or write a script to do it: the tool
backs up the save, checks its own write and refuses a file it cannot parse completely.

## Running it

`qg5save` below stands for whichever of these applies:

- A downloaded release file: `python3 /path/to/qg5save ...` (`python` on Windows).
- A checkout of this repository: `python3 build.py --if-stale`, then `python3 dist/qg5save ...`.

Only Python 3 is needed. The tool looks for saves in `$QFG5_SAVES`, then `$QFG5_DATA/Saved Games`,
then upward from the working directory for `Games/Quest for Glory 5/Saved Games`. If it finds none,
ask the user where their `Saved Games` folder is and add `--saves DIR` **at the end** of the command.

`SAVE` is the filename without `.QG5`, or a path to the file. Run `qg5save ls` to see the names.
Items, flags, rooms and containers are named in plain English; you never need an ID number.

## Recipes

```sh
qg5save show SAVE                                  # what is in the save
qg5save edit SAVE add "health potion" x100         # add 100 of an item
qg5save edit SAVE add arrow x50 --to "hydra chest" # ...to a container
qg5save edit SAVE remove rock
qg5save edit SAVE set Strength=500                 # a stat or skill (ceilings below)
qg5save edit SAVE set "Zap Spell"=200              # a spell level (400 is the cap)
qg5save edit SAVE set bank=5000 purse=900          # bank balance / coin in hand
qg5save edit SAVE set name=Valeria                 # display name
qg5save edit SAVE set class=Wizard                 # Fighter/Wizard/Thief/Paladin/Classless
qg5save edit SAVE set model=Elsa                   # who you render as: Hero, Elsa or Magnum
qg5save edit SAVE set scale=2x                     # character size
qg5save edit SAVE set rite=5                       # jump the story to a Rite (0-7)
qg5save edit SAVE set day=5 time=23:00             # calendar day and clock
qg5save edit SAVE set fBankGateOpen fDidTrap=off   # story flags on and off
qg5save edit SAVE belt 3 blackjack                 # quick-use slot 0-8
qg5save edit SAVE equip sword "magic dagger"       # sword | shield | armour | helmet | amulet
qg5save edit SAVE warp "Arena Grounds"             # move the hero
qg5save edit SAVE undo                             # restore the backup
qg5save new SAVE set model=Elsa Strength=500       # create a save, optionally setting fields
qg5save find potion                                # look a name up
```

Browse names with `find --flags bank`, `find --rooms arena` or `find --containers chest`.

The verb is always required: `qg5save SAVE add ...` and a bare `qg5save SAVE` are refused. Put
`--dry-run` (preview), `-o FILE` (write a copy) and `--saves DIR` after the innermost verb.

If a name does not resolve, nothing is written and the tool suggests names. Re-run with one of them.

## What to tell the user

- **Edits can be undone.** The previous version is kept as `SAVE.QG5.bak`; `edit SAVE undo` restores it.
- **Pass on any warning or note the tool prints.** They describe real limits in the game.
- **Stats stop at 500**, or 550 for what a class specialises in: Fighter Strength and Offense, Wizard
  Intelligence and Magic, Thief Agility and Stealth, Paladin Strength, Vitality and Honor. A higher
  value loads, then drops back in play. Spells stop at 400.
- **Changing class does not raise stats** to the new class's minimums. Set them as well if wanted.
- **`rite=` is generous.** It writes the developers' own flag preset for the hero's class, with
  everything available up to that point done, optional puzzles included. It does not move the hero.
- **`time=` does not darken a room.** Night sounds play, but the colours stay daytime.
- **Magnum is unfinished.** He plays the wrong animation for most moves. Any other model has no player
  animations at all.
- **Counts above 999** need `--force`.
- **A save has no title inside it**, only its filename. `name=` changes the character's name.

## Warping safely

`warp` moves the hero but does not write the new room's saved state. Tell the user to **leave the room
and walk back in** before doing anything there; until then characters and props can be wrong, and
talking can crash the game. When the room's first state matters, warp to a neighbouring room instead.

Rooms that crash on load are refused, with a room to use instead. Follow that suggestion: for Town
Square, warp to Nob Hill and walk in.

## 1999 demo saves

These number their story flags differently. A save inside a `qfg5demo-1999-01-15` folder is detected
automatically; for a copy elsewhere add `--build demo1999` at the end of the command.
