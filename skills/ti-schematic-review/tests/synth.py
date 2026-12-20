"""Builders of small synthetic schematic files for the tests: no real design is used."""
import struct

FREE, END, FATSECT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
HEADER = "|HEADER=Protel for Windows - Schematic Capture Binary File Version 5.0|WEIGHT=1"


def compound_file(stream, name="FileHeader"):
    """A standard OLE compound file (512-byte sectors) holding one stream of at least 4096 bytes."""
    assert len(stream) >= 4096, "below 4096 bytes a stream would belong in the mini stream"
    n = -(-len(stream) // 512)
    assert n <= 126, "one FAT sector covers 126 data sectors"
    fat = [FATSECT, END] + [i + 1 for i in range(2, n + 1)] + [END]
    fat += [FREE] * (128 - len(fat))
    head = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(16) + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + bytes(6)
    head += struct.pack("<IIIIIIIII", 0, 1, 1, 0, 4096, END, 0, END, 0) + struct.pack("<109I", 0, *[FREE] * 108)

    def entry(text, kind, child, start, size):
        raw = (text + "\0").encode("utf-16-le")
        return raw.ljust(64, b"\0") + struct.pack("<HBBIII", len(raw), kind, 1, FREE, FREE, child) + bytes(36) + struct.pack("<IQ", start, size)

    directory = entry("Root Entry", 5, 1, END, 0) + entry(name, 2, FREE, 2, len(stream)) + bytes(256)
    return head + struct.pack("<128I", *fat) + directory + stream.ljust(n * 512, b"\0")


def schdoc(records):
    """An Altium binary .SchDoc from record texts; a note record pads the stream to the size a regular stream needs."""
    texts = [HEADER] + list(records)
    size = sum(len(t) + 5 for t in texts)
    if size < 4200:
        texts.append("|RECORD=209|TEXT=" + "x" * (4200 - size))
    return compound_file(b"".join(struct.pack("<I", len(t) + 1) + t.encode("latin-1") + b"\0" for t in texts))


def two_pin(index, designator, uid, x, y=100, lib="RES", value="10k"):
    """A two-pin part whose record index in the sheet is `index` (the header is 0): pin 1 ends at (x-10, y), pin 2 at (x+30, y)."""
    own = index - 1
    return [f"|RECORD=1|LIBREFERENCE={lib}|PARTCOUNT=2|DISPLAYMODECOUNT=1|OWNERPARTID=-1|CURRENTPARTID=1|UNIQUEID={uid}|LOCATION.X={x}|LOCATION.Y={y}",
            f"|RECORD=2|OWNERINDEX={own}|OWNERPARTID=1|PINLENGTH=10|PINCONGLOMERATE=2|LOCATION.X={x}|LOCATION.Y={y}|NAME=1|DESIGNATOR=1",
            f"|RECORD=2|OWNERINDEX={own}|OWNERPARTID=1|PINLENGTH=10|PINCONGLOMERATE=0|LOCATION.X={x + 20}|LOCATION.Y={y}|NAME=2|DESIGNATOR=2",
            f"|RECORD=34|OWNERINDEX={own}|TEXT={designator}|NAME=Designator",
            f"|RECORD=41|OWNERINDEX={own}|NAME=Value|TEXT={value}"]


def wire(x1, y1, x2, y2):
    return f"|RECORD=27|LOCATIONCOUNT=2|X1={x1}|Y1={y1}|X2={x2}|Y2={y2}"


def label(text, x, y):
    return f"|RECORD=25|LOCATION.X={x}|LOCATION.Y={y}|TEXT={text}"


def power(text, x, y):
    return f"|RECORD=17|LOCATION.X={x}|LOCATION.Y={y}|TEXT={text}"


def sheet(first="R1", second="R2", uids=("AAAAAAAA", "BBBBBBBB"), mid="MID"):
    """Two resistors in series: VIN - first - MID - second - GND."""
    return schdoc(two_pin(1, first, uids[0], 100) + two_pin(6, second, uids[1], 200)
                  + [wire(130, 100, 190, 100), label(mid, 150, 100), label("VIN", 90, 100), power("GND", 230, 100)])


TAIL = ["[Configuration1]", "Name=Sources", "[ERC Connection Matrix]", "L1=NNNNNNNNNNNWNNNWW"]  # Altium writes such sections after the variants


def project(sheets, variations=(), variants=None, current=None, mode=0, tail=True):
    """A .PrjPcb naming the sheets; `variations` makes one variant 'V1', `variants` {name: [entries]} several; `current` sets CurrentVariant (V1 is current unless said otherwise)."""
    current = "V1" if current is None and variations else current
    out = ["[Design]", "Version=1.0", f"HierarchyMode={mode}"] + ([f"CurrentVariant={current}"] if current is not None else [])
    for i, s in enumerate(sheets, 1):
        out += [f"[Document{i}]", f"DocumentPath={s}", "AnnotationEnabled=1"]
    for n, (name, entries) in enumerate((variants or ({"V1": variations} if variations else {})).items(), 1):
        out += [f"[ProjectVariant{n}]", f"UniqueId=VAR{n}", f"Description={name}", "AllowFabrication=0", f"VariationCount={len(entries)}"]
        out += [f"Variation{i}={v}" for i, v in enumerate(entries, 1)] + ["ParamVariationCount=0"]
    return "\ufeff" + "\r\n".join(out + (TAIL if tail else [])) + "\r\n"  # as Altium writes it: UTF-8 mark, CR LF


class Sheet:
    """A sheet built object by object, as Altium stores it: every part carries the pins of all its units, coordinates are absolute."""
    ENDS = {"R": (0, 1, 0), "U": (1, 0, 1), "L": (2, -1, 0), "D": (3, 0, -1)}  # side the pin points to: PinConglomerate, dx, dy

    def __init__(self):
        self.recs = []

    def add(self, text):
        self.recs.append(text)
        return len(self.recs)  # the record's index in the file (the header is 0)

    def part(self, des, lib, uid, x, y, pins, value="", unit=1, units=1, extra=()):
        """pins: (number, name, x, y of the electrical end, side it points to, unit it belongs to or 0 for all, options)."""
        i = self.add(f"|RECORD=1|LIBREFERENCE={lib}|PARTCOUNT={units + 1}|DISPLAYMODECOUNT=1|OWNERPARTID=-1|CURRENTPARTID={unit}"
                     f"|UNIQUEID={uid}|LOCATION.X={x}|LOCATION.Y={y}")
        for number, name, px, py, side, of_unit, *opt in pins:
            cong, dx, dy = self.ENDS[side]
            self.add(f"|RECORD=2|OWNERINDEX={i - 1}|OWNERPARTID={of_unit}|PINLENGTH=10|PINCONGLOMERATE={cong}"
                     f"|LOCATION.X={px - 10 * dx}|LOCATION.Y={py - 10 * dy}|NAME={name}|DESIGNATOR={number}" + "".join(opt))
        self.add(f"|RECORD=34|OWNERINDEX={i - 1}|TEXT={des}|NAME=Designator")
        if value:
            self.add(f"|RECORD=41|OWNERINDEX={i - 1}|NAME=Value|TEXT={value}")
        for name, text in extra:
            self.add(f"|RECORD=41|OWNERINDEX={i - 1}|NAME={name}|TEXT={text}")
        return i

    def two(self, des, uid, x, y, value="100n", lib="CAP", vertical=False, **kw):
        """A two-pin part: pin 1 ends at (x, y); pin 2 ends 40 further right, or 40 further down when vertical."""
        pins = [("1", "1", x, y, "U", 1), ("2", "2", x, y - 40, "D", 1)] if vertical else [("1", "1", x, y, "L", 1), ("2", "2", x + 40, y, "R", 1)]
        return self.part(des, lib, uid, x, y, pins, value, **kw)

    def wire(self, *points):
        self.add(f"|RECORD=27|LOCATIONCOUNT={len(points)}" + "".join(f"|X{k}={x}|Y{k}={y}" for k, (x, y) in enumerate(points, 1)))

    def label(self, text, x, y):
        self.add(label(text, x, y))

    def power(self, text, x, y):
        self.add(power(text, x, y))

    def junction(self, x, y):
        self.add(f"|RECORD=29|LOCATION.X={x}|LOCATION.Y={y}")

    def no_erc(self, x, y):
        self.add(f"|RECORD=22|LOCATION.X={x}|LOCATION.Y={y}")

    def port(self, name, x, y, width=40):
        self.add(f"|RECORD=18|STYLE=3|LOCATION.X={x}|LOCATION.Y={y}|WIDTH={width}|NAME={name}")

    def sheet_symbol(self, name, file, x, y, xs, ys, entries, uid="SHEETSYM"):
        """entries: (name, side 0 left / 1 right / 2 top / 3 bottom, distance from the top or left in units of 10)."""
        i = self.add(f"|RECORD=15|LOCATION.X={x}|LOCATION.Y={y}|XSIZE={xs}|YSIZE={ys}|UNIQUEID={uid}")
        for n, side, dist in entries:
            self.add(f"|RECORD=16|OWNERINDEX={i - 1}|SIDE={side}|DISTANCEFROMTOP={dist}|NAME={n}")
        self.add(f"|RECORD=32|OWNERINDEX={i - 1}|TEXT={name}")
        self.add(f"|RECORD=33|OWNERINDEX={i - 1}|TEXT={file}")

    def bytes(self):
        return schdoc(self.recs)


OPAMP = [("1", "OUTA", 0, 0, "R", 1), ("2", "INA-", 0, 0, "L", 1), ("3", "INA+", 0, 0, "L", 1), ("4", "V-", 0, 0, "D", 0),
         ("5", "INB+", 0, 0, "L", 2), ("6", "INB-", 0, 0, "L", 2), ("7", "OUTB", 0, 0, "R", 2), ("8", "V+", 0, 0, "U", 0)]


def board_records():
    """The records of top.SchDoc of board(), to damage one of them."""
    return board(records=True)


def board(records=False):
    """A two-sheet hierarchical design shaped like a real one: top.SchDoc (MCU, bus, supply, sheet symbol) and power.SchDoc; returns {file: bytes}."""
    top, sub = Sheet(), Sheet()
    # U1: pins on all four sides; 9 and 10 are vertical; 12 exists only in another display mode; 11 is hidden and names its net
    top.part("U1", "MCU48", "U1UID000", 300, 500, [
        ("1", "N\\R\\S\\T\\", 290, 500, "L", 1), ("2", "PA0", 290, 490, "L", 1), ("3", "PA1", 290, 480, "L", 1), ("4", "PA2", 290, 470, "L", 1),
        ("5", "SDA", 410, 500, "R", 1), ("6", "SCL", 410, 490, "R", 1), ("7", "TX", 410, 480, "R", 1), ("8", "RX", 410, 470, "R", 1),
        ("9", "VDD", 350, 530, "U", 1), ("10", "VSS", 350, 440, "D", 1),
        ("11", "PAD", 360, 440, "D", 1, "|HIDDENNETNAME=GND"), ("12", "ALT", 290, 500, "L", 1, "|OWNERPARTDISPLAYMODE=1")],
        extra=[("Comment", "=Device"), ("Device", "MCU48"), ("Manufacturer Part Number", "MCU48XYZ"), ("Manufacturer", "TI")])
    top.recs[11] = top.recs[11].replace("PINCONGLOMERATE=3", "PINCONGLOMERATE=7")  # pin 11: hidden
    top.power("3V3", 350, 530)
    top.power("GND", 350, 440)
    # reset: pull-up R1 and capacitor C1 on a wire with a T joint (no junction object needed at a wire end)
    top.wire((290, 500), (200, 500))
    top.label("NRST", 250, 500)
    top.two("R1", "R1UID000", 200, 560, "47k", "RES", vertical=True)   # pin 1 (200,560), pin 2 (200,520)
    top.wire((200, 520), (200, 500))
    top.power("3V3", 200, 560)
    top.two("C1", "C1UID000", 220, 500, "10n", vertical=True)            # pin 1 on the NRST wire (a pin on a wire joins it), pin 2 (220,460)
    top.power("GND", 220, 460)
    # two wires that cross: PA0 runs left, PA1 goes down and left across nothing; a crossing without junction stays apart
    top.wire((290, 490), (100, 490))
    top.label("KEY", 120, 490)
    top.wire((150, 520), (150, 400))            # crosses KEY at (150, 490): no junction, so no connection
    top.label("LED", 150, 410)
    top.wire((290, 480), (260, 480), (260, 430), (150, 430))  # PA1 ends on the LED wire: a T joint
    top.wire((290, 470), (280, 470))
    top.no_erc(280, 470)                          # PA2: marked as intentionally open
    # I2C: pull-ups on a crossing WITH junctions; SDA leaves through a port, SCL through a net label
    top.wire((410, 500), (500, 500))
    top.wire((410, 490), (500, 490))
    top.two("R2", "R2UID000", 440, 560, "2k2", "RES", vertical=True)   # pin 2 (440, 520)
    top.two("R3", "R3UID000", 470, 560, "2k2", "RES", vertical=True)   # pin 2 (470, 520)
    top.wire((440, 520), (440, 500))             # ends on the SDA wire
    top.wire((470, 520), (470, 485))             # runs through SCL and ends in the open; the junction below connects it
    top.junction(470, 490)
    top.wire((440, 560), (470, 560))
    top.power("3V3", 440, 560)
    top.port("SDA", 500, 500)
    top.label("SCL", 490, 490)
    # UART goes into the child sheet through sheet entries
    top.sheet_symbol("Power", "power.SchDoc", 600, 600, 100, 200, [("TX", 0, 12), ("RX", 0, 13), ("VOUT", 1, 2)])
    top.wire((410, 480), (600, 480))
    top.wire((410, 470), (600, 470))
    top.wire((700, 580), (760, 580))
    top.label("VBUS", 720, 580)
    top.two("C2", "C2UID000", 760, 580, "10u")    # pin 1 on VBUS, pin 2 (800, 580)
    top.power("GND", 800, 580)
    # unit A of the dual amplifier here, unit B on the child sheet
    a = [(n, nm, {"1": 860, "2": 800, "3": 800, "4": 830, "8": 830}.get(n, 0), {"1": 300, "2": 310, "3": 290, "4": 270, "8": 330}.get(n, 0), sd, u) for n, nm, _x, _y, sd, u in OPAMP]
    top.part("U2", "DUALAMP", "U2UIDAAA", 810, 300, a, unit=1, units=2)
    top.wire((860, 300), (880, 300), (880, 340), (780, 340), (780, 310), (800, 310))   # follower: OUTA to INA-
    top.label("BUF", 880, 320)
    top.wire((800, 290), (760, 290))
    top.label("KEY", 770, 290)                    # the same label elsewhere on the sheet: one net
    top.power("3V3", 830, 330)
    top.power("GND", 830, 270)
    for n in range(30):                           # a field of decoupling capacitors, as on a real MCU sheet
        x = 100 + 30 * n
        top.two(f"C{n + 10}", f"CD{n:06d}", x, 200, "100n", vertical=True)
        top.power("3V3", x, 200)
        top.power("GND", x, 160)
    # child sheet
    sub.port("TX", 60, 500)                       # the port connects at both ends: (60,500) and (100,500)
    sub.port("RX", 60, 480)
    sub.wire((100, 500), (150, 500))
    sub.wire((100, 480), (150, 480))
    sub.part("J1", "HDR4", "J1UID000", 160, 500, [("1", "1", 150, 500, "L", 1), ("2", "2", 150, 480, "L", 1), ("3", "3", 150, 460, "L", 1),
                                                   ("4", "4", 150, 440, "L", 1)], "Header 4")
    sub.wire((150, 460), (120, 460))
    sub.power("GND", 120, 460)
    sub.wire((150, 440), (120, 440))
    sub.label("KEY", 130, 440)                    # a net label of the same name as on the top sheet: local, another net
    sub.port("VOUT", 400, 300)
    sub.wire((400, 300), (360, 300))
    sub.two("R10", "R10UID00", 320, 300, "0R", "RES")   # pin 2 (360, 300)
    sub.two("R11", "R11UID00", 280, 300, "0R", "RES")   # pin 2 (320, 300) meets R10 pin 1: two pins on one point
    sub.wire((280, 300), (240, 300))
    sub.power("5V", 240, 300)
    b = [(n, nm, {"5": 500, "6": 500, "7": 560, "4": 530, "8": 530}.get(n, 0), {"5": 290, "6": 310, "7": 300, "4": 270, "8": 330}.get(n, 0), sd, u) for n, nm, _x, _y, sd, u in OPAMP]
    sub.part("U2", "DUALAMP", "U2UIDBBB", 510, 300, b, unit=2, units=2)
    sub.wire((560, 300), (580, 300), (580, 340), (480, 340), (480, 310), (500, 310))
    sub.wire((500, 290), (440, 290), (440, 300))  # INB+ to VOUT: the wire ends on the port's end... at (440,300), the far end of the port
    sub.power("3V3", 530, 330)
    sub.power("GND", 530, 270)
    return top.recs if records else {"top.SchDoc": top.bytes(), "power.SchDoc": sub.bytes()}


BOARD_NETS = {  # what the drawing above connects, written from the drawing, not from the reader
    "NRST": {"U1.1", "R1.2", "C1.1"},
    "KEY": {"U1.2", "U2.3"},
    "LED": {"U1.3"},
    "SDA": {"U1.5", "R2.2"},
    "SCL": {"U1.6", "R3.2"},
    "TX": {"U1.7", "J1.1"},
    "RX": {"U1.8", "J1.2"},
    "VBUS": {"C2.1", "R10.2", "U2.5"},
    "BUF": {"U2.1", "U2.2"},
    "NetU2_6": {"U2.6", "U2.7"},
    "NetR10_1": {"R10.1", "R11.2"},
    "5V": {"R11.1"},
    "KEY [local]": {"J1.4"},
    "3V3": {"U1.9", "R1.1", "R2.1", "R3.1", "U2.8"} | {f"C{n + 10}.1" for n in range(30)},
    "GND": {"U1.10", "U1.11", "C1.2", "C2.2", "U2.4", "J1.3"} | {f"C{n + 10}.2" for n in range(30)},
}


KICAD = """(kicad_sch (version 20231120) (generator "test") (uuid "root")
  (lib_symbols
    (symbol "Device:R" (property "Reference" "R" (at 0 0 0))
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2")))))
  (symbol (lib_id "Device:R") (at 100 100 0) (unit 1) (uuid "s1")
    (property "Reference" "R1" (at 0 0 0)) (property "Value" "10k" (at 0 0 0))
    (instances (project "t" (path "/root" (reference "R1") (unit 1)))))
  (symbol (lib_id "Device:R") (at 120 100 0) (unit 1) (uuid "s2")
    (property "Reference" "R2" (at 0 0 0)) (property "Value" "22k" (at 0 0 0))
    (instances (project "t" (path "/root" (reference "R2") (unit 1)))))
  (wire (pts (xy 100 96.19) (xy 120 96.19)) (uuid "w1"))
  (label "MID" (at 110 96.19 0) (uuid "l1"))
)
"""


KICAD_TOP = """(kicad_sch (version 20231120) (generator "eeschema") (uuid "top")
  (lib_symbols
    (symbol "Device:R" (property "Reference" "R" (at 0 0 0))
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2"))))
    (symbol "power:GND" (power) (property "Reference" "#PWR" (at 0 0 0))
      (symbol "GND_1_1" (pin power_in line (at 0 0 270) (length 0) (name "GND") (number "1"))))
    (symbol "Amp:Dual" (property "Reference" "U" (at 0 0 0))
      (symbol "Dual_1_1"
        (pin input line (at -5.08 2.54 0) (length 2.54) (name "+") (number "3"))
        (pin input line (at -5.08 -2.54 0) (length 2.54) (name "-") (number "2"))
        (pin output line (at 5.08 0 180) (length 2.54) (name "OUT") (number "1")))
      (symbol "Dual_2_1"
        (pin input line (at -5.08 2.54 0) (length 2.54) (name "+") (number "5"))
        (pin input line (at -5.08 -2.54 0) (length 2.54) (name "-") (number "6"))
        (pin output line (at 5.08 0 180) (length 2.54) (name "OUT") (number "7")))
      (symbol "Dual_3_1"
        (pin power_in line (at 0 5.08 270) (length 2.54) (name "V+") (number "8"))
        (pin power_in line (at 0 -5.08 90) (length 2.54) (name "V-") (number "4")))))
  (symbol (lib_id "Device:R") (at 100 100 0) (unit 1) (uuid "s1")
    (property "Reference" "R1" (at 0 0 0)) (property "Value" "10k" (at 0 0 0))
    (instances (project "t" (path "/top" (reference "R1") (unit 1)))))
  (symbol (lib_id "Device:R") (at 120 100 90) (unit 1) (dnp yes) (uuid "s2")
    (property "Reference" "R2" (at 0 0 0)) (property "Value" "22k" (at 0 0 0))
    (instances (project "t" (path "/top" (reference "R2") (unit 1)))))
  (symbol (lib_id "Amp:Dual") (at 150 100 0) (unit 1) (uuid "s3")
    (property "Reference" "U1" (at 0 0 0)) (property "Value" "DUAL" (at 0 0 0))
    (instances (project "t" (path "/top" (reference "U1") (unit 1)))))
  (symbol (lib_id "Amp:Dual") (at 150 140 0) (mirror x) (unit 2) (uuid "s4")
    (property "Reference" "U1" (at 0 0 0)) (property "Value" "DUAL" (at 0 0 0))
    (instances (project "t" (path "/top" (reference "U1") (unit 2)))))
  (symbol (lib_id "power:GND") (at 100 103.81 0) (unit 1) (uuid "p1")
    (property "Reference" "#PWR01" (at 0 0 0)) (property "Value" "GND" (at 0 0 0))
    (instances (project "t" (path "/top" (reference "#PWR01") (unit 1)))))
  (wire (pts (xy 100 96.19) (xy 116.19 96.19)) (uuid "w1"))
  (wire (pts (xy 116.19 96.19) (xy 116.19 100)) (uuid "w2"))
  (wire (pts (xy 123.81 100) (xy 130 100)) (uuid "w3"))
  (wire (pts (xy 130 90) (xy 130 110)) (uuid "w4"))
  (wire (pts (xy 130 97.46) (xy 144.92 97.46)) (uuid "w5"))
  (junction (at 130 100) (diameter 0) (uuid "j1"))
  (wire (pts (xy 144.92 102.54) (xy 140 102.54)) (uuid "w6"))
  (wire (pts (xy 120 102.54) (xy 135 102.54)) (uuid "w7"))
  (wire (pts (xy 155.08 100) (xy 170 100)) (uuid "w8"))
  (no_connect (at 155.08 140) (uuid "n1"))
  (label "MID" (at 110 96.19 0) (uuid "l1"))
  (global_label "SENSE" (shape input) (at 140 102.54 0) (uuid "g1"))
  (hierarchical_label "NOPE" (shape input) (at 300 300 0) (uuid "h0"))
  (sheet (at 200 90) (size 30 30) (uuid "sh1")
    (property "Sheetname" "Sub" (at 0 0 0)) (property "Sheetfile" "sub.kicad_sch" (at 0 0 0))
    (pin "IN" input (at 200 100 180) (uuid "sp1")))
  (wire (pts (xy 170 100) (xy 200 100)) (uuid "w9"))
)
"""

KICAD_SUB = """(kicad_sch (version 20231120) (generator "eeschema") (uuid "sub")
  (lib_symbols
    (symbol "Device:R" (property "Reference" "R" (at 0 0 0))
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2")))))
  (symbol (lib_id "Device:R") (at 50 50 0) (unit 1) (uuid "s9")
    (property "Reference" "R9" (at 0 0 0)) (property "Value" "1k" (at 0 0 0))
    (instances (project "t" (path "/top/sh1" (reference "R9") (unit 1)))))
  (hierarchical_label "IN" (shape input) (at 50 46.19 0) (uuid "h1"))
  (global_label "SENSE" (shape input) (at 50 53.81 0) (uuid "g2"))
  (label "MID" (at 80 80 0) (uuid "l9"))
)
"""

KICAD_NETS = {  # from the drawing: R1.1 - wire - R2.1 (rotated 90: pin 1 points left); R2.2 - junction - U1.3; U1.1 into the sub sheet
    "MID": {"R1.1", "R2.1"},
    "GND": {"R1.2"},
    "NetR2_2": {"R2.2", "U1.3"},
    "SENSE": {"U1.2", "R9.2"},
    "IN": {"U1.1", "R9.1"},
}
