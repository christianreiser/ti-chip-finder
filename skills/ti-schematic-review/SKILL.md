---
name: ti-schematic-review
description: Review a schematic (Altium .SchDoc project, KiCad .kicad_sch, text netlist, or schematic PDF) against the datasheets of the Texas Instruments parts on it - supplies, required external parts, pin functions, reset, clock, debug, unused pins, lifecycle, errata. Use when asked to review or check a schematic, a PDF schematic, a netlist or a board design that uses TI chips, above all MSPM0 microcontrollers.
---

# TI schematic review

A fixed checklist per TI chip, each finding backed by a datasheet page. It needs the TI chip finder MCP server
(tools `get_part`, `get_pins`, `get_design_rules`, `check_errata`, `search_datasheets`, `read_datasheet`,
`view_datasheet_page`, `cross_reference`). If these tools are missing, stop and say so (README.md has the install line).

## Rules

- Who sees what. The schematic files are read on this machine, but the netlist text is read by the model this
  Claude Code runs on (Anthropic, or the provider the user's company configured): tell the user so if they ask.
  The TI chip finder server receives the arguments of its tool calls: the part numbers, packages, pins and
  peripherals asked about, also of parts that are not TI's, when you look a number up to find its maker
  (`get_part`, `cross_reference`, `find_parts`). It is run by Christian Reiser and is not a Texas
  Instruments service. What it keeps, and how long, is in README.md under "Who sees what": a usage log with the time
  and the arguments of every call, and gap reports; no IP addresses. The connection
  runs through Cloudflare, which ends the encryption in front of the server and so can read the calls too. So nothing
  else may go to it: no net names, designators, component values, file, project, company or personal names, no
  description of the circuit, no text copied from the design.
  Allowed: `get_pins(part_number="MSPM0G3507", package="48 LQFP", pin="PA10")`,
  `search_datasheets(part_number="TPS62130", query="EN pin threshold voltage")`,
  `check_errata(part_number="MSPM0G3507", peripherals=["I2C"])`.
  Forbidden: `search_datasheets(query="R14 10k pull-up from MOTOR_EN to 3V3_AUX")`,
  `search_datasheets(query="why does the pump controller reset when the heater switches")`,
  `find_parts(text="replacement for U7 on the ACME charger board")`, and `check_errata` with `code`.
- `report_gap` stores its text on the server. Use it when the tools could not answer a question about a TI part (a pin
  table, a rule or a datasheet that is missing), and name only the TI part and the kind of data:
  `report_gap(what_was_asked="thermal pad connection of this package", what_was_missing="no design rule row",
  part_number="MSPM0L1306")`. Never put anything from the schematic into it: no net, value, designator, circuit,
  customer, project or person. `get_coverage(part_number=…)` says first what data exists for a part.
- Every finding names a datasheet document and page that you read in this session (from a tool result), where one
  holds the rule. Three kinds of finding have no page, and their Source is written so: `get_part <part number>` for
  lifecycle status and orderables (from that tool's answer); `netlist` for what the netlist alone shows on a part
  that is not TI's (step 4); and `engineering` for a fault you can show by computation or a circuit principle when no
  page can be quoted (the equation is only a picture, the part is not TI's, the rule is general electronics: an LED
  wired backwards, a divider that sets the wrong voltage, a pull-up stronger than the pin can sink, two channels that
  differ). An `engineering` row states the principle and the computed numbers in its Rule cell, and its confidence is
  medium or low. A fault you have shown is never moved to "Could not check" only because no page can be quoted;
  "Could not check" is for what you could not decide.
- The Rule cell of every finding with a page quotes that page in double quotes, three words or more, copied word for
  word from the tool result: the sentence, the table row as the page text gives it ("VCC Supply voltage 3 5.5"), the
  `quote` of a design rule, or a pin with one function as `get_pins` gives it
  ("PA13 2:UART3_RTS", mux number first). Use "..." for words left out. Words of
  your own, and the `rule` and `note` texts of `get_design_rules`, stand without quotation marks. A quote from a
  second page needs that page in the Source cell too.
- Cite the page that holds the value or table itself, not a page that refers to it. Open the page with
  `read_datasheet` (give `part_number`) before you cite it, and use the page number of the tool result.
- Use the datasheet of the exact part: a -Q1 part has its own. `read_datasheet` and `search_datasheets` say which
  parts a document covers and warn when it is another part's.
- Compare numbers with numbers: the value in the schematic, the limit in the datasheet, both with units. Read the
  condition next to a limit (temperature, supply range, package) before you apply it.
- A choice the datasheet allows is no finding. Recommended values count only when the datasheet states them as a
  requirement or a recommendation for this pin; quote which of the two it is.
- Do not report style, naming, or layout. Do not guess what the firmware does: when a check depends on it, say what
  the firmware must do and list it under "Could not check" or as low confidence.
- Parts marked NOT FITTED are absent from the board: review the circuit without them. A finding about a NOT FITTED
  part itself (its value, its pins) goes under "Findings on parts that are not fitted", never under "Findings".
  The marks come from the project's current assembly variant; the netlist line that starts `# Extracted from` names
  it and the other variants (it is the first line, or the second when the netlist is PARTIAL). When the project
  selects none (`[No Variations]`), every part counts as fitted, as in Altium, and a remark lists what each defined
  variant leaves out: write it under "Could not check", and say which findings change if one of them is built. When
  the user means another variant, run the extractor again with `--variant <name>` (`--variant "[No Variations]"` for
  every part fitted). A remark `possibly not fitted` names parts whose value or comment says only "NC": they are
  listed as fitted; a finding that depends on one has medium confidence at most. Parts whose own value or comment says DNP are
  marked too. Without a project file that line says `FITTED OR NOT IS UNKNOWN`: then write
  "Assembly variant: unknown" in the report, say that fitted and not-fitted parts could not be told apart, and give
  every finding that depends on a part being fitted (a pull-up that is there, a jumper, a zero-ohm link) medium
  confidence at most.
- A pin is judged by what it is tied to, never by the name of its net. For every supply, ground, reference, enable
  and interface pin read its line in the `--pins` table: the pin, its net, the other pins on that net. Then say what
  feeds or meets it (which regulator output, which pin of the other chip). Two rails with similar names are two rails.
  A pin that makes its own voltage (VCORE, a regulator or charge-pump output) must not sit on a rail that another
  source drives. On an interface compare pin function with pin function at both ends.
- A part number that is a placeholder, unknown, or one of several options: go through the options its documents give
  for the pin. When every option gives the same verdict (an enable or standby pin tied to the level that is off in
  each), report that verdict. "Could not check" only when the options differ; then say which option gives which.
- No claim about how a part behaves whose datasheet you cannot read (not TI's, not in the tools): whether its input
  has an internal pull, whether its pin drives. No direction read from a net name on a pin that firmware configures.
  So an input whose only pull-up is NOT FITTED, two pins that might both drive, and an open-drain output whose
  pull-up may sit beyond a connector are questions: under "Could not check", each with the exact question to answer.
  It is a finding only when a page you read requires that part on this board for a pin of a part you read.
- A limit is met by a value equal to it. "≥ 10 µF", "at least", "minimum", "≤", "up to", "maximum" include the
  limit itself: 10 µF against "≥ 10 µF" is no finding, and neither is exactly ten times against "10x". Only
  ">" or "more than" excludes the limit, and when the same datasheet states the same limit both ways (≥ on one
  page, > on another), the fitted value on the boundary is no finding: at most a row under "Notes" that quotes
  both. Compare nominal values; bring in tolerance or derating only where the page itself does.

## Step 1: extract the netlist

```
python3 <this skill's folder>/scripts/extract_netlist.py <project folder> > <scratch>/netlist.txt
python3 <this skill's folder>/scripts/extract_netlist.py <project folder> --pins U1,U2   # one pin table per chip
```

On Windows the command is `py` or `python` instead of `python3`; the output is always UTF-8.

If the user gives a ready netlist as text, use it and skip this step.

### If the user gives a schematic PDF (no Altium, KiCad or netlist files)

Prefer Altium `.SchDoc`, KiCad `.kicad_sch` or an exported text netlist whenever available (they give exact
pin-to-net connectivity). When only a `.pdf` exists, run the bundled PDF extractor (needs `pymupdf` / `fitz`; uses
Python's own temp folder when `--out` is omitted, so Windows Git Bash and macOS paths both work cleanly):

```
python3 <this skill's folder>/scripts/extract_pdf.py <file.pdf> --out <scratch>/pdf --text <scratch>/pdf_extract.txt
python3 <this skill's folder>/scripts/extract_pdf.py <file.pdf> --pages 24-25 --out <scratch>/pdf --text <scratch>/pdf_extract.txt
python3 <this skill's folder>/scripts/extract_pdf.py <file.pdf> --crop 1 100,80,360,300 --out <scratch>/pdf --dpi 350
```

On Windows use `python` or `py` instead of `python3`. Do not hardcode `/tmp` in ad-hoc Windows scripts.

How to review from the PDF extract:
- Read `<scratch>/pdf_extract.txt` first: it lists detected TI part numbers, components with values and
  `NO_STUFF`/`DNP`/`DNI` markers, pin-aligned IC tables (each pin tagged `[wire]`, `[label-aligned]` or
  `[visual-verify]`), and the exact file paths of the rendered 300-DPI PNG crops (tall 48–100+ pin ICs are
  auto-split into overlapping vertical strips so 4-pt labels stay sharp).
- Use the extracted pin tables and component list to run the full Steps 2–3 checklist systematically against
  `ti-chip-finder`, **and open the matching high-DPI PNG crop(s) to visually verify every finding, every supply/reset/
  reference/clock circuit, and every `[visual-verify]` pin before reporting it**. Use `--crop` for any helper block
  (address straps, reset supervisor, voltage reference, debug header) outside an IC's crop.
- In the report header write `Netlist: PDF extract (visual verification; no CAD netlist)` and list any unread pages,
  scanned pages or off-sheet nets under "Could not check". Never claim high confidence on a connection read only across
  dense wires or off-sheet arrows without a label directly on the pin stub: cap those at `medium` ("verify visually
  on sheet N").

Read the whole output, with the section
`COULD NOT READ` first: every line there limits what you can check, and goes into the report. Net names: a name
like `NetC5_1` means the net has no name on the drawing. The extractor prints `--pins` tables with pin number,
the pin name drawn on the symbol, the net and the other pins on it: work from these tables for every chip.
`LABELS ON NO PIN` lists net names drawn where they reach no pin: report one that a chip pin should be on.

The extractor stops with exit code 2 and prints nothing when a sheet cannot be read whole (damaged, cut short, a
record that lost a field, missing, in a folder it may not open, two copies, a part name used by two parts). Then show the user its message and ask whether to go on
without those sheets. Only on a yes run it again with `--allow-partial`: the output then starts with
`# PARTIAL NETLIST`. The same holds for `--only`. Never review from an empty or failed extraction.

A damaged, empty or cut project file (`.PrjPcb`) stops the run the same way: it decides the net scope and which
parts are fitted. A sheet that the project file names, that is not in the folder and that Altium's compiled sheet
list (`.PrjPcbStructure`) leaves out is treated as a drawing and only remarked under `COULD NOT READ`: the netlist
is then complete; repeat the remark under "Could not check".

With a PARTIAL netlist no net can be shown to end on the sheets read: power ports, ports and labels of the same
name on a missing sheet join it. So write `Netlist: PARTIAL (<what is missing>)` in the report and sort every
point by what it claims:
- that something is there and wrong (a value outside its limit, a pin used for a function it does not have, a
  voltage over a rating, two pins wired to each other the wrong way round, a part number that does not exist): a
  finding as usual, because a missing sheet cannot take it away.
- that something is absent (no capacitor, no pull-up, a pin on no net, a bus line that reaches no other part, a
  label on no pin): never a finding. It goes under "Could not check" with the sheet that could hold it.

## Step 2: list the TI parts

For each part in the parts list decide whether it is a TI part: the manufacturer column, else the part number
(`get_part`; an orderable number such as `MSPM0G3507SPTR` works in `get_pins` and `get_design_rules`; for a number
that is not found, `cross_reference` or `find_parts(text=…)`). From the part number read the package and pin count,
temperature grade and the variant (-Q1, memory size); `get_design_rules(categories=["variant_code"])` decodes MSPM0
numbers. The symbol's pin count must match the package of the part number. A part whose number you cannot resolve
goes under "Could not check" with what is missing.

## Step 2b: plan the review before checking anything

Write a plan in your scratch folder: every TI chip (designator, part number), and every block of the circuit (each
supply rail from its source to its loads, each interface, each analog input or sense channel, each driver or output
channel, reset and debug). For every TI chip, open its own datasheet with `read_datasheet` (give `part_number`): the
pin functions table, the recommended operating conditions, the absolute maximum ratings and the application or
typical application section. Work through the whole plan before you write the report. A board with many chips takes
many tool calls; that is expected. Time is never a reason to leave a chip unchecked: before you write the report,
compare the plan with the chips whose datasheet you opened, and check the ones missing. The report checker rejects a report in which a fitted TI chip has no page of its
own datasheet opened, or is not named under findings, notes or "Checked and fine".

## Step 3: the checklist, once per TI chip

Work through every point for every TI chip, in this order. Write down for each point: checked and fine, finding, or
could not check (why). Do not skip a point because the chip looks simple.

MSPM0 and MSPM33 microcontrollers (`get_pins` and `get_design_rules` have their data):

1. **Identity.** Part number, package, pin count against the symbol: `get_pins(part, package)` gives the pinout;
   compare pin number against pin name for every pin of the symbol. A pin number that carries another pin's
   function on the symbol (a supply, ground, reset or debug pin on the wrong number) is a finding; another
   spelling of the same pin's name is not. Functions under `not_on_this_part` are printed in the family's pin
   table but absent on this part: a design that uses one has a pin function the pin does not have.
   `partial_in_this_package` names a peripheral of which this package brings out only some signals, and lists the
   missing ones. That alone is no fault: it is a finding only when the design uses a missing signal, or cannot work
   without it. A UART without CTS and RTS works unless the design uses flow control, an SPI without its CS pin works
   with a GPIO as chip select, a UART without RX can only send.
2. **Supplies.** Every VDD, VSS, VCORE, VDDA/VREF pin: connected, to which rail, and the rail's voltage (from the
   regulator that feeds it: its output voltage is in its own datasheet or set by its divider; compute it) inside
   the supply range of `get_design_rules(categories=["supply","absolute_maximum"])`. Also every signal, sense/monitor
   divider, or pull-up that enters the chip from another rail: check both its steady-state voltage against the pin's
   limits and power-sequencing / back-powering — if the other rail can be powered while this chip's VDD is 0 V (an
   early, always-on, or independently enabled rail not gated by this chip), any non-fail-safe pin with a `VDD + 0.3 V`
   absolute maximum rating can back-power the chip through its ESD clamp diode (check the series/divider current
   against the pin's diode/injection current limit, or list under "Could not check" when power-up order is not shown).
3. **Required external parts.** `get_design_rules(part)` (give the orderable number when the schematic has it)
   summary. Rows of kind `required_part` (supply and core capacitors): present, on the right pin, value inside the
   stated range; missing or outside the range is a finding, a different value inside the range is not. Rows of kind
   `required_if` (ROSC resistor, crystal capacitors, reference capacitor, bus pull-ups) count only when the netlist
   shows the use named in their `condition`; when it depends on firmware, list the point under "Could not check".
   Rows of kind `required_connection` are connections the datasheet says must be made (a pin that must be pulled
   up, tied to a rail, or not left open): check the net; where the row has a `condition` it counts only when that
   holds. A pull needs a resistor (or a driver that holds the level), so a missing one is a missing part.
   A row with a `conflict` text: the datasheet prints two values for the same part. The part is needed as its
   kind says; a fitted value equal to either printed value is fine; a value that matches neither is a finding
   that quotes both. Rows of kind `recommended_part` follow the severity rules below; a row "Recommended value:"
   gives the value TI recommends for a part that another row requires. Rows of kind `connection` describe how a pin
   is wired without "must": a design that differs is at most low, except that a row which forbids something ("no
   external connections on …", "do not connect") counts as a `required_connection`. Other fields: `kind_note` says why
   a row has its kind (the part's own datasheet outranks the hardware guide of the family: take the row's kind, and
   quote both); `guide_differs` gives a guide value that differs from the datasheet's (the datasheet's value counts);
   `not_for_this_package` means that the row does not apply here: skip it.
4. **Every used pin.** For each pin of the chip that sits on a net with another part: decide from the net and the
   parts on it which function the design uses (UART, I2C, SPI, ADC input, timer, GPIO), then
   `get_pins(part, package, pin=…)`: is that function on this pin in this package; do two pins claim the same
   function instance; the pin type: open-drain pins need a pull-up to drive high, 5-V-tolerant only where the
   datasheet says so, analog functions only on pins that have them; direction (a TX pin to the other side's RX).
   Buses: I2C needs pull-ups on both lines (once per bus), SDA to SDA and SCL to SCL; UART crossed; SPI MOSI/MISO
   (PICO/POCI) by role. Outputs that enable or drive another power rail or stage (regulator EN, gate drive, reset):
   check what holds the downstream input in a safe off-state while this chip is unpowered, in reset, or booting (when
   pins are typically high-impedance); if the downstream stage can be powered earlier and no pull-down/pull-up is
   fitted, report it when a datasheet requires it or list under "Could not check" when the downstream input's default
   state is unknown.
5. **Reset, clock, debug, boot.** `get_design_rules(categories=["reset","clock","debug","boot"])`: the NRST
   network (pull-up, capacitor, values), crystal pins with load capacitors or left free, SWDIO/SWCLK reachable on a
   connector and not loaded by other circuits (source: the debug rows, else the page of the datasheet or hardware
   guide that describes the SWD connection; without such a page it goes under "Could not check"), the BSL invoke pin
   not held in its active state at reset.
6. **Unused pins.** Pins on no net against `get_design_rules(categories=["unused_pins"])`; supply and ground pins
   left open are findings. An unused GPIO on no net is none: the datasheets leave it open and let the firmware set it
   to an output or to an internal pull. "Must not be left floating" in a hardware guide is met that way, so write one
   line for all of them under "Could not check" (firmware has to configure them), not a finding per pin.
7. **Variant and lifecycle.** `get_part`: status (NRND, obsolete, preview) and whether the orderable in the
   schematic exists; temperature grade against the application if stated.
8. **Errata.** `check_errata(part, peripherals=[…])` with the peripherals the pins show in use. Report only
   errata that a schematic can touch (pins, clocks, supplies, reset); list the others in one line as firmware notes.

Other TI chips (regulators, drivers, isolators, sensors, amplifiers, data converters, interface chips): the same
eight points, with the datasheet as the source; they get the same care as the microcontroller. There are no `kind` rows here, so read the kind off the page's own words: "must", "required",
"requires", "shall", "needs", "do not leave floating" = required (as `required_part` / `required_connection`);
"recommended", "TI recommends", "should" = recommended (as `recommended_part`); "optional", "can", "may",
"if desired", "typical", a value that only appears in the typical application drawing = a choice. Quote the word.
The tools: `search_datasheets(part_number=…, query=…)` for the pin functions table, recommended operating
conditions, absolute maximum ratings and the application section, then `read_datasheet`; `view_datasheet_page` when
a pin table or typical circuit is a picture. Check at least: every pin's connection against the pin functions
table (also enable, mode and address pins: they must not float unless the datasheet says they may), input and
output voltages against the limits, the required capacitors, inductor and feedback divider against the stated
values or formulas (compute the output voltage), and the thermal pad.

## Step 3b: wiring, not only values

For every part on a TI chip's pins, and for every passive network, check where each pin goes, not only the value:
- a capacitor sits between the nodes the page names (a bootstrap capacitor from BST to the switch node, a supply
  capacitor from that supply pin to ground, not to another rail);
- a divider's ends and tap: top to the node it senses, bottom to ground, tap to the feedback, sense or ADC pin; compute
  the voltage it sets (output voltage, threshold, ADC input at full scale) and compare it with the rail or range;
- an amplifier's inverting and non-inverting inputs and its feedback come from the right nodes; a sense resistor sits
  in the path it senses and its Kelvin lines go to the right pins;
- each output drives the load it should (a gate driver output to its own FET's gate, a TX to the other side's RX, an
  enable to the chip it enables), and a chip's address, mode and select pins are tied as the design intends;
- passive values against the pins they load: pull-up current against the pin's sink current, LED current
  ((rail - LED forward voltage) / resistor) against the pin's drive, an ADC divider against the input range,
  capacitor voltage ratings against the rail they sit on.

## Step 3c: compare repeated blocks

Where the design repeats a block (phases of a motor drive, channels of a meter, isolated channels, LEDs, sensors),
compare the copies part by part and pin by pin: value, part number, the nodes each pin connects to. A difference
between copies that should be the same is a suspect: decide which copy is right from the datasheet or from the
circuit, and report the wrong one (`engineering` when no page holds the rule).

`python3 <this skill's folder>/scripts/netlist_checks.py <scratch>/netlist.txt` finds some of this by rule: a part
whose value or far node differs from the others in the same position, two pins of a chip on each other's nets, a pin
on a net of another name, paired pins on one net. Each line is a question, not a fault: decide it from the datasheet
or the circuit and answer it in the report (a finding, a "Checked and fine" line that names the part and says why it
is right, or "Could not check"). It sees only two-pin parts whose neighbours are equal on one or both pins, and at
most two that differ, so compare the copies yourself too.

## Step 4: non-TI parts

What the netlist shows without the part's datasheet (Source `netlist`): a supply pin on no net, nets with one pin,
polarity (diodes, LEDs, electrolytic capacitors), missing pull-ups on a bus that a TI chip shares. Whether an input
floats or a pin drives needs the part's datasheet: a question under "Could not check" (see Rules). General electronics on them (Source `engineering`, with numbers): diode and LED orientation and
type for their place (a TVS or Schottky where the circuit needs one), transistor pins (gate, drain, source; base,
collector, emitter) on the right nodes, ratings against the rail. No claims about a non-TI datasheet's contents.

## Step 5: check each finding before reporting

For every finding: re-read the cited page and the net in the netlist. Drop it if the page does not say it, if the
netlist line does not show it, or if it rests on something under `COULD NOT READ`. Then ask what else on the net
could make the circuit correct (a not-fitted option, a jumper, a second pull-up elsewhere on the same net).

Netlist self-check, last before the report: for every row, grep the netlist for each net and designator the row
names and compare line by line. Write each "NET (pin N)" exactly as the netlist has that pin's net. Every value the
Finding cell states (resistor, capacitor, rating) must be the value in the PARTS line. A claim that something is
missing (no pull-up, no capacitor, pin open) needs a grep of every net on that pin that finds no such part. A
claim about a path (A reaches B through R5) needs each step on a NETS line. Drop the row when any of this fails.
The checker rejects a "NET (pin N)" whose pin sits on another net.

## Step 6: check the report's form

Write the report to a file and run
`python3 <this skill's folder>/scripts/check_report.py <report file> --netlist <scratch>/netlist.txt --transcript auto`
(in PDF mode, where there is no CAD netlist, omit `--netlist`: `check_report.py <report file> --transcript auto` still
checks the report structure, every cited document and page, and every quoted rule against this session's TI tool results).
The checker reads this session's file and takes from it every document and page the TI tools returned, with its
words. Only if it finds no session file: give its path, or keep a text file with one `DOCUMENT PAGE` line per page a
tool returned and one `get_part PART` line per part looked up, and pass it with `--pages`; the quotes are then not
compared, so say that under "Could not check".
It rejects a row that cites a page no TI tool returned in this session or that was only a search hit, a row
whose document belongs to another part than the row's, a row without document and page (but for `get_part PART` when
that part was looked up, `netlist` on a part the tools do not know, and `engineering` with its reasoning and medium or low confidence), a fitted TI chip without a page of its own datasheet opened or not named in the report, with an unknown severity or confidence, a Rule cell that quotes nothing or whose quote is not on the cited page, a `recommended_part` rated high (only where every rule of the cited page for those pins is a recommendation: check the others yourself), a row about a part the netlist does not have, about a NOT FITTED part under the wrong
heading or using one as if it were fitted, text outside the tables of findings and notes, a report that names nothing
it checked, and a report whose "Netlist:" or "Assembly variant:" entry differs from the netlist. From the netlist alone
it also rejects: a supply, ground or reference pin of a TI chip without pin evidence, evidence that names a part
which is not on that net, a statement that a resistor or capacitor goes to a net it has no pin on ("R1 pull-up to
VDD"), a line of `netlist_checks.py` the report does not answer, and a finding without a page
about floating, pulls or direction on a net that reaches no TI part. Fix every rejected row (open the page with `read_datasheet`
and cite what it says, or move the point to "Could not check") until it passes. Never add a page to a `--pages`
file that no tool returned.

The last message of the review is the text of the report file as it passed (the checker names it on its `PASSED`
line; in the vote mode below `merge_reports.py` prints that line for `merged.md`), whole and unchanged: no summary,
no reworded or shortened copy, no pointer to the file.

## Optional last mode: three runs and a vote

Off by default. Use it only when the user asks for it (three runs, a vote, fewer false alarms). It costs three times
one review, in time and in tokens: say so before you start. Why it helps: a false alarm mostly shows up in one run
only, a real fault in most runs.

1. Run the whole review (steps 1 to 6) three times, one after the other, each in a fresh session that has seen no
   other run's report, plan or notes, and each with a scratch folder of its own:
   `claude -p "Review the schematic in <project folder> with the ti-schematic-review skill. Use <scratch>/run1 as the scratch folder and save the report that passed check_report.py as <scratch>/run1/report.md." < /dev/null`
   (with the permissions a review needs). A run inside this session, or a run that reads an earlier run's report,
   does not count: the vote needs independent runs. Each run checks its own report against its own session (step 6).
2. Merge them:
   `python3 <this skill's folder>/scripts/merge_reports.py <scratch>/run1/report.md <scratch>/run2/report.md <scratch>/run3/report.md --netlist <scratch>/run1/netlist.txt --out <scratch>/merged.md`
   A finding or note stays when at least two runs have it (`--min 2`), as the row of the run that cites it most
   completely, unchanged. The script decides by rule, with no model, which rows are the same finding: same table,
   the same place (a shared pin or signal net, resolved with the netlist) and the same kind of problem; severity and
   the cited document do not count. Rows it cannot tell to be the same count as different. What fewer than two runs
   have is listed under "Seen in fewer than 2 runs", the counts and the other runs' sources under "Votes".
   Only runs that ended with a report that passed `check_report.py` vote: repeat a run that did not. With two
   reports both must agree, which drops more real findings; the merged report says how many runs voted.
3. The script checks the merged report's form against the netlist and exits 1 with the reasons when a row is
   rejected. Never edit the merged file by hand: fix the report of the run the row came from, in a run of its own,
   and merge again.
4. Answer with the text of `merged.md` unchanged. "Checked and fine" and "Could not check" are those of one run
   (the file names it), and a row number quoted inside a cell ("see #10") is that of the row's own run.

## Report form

```
# Schematic review: <project>

Parts reviewed: <TI parts with package>. Sheets: <n>. Netlist: complete | PARTIAL (<what is missing>).
Assembly variant: <name as the netlist gives it, also "[No Variations]" | none: every part counted as fitted | unknown: no project file>. Tools: TI chip finder.

## Findings
| # | Severity | Part | Net / pin | Finding | Rule | Source | Confidence |
|---|---|---|---|---|---|---|---|
| 1 | high | <designator and part number> | <net> (pin <n>) | <what the schematic shows, with values> | <what the datasheet states, with values, and its own words in double quotes; for engineering: the principle and the computed numbers> | <document id> p. <page>, or get_part <part number>, or netlist, or engineering | high |

## Findings on parts that are not fitted
<the same table for findings about NOT FITTED parts, or "None.">

## Notes
| # | Part | Net / pin | Note | Source |
|---|---|---|---|---|
| 1 | <designator and part number> | <net> (pin <n>) | <an optional recommendation not followed, with values> | <document id> p. <page> |

## Checked and fine
<one line per chip and checklist point; for every supply, ground and reference pin of a TI chip its evidence from the
--pins table as NET (pin N: other pins on that net), such as "U3 TPS7A20: VIN (pin 1: J1.2, C4.1), 3V3 (pin 5: U1.40, C5.1)">

## Could not check
<what, and why: unread parts of the drawing, parts without data, firmware-dependent points>
```

Severity, by what the page states, not by how it reads:

- high, only these: a pin used for a function that the pin does not have in this package (`get_pins`); a
  required part missing or outside its stated range: a `required_part`, a `required_if` whose use the netlist
  shows (a crystal on the pins, a bus on the lines), or for other TI chips a part the page calls required; a
  required connection not made: a `required_connection` whose condition holds, or for other TI chips a connection
  the page calls required; a voltage or current over an absolute maximum rating; a supply or ground pin left
  open; a bus wired so that it cannot work; a single line wired so that the chip cannot work or cannot start:
  reset held in its active state, an enable or shutdown pin tied to its off state, a pin that must not float
  left on no net (not an unused GPIO, see point 6), a bootstrap, feedback or sense pin on the wrong node.
- medium: outside a recommended operating condition; a recommended part (kind `recommended_part`, or for other TI
  chips a part the page recommends with "recommended", "TI recommends" or "should") that the page does not call
  optional, missing or outside its values; a function that works only under a condition the page states; a part
  that is NRND or obsolete.
- low: anything else the page states as a rule for this pin. A missing required part or a required connection
  that is not made is never low: when the page requires it and the netlist is complete, it is high; when you are
  not sure the page requires it, read the page again, and if it stays unclear, list it under "Could not check".
- Never a finding, at most a row under "Notes": a recommendation the page itself calls optional ("optional",
  "can be", "if desired", "for most applications"), and a rule of kind `recommended_part` whose `condition` or note
  the design does not meet. A fitted value that equals a limit ("≥", "≤", "at least", "up to"). A fitted value
  that equals one of the two values of a `get_design_rules` row with a `conflict` text: at most a note that quotes
  both values. Two statements of one datasheet that differ, where the design meets one of them: a note that
  quotes both.
- Not reported at all: naming of nets, symbols and pins where the pin number is right, part-number suffixes for
  packing, reel or tape, package naming, style, layout, firmware.

Sort by severity. Confidence: high when both the netlist and the page are unambiguous; medium when one of them
needs an assumption (state it); low otherwise. Source is the document id and the page that holds the value itself
(the row of the table or the sentence), with the url the tool returned: not a page that refers to it, and not the
hardware guide when `get_design_rules` shows the datasheet's own row. The Part cell names the part whose document is
cited. No row without document and page, but for the three forms above. Put the numbers into the row: no text below the
tables.
