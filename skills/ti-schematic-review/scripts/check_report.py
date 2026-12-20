#!/usr/bin/env python3
"""Reject a schematic review report whose rows cite a page the TI tools did not return in this session, or that is out of form; standard library only."""
import glob
import hashlib
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import netlist_checks as nl  # noqa: E402

SECTIONS = ("Findings", "Findings on parts that are not fitted", "Notes", "Checked and fine", "Could not check")
TABLES = {"Findings": ("#", "Severity", "Part", "Net / pin", "Finding", "Rule", "Source", "Confidence"),
          "Findings on parts that are not fitted": ("#", "Severity", "Part", "Net / pin", "Finding", "Rule", "Source", "Confidence"),
          "Notes": ("#", "Part", "Net / pin", "Note", "Source")}
LEVELS = ("high", "medium", "low")
DOCUMENT = re.compile(r"\b(?=[A-Z0-9-]*[A-Z])(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{4,}\b")  # SLASEX6C, SLVSAG7F, LMH0024
PAGE = re.compile(r"\bp(?:ages?|p?\.)?\s*(\d+)(?:\s*(?:-|–|to|and|,)\s*(\d+))?", re.I)
DESIGNATOR = re.compile(r"(?<![\w.])[A-Z]{1,4}\d+[A-Z]?(?![\w])")
OPENED = ("read_datasheet", "view_datasheet_page", "get_design_rules", "get_pins", "check_errata")  # tools whose answer is the page's content
SILICON = re.compile(r"(?:U|IC)\d+[A-Z]?$")  # designators of integrated circuits: a document of another part proves nothing about them
FROM_PART = re.compile(r"\bget_part\b\W*([A-Z0-9][A-Z0-9/.+-]{3,})?", re.I)
QUOTED = re.compile(r'["“”„]([^"“”„]+)["“”]')
ABOUT_PART = ("get_part", "get_pins", "get_design_rules", "check_errata")  # tools asked about one part: the documents in the answer are that part's
FOUND = ("search_datasheets", "get_part", "cross_reference", "find_parts", "compare_parts")  # tools that only point at a page
USAGE = ("usage: check_report.py REPORT.md --netlist NETLIST.txt (--transcript SESSION.jsonl | --transcript auto | --pages PAGES.txt | --form-only)\n"
         "Exits 1 and lists every row that cites a document and page no TI tool returned in this session, lacks a document and page, has a wrong\n"
         "severity or confidence, quotes no words of the cited page or words that do not stand there, names a part the netlist does not have, stands under the wrong heading, cites a document of another part,\n"
         "or rates a part the source only recommends as high, or puts a pin on a labelled net ('NET (pin N)') other than the netlist's (a name with or without its '[local to sheet ...]' mark, or an alias, is that net).\n"
         "Also rejected: a supply pin of a TI chip without pin evidence ('NET (pin N: other pins on that net)' under 'Checked and fine', or the pin in a row or under 'Could not check'), evidence the netlist\n"
         "does not show, a statement 'R5 ... to NET' about a two-pin part with no pin on that net, a suspect of netlist_checks.py the report does not answer, and a finding about floating, pulls or direction on a net that reaches no TI part.\n"
         "A Source without a page is accepted in three forms: 'get_part PART' (status, orderables;\n"
         "asked in this session), 'netlist' (only on a part the TI tools do not know) and 'engineering' (reasoning with numbers, confidence medium or low).\n"
         "With a session file, every fitted TI part of the netlist needs a page of its own datasheet opened and a row or line in the report.\n"
         "--transcript: the Claude Code session file (auto = this session's own, else the newest one of the current folder's project); the pages are taken from the tool results in it.\n"
         "--pages: where no session file exists, a text file with one 'DOCUMENT PAGE' line per page a tool returned and 'get_part PART' per part looked up; quotes are then not compared.\n"
         "--form-only: check the form without the citations, and say so.")


def sections(text):
    """Heading -> the lines below it."""
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"##\s+(.+?)\s*$", line)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif cur:
            out[cur].append(line)
    return out


def rows(lines):
    """The data rows of the first markdown table in the lines, as lists of cells; None when there is no table."""
    table = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines if ln.strip().startswith("|")]
    if not table:
        return None
    return [r for r in table[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]


def netlist_facts(netlist):
    """(designators marked NOT FITTED, every designator, whether the netlist is partial, the assembly variant it follows or None) of an extract_netlist.py output."""
    parts = nl.parts_table(netlist)
    variant = re.search(r"per assembly variant '([^']*)'", netlist.split("# PARTS", 1)[0])
    return {d for d, p in parts.items() if not p["fitted"]}, set(parts), netlist.startswith("# PARTIAL NETLIST"), variant.group(1) if variant else None


def pin_nets(netlist):
    """{(designator, pin number): (net name without its sheet-scope mark, pin name, the net's other names...)} of the pins on a net."""
    return {(d, n): (net.name, name) + net.aliases for net in nl.net_table(netlist) if net.name for d, n, name in net.pins}


def same_net(a, b):
    """Whether two net names are the same, ignoring case, spaces, slashes, dashes and underscores."""
    clean = lambda n: re.sub(r"[\s\\/_+-]", "", n).upper()
    return clean(a) == clean(b)


UNNAMED = re.compile(r"(?:Net[A-Z]+\d+_\d+|N\$\d+|unnamed.*|\(?not connected\)?|open|NC|no net)$", re.I)  # names a tool gives a net without a label


def wrong_pins(cell, on, nets):
    """Claims 'NET (pin N)' in a Net / pin cell where pin N of the row's part sits, per the netlist, on a different labelled net."""
    bad = []
    for m in re.finditer(r"([^;()]+?)\s*\(pins?\s+([A-Za-z0-9, /]+?)\)", nl.LOCAL.sub("", cell)):  # 'NET [local to sheet X] (pin N)' names the net NET
        names = [re.sub(r"\s+net$", "", n.strip().strip("`*'\"").strip(), flags=re.I) for n in re.split(r"\s*[/,]\s*|\s+and\s+", m.group(1))]
        names = [n for n in names if n and " " not in n]
        for pin in re.findall(r"[A-Za-z]?\d+", m.group(2)):
            real = [nets[(d, pin)] for d in on if (d, pin) in nets]
            if not real or not names or any(UNNAMED.match(n) for n in names) or all(UNNAMED.match(r[0]) for r in real):
                continue
            if not any(same_net(n, x) or n.upper() in x.upper().split("/") for n in names for r in real for x in r):
                bad.append(f"pin {pin} of {', '.join(sorted(on))} is on net '{', '.join(sorted({r[0] for r in real}))}' in the netlist, not '{m.group(1).strip()}'")
    return bad


def texts(x):
    """Every string inside a tool result (a string, or blocks with text)."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, list):
        for v in x:
            yield from texts(v)
    elif isinstance(x, dict):
        for k, v in x.items():
            if k in ("text", "content"):
                yield from texts(v)


class Session(dict):
    """{(document, page): 'opened' or 'found'}, with what else the tool answers say: parts of each document, the parts looked up, and the design rules."""

    def __init__(self, *args):
        super().__init__(*args)
        self.passages, self.unread, self.uncompared = {}, set(), []  # (document, page) -> its texts as tokens; pages whose text the session does not hold; rows with such a page
        self.docs, self.looked_up, self.known, self.rules, self.asked = {}, set(), set(), [], set()  # document -> parts; get_part; parts of TI any tool knows; (doc, page, kind, pins)

    def read(self, tool, text):
        """Take the parts and rules out of one answer; an answer that is no JSON object has none to give."""
        try:
            data = json.loads(text)
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        part = str(data.get("part_number") or "").upper()
        if part and tool in ABOUT_PART:
            if tool == "get_part":
                self.looked_up.add(part)
            if str(data.get("vendor") or "TI") == "TI":
                self.known.add(part)
            listed = {str(d["doc"]).upper() for k in ("indexed_docs", "packages") for d in data.get(k) or [] if isinstance(d, dict) and d.get("doc")}
            for doc in listed | {d for d, _p in pairs_in(text)}:
                self.docs.setdefault(doc, set()).add(part)
        for d in [data] + [r for r in data.get("results") or [] if isinstance(r, dict)]:
            if d.get("doc") and isinstance(d.get("covers"), str):
                self.docs.setdefault(str(d["doc"]).upper(), set()).update(d["covers"].upper().split())
        for r in data.get("rules") or []:
            for at in [r] + (r.get("also_in") or []) if isinstance(r, dict) else []:
                if at.get("doc") and isinstance(at.get("page"), int):
                    self.rules.append((str(at["doc"]).upper(), at["page"], at.get("kind") or r.get("kind"), frozenset(str(x).upper() for x in r.get("pins") or [])))

    def hold(self, tool, text):
        """Keep the words of each page in one answer: the page's text, a design rule's own quote, or a pin or erratum row."""
        try:
            data = json.loads(text)
        except ValueError:
            self.unread |= pairs_in(text)
            return
        docs, loose = {d for d, _p in pairs_in(text)}, []

        def keep(doc, page, words):
            if words and doc:
                self.passages.setdefault((doc, page), []).extend([tokens(words), tokens(re.sub(r"\(\d\)", " ", words))])  # with and without footnote marks: a quote may leave (1) out, not change it
            elif words:
                loose.append((page, words))

        def walk(node, doc):
            if isinstance(node, list):
                for v in node:
                    walk(v, doc)
            elif isinstance(node, dict):
                doc = str(node["doc"]).upper() if isinstance(node.get("doc"), str) else doc
                if isinstance(node.get("page"), int):
                    field = {"read_datasheet": "text", "get_design_rules": "quote"}.get(tool)
                    keep(doc, node["page"], str(node.get(field) or "") if field else leaves(node))
                    for line in pin_lines(node.get("pin_name"), node.get("functions")) if tool == "get_pins" else []:
                        keep(doc, node["page"], line)
                if isinstance(node.get("columns"), list) and "page" in node["columns"]:
                    at = node["columns"].index("page")
                    for r in node.get("rows") or []:
                        if isinstance(r, list) and len(r) > at and isinstance(r[at], int):
                            keep(doc, r[at], leaves(r[:at] + r[at + 1:]))
                            for line in pin_lines(r[1], next((c for c, h in zip(r, node["columns"]) if str(h).startswith("functions")), "")) if tool == "get_pins" else []:
                                keep(doc, r[at], line)
                for v in node.values():
                    walk(v, doc)

        walk(data, None)
        for page, words in loose:
            for doc in docs:
                keep(doc, page, words)

    def knows(self, number):
        return any(same_number(number, k) for k in self.known)


def tokens(s):
    """The words, numbers with their sign, and comparison signs of a text: spacing, line breaks and other punctuation do not matter, 110 and 10 or -0.3 and 0.3 differ."""
    s = unicodedata.normalize("NFKC", s).lower().replace("\u03bc", "u").replace(">=", "≥").replace("<=", "≤")
    s = re.sub(r"\+\s?/\s?[-–−]", "±", s)
    s = re.sub(r"(?<=[a-z])[-‐‑–]\s*(?=[a-z])", "", s)  # open-drain, also when broken at the line end
    found = re.findall(r"±\s*\d+(?:\.\d+)?|(?<![0-9)])[-–−] ?\d+(?:\.\d+)?|−\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?|[^\W\d_]+|[<>≤≥]", s)
    return [re.sub(r"\s", "", t).replace("–", "-").replace("−", "-") for t in found]


def pieces_of(quote):
    """The parts of a quote around its ellipses, as tokens."""
    return [t for t in map(tokens, re.split(r"\[?(?:\.{3}|…)\]?", quote)) if t]


def quotes_in(cell):
    """The quoted passages of a cell that are long enough to prove something: three words or more, each part around an ellipsis two or more."""
    return [q for q in QUOTED.findall(cell) if sum(len(re.findall(r"[^\s:]+", p)) for p in re.split(r"\[?(?:\.{3}|…)\]?", q)) >= 3 and all(len(t) >= 2 for t in pieces_of(q))]


def stands_in(quote, passages):
    """Whether one passage holds the quote word for word, its parts in order and at most 80 words apart."""
    pieces = pieces_of(quote)

    def follows(page, parts, start, last):
        if not parts:
            return True
        n = len(parts[0])
        return any(page[k:k + n] == parts[0] and follows(page, parts[1:], k + n, k + n + 80) for k in range(start, min(last, len(page) - n) + 1))

    return bool(pieces) and any(follows(page, pieces, 0, len(page)) for page in passages)


def leaves(x):
    """Every value inside a tool answer's row, as text in reading order; links and the page itself left out."""
    if isinstance(x, dict):
        return " ".join(leaves(v) for k, v in x.items() if k not in ("url", "doc", "page"))
    if isinstance(x, list):
        return " ".join(map(leaves, x))
    return "" if x is None or isinstance(x, bool) else str(x)


def pin_lines(name, functions):
    """'PB7 3:SPI1_POCI' for each function of a pin, from either form of a get_pins answer."""
    listed = functions.split() if isinstance(functions, str) else [f"{f.get('mux') or '-'}:{f.get('function')}" for f in functions or [] if isinstance(f, dict)]
    return [f"{name} {f}" for f in listed]


def same_number(a, b):
    """Whether two part numbers name one part: one is the other plus package, version or reel letters."""
    a, b = a.upper(), b.upper()
    return min(len(a), len(b)) >= 5 and (a.startswith(b) or b.startswith(a))


def pairs_in(text):
    """{(document, page)} a tool answer names: a page belongs to the doc of its own row, else of the row around it, else to every doc of the answer."""
    try:
        data = json.loads(text)
    except ValueError:  # not JSON (a cut or plain-text answer): every doc of the answer with every page of it
        docs = {d.upper() for d in re.findall(r'"doc"\s*:\s*"([^"]+)"', text)}
        return {(d, int(p)) for d in docs for p in re.findall(r'"page"\s*:\s*(\d+)', text) + re.findall(r"#page=(\d+)", text)}
    out, docs, loose = set(), set(), set()

    def walk(node, doc):
        if isinstance(node, dict):
            doc = str(node["doc"]).upper() if isinstance(node.get("doc"), str) else doc
            if doc:
                docs.add(doc)
            if isinstance(node.get("page"), int):
                (out.add((doc, node["page"])) if doc else loose.add(node["page"]))
            if isinstance(node.get("columns"), list) and "page" in node["columns"] and isinstance(node.get("rows"), list):  # a table: the page is a cell
                at = node["columns"].index("page")
                for r in node["rows"]:
                    if isinstance(r, list) and len(r) > at and isinstance(r[at], int):
                        (out.add((doc, r[at])) if doc else loose.add(r[at]))
            for v in node.values():
                walk(v, doc)
        elif isinstance(node, list):
            for v in node:
                walk(v, doc)

    walk(data, None)
    return out | {(d, p) for d in docs for p in loose}


def session_pages(path):
    """The Session of the TI tool results in a Claude Code session file."""
    calls, seen = {}, Session()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"tool_use"' not in line and '"tool_result"' not in line:
                continue
            try:
                msg = json.loads(line).get("message") or {}
            except ValueError:
                continue  # a line cut off by a crash holds no whole tool result
            for block in msg.get("content") if isinstance(msg.get("content"), list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    calls[block.get("id")] = (str(block.get("name", "")).rsplit("__", 1)[-1], block.get("input") or {})
                elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                    tool, given = calls[block["tool_use_id"]]
                    if tool in ("get_part", "cross_reference", "find_parts"):  # asked, also when the answer is an error: a part the tools do not know was still looked up
                        seen.asked |= {str(v).upper() for k, v in given.items() if k in ("part_number", "text", "competitor_part") and v}
                    if block.get("is_error") or tool not in OPENED + FOUND:
                        continue
                    got = set()
                    for t in texts(block.get("content")):
                        got |= pairs_in(t)
                        seen.read(tool, t)
                        if tool in OPENED:
                            seen.hold(tool, t)
                    if tool == "view_datasheet_page" and given.get("doc") and isinstance(given.get("page"), int):  # its answer is a picture
                        got.add((str(given["doc"]).upper(), given["page"]))
                    how = "opened" if tool in OPENED else "found"
                    for pair in got:
                        if seen.get(pair) != "opened":
                            seen[pair] = how
    return seen


def read_text(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def listed_pages(path):
    """The Session of a text file with one 'DOCUMENT PAGE' line per page, and 'get_part PART' per part looked up."""
    seen = Session()
    for n, line in enumerate(read_text(path).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        looked = re.match(r"\s*get_part\s+(\S+)\s*$", line)
        if looked:
            seen.looked_up.add(looked.group(1).upper())
            seen.known.add(looked.group(1).upper())
            continue
        m = re.match(r"\s*([A-Za-z0-9-]+)[\s,:]+(?:p\.?\s*)?(\d+)\b", line)
        if not m:
            raise ValueError(f"{path} line {n}: expected 'DOCUMENT PAGE', got {line.strip()[:60]!r}")
        seen[(m.group(1).upper(), int(m.group(2)))] = "opened"
        seen.unread.add((m.group(1).upper(), int(m.group(2))))
    return seen


def newest_session():
    """This session's file by the id Claude Code gives its commands, else the newest one of the current folder's project."""
    installed = os.path.abspath(__file__).split(os.sep + "skills" + os.sep)[0]  # a login shell may reset CLAUDE_CONFIG_DIR; <config>/skills/<skill>/scripts tells it too
    homes = [h for h in (installed, os.environ.get("CLAUDE_CONFIG_DIR"), os.path.expanduser("~/.claude")) if h and os.path.isdir(os.path.join(h, "projects"))]
    slug, own = re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()), os.environ.get("CLAUDE_CODE_SESSION_ID")
    for parts in ([("*", glob.escape(own) + ".jsonl")] if own else []) + [(slug, "*.jsonl")]:
        files = [f for h in homes for f in glob.glob(os.path.join(glob.escape(h), "projects", *parts))]
        if files:
            return max(files, key=os.path.getmtime)
    raise ValueError(f"no session file for {slug} below {', '.join(homes) or 'any Claude Code folder'}; run this in the folder Claude Code was started in, or give the file with --transcript")


def cited(source):
    """[(document, [pages])] of a Source cell; a document is the id before its pages, links only count when no id stands outside them."""
    plain = re.sub(r"https?://[^\s)\]|]+", " ", source)
    text = plain if DOCUMENT.search(plain) else source
    docs, out = list(DOCUMENT.finditer(text)), []
    for m, nxt in zip(docs, docs[1:] + [None]):
        pages = []
        for p in PAGE.finditer(text[m.end():nxt.start() if nxt else len(text)]):
            a, b = int(p.group(1)), int(p.group(2) or p.group(1))
            pages += list(range(a, b + 1)) if 0 <= b - a <= 20 else [a, b]
        if pages:
            out.append((m.group(0), list(dict.fromkeys(pages))))
    return out


def part_numbers_of(netlist):
    """Designator -> the part numbers its row in the netlist gives (library name, comment, value, manufacturer part number)."""
    return {d: {w.upper() for k in ("lib", "comment", "value", "mpn") for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9/.+-]{4,}", p[k]) if re.search(r"\d", w)}
            for d, p in nl.parts_table(netlist).items()}


def without_page(source, numbers, seen):
    """(is the Source one of the two forms without a page, the reason to reject it or None); numbers = the part numbers of the row's parts."""
    asked = FROM_PART.search(source)
    if asked:
        part = (asked.group(1) or "").upper().rstrip(".,;)")
        if not part:
            return True, "source 'get_part' must name the part that was looked up, such as 'get_part MSPM0G3507'"
        if seen is not None and part not in seen.looked_up:
            return True, f"'get_part {part}' was not called with success in this session (parts looked up: {', '.join(sorted(seen.looked_up)) or 'none'})"
        if numbers and not any(same_number(part, n) for n in numbers):
            return True, f"'get_part {part}' is not the part number of the row's part ({', '.join(sorted(numbers))})"
        return True, None
    if re.match(r"\W*engineering\b", source, re.I):
        return True, None
    if re.match(r"\W*netlist\b", source, re.I):
        known = sorted(n for n in numbers if seen is not None and seen.knows(n))
        return True, f"source 'netlist' on {known[0]}, a part the TI tools know: cite the page of its document that makes this a fault" if known else None
    return False, None


def asked_part(source):
    """Whether a Source cell is the form 'get_part PART'."""
    return bool(FROM_PART.search(source))


def engineering_row(cell):
    """Why an 'engineering' row is rejected, or None: such a row has no page, so it states its reasoning with numbers and claims at most medium confidence."""
    if cell.get("Confidence", "").lower() == "high":
        return "source 'engineering' has no datasheet page; its confidence is medium or low"
    rule = cell.get("Rule", "")
    if len(re.findall(r"\w+", rule)) < 6 or not re.search(r"\d", rule):
        return "source 'engineering': the Rule cell gives the reasoning (the principle and the computed numbers), six words or more"
    return None


def ti_parts(netlist):
    """Part number -> designators, for the fitted parts of the netlist whose manufacturer is Texas Instruments."""
    out = {}
    for d, p in nl.parts_table(netlist).items():
        chip = re.match(r"(?:U|IC|Q|D|RT|VR|PS|Z)\d", d)  # test points, connectors and boards also carry TI as maker
        if chip and p["fitted"] and re.fullmatch(r"(?i)texas instruments.*|ti", p["maker"]):
            number = next((c for c in (p["mpn"], p["comment"], p["value"], p["lib"]) if re.match(r"[A-Za-z]{2,}\d", c)), "")
            if number:
                out.setdefault(number.upper(), []).append(d)
    return out


def uncovered(report, netlist, seen):
    """TI parts of the netlist that no opened page of their own documents backs, or that the report never names outside 'Could not check'."""
    found = sections(report)
    said = "\n".join(ln for name in SECTIONS if name != "Could not check" for ln in found.get(name, []))
    opened = {d for (d, _p), how in seen.items() if how == "opened"}
    bad = []
    for number, refs in sorted(ti_parts(netlist).items()):
        base = re.match(r"[A-Z0-9-]*\d", number).group(0)  # the part number without package and reel letters
        names = lambda text: re.search(rf"(?i)\b{re.escape(base)}", text) or any(re.search(rf"\b{re.escape(r)}\b", text) for r in refs)
        own = [d for d in opened if any(same_number(number, q) for q in seen.docs.get(d, ()))]
        known = seen.knows(number) or any(same_number(number, q) for qs in seen.docs.values() for q in qs)
        if not own and known:
            bad.append(f"TI part {number} ({', '.join(refs[:6])}) has no page of its own datasheet opened in this session: read its pin functions, "
                       "recommended operating conditions and application pages with read_datasheet, check every pin against them, and report it")
        elif not own and not any(same_number(number, a) or a.startswith(base) for a in seen.asked):
            bad.append(f"TI part {number} ({', '.join(refs[:6])}) was never looked up: call get_part on it, open its datasheet and check it; "
                       "only a part the tools do not know goes under 'Could not check'")
        elif not own:
            if not names("\n".join(found.get("Could not check", []))):
                bad.append(f"TI part {number} is unknown to the TI tools (get_part, cross_reference); name it under 'Could not check'")
        elif not names(said):
            bad.append(f"TI part {number} ({', '.join(refs[:6])}) is named in no finding, note or 'Checked and fine' line: say what was checked on it")
    return bad


SUPPLY_PIN = re.compile(r"[ADGP]?V(?:DD|CC|SS|EE|IN|BAT|BUS|M|S|CORE|CAP|REG|REF|IO)[A-Z]?\d?[+-]?|[ADP]?GND\d?[A-Z]?|V[+-]|CAP|REFIN|IN|OUT|VOUT", re.I)  # a symbol's pin name
EVIDENCE = re.compile(r"([^\s,;:()]+)\s*\(pins?\s+([A-Za-z]?\d+(?:\s*(?:,|and)\s*[A-Za-z]?\d+)*)(?:\s+([^():;,]*))?\s*(?:[:;]\s*((?:[^()]|\([^()]*\))*))?\)")  # NET (pin N: C1.1, U2.5)
BEHAVIOUR = re.compile(r"\bfloat|\binternal pull|\bpull-?(?:up|down)|\bcontention|\bdrives? against|\bboth driv|\btwo (?:outputs|drivers)|\bdirection", re.I)


def pin_evidence(found, netlist, chips):
    """Why the pin evidence under 'Checked and fine' fails: a pin on another net, a part that is not on that net, a supply pin of a TI chip named nowhere."""
    table = nl.net_table(netlist)
    at = {(d, n): net for net in table for d, n, _name in net.pins}
    known, bad, shown = {d for d, _n in at}, [], set()
    for line in found.get("Checked and fine", []):
        text = nl.LOCAL.sub("", line)
        claims = list(EVIDENCE.finditer(text))
        outside = [(m.start(), m.group(0)) for m in DESIGNATOR.finditer(text) if m.group(0) in known and not any(c.start(2) <= m.start() < c.end() for c in claims)]
        for c in claims:
            pins = re.findall(r"[A-Za-z]?\d+", c.group(2))
            owner = next((d for pos, d in reversed(outside) if pos < c.start() and all((d, n) in at for n in pins)), None)
            if owner is None:
                before = [d for pos, d in outside if pos < c.start()]
                if before:
                    bad.append(f"Checked and fine: '{c.group(0)[:60]}' names a pin that {before[-1]} does not have in the netlist; write the part before its pins")
                continue
            for n in pins:
                net = at[(owner, n)]
                label = next((name for d, m, name in net.pins if (d, m) == (owner, n)), "")
                own = nl.squash(c.group(1)) in {nl.squash(x) for x in label.split("/") if x} and not any(same_net(c.group(1), x) for x in (net.name,) + net.aliases)
                if own and not c.group(4) and not re.match(r"(?:on|to|at|=)\s", c.group(3) or ""):
                    continue  # 'EN (pin 3)' names the pin by its own name: no claim about its net, and no evidence
                shown.add((owner, n))
                if not net.name:
                    bad.append(f"Checked and fine: pin {n} of {owner} is on no net in the netlist; it cannot be fine by its net: report it, or say under 'Could not check' why it may stay open")
                    continue
                on = re.match(r"(?:on|to|at|=)\s+(?:net\s+)?(\S+)", c.group(3) or "")  # 'VDD (pin 4 on 3V3: ...)' names the pin first, then its net
                wrong = wrong_pins(f"{on.group(1) if on else c.group(1)} (pin {n})", {owner}, {(owner, n): (net.name, "") + net.aliases})
                bad += [f"Checked and fine: {w}; re-read the pin in the netlist" for w in wrong]
                others = [(m.group(1), m.group(2)) for m in nl.PIN.finditer(c.group(4) or "")]
                others += [(d, None) for d in DESIGNATOR.findall(nl.PIN.sub(" ", c.group(4) or "")) if d in known]
                there = {(d, m) for d, m, _name in net.pins} | {(d, None) for d, _m, _name in net.pins}
                off = [f"{d}.{m}" if m else d for d, m in others if (d, m) not in there]
                real = ", ".join(f"{d}.{m}" for d, m, _name in net.pins[:8] if (d, m) != (owner, n))
                if off:
                    bad.append(f"Checked and fine: {', '.join(off)} is not on the net of pin {n} of {owner} ('{net.name}': {real or 'no other pin'}); a pin is fine by what it is tied to, not by the net's name")
                elif not others and len(net.pins) > 1:
                    bad.append(f"Checked and fine: '{c.group(0)[:60]}' does not say what else is on the net; write 'NET (pin N: other pins on that net)' as the netlist has them")
    rows_said = {(d, n) for name in TABLES for r in rows(found.get(name, [])) or [] if len(r) == len(TABLES[name])
                 for d in DESIGNATOR.findall(r[TABLES[name].index("Part")]) for m in re.finditer(r"\bpins?\b([^()]*)", r[TABLES[name].index("Net / pin")], re.I)
                 for n in re.findall(r"[A-Za-z]?\d+", m.group(1))}
    open_said = {(d, n) for ln in found.get("Could not check", []) for d in DESIGNATOR.findall(ln) for m in re.finditer(r"\bpins?\b([^().;]*)", ln, re.I)
                 for n in re.findall(r"[A-Za-z]?\d+", m.group(1))}
    for chip in sorted(chips):
        if not nl.CHIP.match(chip):
            continue
        need = {(n, name) for (d, n), net in at.items() if d == chip for dd, nn, name in net.pins if (dd, nn) == (d, n) and SUPPLY_PIN.fullmatch(name.strip("~"))}
        missing = [f"{n} ({name})" for n, name in sorted(need, key=lambda p: (len(p[0]), p[0])) if (chip, n) not in shown | rows_said | open_said]
        if missing:
            bad.append(f"{chip}: supply pins {', '.join(missing)} have no pin evidence")
    if any(b.endswith("have no pin evidence") for b in bad):
        bad.append("pin evidence: read each of these pins in the extractor's --pins table and write under 'Checked and fine' 'NET (pin N: other pins on that net)' "
                   "with what feeds it, or name the pin in a finding or under 'Could not check'; the net's name alone proves nothing")
    return bad


def wrong_ends(report, netlist):
    """Statements 'R5 ... to NET' about a two-pin part that has no pin on that net: the report says what a part is tied to without reading it."""
    table = nl.net_table(netlist)
    nets = {nl.squash(x): net for net in table if net.name for x in (net.name,) + net.aliases}
    ends = {}
    for net in table:
        for d, _n, _name in net.pins:
            ends.setdefault(d, []).append(net)
    bad = []
    text = nl.LOCAL.sub("", report)
    for m in re.finditer(r"(?<![\w.])((?:R|C|L|FB)\d+[A-Z]?)(?![\w.])([^.;|\n]{0,80})", text):
        d = m.group(1)
        lead = re.search(r"[^.;|\n]{0,40}$", text[:m.start()]).group(0)  # 'connect R5 to VDD' is advice, not what the netlist shows
        for t in list(re.finditer(r"\bto\s+(?:the\s+)?(?:net\s+)?([^\s,;:()|]+)", m.group(2)))[:1]:  # the first target only: a later one may belong to another subject
            name, before, after = nl.squash(t.group(1)).replace("`", ""), m.group(2)[:t.start()], m.group(2)[t.end():]
            if len(ends.get(d, [])) != 2 or name not in nets or nets[name] in ends[d] or DESIGNATOR.search(before):  # another part in between: said of that one
                continue
            if re.search(r"\b(?:instead|should|must|would|not|no|n't|missing|absent|needs?|belongs?|from)\b", before, re.I) or re.match(r"\s*(?:is\s+|are\s+)?(?:missing|absent|not\b)", after, re.I):
                continue
            if re.search(r"\b(?:move|connect|reconnect|tie|route|wire|rewire|change|fix|should|must|instead|add|fit)\b", lead, re.I):
                continue
            bad.append(f"'{d}{before}{t.group(0)}'"[:80] + f": {d} has no pin on net '{nets[name].name}' in the netlist (its pins are on {', '.join(repr(n.name or 'no net') for n in ends[d])}); "
                       "read the part's two nets before saying what it is tied to, and judge the pin again")
    return list(dict.fromkeys(bad))


def unanswered(report, netlist):
    """The suspects of netlist_checks.py that no line of the report answers: each needs its part, and its pin where it has one, named in one line."""
    lines, bad = report.splitlines(), []
    for d, n, text in nl.suspects(netlist):
        named = lambda ln: re.search(rf"(?<![\w.]){re.escape(d)}(?!\w)", ln) and (not n or re.search(rf"(?<![\w.]){re.escape(n)}(?!\w)|(?<![\w.]){re.escape(d)}\.{re.escape(n)}(?!\w)", ln))
        if not any(named(ln) for ln in lines):
            bad.append(f"not answered: {text}. Name {d}{' and pin ' + n if n else ''} in a finding, in a line under 'Checked and fine' that says why it is right, or under 'Could not check'")
    return bad


def unread_part(cell, on, netlist, chips, seen):
    """Why a finding without a page claims too much: it says how a pin behaves (floats, pulls, direction) on a net that reaches no TI part, so no datasheet read backs it."""
    if not BEHAVIOUR.search(cell["Finding"]):
        return None
    table = nl.net_table(netlist)
    names = {nl.squash(x) for x in re.findall(r"[^\s,;()=|]+", nl.LOCAL.sub("", cell["Net / pin"]))}
    numbers = {n for m in re.finditer(r"\bpins?\b([^()]*)", cell["Net / pin"], re.I) for n in re.findall(r"[A-Za-z]?\d+", m.group(1))}
    hit = [net for net in table if (net.name and names & {nl.squash(x) for x in (net.name,) + net.aliases}) or any(d in on and n in numbers for d, n, _name in net.pins)]
    reach = {d for net in hit for d, _n, _name in net.pins} | set(on)
    ti = {d for d in reach if d in chips or (seen is not None and any(seen.knows(x) for x in part_numbers_of(netlist).get(d, ())))}
    if ti or not reach:
        return None
    return ("the finding says how a pin behaves (floating, a pull, a direction) on a net that reaches no TI part, and no datasheet of the other parts was read: "
            "move it to 'Could not check' with the question their datasheet must answer")


def wrong_part(doc, named, numbers_of, part_cell, seen):
    """Why a document cannot prove a claim about the row's parts: the session ties it only to other parts. None when it can, or when nothing is known."""
    parts = seen.docs.get(doc.upper())
    if not parts:
        return None
    given = {w.upper() for w in DOCUMENT.findall(part_cell)}
    numbers = {d: numbers_of.get(d, set()) | (given if len(named) == 1 else set()) for d in named}
    if any(same_number(n, p) for ns in numbers.values() for n in ns for p in parts):
        return None
    other = sorted(d for d, ns in numbers.items() if ns and (SILICON.match(d) or any(seen.knows(n) for n in ns)))
    if not other or len(other) < len(named):  # a resistor or connector in the Part cell: the document of the chip it belongs to is the right one
        return None
    return f"'{doc}' is a document of {', '.join(sorted(parts)[:4])}, not of {', '.join(other)}; put the part whose document states the rule in the Part cell"


def only_recommended(cites, pins, seen):
    """Whether every design rule the session returned for the cited pages and the row's pins is a recommendation."""
    words = {w.upper() for w in re.findall(r"[A-Za-z][\w+-]*", pins)}
    kinds = {k for d, p, k, of in seen.rules if of & words and any(d == doc.upper() and p in pages for doc, pages in cites)}
    return kinds == {"recommended_part"}


def misquoted(rule, cites, seen, where):
    """Why the Rule cell does not prove the row: no quoted passage, or one that stands on none of the cited pages; None when it does."""
    quotes = quotes_in(rule)
    if not quotes:
        return "the Rule cell quotes nothing; copy the words or the table row that state the rule from the cited page, three words or more, in double quotes"
    pages = [(doc.upper(), p) for doc, ps in cites for p in ps]
    if seen is None or any(at not in seen for at in pages):  # a page no tool returned is rejected on its own
        return None
    for q in quotes:
        if any(stands_in(q, seen.passages.get(at, [])) for at in pages):
            continue
        if any(at in seen.unread for at in pages):
            seen.uncompared.append(where)
            continue
        picture = [at for at in pages if not seen.passages.get(at)]
        return (f"the quote '{q[:90]}' does not stand on {', '.join(f'{d} p. {p}' for d, p in pages[:6])} as the TI tools returned it; "
                + (f"{picture[0][0]} p. {picture[0][1]} was never read as text: open it with read_datasheet and quote that" if picture else
                   "copy it word for word from the page that has it and cite that page (read_datasheet gives the page's text), or drop the quotation marks of words that are yours"))
    return None


def check(report, netlist=None, seen=None, own_run=True):
    """The reasons to reject the report; empty when it is in form. `seen` = the session's pages, None = not checked; own_run=False leaves out what each run of a merge proved itself."""
    bad, found = [], sections(report)
    for name in SECTIONS:
        if name not in found:
            bad.append(f"section '## {name}' is missing")
    gone, known, partial, variant = netlist_facts(netlist) if netlist is not None else (set(), set(), False, None)
    top = report.split("## ", 1)[0]
    said = re.search(r"Netlist:\s*([^\n]*)", top)
    if partial and not (said and re.match(r"\W*PARTIAL\b", said.group(1))):
        bad.append("the netlist is PARTIAL; the report's 'Netlist:' entry must start with PARTIAL and say what is missing")
    if netlist is not None and not partial and said and re.match(r"\W*PARTIAL\b", said.group(1)):
        bad.append("the netlist is complete; the report's 'Netlist:' entry says PARTIAL")
    if netlist is not None and variant is not None and f"Assembly variant: {variant}".lower() not in re.sub(r"['\"`*]", "", top).lower():
        bad.append(f"the netlist follows assembly variant '{variant}'; the report must say 'Assembly variant: {variant}' above the first section")
    if netlist is not None and "FITTED OR NOT IS UNKNOWN" in netlist.split("# PARTS", 1)[0] and not re.search(r"Assembly variant:\s*\W*unknown", top, re.I):
        bad.append("the netlist says fitted or not is unknown (no project file); the report must say 'Assembly variant: unknown' above the first section")
    part_numbers, numbers_of, reported = set(), part_numbers_of(netlist) if netlist is not None else {}, False
    nets = pin_nets(netlist) if netlist is not None else {}
    chips = {d for refs in ti_parts(netlist).values() for d in refs} if netlist is not None else set()
    for name, columns in TABLES.items():
        data = rows(found.get(name, []))
        prose = [ln.strip() for ln in found.get(name, []) if ln.strip() and not ln.strip().startswith("|")]
        loose = [ln for ln in prose if not re.fullmatch(r"\W*none\b\W*", ln, re.I)]
        if loose:
            bad.append(f"section '## {name}' holds text outside its table ('{loose[0][:60]}'): a claim belongs in a row with its source, an open point under 'Could not check'")
        if data is None:
            if name in found and not prose:
                bad.append(f"section '## {name}' has neither a table nor the word 'None'")
            continue
        if not data:
            bad.append(f"section '## {name}' has a table without rows; write 'None.' instead")
        for r in data:
            reported = True
            where = f"{name}, row {r[0] if r else '?'}"
            if len(r) != len(columns):
                bad.append(f"{where}: {len(r)} cells, expected {len(columns)} ({' | '.join(columns)})")
                continue
            cell = dict(zip(columns, r))
            part_numbers |= {w.upper() for w in DOCUMENT.findall(cell["Part"])}
            cites = cited(cell["Source"])
            on = set(DESIGNATOR.findall(cell["Part"])) & known
            numbers = set().union(*(numbers_of.get(d, set()) for d in on)) | {w.upper() for w in DOCUMENT.findall(cell["Part"])}
            if not cites:
                form, why = without_page(cell["Source"], numbers, seen)
                if not form:
                    why = (f"source '{cell['Source']}' does not name a document and a page (such as 'SLASEX6C p. 24'), and is neither 'get_part PART' "
                           "(status, orderables), 'netlist' (a part the TI tools do not know) nor 'engineering' (a reasoned finding without a quotable page)")
                elif re.match(r"\W*engineering\b", cell["Source"], re.I):
                    why = engineering_row(cell)
                if why:
                    bad.append(f"{where}: {why}")
                if form and name == "Findings" and netlist is not None and not asked_part(cell["Source"]):
                    claim = unread_part(cell, on, netlist, chips, seen)
                    if claim:
                        bad.append(f"{where}: {claim}")
            elif seen is not None:
                wrong = [w for w in (wrong_part(doc, on, numbers_of, cell["Part"], seen) for doc, _p in cites) if w]
                bad += [f"{where}: {w}" for w in wrong] if len(wrong) == len(cites) else []
                if cell.get("Severity", "").lower() == "high" and only_recommended(cites, cell["Net / pin"], seen):
                    bad.append(f"{where}: severity 'high', but every design rule of the cited page for these pins is a recommendation (recommended_part); rate it "
                               "medium or low, or cite the page that requires it")
            for doc, pages in cites:
                if doc.upper() in part_numbers and (seen is None or not any(d == doc.upper() for d, _p in seen)):
                    bad.append(f"{where}: source '{doc}' is the part number, not a document id; cite the datasheet's id (such as 'SLASEX6C p. 24')")
                    continue
                for p in pages if seen is not None else []:
                    how = seen.get((doc.upper(), p))
                    if how is None:
                        known_doc = sorted(q for d, q in seen if d == doc.upper())
                        bad.append(f"{where}: '{doc} p. {p}' was not returned by any TI tool in this session"
                                   + (f" (pages of {doc} that were: {', '.join(map(str, known_doc[:30]))})" if known_doc else f" ({doc} appears in no tool answer)")
                                   + "; open the page with read_datasheet and cite what it says, or move the point to 'Could not check'")
                    elif how == "found":
                        bad.append(f"{where}: '{doc} p. {p}' was only a search hit, never opened; read it with read_datasheet before citing it")
            why = misquoted(cell["Rule"], cites, seen, where) if cites and "Rule" in cell else None
            if why:
                bad.append(f"{where}: {why}")
            for key in ("Severity", "Confidence"):
                if key in cell and cell[key].lower() not in LEVELS:
                    bad.append(f"{where}: {key.lower()} '{cell[key]}' is not one of {', '.join(LEVELS)}")
            named = set(DESIGNATOR.findall(cell["Part"]))
            if netlist is not None and not named & known:
                bad.append(f"{where}: part '{cell['Part']}' names no designator of the netlist")
            for d in sorted(named - known - part_numbers) if netlist is not None else []:
                if not any(d in w for w in part_numbers):
                    bad.append(f"{where}: designator {d} is not in the netlist")
            named &= known
            for w in wrong_pins(cell["Net / pin"], named, nets):
                bad.append(f"{where}: {w}; re-read the net in the netlist and fix or drop the row")
            if name == "Findings" and named & gone:
                bad.append(f"{where}: {', '.join(sorted(named & gone))} is NOT FITTED; the row belongs under 'Findings on parts that are not fitted'")
            if name == "Findings on parts that are not fitted" and netlist is not None and not named & gone:
                bad.append(f"{where}: part '{cell['Part']}' is not marked NOT FITTED in the netlist; the row belongs under 'Findings'")
            if name == "Findings":  # a not-fitted part elsewhere in the row: the row must treat it as absent, and say so
                for key in ("Net / pin", "Finding"):
                    for d in sorted(set(DESIGNATOR.findall(cell[key])) & gone):
                        if not re.search(r"not[ -]fitted|not populated|\bDNP\b|absent", cell[key], re.I):
                            bad.append(f"{where}: {d} is NOT FITTED but the '{key}' cell uses it without saying so; review the circuit without it")
    if netlist is not None and seen is not None and seen.docs:
        bad += uncovered(report, netlist, seen)
    if netlist is not None and own_run and "# NETS" in netlist:
        bad += pin_evidence(found, netlist, chips) + wrong_ends(report, netlist) + unanswered(report, netlist)
    fine = " ".join(ln.strip() for ln in found.get("Checked and fine", []) if ln.strip())
    if "Checked and fine" in found and not reported and re.fullmatch(r"\W*(?:none\b\W*)?", fine, re.I):
        bad.append("the report has no finding, no note and nothing under 'Checked and fine': it says nothing about the design. Name what was checked")
    return bad


def main(argv):
    for out in (sys.stdout, sys.stderr):  # a Windows code page has no Ω, and the messages repeat the report's own text
        if hasattr(out, "reconfigure"):
            out.reconfigure(encoding="utf-8", errors="replace")
    opts, args, it = {}, [], iter(argv)
    for a in it:
        if a in ("--netlist", "--transcript", "--pages"):
            opts[a] = next(it, None)
        elif a == "--form-only":
            opts[a] = True
        else:
            args.append(a)
    sources = [k for k in ("--transcript", "--pages", "--form-only") if k in opts]
    if len(args) != 1 or args[0].startswith("-") or None in opts.values() or len(sources) != 1:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        report = read_text(args[0])
        netlist = read_text(opts["--netlist"]) if "--netlist" in opts else None
        seen = None
        if "--transcript" in opts:
            path = newest_session() if opts["--transcript"] == "auto" else opts["--transcript"]
            seen = session_pages(path)
            if not seen:
                raise ValueError(f"{path} holds no answer of a TI chip finder tool: not this review's session; give the right file, or list the pages with --pages")
        elif "--pages" in opts:
            seen = listed_pages(opts["--pages"])
    except (OSError, ValueError) as e:
        print(f"check_report: {e}", file=sys.stderr)
        return 2
    bad = check(report, netlist, seen)
    for b in bad:
        print(f"REJECTED {b}", file=sys.stderr)
    if not bad:
        print("report in form: every row names a document and a page, 'get_part' or 'netlist'" + (
            f", and each page is among the {len(seen)} the TI tools returned in this session" if seen is not None
            else "; CITATIONS NOT CHECKED against the session (--form-only)"))
        if seen is not None and seen.uncompared:
            print(f"QUOTES NOT COMPARED, the page's text is not at hand: {'; '.join(dict.fromkeys(seen.uncompared))}. Say so in the report, or use --transcript")
        passed = {"report": os.path.abspath(args[0]), "netlist": os.path.abspath(opts["--netlist"]) if "--netlist" in opts else None,
                  "sha256": hashlib.sha256(report.encode("utf-8")).hexdigest(), "citations": sources[0].lstrip("-")}
        print("PASSED " + json.dumps(passed, ensure_ascii=False))
        print(f"The review's answer is the text of {passed['report']} as it is now: print it whole and unchanged as the last message, not a summary and not a pointer to the file.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
