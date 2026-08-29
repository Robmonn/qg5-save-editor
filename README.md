# Quest for Glory V savegame editor

Edit a `.QG5` savegame by name, not by hex offset.

```sh
python3 build.py                                  # -> dist/qg5save
dist/qg5save mysave add "health potion" x100
dist/qg5save mysave set Strength=500 gold=5000
dist/qg5save mysave warp "Arena Grounds"
dist/qg5save mysave show
```

`mysave` is the savegame to edit — either a bare save name (resolved against your save folder, see
[Finding the savegames](#finding-the-savegames)) or a path to a `.QG5` file directly.

Items, story flags, rooms and containers are all named in plain English — `"health potion"`, not
`101133`. A name that doesn't resolve comes back with candidate suggestions instead of a traceback.

Edits go in place, the previous version is kept as a `.bak` file, and `undo` restores it. The tool
re-reads what it wrote and reports what actually happened; it refuses to touch a save it cannot
parse completely, because an incomplete parse would drop the bytes it did not model.

## Getting it

Download `qg5save` from the [latest release](https://github.com/Robmonn/qg5-save-editor/releases/latest)
— it's a single ~115 KB file, no installer. It needs only Python 3, which macOS and most Linux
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
python3 build.py            # -> dist/qg5save, a ~115 KB executable
python3 build.py --if-stale # rebuild only if a source file is newer
python3 tests/run_tests.py  # 68 checks, a few seconds
```

`dist/` is generated and gitignored, so it can go stale: rebuild (or use `--if-stale`) after
changing any source file, otherwise you are running the previous build.

## Finding the savegames

The examples below use `qg5save` — substitute `./qg5save` on macOS/Linux, `python qg5save` on
Windows, or `dist/qg5save` if you built it from source, as shown above.

With no `--saves`, the tool looks for `$QFG5_SAVES`, then `$QFG5_DATA/Saved Games`, then searches
upward from the working directory and from the binary itself for a
`Games/Quest for Glory 5/Saved Games` directory. Point it anywhere explicitly instead:

```sh
qg5save --saves ~/my-saves ls   # list the saves in a folder
qg5save mysave show             # show everything in a save
qg5save find potion             # look up an item/flag by partial name
qg5save                         # full help
```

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
| `gen_data.py` | regenerates those tables from the extracted game corpus |
| `build.py` | builds `dist/qg5save` |
| `tests/` | the test suite |

`qg5/data/*.json` is checked in precisely so the editor builds and runs without the game corpus.
`gen_data.py` is the exception: it reads extracted game data and is only runnable inside the
research repository this project was split out of. `tests/run_tests.py` re-runs it there and
compares, so the baked copies cannot drift from their sources unnoticed.
