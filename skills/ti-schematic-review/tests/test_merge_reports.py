"""merge_reports.py: rows of several runs are one finding on the same place and the same kind of problem, whatever severity and source; the vote keeps what enough runs have."""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import check_report  # noqa: E402
import merge_reports  # noqa: E402

HEAD = "| # | Severity | Part | Net / pin | Finding | Rule | Source | Confidence |\n|---|---|---|---|---|---|---|---|\n"
NOTES = "| # | Part | Net / pin | Note | Source |\n|---|---|---|---|---|\n"
NETLIST = ("# Extracted from test.\n# PARTS (designator | sheet | ...)\nU1 | a | MCU | | | MSPM0G3507SPTR | TI | \nU2 | a | LDO | | | TPS70933DBVR | TI | \n"
           "C1 | a | CAP | | 47n | | | \nR1 | a | RES | | 10k | | | \n\n# NETS (name :: pins as designator.pin(pin name))\n"
           "NetC1_2 :: C1.2, U1.32(VCORE)\nnRST :: R1.1, U1.38(NRST)\nSDA :: U1.50(PB2)\nSCL :: U1.51(PB3)\n+3V3 :: U1.40(VDD), U2.5(OUT)\n"
           "\n# NOT CONNECTED (pins on no net)\nU1.7(PA7), U2.4(NC)\n")
QUOTE = '"capacitor is required for the VCORE pin"'


def row(pin="NetC1_2 (pin 32 VCORE)", finding="C1 is 47 nF.", source="SLASEX6C p. 24", severity="high", part="U1 MSPM0G3507SPTR", rule=QUOTE, n=1):
    return f"| {n} | {severity} | {part} | {pin} | {finding} | {rule} | {source} | high |\n"


def report(*found, notes="None."):
    return ("# Schematic review: test\n\nParts reviewed: U1. Netlist: complete.\n\n## Findings\n" + (HEAD + "".join(found) if found else "None.\n")
            + f"## Findings on parts that are not fitted\nNone.\n\n## Notes\n{notes}\n\n## Checked and fine\nU1: supplies.\n\n## Could not check\nFirmware.\n")


def merged(*reports, least=2):
    return merge_reports.merge(list(reports), NETLIST, least)


def kept(*reports, least=2):
    return [[r.run for r in g] for _k, g in merged(*reports, least=least)[1]]


class SameFinding(unittest.TestCase):
    def test_same_pin_named_by_net_by_pin_and_by_pin_name(self):
        for other in ("NetC1_2", "VCORE (pin 32)", "pin 32", "VCORE", "vcore, net NetC1_2", "U1 pin 32"):
            self.assertEqual(kept(report(row()), report(row(pin=other))), [[1, 2]], other)

    def test_power_net_with_or_without_plus(self):
        self.assertEqual(kept(report(row(pin="+3V3 (pin 40)")), report(row(pin="3V3"))), [[1, 2]])

    def test_a_supply_rail_is_no_place_of_its_own(self):
        self.assertEqual(kept(report(row(pin="+3V3")), report(row(pin="+3V3", part="U2 TPS70933DBVR"))), [])

    def test_a_signal_net_is_the_same_place_from_either_part(self):
        chip, pull = row(pin="nRST (pin 38)", finding="No pull-up on NRST."), row(pin="nRST", part="R1", finding="R1 goes to GND, so the pull-up is missing.", source="engineering")
        self.assertEqual(kept(report(chip), report(pull)), [[1, 2]])
        self.assertEqual(kept(report(chip), report(pull.replace("| nRST |", "| nRST [local to sheet a] |"))), [[1, 2]])

    def test_other_pin_of_the_same_part(self):
        self.assertEqual(kept(report(row()), report(row(pin="nRST (pin 38)"))), [])

    def test_different_issues_on_the_same_pin(self):
        pull, cap = row(pin="nRST (pin 38)", finding="R1 is 10 k to GND, no pull-up."), row(pin="nRST (pin 38)", finding="The capacitor is 1 nF, not 10 nF.")
        self.assertEqual(kept(report(pull), report(cap)), [])
        self.assertEqual(kept(report(pull), report(row(pin="nRST (pin 38)", finding="No pull-up on NRST."))), [[1, 2]])

    def test_finding_and_note_on_the_same_pin_are_different(self):
        note = NOTES + "| 1 | U1 MSPM0G3507SPTR | NetC1_2 (pin 32) | C1 is 47 nF. | SLASEX6C p. 24 |\n"
        self.assertEqual(kept(report(row()), report(notes=note)), [])
        self.assertEqual(kept(report(notes=note), report(notes=note)), [[1, 2]])

    def test_the_same_value_in_other_units(self):
        self.assertEqual(merge_reports.values("C1 = 0.047 µF, R1 (10 k), 1000 pF, 4.7 kΩ, 100 ohm, R62 (0 Ω), 6.0 V, pin 2 VDD"),
                         merge_reports.values("47nF 10 kohm 1 nF 4700 Ω 0.1 kΩ 6 V"))
        self.assertEqual(kept(report(row(finding="C1 is 0.047 uF.")), report(row())), [[1, 2]])
        self.assertEqual(merge_reports.values("-0.3 V, \u22120.3 V, 4.5-5.5 V, 3.0\u20133.6 V"), {"-0.3 V", "5.5 V", "3.6 V"})
        self.assertEqual(kept(report(row(finding="The pin goes to -0.3 V.")), report(row(finding="The margin is 0.3 V."))), [])

    def test_severity_and_document_do_not_decide(self):
        for other in (dict(source="SLAAE76E p. 6"), dict(severity="medium"), dict(source="SLAAE76E p. 6", severity="low"), dict(source="engineering", severity="medium"),
                      dict(source="SLAAE76E p. 6", severity="medium", finding="The capacitor is too small."), dict(source="SLAAE76E p. 6", severity="low", pin="pins 32, 38")):
            self.assertEqual(kept(report(row()), report(row(**other))), [[1, 2]], other)
        three = kept(report(row()), report(row(source="SLAAE76E p. 6", severity="medium", finding="VCORE has 0.047 uF, below 470 nF.")), report(row(source="engineering", severity="low", pin="VCORE")))
        self.assertEqual(three, [[1, 2, 3]])

    def test_another_kind_of_problem_or_another_part_blamed(self):
        open_pin = row(finding="The VCORE pin is left open, no capacitor.")
        self.assertEqual(kept(report(open_pin), report(row(finding="The capacitor is rated 4 V, below the 6.3 V needed."))), [])
        self.assertEqual(kept(report(row()), report(row(finding="R1 is 10 k."))), [])
        self.assertEqual(kept(report(row(finding="VCORE is wrong.")), report(row(finding="Something on pin 32.", source="SLAAE76E p. 6", pin="pins 32, 38"))), [[1, 2]])
        self.assertEqual(kept(report(row(finding="VCORE is wrong.", pin="pins 32, 40")), report(row(finding="Something else.", source="SLAAE76E p. 6", pin="pins 32, 38"))), [])

    def test_sources_without_a_page(self):
        status = lambda source: row(pin="-", finding="The part is NRND.", source=source, severity="medium")
        self.assertEqual(kept(report(status("get_part MSPM0G3507SPTR")), report(status("get_part MSPM0G3507SPTR."))), [[1, 2]])
        self.assertEqual(kept(report(status("get_part MSPM0G3507SPTR")), report(status("engineering"))), [[1, 2]])
        self.assertEqual(kept(report(status("get_part MSPM0G3507SPTR")), report(row())), [])
        self.assertEqual(kept(report(row(pin="-", finding="Looks odd.")), report(row(pin="-", finding="Check this.", source="engineering"))), [])

    def test_a_wrong_part_number_shows_on_the_part_and_on_its_pins(self):
        whole = row(pin="whole symbol", finding="The orderable is the A variant, its pinout differs.", source="get_part MSPM0G3507SPTR")
        at_pin = row(pin="+3V3 (pin 40)", finding="The A variant has no regulator output on this pin.", severity="medium")
        self.assertEqual(kept(report(whole), report(at_pin)), [[1, 2]])
        self.assertEqual(kept(report(whole), report(row(pin="+3V3 (pin 40)", finding="The rail is 3.6 V, above 3.3 V."))), [])

    def test_two_rows_of_one_run_are_never_one_finding(self):
        both = row(pin="SDA (pin 50), SCL (pin 51)", finding="SDA and SCL are swapped.")
        sda, scl = row(pin="SDA (pin 50)", finding="SDA is on the SCL pin."), row(pin="SCL (pin 51)", finding="No pull-up, 3.3 V rail.", source="SLASEX6C p. 9", n=2)
        self.assertEqual(sorted(kept(report(sda, scl), report(both))), [[1, 2]])
        text, groups, dropped = merged(report(sda, scl), report(both))
        self.assertEqual([r.cells[0] for r in dropped], ["2"])

    def test_of_two_candidates_on_the_same_pins_the_same_problem_wins_whatever_the_severity(self):
        tied = lambda sev, n: row(pin="pins 32, 40", finding="Pin 40 is tied to the VCORE net and held high.", severity=sev, n=n)
        variant = lambda sev, n: row(pin="pins 32, 40", finding="The part number is the A variant, its pinout differs on these pins.", severity=sev, n=n)
        groups = merged(report(tied("high", 1), variant("high", 2)), report(variant("low", 1), tied("medium", 2)))[1]
        self.assertEqual(sorted([(r.run, r.cells[0]) for r in g] for _k, g in groups), [[(1, "1"), (2, "2")], [(1, "2"), (2, "1")]])

    def test_the_closer_row_wins(self):
        one, two = row(pin="pins 32, 38", source="SLASEX6C p. 9"), row(n=2)
        self.assertEqual([[(r.run, r.cells[0]) for r in g] for _k, g in merged(report(one, two), report(row()))[1]], [[(1, "2"), (2, "1")]])


class Vote(unittest.TestCase):
    def setUp(self):
        self.a = row()
        self.b = row(pin="nRST (pin 38)", finding="R1 is 10 k to GND, no pull-up.", severity="medium", n=2)
        self.c = row(pin="SDA (pin 50), SCL (pin 51)", finding="SDA and SCL are swapped.", n=3)
        self.runs = (report(self.a, self.b), report(self.b.replace("| 2 |", "| 1 |"), row(n=2)), report(self.a, self.c))

    def test_three_runs(self):
        self.assertEqual(kept(*self.runs), [[1, 2, 3], [1, 2]])
        self.assertEqual(kept(*self.runs, least=3), [[1, 2, 3]])
        self.assertEqual(len(kept(*self.runs, least=1)), 3)
        text, _kept, dropped = merged(*self.runs)
        self.assertIn("Runs that voted: 3; a row stays when at least 2 of the 3 runs have it. Findings per run: 2, 2, 2; kept 2 seen in at least 2 runs, dropped 1.", text)
        self.assertIn("Runs that voted: 2; a row stays when at least 2 of the 2 runs have it: both must agree", merged(*self.runs[:2])[0])
        self.assertEqual([(r.run, r.cell["Net / pin"]) for r in dropped], [(3, "SDA (pin 50), SCL (pin 51)")])
        self.assertIn("## Seen in fewer than 2 runs", text)
        self.assertIn("| 3 | Findings | high | U1 MSPM0G3507SPTR | SDA (pin 50), SCL (pin 51) | SDA and SCL are swapped. | SLASEX6C p. 24 |", text)

    def test_merged_report_passes_check_report(self):
        for least in (1, 2, 3):
            text = merged(*self.runs, least=least)[0]
            self.assertEqual(check_report.check(text, NETLIST, own_run=False), [], least)
            found = check_report.rows(check_report.sections(text)["Findings"])
            self.assertEqual([r[0] for r in found], [str(n) for n in range(1, len(found) + 1)])
            self.assertEqual([r[1] for r in found], sorted((r[1] for r in found), key=check_report.LEVELS.index))

    def test_nothing_kept_is_still_a_report(self):
        text, groups, dropped = merged(report(self.a), report(self.c))
        self.assertEqual((groups, len(dropped)), ([], 2))
        self.assertEqual(check_report.check(text, NETLIST, own_run=False), [])
        self.assertEqual(check_report.check(merged(report(), report())[0], NETLIST, own_run=False), [])

    def test_row_of_the_most_complete_citation_and_the_other_sources(self):
        bare = row(rule="470 nF needed", source="SLASEX6C p. 30")
        full = row(source="SLASEX6C p. 24 (https://www.ti.com/lit/SLASEX6C#page=24); SLAAE76E p. 6")
        text, groups, _dropped = merged(report(bare), report(full), report(row()))
        self.assertEqual(groups[0][0].run, 2)
        self.assertIn(full.split(" | ", 1)[1], text)
        self.assertIn("| Findings 1 | 1, 2, 3 | run 2, row 1 | run 1: SLASEX6C p. 30; run 3: SLASEX6C p. 24 |", text)

    def test_reports_out_of_form(self):
        for bad, why in ((["x", "y"], "no section"), ([report("| 1 | high | U1 |\n"), report()], "cells, expected 8")):
            with self.assertRaises(ValueError) as e:
                merge_reports.merge(bad, NETLIST)
            self.assertIn(why, str(e.exception))
        self.assertRaises(ValueError, merge_reports.merge, [report()], NETLIST)
        self.assertRaises(ValueError, merge_reports.merge, [report(), report()], NETLIST, 3)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for n, text in enumerate(self.runs + (NETLIST,)):
                paths.append(os.path.join(tmp, f"{n}.txt"))
                with open(paths[-1], "w", encoding="utf-8") as f:
                    f.write(text)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(merge_reports.main(paths[:3] + ["--netlist", paths[3], "--out", os.path.join(tmp, "m.md")]), 0)
                self.assertEqual(check_report.main([os.path.join(tmp, "m.md"), "--netlist", paths[3], "--form-only"]), 1)  # pin evidence is each run's own, a merge has none
                self.assertEqual(merge_reports.main(paths[:3] + ["--netlist", paths[3], "--min", "3"]), 0)
                self.assertEqual(merge_reports.main(paths[:1] + ["--netlist", paths[3]]), 2)
                self.assertEqual(merge_reports.main(paths[:3]), 2)
                self.assertEqual(merge_reports.main(paths[:2] + ["--netlist", os.path.join(tmp, "none")]), 2)
                wrong = paths[3] + ".other"
                with open(wrong, "w", encoding="utf-8") as f:
                    f.write(NETLIST.replace("SDA :: U1.50(PB2)", "OTHER :: U1.50(PB2)"))
                self.assertEqual(merge_reports.main(paths[:3] + ["--netlist", wrong, "--min", "1"]), 1)
            passed = [json.loads(ln[7:]) for ln in out.getvalue().splitlines() if ln.startswith("PASSED ")]
            self.assertEqual([p["report"] for p in passed], [os.path.abspath(os.path.join(tmp, "m.md"))])  # only a merge that was written and is in form
            with open(passed[0]["report"], encoding="utf-8") as f:
                self.assertEqual(hashlib.sha256(f.read().encode("utf-8")).hexdigest(), passed[0]["sha256"])
            self.assertIn("kept 1 seen in at least 3 runs", out.getvalue())
            self.assertIn("merged 3 runs that voted: 2 rows kept (seen in at least 2 of 3), 1 dropped", err.getvalue())
            self.assertIn("REJECTED Findings, row 2: pin 50 of U1 is on net 'OTHER'", err.getvalue())


if __name__ == "__main__":
    unittest.main()
