"""netlist_checks.py on synthetic netlists: names against nets, pairs on one net, one of several equal positions that differs."""
import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import netlist_checks as nl  # noqa: E402

HEAD = "# Extracted from test.\n# PARTS (designator | sheet | library symbol | comment | value | manufacturer part number | manufacturer | description)\n"
PARTS = {"U1": "DRV | DRV8300 |  | DRV8300DRGER | Texas Instruments | driver", "U2": "MCU | MCU1 |  | MCU1 | Other | mcu", "U3": "MCU | MCU1 |  | MCU1 | Other | mcu",
         "Q1": "FET | FET1 |  | FET1 | Any | fet", "Q2": "FET | FET1 |  | FET1 | Any | fet", "Q3": "FET | FET1 |  | FET1 | Any | fet"}
PHASES = {"GHA :: R1.1, U1.1(GHA)": 1, "GHB :: R2.1, U1.2(GHB)": 2, "GHC :: R3.1, U1.3(GHC)": 3}


def netlist(nets, values=None, extra="", loose="(none)"):
    """A netlist of the driver U1 with three phases, gate resistors R1 to R3 and bootstrap capacitors C1 to C3, plus the given nets."""
    values = dict({"R1": "10", "R2": "10", "R3": "10", "C1": "100nF", "C2": "100nF", "C3": "100nF", "R9": "10k", "C9": "1uF"}, **(values or {}))
    parts = [f"{d} | a | {row}" for d, row in PARTS.items()] + [f"{d} | a | X |  | {v} |  | Any | part" for d, v in values.items()]
    return HEAD + "\n".join(parts) + extra + "\n\n# NETS (name :: pins as designator.pin(pin name))\n" + "\n".join(nets) + f"\n\n# NOT CONNECTED (pins on no net)\n{loose}\n"


GOOD = ["GHA :: R1.1, U1.1(GHA)", "GHB :: R2.1, U1.2(GHB)", "GHC :: R3.1, U1.3(GHC)", "NetR1_2 :: R1.2, Q1.1(G)", "NetR2_2 :: R2.2, Q2.1(G)", "NetR3_2 :: R3.2, Q3.1(G)",
        "BSTA :: C1.1, U1.4(BSTA)", "BSTB :: C2.1, U1.5(BSTB)", "BSTC :: C3.1, U1.6(BSTC)", "SHA :: C1.2, Q1.3(S), U1.7(SHA)", "SHB :: C2.2, Q2.3(S), U1.8(SHB)",
        "SHC :: C3.2, Q3.3(S), U1.9(SHC)", "GND :: U1.10(GND), C9.2", "AVDD :: U1.11(AVDD), C9.1"]


def kinds(text):
    return [line.split(":")[0].split()[1] + " " + d for d, _n, line in nl.suspects(text)]


class Reading(unittest.TestCase):
    def test_parts_by_the_columns_of_the_heading(self):
        new = nl.parts_table(netlist(GOOD, extra="\nR7 (NOT FITTED) | a | X |  | 1k |  | Any | part"))
        self.assertEqual((new["U1"]["mpn"], new["U1"]["maker"], new["R1"]["value"], new["R7"]["fitted"], new["R1"]["fitted"]), ("DRV8300DRGER", "Texas Instruments", "10", False, True))
        old = nl.parts_table("# PARTS (designator | sheet | library symbol | value | manufacturer part number | manufacturer | description)\nU1 | a | MCU |  | MSPM0G3507 | TI | mcu\n# NETS\n")
        self.assertEqual((old["U1"]["mpn"], old["U1"]["maker"], old["U1"]["comment"]), ("MSPM0G3507", "TI", ""))

    def test_net_names_without_scope_mark_and_with_aliases(self):
        nets = nl.net_table(netlist(["VREF [local to sheet afe, mcu] :: U1.1(GND(TEST)), C1.1, [alias P4.0], [alias REF]"], loose="U2.3(EN)*, U2.4"))
        self.assertEqual(nets[0], nl.Net("VREF", ("P4.0", "REF"), [("U1", "1", "GND(TEST)"), ("C1", "1", "")]))
        self.assertEqual([(n.name, n.pins) for n in nets[1:]], [("", [("U2", "3", "EN")]), ("", [("U2", "4", "")])])

    def test_values_in_base_units(self):
        for text, value in (("4.7uF", 4.7e-6), ("0.33 µF", 3.3e-7), ("2k2", 2200.0), ("10 kOhm", 1e4), ("0R", 0.0), ("100", 100.0), ("1Meg", 1e6), ("4R7", 4.7), ("10k 1%", 1e4), ("100nF/50V", 1e-7), ("DNP", "DNP")):
            got = nl.number(text)
            self.assertTrue(got == value or abs(got - value) < 1e-9 * value, (text, got))


class Suspects(unittest.TestCase):
    def test_a_sound_board_has_none(self):
        self.assertEqual(nl.suspects(netlist(GOOD)), [])

    def test_one_channel_with_another_value(self):
        self.assertEqual(kinds(netlist(GOOD, {"R2": "100"})), ["value R2"])
        self.assertIn("R2 = 100, while R1, R3 in the same position = 10", nl.suspects(netlist(GOOD, {"R2": "100"}))[0][2])
        self.assertEqual(kinds(netlist(GOOD, {"R2": "0.01k"})), [])
        self.assertEqual(kinds(netlist(GOOD, {"R1": "1", "R2": "2", "R3": "3"})), [])

    def test_one_channel_that_ends_on_another_node(self):
        moved = [n.replace("SHB :: C2.2, ", "SHB :: ").replace("GND :: ", "GND :: C2.2, ") for n in GOOD]
        self.assertEqual(kinds(netlist(moved)), ["position C2"])
        self.assertIn("ends on rail GND", nl.suspects(netlist(moved))[0][2])

    def test_a_part_that_is_not_fitted_is_absent(self):
        text = netlist(GOOD, {"R2": "100"}).replace("R2 | a |", "R2 (NOT FITTED) | a |")
        self.assertEqual(kinds(text), [])

    def test_two_pins_on_each_others_nets(self):
        swapped = [n.replace("U1.1(GHA)", "U1.x").replace("U1.2(GHB)", "U1.1(GHA)").replace("U1.x", "U1.2(GHB)") for n in GOOD]
        found = nl.suspects(netlist(swapped))
        self.assertEqual([(d, n) for d, n, _line in found], [("U1", "2")])
        self.assertIn("SUSPECT swap: U1 pin 2 (GHB) is on net 'GHA' and pin 1 (GHA) on net 'GHB'", found[0][2])
        tokens = ["485_D :: U1.21(R), R9.1", "485_R :: U1.24(D), R9.2"]
        self.assertEqual(kinds(netlist(GOOD + tokens)), ["swap U1"])

    def test_pin_on_a_net_of_another_name(self):
        self.assertEqual(kinds(netlist(GOOD + ["DRVOFF :: U2.5(PA5)"]).replace("AVDD :: U1.11(AVDD)", "AVDD :: U1.11(AVDD), U1.12(DRVOFF)")), ["name U1"])
        self.assertEqual(kinds(netlist(GOOD + ["DRVOFF :: U2.5(PA5)"], loose="U1.12(DRVOFF)")), ["name U1"])
        self.assertEqual(kinds(netlist(GOOD + ["GND_ISO :: U2.9(GND), R9.1"])), [])
        self.assertEqual(kinds(netlist(GOOD + ["DVDD :: U2.9(AVDD), R9.1"])), ["name U2"])
        self.assertEqual(kinds(netlist(GOOD + ["DRVOFF :: U2.5(PA5), U1.12(DRVOFF), [alias OFF]"])), [])

    def test_pairs_that_never_share_a_net(self):
        self.assertEqual(kinds(netlist(GOOD + ["I2C :: U2.1(SDA), U3.2(SCL)"])), ["pair U2"])
        self.assertEqual(kinds(netlist(GOOD + ["LINK :: U2.1(TXD), U3.1(TXD)"])), ["pair U2"])
        self.assertEqual(kinds(netlist(GOOD + ["LINK :: U2.1(TXD), U3.2(RXD)", "BUS :: U2.3(SDO), U3.3(SDO)", "X :: U2.4(PA1/TXD), U3.4(PA1/TXD)"])), [])

    def test_general_port_pins_are_no_channels(self):
        port = [f"P{n} :: U2.{n}(PA{n}), R{20 + n}.1" for n in range(1, 11)] + ["VCC :: " + ", ".join(f"R{20 + n}.2" for n in range(1, 11))]
        values = {f"R{20 + n}": "10k" for n in range(1, 11)}
        self.assertEqual(kinds(netlist(GOOD + port, dict(values, R25="1k"))), [])

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "n.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(netlist(GOOD, {"R2": "100"}))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(nl.main([path]), 0)
                self.assertEqual(nl.main([]), 2)
                self.assertEqual(nl.main([os.path.join(tmp, "none")]), 2)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("no netlist")
                self.assertEqual(nl.main([path]), 2)
            self.assertIn("SUSPECT value: R2", out.getvalue())
            self.assertIn("1 suspect(s).", out.getvalue())
            self.assertIn("no '# NETS' section", err.getvalue())


if __name__ == "__main__":
    unittest.main()
