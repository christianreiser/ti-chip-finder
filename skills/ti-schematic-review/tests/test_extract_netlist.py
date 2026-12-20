"""extract_netlist.py on synthetic inputs: NOT FITTED by UniqueId, and a loud stop on every input it cannot read whole."""
import os
import re
import subprocess
import sys
import tempfile
import unittest

import synth

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "extract_netlist.py")
OTHER = ("CCCCCCCC", "DDDDDDDD")


def run(folder, *args):
    r = subprocess.run([sys.executable, SCRIPT, folder, *args], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


class Forged(unittest.TestCase):
    def test_absurd_point_count_stops_at_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "a.SchDoc"), "wb") as f:
                f.write(synth.schdoc([synth.wire(0, 0, 10, 0).replace("LOCATIONCOUNT=2", "LOCATIONCOUNT=999999999")]))
            r = subprocess.run([sys.executable, SCRIPT, tmp], capture_output=True, text=True, timeout=20)
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn("999999999", r.stderr)

    def test_line_break_in_a_value_prints_no_heading(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "a.SchDoc"), "wb") as f:
                f.write(synth.sheet().replace(b"10k", b"\n# "))
            r = subprocess.run([sys.executable, SCRIPT, tmp, "--pins", "R1", "--allow-partial"], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse([ln for ln in r.stdout.splitlines() if ln.startswith("# ") and ln.split()[1] not in ("PARTIAL", "Extracted", "PARTS", "NETS", "NOT", "PINS", "LABELS", "COULD")], r.stdout)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, content):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb" if isinstance(content, bytes) else "w") as f:
            f.write(content)
        return path

    def stopped(self, *args, needle=""):
        code, out, err = run(self.dir, *args)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn(needle, err)
        return err

    def parts(self, out):
        rows = out.split("# PARTS")[1].split("# NETS")[0].splitlines()[1:]
        return {r.split(" | ")[0] for r in rows if r.strip()}


class Good(Case):
    def test_nets_and_parts(self):
        self.put("a.SchDoc", synth.sheet())
        code, out, err = run(self.dir)
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(out.startswith("# PARTIAL"))
        self.assertIn("MID :: R1.2, R2.1", out)
        self.assertIn("GND :: R2.2", out)
        self.assertIn("VIN :: R1.1", out)
        self.assertEqual(self.parts(out), {"R1", "R2"})

    def test_pins_table(self):
        self.put("a.SchDoc", synth.sheet())
        code, out, _ = run(self.dir, "--pins", "R1")
        self.assertEqual(code, 0)
        self.assertIn("# PINS OF R1", out)
        self.stopped("--pins", "U9", needle="no part named U9")

    def test_label_on_no_pin_is_listed(self):
        loose = [synth.wire(300, 300, 340, 300), synth.label("LOOSE", 320, 300)]
        self.put("a.SchDoc", synth.schdoc(synth.two_pin(1, "R1", "AAAAAAAA", 100) + loose))
        code, out, _ = run(self.dir)
        self.assertEqual(code, 0)
        self.assertIn("LOOSE (sheet a)", out.split("# LABELS ON NO PIN")[1])

    def test_kicad(self):
        self.put("t.kicad_sch", synth.KICAD)
        code, out, err = run(self.dir)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("MID :: R1.1, R2.1", out)
        self.assertIn("R1.2, R2.2", out.split("# NOT CONNECTED")[1])


class NotFitted(Case):
    def variant(self, *variations):
        self.put("a.SchDoc", synth.sheet())
        self.put("p.PrjPcb", synth.project(["a.SchDoc"], list(variations)))
        code, out, err = run(self.dir)
        self.assertEqual((code, err), (0, ""))
        return out

    def test_entry_written_before_annotation_is_found_by_unique_id(self):
        out = self.variant(r"Designator=R?|UniqueId=\AAAAAAAA|Kind=1|AlternatePart=")
        self.assertEqual(self.parts(out), {"R1 (NOT FITTED)", "R2"})

    def test_entry_with_a_wrong_designator_follows_the_unique_id(self):
        out = self.variant(r"Designator=R2|UniqueId=\AAAAAAAA|Kind=1|AlternatePart=")
        self.assertEqual(self.parts(out), {"R1 (NOT FITTED)", "R2"})

    def test_entry_whose_unique_id_is_gone_marks_nothing_and_is_named(self):
        out = self.variant(r"Designator=R2|UniqueId=\ZZZZZZZZ|Kind=1|AlternatePart=")
        self.assertEqual(self.parts(out), {"R1", "R2"})
        self.assertIn("(R2) point at parts that are no longer on the schematic", out.split("# COULD NOT READ")[1])

    def test_unique_id_below_a_sheet_symbol(self):
        out = self.variant(r"Designator=R2|UniqueId=\SHEETSYM\BBBBBBBB|Kind=1|AlternatePart=")
        self.assertEqual(self.parts(out), {"R1", "R2 (NOT FITTED)"})

    def test_fitted_and_alternate_entries_do_not_mark(self):
        out = self.variant(r"Designator=R1|UniqueId=\AAAAAAAA|Kind=0|AlternatePart=", r"Designator=R2|UniqueId=\BBBBBBBB|Kind=2|AlternatePart=X")
        self.assertEqual(self.parts(out), {"R1", "R2"})
        self.assertIn("fits another part in place of: R2", out)

    def test_entry_without_unique_id_falls_back_to_the_designator(self):
        out = self.variant("Designator=R2|Kind=1")
        self.assertEqual(self.parts(out), {"R1", "R2 (NOT FITTED)"})

    def test_header_names_the_variant_or_says_there_is_none(self):
        self.assertIn("NOT FITTED: per assembly variant 'V1'", self.variant("Designator=R2|Kind=1").splitlines()[0])
        self.put("p.PrjPcb", synth.project(["a.SchDoc"]))
        self.assertIn("no assembly variant", run(self.dir)[1].splitlines()[0])


class Loud(Case):
    def test_zero_length_sheet(self):
        self.put("a.SchDoc", b"")
        self.stopped(needle="a.SchDoc")

    def test_not_a_schematic(self):
        self.put("a.SchDoc", "just text, renamed\n" * 400)
        self.stopped(needle="not an OLE compound file")

    def test_truncated_sheet(self):
        whole = synth.sheet()
        for keep in (len(whole) // 10, len(whole) // 2, len(whole) * 9 // 10, len(whole) - 512, len(whole) - 450):  # each cut loses stream bytes
            self.put("a.SchDoc", whole[:keep])
            self.stopped(needle="a.SchDoc")

    def test_zeroed_middle(self):
        whole = bytearray(synth.sheet())
        whole[1536 + 600:1536 + 1000] = bytes(400)
        self.put("a.SchDoc", bytes(whole))
        self.stopped(needle="damaged")

    def test_inverted_bytes(self):
        whole = bytearray(synth.sheet())
        for i in range(1536 + 200, 1536 + 264):
            whole[i] ^= 0xFF
        self.put("a.SchDoc", bytes(whole))
        self.stopped(needle="damaged")

    def test_text_where_a_coordinate_belongs(self):
        bad = "|RECORD=27|LOCATIONCOUNT=2|X1=1x0|Y1=100|X2=190|Y2=100"
        self.put("a.SchDoc", synth.schdoc(synth.two_pin(1, "R1", "AAAAAAAA", 100) + [bad]))
        self.stopped(needle="damaged number")

    def test_one_good_one_broken_sheet(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("b.SchDoc", synth.sheet("R3", "R4", OTHER)[:3000])
        err = self.stopped(needle="b.SchDoc")
        self.assertIn("--allow-partial", err)
        code, out, _ = run(self.dir, "--allow-partial")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("# PARTIAL NETLIST"))
        self.assertIn("- PROBLEM: b.SchDoc: could not be read", out)
        self.assertIn("MID :: R1.2, R2.1", out)

    def test_no_readable_sheet_stops_even_when_partial_is_allowed(self):
        self.put("a.SchDoc", b"")
        self.stopped("--allow-partial", needle="no sheet could be read")

    def test_only(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("b.SchDoc", synth.sheet("R3", "R4", OTHER))
        self.stopped("--only", "NOSUCH", needle="matches none of the 2 sheet(s)")
        self.stopped("--only", needle="needs a value")
        code, out, _ = run(self.dir, "--only", "a")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("# PARTIAL NETLIST: only the sheets matching --only a were read"))
        self.assertIn("--only: 1 of 2 sheets read", out)
        self.assertEqual(self.parts(out), {"R1", "R2"})

    def test_only_with_a_project_does_not_call_the_other_sheets_missing(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("b.SchDoc", synth.sheet("R3", "R4", OTHER))
        self.put("p.PrjPcb", synth.project(["a.SchDoc", "b.SchDoc"]))
        code, out, _ = run(self.dir, "--only", "a")
        self.assertEqual(code, 0)
        self.assertNotIn("not found in the folder", out)

    def test_copy_of_a_sheet(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("copy of a.SchDoc", synth.sheet())
        self.stopped(needle="the same file as")

    def test_two_files_of_one_name(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("old/a.SchDoc", synth.sheet(mid="OTHER"))
        self.stopped(needle="two files of this name")

    def test_designator_on_two_sheets(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("b.SchDoc", synth.sheet("R1", "R4", OTHER, mid="OTHER"))
        self.stopped(needle="designator R1 is used by two parts")

    def test_designator_twice_on_one_sheet_is_kept_apart(self):
        self.put("a.SchDoc", synth.sheet("R1", "R1"))
        code, out, _ = run(self.dir)
        self.assertEqual(code, 0)
        self.assertEqual(self.parts(out), {"R1", "R1(dup)"})
        self.assertIn("designator R1 is used twice on this sheet", out)

    def test_project_names_a_missing_sheet(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("p.PrjPcb", synth.project(["a.SchDoc", "top.SchDoc"]))
        self.stopped(needle="top.SchDoc: named in the project file but not found")

    def test_no_folder_no_files_bad_option(self):
        code, out, err = run(os.path.join(self.dir, "nope"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no such folder", err)
        self.stopped(needle="no .SchDoc or .kicad_sch file")
        self.put("a.SchDoc", synth.sheet())
        self.stopped("--frobnicate", needle="unknown option")

    def test_kicad_cut_short(self):
        self.put("t.kicad_sch", synth.KICAD[:len(synth.KICAD) // 2])
        self.stopped(needle="never close")
        self.put("t.kicad_sch", "")
        self.stopped(needle="not a KiCad schematic")

    def test_kicad_missing_child_sheet_and_library_symbol(self):
        child = ('  (sheet (at 10 10) (size 20 20) (uuid "sh1") (property "Sheetname" "sub" (at 0 0 0))'
                 ' (property "Sheetfile" "sub.kicad_sch" (at 0 0 0)))\n)\n')
        self.put("t.kicad_sch", synth.KICAD.rstrip()[:-1] + child)
        self.stopped(needle="sub.kicad_sch")
        self.put("t.kicad_sch", synth.KICAD.replace('(lib_id "Device:R") (at 120', '(lib_id "Device:GONE") (at 120'))
        self.stopped(needle="has no library copy")

    def test_kicad_reference_used_twice(self):
        self.put("t.kicad_sch", synth.KICAD.replace('"R2"', '"R1"'))
        self.stopped(needle="reference R1 is used by two symbols")


if __name__ == "__main__":
    unittest.main()


def nets_of(out):
    """{net name without the sheet remark: set of designator.pin} of the NETS section."""
    got = {}
    for line in out.split("# NETS")[1].split("# NOT CONNECTED")[0].splitlines()[1:]:
        if " :: " in line:
            name, pins = line.split(" :: ")
            name = re.sub(r" \[local to sheet (\w+)\]", lambda m: "" if m.group(1) == "top" else " [local]", name)
            got[name] = {re.sub(r"\(.*?\)", "", x) for x in pins.split(", ") if not x.startswith("[alias")}
    return got


class RealShaped(Case):
    """A two-sheet design with what real sheets have: pins on four sides, units on two sheets, ports, sheet entries, junctions, crossings."""

    def board(self, **project):
        for name, data in synth.board().items():
            self.put(name, data)
        self.put("p.PrjPcb", synth.project(["top.SchDoc", "power.SchDoc"], **project))

    def test_every_net_of_the_drawing(self):
        self.board()
        code, out, err = run(self.dir)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(nets_of(out), synth.BOARD_NETS)
        self.assertEqual(len(self.parts(out)), 40)
        self.assertIn("hierarchical", out.splitlines()[0])

    def test_marked_open_pin_hidden_pin_and_other_display_mode(self):
        self.board()
        _code, out, _err = run(self.dir)
        open_pins = out.split("# NOT CONNECTED")[1].split("#")[0]
        self.assertIn("U1.4(PA2)*", open_pins)
        self.assertNotIn("U1.12", out)
        self.assertIn("1 hidden pin(s)", out)
        self.assertIn("U1.1(~NRST)", out)

    def test_a_crossing_without_junction_stays_apart_and_one_with_junction_joins(self):
        self.board()
        nets = nets_of(run(self.dir)[1])
        self.assertNotIn("U1.3", nets["KEY"])
        self.assertIn("R3.2", nets["SCL"])

    def test_without_the_project_file_ports_are_global_and_fitted_is_called_unknown(self):
        for name, data in synth.board().items():
            self.put(name, data)
        code, out, err = run(self.dir)
        self.assertEqual(code, 0, err)
        self.assertIn("FITTED OR NOT IS UNKNOWN", out.splitlines()[0])
        self.assertIn("which parts are fitted is unknown", out)
        self.assertEqual(nets_of(out)["KEY"], {"U1.2", "U2.3", "J1.4"})  # no project file: net labels are assumed global

    def test_own_text_says_not_fitted(self):
        sheet = synth.Sheet()
        sheet.two("R1", "AAAAAAAA", 100, 100, "DNP", "RES")
        sheet.two("R2", "BBBBBBBB", 200, 100, "10k", "RES")
        sheet.two("C1", "CCCCCCCC", 300, 100, "100n NP0")
        self.put("a.SchDoc", sheet.bytes())
        _code, out, _err = run(self.dir)
        self.assertEqual({p for p in self.parts(out) if "NOT FITTED" in p}, {"R1 (NOT FITTED)"})
        self.assertIn("their own value or comment says so", out)

    def test_variant_entry_below_the_sheet_symbol_and_alternate_unit(self):
        self.board(variations=[r"Designator=R10|UniqueId=\SHEETSYM\R10UID00|Kind=1|AlternatePart=", r"Designator=C2|UniqueId=\C2UID000|Kind=1|AlternatePart="])
        _code, out, _err = run(self.dir)
        self.assertEqual({p for p in self.parts(out) if "NOT FITTED" in p}, {"R10 (NOT FITTED)", "C2 (NOT FITTED)"})

    def test_kicad_hierarchy_units_rotation_mirror(self):
        self.put("top.kicad_sch", synth.KICAD_TOP)
        self.put("sub.kicad_sch", synth.KICAD_SUB)
        code, out, err = run(self.dir)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(nets_of(out), synth.KICAD_NETS)
        self.assertIn("R2 (NOT FITTED)", self.parts(out))
        self.assertIn("U1.7(OUT)*", out)
        self.assertIn("MID (sheet Sub)", out)


class Variants(Case):
    R1 = r"Designator=R1|UniqueId=\AAAAAAAA|Kind=1|AlternatePart="
    R2 = r"Designator=R2|UniqueId=\BBBBBBBB|Kind=1|AlternatePart="

    def marked(self, *args, **project):
        self.put("a.SchDoc", synth.sheet())
        self.put("p.PrjPcb", synth.project(["a.SchDoc"], **project))
        code, out, err = run(self.dir, *args)
        self.assertEqual(code, 0, err)
        return {p.split(" ")[0] for p in self.parts(out) if "NOT FITTED" in p}, out

    def test_the_current_variant_is_followed_not_the_first(self):
        marked, out = self.marked(variants={"Single": [self.R1], "Triple": [self.R2]}, current="Triple")
        self.assertEqual(marked, {"R2"})
        self.assertIn("per assembly variant 'Triple'", out.splitlines()[0])
        self.assertIn("other variants: 'Single'", out.splitlines()[0])

    def test_variant_chosen_on_the_command_line(self):
        marked, out = self.marked("--variant", "single", variants={"Single": [self.R1], "Triple": [self.R2]}, current="Triple")
        self.assertEqual(marked, {"R1"})
        self.assertIn("chosen with --variant", out.splitlines()[0])

    def test_unknown_variant_name_stops_and_lists_the_names(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("p.PrjPcb", synth.project(["a.SchDoc"], variants={"Single": [self.R1], "Triple": [self.R2]}))
        err = self.stopped("--variant", "Quad", needle="no such assembly variant")
        self.assertIn("'Single', 'Triple'", err)

    def test_no_current_variant_fits_every_part_and_names_what_each_variant_leaves_out(self):
        for current in ("", "[No Variations]"):
            marked, out = self.marked(variants={"Single": [self.R1], "Triple": [self.R2]}, current=current)
            self.assertEqual(marked, set())
            self.assertIn("every part is fitted", out.splitlines()[0])
            self.assertIn("'Single' leaves out R1; 'Triple' leaves out R2", out)

    def test_no_variant_chosen_on_the_command_line(self):
        marked, out = self.marked("--variant", "[No Variations]", variants={"Single": [self.R1]}, current="Single")
        self.assertEqual(marked, set())
        self.assertIn("chosen with --variant: every part is fitted", out.splitlines()[0])

    def test_current_variant_that_does_not_exist(self):
        self.put("a.SchDoc", synth.sheet())
        self.put("p.PrjPcb", synth.project(["a.SchDoc"], variants={"Single": [self.R1]}, current="Gone"))
        self.stopped(needle="current variant 'Gone' is not among its variants")

    def test_two_variants_of_one_name(self):
        self.put("a.SchDoc", synth.sheet())
        text = synth.project(["a.SchDoc"], variants={"V1": [self.R1], "V2": [self.R2]}, current="V1").replace("Description=V2", "Description=V1")
        self.put("p.PrjPcb", text)
        self.stopped(needle="2 assembly variants are named 'V1' and differ")

    def test_damaged_variant_section_and_entry_kind(self):
        self.put("a.SchDoc", synth.sheet())
        good = synth.project(["a.SchDoc"], [self.R1])
        for old, new, needle in (("[ProjectVariant1]", "[ProjectVarian1]", "section [ProjectVarian1] holds assembly variations"),
                                 ("|Kind=1", "", "has no kind"), ("|Kind=1", "|Kind=1x", "has the unknown kind '1x'")):
            self.assertIn(old, good)
            self.put("p.PrjPcb", good.replace(old, new))
            self.stopped(needle=needle)

    def test_two_parts_with_one_unique_id(self):
        self.put("a.SchDoc", synth.sheet(uids=("AAAAAAAA", "AAAAAAAA")))
        self.put("p.PrjPcb", synth.project(["a.SchDoc"], [r"Designator=R2|UniqueId=\AAAAAAAA|Kind=1|AlternatePart="]))
        code, out, err = run(self.dir)
        self.assertEqual(code, 0, err)
        self.assertEqual({p for p in self.parts(out) if "NOT FITTED" in p}, {"R2 (NOT FITTED)"})  # the entry's designator decides between them
        self.assertIn("share one UniqueId", out)
        self.assertIn("R1 = R2", out)

    def test_one_unique_id_and_a_designator_that_fits_neither(self):
        self.put("a.SchDoc", synth.sheet(uids=("AAAAAAAA", "AAAAAAAA")))
        self.put("p.PrjPcb", synth.project(["a.SchDoc"], [r"Designator=R7|UniqueId=\AAAAAAAA|Kind=1|AlternatePart="]))
        _code, out, _err = run(self.dir)
        self.assertEqual({p for p in self.parts(out) if "NOT FITTED" in p}, set())
        self.assertIn("whether they are fitted is unknown", out)


class ProjectFile(Case):
    """The project file decides net scope and NOT FITTED: one that cannot be read whole must never pass as a project without variants."""
    ENTRY = r"Designator=R1|UniqueId=\AAAAAAAA|Kind=1|AlternatePart="

    def setUp(self):
        super().setUp()
        self.put("a.SchDoc", synth.sheet())
        self.good = synth.project(["a.SchDoc"], [self.ENTRY, r"Designator=R2|UniqueId=\BBBBBBBB|Kind=1|AlternatePart="])

    def test_reference_reads(self):
        self.put("p.PrjPcb", self.good)
        code, out, _ = run(self.dir)
        self.assertEqual((code, out.count("(NOT FITTED)")), (0, 2))

    def test_without_the_utf8_mark(self):
        self.put("p.PrjPcb", self.good.lstrip("\ufeff"))
        code, out, _ = run(self.dir)
        self.assertEqual((code, out.count("(NOT FITTED)")), (0, 2))

    def test_empty(self):
        self.put("p.PrjPcb", "")
        self.stopped(needle="the project file is empty")

    def test_random_bytes(self):
        self.put("p.PrjPcb", bytes(range(256)) * 200)
        self.stopped(needle="not an Altium project file")

    def test_another_ini_file(self):
        self.put("p.PrjPcb", "[Settings]\r\nA=1\r\n")
        self.stopped(needle="not an Altium project file")

    def test_cut_inside_the_variant(self):
        self.put("p.PrjPcb", self.good[:self.good.index("Variation2=")])
        err = self.stopped(needle="announces 2 variations and holds 1")
        self.assertIn("cut short", err)

    def test_cut_inside_the_variant_prints_partial_on_request(self):
        self.put("p.PrjPcb", self.good[:self.good.index("Variation2=")])
        code, out, _ = run(self.dir, "--allow-partial")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("# PARTIAL NETLIST"))
        self.assertIn("NOT FITTED marks are incomplete", out)

    def test_cut_after_a_whole_line_of_the_variant(self):
        text = self.good.replace("VariationCount=2", "VariationCount=1")
        self.put("p.PrjPcb", text[:text.index("Variation2=")])
        self.stopped(needle="ends in its section [ProjectVariant1]")

    def test_cut_in_the_document_list(self):
        self.put("p.PrjPcb", self.good[:self.good.index("[ProjectVariant1]")])
        self.stopped(needle="ends in its section [Document1]")

    def test_cut_in_the_middle_of_a_line(self):
        self.put("p.PrjPcb", self.good[:-9])
        self.stopped(needle="in the middle of a line")

    def test_utf16_is_read_and_said(self):
        for enc in ("utf-16", "utf-16-le"):
            with open(os.path.join(self.dir, "p.PrjPcb"), "wb") as f:
                f.write(self.good.lstrip("\ufeff").encode(enc))
            code, out, err = run(self.dir)
            self.assertEqual((code, out.count("(NOT FITTED)")), (0, 2), err)
            self.assertIn("saved as UTF-16", out)

    def test_unreadable(self):
        path = self.put("p.PrjPcb", self.good)
        os.chmod(path, 0)
        if os.access(path, os.R_OK):
            self.skipTest("running as a user who reads every file")  # skip-ok: root ignores chmod 0, nothing to refuse
        self.stopped(needle="could not be read")

    def test_missing_sheet_keeps_its_spelling_and_says_what_to_do(self):
        self.put("p.PrjPcb", synth.project(["a.SchDoc", "Block_Diagram.SchDoc"]))
        err = self.stopped(needle="Block_Diagram.SchDoc: named in the project file")
        self.assertIn("If it holds only a drawing", err)
        self.assertIn("--allow-partial", err)

    def test_missing_sheet_that_the_compiled_list_leaves_out_is_a_remark(self):
        self.put("p.PrjPcb", synth.project(["a.SchDoc", "Block_Diagram.SchDoc"]))
        self.put("p.PrjPcbStructure", "Record=TopLevelDocument|FileName=a.SchDoc|SheetNumber=1\r\n")
        code, out, err = run(self.dir)
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(out.startswith("# PARTIAL"))
        self.assertIn("absent from the compiled sheet list", out)

    def test_missing_sheet_that_the_compiled_list_names_stops(self):
        self.put("p.PrjPcb", synth.project(["a.SchDoc", "b.SchDoc"]))
        self.put("p.PrjPcbStructure", "Record=TopLevelDocument|FileName=a.SchDoc|SheetNumber=1\r\nRecord=SheetSymbol|SourceDocument=a.SchDoc|FileName=b.SchDoc\r\n")
        self.stopped(needle="b.SchDoc: named in the project file")


class Damage(Case):
    """Records that lost a field, and KiCad files with a damaged keyword or number: a message and exit code 2, never a wrong net or a traceback."""

    def two(self):
        return synth.two_pin(1, "R1", "AAAAAAAA", 100) + synth.two_pin(6, "R2", "BBBBBBBB", 200)

    def test_reference(self):
        self.put("a.SchDoc", synth.schdoc(self.two() + [synth.wire(130, 100, 190, 100)]))
        code, out, _ = run(self.dir)
        self.assertEqual(code, 0)
        self.assertIn("NetR1_2 :: R1.2, R2.1", out)

    def test_wire_that_lost_one_coordinate(self):
        for lost in ("|X2=190", "|Y1=100", "|X1=130"):
            self.put("a.SchDoc", synth.schdoc(self.two() + [synth.wire(130, 100, 190, 100).replace(lost, "")]))
            err = self.stopped(needle="a wire from")
            self.assertIn(lost[1:3], err)

    def test_wire_on_the_sheet_edge_is_a_drawing_not_damage(self):
        self.put("a.SchDoc", synth.schdoc(self.two() + [synth.wire(130, 100, 190, 100), "|RECORD=27|LOCATIONCOUNT=2|X1=1600|X2=1610"]))
        self.assertEqual(run(self.dir)[0], 0)

    def test_wire_with_one_point(self):
        self.put("a.SchDoc", synth.schdoc(self.two() + ["|RECORD=27|LOCATIONCOUNT=1|X1=130|Y1=100"]))
        self.stopped(needle="a wire has 1 point(s)")

    def test_pin_that_lost_its_location(self):
        recs = self.two()
        recs[7] = re.sub(r"\|LOCATION\.X=\d+\|LOCATION\.Y=\d+", "", recs[7])
        self.put("a.SchDoc", synth.schdoc(recs + [synth.wire(130, 100, 190, 100), synth.power("GND", 230, 100)]))
        self.stopped(needle="pin 2 of R2 has no LOCATION.X and LOCATION.Y")

    def test_label_and_power_port_without_position(self):
        for rec, needle in (("|RECORD=25|TEXT=MID", "a net label MID has no position"), ("|RECORD=17|TEXT=GND", "a power port GND has no position")):
            self.put("a.SchDoc", synth.schdoc(self.two() + [synth.wire(130, 100, 190, 100), rec]))
            self.stopped(needle=needle)

    def test_kicad_damaged_keyword(self):
        self.put("t.kicad_sch", synth.KICAD.replace("(wire (pts", "(w!re (pts"))
        self.stopped(needle="of a kind this reader does not know ('w!re')")

    def test_kicad_symbol_without_position(self):
        self.put("t.kicad_sch", synth.KICAD.replace('(lib_id "Device:R") (at 120 100 0)', '(lib_id "Device:R")'))
        err = self.stopped(needle="has no position (at x y)")
        self.assertNotIn("Traceback", err)

    def test_kicad_letter_in_a_coordinate(self):
        for old, new in (("(xy 120 96.19)", "(xy 12O 96.19)"), ("(at 100 100 0) (unit", "(at 1OO 100 0) (unit"), ("(at 110 96.19 0)", "(at 110 9G.19 0)")):
            self.put("t.kicad_sch", synth.KICAD.replace(old, new))
            err = self.stopped(needle="damaged number")
            self.assertNotIn("Traceback", err)

    def test_kicad_wire_with_one_point(self):
        self.put("t.kicad_sch", synth.KICAD.replace("(xy 100 96.19) (xy 120 96.19)", "(xy 100 96.19)"))
        self.stopped(needle="a wire has 1 point(s)")

    def test_kicad_damaged_sheet_takes_its_parts_along(self):
        self.put("t.kicad_sch", synth.KICAD.replace("(xy 120 96.19)", "(xy 12O 96.19)"))
        code, out, err = run(self.dir, "--allow-partial")
        self.assertEqual((code, out), (2, ""), err)  # the only sheet is damaged: nothing to print
        self.assertIn("no sheet could be read", err)

    def test_kicad_5_legacy_and_eagle_are_named(self):
        self.put("old.sch", "EESchema Schematic File Version 4\n$EndSCHEMATC\n")
        self.stopped(needle="KiCad 5 legacy format")
        os.remove(os.path.join(self.dir, "old.sch"))
        self.put("e.sch", '<?xml version="1.0"?>\n<!DOCTYPE eagle SYSTEM "eagle.dtd">\n<eagle version="9.6.2"></eagle>\n')
        self.stopped(needle="Eagle schematic")

    def test_record_that_lost_a_field(self):
        good = self.two() + [synth.wire(130, 100, 190, 100), synth.label("MID", 150, 100), synth.power("GND", 230, 100)]
        port = "|RECORD=18|STYLE=3|LOCATION.X=90|LOCATION.Y=100|WIDTH=40|NAME=TX"
        for i, lost, needle in ((2, "|OWNERINDEX=0", "has no OWNERINDEX"), (2, "|PINCONGLOMERATE=0", "has no PINCONGLOMERATE"), (1, "|PINLENGTH=10", "has no PINLENGTH"),
                                (2, "|DESIGNATOR=2", "has no DESIGNATOR"), (12, "|TEXT=GND", "has no TEXT"), (3, "|OWNERINDEX=0", "has no OWNERINDEX")):
            recs = list(good)
            self.assertIn(lost, recs[i])
            recs[i] = recs[i].replace(lost, "")
            self.put("a.SchDoc", synth.schdoc(recs))
            self.stopped(needle=needle)
        self.put("a.SchDoc", synth.schdoc(good + [port.replace("|WIDTH=40", "")]))
        self.stopped(needle="a port TX (record 14) has no WIDTH")

    def test_part_record_replaced(self):
        recs = self.two()
        recs[5] = "|RECORD=28|TEXT=x"
        self.put("a.SchDoc", synth.schdoc(recs))
        self.stopped(needle="belongs to no part of the sheet")

    def test_wire_with_more_points_than_it_announces(self):
        self.put("a.SchDoc", synth.schdoc(self.two() + [synth.wire(130, 100, 160, 100) + "|X3=190|Y3=100"]))
        self.stopped(needle="announces 2 points and holds X3, Y3 too")

    def test_label_without_text_is_said(self):
        self.put("a.SchDoc", synth.schdoc(self.two() + [synth.wire(130, 100, 190, 100), "|RECORD=25|LOCATION.X=150|LOCATION.Y=100"]))
        code, out, _ = run(self.dir)
        self.assertEqual(code, 0)  # Altium itself saves labels without text
        self.assertIn("1 net label(s) without text", out)

    def test_kicad_pin_without_number_and_odd_rotation(self):
        self.put("t.kicad_sch", synth.KICAD.replace(' (number "2")', ""))
        self.stopped(needle="has no number")
        self.put("t.kicad_sch", synth.KICAD.replace("(at 120 100 0) (unit", "(at 120 100 45) (unit"))
        self.stopped(needle="is rotated by 45")

    def test_kicad_byte_order_mark_is_no_damage(self):
        self.put("t.kicad_sch", "\ufeff" + synth.KICAD)
        self.assertEqual(run(self.dir)[0], 0)

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a user who can be refused a folder")  # skip-ok: root ignores chmod 0; no geteuid off POSIX
    def test_subfolder_that_cannot_be_opened(self):
        self.put("a.SchDoc", synth.sheet())
        closed = os.path.dirname(self.put("more/b.SchDoc", synth.sheet("R3", "R4")))
        os.chmod(closed, 0)
        try:
            self.stopped(needle="more: this subfolder cannot be opened")
        finally:
            os.chmod(closed, 0o700)

    def test_output_in_a_windows_code_page_and_a_reader_that_stops(self):
        self.put("t/t.kicad_sch", synth.KICAD.replace('"10k"', '"10k\u03a9"'))
        r = subprocess.run([sys.executable, SCRIPT, os.path.join(self.dir, "t")], capture_output=True, env=dict(os.environ, PYTHONIOENCODING="cp1252"))
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        self.assertIn("10k\u03a9", r.stdout.decode("utf-8"))
        read_end, write_end = os.pipe()
        os.close(read_end)
        r = subprocess.run([sys.executable, SCRIPT, os.path.join(self.dir, "t")], stdout=write_end, stderr=subprocess.PIPE, text=True)
        os.close(write_end)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("stopped early", r.stderr)

    def nets(self, out):
        return sorted(r for r in out.split("# NETS")[1].split("\n#")[0].splitlines() if "::" in r)

    def test_every_damaged_field_name_is_reported_or_harmless(self):
        """Every field name of every record, damaged by one character: the nets stay as drawn, or the run stops. Never a wrong net with exit code 0."""
        files = synth.board()
        for f, b in files.items():
            self.put(f, b)
        code, out, _ = run(self.dir)
        self.assertEqual(code, 0)
        want, stops, recs = self.nets(out), 0, synth.board_records()
        seen = set()
        for i, rec in enumerate(recs):
            kind = re.match(r"\|RECORD=(\d+)", rec).group(1)
            for m in re.finditer(r"\|([A-Z0-9.]+)=", rec):
                if (kind, m.group(1)) in seen:
                    continue
                seen.add((kind, m.group(1)))
                at = m.start(1) + len(m.group(1)) // 2
                self.put("top.SchDoc", synth.schdoc(recs[:i] + [rec[:at] + "QZ"[rec[at] == "Q"] + rec[at + 1:]] + recs[i + 1:]))
                code, out, err = run(self.dir)
                self.assertNotIn("Traceback", err)
                if code == 2:
                    stops += 1
                    self.assertTrue(err.startswith("extract_netlist:"), err)
                else:
                    self.assertEqual((code, self.nets(out)), (0, want), f"record {kind}: field {m.group(1)} damaged, nets changed in silence")
        self.assertGreater(stops, 30)

    def test_every_damaged_kicad_keyword_is_reported_or_harmless(self):
        text = synth.KICAD_TOP
        self.put("sub.kicad_sch", synth.KICAD_SUB)
        self.put("top.kicad_sch", text)
        seen, stops, open_nodes = set(), 0, []
        _code, out, _ = run(self.dir)
        want = self.nets(out), self.parts(out)
        for m in re.finditer(r"\((\w+)|\)", text):
            if not m.group(1):
                open_nodes.pop()
                continue
            open_nodes.append(m.group(1))
            if tuple(open_nodes) in seen:
                continue
            seen.add(tuple(open_nodes))
            self.put("top.kicad_sch", text[:m.start(1)] + "q" + text[m.start(1) + 1:])
            code, out, err = run(self.dir)
            stops += code == 2
            self.assertNotIn("Traceback", err)
            if code != 2:
                self.assertEqual((code, self.nets(out), self.parts(out)), (0, *want), f"{' > '.join(open_nodes)} damaged, the netlist changed in silence")
        self.assertGreater(stops, 25)

    def test_random_damage_never_ends_in_a_traceback(self):
        """Only the absence of a crash: a damaged value (a coordinate, a name) can give a valid drawing with other nets, which no reader can tell."""
        import random
        rnd = random.Random(7)
        text, data = synth.KICAD_TOP, synth.board()["top.SchDoc"]
        for n in range(100):
            if n == 60:
                os.remove(os.path.join(self.dir, "top.kicad_sch"))
                os.remove(os.path.join(self.dir, "sub.kicad_sch"))
            if n < 60:
                i = rnd.randrange(len(text))
                self.put("top.kicad_sch", text[:i] + rnd.choice("()O!\"x ") + text[i + 1:])
                self.put("sub.kicad_sch", synth.KICAD_SUB)
            else:
                i = rnd.randrange(1536, len(data))
                self.put("top.SchDoc", data[:i] + bytes([rnd.randrange(256)]) + data[i + 1:])
            code, out, err = run(self.dir)
            self.assertIn(code, (0, 2), err)
            self.assertNotIn("Traceback", err)
            self.assertTrue("# NETS" in out if code == 0 else out == "" and err.startswith("extract_netlist:"), err)


class PossiblyNotFitted(Case):
    def test_nc_is_flagged_and_not_marked(self):
        s = synth.Sheet()
        s.two("R1", "AAAAAAAA", 100, 100, "NC")
        s.two("R2", "BBBBBBBB", 140, 100, "0", extra=[("ValueDisplayed", "NC")])
        s.two("R3", "CCCCCCCC", 180, 100, "10k", extra=[("Comment", "NCP1117")])
        self.put("a.SchDoc", s.bytes())
        code, out, _ = run(self.dir)
        self.assertEqual(code, 0)
        self.assertEqual(self.parts(out), {"R1", "R2", "R3"})
        self.assertIn("only 'NC' as value or comment of R1, R2.", out)
