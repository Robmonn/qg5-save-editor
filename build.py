#!/usr/bin/env python3
"""Build the standalone editor: one executable file, `dist/qg5save`.

Uses the standard library's `zipapp`, so there is nothing to install -- which matters, because
this repository has no build system, no virtualenv and no dependency file, and adding one for a
savegame editor would be the tail wagging the dog.  What comes out is a single executable that
runs on any machine with `python3` on its PATH: copy it anywhere, no checkout required, because
the name and placement tables are bundled inside it (see `gen_data.py`).

PyInstaller would produce a binary that needs no Python at all, at the cost of a ~10 MB unsigned
executable that macOS quarantines and a build dependency this repo otherwise does not have.  Not
worth it for a tool whose users already have python3.

`dist/` is gitignored, matching the two browser viewers.  Nothing needs to remember to rebuild:
`scripts/qg5save.command` rebuilds whenever a source file is newer than the binary, so the thing
a person runs is always the code that is checked out.

Run:  python3 projects/qg5-save-editor/build.py [--out PATH]
"""
import os, sys, stat, shutil, zipapp, argparse, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.join(HERE, "qg5")
DIST = os.path.join(HERE, "dist", "qg5save")

#: Every file whose mtime decides whether the binary is stale.  Kept here rather than in the
#: shell wrapper so there is one definition of "the sources".
def sources():
    out = [os.path.join(HERE, "build.py")]
    for root, _dirs, files in os.walk(PKG):
        for f in sorted(files):
            if f.endswith((".py", ".json")):
                out.append(os.path.join(root, f))
    return sorted(out)


def is_stale(target=DIST):
    if not os.path.exists(target):
        return True
    built = os.path.getmtime(target)
    return any(os.path.getmtime(s) > built for s in sources())


def build(target=DIST):
    for need in ("data/names.json", "data/placements.json"):
        if not os.path.exists(os.path.join(PKG, need)):
            raise SystemExit("missing %s - run: python3 %s/gen_data.py"
                             % (need, os.path.relpath(HERE)))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(PKG, os.path.join(tmp, "qg5"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        # zipapp's own __main__ shim, so the archive is directly executable.
        with open(os.path.join(tmp, "__main__.py"), "w") as f:
            f.write("import sys\nfrom qg5.cli import main\nsys.exit(main())\n")
        zipapp.create_archive(tmp, target, interpreter="/usr/bin/env python3",
                              compressed=True)
    os.chmod(target, os.stat(target).st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return target


def main():
    ap = argparse.ArgumentParser(description="build dist/qg5save")
    ap.add_argument("--out", default=DIST, help="output path (default: dist/qg5save)")
    ap.add_argument("--if-stale", action="store_true", help="build only when a source is newer")
    a = ap.parse_args()
    if a.if_stale and not is_stale(a.out):
        return 0
    t = build(a.out)
    print("  wrote %s (%.0f KB)" % (os.path.relpath(t), os.path.getsize(t) / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
