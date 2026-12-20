#!/usr/bin/env python3
"""Suspects a netlist shows by itself: a pin whose name and net disagree, paired pins on one net, one of several equal positions with another value or node; standard library only."""
import collections
import re
import sys

USAGE = ("usage: netlist_checks.py NETLIST.txt\n"
         "Reads an extract_netlist.py output and prints one line per suspect, each to be answered in the review (a finding, a line under\n"
         "'Checked and fine' that names the part and says why it is right, or 'Could not check'):\n"
         "  SUSPECT swap      two pins of one chip sit on each other's nets, by the names of the pins and of the nets\n"
         "  SUSPECT name      a chip pin sits on a net of another name while a net with the pin's own name exists, or on no net\n"
         "  SUSPECT pair      two chip pins of a pair that never share a net (SDA and SCL, CANH and CANL, TX and TX) sit on one net\n"
         "  SUSPECT value     one of several parts in the same position (same neighbours on both pins) has another value than the others\n"
         "  SUSPECT position  one of several parts that start at the same kind of pin ends on another node than the others\n"
         "A suspect is a question, not a fault: names can differ by intent and channels can differ by design. Exit code 0; 2 when the file cannot be read.")
LOCAL = re.compile(r"\s*\[local to sheet [^\]]*\]")  # the mark of a net name used on several sheets with local scope
ALIAS = re.compile(r",?\s*\[alias ([^\]]*)\]")
PIN = re.compile(r"([A-Za-z0-9_?]+)\.([A-Za-z0-9]+)(?:\(((?:[^()]|\([^()]*\))*)\))?")
UNNAMED = re.compile(r"(?:Net[A-Z]+\d+_\w+|N\$\d+)$", re.I)  # names an extractor gives a net without a label
CHIP = re.compile(r"(?:U|IC)\d+[A-Z]?$")
PASSIVE = re.compile(r"(?:R|C|L|FB)\d+[A-Z]?$")
COLUMNS = {"designator": "ref", "sheet": "sheet", "library symbol": "lib", "comment": "comment", "value": "value", "manufacturer part number": "mpn",
           "manufacturer": "maker", "description": "desc"}
OLD = ("ref", "sheet", "lib", "value", "mpn", "maker", "desc")  # a parts list without the comment column
PAIRS = (("SDA", "SCL"), ("CANH", "CANL"), ("MOSI", "MISO"), ("SIMO", "SOMI"), ("PICO", "POCI"), ("D+", "D-"), ("DP", "DM"))
SAME = ({"TX", "TXD"}, {"RX", "RXD"})  # one direction each: two of one kind on a net cannot talk
RAIL = 12  # pins on a supply net from which it counts as a rail, known by its name
SUPPLY = re.compile(r"GND|VSS|VDD|VCC|VEE|VBAT|VBUS|VIN|VREF|VCORE|^[+-]?\d+V?\d*$|\dV\d*$|^V[+-]?$|^V[MS]$", re.I)  # net names of supplies
CHANNELS = 8  # pins of one chip that differ in one mark only: up to this many are channels, more are a port of general pins
SCALE = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "\u00b5": 1e-6, "\u03bc": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "R": 1.0, "": 1.0}
Net = collections.namedtuple("Net", "name aliases pins")  # pins: [(designator, pin number, pin name)]


def section(netlist, head):
    """The lines below the heading line '# HEAD ...' up to the next heading."""
    out, on = [], False
    for line in netlist.splitlines():
        if line.startswith("# "):
            on = line.startswith(f"# {head}")
        elif on:
            out.append(line)
    return out


def bare(name):
    """A net name without its sheet-scope mark."""
    return LOCAL.sub("", name).strip()


def parts_table(netlist):
    """{designator: {lib, comment, value, mpn, maker, desc, sheet, fitted}} of the PARTS section, by the columns its heading names."""
    head = re.search(r"^# PARTS \(([^)]*)\)", netlist, re.M)
    names = [COLUMNS.get(c.strip()) for c in head.group(1).split(" | ")] if head else []
    names = names if "maker" in names else list(OLD)
    out = {}
    for line in section(netlist, "PARTS"):
        cells = [c.strip() for c in line.split(" | ")]
        if not cells[0]:
            continue
        row = {k: v for k, v in zip(names, cells) if k}
        ref = row.pop("ref", cells[0])
        out[ref.replace(" (NOT FITTED)", "")] = dict({k: "" for k in OLD[1:] + ("comment",)}, **row, fitted=not ref.endswith(" (NOT FITTED)"))
    return out


def net_table(netlist):
    """[Net] of the NETS section, each name without its sheet-scope mark, plus one Net named '' per pin on no net."""
    out = []
    for line in section(netlist, "NETS"):
        if " :: " in line:
            name, pins = line.split(" :: ", 1)
            out.append(Net(bare(name), tuple(a.strip() for a in ALIAS.findall(pins)), [(m.group(1), m.group(2), m.group(3) or "") for m in PIN.finditer(ALIAS.sub("", pins))]))
    for m in PIN.finditer("\n".join(section(netlist, "NOT CONNECTED"))):
        out.append(Net("", (), [(m.group(1), m.group(2), m.group(3) or "")]))
    return out


def squash(name):
    """A pin or net name for comparison: no case, spaces, underscores or inversion marks; + and - stay."""
    return re.sub(r"[\s_~]|^N(?=RST|RESET)", "", name.upper())


def number(value):
    """A part's value in base units ('4.7uF', '2k2', '10 kOhm', '0R'), else its text."""
    m = re.match(r"(\d+(?:\.\d+)?)\s*([pnu\u00b5\u03bcmkKMGR]?)(\d*)\s*(?:F|H|[\u03a9\u2126]|[Oo]hms?|[Rr])?(?![\w.])", value.strip().replace("Meg", "M"))  # '10k 1%' is 10k
    if not m:
        return value.strip().upper()
    return float(f"{m.group(1)}.{m.group(3)}" if m.group(3) and "." not in m.group(1) else m.group(1)) * SCALE[m.group(2)]


def patterns(names):
    """{name: its name with the channel mark as '#'} for names that differ from another in one number or one letter only; the widest group wins."""
    seen = collections.Counter()
    forms = {}
    for name in set(names):
        spans = [m.span() for m in re.finditer(r"\d+", name)] + [(i, i + 1) for i, c in enumerate(name) if c.isalpha()]
        forms[name] = [name[:a] + "#" + name[b:] for a, b in spans]
        seen.update(set(forms[name]))
    wide = {f for f, n in seen.items() if n > CHANNELS}
    return {name: (max(forms[name], key=lambda f: seen[f]) if any(seen[f] > 1 for f in forms[name]) else name) for name in forms}, wide


class Board:
    """The parts and nets of one netlist, with what each two-pin part sees on its pins."""

    def __init__(self, netlist):
        self.parts, self.nets = parts_table(netlist), net_table(netlist)
        for net in self.nets:  # parts the variant leaves out are absent from the board
            net.pins[:] = [p for p in net.pins if self.parts.get(p[0], {}).get("fitted", True)]
        self.of = {(d, n): net for net in self.nets for d, n, _nm in net.pins}
        names = collections.defaultdict(list)
        for net in self.nets:
            for d, _n, nm in net.pins:
                names[d].append(nm.split("/")[0])
        found = {d: patterns(ns) for d, ns in names.items()}
        self.label, self.general = {d: f[0] for d, f in found.items()}, {(self.kind(d), w) for d, f in found.items() for w in f[1]}

    def kind(self, ref):
        """What a part is to its neighbours: its letters, and for a chip or transistor its part number."""
        p = self.parts.get(ref, {})
        letters = re.match(r"[A-Za-z]*", ref).group(0)
        return letters if PASSIVE.match(ref) or letters in ("J", "P", "TP", "CN", "X") else f"{letters}:{p.get('mpn') or p.get('comment') or p.get('lib') or ''}"

    def seen_from(self, net, ref):
        """A net as one of its parts sees it: a rail by its name, else the other pins on it by kind and pin name, channel marks as '#'."""
        if net.name and SUPPLY.search(net.name) and (len(net.pins) >= RAIL or re.search(r"GND|VSS", net.name, re.I)):
            return ("rail", net.name)
        there = []
        for d, n, nm in net.pins:
            if d != ref:
                there.append((self.kind(d), "" if PASSIVE.match(d) else "#" if self.kind(d) in ("J", "P", "CN", "X", "TP") else self.label[d].get(nm.split("/")[0], nm)))
        return ("net", tuple(sorted(there)))

    def two_pin(self):
        """[(designator, value, (what pin 1 sees, what pin 2 sees))] of the fitted passives with two pins on nets."""
        pins = collections.defaultdict(list)
        for net in self.nets:
            for d, _n, _nm in net.pins:
                if PASSIVE.match(d) and net.name != "":
                    pins[d].append(net)
        return [(d, number(self.parts.get(d, {}).get("value", "")), tuple(self.seen_from(n, d) for n in nets)) for d, nets in sorted(pins.items()) if len(nets) == 2]

    def anchored(self, seen):
        """Whether a pin sees a pin of a chip or transistor that is no general port pin: only such a pin tells one position from another."""
        return seen[0] == "net" and any(":" in k and label and (k, label) not in self.general for k, label in seen[1])


def odd_ones(groups):
    """[(the odd members, the others)] of groups {key: [(designator, what differs)]} where two or more agree and fewer, at most two, differ."""
    out = []
    for members in groups.values():
        count = collections.Counter(v for _d, v in members)
        (top, most), = count.most_common(1)
        rest = [(d, v) for d, v in members if v != top]
        if most >= 2 and 0 < len(rest) <= min(2, most - 1) and list(count.values()).count(most) == 1:
            out.append((rest, [d for d, v in members if v == top], top))
    return out


def show(seen):
    """What a pin sees, in words."""
    if seen[0] == "rail":
        return f"rail {seen[1]}"
    count = collections.Counter(f"{k.split(':')[-1] or k} {label}".strip() for k, label in seen[1])
    return " + ".join(f"{n} x {what}" if n > 1 else what for what, n in count.items()) or "nothing else"


def name_suspects(board):
    """Chip pins on a net of another name while a net with the pin's own name exists."""
    named = {}
    for net in board.nets:
        for name in (net.name,) + net.aliases:
            if name and not UNNAMED.match(name):
                named.setdefault(squash(name), net)
    out = []
    for net in board.nets:
        own = {squash(n) for n in (net.name,) + net.aliases}
        for d, n, nm in net.pins:
            mine = [squash(x) for x in nm.split("/") if len(squash(x)) >= 2 and not squash(x).isdigit()]
            hit = [x for x in mine if x in named and named[x] is not net]
            if CHIP.match(d) and hit and not any(x in o for x in mine for o in own):  # GND on GND_ISO is that pin's own rail
                where = f"net '{net.name}'" if net.name else "no net"
                out.append((d, n, f"SUSPECT name: {d} pin {n} ({nm}) is on {where}, while net '{named[hit[0]].name}' exists and does not reach this pin "
                                  f"(on it: {', '.join(f'{a}.{b}' for a, b, _c in named[hit[0]].pins[:6])})"))
    return out


def swap_suspects(board):
    """Two pins of one chip, each on the net that carries the other's name and not its own."""
    words = lambda name: {squash(w) for w in re.split(r"[^A-Za-z0-9+~-]+", name) if squash(w)} | {squash(name)}
    of_net = {id(net): set().union(*(words(n) for n in (net.name,) + net.aliases if n and not UNNAMED.match(n))) for net in board.nets}
    by_chip = collections.defaultdict(list)
    for net in board.nets:
        for d, n, nm in net.pins:
            if CHIP.match(d) and nm and of_net[id(net)]:
                by_chip[d].append((n, nm, {squash(x) for x in nm.split("/")}, net))
    out = []
    for d, pins in by_chip.items():
        for i, (n, nm, mine, net) in enumerate(pins):
            for n2, nm2, theirs, net2 in pins[i + 1:]:
                here, there = of_net[id(net)], of_net[id(net2)]
                if net is not net2 and mine & there and theirs & here and not mine & here and not theirs & there:
                    out.append((d, n, f"SUSPECT swap: {d} pin {n} ({nm}) is on net '{net.name}' and pin {n2} ({nm2}) on net '{net2.name}': each carries the other's name"))
    return out


def pair_suspects(board):
    """Two single-function chip pins on one net that form a pair which never shares a net."""
    out = []
    for net in board.nets:
        chips = [(d, n, nm, re.sub(r"\d", "", squash(nm))) for d, n, nm in net.pins if CHIP.match(d) and nm and "/" not in nm]
        for i, (d, n, nm, word) in enumerate(chips):
            for d2, n2, nm2, word2 in chips[i + 1:]:
                paired = any({word, word2} == set(p) for p in PAIRS) or (d != d2 and any(word in s and word2 in s for s in SAME))
                if paired and net.name != "":
                    out.append((d, n, f"SUSPECT pair: {d} pin {n} ({nm}) and {d2} pin {n2} ({nm2}) are on one net ('{net.name}')"))
    return out


def sibling_suspects(board):
    """Two-pin parts in the same position with another value, or starting at the same kind of pin and ending elsewhere."""
    out, same, start = [], collections.defaultdict(list), collections.defaultdict(list)
    letters = lambda d: re.match(r"[A-Za-z]*", d).group(0)
    for d, value, ends in board.two_pin():
        if any(map(board.anchored, ends)):
            same[(letters(d), tuple(sorted(ends)))].append((d, value))
        for here, there in (ends, ends[::-1]):
            if board.anchored(here) and any("#" in label for _k, label in here[1]):  # one end on a channel pin: the other end should match its siblings'
                start[(letters(d), here)].append((d, there))
    for rest, others, _top in odd_ones(same):
        text = lambda d: board.parts.get(d, {}).get("value", "") or "no value"
        for d, _v in rest:
            out.append((d, "", f"SUSPECT value: {d} = {text(d)}, while {', '.join(others[:6])} in the same position = {text(others[0])}"))
    for key, members in start.items():
        for rest, others, top in odd_ones({key: members}):
            for d, there in rest:
                out.append((d, "", f"SUSPECT position: {d} starts like {', '.join(others[:6])} (at {show(key[1])}) but ends on {show(there)}, the others on {show(top)}"))
    return out


def suspects(netlist):
    """[(designator, pin number or '', the line to print)] of every suspect, in a fixed order."""
    board = Board(netlist)
    swapped = swap_suspects(board)
    told = {(d, n) for d, n, _line in swapped} | {(d, m.group(1)) for d, _n, line in swapped for m in [re.search(r"and pin (\w+)", line)]}
    found = swapped + [s for s in name_suspects(board) if s[:2] not in told] + pair_suspects(board) + sibling_suspects(board)
    return list(dict.fromkeys(found))


def main(argv):
    for out in (sys.stdout, sys.stderr):
        if hasattr(out, "reconfigure"):
            out.reconfigure(encoding="utf-8", errors="replace")
    if len(argv) != 1 or argv[0].startswith("-"):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        with open(argv[0], encoding="utf-8-sig") as f:
            netlist = f.read()
    except OSError as e:
        print(f"netlist_checks: {e}", file=sys.stderr)
        return 2
    if "# NETS" not in netlist:
        print(f"netlist_checks: {argv[0]} has no '# NETS' section: not an extract_netlist.py output", file=sys.stderr)
        return 2
    found = suspects(netlist)
    for _d, _n, line in found:
        print(line)
    print(f"{len(found)} suspect(s). Answer each in the report: a finding, a line under 'Checked and fine' that names the part and says why it is right, or 'Could not check'.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
