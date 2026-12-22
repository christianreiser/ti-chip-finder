"""Unit tests for scripts/extract_pdf.py using synthetic vector and scanned PDFs."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

HAS_PYMUPDF = importlib.util.find_spec("pymupdf") is not None or importlib.util.find_spec("fitz") is not None


@unittest.skipUnless(HAS_PYMUPDF, "PyMuPDF (pymupdf) not installed in this Python interpreter")
class ExtractPdfTests(unittest.TestCase):
    def setUp(self):
        import pymupdf

        import extract_pdf

        self.fitz = pymupdf
        self.mod = extract_pdf
        self.tmp = tempfile.TemporaryDirectory(prefix="test_extract_pdf_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _draw_ic(self, page, rect, ref, part, left_pins, right_pins, line_only=False):
        r = self.fitz.Rect(*rect)
        if line_only:
            page.draw_line((r.x0, r.y0), (r.x1, r.y0))
            page.draw_line((r.x1, r.y0), (r.x1, r.y1))
            page.draw_line((r.x1, r.y1), (r.x0, r.y1))
            page.draw_line((r.x0, r.y1), (r.x0, r.y0))
        else:
            page.draw_rect(r, color=(0, 0, 0), fill=(1, 1, 0.85))
        page.insert_text((r.x0, r.y0 - 4), ref, fontsize=6)
        page.insert_text((r.x0, r.y1 + 8), part, fontsize=6)
        pitch = (r.height - 16) / max(1, len(left_pins), len(right_pins))
        for idx, (pno, pname, net) in enumerate(left_pins):
            y = r.y0 + 10 + idx * pitch
            page.insert_text((r.x0 + 3, y + 2), pname, fontsize=5)
            page.insert_text((r.x0 - 11, y + 1), pno, fontsize=5)
            if net:
                page.draw_line((r.x0 - 55, y), (r.x0, y))
                page.insert_text((r.x0 - 50, y - 1), net, fontsize=5)
            else:
                page.draw_line((r.x0 - 9, y), (r.x0, y))
        for idx, (pno, pname, net) in enumerate(right_pins):
            y = r.y0 + 10 + idx * pitch
            page.insert_text((r.x1 - 20, y + 2), pname, fontsize=5)
            page.insert_text((r.x1 + 3, y + 1), pno, fontsize=5)
            if net:
                page.draw_line((r.x1, y), (r.x1 + 55, y))
                page.insert_text((r.x1 + 20, y - 1), net, fontsize=5)
            else:
                page.draw_line((r.x1, y), (r.x1 + 9, y))

    def test_vector_ic_pins_dnp_and_smart_tag_filtering(self):
        pdf = self.root / "board.pdf"
        doc = self.fitz.open()
        page = doc.new_page(width=792, height=612)
        self._draw_ic(
            page,
            (220, 120, 320, 260),
            "U1",
            "MSPM0G3507SPTR",
            [("1", "PA0", "I2C_SDA"), ("2", "PA1", "I2C_SCL"), ("3", "PA2", ""), ("4", "NRST", "nRESET")],
            [("5", "VDD", "3V3"), ("6", "VCORE", "VCORE_CAP"), ("7", "VSS", "GND")],
        )
        # Add passive with value and NO_STUFF marker
        page.insert_text((100, 150), "C1", fontsize=6)
        page.insert_text((100, 158), "0.47uF", fontsize=6)
        page.insert_text((100, 166), "NO_STUFF", fontsize=6)
        # Add test point below box (must NOT become a fake pin)
        page.insert_text((250, 270), "TP1", fontsize=5)
        # Add Altium Smart PDF overlay tags (>=5 so filter triggers)
        for i, tag in enumerate(("COU1", "PIU101", "PIU102", "PIU103", "NLI2C_SDA", "POI2C_SDA")):
            page.insert_text((220, 130 + i * 5), tag, fontsize=4)
        doc.save(str(pdf))
        doc.close()

        out_dir = self.root / "crops"
        txt = self.mod.extract_pdf(pdf, out_dir, dpi=200)
        self.assertIn("MSPM0G3507SPTR", txt)
        self.assertIn("IC U1 MSPM0G3507SPTR", txt)
        self.assertIn("1 | PA0", txt)
        self.assertIn("I2C_SDA", txt)
        self.assertIn("2 | PA1", txt)
        self.assertIn("I2C_SCL", txt)
        # Unconnected pin 3 must NOT steal neighbor pin label
        self.assertRegex(txt, r"3 \| PA2\s+\| L \| \(none\) \| \[visual-verify\]")
        # Test point TP1 must not be listed as a pin
        self.assertNotIn("TP1 |", txt)
        # Altium smart tags must be stripped
        self.assertNotIn("PIU101", txt)
        self.assertNotIn("NLI2C_SDA", txt)
        # NO_STUFF marker attached to C1
        self.assertIn("C1 (0.47uF) -> NO_STUFF", txt)
        # Overview + U1 crop written
        self.assertTrue((out_dir / "p1_overview.png").exists())
        self.assertTrue((out_dir / "p1_U1.png").exists())

    def test_tall_ic_auto_splits_into_vertical_strips(self):
        pdf = self.root / "tall.pdf"
        doc = self.fitz.open()
        page = doc.new_page(width=792, height=612)
        left = [(str(i), f"AMON{i}", f"RAIL_{i}") for i in range(1, 25)]
        right = [(str(i + 24), f"EN{i}", f"EN_NET_{i}") for i in range(1, 25)]
        self._draw_ic(page, (260, 80, 380, 520), "U118", "UCD91320PM", left, right)
        doc.save(str(pdf))
        doc.close()

        out_dir = self.root / "crops_tall"
        txt = self.mod.extract_pdf(pdf, out_dir, dpi=150)
        self.assertIn("UCD91320PM", txt)
        self.assertIn("pins_extracted=48", txt)
        # Tall box (>380 pt) splits into 4 strips: top, upper_mid, lower_mid, bot
        for suffix in ("top", "upper_mid", "lower_mid", "bot"):
            self.assertTrue((out_dir / f"p1_U118_{suffix}.png").exists(), f"missing strip {suffix}")

    def test_line_only_ic_box_reconstruction(self):
        pdf = self.root / "lines.pdf"
        doc = self.fitz.open()
        page = doc.new_page(width=792, height=612)
        self._draw_ic(
            page,
            (200, 150, 300, 260),
            "U2",
            "TPS62130RGTR",
            [("1", "PVIN", "VIN_12V"), ("2", "EN", "SYS_EN"), ("3", "VOS", "VOUT_3V3")],
            [("4", "SW", "SW_NODE"), ("5", "FB", "FB_DIV"), ("6", "GND", "GND")],
            line_only=True,
        )
        doc.save(str(pdf))
        doc.close()

        out_dir = self.root / "crops_lines"
        txt = self.mod.extract_pdf(pdf, out_dir, dpi=150)
        self.assertIn("IC U2 TPS62130RGTR", txt)
        self.assertIn("VIN_12V", txt)
        self.assertTrue((out_dir / "p1_U2.png").exists())

    def test_scanned_page_warns_gracefully(self):
        pdf = self.root / "scan.pdf"
        doc = self.fitz.open()
        doc.new_page(width=792, height=612)  # zero vector words
        doc.save(str(pdf))
        doc.close()

        out_dir = self.root / "crops_scan"
        txt = self.mod.extract_pdf(pdf, out_dir, dpi=150)
        self.assertIn("likely scanned/rasterized or blank", txt)
        self.assertTrue((out_dir / "p1_overview.png").exists())

    def test_cli_crop_pages_and_missing_file(self):
        pdf = self.root / "multi.pdf"
        doc = self.fitz.open()
        for pno in (1, 2):
            p = doc.new_page(width=600, height=400)
            p.insert_text((100, 100), f"Sheet {pno} TPS54302", fontsize=8)
        doc.save(str(pdf))
        doc.close()

        out_dir = self.root / "cli_out"
        txt_file = self.root / "extract.txt"
        rc = self.mod.main([str(pdf), "--out", str(out_dir), "--pages", "2", "--text", str(txt_file), "--dpi", "150"])
        self.assertEqual(rc, 0)
        body = txt_file.read_text(encoding="utf-8")
        self.assertIn("## PAGE 2", body)
        self.assertNotIn("## PAGE 1", body)

        rc_crop = self.mod.main([str(pdf), "--crop", "1", "50,50,250,200", "--out", str(out_dir), "--dpi", "150"])
        self.assertEqual(rc_crop, 0)
        self.assertTrue((out_dir / "p1_crop_50_50_250_200.png").exists())

        rc_missing = self.mod.main([str(self.root / "nope.pdf"), "--out", str(out_dir)])
        self.assertEqual(rc_missing, 2)


if __name__ == "__main__":
    unittest.main()
