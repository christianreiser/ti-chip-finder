#!/usr/bin/env python3
"""Merge several review reports of one design into one by vote: a row stays when enough runs have the same finding; standard library only."""
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_report as cr  # noqa: E402
import netlist_checks as nl  # noqa: E402

USAGE = ("usage: merge_reports.py RUN1.md RUN2.md [RUN3.md ...] --netlist NETLIST.txt [--min 2] [--out MERGED.md]\n"
         "Each RUN is the checked report of one full review of the same design, each from its own session. Prints one report in the same form:\n"
         "a finding or note stays when at least --min runs have it, as the row of the run that cites it most completely; the others are listed\n"
         "under 'Seen in fewer than N runs'. Two rows are the same finding when they stand in the same table, are about the same place (a shared\n"
         "pin, or a shared signal net: net and pin names are resolved with the netlist) and about the same kind of problem. Severity and the cited\n"
         "document do not count. Never the same: rows that blame different kinds of part (a resistor, a capacitor), rows of different kinds of\n"
         "problem (missing, value, wiring, pin function, part number), rows that state values and share neither a value nor a part, and two rows\n"
         "of one run. Give three runs: with two, --min 2 means both must agree. The merged report is checked in form against the netlist (exit 1\n"
         "and the reasons when it is rejected); its citations and pin evidence are those each run's own check accepted.")
FINDINGS = ("Findings", "Findings on parts that are not fitted")
SCALE = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "\u00b5": 1e-6, "\u03bc": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "": 1.0}
VALUE = re.compile(r"(?<![\w.)])([-\u2212\u2013]?\d+(?:\.\d+)?)\s?(?:([pnu\u00b5\u03bcmkKMG]?)\s?(F|V|A|[\u03a9\u2126]|[Oo]hms?|Hz|H|W)|([kKM]))(?!\w)")
PIN = re.compile(r"(?<![\w.+-])[A-Za-z]{0,2}\d+(?![\w+-])")
SPAN = re.compile(r"(?<![\w.])(\d+)\s*[-–]\s*(\d+)(?!\w)")
KINDS = {  # the kind of problem a row describes, by its words; a row may show several
    "missing": r"\bno\b|\bnot? (?:a |an |any )?(?:fitted|populated|present|provided|connected)\b|\bmissing\b|\babsent\b|\bwithout\b|\blacks?\b|\bremoved\b|\bfloat|\bunconnected\b"
               r"|\bleft open\b|\bis open\b|\bon no net\b|\bdangl|\bundriven\b|\bnowhere\b",
    "value": r"\btoo (?:small|large|low|high|big|weak|strong|little|much)\b|\bbelow\b|\babove\b|\bexceeds?\b|\boutside\b|\bout of range\b|\b(?:less|more|greater|lower|higher) than\b"
             r"|\bsmaller\b|\blarger\b|\binstead of \d|\brated\b|\bover(?:voltage|current|stress)\b|\bat least\b|\bminimum\b|\bmaximum\b|\babs(?:olute)? max",
    "wiring": r"\bswap|\bcross|\brevers|\bwrong (?:net|pin|rail|node|way|side)\b|\btied\b|\bshort|\bmis-?wired\b|\binverted\b|\bgoes to\b|\bheld\b|\bpermanently\b|\bstuck\b"
              r"|\bto (?:ground|gnd)\b|\binstead of (?:to|the|on)\b|\bbackwards\b|\bpolarity\b|\bcontention\b",
    "function": r"\bno (?:adc|analog|uart|spi|i2c|timer|pwm|comparator)\b|\bdoes not have\b|\bnot available\b|\bhas no\b|\bcannot\b|\bpin function\b|\bnot (?:a|an) \w+ (?:pin|input|output)\b",
    "part": r"\bnrnd\b|\bobsolete\b|\bnot recommended for new\b|\bpreview\b|\borderable\b|\bvariant\b|\bpart number\b|\bdoes not exist\b|\blifecycle\b|\bgrade\b|\bpinout\b"}
NOUNS = {"R": r"\bresistors?\b|\bpull-?(?:up|down)s?\b|\bdivider\b", "C": r"\bcapacitors?\b|\bcaps?\b|\bdecoupling\b|\bbypass\b", "L": r"\binductors?\b|\bchoke\b",
         "Y": r"\bcrystal\b|\bresonator\b", "D": r"\bdiodes?\b|\bLEDs?\b|\bTVS\b", "Q": r"\btransistors?\b|\bFETs?\b|\bMOSFETs?\b"}


def pin_table(netlist):
    """{(designator, pin number): (net or '', pin name, the net's other names...)} of every pin in the netlist, those on no net too."""
    return {(d, n): (net.name, name) + net.aliases for net in nl.net_table(netlist) for d, n, name in net.pins}


def clean(name):
    """A net or pin name without case, spaces, slashes, dashes, underscores and the marks of an inverted signal."""
    return re.sub(r"[\s\\/_+~#*`'\"-]", "", name).upper()


def cell_words(cell):
    """The words of a Net / pin cell as cleaned names, a name with slashes also by its parts; the sheet-scope mark of a net name left out."""
    return {clean(w) for word in re.findall(r"[^\s,;()=|]+", nl.LOCAL.sub("", cell)) for w in [word] + word.split("/")} - {""}


def place(part, cell, pins, known):
    """{(designator, pin number)} a row is about: the pin numbers it gives, else the part's pins on the nets or with the pin names it gives."""
    named = [d for d in dict.fromkeys(cr.DESIGNATOR.findall(part)) if d in known]
    out = set()
    for m in re.finditer(r"(?:\b([A-Z]{1,4}\d+[A-Z]?)\s+)?\bpins?\b([^()]*)", cell, re.I):
        owners = [m.group(1)] if m.group(1) in known else named  # 'J9 pin 10' is J9's pin, else the first part of the row that has it
        given = SPAN.sub(lambda s: " ".join(map(str, range(int(s.group(1)), int(s.group(2)) + 1))) if 0 < int(s.group(2)) - int(s.group(1)) <= 60 else s.group(0), m.group(2))
        out |= {(d, n) for n in PIN.findall(given) for d in [x for x in owners if (x, n) in pins][:1]}
    if not out:  # no pin number: the nets and pin names of the cell
        words = cell_words(cell)
        out = {(d, n) for (d, n), (net, name, *also) in pins.items() if d in named and (words & {clean(x) for x in [net] + also} - {""} or words & {clean(x) for x in [name] + name.split("/")})}
    return out or {(d, "") for d in named} or {(part.strip().upper(), "")}  # nothing resolved: the part as a whole


def signal_nets(spot, cell, pins):
    """The nets a row is about that tell a place: those of its pins and those its cell names, supply rails left out (every part shares them)."""
    words = cell_words(cell)
    names = {pins[at][0] for at in spot if at in pins} | {net for net, _name, *also in pins.values() if words & {clean(x) for x in [net] + also} - {""}}
    return {n for n in names if n and not nl.SUPPLY.search(n)}


def values(text):
    """The values with units a cell states, in base units: '0.047 µF' and '47 nF' are the same; a 0-ohm link is wiring, no value."""
    out = set()
    for number, prefix, unit, bare in VALUE.findall(text):
        unit = "\u03a9" if bare or unit[0] in "Oo\u03a9\u2126" else unit
        value = float(re.sub(r"^\D", "-", number)) * SCALE[bare or prefix]  # a sign right before the number, not the dash of a range
        if value or unit != "\u03a9":
            out.add(f"{value:.3g} {unit}")
    return out


def source_of(cell):
    """(documents, (document, page) pairs) of a Source cell; a source without a page counts as its form: get_part PART, netlist, engineering."""
    cites = cr.cited(cell)
    if cites:
        return {d.upper() for d, _p in cites}, {(d.upper(), p) for d, ps in cites for p in ps}
    asked = cr.FROM_PART.search(cell)
    form = f"get_part {(asked.group(1) or '').upper().rstrip('.,;)')}" if asked else next((w for w in ("netlist", "engineering") if re.match(rf"\W*{w}\b", cell, re.I)), "")
    return ({form} if form else set()), set()


class Row:
    """One row of one run's report, with what the vote compares."""

    def __init__(self, run, table, at, cells, pins, known):
        self.run, self.table, self.at, self.cells = run, table, at, cells
        self.cell = dict(zip(cr.TABLES[table], cells))
        self.text = self.cell.get("Finding", self.cell.get("Note", ""))
        self.place = place(self.cell["Part"], self.cell["Net / pin"], pins, known)
        self.whole = {d for d, n in self.place if not n}  # parts the row is about as a whole, no pin resolved
        self.nets = signal_nets(self.place, self.cell["Net / pin"], pins)
        self.docs, self.pages = source_of(self.cell["Source"])
        self.severity = self.cell.get("Severity", "note").lower()
        self.values = values(self.text)
        said = " ".join((self.cell["Part"], self.cell["Net / pin"], self.text))
        self.blamed = {d for d in cr.DESIGNATOR.findall(said) if d in known and not nl.CHIP.match(d)}  # the passives and other parts the row names
        self.types = {re.match(r"[A-Z]+", d).group(0) for d in self.blamed} | {t for t, words in NOUNS.items() if re.search(words, self.text, re.I)}
        self.kinds = {k for k, words in KINDS.items() if re.search(words, self.text, re.I)}
        self.words = {w.lower() for w in re.findall(r"[A-Za-z][\w+-]{3,}", self.text)}

    def citation(self):
        """How complete the row's citation is: pages, words quoted from them, a link, its confidence."""
        quotes = cr.quotes_in(self.cell.get("Rule", self.text))
        level = cr.LEVELS[::-1].index(self.cell["Confidence"].lower()) if self.cell.get("Confidence", "").lower() in cr.LEVELS else -1
        return (bool(self.pages), len(quotes), len(self.pages), "http" in self.cell["Source"], level, -self.run)


def same(a, b):
    """Score above 0 when two rows of different runs are the same finding: same table, same place, same kind of problem; severity and source do not decide."""
    if a.run == b.run or a.table != b.table:
        return 0.0
    pin, net, kind, blamed, value = a.place & b.place, a.nets & b.nets, a.kinds & b.kinds, a.blamed & b.blamed, a.values & b.values
    whole = "part" in kind and ({d for d, _n in a.place} & b.whole or {d for d, _n in b.place} & a.whole)  # a wrong part number shows on the part and on its pins
    if not (pin or net or whole):
        return 0.0
    if (a.types and b.types and not a.types & b.types) or (a.kinds and b.kinds and not kind):  # another part blamed, or another kind of problem
        return 0.0
    if a.values and b.values and not (value or blamed or kind):  # both state what they measured, it differs, and nothing else ties them
        return 0.0
    tied = blamed or kind or value or a.types & b.types or a.pages & b.pages
    if not tied and not (a.place <= b.place or b.place <= a.place):  # nothing in common but a part of the place
        return 0.0
    if (a.whole or b.whole) and not pin - {(d, "") for d in a.whole | b.whole} and not net and not (kind or a.docs & b.docs):  # only the part as a whole in common
        return 0.0
    share = lambda x, y: len(x & y) / len(x | y) if x | y else 0.0  # which of several candidates is closest: place, kind and wording, never severity
    return 0.1 + share(a.place, b.place) + 0.5 * bool(net) + bool(blamed) + share(a.kinds, b.kinds) + 0.5 * bool(value) + 0.25 * bool(a.pages & b.pages) + share(a.words, b.words)


def groups(found):
    """The rows grouped into findings: best pairs first, and never two rows of one run in a group."""
    group = {id(r): [r] for r in found}
    pairs = [(same(a, b), i, j) for i, a in enumerate(found) for j, b in enumerate(found) if i < j]
    for score, i, j in sorted((p for p in pairs if p[0] > 0), key=lambda p: (-p[0], p[1], p[2])):
        ga, gb = group[id(found[i])], group[id(found[j])]
        if ga is not gb and not {r.run for r in ga} & {r.run for r in gb}:
            ga.extend(gb)
            for r in gb:
                group[id(r)] = ga
    return list({id(g): g for g in group.values()}.values())


def read_rows(report, run, pins, known):
    """The rows of one report's three tables; ValueError when a table is out of form."""
    found = cr.sections(report)
    if "Findings" not in found:
        raise ValueError(f"run {run}: no section '## Findings'; give the report file as check_report.py accepted it")
    out = []
    for table, columns in cr.TABLES.items():
        for at, cells in enumerate(cr.rows(found.get(table, [])) or []):
            if len(cells) != len(columns):
                raise ValueError(f"run {run}: {table}, row {cells[0] if cells else '?'}: {len(cells)} cells, expected {len(columns)}")
            out.append(Row(run, table, at, cells, pins, known))
    return out


def table_of(table, rows):
    """A section's table with its rows numbered anew, or 'None.'."""
    if not rows:
        return ["None."]
    columns = cr.TABLES[table]
    return ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)] + [f"| {n} | " + " | ".join(r.cells[1:]) + " |" for n, r in enumerate(rows, 1)]


def short(source):
    """A Source cell without its links."""
    return re.sub(r"\s*\(?https?://[^\s)\]|]+\)?", "", source).strip()


def merge(reports, netlist, least=2):
    """(the merged report, [(kept row, its group)], [dropped rows]) of the reports of one design."""
    if len(reports) < 2 or not 1 <= least <= len(reports):
        raise ValueError(f"{len(reports)} report(s) and --min {least}: give two or more reports and a --min between 1 and their number")
    pins, known = pin_table(netlist), cr.netlist_facts(netlist)[1]
    if "# NETS" not in netlist:
        raise ValueError("the netlist has no '# NETS' section: give the extract_netlist.py output the runs reviewed")
    found = [r for run, text in enumerate(reports, 1) for r in read_rows(text, run, pins, known)]
    kept, dropped = [], []
    for g in groups(found):
        if len(g) >= least:
            kept.append((max(g, key=Row.citation), sorted(g, key=lambda r: r.run)))
        else:
            dropped += g
    order = lambda k: (cr.LEVELS.index(k[0].severity) if k[0].severity in cr.LEVELS else 0, -len(k[1]), k[1][0].run, k[1][0].at)
    kept.sort(key=order)
    dropped.sort(key=lambda r: (r.run, list(cr.TABLES).index(r.table), r.at))
    base = max(range(1, len(reports) + 1), key=lambda run: (sum(k.run == run for k, _g in kept), -run))  # the run most kept rows come from
    text, sec = reports[base - 1], cr.sections(reports[base - 1])
    out = [text.split("\n## ", 1)[0].rstrip(), ""]
    for table in cr.TABLES:
        out += [f"## {table}"] + table_of(table, [k for k, _g in kept if k.table == table]) + [""]
    fine = [ln for ln in sec.get("Checked and fine", []) if ln.strip()]
    out += ["## Checked and fine"] + (fine or ["None."]) + ["", "## Could not check"] + [ln for ln in sec.get("Could not check", []) if ln.strip()]
    out += [f"Merged by vote from {len(reports)} review runs (merge_reports.py): 'Checked and fine' and the lines above are those of run {base}; "
            "each row's citation was checked in its own run, not again after the merge.", ""]
    per_run = lambda tables: ", ".join(str(sum(r.run == run and r.table in tables for r in found)) for run in range(1, len(reports) + 1))
    count = lambda rows, tables: sum(r.table in tables for r in rows)
    heads = [k for k, _g in kept]
    rule = f"a row stays when at least {least} of the {len(reports)} runs have it" + (": both must agree, give three runs for a 2-of-3 vote" if least == len(reports) == 2 else "")
    out += ["## Votes", f"Runs that voted: {len(reports)}; {rule}. Findings per run: {per_run(FINDINGS)}; kept {count(heads, FINDINGS)} seen in at least {least} runs, "
            f"dropped {count(dropped, FINDINGS)}. Notes per run: {per_run(('Notes',))}; kept {count(heads, ('Notes',))}, dropped {count(dropped, ('Notes',))}.", ""]
    if kept:
        out += ["| Row | Seen in runs | Taken from | Sources in the other runs |", "|---|---|---|---|"]
        number = {}
        for k, g in kept:
            number[k.table] = number.get(k.table, 0) + 1
            others = "; ".join(f"run {r.run}: {short(r.cell['Source'])}" for r in g if r is not k)
            out.append(f"| {k.table} {number[k.table]} | {', '.join(str(r.run) for r in g)} | run {k.run}, row {k.cells[0]} | {others or '-'} |")
        out.append("")
    out.append(f"## Seen in fewer than {least} runs")
    if dropped:
        out += ["Not part of the result; listed for the reviewer.", "", "| Run | Was under | Severity | Part | Net / pin | Finding | Source |", "|---|---|---|---|---|---|---|"]
        out += [f"| {r.run} | {r.table} | {r.cell.get('Severity', '-')} | {r.cell['Part']} | {r.cell['Net / pin']} | {r.text} | {short(r.cell['Source'])} |" for r in dropped]
    else:
        out.append("None.")
    return "\n".join(out) + "\n", kept, dropped


def main(argv):
    for out in (sys.stdout, sys.stderr):
        if hasattr(out, "reconfigure"):
            out.reconfigure(encoding="utf-8", errors="replace")
    opts, args, it = {"--min": "2"}, [], iter(argv)
    for a in it:
        if a in ("--netlist", "--min", "--out"):
            opts[a] = next(it, None)
        else:
            args.append(a)
    if len(args) < 2 or any(a.startswith("-") for a in args) or None in opts.values() or "--netlist" not in opts or not opts["--min"].isdigit():
        print(USAGE, file=sys.stderr)
        return 2
    try:
        netlist = cr.read_text(opts["--netlist"])
        text, kept, dropped = merge([cr.read_text(a) for a in args], netlist, int(opts["--min"]))
    except (OSError, ValueError) as e:
        print(f"merge_reports: {e}", file=sys.stderr)
        return 2
    bad = cr.check(text, netlist, own_run=False)
    for b in bad:
        print(f"REJECTED {b}", file=sys.stderr)
    if "--out" in opts:
        with open(opts["--out"], "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    if "--out" in opts and not bad:  # the same line check_report.py prints: this file is the answer of a review by vote
        print("PASSED " + json.dumps({"report": os.path.abspath(opts["--out"]), "netlist": os.path.abspath(opts["--netlist"]),
                                      "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "citations": "each run's own"}, ensure_ascii=False))
    print(f"merged {len(args)} runs that voted: {len(kept)} rows kept (seen in at least {opts['--min']} of {len(args)}), {len(dropped)} dropped", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
