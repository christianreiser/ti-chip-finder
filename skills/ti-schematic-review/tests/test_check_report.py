"""check_report.py: a report row without document and page, with a wrong severity or under the wrong heading is rejected."""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import check_report  # noqa: E402

HEAD = "| # | Severity | Part | Net / pin | Finding | Rule | Source | Confidence |\n|---|---|---|---|---|---|---|---|\n"
NETLIST = ("# Extracted from test.\n# PARTS (designator | sheet | ...)\nU1 | a | MCU | | | MSPM0G3507SPTR | TI | \n"
           "R5 (NOT FITTED) | a | RES | | 10k | | | \nR6 | a | RES | | 10k | | | \n\n# NETS (name :: pins)\nN1 :: U1.1, R5.1\n")


def report(findings="", unfitted="None.", notes="None.", top=""):
    return (f"# Schematic review: test\n\nParts reviewed: U1. {top}\n\n## Findings\n{HEAD + findings if findings else 'None.'}\n"
            f"## Findings on parts that are not fitted\n{unfitted}\n\n## Notes\n{notes}\n\n## Checked and fine\nU1: supplies.\n\n"
            "## Could not check\nFirmware.\n")


SAID = "A 0.47-µF tank capacitor\nis required for the VCORE pin."  # the words of every page in these tests


def row(n=1, severity="high", part="U1 MSPM0G3507SPTR", source="SLASEX6C p. 24", rule='"capacitor is required for the VCORE pin" (470 nF)'):
    return f"| {n} | {severity} | {part} | VCORE (pin 32) | no capacitor | {rule} | {source} | high |\n"


class Report(unittest.TestCase):
    def test_good_report_passes(self):
        self.assertEqual(check_report.check(report(row() + row(2, "medium", source="SLAAE76E page 6")), NETLIST), [])

    def test_pin_on_another_net(self):
        bad = row().replace("VCORE (pin 32)", "N2 (pin 1)")
        self.assertTrue(any("pin 1 of U1 is on net 'N1'" in w for w in check_report.check(report(bad), NETLIST)))
        self.assertEqual(check_report.check(report(row().replace("VCORE (pin 32)", "n1 (pin 1)")), NETLIST), [])
        for ok in ("NetC5_1 (pin 1)", "N2 / N1 (pin 1)", "N1 net (pin 1)", "X, N1 (pins 1)"):
            self.assertEqual(check_report.check(report(row().replace("VCORE (pin 32)", ok)), NETLIST), [], ok)

    def test_power_net_with_or_without_plus(self):
        nl = NETLIST.replace("N1 :: U1.1, R5.1", "+3V3 :: U1.1, R5.1")
        self.assertEqual(check_report.check(report(row().replace("VCORE (pin 32)", "3V3 (pin 1)")), nl), [])

    def test_row_without_page_or_document(self):
        for source in ("SLASEX6C", "datasheet p. 24", "the MSPM0 datasheet", "", "p. 24"):
            bad = check_report.check(report(row(source=source)))
            self.assertTrue(any("does not name a document and a page" in b for b in bad), (source, bad))

    def test_documents_named_after_a_part_count(self):
        self.assertEqual(check_report.check(report(row(source="LMH0024 p. 3 (https://www.ti.com/lit/gpn/lmh0024#page=3)"))), [])

    def test_wrong_severity(self):
        self.assertTrue(any("severity 'critical'" in b for b in check_report.check(report(row(severity="critical")))))

    def test_not_fitted_part_among_the_findings(self):
        bad = check_report.check(report(row(part="R5")), NETLIST)
        self.assertTrue(any("R5 is NOT FITTED" in b for b in bad), bad)
        self.assertEqual(check_report.check(report(unfitted=HEAD + row(part="R5")), NETLIST), [])

    def test_fitted_part_under_the_not_fitted_heading(self):
        bad = check_report.check(report(unfitted=HEAD + row(part="R6")), NETLIST)
        self.assertTrue(any("not marked NOT FITTED" in b for b in bad), bad)

    def test_missing_section_and_short_row(self):
        text = report(row()).replace("## Could not check\nFirmware.\n", "")
        self.assertIn("section '## Could not check' is missing", check_report.check(text))
        self.assertTrue(any("cells, expected 8" in b for b in check_report.check(report("| 1 | high | U1 | SLASEX6C p. 2 |\n"))))

    def test_notes_need_a_source_too(self):
        notes = "| # | Part | Net / pin | Note | Source |\n|---|---|---|---|---|\n| 1 | U1 | NRST | optional capacitor absent | SLASEX6C |\n"
        self.assertTrue(any(b.startswith("Notes, row 1") for b in check_report.check(report(notes=notes))))

    def test_partial_netlist_must_be_named(self):
        partial = "# PARTIAL NETLIST: 1 problem(s).\n" + NETLIST
        self.assertTrue(any("PARTIAL" in b for b in check_report.check(report(row()), partial)))
        self.assertEqual(check_report.check(report(row(), top="Netlist: PARTIAL (one sheet unread)."), partial), [])

    def test_complete_netlist_called_partial_and_partial_called_complete(self):
        partial = "# PARTIAL NETLIST: 1 problem(s).\n" + NETLIST
        bad = check_report.check(report(row(), top="Netlist: complete. (not PARTIAL)"), partial)
        self.assertTrue(any("must start with PARTIAL" in b for b in bad), bad)
        self.assertTrue(any("says PARTIAL" in b for b in check_report.check(report(row(), top="Netlist: PARTIAL."), NETLIST)))

    def test_confidence_outside_the_scale(self):
        bad = check_report.check(report(row().replace("| high |\n", "| certain |\n")))
        self.assertTrue(any("confidence 'certain'" in b for b in bad), bad)

    def test_unknown_designator(self):
        bad = check_report.check(report(row(part="U99 MSPM0G3507SPTR")), NETLIST)
        self.assertTrue(any("names no designator of the netlist" in b for b in bad), bad)
        bad = check_report.check(report(row(part="U1, U99")), NETLIST)
        self.assertTrue(any("designator U99 is not in the netlist" in b for b in bad), bad)

    def test_not_fitted_part_used_in_another_cell(self):
        used = row().replace("VCORE (pin 32)", "N1 (R5.1)")
        self.assertTrue(any("R5 is NOT FITTED but the 'Net / pin' cell" in b for b in check_report.check(report(used), NETLIST)))
        said = row().replace("no capacitor", "pull-up R5 is not fitted, so the pin floats")
        self.assertEqual(check_report.check(report(said), NETLIST), [])

    def test_part_number_as_document(self):
        bad = check_report.check(report(row(source="MSPM0G3507SPTR p. 5")), NETLIST)
        self.assertTrue(any("is the part number, not a document id" in b for b in bad), bad)

    def test_table_without_rows(self):
        self.assertTrue(any("table without rows" in b for b in check_report.check(report().replace("## Findings\nNone.", "## Findings\n" + HEAD))))

    def test_variant_of_the_netlist_must_be_named(self):
        net = NETLIST.replace("# Extracted from test.", "# Extracted from test. NOT FITTED: per assembly variant '3-Shunts' of the project file.")
        self.assertTrue(any("Assembly variant: 3-Shunts" in b for b in check_report.check(report(row(), top="Assembly variant: Single Shunt."), net)))
        self.assertEqual(check_report.check(report(row(), top="Assembly variant: 3-Shunts."), net), [])
        unknown = NETLIST.replace("# Extracted from test.", "# Extracted from test. FITTED OR NOT IS UNKNOWN: no project file.")
        self.assertTrue(any("Assembly variant: unknown" in b for b in check_report.check(report(row()), unknown)))

    def test_claims_outside_the_tables(self):
        text = report(row()).replace("\n## Findings on parts", "\nAlso, R6 is far too small for this load.\n## Findings on parts")
        self.assertTrue(any("holds text outside its table" in b for b in check_report.check(text, NETLIST)))

    def test_report_that_says_nothing(self):
        empty = report().replace("U1: supplies.", "None.")
        self.assertTrue(any("says nothing about the design" in b for b in check_report.check(empty, NETLIST)))
        self.assertEqual(check_report.check(report(), NETLIST), [])  # nothing found, and what was checked is named

    def test_exit_codes(self):
        self.assertEqual(check_report.main([]), 2)
        self.assertEqual(check_report.main(["/nonexistent/report.md", "--form-only"]), 2)
        self.assertEqual(check_report.main(["report.md"]), 2)  # neither a session file nor --form-only: the citations would go unchecked


def session(*calls):
    """A Claude Code session file as the CLI writes it: one line per message, tool calls and their results as content blocks."""
    lines = []
    for n, (tool, given, answer, *error) in enumerate(calls):
        lines.append(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": f"toolu_{n}", "name": tool, "input": given}]}}, separators=(",", ":")))
        content = answer if isinstance(answer, list) else json.dumps(answer, separators=(",", ":")) if not isinstance(answer, str) else answer
        lines.append(json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"tool_use_id": f"toolu_{n}", "type": "tool_result", "content": content, "is_error": bool(error)}]}}, separators=(",", ":")))
    return "\n".join(lines) + "\n"


READ = ("mcp__ti__read_datasheet", {"doc": "SLASEX6C", "first_page": 24, "count": 2},
        {"doc": "SLASEX6C", "title": "MSPM0G350x", "total_pages": 90, "pages": [{"page": 24, "text": SAID}, {"page": 25, "text": SAID}]})
RULES = ("mcp__ti__get_design_rules", {"part_number": "MSPM0G3507"},
         {"part_number": "MSPM0G3507", "rules": [{"kind": "required_part", "doc": "SLASEX6C", "page": 81, "quote": SAID, "also_in": [{"doc": "SLAAE76E", "page": 6, "quote": SAID}]}]})
PINS = ("mcp__ti__get_pins", {"part_number": "MSPM0G3507", "package": "48"},
        {"packages": [{"doc": "SLASEX6C", "url": "https://www.ti.com/lit/SLASEX6C"}], "pins": [{"pin_no": "1", "page": 11}]})
SEARCH = ("mcp__ti__search_datasheets", {"query": "VCORE"}, {"results": [{"doc": "SLASEX6C", "page": 40, "snippet": "..."}]})


class Citations(unittest.TestCase):
    """A cited page must be one a TI tool returned in the session: the session file is the evidence, not the report."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def seen(self, *calls):
        path = os.path.join(self.tmp.name, "s.jsonl")
        with open(path, "w") as f:
            f.write(session(*calls))
        return check_report.session_pages(path)

    def rejected(self, source, *calls):
        return check_report.check(report(row(source=source)), NETLIST, self.seen(*calls))

    def test_pages_of_each_tool(self):
        seen = self.seen(READ, RULES, PINS, SEARCH)
        self.assertEqual({k for k, v in seen.items() if v == "opened"},
                         {("SLASEX6C", 24), ("SLASEX6C", 25), ("SLASEX6C", 81), ("SLAAE76E", 6), ("SLASEX6C", 11)})
        self.assertEqual({k for k, v in seen.items() if v == "found"}, {("SLASEX6C", 40)})

    def test_cited_page_that_was_read_passes(self):
        self.assertEqual(self.rejected("SLASEX6C p. 24", READ), [])
        self.assertEqual(self.rejected("SLASEX6C p. 24 (https://www.ti.com/lit/SLASEX6C#page=24)", READ), [])
        self.assertEqual(self.rejected("SLASEX6C pp. 24-25", READ), [])
        self.assertEqual(self.rejected("SLASEX6C p. 81; SLAAE76E p. 6", READ, RULES), [])

    def test_invented_document(self):
        bad = self.rejected("XYZ99999 p. 3", READ, RULES)
        self.assertTrue(any("XYZ99999 appears in no tool answer" in b for b in bad), bad)

    def test_page_that_no_tool_returned(self):
        bad = self.rejected("SLASEX6C p. 9999", READ)
        self.assertTrue(any("'SLASEX6C p. 9999' was not returned" in b and "24, 25" in b for b in bad), bad)
        bad = self.rejected("SLASEX6C pp. 25-26", READ)
        self.assertTrue(any("p. 26" in b for b in bad) and not any("p. 25'" in b for b in bad), bad)

    def test_page_of_one_document_does_not_count_for_another(self):
        bad = self.rejected("SLAAE76E p. 81", RULES)
        self.assertTrue(any("'SLAAE76E p. 81' was not returned" in b for b in bad), bad)

    def test_search_hit_that_was_never_opened(self):
        bad = self.rejected("SLASEX6C p. 40", SEARCH)
        self.assertTrue(any("only a search hit" in b for b in bad), bad)
        self.assertEqual(self.rejected("SLASEX6C p. 40", SEARCH, ("mcp__ti__read_datasheet", {"doc": "SLASEX6C", "first_page": 40},
                                                                   {"doc": "SLASEX6C", "pages": [{"page": 40, "text": SAID}]})), [])

    def test_failed_call_and_other_tools_do_not_count(self):
        failed = ("mcp__ti__read_datasheet", {"doc": "SLASEX6C", "first_page": 24}, "SLASEX6C has 90 pages; first_page 240 is out of range.", True)
        shell = ("Bash", {"command": "echo"}, '{"doc": "SLASEX6C", "page": 24}')
        self.assertEqual(self.seen(failed, shell), {})

    def test_answer_as_text_blocks_and_viewed_page(self):
        blocks = ("mcp__ti-chip-finder__read_datasheet", {"doc": "slasex6c", "first_page": 24},
                  [{"type": "text", "text": json.dumps({"doc": "SLASEX6C", "pages": [{"page": 24, "text": "..."}]})}])
        view = ("mcp__ti__view_datasheet_page", {"doc": "SLASEX6C", "page": 70}, [{"type": "image", "source": {"type": "base64", "data": "AAAA"}}])
        self.assertEqual(set(self.seen(blocks, view)), {("SLASEX6C", 24), ("SLASEX6C", 70)})

    def test_pages_of_the_whole_package_answer(self):
        whole = ("mcp__ti__get_pins", {"part_number": "MSPM0G3507", "package": "48 LQFP"},
                 {"part_number": "MSPM0G3507", "packages": [{"package": "48 LQFP (PT)", "doc": "SLASEX6C"}], "count": 2, "pins": [],
                  "pinout": {"columns": ["pin_no", "pin_name", "functions", "page"], "rows": [["1", "PA0", "2:UART0_TX", 11], ["12", "PA1", "2:UART0_RX", 12]]}})
        self.assertEqual(set(self.seen(whole)), {("SLASEX6C", 11), ("SLASEX6C", 12)})
        for rule, fine in (('"12 PA1 2:UART0_RX"', True), ('"PA1 2:UART0_TX"', False)):
            bad = check_report.check(report(row(source="SLASEX6C p. 12", rule=rule)), NETLIST, self.seen(whole))
            self.assertEqual(not bad, fine, bad)

    PART = ("mcp__ti__get_part", {"part_number": "MSPM0G3507"}, {"part_number": "MSPM0G3507", "vendor": "TI", "status": "NRND", "indexed_docs": []})
    OTHER = ("mcp__ti__get_part", {"part_number": "ST1234"}, {"part_number": "ST1234", "vendor": "STMicroelectronics", "status": "Active"})

    def test_status_from_get_part(self):
        self.assertEqual(self.rejected("get_part MSPM0G3507 (ti.com)", self.PART), [])
        self.assertTrue(any("was not called with success" in b for b in self.rejected("get_part MSPM0G3507", READ)))
        self.assertTrue(any("must name the part" in b for b in self.rejected("get_part", self.PART)))
        other = ("mcp__ti__get_part", {}, {"part_number": "DRV8316", "vendor": "TI"})
        self.assertTrue(any("is not the part number of the row's part" in b for b in self.rejected("get_part DRV8316", self.PART, other)))

    def test_netlist_as_source_only_for_parts_the_tools_do_not_know(self):
        net = NETLIST.replace("R6 | a", "U2 | a | ST1234 | | | ST1234T6 | ST | \nR6 | a")
        line = report(row(part="U2 ST1234T6", source="netlist"))
        self.assertEqual(check_report.check(line, net, self.seen(READ, self.OTHER)), [])
        bad = self.rejected("netlist", self.PART)
        self.assertTrue(any("a part the TI tools know" in b for b in bad), bad)

    def test_document_of_another_part(self):
        net = NETLIST.replace("R6 | a", "U2 | a | DRV | | | DRV8316RRGFR | TI | \nR6 | a")
        seen = self.seen(READ, RULES)
        bad = check_report.check(report(row(part="U2 DRV8316RRGFR")), net, seen)
        self.assertTrue(any("is a document of MSPM0G3507, not of U2" in b for b in bad), bad)
        for part in ("U1 MSPM0G3507SPTR", "R6", "U1, R6", "U1, U2"):
            self.assertEqual([b for b in check_report.check(report(row(part=part)), net, seen) if not b.startswith("TI part ")], [], part)

    def test_covered_parts_of_a_page_that_was_read(self):
        read = (READ[0], READ[1], dict(READ[2], covers="MSPM0G3505 MSPM0G3507"))
        self.assertEqual(self.rejected("SLASEX6C p. 24", read), [])
        bad = self.rejected("SLASEX6C p. 24", (READ[0], READ[1], dict(READ[2], covers="DRV8316")))
        self.assertTrue(any("is a document of DRV8316, not of U1" in b for b in bad), bad)

    def test_recommendation_rated_high(self):
        def rules(*kinds):
            return ("mcp__ti__get_design_rules", {}, {"part_number": "MSPM0G3507", "rules": [{"kind": k, "pins": ["VCORE"], "doc": "SLASEX6C", "page": 24, "quote": SAID} for k in kinds]})
        self.assertTrue(any("is a recommendation" in b for b in self.rejected("SLASEX6C p. 24", rules("recommended_part"))))
        self.assertEqual(self.rejected("SLASEX6C p. 24", rules("recommended_part", "required_part")), [])
        self.assertEqual(check_report.check(report(row(severity="medium")), NETLIST, self.seen(rules("recommended_part"))), [])

    def quoted(self, rule, *calls, source="SLASEX6C p. 24"):
        return check_report.check(report(row(rule=rule, source=source)), NETLIST, self.seen(*calls))

    def test_rule_without_a_quote(self):
        for rule in ("470 nF required", '"required" 470 nF', '""'):
            self.assertTrue(any("quotes nothing" in b for b in self.quoted(rule, READ)), rule)
            self.assertTrue(any("quotes nothing" in b for b in check_report.check(report(row(rule=rule)), NETLIST)), rule)

    def test_quote_is_compared_word_for_word(self):
        for rule in ('"a 0.47 μF tank capacitor is required"', '“A 0.47-µF tank capacitor”', '"A 0.47-µF tank capacitor ... for the VCORE pin"'):
            self.assertEqual(self.quoted(rule, READ), [], rule)
        for rule in ('"A 47-µF tank capacitor is required"', '"A 0.47-µF tank capacitor is recommended"', '"capacitor is required ... for the VDD pin"',
                     '"capacitor is required for the VCORE pin" and "must be placed close"'):
            self.assertTrue(any("does not stand on SLASEX6C p. 24" in b for b in self.quoted(rule, READ)), rule)

    def test_quote_from_another_page_than_the_cited_one(self):
        read = (READ[0], READ[1], {"doc": "SLASEX6C", "pages": [{"page": 24, "text": "VCORE 470 nF"}, {"page": 81, "text": SAID}]})
        rule = '"capacitor is required for the VCORE pin"'
        self.assertTrue(any("does not stand on" in b for b in self.quoted(rule, read)))
        for source in ("SLASEX6C p. 81", "SLASEX6C p. 24 and p. 81 (https://www.ti.com/lit/SLASEX6C#page=24)"):
            self.assertEqual(self.quoted(rule, read, source=source), [], source)

    def test_quote_of_a_rule_must_be_the_datasheets_words(self):
        rules = ("mcp__ti__get_design_rules", {}, {"part_number": "MSPM0G3507", "rules": [
            {"kind": "required_part", "rule": "Put a capacitor at VCORE", "pins": ["VCORE"], "doc": "SLASEX6C", "page": 24, "quote": SAID}]})
        self.assertEqual(self.quoted('"is required for the VCORE pin"', rules), [])
        self.assertTrue(any("does not stand on" in b for b in self.quoted('"Put a capacitor at VCORE"', rules)))

    def test_page_seen_only_as_a_picture_must_be_read_as_text(self):
        view = ("mcp__ti__view_datasheet_page", {"doc": "SLASEX6C", "page": 24}, [{"type": "image", "source": {"type": "base64", "data": "AAAA"}}])
        self.assertTrue(any("never read as text" in b for b in self.quoted('"words of the picture"', view)))
        self.assertTrue(any("does not stand on" in b for b in self.quoted('"words of the picture"', view, READ)))
        self.assertEqual(self.quoted('"is required for the VCORE pin"', view, READ), [])

    def on_page(self, text, quote):
        read = (READ[0], READ[1], {"doc": "SLASEX6C", "pages": [{"page": 24, "text": text}]})
        return not self.quoted(f'"{quote}"', read)

    def test_altered_values_do_not_pass(self):
        for text, quote in (("VCC absolute maximum -0.3 to 4.1 V", "VCC absolute maximum 0.3 to 4.1 V"), ("range -0.3 to 4.1 V", "0.3 to 4.1 V"),
                            ("Input low VIL ≤ 0.3 × VDD", "Input low VIL ≥ 0.3 × VDD"), ("tolerance ±5 % total", "tolerance 5 % total"),
                            ("a 110 nF capacitor is required", "10 nF capacitor is required"), ("the 3.3 V supply rail", "3 V supply rail"),
                            ("pull-up of 4 7 kΩ", "pull-up of 47 kΩ"), ("capacitors are required", "apacitors are required"),
                            ("a 1.0 µF capacitor", "a 10 µF capacitor"), ("PA13 is an input", "PA1 is an input"),
                            ("capacitor is required for the VCORE pin", "VCORE pin ... capacitor is required"), ("VCORE needs 470 nF", "VCORE ... 470 nF"),
                            ("Set MUX (1) to input", "Set MUX (0) to input"), ("Connect pin (5) to GND", "Connect pin (6) to GND"),
                            ("VSS - 0.3 V to 4.1 V", "VSS 0.3 V to 4.1 V"), ("Vcc–0.3 to 4.1", "Vcc 0.3 to 4.1"),
                            ("VCORE pin " + "word " * 100 + "470 nF", "VCORE pin ... 470 nF")):
            self.assertFalse(self.on_page(text, quote), (text, quote))

    def test_the_same_words_in_other_typography_pass(self):
        for text, quote in (("Supply voltage\n–0.3\n4.1\nV", "Supply voltage -0.3 4.1 V"), ("an open-\ndrain output pin", "an open-drain output pin"),
                            ("rated ceramic ≥ 10-μF local", "rated ceramic >= 10-µF local"), ("VSS (1) (2)\n470\nnF", "VSS 470 nF"), ("VSS (1) (2)\n470\nnF", "VSS (1) (2) 470 nF"),
                            ("CAP, +/- 20% or better", "± 20 % or better"), ("The “VCORE” pin must", "The VCORE pin must")):
            self.assertTrue(self.on_page(text, quote), (text, quote))

    def test_one_pin_of_get_pins(self):
        one = ("mcp__ti__get_pins", {}, {"part_number": "MSPM0G3507", "packages": [{"doc": "SLASEX6C"}],
                                         "pins": [{"pin_no": "5", "pin_name": "PA13", "page": 24, "functions": [
                                             {"function": "PA13", "mux": 1, "type": "IO"}, {"function": "SPI0_POCI", "mux": 3, "description": "SPI0 controller in"},
                                             {"function": "COMP0_IN2-", "mux": None}]}]})
        whole = ("mcp__ti__get_pins", {}, {"part_number": "MSPM0G3507", "packages": [{"doc": "SLASEX6C"}], "pins": [], "pinout": {
            "columns": ["pin_no", "pin_name", "pincm", "io_structure", "page", "functions as mux:function"],
            "rows": [["5", "PA13", 35, "High-Speed", 24, "1:PA13 3:SPI0_POCI -:COMP0_IN2-"], ["6", "PA14", 36, "High-Speed", 24, "3:SPI0_PICO"]]}})
        for answer in (one, whole):
            for rule, fine in (('"PA13 3:SPI0_POCI"', True), ('"PA13 -:COMP0_IN2-"', True), ('"PA13 3:SPI0_PICO"', False), ('"PA13 2:SPI0_POCI"', False)):
                self.assertEqual(not self.quoted(rule, answer), fine, (rule, answer[2].keys()))

    def test_session_is_found_by_its_id_from_any_folder(self):
        home = os.path.join(self.tmp.name, "projects", "-some-folder")
        os.makedirs(home)
        own = os.path.join(home, "abc-1.jsonl")
        for name in ("abc-1.jsonl", "newer.jsonl"):
            with open(os.path.join(home, name), "w") as f:
                f.write("{}\n")
        with unittest.mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name, "CLAUDE_CODE_SESSION_ID": "abc-1"}):
            self.assertEqual(check_report.newest_session(), own)
        script = os.path.join(self.tmp.name, "skills", "ti-schematic-review", "scripts", "check_report.py")
        with unittest.mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "/nonexistent", "CLAUDE_CODE_SESSION_ID": "abc-1"}), unittest.mock.patch.object(check_report, "__file__", script):
            self.assertEqual(check_report.newest_session(), own)  # the shell lost the variable: the skill's own folder tells the place
        with unittest.mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name, "CLAUDE_CODE_SESSION_ID": "gone", "HOME": self.tmp.name, "USERPROFILE": self.tmp.name}):
            self.assertRaises(ValueError, check_report.newest_session)

    def test_every_document_and_page_of_a_source_is_checked(self):
        self.assertEqual(check_report.cited("SLASEX6C p. 30 and p. 31 (https://www.ti.com/lit/SLASEX6C#page=30); SNVSB03E p. 19"),
                         [("SLASEX6C", [30, 31]), ("SNVSB03E", [19])])
        bad = self.rejected("SLASEX6C p. 24 (https://www.ti.com/lit/SLASEX6C#page=24); SNVSB03E p. 19", READ)
        self.assertTrue(any("SNVSB03E appears in no tool answer" in b for b in bad), bad)

    def test_command_line(self):
        rep, net, ses = (os.path.join(self.tmp.name, n) for n in ("r.md", "n.txt", "s.jsonl"))
        for path, text in ((rep, report(row(source="SLASEX6C p. 24"))), (net, NETLIST), (ses, session(READ))):
            with open(path, "w") as f:
                f.write(text)
        self.assertEqual(check_report.main([rep, "--netlist", net, "--transcript", ses]), 0)
        with open(rep, "w") as f:
            f.write(report(row(source="SLASEX6C p. 26")))
        self.assertEqual(check_report.main([rep, "--netlist", net, "--transcript", ses]), 1)
        self.assertEqual(check_report.main([rep, "--netlist", net, "--form-only"]), 0)
        with open(ses, "w") as f:
            f.write(session(("Bash", {"command": "ls"}, "x")))
        self.assertEqual(check_report.main([rep, "--netlist", net, "--transcript", ses]), 2)  # not a review session
        pages = os.path.join(self.tmp.name, "p.txt")
        with open(pages, "w") as f:
            f.write("# pages the tools returned\nSLASEX6C 26\nget_part MSPM0G3507\n")
        self.assertEqual(check_report.main([rep, "--netlist", net, "--pages", pages]), 0)


TI_NETLIST = ("# Extracted from test.\n# PARTS (designator | sheet | library symbol | value | manufacturer part number | manufacturer | description)\n"
              "U1 | a | MCU |  | MSPM0G3507SPTR | Texas Instruments | MCU\nU2 | a | LDO |  | TPS7A2033PDBVR | Texas Instruments | LDO\n"
              "R6 | a | RES | 10k | | Yageo | res\n\n# NETS (name :: pins)\nN1 :: U1.1, U2.5, R6.1\n")
READ_MCU = ("mcp__ti__read_datasheet", {"part_number": "MSPM0G3507", "first_page": 24},
            {"doc": "SLASEX6C", "covers": "MSPM0G3507 MSPM0G3506", "pages": [{"page": 24, "text": SAID}]})
READ_LDO = ("mcp__ti__read_datasheet", {"part_number": "TPS7A2033", "first_page": 3},
            {"doc": "SBVS338C", "covers": "TPS7A20", "pages": [{"page": 3, "text": "EN input voltage 0 6 V"}]})


class Coverage(unittest.TestCase):
    """Every fitted TI chip needs its own datasheet opened and a line in the report; reasoned findings without a page are 'engineering' rows."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def seen(self, *calls):
        path = os.path.join(self.tmp.name, "s.jsonl")
        with open(path, "w") as f:
            f.write(session(*calls))
        return check_report.session_pages(path)

    def test_ti_chip_without_its_datasheet_is_rejected(self):
        bad = check_report.check(report(row()), TI_NETLIST, self.seen(READ_MCU, ("mcp__ti__get_part", {"part_number": "TPS7A2033"}, {"part_number": "TPS7A2033", "vendor": "TI"})))
        self.assertTrue(any("TPS7A2033PDBVR (U2) has no page of its own datasheet" in b for b in bad), bad)

    def test_ti_chip_read_but_never_named_is_rejected(self):
        bad = check_report.check(report(row()), TI_NETLIST, self.seen(READ_MCU, READ_LDO))
        self.assertTrue(any("TPS7A2033PDBVR (U2) is named in no finding" in b for b in bad), bad)
        good = report(row()).replace("U1: supplies.", "U1: supplies.\nU2 TPS7A2033: EN, input and output voltage against SBVS338C p. 3.")
        self.assertEqual(check_report.check(good, TI_NETLIST, self.seen(READ_MCU, READ_LDO)), [])

    def test_chip_never_looked_up_is_rejected(self):
        bad = check_report.check(report(row()).replace("Firmware.", "Firmware. TPS7A2033PDBVR: no time."), TI_NETLIST, self.seen(READ_MCU))
        self.assertTrue(any("TPS7A2033PDBVR (U2) was never looked up" in b for b in bad), bad)

    def test_chip_unknown_to_the_tools_goes_under_could_not_check(self):
        miss = ("mcp__ti__get_part", {"part_number": "TPS7A2033PDBVR"}, "Error: part TPS7A2033PDBVR not found", True)
        bad = check_report.check(report(row()), TI_NETLIST, self.seen(READ_MCU, miss))
        self.assertTrue(any("TPS7A2033PDBVR is unknown to the TI tools" in b for b in bad), bad)
        good = report(row()).replace("Firmware.", "Firmware. TPS7A2033PDBVR: not in the TI tools.")
        self.assertEqual(check_report.check(good, TI_NETLIST, self.seen(READ_MCU, miss)), [])

    def test_engineering_rows(self):
        ok = "| 1 | high | R6 | N1 | divider sets 5.1 V on a 3.3 V rail | Vout = 0.8 V x (1 + 100k/18.7k) = 5.08 V, above the 3.6 V the rail feeds | engineering | medium |\n"
        self.assertEqual(check_report.check(report(ok)), [])
        bad = check_report.check(report(ok.replace("| medium |", "| high |")))
        self.assertTrue(any("confidence is medium or low" in b for b in bad), bad)
        bad = check_report.check(report(ok.replace("Vout = 0.8 V x (1 + 100k/18.7k) = 5.08 V, above the 3.6 V the rail feeds", "too high").replace("5.1 V on a 3.3 V", "wrong")))
        self.assertTrue(any("gives the reasoning" in b for b in bad), bad)


NET8 = ("# Extracted from test.\n# PARTS (designator | sheet | library symbol | comment | value | manufacturer part number | manufacturer | description)\n"
        "U1 | a | MCU | MSPM0G3507SPTR |  | MSPM0G3507SPTR | Texas Instruments | MCU\nU2 | a | LDO | TPS7A2033PDBVR |  | TPS7A2033PDBVR | Texas Instruments | LDO\n"
        "U3 | a | EEPROM | 24LC02 |  | 24LC02 | Microchip | EEPROM\nC1 | a | CAP |  | 470nF |  | Murata | cap\nC2 | a | CAP |  | 1uF |  | Murata | cap\n"
        "R1 | a | RES |  | 10k |  | Yageo | res\nJ1 | a | CON |  |  |  | Any | header\n\n# NETS (name :: pins as designator.pin(pin name))\n"
        "3V3 :: C2.1, U1.40(VDD), U2.5(OUT)\nGND :: C1.2, C2.2, U1.41(VSS), U2.2(GND), U3.4(VSS)\nNetC1_1 :: C1.1, U1.32(VCORE)\nVIN :: J1.1, U2.1(IN)\n"
        "WP :: J1.2, U3.7(WP)\nSDA [local to sheet a] :: R1.1, U1.50(PB2), U3.5(SDA), [alias I2C.D]\n\n# NOT CONNECTED (pins on no net)\nU2.3(EN), U1.7(PA7)\n")
FINE = ("U1 MSPM0G3507: 3V3 (pin 40: U2.5, C2.1), GND (pin 41: C2.2), NetC1_1 (pin 32: C1.1(+), U1).\n"
        "U2 TPS7A2033: VIN (pin 1: J1.1), GND (pin 2: C1.2), 3V3 (pin 5: U1.40(VDD)).")


def fine(text=FINE, findings="", could="Firmware."):
    return report(findings).replace("U1: supplies.", text).replace("Firmware.", could)


def rejected(text, netlist=NET8, **more):
    return check_report.check(text, netlist, **more)


class Netlist(unittest.TestCase):
    """What the netlist alone decides: net names in either spelling, pin evidence for supply pins, suspects answered, no claim on parts that were not read."""

    def test_parts_list_with_the_comment_column(self):
        self.assertEqual(check_report.ti_parts(NET8), {"MSPM0G3507SPTR": ["U1"], "TPS7A2033PDBVR": ["U2"]})
        self.assertEqual(check_report.ti_parts(TI_NETLIST), {"MSPM0G3507SPTR": ["U1"], "TPS7A2033PDBVR": ["U2"]})
        self.assertEqual(check_report.part_numbers_of(NET8)["U3"], {"24LC02"})
        self.assertEqual(check_report.netlist_facts(NET8.replace("R1 | a", "R1 (NOT FITTED) | a"))[0], {"R1"})

    def test_net_name_with_or_without_its_sheet_mark_and_by_alias(self):
        line = "| 1 | high | U1 MSPM0G3507SPTR | {} | no pull-up | I2C needs pull-ups, 10 k here is on one line only | engineering | medium |\n"
        for name in ("SDA (pin 50)", "SDA [local to sheet a] (pin 50)", "I2C.D (pin 50)", "sda net (pin 50)"):
            self.assertEqual(rejected(fine(findings=line.format(name))), [], name)
        bad = rejected(fine(findings=line.format("SCL (pin 50)")))
        self.assertTrue(any("pin 50 of U1 is on net 'SDA'" in b for b in bad), bad)
        self.assertEqual(check_report.pin_nets(NET8)[("U1", "50")], ("SDA", "PB2", "I2C.D"))
        self.assertNotIn(("I2C", "D"), check_report.pin_nets(NET8))

    def test_supply_pins_need_pin_evidence(self):
        self.assertEqual(rejected(fine()), [])
        bad = rejected(fine("U1: supplies fine. U2: fine."))
        self.assertTrue(any(b.startswith("U1: supply pins 32 (VCORE), 40 (VDD), 41 (VSS) have no pin evidence") for b in bad), bad)
        self.assertTrue(any(b.startswith("U2: supply pins 1 (IN), 2 (GND), 5 (OUT)") for b in bad), bad)
        self.assertEqual(rejected(fine("U1: supplies fine. U2: fine."), own_run=False), [])
        self.assertEqual([b for b in rejected(fine(FINE.replace("U3", "U9"))) if "U3" in b], [])

    def test_a_pin_named_in_a_row_or_under_could_not_check_counts(self):
        row8 = "| 1 | high | U1 MSPM0G3507SPTR | NetC1_1 (pin 32) | C1 is small | VCORE needs 470 nF, C1 has 47 nF, a tenth | engineering | medium |\n"
        less = FINE.replace(", NetC1_1 (pin 32: C1.1(+), U1)", "").replace("VIN (pin 1: J1.1), ", "")
        self.assertEqual(rejected(fine(less, findings=row8, could="U2 pin 1 (IN): the source beyond J1 is not on the drawing.")), [])
        self.assertTrue(any("U2: supply pins 1 (IN)" in b for b in rejected(fine(less, findings=row8))))

    def test_evidence_must_be_what_the_netlist_shows(self):
        for wrong, why in ((FINE.replace("3V3 (pin 40: U2.5, C2.1)", "3V3 (pin 40: U2.1, C2.1)"), "U2.1 is not on the net of pin 40 of U1 ('3V3': C2.1, U2.5)"),
                           (FINE.replace("VIN (pin 1: J1.1)", "VIN (pin 1: C2)"), "C2 is not on the net of pin 1 of U2"),
                           (FINE.replace("VIN (pin 1: J1.1)", "3V3 (pin 1: J1.1)"), "pin 1 of U2 is on net 'VIN' in the netlist, not '3V3'"),
                           (FINE.replace("VIN (pin 1: J1.1)", "VIN (pin 1)"), "does not say what else is on the net"),
                           (FINE + " EN (pin 3: R1.1).", "pin 3 of U2 is on no net"),
                           (FINE + " X (pin 77: R1.1).", "names a pin that U2 does not have")):
            bad = rejected(fine(wrong))
            self.assertTrue(any(why in b for b in bad), (why, bad))
        self.assertEqual(rejected(fine(FINE.replace("GND (pin 41: C2.2)", "GND (pins 41: C2.2, U2.2)"))), [])
        self.assertEqual(rejected(fine(FINE.replace("GND (pin 41: C2.2)", "GND (pin 41 VSS; fed from U2.2(GND), also PA10 and C2)"))), [])
        self.assertEqual(rejected(fine(FINE.replace("GND (pin 41: C2.2)", "VSS (pin 41 on GND: C2.2)"))), [])
        self.assertTrue(any("pin 41 of U1 is on net 'GND' in the netlist, not '3V3'" in b for b in rejected(fine(FINE.replace("GND (pin 41: C2.2)", "VSS (pin 41 on 3V3: C2.2)")))))

    def test_a_pin_named_by_its_own_name_is_no_claim_about_its_net(self):
        self.assertEqual(rejected(fine(FINE.replace(", U1).", ", U1), VDD (pin 40) read.") + " EN (pin 3) is open.")), [])
        self.assertTrue(any("U1: supply pins 40 (VDD)" in b for b in rejected(fine(FINE.replace("3V3 (pin 40: U2.5, C2.1)", "VDD (pin 40)")))))

    def test_a_part_said_to_go_to_a_net_it_is_not_on(self):
        net = NET8.replace("SDA [local to sheet a] :: R1.1,", "SDA [local to sheet a] ::").replace("GND :: C1.2,", "GND :: R1.2, C1.2,").replace("WP :: J1.2,", "WP :: R1.1, J1.2,")
        for said in ("WP has R1 10 k pull-up to 3V3.", "U3 WP pulled up (R1 to 3V3).", "R1 goes to the net 3V3.", "R1 pull-up to 3V3, C9 not fitted."):
            bad = rejected(fine(FINE + " " + said), net)
            self.assertTrue(any("R1 has no pin on net '3V3' in the netlist (its pins are on 'GND', 'WP')" in b for b in bad), (said, bad))
        for said in ("R1 goes from WP to GND.", "R1 goes to GND instead of to 3V3.", "R1 should go to 3V3.", "R1 feeds U3, which is tied to 3V3.", "C1 to 3V3 is absent; R1 is not tied to 3V3.", "R9 to 3V3.",
                     "Fix: connect R1 pin 2 to 3V3.", "Move R1 pin 2 from GND to 3V3.", "R1 (10 k) to WP and the shunts to 3V3."):
            self.assertEqual(rejected(fine(FINE + " " + said), net), [], said)
        self.assertEqual(rejected(fine(FINE + " R1 to 3V3."), net, own_run=False), [])

    def test_suspects_of_the_netlist_must_be_answered(self):
        swapped = NET8.replace("U3.5(SDA)", "U3.5(SCL)").replace("WP :: J1.2, U3.7(WP)", "SCL :: J1.2, U3.6(SDA)")
        self.assertEqual([s[:2] for s in check_report.nl.suspects(swapped)], [("U3", "6")])
        bad = rejected(fine(), swapped)
        self.assertTrue(any(b.startswith("not answered: SUSPECT swap: U3 pin 6 (SDA)") for b in bad), bad)
        self.assertEqual(rejected(fine(could="U3 pins 5 and 6: SDA and SCL look swapped, its datasheet was not read."), swapped), [])
        self.assertEqual(rejected(fine(could="U3.6 and U3.5 look swapped, its datasheet was not read."), swapped), [])
        self.assertNotEqual(rejected(fine(could="U3 looks fine.\nPin 6 of U1 is open."), swapped), [])
        self.assertEqual(rejected(fine(), swapped, own_run=False), [])

    def test_no_claim_on_how_a_part_behaves_that_was_not_read(self):
        line = "| 1 | medium | {} | {} | {} | The input has no pull, so its level is undefined with 0 parts on it | {} | medium |\n"
        bad = rejected(fine(findings=line.format("U3 24LC02", "WP (pin 7)", "WP floats, the pull-up is not fitted", "netlist")))
        self.assertTrue(any("on a net that reaches no TI part" in b for b in bad), bad)
        bad = rejected(fine(findings=line.format("J1", "WP", "The input is floating", "engineering")))
        self.assertTrue(any("on a net that reaches no TI part" in b for b in bad), bad)
        self.assertEqual(rejected(fine(findings=line.format("U3 24LC02", "SDA (pin 5)", "SDA has one pull-up only", "netlist"))), [])
        self.assertEqual(rejected(fine(findings=line.format("U3 24LC02", "WP (pin 7)", "The symbol has 7 pins, the part 8", "netlist"))), [])

    def test_a_passed_report_is_named_with_its_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep, net = os.path.join(tmp, "r.md"), os.path.join(tmp, "n.txt")
            for path, text in ((rep, fine()), (net, NET8)):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(check_report.main([rep, "--netlist", net, "--form-only"]), 0)
            passed = json.loads(next(ln for ln in out.getvalue().splitlines() if ln.startswith("PASSED "))[7:])
            self.assertEqual(passed, {"report": os.path.abspath(rep), "netlist": os.path.abspath(net), "sha256": hashlib.sha256(fine().encode()).hexdigest(), "citations": "form-only"})
            self.assertIn("print it whole and unchanged as the last message", out.getvalue())
            with open(rep, "w", encoding="utf-8") as f:
                f.write(fine("U1: fine."))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(check_report.main([rep, "--netlist", net, "--form-only"]), 1)
            self.assertNotIn("PASSED", out.getvalue() + err.getvalue())


if __name__ == "__main__":
    unittest.main()
