#!/usr/bin/env python3
"""Altium (.SchDoc) or KiCad (.kicad_sch) project folder -> parts list and netlist as text; standard library only."""
import collections
import glob
import hashlib
import os
import re
import struct
import sys

DIRS = [(1, 0), (0, 1), (-1, 0), (0, -1)]  # pin orientation, PinConglomerate & 3
RECORD_NAMES = {"17": "power port", "18": "port", "22": "no-connect mark", "25": "net label", "29": "junction"}
MPN_KEYS = re.compile(r"^(manufacturer|mfr|mfg|mfgr)[ _.]*(part|p/?n|pn)[ _.]*(number|no|num|#)?[ _]*1?$|^mpn[ _]*1?$|^part[ _]?number$|^orderable", re.I)
DNP_TEXT = re.compile(r"^\W*(dnp|dni|dnf|dnm|n\.p\.|np|no[ -]?pop|do not (populate|place|fit|install|mount|stuff)|not (fitted|populated|placed|installed|mounted))\b", re.I)
KICAD_NODES = {"version", "generator", "generator_version", "uuid", "paper", "title_block", "lib_symbols", "junction", "no_connect", "bus_entry", "wire",
               "bus", "bus_alias", "image", "polyline", "text", "text_box", "label", "global_label", "hierarchical_label", "symbol", "sheet",
               "sheet_instances", "symbol_instances", "embedded_fonts", "embedded_files", "rectangle", "circle", "arc", "bezier", "netclass_flag",
               "directive_label", "rule_area", "table", "group"}
MFR_KEYS = re.compile(r"^(manufacturer|mfr|mfg|mfgr)([ _]?name)?[ _]*1?$", re.I)


QUIET_RECORDS = {"3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "28", "30", "31", "39", "43", "44", "45", "46", "47", "48",
                 "209", "226"}  # drawings, text, footprint links: nothing electrical
READ_RECORDS = {"1", "2", "15", "16", "17", "18", "22", "25", "27", "29", "32", "33", "34", "41"}
UNREAD_RECORDS = {"26": "bus", "37": "bus entry", "215": "harness connector", "216": "harness entry", "217": "harness type",
                  "218": "signal harness", "211": "compile mask (parts under it are excluded by Altium, kept here)", "225": "blanket"}


FIELDS = {  # the fields this reader uses, per record type; the second list is never left out by Altium
    "1": ("LOCATION.X LOCATION.Y CURRENTPARTID DISPLAYMODE LIBREFERENCE PARTCOUNT UNIQUEID COMPONENTDESCRIPTION", "UNIQUEID"),
    "2": ("OWNERINDEX OWNERPARTID OWNERPARTDISPLAYMODE DESIGNATOR NAME PINCONGLOMERATE PINLENGTH LOCATION.X LOCATION.Y HIDDENNETNAME",
          "OWNERINDEX DESIGNATOR PINCONGLOMERATE PINLENGTH"),
    "15": ("LOCATION.X LOCATION.Y XSIZE YSIZE", "XSIZE YSIZE"), "16": ("OWNERINDEX SIDE DISTANCEFROMTOP NAME", "OWNERINDEX NAME DISTANCEFROMTOP"),
    "17": ("LOCATION.X LOCATION.Y TEXT ISCROSSSHEETCONNECTOR", "TEXT"), "18": ("LOCATION.X LOCATION.Y WIDTH STYLE NAME", "WIDTH NAME"),
    "22": ("LOCATION.X LOCATION.Y", ""), "25": ("LOCATION.X LOCATION.Y TEXT", ""), "27": ("LOCATIONCOUNT", "LOCATIONCOUNT"),
    "29": ("LOCATION.X LOCATION.Y", ""), "32": ("OWNERINDEX TEXT", ""), "33": ("OWNERINDEX TEXT", "OWNERINDEX"),
    "34": ("OWNERINDEX TEXT", "OWNERINDEX"), "41": ("OWNERINDEX NAME TEXT", "")}
FIELDS = {r: (set(a.split()), set(b.split())) for r, (a, b) in FIELDS.items()}
NO_VARIANT = "[No Variations]"


class Fatal(Exception):
    """Nothing usable can be printed."""


class Notes(list):
    """Remarks for COULD NOT READ; .problems holds what makes the netlist incomplete (the run stops on them unless --allow-partial)."""

    def __init__(self):
        super().__init__()
        self.problems = []

    def stop(self, text):
        if text not in self.problems:
            self.problems.append(text)


def num(v, d=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return d


def field(d, key, default=0):
    """A number of a record; text where a number belongs means the record is damaged."""
    v = d.get(key)
    if v is None or v == "":
        return default
    try:
        return int(float(v))
    except ValueError:
        raise ValueError(f"damaged number {key}={v[:20]!r}") from None


def clean(text):
    return "".join(ch for ch in text if ord(ch) >= 32)


class UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def on_seg(px, py, x1, y1, x2, y2):
    if (x2 - x1) * (py - y1) != (y2 - y1) * (px - x1):
        return False
    return min(x1, x2) <= px <= max(x1, x2) and min(y1, y2) <= py <= max(y1, y2)


def solve(nodes, segs, juncs):
    """Geometric connectivity of one sheet: nodes (id, x, y), wire segments (id, x1, y1, x2, y2), junction points -> UF."""
    uf = UF()
    at = collections.defaultdict(list)
    for nid, x, y in nodes:
        at[(x, y)].append(nid)
    for lst in at.values():
        for n in lst[1:]:
            uf.union(lst[0], n)
    for sid, x1, y1, x2, y2 in segs:
        uf.find(sid)
        for tid, a1, b1, a2, b2 in segs:  # a wire end on another wire connects (shared end or T joint)
            if tid != sid and (on_seg(x1, y1, a1, b1, a2, b2) or on_seg(x2, y2, a1, b1, a2, b2)):
                uf.union(sid, tid)
    for jx, jy in juncs:  # a junction joins every wire through it (crossings included)
        hit = [sid for sid, x1, y1, x2, y2 in segs if on_seg(jx, jy, x1, y1, x2, y2)]
        for s in hit[1:]:
            uf.union(hit[0], s)
    for nid, x, y in nodes:
        for sid, x1, y1, x2, y2 in segs:
            if on_seg(x, y, x1, y1, x2, y2):
                uf.union(nid, sid)
    return uf


# ---- Altium ----

def cfb_stream(path, name="FileHeader"):
    """One stream of an OLE compound file (the container of .SchDoc)."""
    data = open(path, "rb").read()
    if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("not an OLE compound file (an ASCII or newer-format SchDoc?)")
    shift, mshift = struct.unpack_from("<HH", data, 30)
    ss, cutoff = 1 << shift, struct.unpack_from("<I", data, 56)[0]
    first_dir, first_mini, first_difat = (struct.unpack_from("<I", data, o)[0] for o in (48, 60, 68))

    def sector(n):
        got = data[(n + 1) * ss:(n + 2) * ss]
        if not got:
            raise ValueError(f"the file is cut short: sector {n} lies past its end")
        return got

    difat = list(struct.unpack_from("<109I", data, 76))
    n = first_difat
    while n < 0xFFFFFFFA and len(difat) < 1 << 20:
        ext = struct.unpack(f"<{ss // 4}I", sector(n))
        difat += ext[:-1]
        n = ext[-1]
    fat = []
    for s in difat:
        if s < 0xFFFFFFFA:
            fat += struct.unpack(f"<{ss // 4}I", sector(s).ljust(ss, b"\xff"))

    def chain(start, table):
        out, seen = [], set()
        while start < 0xFFFFFFFA:
            if start in seen or start >= len(table):
                raise ValueError("the file's sector chain is broken (cut short or overwritten)")
            seen.add(start)
            out.append(start)
            start = table[start]
        return out

    directory = b"".join(sector(s) for s in chain(first_dir, fat))
    entries = []
    for o in range(0, len(directory) - 127, 128):
        ln = struct.unpack_from("<H", directory, o + 64)[0]
        nm = directory[o:o + max(ln - 2, 0)].decode("utf-16-le", "replace")
        start, size = struct.unpack_from("<IQ", directory, o + 116)
        entries.append((nm, directory[o + 66], start, size if shift > 9 else size & 0xFFFFFFFF))
    if not entries:
        raise ValueError("the file has no directory (cut short?)")
    root = entries[0]
    hit = next((e for e in entries if e[0] == name and e[1] == 2), None)
    if not hit:
        raise ValueError(f"no {name} stream")
    _nm, _type, start, size = hit
    if size >= cutoff:
        out = b"".join(sector(s) for s in chain(start, fat))[:size]
    else:
        mini = b"".join(sector(s) for s in chain(root[2], fat))
        minifat = []
        for s in chain(first_mini, fat):
            minifat += struct.unpack(f"<{ss // 4}I", sector(s))
        ms = 1 << mshift
        out = b"".join(mini[s * ms:(s + 1) * ms] for s in chain(start, minifat))[:size]
    if len(out) < size:
        raise ValueError(f"the file is cut short: {name} holds {len(out)} of {size} bytes")
    return out


def altium_records(path):
    """The records of a .SchDoc as dicts of upper-cased keys (length-prefixed |KEY=VALUE| text), and the number of binary records skipped."""
    data, i, out, binary = cfb_stream(path), 0, [], 0
    while i < len(data):
        raw = struct.unpack_from("<I", data, i)[0] if i + 4 <= len(data) else 0
        length = raw & 0xFFFFFF
        i += 4
        if length == 0 or i + length > len(data):
            raise ValueError(f"record {len(out) + 1} has a damaged length: the sheet is cut short or overwritten")
        if raw >> 24:  # a binary record (binary pins): not text
            binary += 1
            i += length
            continue
        s = data[i:i + length].rstrip(b"\x00").decode("latin-1")
        i += length
        d = {}
        for tok in s.split("|"):
            k, eq, v = tok.partition("=")
            if eq and re.fullmatch(r"[%\w.]+", k, re.A):
                d[k.upper()] = v
            elif tok.strip():
                raise ValueError(f"record {len(out) + 1} is damaged (unreadable field {tok[:20]!r})")
        for k in [k for k in d if k.startswith("%UTF8%")]:  # the UTF-8 copy of a text field wins
            try:
                d[k[6:]] = d[k].encode("latin-1").decode("utf-8")
            except UnicodeError:
                d.setdefault(k[6:], d[k])  # the UTF-8 copy is not UTF-8: the plain copy of the field stands, or this text as it is
        if out and not d.get("RECORD", "").isdigit():
            raise ValueError(f"record {len(out) + 1} is damaged (no record type)")
        out.append(d)
    if not out or "HEADER" not in out[0]:
        raise ValueError("no schematic header record (not an Altium binary schematic?)")
    return out, binary


def co(d, key):
    return field(d, key) + field(d, key + "_FRAC") / 100000


def overbar(s):
    return "~" + s.replace("\\", "") if "\\" in s else s  # Altium marks an overbar with backslashes


def lost_fields(P, sheet, notes):
    """Report records that lost a field Altium always writes, or carry a used field under a damaged name (OWNERIND2X): they read as another drawing."""
    what = dict(RECORD_NAMES, **{"1": "part", "2": "pin", "15": "sheet symbol", "16": "sheet entry", "27": "wire", "32": "sheet name", "33": "sheet file name",
                                 "34": "designator", "41": "parameter"})
    for i, d in enumerate(P):
        used, always = FIELDS.get(d.get("RECORD"), (set(), set()))
        known = used | {k + "_FRAC" for k in used}
        spoilt = {u: k for k in d if k not in known for u in used if u not in d and len(u) == len(k) and sum(a != b for a, b in zip(u, k)) == 1}
        gone = sorted((always | set(spoilt)) - set(d))
        if gone:
            name = clean(d.get("TEXT") or d.get("DESIGNATOR") or d.get("NAME") or d.get("LIBREFERENCE") or "")
            notes.stop(f"{sheet}: a {what[d['RECORD']]}{' ' + name if name else ''} (record {i}) has no {', '.join(gone)}"
                       + (f" but an unknown field {', '.join(sorted(spoilt.values()))}" if spoilt else "")
                       + ": the record is damaged, and what it draws is missing or misplaced")


def altium_sheet(path, notes):
    """-> parts, nets [(pins, labels)], children [(file, entry names)], no-connect pins"""
    P, binary = altium_records(path)
    sheet = os.path.basename(path)
    if binary:
        notes.stop(f"{sheet}: {binary} binary record(s) (binary pins) are not read; the pins they hold are missing")
    lost_fields(P, sheet, notes)
    comps = {i: d for i, d in enumerate(P) if d.get("RECORD") == "1"}
    owner = lambda d: field(d, "OWNERINDEX", -99) + 1  # record 0 is the file header
    des, params, drawn = {}, collections.defaultdict(dict), set()
    for d in P:
        o = owner(d)
        if o in comps:
            if d.get("RECORD") == "34":
                text = d.get("TEXT", "?")
                if any(ord(ch) < 32 for ch in text):  # Altium marks a designator that repeats another part's with a control character
                    text = "".join(ch for ch in text if ord(ch) >= 32) + "(dup)"
                    notes.append(f"{sheet}: designator {text[:-5]} is used twice in the design; the second part is listed as {text}")
                unit = (text, field(comps[o], "CURRENTPARTID", 1))
                if unit in drawn and not text.endswith(("?", "(dup)")):  # the same unit of one designator twice: two parts under one name
                    notes.append(f"{sheet}: designator {text} is used twice on this sheet; the second part is listed as {text}(dup)")
                    text += "(dup)"
                drawn.add(unit)
                des[o] = text
            elif d.get("RECORD") == "41" and d.get("NAME"):
                params[o][d["NAME"]] = d.get("TEXT", "")
    kinds = collections.Counter(d.get("RECORD") for d in P)
    for rec, what in UNREAD_RECORDS.items():
        if kinds[rec]:
            notes.append(f"{sheet}: {kinds[rec]} {what} object(s) are not read; nets that run through them are incomplete")
    for rec in sorted(set(kinds) - READ_RECORDS - QUIET_RECORDS - set(UNREAD_RECORDS) - {None}, key=int):
        notes.append(f"{sheet}: {kinds[rec]} record(s) of type {rec} are unknown to this reader and not read")
    offsheet = sum(1 for d in P if d.get("RECORD") == "17" and d.get("ISCROSSSHEETCONNECTOR") == "T")
    if offsheet:
        notes.append(f"{sheet}: {offsheet} off-sheet connector(s) are read as global power ports of their name")
    parts, placed = {}, collections.defaultdict(set)
    for i, c in comps.items():
        p, name = params[i], des.get(i, "?")
        if name in ("?", "") or name.endswith("?"):
            notes.append(f"{sheet}: a {c.get('LIBREFERENCE', 'component')} has no designator ({name!r})")

        def resolved(v, depth=0):  # '=Name' shows another parameter's text
            while v.startswith("=") and v[1:] in p and depth < 4:
                v, depth = p[v[1:]], depth + 1
            return v
        value = next((resolved(p[k]) for k in ("ValueDisplayed", "Value") if p.get(k) and not resolved(p[k]).startswith("=")), "")
        mpn = next((resolved(v) for k, v in p.items() if MPN_KEYS.match(k) and v and not resolved(v).startswith("=")), "")
        mfr = next((resolved(v) for k, v in p.items() if MFR_KEYS.match(k) and v and not resolved(v).startswith("=")), "")
        comment = resolved(p.get("Comment", ""))
        placed[name].add(field(c, "CURRENTPARTID", 1))
        prev = parts.get(name)
        if prev and prev["lib"] != c.get("LIBREFERENCE", ""):
            notes.append(f"{sheet}: designator {name} is used by two different symbols ({prev['lib']}, {c.get('LIBREFERENCE', '')})")
        parts.setdefault(name, dict(lib=c.get("LIBREFERENCE", ""), desc=c.get("COMPONENTDESCRIPTION", ""), value=value, mpn=mpn,
                                    mfr=mfr, comment="" if comment.startswith("=") else comment,
                                    units=max(field(c, "PARTCOUNT", 2) - 1, 1), uids=set()))["uids"].add(c.get("UNIQUEID", ""))
    nodes, pinof, labelof, hidden, unnamed = [], {}, {}, 0, 0
    absent = lambda d, *keys: [k for k in keys if d.get(k) in (None, "")]
    for i, d in enumerate(P):
        r = d.get("RECORD")
        x, y = round(co(d, "LOCATION.X")), round(co(d, "LOCATION.Y"))
        if r in ("17", "18", "22", "25", "29") and len(absent(d, "LOCATION.X", "LOCATION.Y")) == 2:  # Altium leaves out a coordinate that is 0
            notes.stop(f"{sheet}: a {RECORD_NAMES[r]}{' ' + clean(d.get('TEXT', d.get('NAME', ''))) if r != '29' else ''} has no position in its record "
                       "(it would sit on the sheet's corner): the record is damaged, and the net it belongs to is wrong")
        if r == "2" and owner(d) not in comps and "OWNERINDEX" in d:
            notes.stop(f"{sheet}: pin {d.get('DESIGNATOR', '?')} ({overbar(d.get('NAME', ''))}) belongs to no part of the sheet: the record of its part is damaged, "
                       "and the part and its pins are missing")
        if r == "25" and not clean(d.get("TEXT", "")).strip():
            unnamed += 1
        if r == "2" and owner(d) in comps:
            c = comps[owner(d)]
            # a symbol stores the pins of all its parts and display modes: keep only what this placement draws
            if field(d, "OWNERPARTID", -1) not in (-1, 0, field(c, "CURRENTPARTID", 1)):
                continue
            if field(d, "OWNERPARTDISPLAYMODE") != field(c, "DISPLAYMODE"):
                continue
            lost = [k for k in absent(d, "LOCATION.X", "LOCATION.Y") if field(c, k)]  # the part is not at 0 there, so neither is its pin
            if lost:
                notes.stop(f"{sheet}: pin {d.get('DESIGNATOR', '?')} of {des.get(owner(d), '?')} has no {' and '.join(lost)} in its record (the record is "
                           "damaged): the pin is read at the sheet's edge and is missing from its net")
            cong = field(d, "PINCONGLOMERATE")
            dx, dy = DIRS[cong & 3]
            ln = co(d, "PINLENGTH")
            nid = ("pin", i)
            nodes.append((nid, round(co(d, "LOCATION.X") + dx * ln), round(co(d, "LOCATION.Y") + dy * ln)))
            pinof[nid] = (des.get(owner(d), "?"), d.get("DESIGNATOR", ""), overbar(d.get("NAME", "")))
            if cong & 4 and d.get("HIDDENNETNAME"):  # a hidden pin joins the net it names
                labelof[nid] = ("PWR", d["HIDDENNETNAME"])
                hidden += 1
        elif r == "17":
            nodes.append((("pwr", i), x, y)); labelof[("pwr", i)] = ("PWR", clean(d.get("TEXT", "")))
        elif r == "25":
            nodes.append((("net", i), x, y)); labelof[("net", i)] = ("NET", clean(d.get("TEXT", "")))
            if re.search(r"\[\d+\.\.\d+\]", d.get("TEXT", "")):
                notes.append(f"{sheet}: bus label {d.get('TEXT')} is not expanded into its nets")
        elif r == "18":  # a port connects at both ends
            w, vert = co(d, "WIDTH"), field(d, "STYLE") >= 4
            far = (x, round(co(d, "LOCATION.Y") + w)) if vert else (round(co(d, "LOCATION.X") + w), y)
            for k, pt in enumerate(((x, y), far)):
                nodes.append((("port", i, k), *pt)); labelof[("port", i, k)] = ("PORT", clean(d.get("NAME", "")))
        elif r == "22":
            nodes.append((("noerc", i), x, y))
    twice = collections.Counter((d, n) for d, n, _nm in pinof.values() if n)
    for (d, n), k in sorted(twice.items()):
        if k > 1:
            notes.append(f"{sheet}: {d} has {k} pins numbered {n}; all are kept under that number")
    if unnamed:
        notes.append(f"{sheet}: {unnamed} net label(s) without text: left empty in the drawing, or the name was lost; their nets carry no name from them")
    if hidden:
        notes.append(f"{sheet}: {hidden} hidden pin(s) are joined to the net their symbol names; check them, they do not show on the drawing")
    children = []
    for i, d in enumerate(P):
        if d.get("RECORD") != "15":
            continue
        x, y, xs, ys = (round(co(d, k)) for k in ("LOCATION.X", "LOCATION.Y", "XSIZE", "YSIZE"))
        fname = next((e.get("TEXT", "") for e in P if e.get("RECORD") == "33" and owner(e) == i), "")
        sname = next((e.get("TEXT", "") for e in P if e.get("RECORD") == "32" and owner(e) == i), "")
        if "repeat(" in (fname + sname).lower():
            notes.append(f"{sheet}: sheet symbol {sname} repeats a channel ({fname}); its copies are read once, without channel suffixes")
        names = []
        for j, e in enumerate(P):
            if e.get("RECORD") == "16" and owner(e) == i:
                side, dist = field(e, "SIDE"), field(e, "DISTANCEFROMTOP") * 10 + field(e, "DISTANCEFROMTOP_FRAC1") / 100000
                dist = round(dist)
                pt = {0: (x, y - dist), 1: (x + xs, y - dist), 2: (x + dist, y), 3: (x + dist, y - ys)}[side]
                nodes.append((("entry", j), *pt)); labelof[("entry", j)] = ("ENTRY", fname + "\t" + e.get("NAME", ""))
                names.append(e.get("NAME", ""))
        children.append((fname, names))
    segs = []
    for i, d in enumerate(P):
        if d.get("RECORD") == "27":
            n = field(d, "LOCATIONCOUNT")
            if n > 10_000:
                notes.stop(f"{sheet}: a wire announces {n} points (LOCATIONCOUNT): the record is damaged")
                d["LOCATIONCOUNT"] = "0"
                continue
            more = sorted(k for k in d if re.fullmatch(r"[XY]\d+", k) and int(k[1:]) > n)
            if more and n >= 2:
                notes.stop(f"{sheet}: a wire from ({field(d, 'X1')}, {field(d, 'Y1')}) announces {n} points and holds {', '.join(more)} too: the record is damaged "
                           "and the wire is read too short")
            if n < 2:
                notes.stop(f"{sheet}: a wire has {n} point(s) in its record (LOCATIONCOUNT): the record is damaged and its net is cut")
            for axis in "XY":  # a wire that is at 0 in one corner and not in the next runs to the sheet's edge: a lost field, not a drawing
                have = [d.get(f"{axis}{k}") not in (None, "") for k in range(1, n + 1)]
                if any(have) and not all(have):
                    gone = ", ".join(f"{axis}{k + 1}" for k, h in enumerate(have) if not h)
                    notes.stop(f"{sheet}: a wire from ({field(d, 'X1')}, {field(d, 'Y1')}) has no {gone} in its record (the record is damaged): "
                               "it is read as running to the sheet's edge, which joins or cuts nets wrongly")
            pts = [(round(co(d, f"X{k}")), round(co(d, f"Y{k}"))) for k in range(1, n + 1)]
            segs += [(("seg", i, k), *pts[k], *pts[k + 1]) for k in range(len(pts) - 1)]
    juncs = [(round(co(d, "LOCATION.X")), round(co(d, "LOCATION.Y"))) for d in P if d.get("RECORD") == "29"]
    uf = solve(nodes, segs, juncs)
    nets = collections.defaultdict(lambda: (set(), set()))
    marked = {uf.find(nid) for nid, _x, _y in nodes if nid[0] == "noerc"}
    for nid, _x, _y in nodes:
        r = uf.find(nid)
        if nid in pinof:
            nets[r][0].add(pinof[nid])
        if nid in labelof and labelof[nid][1]:
            nets[r][1].add(labelof[nid])
    nc = {pin for r, (pins, _l) in nets.items() if r in marked for pin in pins}
    return parts, list(nets.values()), children, nc, placed


def project_text(path, notes):
    """The text of a .PrjPcb; a file that is not a project file stops the run, one that is cut short is a problem."""
    name = os.path.basename(path)
    try:
        raw = open(path, "rb").read()
    except OSError as e:
        raise Fatal(f"{name}: the project file could not be read ({e})") from None
    way_out = ("It decides the net scope and which parts are fitted. Restore it; or move it out of the folder to read the sheets without it "
               "(net scope is then assumed and no part is marked NOT FITTED)")
    if not raw.strip(b" \t\r\n\0"):
        raise Fatal(f"{name}: the project file is empty. {way_out}")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw[:400].count(0) > 100:  # saved as UTF-16 by another editor
        try:
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le" if raw[1:2] == b"\0" else "utf-16-be")
        except UnicodeError as e:
            raise Fatal(f"{name}: the project file looks like UTF-16 text and cannot be decoded ({e}). {way_out}") from None
        notes.append(f"{name}: the project file is saved as UTF-16 (Altium writes 8-bit text); it was converted and read")
    else:
        text = raw[3:].decode("latin-1") if raw[:3] == b"\xef\xbb\xbf" else raw.decode("latin-1")  # Altium writes a UTF-8 mark first
    if not re.search(r"^\[Design\]\s*$", text, re.M) or not re.search(r"^\[Document\d+\]\s*$", text, re.M):
        raise Fatal(f"{name}: not an Altium project file (no [Design] and [Document] sections): damaged or overwritten. {way_out}")
    last = re.findall(r"^\[([^\]\r\n]+)\]\s*$", text, re.M)[-1]
    if re.fullmatch(r"Design|Document\d+|ProjectVariant\d+", last) or not text.endswith("\n"):
        notes.stop(f"{name}: the project file ends in its section [{last}]{'' if text.endswith(chr(10)) else ', in the middle of a line'}; Altium writes "
                   "further sections after the documents and variants, so the file is cut short: sheets or assembly variants may be lost")
    return text


def variations(text, notes, want=None, name="the project file"):
    """The assembly variant to follow: (its name, [(designator text, UniqueId path, kind)], how it was chosen, any variant exists); kind 1 = not fitted, 2 = alternate part."""
    found = []
    for sec in re.finditer(r"^\[([^\]\r\n]+)\]\s*$(.*?)(?=^\[|\Z)", text, re.S | re.M):
        if re.search(r"^(?:Variation\d+|VariationCount)=", sec.group(2), re.M) and not re.fullmatch(r"ProjectVariant\d+", sec.group(1)):
            notes.stop(f"{name}: section [{sec.group(1)}] holds assembly variations but is no [ProjectVariant...] section: its name is damaged, and the NOT FITTED "
                       "marks of that variant are lost")
    for sec in re.finditer(r"^\[ProjectVariant\d+\]\s*$(.*?)(?=^\[|\Z)", text, re.S | re.M):
        body = sec.group(1)
        desc = re.search(r"^Description=(.*)$", body, re.M)
        desc = desc.group(1).strip() if desc else ""
        lines = re.findall(r"^Variation\d+=(.+)$", body, re.M)
        count = re.search(r"^VariationCount=(\d+)\s*$", body, re.M)
        if count is None or int(count.group(1)) != len(lines):
            notes.stop(f"{name}: assembly variant '{desc}' announces {count.group(1) if count else 'no number of'} variations and holds {len(lines)}: "
                       "the project file is cut short or damaged, so NOT FITTED marks are incomplete")
        out = []
        for line in lines:
            f = {k: v.strip() for k, _eq, v in (t.partition("=") for t in line.split("|"))}
            if f.get("Kind") not in ("0", "1", "2"):
                notes.stop(f"{name}: the entry for {f.get('Designator', '?')} in assembly variant '{desc}' has "
                           f"{'the unknown kind ' + repr(f['Kind']) if 'Kind' in f else 'no kind'} (0 = changed parameters, 1 = not fitted, 2 = other part): "
                           "the entry is damaged, and whether the part is fitted is unknown")
            out.append((f.get("Designator", ""), [u for u in f.get("UniqueId", "").split("\\") if u], f.get("Kind", "")))
        found.append((desc, out))
    every = lambda how: (NO_VARIANT, [], how, True)
    if want and want.lower() == NO_VARIANT.lower() and found:
        return every("chosen with --variant: every part is fitted")
    if not found:
        if want and want.lower() != NO_VARIANT.lower():
            raise Fatal(f"--variant {want}: {name} has no assembly variant")
        return "", [], "", False
    names = [d for d, _o in found]

    def pick(wanted, how):
        hit = [v for v in found if v[0].lower() == wanted.lower()]
        if len({str(v[1]) for v in hit}) > 1:
            notes.stop(f"{name}: {len(hit)} assembly variants are named '{hit[0][0]}' and differ; the first is followed, so NOT FITTED marks may be wrong")
        rest = [x for x in names if x.lower() != wanted.lower()]
        return hit[0][0], hit[0][1], how + ("; other variants: " + ", ".join(f"'{x}'" for x in rest) + ", choose with --variant" if rest else ""), True

    current = re.search(r"^CurrentVariant=(.*)$", text, re.M)
    current = current.group(1).strip() if current else ""
    if want:
        if want.lower() not in {x.lower() for x in names}:
            raise Fatal(f"--variant {want}: no such assembly variant; {name} has: {', '.join(repr(x) for x in names)} and '{NO_VARIANT}'")
        return pick(want, "chosen with --variant")
    if current.lower() in {x.lower() for x in names} and current:
        return pick(current, "the project's current variant")
    if current and current.lower() != NO_VARIANT.lower():
        notes.stop(f"{name}: the project's current variant '{current}' is not among its variants ({', '.join(repr(x) for x in names)}): which parts are fitted is "
                   "unknown. Choose one with --variant")
    left_out = "; ".join(f"'{d}' leaves out {', '.join(sorted({t for t, _u, k in out if k == '1'}, key=des_key)) or 'no part'}" for d, out in found)
    notes.append(f"the project selects no assembly variant, so every part counts as fitted, as in Altium. It does define {len(found)}: {left_out}. "
                 "If the board is built to one of them, run again with --variant <name>")
    return every("the project selects no variant: every part is fitted")


def apply_variant(parts, entries, copies, complete, notes, has_variants=True):
    """Mark NOT FITTED as Altium does: a variant entry means the part with its UniqueId, whatever designator text the entry carries."""
    by_uid = collections.defaultdict(list)
    for d, p in parts.items():
        for u in p["uids"]:
            if u:
                by_uid[u].append(d)
    shared = {u: sorted(ds, key=des_key) for u, ds in by_uid.items() if len(ds) > 1}
    paths, stale, alternate, unclear = collections.defaultdict(set), [], [], []
    for text, path, kind in entries:
        hit = by_uid.get(path[-1], []) if path else ([text] if text in parts else [])
        if len(hit) > 1:  # parts copied without new UniqueIds: the entry's designator text is all that tells them apart
            hit = [text] if text in hit else []
            if not hit and kind == "1":
                unclear.append((text, shared[path[-1]]))
                continue
        if kind == "1" and hit:
            paths[hit[0]].add(tuple(path))
        elif kind == "1":
            stale.append(text)
        elif kind == "2" and hit:
            alternate.append(hit[0])
    some = []
    for d, seen in paths.items():
        if len(seen) < copies.get(parts[d]["sheet"].lower(), 1):  # a sheet placed n times: the entry names one copy
            some.append(d)
        else:
            parts[d]["dnp"] = True
    if shared and has_variants:
        notes.append("parts that share one UniqueId (copied without Altium's 'reset duplicate UIDs'): "
                     + "; ".join(" = ".join(ds) for ds in shared.values())
                     + ". A variant entry for one of them is told apart only by the designator text it carries; check their NOT FITTED marks")
    for text, ds in unclear:
        notes.append(f"a variant entry marks '{text}' as not fitted, but its UniqueId belongs to {', '.join(ds)} and none carries that designator: "
                     "none is marked, and whether they are fitted is unknown")
    if some:
        notes.append(f"not fitted in only some copies of a repeated sheet, listed as fitted: {', '.join(sorted(some, key=des_key))}")
    if stale:
        why = "point at parts that are no longer on the schematic" if complete else "match no part on the sheets read (they may sit on a sheet not read)"
        notes.append(f"{len(stale)} entr(ies) of the assembly variant ({', '.join(stale)}) {why}: no part has their UniqueId. "
                     "They are ignored, so a part that now carries such a designator counts as fitted")
    if alternate:
        notes.append(f"the assembly variant fits another part in place of: {', '.join(sorted(alternate, key=des_key))}; the schematic's part is listed")


def maybe_not_fitted(parts, notes):
    """Name the parts whose value or comment is only 'NC': not fitted on many drawings, but not said; they stay fitted."""
    said = sorted((d for d, p in parts.items() if not p["dnp"] and any(re.fullmatch(r"\W*N[./]?C\W*", p.get(k) or "", re.I) for k in ("value", "comment"))), key=des_key)
    if said:
        notes.append(f"possibly not fitted: the drawing shows only 'NC' as value or comment of {', '.join(said)}. That often means not fitted, but also not connected or "
                     "normally closed: they are listed as fitted. Treat a statement that depends on one of them being fitted as medium confidence at most, and ask")


def own_text_dnp(parts, notes):
    """Mark the parts whose own value or comment says they are not fitted (DNP, DNI, 'do not populate'); returns their designators."""
    said = sorted((d for d, p in parts.items() if not p["dnp"] and any(DNP_TEXT.match(p.get(k) or "") for k in ("value", "comment"))), key=des_key)
    for d in said:
        parts[d]["dnp"] = True
    if said:
        notes.append(f"marked NOT FITTED because their own value or comment says so (DNP, DNI, 'do not populate' ...): {', '.join(said)}")
    return said


def unreadable(folder, notes):
    """A subfolder that cannot be opened may hold sheets: the search below the folder would pass over it in silence."""
    def seen(e):
        notes.stop(f"{os.path.relpath(e.filename, folder)}: this subfolder cannot be opened ({e.strerror}); sheets in it are missing")
    for _ in os.walk(folder, onerror=seen):
        pass


def altium_project(folder, only=(), want_variant=None):
    notes = Notes()
    unreadable(folder, notes)
    found = sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*.[Ss][Cc][Hh][Dd][Oo][Cc]"), recursive=True))
    sheets = [s for s in found if not only or any(o.lower() in os.path.basename(s).lower() for o in only)]
    if not sheets:
        raise Fatal(f"--only {' '.join(only)} matches none of the {len(found)} sheet(s): {', '.join(os.path.basename(s) for s in found)}")
    prj = sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*.[Pp][Rr][Jj][Pp][Cc][Bb]"), recursive=True))
    mode, variant, entries, listed, how, has_variants, compiled = 3, "", [], None, "", False, None
    if len(prj) > 1:
        notes.append(f"{len(prj)} project files found; scope and variants are taken from {os.path.basename(prj[0])}")
    if want_variant and not prj:
        raise Fatal(f"--variant {want_variant}: no .PrjPcb project file below {folder}, so there is no assembly variant to choose")
    if prj:
        text = project_text(prj[0], notes)
        m = re.search(r"^HierarchyMode=(\d)", text, re.M)
        mode = int(m.group(1)) if m else 0
        if mode > 4:
            raise Fatal(f"{os.path.basename(prj[0])}: HierarchyMode={mode} is no net scope Altium knows (0 to 4): the project file is damaged")
        listed = {os.path.basename(p.replace("\\", "/")).lower(): os.path.basename(p.replace("\\", "/"))
                  for p in re.findall(r"^DocumentPath=(.+?\.SchDoc)\s*$", text, re.M | re.I)}
        variant, entries, how, has_variants = variations(text, notes, want_variant, os.path.basename(prj[0]))
        structure = glob.glob(glob.escape(os.path.splitext(prj[0])[0]) + ".[Pp][Rr][Jj][Pp][Cc][Bb][Ss][Tt][Rr][Uu][Cc][Tt][Uu][Rr][Ee]")
        if structure:  # the sheet list Altium wrote when it last compiled the project
            try:
                rows = open(structure[0], encoding="latin-1").read()
            except OSError as e:
                notes.append(f"{os.path.basename(structure[0])}: could not be read ({e}); the compiled sheet list is not used")
            else:
                compiled = {os.path.basename(f.replace("\\", "/")).lower() for f in re.findall(r"\|FileName=([^|\r\n]+)", rows)} or None
    data, byname, bytes_of = {}, {}, {}
    for s in sheets:
        base = os.path.basename(s)
        if listed and base.lower() not in listed and not only:
            notes.append(f"{base}: in the folder but not in the project file; not read")
            continue
        if base.lower() in byname:
            notes.stop(f"{base}: two files of this name ({byname[base.lower()]} and {s}); only the first is read")
            continue
        byname[base.lower()] = s
        try:
            digest = hashlib.sha256(open(s, "rb").read()).hexdigest()
            if digest in bytes_of:
                notes.stop(f"{base}: the same file as {bytes_of[digest]} under another name; read once")
                continue
            bytes_of[digest] = base
            data[base] = altium_sheet(s, notes)
        except (OSError, ValueError, struct.error, IndexError, KeyError) as e:
            notes.stop(f"{base}: could not be read ({e}); every part and net on it is missing")
    if not data:
        raise Fatal("no sheet could be read:\n  " + "\n  ".join(notes.problems))
    everything = {os.path.basename(s).lower() for s in found}
    if listed:
        for low in sorted(set(listed) - everything):
            f = listed[low]
            if compiled and low not in compiled and everything & compiled:  # Altium's own compiled sheet list leaves it out
                notes.append(f"{f}: named in the project file, not found in the folder, and absent from the compiled sheet list (.PrjPcbStructure, "
                             f"{len(compiled)} sheets): it was not part of the compiled design, so it is taken as a drawing without parts. "
                             "If it did hold parts, they and their nets are missing")
                continue
            notes.stop(f"{f}: named in the project file but not found in the folder; its parts and nets are missing, and if it is the top sheet "
                       "the net scope may be wrong. If it holds only a drawing (block diagram, title page, notes), nothing electrical is lost: "
                       "say so to the user and add --allow-partial; if it holds parts, get the file")
    if only:
        total = len(set(listed) & everything) if listed else len(found)
        notes.append(f"--only: {len(data)} of {total} sheets read; a net that leaves these sheets ends at their edge, and parts of the other sheets are absent")
    has_entries = any(names for v in data.values() for _f, names in v[2])
    has_ports = any(k == "PORT" for v in data.values() for _pins, labels in v[1] for k, _n in labels)
    if mode == 0:  # Altium's automatic scope
        mode = 2 if has_entries else 1 if has_ports else 3
    global_kinds = {1: {"PWR", "PORT"}, 3: {"PWR", "PORT", "NET"}}.get(mode, {"PWR"})
    uf, byname, lower = UF(), {}, {f.lower(): f for f in data}
    used = collections.Counter()
    for sheet, v in data.items():
        for f, _names in v[2]:
            used[f.lower()] += 1
            if f and f.lower() not in lower:
                (notes.append if only else notes.stop)(f"{sheet}: sheet symbol points to {f}, which was not read; its nets end at the sheet symbol")
        for i, (_pins, labels) in enumerate(v[1]):
            uf.find((sheet, i))
            for kind, name in labels:
                name = name.lower()  # Altium net names are case-insensitive
                if kind in global_kinds:
                    key = ("G", name)
                    if kind == "PWR":  # a net label of the same name on the same sheet is the same net
                        if ("L", sheet, name) in byname:
                            uf.union(byname[("L", sheet, name)], (sheet, i))
                        byname[("L", sheet, name)] = (sheet, i)
                elif kind == "ENTRY":  # a sheet entry meets the port of the same name on its child sheet
                    f, n = name.split("\t")
                    key = ("P", lower.get(f.lower(), f), n.lower())
                elif kind == "PORT":
                    key = ("P", sheet, name)
                else:  # a net label always joins the same label on its own sheet
                    key = ("L", sheet, name)
                if key in byname:
                    uf.union(byname[key], (sheet, i))
                byname[key] = (sheet, i)
    for f, n in used.items():
        if n > 1 and f in lower:
            notes.append(f"{lower[f]} is placed {n} times (multi-channel); its parts and nets are read once, so the copies' nets are merged")
    merged = collections.defaultdict(lambda: (set(), set(), set()))
    for sheet, v in data.items():
        for i, (pins, labels) in enumerate(v[1]):
            m = merged[uf.find((sheet, i))]
            m[0].update(pins); m[1].update(labels); m[2].add(sheet.rsplit(".", 1)[0])
    parts, nc, placed = {}, set(), collections.defaultdict(set)
    for sheet, v in data.items():
        nc |= v[3]
        for d, p in v[0].items():
            prev = parts.get(d)
            if prev and (prev["lib"] != p["lib"] or placed[d] & v[4][d]) and not d.endswith("?"):  # not the next unit of one part: a second part
                notes.stop(f"designator {d} is used by two parts (sheets {prev['sheet']} and {sheet}); their pins are mixed under one name")
            if prev:
                prev["uids"] |= p["uids"]
            parts.setdefault(d, dict(p, sheet=sheet.rsplit(".", 1)[0], dnp=False))
        for d, ids in v[4].items():
            placed[d] |= ids
    apply_variant(parts, entries, {k.rsplit(".", 1)[0]: n for k, n in used.items()}, not only and not notes.problems, notes, has_variants)
    said = own_text_dnp(parts, notes)
    maybe_not_fitted(parts, notes)
    for d, p in parts.items():
        missing = sorted(set(range(1, p["units"] + 1)) - placed[d])
        if missing and len(placed[d]) < p["units"]:
            notes.append(f"{d} ({p['lib']}): unit(s) {missing} of {p['units']} are not placed on any sheet; the pins of those units are absent from the netlist")
    scope = {1: "ports and power ports global, net labels local to a sheet", 2: "hierarchical: sheet entries meet child ports",
             3: "net labels, ports and power ports global", 4: "hierarchical: sheet entries meet child ports"}[mode]
    by_text = " and parts whose own value or comment says so" if said else ""
    fitted = (f". NOT FITTED: per assembly variant '{variant}' of the project file ({how}){by_text}" if has_variants
              else ". The project file has no assembly variant: every part counts as fitted" + (", except parts whose own value or comment says otherwise" if said else ""))
    if not prj:
        scope = "no .PrjPcb found, so net labels, ports and power ports are assumed global"
        fitted = (". FITTED OR NOT IS UNKNOWN: without a project file there is no assembly variant; only parts whose own value or comment says so "
                  f"(DNP, DNI, 'do not populate') are marked NOT FITTED ({len(said)} here), every other part is listed as fitted")
        with_pins = {pd for pins, _l, _s in merged.values() for pd, _n, _nm in pins}
        pinless = sorted((d for d in parts if d not in with_pins), key=des_key)
        notes.append("no project file: net scope is an assumption, and which parts are fitted is unknown (a bill of materials would say); "
                     "nothing is marked NOT FITTED from an assembly variant"
                     + (f". Parts without any pin are not electrical (fiducials, logos, holes, labels) and are often not fitted: {', '.join(pinless)}" if pinless else ""))
    return parts, list(merged.values()), nc, f"Altium .SchDoc files ({len(data)} sheets). Net scope: {scope}{fitted}", notes


# ---- KiCad ----

def sexpr(text):
    """Parse a KiCad s-expression file into nested lists of strings."""
    tok = re.compile(r'\(|\)|"((?:[^"\\]|\\.)*)"|([^\s()"]+)')
    stack, cur = [], []
    for m in tok.finditer(text):
        t = m.group(0)
        if t == "(":
            stack.append(cur); cur = []
        elif t == ")":
            if not stack:
                raise ValueError("a closing parenthesis too many: the file is damaged")
            done, cur = cur, stack.pop()
            cur.append(done)
        elif m.group(1) is not None:
            cur.append(re.sub(r"\\(.)", r"\1", m.group(1)))
        else:
            cur.append(t)
    if stack:
        raise ValueError(f"{len(stack)} parenthes(es) never close: the file is cut short")
    if not cur or not isinstance(cur[0], list) or cur[0][:1] != ["kicad_sch"]:
        raise ValueError("not a KiCad schematic (no kicad_sch at its start)")
    return cur[0]


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def kid(node, name, default=None):
    k = kids(node, name)
    return k[0] if k else default


def mm(v):
    try:
        return round(float(v) * 10000)  # 0.1 µm grid: exact for KiCad's coordinates
    except (TypeError, ValueError):
        raise ValueError(f"damaged number {str(v)[:20]!r} where a coordinate belongs") from None


def at_of(node, what):
    """The (at x y [angle]) of a KiCad node; a node without one is damaged."""
    at = kid(node, "at")
    if at is None or len(at) < 3:
        raise ValueError(f"{what} has no position (at x y)")
    mm(at[1]), mm(at[2])
    return at


def kicad_sheet(path, cache):
    if path not in cache:
        cache[path] = sexpr(open(path, encoding="utf-8-sig").read())  # a byte-order mark written by another editor is no damage
    return cache[path]


KICAD_INSIDE = {  # the keywords this reader looks for inside a node: one spelled a single character off would be passed over in silence
    "lib_symbols": "symbol", "symbol": "symbol pin power extends property unit mirror dnp on_board lib_id lib_name convert body_style instances", "pin": "number name hide",
    "sheet": "pin property instances", "instances": "project", "project": "path", "path": "reference unit", "wire": "pts"}


def damaged_keywords(node):
    """The first keyword below a node that is one character away from one this reader uses there and is none itself, or None."""
    used = KICAD_INSIDE.get(node[0], "").split()
    for c in node[1:]:
        if not (isinstance(c, list) and c and isinstance(c[0], str)):
            continue
        near = next((u for u in used if c[0] not in used and len(u) == len(c[0]) and sum(a != b for a, b in zip(u, c[0])) == 1), None)
        if near:
            return f"'{c[0]}' where '{near}' belongs, inside '{node[0]}'"
        deeper = damaged_keywords(c)
        if deeper:
            return deeper
    return None


def kicad_lib_pins(root):
    """lib symbol name -> [(unit, style, x, y, number, name)], with inherited symbols resolved, and the set of power symbols"""
    out, power, ext = {}, set(), {}
    for sym in kids(kid(root, "lib_symbols", []), "symbol"):
        name, pins = sym[1], []
        if kid(sym, "power") is not None:
            power.add(name)
        if kid(sym, "extends"):
            ext[name] = kid(sym, "extends")[1]
        for sub in kids(sym, "symbol"):
            m = re.search(r"_(\d+)_(\d+)$", sub[1])
            unit, style = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
            for pin in kids(sub, "pin"):
                at = at_of(pin, f"a pin of library symbol {name}")
                if kid(pin, "number") is None or len(kid(pin, "number")) < 2:
                    raise ValueError(f"a pin of library symbol {name} has no number")
                pins.append((unit, style, float(at[1]), float(at[2]), kid(pin, "number", ["", ""])[1], kid(pin, "name", ["", ""])[1],
                             kid(pin, "hide") is not None or "hide" in pin, pin[1] if len(pin) > 1 and isinstance(pin[1], str) else ""))
        out[name] = pins
    for name, base in ext.items():
        out[name] = out.get(base.split(":")[-1], out.get(base, []))
        if base in power or base.split(":")[-1] in power:
            power.add(name)
    return out, power


def kicad_project(folder, only=()):
    notes, cache, bad = Notes(), {}, set()
    unreadable(folder, notes)
    if only:
        raise Fatal("--only works on Altium projects; a KiCad project is read whole")
    files = sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*.kicad_sch"), recursive=True))
    files = [f for f in files if "-backups" not in f and not os.path.basename(f).startswith("_autosave")]
    children = set()
    for f in files:
        try:
            kicad_sheet(f, cache)
        except (OSError, UnicodeError, ValueError) as e:
            bad.add(os.path.normpath(f))
            notes.stop(f"{os.path.basename(f)}: could not be read ({e}); its parts and nets are missing")
    files = [f for f in files if os.path.normpath(f) not in bad]
    if not files:
        raise Fatal("no sheet could be read:\n  " + "\n  ".join(notes.problems))
    for f in files:
        for sh in kids(kicad_sheet(f, cache), "sheet"):
            for p in kids(sh, "property"):
                if p[1] in ("Sheetfile", "Sheet file"):
                    children.add(os.path.normpath(os.path.join(os.path.dirname(f), p[2])))
    roots = [f for f in files if os.path.normpath(f) not in children]
    pro = {os.path.splitext(p)[0] for p in glob.glob(os.path.join(glob.escape(folder), "**", "*.kicad_pro"), recursive=True)}
    named = [f for f in roots if os.path.splitext(f)[0] in pro]
    if len(roots) > 1 and named:
        notes.append(f"sheets outside the project's hierarchy are not read: {[os.path.basename(f) for f in roots if f not in named]}")
        roots = named
    elif len(roots) > 1:
        notes.append(f"{len(roots)} top sheets and no matching .kicad_pro: all are read as one design")
    parts, nc_pins, count, drawn, hidden = {}, set(), [0], {}, [0]
    guf, gkey, netrec = UF(), {}, {}

    def join(key, node):
        if key in gkey:
            guf.union(gkey[key], node)
        gkey[key] = node

    def walk(path, inst, label, trail):
        if path in trail:
            notes.append(f"{os.path.basename(path)} contains itself; the loop is cut")
            return
        if os.path.normpath(path) in bad:
            return
        try:
            root = kicad_sheet(path, cache)
        except (OSError, UnicodeError, ValueError) as e:
            notes.stop(f"{os.path.basename(path)} (sheet {label}): could not be read ({e}); its parts and nets are missing")
            return
        before = set(parts)
        try:
            subs = sheet_nets(path, inst, label, root)
        except (ValueError, TypeError, IndexError, KeyError) as e:
            for d in set(parts) - before:  # no half-read sheet: its parts go with its nets
                del parts[d]
            notes.stop(f"{os.path.basename(path)} (sheet {label}): damaged ({e or type(e).__name__}); its parts and nets are missing")
            return
        count[0] += 1
        for child, cinst, sname in subs:
            walk(child, cinst, sname, trail | {path})

    def sheet_nets(path, inst, label, root):
        damaged = damaged_keywords(root)
        if damaged:
            raise ValueError(f"a keyword reads {damaged}")
        libpins, power = kicad_lib_pins(root)
        nodes, pinof, labelof, segs = [], {}, {}, []
        odd = collections.Counter(c[0] for c in root[1:] if isinstance(c, list) and c and isinstance(c[0], str) and c[0] not in KICAD_NODES)
        for kind, n in sorted(odd.items()):
            notes.stop(f"{os.path.basename(path)} (sheet {label}): {n} object(s) of a kind this reader does not know ('{kind}'): a damaged keyword or a "
                       "newer KiCad format. If they are wires, labels or symbols, nets are wrong")
        for k, what in (("bus", "bus"), ("bus_entry", "bus entry")):
            if kids(root, k):
                notes.append(f"{label}: {len(kids(root, k))} {what} object(s) are not read; nets that run through them are incomplete")
        for i, sym in enumerate(kids(root, "symbol")):
            lib = kid(sym, "lib_name", kid(sym, "lib_id", ["", ""]))[1]
            lib_id = kid(sym, "lib_id", ["", ""])[1]
            at = at_of(sym, f"symbol {kid(sym, 'lib_id', ['', '?'])[1]}")
            sx, sy, rot = float(at[1]), float(at[2]), int(float(at[3])) if len(at) > 3 else 0
            if rot % 90:
                raise ValueError(f"symbol {lib_id} is rotated by {rot}°; KiCad knows 0, 90, 180 and 270")
            mir = kid(sym, "mirror", [None, ""])[1]
            unit = int(kid(sym, "unit", [0, 1])[1])
            style = int(kid(sym, "convert", kid(sym, "body_style", [0, 1]))[1])
            props = {p[1]: p[2] for p in kids(sym, "property") if len(p) > 2}
            ref = props.get("Reference", "?")
            for proj in kids(kid(sym, "instances", []), "project"):
                for pth in kids(proj, "path"):
                    if pth[1] == inst and kid(pth, "reference"):
                        ref = kid(pth, "reference")[1]
                        unit = int(kid(pth, "unit", [0, unit])[1])
            pins = libpins.get(lib, libpins.get(lib_id.split(":")[-1]))
            if pins is None:
                notes.stop(f"{label}: symbol {ref} ({lib_id}) has no library copy in the file; its pins are missing")
                pins = []
            is_power = lib in power or lib_id in power or lib_id.startswith("power:") or ref.startswith("#PWR")
            dnp = kid(sym, "dnp", [0, "no"])[1] == "yes" or kid(sym, "on_board", [0, "yes"])[1] == "no"
            if not is_power and not ref.startswith("#"):
                if ref.endswith("?"):
                    notes.append(f"{label}: a {lib_id} is not annotated ({ref})")
                elif drawn.setdefault((ref, unit), (inst, i)) != (inst, i):  # the same unit of one reference twice: two parts under one name
                    notes.stop(f"{label}: reference {ref} is used by two symbols; their pins are mixed under one name")
                mpn = next((v for k, v in props.items() if MPN_KEYS.match(k) and v), "")
                mfr = next((v for k, v in props.items() if MFR_KEYS.match(k) and v), "")
                parts.setdefault(ref, dict(lib=lib_id, desc=props.get("Description", props.get("ki_description", "")), value=props.get("Value", ""),
                                           mpn=mpn, mfr=mfr, comment=props.get("Footprint", "").split(":")[-1], sheet=label, dnp=dnp, units=1))
            for u, st, px, py, number, pname, _hide, ptype in pins:
                if u not in (0, unit) or st not in (0, style):
                    continue
                x, y = px, -py  # library y points up, the sheet's y points down
                if mir == "x":
                    y = -y
                elif mir == "y":
                    x = -x
                for _ in range((rot // 90) % 4):
                    x, y = y, -x
                nid = ("pin", i, number, u)
                nodes.append((nid, mm(sx + x), mm(sy + y)))
                if is_power:
                    labelof[nid] = ("PWR", props.get("Value", ""))
                elif not ref.startswith("#"):
                    pinof[nid] = (ref, number, "" if pname in ("~", "") else pname.replace("{slash}", "/"))
                    if ptype == "no_connect":
                        nc_pins.add((ref, number))
                    if _hide and ptype == "power_in" and pname not in ("~", ""):  # KiCad joins a hidden power input to the net of its name
                        labelof[nid] = ("PWR", pname)
                        hidden[0] += 1
        for i, w in enumerate(kids(root, "wire")):
            pts = [(mm(p[1] if len(p) > 1 else None), mm(p[2] if len(p) > 2 else None)) for p in kids(kid(w, "pts", []), "xy")]
            if len(pts) < 2:
                raise ValueError(f"a wire has {len(pts)} point(s)")
            segs += [(("seg", i, k), *pts[k], *pts[k + 1]) for k in range(len(pts) - 1)]
        juncs = [(mm(at_of(j, "a junction")[1]), mm(at_of(j, "a junction")[2])) for j in kids(root, "junction")]
        for kind, tag in (("NET", "label"), ("GLOBAL", "global_label"), ("HIER", "hierarchical_label")):
            for i, lb in enumerate(kids(root, tag)):
                at = at_of(lb, f"label {lb[1] if len(lb) > 1 and isinstance(lb[1], str) else '?'}")
                nodes.append(((tag, i), mm(at[1]), mm(at[2]))); labelof[(tag, i)] = (kind, lb[1])
        for i, n in enumerate(kids(root, "no_connect")):
            at = at_of(n, "a no-connect mark")
            nodes.append((("noconn", i), mm(at[1]), mm(at[2])))
        subs = []
        for i, sh in enumerate(kids(root, "sheet")):
            props = {p[1]: p[2] for p in kids(sh, "property") if len(p) > 2}
            fname = props.get("Sheetfile", props.get("Sheet file", ""))
            sname = props.get("Sheetname", props.get("Sheet name", fname))
            uuid = kid(sh, "uuid", ["", ""])[1]
            for p in kids(sh, "pin"):
                at = at_of(p, f"sheet pin {p[1] if len(p) > 1 else '?'}")
                nodes.append((("entry", i, p[1]), mm(at[1]), mm(at[2]))); labelof[("entry", i, p[1])] = ("ENTRY", inst + "/" + uuid + "\t" + p[1])
            subs.append((os.path.normpath(os.path.join(os.path.dirname(path), fname)), inst + "/" + uuid, sname))
        uf = solve(nodes, segs, juncs)
        local = collections.defaultdict(lambda: (set(), set()))
        marked = {uf.find(nid) for nid, _x, _y in nodes if nid[0] == "noconn"}
        for nid, _x, _y in nodes:
            r = uf.find(nid)
            if nid in pinof:
                local[r][0].add(pinof[nid])
            if nid in labelof and labelof[nid][1]:
                local[r][1].add(labelof[nid])
        for r, (pins, labels) in local.items():
            node = (inst, r)
            guf.find(node)
            netrec[node] = (pins, {(("NET" if k in ("GLOBAL", "HIER") else k), n) for k, n in labels if k != "ENTRY"}, label)
            if r in marked:
                nc_pins.update((d, n) for d, n, _nm in pins)
            for kind, name in labels:
                if kind in ("PWR", "GLOBAL"):
                    join(("G", name), node)
                elif kind == "NET":
                    join(("L", inst, name), node)
                elif kind == "HIER":
                    join(("H", inst, name), node)
                else:
                    join(("H",) + tuple(name.split("\t")), node)
        return subs

    for r in roots:
        root = kicad_sheet(r, cache)
        walk(r, "/" + kid(root, "uuid", ["", ""])[1], os.path.splitext(os.path.basename(r))[0], frozenset())
    if not count[0]:
        raise Fatal("no sheet could be read:\n  " + ("\n  ".join(notes.problems) or "no top sheet: every sheet is the child of another one (a loop), so there is no "
                                                                                    "place to start; the sheet symbols' file names are damaged"))
    if hidden[0]:
        notes.append(f"{hidden[0]} hidden power pin(s) are joined to the net their pin name gives; check them, they do not show on the drawing")
    merged = collections.defaultdict(lambda: (set(), set(), set()))
    for node, (pins, labels, label) in netrec.items():
        m = merged[guf.find(node)]
        m[0].update(pins); m[1].update(labels); m[2].add(label)
    nc = {(d, n, nm) for pins, _l, _s in merged.values() for d, n, nm in pins if (d, n) in nc_pins}
    scope = "labels local to a sheet, global labels and power symbols global, sheet pins meet hierarchical labels"
    return parts, list(merged.values()), nc, f"KiCad .kicad_sch files ({count[0]} sheet instances). Net scope: {scope}", notes


# ---- output ----

def des_key(d):
    return (re.sub(r"\d.*", "", d), num(re.sub(r"\D", "", d)), d)


def name_nets(nets):
    """[(name, aliases, pins, sheets)] with one stable name per net; unnamed nets take Altium's Net<designator>_<pin> form."""
    out, seen = [], collections.Counter()
    for pins, labels, sheets in nets:
        if not pins:  # a label that reaches no pin: listed by loose_labels
            continue
        names = [n for k in ("NET", "PORT", "PWR") for kk, n in sorted(labels) if kk == k and "\t" not in n]
        low = set()
        names = [n for n in names if not (n.lower() in low or low.add(n.lower()))]
        if not names:
            d, n, _nm = min(pins, key=lambda p: des_key(p[0]) + (num(p[1]), p[1]))
            names = [f"Net{d}_{n}"]
        seen[names[0].lower()] += 1
        out.append([names[0], names[1:], pins, sheets])
    for rec in out:
        if seen[rec[0].lower()] > 1:
            rec[0] = f"{rec[0]} [local to sheet {', '.join(sorted(rec[3]))}]"
    return out


def loose_labels(nets):
    """Net names drawn where no pin is: [(name, sheets)]."""
    return sorted({(n, ", ".join(sorted(sheets))) for pins, labels, sheets in nets if not pins for k, n in labels if k != "ENTRY" and "\t" not in n})


def render(parts, nets, nc, source, notes, pins_of=(), partial=""):
    one = lambda c: re.sub(r"\s+", " ", str(c)).replace(" | ", " / ").strip()
    out = ([f"# PARTIAL NETLIST: {partial}. Parts and nets are missing; say so in every statement made from this text."] if partial else []) + [
           f"# Extracted from {source}.",
           "# PARTS (designator | sheet | library symbol | comment | value | manufacturer part number | manufacturer | description)"]
    for d in sorted(parts, key=des_key):
        p = parts[d]
        out.append(" | ".join(one(c) for c in (d + (" (NOT FITTED)" if p["dnp"] else ""), p["sheet"], p["lib"], p["comment"], p["value"],
                                              p["mpn"], p["mfr"], p["desc"])))
    named = name_nets(nets)
    pin_txt = lambda d, n, nm: f"{d}.{n}({nm})" if nm and nm != n else f"{d}.{n}"
    out.append("\n# NETS (name :: pins as designator.pin(pin name))")
    single = []
    for name, alias, pins, _sheets in sorted(named, key=lambda r: r[0].lower()):
        if len(pins) == 1 and name.startswith("Net") and not alias:
            single += list(pins)
            continue
        txt = sorted((pin_txt(*p) for p in pins), key=lambda s: des_key(s.split(".")[0]) + (s,))
        out.append(f"{name} :: {', '.join(txt)}" + "".join(f", [alias {a}]" for a in alias))
    key = lambda p: des_key(p[0]) + (num(p[1]), p[1])
    out.append("\n# NOT CONNECTED (pins on no net; * = the drawing marks it as intentionally unconnected)")
    out.append(", ".join(pin_txt(*p) + ("*" if p in nc else "") for p in sorted(single, key=key)) or "(none)")
    for want in pins_of:
        rows = []
        for name, alias, pins, _sheets in named:
            for d, n, nm in pins:
                if d.lower() == want.lower():
                    others = sorted((pin_txt(*p) for p in pins if p != (d, n, nm)), key=lambda s: des_key(s.split(".")[0]) + (s,))
                    shown = "(not connected)" + ("*" if (d, n, nm) in nc else "") if len(pins) == 1 and name.startswith("Net") and not alias else name
                    rows.append((num(n), n, f"{n} | {nm} | {shown} | {', '.join(others[:12])}{' ...' if len(others) > 12 else ''}"))
        p = next((parts[d] for d in parts if d.lower() == want.lower()), None)
        out.append(f"\n# PINS OF {want}" + (" (" + one(f"{p['lib']}, {p['mpn'] or p['comment'] or p['value']}") + ")" if p else " (no such part)")
                   + " (pin | pin name on the symbol | net | other pins on the net)")
        out += [r[2] for r in sorted(rows)]
    out.append("\n# LABELS ON NO PIN (a net name drawn where it reaches no pin)")
    out += [f"{n} (sheet {sh})" for n, sh in loose_labels(nets)] or ["(none)"]
    out.append("\n# COULD NOT READ (what the netlist above may be missing)")
    out += [f"- PROBLEM: {n}" for n in getattr(notes, "problems", [])] + [f"- {n}" for n in dict.fromkeys(notes)] or ["- nothing noted"]
    return "\n".join(out) + "\n"


USAGE = ("usage: extract_netlist.py PROJECT_FOLDER [--only SHEET_NAME_PART ...] [--pins U1,U2] [--variant NAME] [--allow-partial]\n"
         "Reads every .SchDoc (Altium) or .kicad_sch (KiCad) below the folder and prints parts, nets and what it could not read.\n"
         "--pins adds one table per named part: pin, pin name, net, the other pins on that net.\n"
         "--only reads only the Altium sheets whose file name contains the text; the output is marked PARTIAL.\n"
         "--variant follows the named assembly variant of an Altium project (default: the project's current variant).\n"
         "A sheet that cannot be read whole stops the run with exit code 2; --allow-partial prints the rest, marked PARTIAL.")


def run(argv):
    args, only, pins_of, allow, variant = [], [], [], False, None
    it = iter(argv)
    for a in it:
        if a in ("--only", "--pins", "--variant"):
            v = next(it, None)
            if v is None or v.startswith("--"):
                raise Fatal(f"{a} needs a value\n{USAGE}")
            only += [v] if a == "--only" else []
            pins_of += [x for x in v.split(",") if x] if a == "--pins" else []
            variant = v if a == "--variant" else variant
        elif a == "--allow-partial":
            allow = True
        elif a.startswith("-"):
            raise Fatal(USAGE if a in ("-h", "--help") else f"unknown option {a}\n{USAGE}")
        else:
            args.append(a)
    if len(args) != 1:
        raise Fatal(USAGE)
    folder = args[0]
    if not os.path.isdir(folder):
        raise Fatal(f"{folder}: {'not a folder' if os.path.exists(folder) else 'no such folder'}\n{USAGE}")
    has_altium = glob.glob(os.path.join(glob.escape(folder), "**", "*.[Ss][Cc][Hh][Dd][Oo][Cc]"), recursive=True)
    has_kicad = glob.glob(os.path.join(glob.escape(folder), "**", "*.kicad_sch"), recursive=True)
    if not has_altium and not has_kicad:
        old = sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*.[Ss][Cc][Hh]"), recursive=True))
        heads = {os.path.basename(f): open(f, "rb").read(200) for f in old if os.path.isfile(f)}
        legacy = [f for f, h in heads.items() if h.startswith(b"EESchema")]
        eagle = [f for f, h in heads.items() if b"<eagle" in h or b"<!DOCTYPE eagle" in h]
        if legacy:
            raise Fatal(f"no .SchDoc or .kicad_sch file below {folder}; {', '.join(legacy)} is the KiCad 5 legacy format (.sch, 'EESchema'), which is not "
                        "read: open the project in KiCad 6 or newer and save it, which writes .kicad_sch")
        if eagle:
            raise Fatal(f"no .SchDoc or .kicad_sch file below {folder}; {', '.join(eagle)} is an Eagle schematic, which is not read: import it into KiCad "
                        "(File > Import) and save, or export an Altium .SchDoc")
        raise Fatal(f"no .SchDoc or .kicad_sch file below {folder}" + (f" (found {', '.join(heads)}: not a format this reader knows)" if heads else ""))
    if variant and not has_altium:
        raise Fatal("--variant works on Altium projects; KiCad marks parts that are not fitted on the symbol itself")
    if has_altium and has_kicad:
        print("# Both Altium and KiCad files found; reading the Altium files. Point at a subfolder for the other.", file=sys.stderr)
    parts, nets, nc, source, notes = altium_project(folder, only, variant) if has_altium else kicad_project(folder, only)
    missing = [w for w in pins_of if w.lower() not in {d.lower() for d in parts}]
    if missing:
        raise Fatal(f"--pins: no part named {', '.join(missing)} on the sheets read")
    if notes.problems and not allow:
        raise Fatal(f"{len(notes.problems)} problem(s) make the netlist incomplete; nothing is printed:\n  " + "\n  ".join(notes.problems)
                    + "\nFix the files, or add --allow-partial to print what could be read, marked PARTIAL.")
    partial = "; ".join(([f"{len(notes.problems)} problem(s) listed under COULD NOT READ"] if notes.problems else [])
                        + ([f"only the sheets matching --only {' '.join(only)} were read"] if only else []))
    return render(parts, nets, nc, source, notes, pins_of=pins_of, partial=partial)


def main(argv):
    try:
        text = run(argv)
    except Fatal as e:
        print(f"extract_netlist: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # fail-ok: not swallowed, the run stops with the error on stderr, exit code 2 and no netlist
        where = e.__traceback__
        while where.tb_next:
            where = where.tb_next
        print(f"extract_netlist: stopped on an input it does not handle ({type(e).__name__}: {e}; line {where.tb_lineno}). Nothing is printed. "
              "The files may be damaged or of a format this reader does not know", file=sys.stderr)
        return 2
    return put(text)


def put(text):
    """Write the netlist as UTF-8 whatever the console's code page is (Windows redirects in the ANSI page, which has no Ω); a reader that stops early is told, not a traceback."""
    try:
        raw = getattr(sys.stdout, "buffer", None)
        if raw is None:
            sys.stdout.write(text)
        else:
            raw.write(text.encode("utf-8"))
        sys.stdout.flush()
        return 0
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # the interpreter flushes once more on exit
        print("extract_netlist: the program reading the output stopped early; what it got is cut", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
