# Quest for Glory V Savegame Editor

Edit a *Quest for Glory V: Dragon Fire* `.QG5` savegame by name, not by hex offset.

This is an unofficial fan project; see [License and legal](#license-and-legal).

```sh
qg5save new mysave
qg5save new mysave set model=Elsa Strength=500
qg5save edit mysave add "health potion" x100
qg5save edit mysave set Strength=500 bank=5000
qg5save edit mysave set time=23:00
qg5save edit mysave set rite=5
qg5save edit mysave warp "Arena Grounds"
qg5save mysave show
```

Three top-level verbs: `new` creates a save, `edit` changes an existing one, `show` prints one —
always spelled out, so `qg5save add mysave ...` (no `edit`) and a bare `qg5save mysave` (no `show`)
are both refused rather than silently accepted. `mysave` can go before or after the verb either way
(`qg5save mysave edit add ...` and `qg5save mysave show` both work). `ls` and `find` take no save
at all.

`mysave` is the savegame to edit — either a bare save name (resolved against your save folder, see
[Finding the savegames](#finding-the-savegames)) or a path to a `.QG5` file directly.

Items, story flags, rooms and containers are all named in plain English — `"health potion"`, not
`101133`. A name that doesn't resolve comes back with candidate suggestions instead of a traceback.

Edits go in place, the previous version is kept as a `.bak` file, and `edit SAVE undo` restores it.
The tool re-reads what it wrote and reports what actually happened; it refuses to touch a save it
cannot parse completely, because an incomplete parse would drop the bytes it did not model.

## What `set` can change

One command covers stats, skills, spells, story flags and the odds and ends. Several assignments in
one call are fine, and `--dry-run` previews any of them without writing.

| Field | Example | Notes |
|---|---|---|
| any of the 16 stats and skills | `Strength=500` | 500 is the practical ceiling, 550 if it's your class's own specialisation — the tool warns above that, because the engine re-derives an over-high stat downward on your first attack |
| any of the 29 spells | `"Zap Spell"=300` | 400 is a live clamp: a higher level is knocked back when the save loads |
| any of the 727 story flags | `fBankGateOpen`, `fDidTrap=off` | bare name turns it on; `=off`/`=0`/`=no` turns it off |
| `bank` | `bank=5000` | the bank balance |
| `purse` | `purse=900` | coin in hand |
| `name` | `name=Valeria` | the character's display name (free text, not tied to which model you are) |
| `model` | `model=Elsa` | which character/monster you render as; only `Hero`, `Elsa` and `Magnum` are playable — anything else warns that it has no player-control animations |
| `scale` | `scale=2x` | the character's size as a multiple of normal: `scale=1` (normal), `scale=2x`/`scale=200%` (double), `scale=.5` (half) |
| `class` | `class=Wizard` | `Fighter`, `Wizard`, `Thief`, `Paladin` or `Classless`; sets which class's stat/spell floors and Honor rules apply — see below |
| `rite` | `rite=5` | which of the Rites of Rulership the story is in: `0`–`7` (0 is Before Rite One), or a name like `"In Rite Five"`. Writes the developers' own preset for the hero's class — see below |
| `day` | `day=5` | the calendar day |
| `time` | `time=23:00` | time of day |
| `score` | `score=1000` | the Deeds journal's Score ("Puzzle Points"); the journal screen's own display caps at 1000, but a higher value is stored and read back fine — it just can't be *seen* to exceed 1000 |
| `experience` | `experience=5000` | the lifetime experience accumulator, the journal's "Experience Points"; no known cap |

Changing a stat refills health, stamina and mana to match the new maxima; pass `--no-heal` to leave
the current values alone.

## Creating a save from nothing

`new` doesn't need an existing save to start from — it writes a bundled blank template (a Thief,
standing on Nob Hill right after the Erasmus' House scene, at the very start of the game):

```sh
qg5save new newguy                              # newguy.QG5, ready to play as the Hero
qg5save new newguy set model=Elsa Strength=500  # ...same, but playing as Elsa and set up already
qg5save edit newguy set name=Valeria            # renaming is a separate, ordinary edit -- model stays Elsa
```

`new SAVE` optionally takes a trailing `set FIELD=VALUE ...` — the same verb, spelled the same way,
as `edit SAVE set` — applying any of the fields from the table above to the fresh save before it is
written. So a save built for a particular test doesn't need a `new` immediately followed by a
separate `edit ... set`. With no `set`, `new` just writes the Hero, unmodified. `new` takes no other
`--` options beyond the ones every command has (`--saves`, `--dry-run`, `-o`, and `--no-heal` same as
`edit SAVE set`) — see the note on flag ordering below. An existing `newguy.QG5` is overwritten and
kept as `newguy.QG5.bak`, exactly like any other edit — there is no separate `--force` flag to
remember.

`model=` accepts any character or monster model id, but only `Hero` (the default), `Elsa` and
`Magnum` are playable — every other id has no player-control animation set at all, and `set model=`
warns when you pick one. Of those three, only Elsa's move set was finished to match the Hero's —
Magnum is missing moves the other two have, so `set model=Magnum` warns separately that he plays the
wrong animation for almost everything past the basics.

`class=` takes `Fighter`, `Wizard`, `Thief`, `Paladin`, `Classless`, or a `+`-joined combination of
the four (`class=Fighter+Paladin`) — the shape a hacked or multi-class save carries; the engine's own
class dispatch only cleanly recognises one class at a time, and `set class=` warns when you give it
anything else. Class governs the practice ceiling table above, a Paladin-only Honor floor of 345, and
which starting stat/spell minimums the engine applies — but only **on an in-game character-change
event**, not on load, so writing this field alone will not retroactively raise your stats or spells
to the new class's minimums; `set` those directly if you want that too. Whether the engine treats any
already-held class-specific items differently after the switch hasn't been checked in the running
game.

The template is checked into `qg5/data/Blank_Save.QG5` and baked into the zipapp, the same way the
name tables are, so `new` works without the game installed.

### `time=`, and what it is for

`time=` accepts `23:00`, a bare hour (`23`), a 12-hour clock (`11pm`), or a raw count of seconds
past midnight. Anything that is not a time of day is refused rather than written:

```sh
qg5save edit mysave set time=23:00      # 11 at night
qg5save edit mysave set day=5 time=6:30 # both at once
```

It writes the engine's clock, which is seconds past midnight as a 64-bit float — the same field
`show` prints as `day 3 at 08:21`. The clock also sets the lighting: outdoor scenes are fully dark
from 8 PM to 4:30 AM, and fade in and out around that (6 to 8 PM, 4:30 to 6:30 AM).

**If it is night but the picture stays bright, restart your computer.** A bug in the original game
stops night from darkening once the computer has been running for about 25 days.

## Jumping the story to a Rite

```sh
qg5save edit mysave set rite=5          # In Rite Five
qg5save edit mysave set rite="in rite two"
qg5save show mysave                     # ... the header now says `story: In Rite Five`
```

**The game stores no Rite number.** Which Rite you are in *is* your flag state, so this writes a
whole set of flags rather than one field — and the sets are not this tool's invention. Quest for
Glory V shipped with the development team's own cheat console still described in the executable
(its code deleted, its data not), and among that data are eight lists of flags, one per Rite state,
that the console's own Rite buttons wrote -- and a set of those eight for each of the four classes.
`set rite=` applies the ones for the hero's class, so a Thief gets the thief's side quests and a
Paladin the paladin's. A classless hero gets the Fighter's, and a hero with several classes gets all
of theirs. Changing class in the same command works in either order (`set rite=5 class=Thief`).

Three things to know about them:

* **Rite progress itself is the same for every class.** The Wizard, Paladin and Thief lists leave out
  some of the "won this Rite" flags that the game does set in play, so progress always comes from the
  Fighter's complete lists and only the side content is the class's own.
* **They are maximal.** Each is "everything available up to that point, done" — optional puzzle
  flags included — so a save set to Rite Five is further along than a player who has just reached
  Rite Five normally.
* **The rule is asymmetric, so going backwards is safe.** Every `fRite*`/`pfRite*` story flag ends
  up exactly as the preset has it, set or clear; every other flag in the preset is turned *on*, and
  nothing else is ever turned off. So `set rite=2` on a Rite Five save moves the story back without
  throwing away side content you had done.

It does not move the hero — `warp` separately if you are standing somewhere that belongs to a
different part of the story.

## What `warp` can and cannot initialise

`warp` makes a save *look like it was saved in the destination room*: it writes a real arrival
position and moves the saved live-room marker. It does not write the room's own saved state (who is
there, which doors are open), so things can look wrong on the first load. **Leave the room and walk
back in** to let the game set it up.

A few rooms crash on load without that state, so `warp` refuses them and suggests a room to warp to
instead:

| Room | Go here instead |
|---|---|
| Town Square (200) | warp to Nob Hill and walk in |
| the shoreline combat maps (760-762) | warp to Dryad Woods, leave to the travel map, and walk the coast until an encounter |
| Underwater Shoreline (795) | the same, then dive in from the beach |

A save already in one of those rooms can still be repositioned within it.

It **does not run the room's code**. Room entry also creates temporary engine and room-DLL objects
that are never written into a save, and their setup can depend on the current flags, character, or
time. No offline save edit can reproduce those live-only allocations in general.

The Apothecary (room 310) is the important known limitation: normal entry calculates Salim's
conversation-topic selector, while a save warped directly there can leave that selector at zero.
Choosing **Talk to Salim** then asks for a nonexistent dialogue tree and can show an empty page or
crash. Leaving and entering the Apothecary normally lets its room code initialise the selector.

So treat `warp` as a useful position and save-state tool, not as an equivalent of walking through a
door. If a room's NPCs, dialogue, or scripted scene misbehaves after a warp, leave it and re-enter
normally before assuming the save is corrupt. A fully reliable "warp and enter" feature would need
the running game to invoke its own room-change path; it cannot be implemented by editing a `.QG5`
file alone.

## Getting it

Download `qg5save` from the [latest release](https://github.com/Robmonn/qg5-save-editor/releases/latest)
— it's a single file of about 60 KB, no installer. It needs only Python 3, which macOS and most Linux
distros already have; on Windows, install it from [python.org](https://www.python.org/downloads/)
or `winget install Python.Python.3` if you don't have it.

**macOS / Linux**

```sh
chmod +x qg5save
./qg5save mysave show
```

**Windows** (PowerShell or Command Prompt)

Windows doesn't understand the `#!` shebang line the file starts with, so run it through Python
explicitly instead of double-clicking it:

```
python qg5save mysave show
```

## Building from source

`qg5save` is a stdlib `zipapp` — no dependencies beyond Python 3 to build it, either:

```sh
python3 build.py            # -> dist/qg5save, a ~60 KB executable
python3 build.py --if-stale # rebuild only if a source file is newer
```

`dist/` is generated and gitignored, so it can go stale: rebuild (or use `--if-stale`) after
changing any source file, otherwise you are running the previous build.

## Tests

```sh
python3 -m unittest discover tests
```

They need neither the game nor any packages: every test builds its save from the bundled blank
template, in a temporary folder. They cannot show that the game itself accepts an edit, so load the
result in the game when you change how a save is written.

## Using it with an AI agent

[`.agents/skills/qg5-save-editor/SKILL.md`](.agents/skills/qg5-save-editor/SKILL.md) teaches a coding
agent to drive this tool, so you can ask for "5000 gold in my save called mysave" in plain words. It
is ordinary Markdown. If your agent does not look in `.agents/skills/`, copy the `qg5-save-editor`
folder to wherever it keeps skills, or just tell it to read the file.

## Saves from the 1999 demo

The 1999 two-room Sifnos demo was built from a pre-release copy of the game that still had one
flag retail deleted (`f280Grapnel`, bit 6), so its saves number every later flag one higher. A
save inside a `qfg5demo-1999-01-15` install is read that way automatically; for a copy elsewhere, pass
`--build demo1999` wherever `--dry-run` goes (`qg5save show copy --build demo1999`).

## Finding the savegames

The examples below use `qg5save` — substitute `./qg5save` on macOS/Linux, `python qg5save` on
Windows, or `dist/qg5save` if you built it from source, as shown above.

With no `--saves`, the tool looks for `$QFG5_SAVES`, then `$QFG5_DATA/Saved Games`, then searches
upward from the working directory and from the binary itself for a
`Games/Quest for Glory 5/Saved Games` directory. Point it anywhere explicitly instead:

```sh
qg5save ls --saves ~/my-saves   # list the saves in a folder
qg5save mysave show             # show everything in a save
qg5save find potion             # look up an item/flag by partial name
qg5save                         # full help
```

`--saves`, `--dry-run` and `-o` belong to the innermost command and must come after it: `qg5save
edit mysave add rock --saves ~/my-saves` works, `qg5save edit mysave --saves ~/my-saves add rock`
does not (`edit`'s own parser doesn't define them, precisely so a value typed there can never be
silently overridden by the `add`/`set`/... parser's own default for the same flag). `new` is more
relaxed about it, since its `set` is optional rather than one of several required verbs — a plain
`new SAVE` with no `set` at all still needs these three flags to live somewhere. Both
`qg5save new mysave --saves ~/my-saves set Strength=500` and
`qg5save new mysave set Strength=500 --saves ~/my-saves` work; put them wherever reads best.

### `--dry-run` and `-o`/`--output`

Every command that writes takes these two:

- `--dry-run` runs the edit and prints exactly what it would do, but writes nothing — no file
  touched, no `.bak` made. Useful for checking a `set`/`add`/`warp` before committing to it,
  especially one built from several assignments at once:

  ```sh
  qg5save edit mysave set Strength=900 --dry-run    # see the over-ceiling warning first
  qg5save edit mysave add "health potion" x500 --to "Inn Room Chest" --dry-run
  ```

- `-o FILE` (long form `--output FILE`) writes the result to `FILE` instead of editing SAVE in
  place. SAVE itself is opened read-only and left untouched — no `.bak` either, since there is
  nothing being overwritten:

  ```sh
  qg5save edit mysave set model=Elsa -o elsa-test.QG5        # try a change on a copy
  qg5save edit mysave set model=Elsa --output elsa-test.QG5  # the same thing, spelled out
  qg5save new template -o /tmp/scratch.QG5                   # write a throwaway build target
  ```

  `-o` is the short, single-letter form and `--output` the long one — the same flag either way
  (`p.add_argument("-o", "--output", ...)`), just POSIX's usual convention that a one-letter
  option takes a single dash and a word-length one takes two, so `-o` and `--saves` don't
  collide as `--s`/`--o` would if every flag had to spell out its name.

`--dry-run` and `-o` combine, too: `--dry-run -o FILE` previews what *would* be written to `FILE`
without writing it, same as any other `--dry-run`.

## What's here

| Path | What |
|---|---|
| `qg5/format.py` | the `Save` class, every offset constant, the writer |
| `qg5/names.py` | the baked id↔name tables, loaded with `pkgutil` so they work inside the zipapp |
| `qg5/resolve.py` | name → id, with suggestions on a miss and candidates on an ambiguity |
| `qg5/inventory.py` | add/remove, and the stacking policy |
| `qg5/report.py` | `show`, and `show --json` |
| `qg5/cli.py` | the commands and the hand-written short help |
| `qg5/data/*.json` | **checked in**: names, and every room's arrival points |
| `qg5/data/Blank_Save.QG5` | **checked in**: the blank template `new` starts from |
| `build.py` | builds `dist/qg5save` |
| `tests/` | the test suite, which needs no game files |
| `.agents/skills/` | instructions for AI agents |

`qg5/data/*.json` is checked in precisely so the editor builds and runs without the game
installed — the tables are baked ahead of time, elsewhere, and shipped as part of the checkout.

## License and legal

The code is released under the [MIT License](LICENSE).

This is an unofficial fan project. It is not affiliated with, endorsed by or supported by Sierra or
any current owner of *Quest for Glory*. The game, its names and its characters belong to their
respective owners. The name, flag and room tables and the blank save in `qg5/data/` come from the
game, are included only so the editor can read and write its saves, and are not covered by the MIT
License. No game program, art, sound or music is included; you need your own copy to play.
