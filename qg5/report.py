"""Rendering a save for a human (`show`) and for a program (`show --json`).

Deliberately separate from `format.py`: the parser should not know how anything is printed, and a
fuller research-oriented dump -- which prints far more, including sections this tool has no
business editing -- stays elsewhere.  What is here is the player-facing view:
who you are, what you are carrying, where you are, how far you have got.

"How far you have got" is the `rite` row, and it is derived rather than read: the engine stores no
Rite number, so the save's own `fRite*`/`pfRite*` flags are matched against the eight presets the
dead cheat console left behind (SOLVED-GAMEPLAY-ENGINE.md 2.118c).  153 of the 154 saves in this
repo's corpus match exactly one; the one that does not is a hand-edited file with every Rite flag
forced on, which is a state the game never writes.
"""
import os, struct, json

from . import names, format as fmt, inventory as inv


def _clock(engine):
    secs = struct.unpack_from("<d", engine, fmt.ENGINE_CLOCK)[0]
    day = struct.unpack_from("<I", engine, fmt.ENGINE_DAY)[0]
    h, rem = divmod(int(secs), 3600)
    return day, "%02d:%02d" % (h % 24, rem // 60)


def summary(s):
    """-> a plain dict of everything `show` reports; also the --json payload."""
    day, hhmm = _clock(s.engine)
    st = s.stats()
    hero_name = s.hero[16:32].split(b"\0")[0].decode("latin1", "replace")
    model = struct.unpack_from("<I", s.hero, 76)[0]
    containers = {}
    for place, rows in sorted(inv.by_container(s).items()):
        agg = {}
        for sid, amt in rows:
            agg[sid] = agg.get(sid, 0) + amt
        containers[names.place(place)] = [
            {"id": sid, "name": names.item(sid), "count": n} for sid, n in sorted(agg.items())]
    return {
        "file": os.path.basename(s.path),
        "path": s.path,
        "character": hero_name,
        "class": s.char_class(),
        "model": {"id": model, "name": names.CHARS.get(model, "?")},
        "scale": struct.unpack_from("<f", s.hero, fmt.HERO_SCALE)[0] / fmt.SCALE_NORMAL,
        "room": {"id": s.room, "name": names.room(s.room)},
        "day": day, "time": hhmm,
        "purse": s.purse(),
        "bank": struct.unpack_from("<I", s.engine, fmt.ENGINE_GOLD)[0],
        "rite": (lambda r: {"index": r[0], "name": r[1]} if r else None)(s.rite()),
        "score": struct.unpack_from("<I", s.blob, fmt.BLOB_SCORE)[0],
        "experience": struct.unpack_from("<I", s.blob, fmt.BLOB_XP_TOTAL)[0],
        "stats": dict(zip(fmt.STAT_NAMES, st)),
        "health": struct.unpack_from("<I", s.blob, fmt.BLOB_CUR_HEALTH)[0],
        "max_health": struct.unpack_from("<I", s.blob, fmt.BLOB_MAX_HEALTH)[0],
        "stamina": struct.unpack_from("<I", s.blob, fmt.BLOB_CUR_STAMINA)[0],
        "mana": struct.unpack_from("<I", s.blob, fmt.BLOB_CUR_MANA)[0],
        "spells": {n: lv for n, lv in s.spells() if lv},
        "belt": [names.item(b) for b in s.belt],
        "equipped": dict(zip(fmt.EQUIP_SLOTS, (names.item(e) for e in s.equipped))),
        "flags_set": [n for _i, n in names.flag_bits(s.engine)],
        "inventory": containers,
        "records": s.n_items,
    }


def _wrap(items, width=76, indent=" " * 4):
    line, out = indent, []
    for it in items:
        piece = it + ", "
        if len(line) + len(piece) > width and line.strip():
            out.append(line.rstrip())
            line = indent
        line += piece
    if line.strip():
        out.append(line.rstrip().rstrip(","))
    return out


def render(s, verbose=False):
    """The human view.  One screen unless --verbose."""
    d = summary(s)
    L = []
    L.append("%s  -  %s the %s, day %d at %s" % (d["file"], d["character"] or "(unnamed)",
                                                 d["class"], d["day"], d["time"]))
    L.append("  in %s (room %d)" % (d["room"]["name"], d["room"]["id"]))
    L.append("  health %d/%d   stamina %d   mana %d   purse %d   bank %d"
             % (d["health"], d["max_health"], d["stamina"], d["mana"], d["purse"], d["bank"]))
    L.append("  score %d   experience %d   story: %s"
             % (d["score"], d["experience"],
                d["rite"]["name"] if d["rite"] else "no Rite state matches its flags"))
    L.append("")
    L.append("  stats")
    row = []
    for n in fmt.STAT_NAMES:
        row.append("%s %d" % (n, d["stats"][n]))
    L += _wrap(row)
    if d["spells"]:
        L.append("")
        L.append("  spells")
        L += _wrap("%s %d" % (n, lv) for n, lv in d["spells"].items())
    L.append("")
    L.append("  equipped   " + ", ".join("%s=%s" % (k, v) for k, v in d["equipped"].items()))
    L.append("  belt       " + ", ".join(d["belt"]))
    L.append("")
    L.append("  inventory (%d records in %d containers)" % (d["records"], len(d["inventory"])))
    for cname, rows in d["inventory"].items():
        if not verbose and cname != names.place(0):
            L.append("    %-28s %d kind%s of item"
                     % (cname, len(rows), "" if len(rows) == 1 else "s"))
            continue
        L.append("    %s" % cname)
        L += _wrap(("%s x%d" % (r["name"], r["count"]) if r["count"] > 1 else r["name"])
                   for r in rows)
    if not verbose:
        L.append("")
        L.append("  %d flags set. --verbose for every container and flag." % len(d["flags_set"]))
    else:
        L.append("")
        L.append("  flags set (%d)" % len(d["flags_set"]))
        L += _wrap(d["flags_set"])
    return "\n".join(L)


def as_json(s):
    return json.dumps(summary(s), indent=1, ensure_ascii=False)
