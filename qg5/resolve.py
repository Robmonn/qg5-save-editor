"""Turn what a person typed into an id -- and, when that fails, into a useful error.

This module is the reason the editor can be driven by someone (or something) that has never
memorized the item id table.  Every id argument in the CLI goes through `lookup()`, so "health potion",
"Health Potion", "HEALTH POTION", "potion health" and "101133" are all the same item, and a near
miss comes back as a list of candidates rather than a traceback.

The failure cases matter more than the hits, because they are what a weak model actually meets:

    error: no item matches 'helth potion'
      did you mean:  Health Potion (101133)   Healing Pill (101129)   Mana Potion (101135)

That message is recoverable in one turn without opening a file, which is the whole design goal.
"""
import os, glob, difflib


class ResolveError(Exception):
    """A miss or an ambiguity, already formatted for the user.  The CLI prints it and exits 2."""


def _norm(s):
    return " ".join(str(s).lower().replace("-", " ").replace("_", " ").split())


def _fmt(kind, table, ids, limit=6):
    shown = "   ".join("%s (%s)" % (table[i], i) for i in ids[:limit])
    return shown + ("   ..." if len(ids) > limit else "")


def lookup(text, table, kind="item", hint=None):
    """Resolve `text` to a key of `table` ({id: name}).  Raises ResolveError with suggestions.

    The ladder, first hit wins: a bare number is an id; then exact, prefix, substring and
    token-subset matching on the name.  Only if all of those miss does it fall back to fuzzy
    matching, and then only to *suggest* -- never to silently pick something the user did not ask
    for, because guessing wrong here edits the wrong field of a savegame.
    """
    text = str(text).strip()
    if not text:
        raise ResolveError("empty %s name" % kind)

    if text.lstrip("+-").isdigit():
        key = int(text)
        if key in table:
            return key
        raise ResolveError("no %s has id %s%s" % (kind, text, _try(hint)))

    want = _norm(text)
    names = {k: _norm(v) for k, v in table.items()}

    exact = [k for k, n in names.items() if n == want]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:                                  # duplicate names: prefer the lowest id
        return sorted(exact)[0]

    for pick in (lambda n: n.startswith(want),
                 lambda n: want in n,
                 lambda n: set(want.split()) <= set(n.split())):
        hits = sorted(k for k, n in names.items() if pick(n))
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ResolveError(
                "'%s' matches %d %ss - be more specific\n  %s%s"
                % (text, len(hits), kind, _fmt(kind, table, hits), _try(hint)))

    near = difflib.get_close_matches(want, list(names.values()), n=3, cutoff=0.5)
    ids = [k for k, n in names.items() if n in near]
    msg = "no %s matches '%s'" % (kind, text)
    if ids:
        msg += "\n  did you mean:  " + _fmt(kind, table, sorted(ids))
    return _raise(msg + _try(hint))


def _try(hint):
    return "\n  try: %s" % hint if hint else ""


def _raise(msg):
    raise ResolveError(msg)


def search(text, table, limit=40):
    """-> [(id, name)] for `find`: everything whose name contains the text, id order."""
    want = _norm(text)
    hits = sorted((k, v) for k, v in table.items() if want in _norm(v))
    return hits[:limit]


# --- savegames -------------------------------------------------------------------------------

def save_path(text, saves_dir):
    """Resolve a bare save name to .../Saved Games/<name>.QG5.  A path is taken as given.

    Saves have no title inside the file -- the format stores the *character's* name in the hero
    object, not the slot's.  So a save's identity is its filename, and this
    matches on the stem, case-insensitively, the way a person refers to one out loud.
    """
    if os.path.sep in text or text.lower().endswith(".qg5"):
        if os.path.exists(text):
            return text
        if os.path.exists(text + ".QG5"):
            return text + ".QG5"

    found = sorted(glob.glob(os.path.join(saves_dir, "*.QG5")))
    stem = _norm(text)
    exact = [p for p in found if _norm(os.path.basename(p)[:-4]) == stem]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ResolveError("'%s' matches %d saves:\n  %s"
                           % (text, len(exact), "\n  ".join(os.path.basename(p) for p in exact)))

    part = [p for p in found if stem in _norm(os.path.basename(p)[:-4])]
    if len(part) == 1:
        return part[0]
    if len(part) > 1:
        raise ResolveError("'%s' matches %d saves - be more specific:\n  %s"
                           % (text, len(part), "\n  ".join(os.path.basename(p)[:-4]
                                                           for p in part[:12])))

    if not found:
        raise ResolveError("no savegames in %s\n  try: qg5save ls --saves DIR" % saves_dir)
    near = difflib.get_close_matches(stem, [os.path.basename(p)[:-4] for p in found], n=3, cutoff=0.4)
    msg = "no savegame called '%s' in %s" % (text, saves_dir)
    if near:
        msg += "\n  did you mean:  " + "   ".join(near)
    raise ResolveError(msg + "\n  try: qg5save ls")


def new_save_path(text, saves_dir):
    """Resolve a bare name (or a path) to the `.QG5` location a *new* save should be written to.

    Unlike `save_path`, this never looks at what already exists in `saves_dir` -- there is nothing
    to disambiguate yet, only a name to place.
    """
    if os.path.sep in text or text.lower().endswith(".qg5"):
        return text if text.lower().endswith(".qg5") else text + ".QG5"
    return os.path.join(saves_dir, text + ".QG5")
