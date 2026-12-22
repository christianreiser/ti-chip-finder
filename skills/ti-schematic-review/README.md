# ti-schematic-review

A Claude Code skill that reviews a schematic against the datasheets of the Texas Instruments parts on it.
Not affiliated with or endorsed by Texas Instruments.

Who sees what:

- The schematic files are opened on your machine by a bundled script. The netlist text it prints is read by the
  model your Claude Code runs on (Anthropic, or the provider your company configured), like any file Claude reads.
- The TI chip finder server receives the tool calls: part numbers, packages, pin and peripheral names, and search
  words about the parts. It therefore learns which parts, packages and peripherals were asked about. That includes
  part numbers of parts that are not TI's: the skill looks up a part number to find out whether it is a TI part.
- The server is run by Christian Reiser. It is not a Texas Instruments service. It keeps, on its own disk, for 30 days:
  - a usage log with one line per call: time, tool, arguments (each cut to 300 characters; of source code given to
    `check_errata` only the length), outcome, duration, the name and version of your MCP client and an anonymous session number;
  - gap reports: the text the model passes to `report_gap` when the data could not answer a question.
  Both are read to see what data is missing. A technical log without a time limit holds one line per request and, for a
  failed call, the tool and the error type; no arguments. No IP addresses, account data or answer texts are stored.
- The connection runs through Cloudflare, which ends the encryption in front of the server and can therefore read the
  calls as well. The server itself sends the calls nowhere else.
- Nothing else goes to the server: the skill forbids net names, designators, values and circuit descriptions in
  tool calls, `report_gap` included.
  Sent: `get_pins(part_number="MSPM0G3507", package="48 LQFP", pin="PA10")`,
  `search_datasheets(part_number="TPS62130", query="EN pin threshold voltage")`.
  Never sent: `search_datasheets(query="R14 10k pull-up from MOTOR_EN to 3V3_AUX")`.
  This rule is an instruction to the model, not a technical barrier: check the tool calls in the transcript.

## Install

Needs Claude Code and Python 3.9 or newer (no packages for Altium, KiCad or text netlists; optional `pip install pymupdf`
for PDF schematics). From the folder that holds `ti-schematic-review`:

```
mkdir -p ~/.claude/skills && cp -r ti-schematic-review ~/.claude/skills/
claude mcp add --transport http --scope user ti-chip-finder https://chipfinder.insightme.org/mcp
claude mcp list      # must show ti-chip-finder as connected
```

Skip the second line if the server is already connected under any name. For one project only: copy to `.claude/skills/`
in the project, use `--scope project`, then start `claude` in that folder once and approve the server: until then the list
shows it as pending.

## Use

Start a new Claude Code session and ask: `Review the schematic in <folder>` (or `/ti-schematic-review <folder>`).
A review of one board takes 4 to 8 minutes and $1 to $2 at list price with Claude Sonnet 5.5. The answer is a report file;
its path is printed at the end. Trust it only if the skill's check printed `PASSED` for it.

No Altium or KiCad files? `Review the netlist in <file>`: a text file that names every part with its part number and every
net with its pins. The scripts check best against the layout `extract_netlist.py` prints; exports of other tools are untested.

Only a schematic PDF? `Review the schematic in <file.pdf>` (needs `pymupdf`): runs `scripts/extract_pdf.py` to extract
vector text, IC pin tables, component values and `NO_STUFF`/`DNP` flags, renders 300-DPI crops around each IC (auto-split
into strips for tall 64–100+ pin ICs), and verifies every finding visually against the datasheets. Prefer Altium, KiCad or
an exported netlist whenever available for exact pin-to-net connectivity.

Without anyone to approve tool calls:

```
claude -p "Review the schematic in <folder>" --permission-mode acceptEdits --allowedTools "mcp__ti-chip-finder" \
  Read Write Edit Glob Grep "Bash(python3 *)" "Bash(grep *)" "Bash(ls *)" "Bash(cat *)" "Bash(mkdir *)" "Bash(cp *)" "Bash(head *)" \
  "Bash(tail *)" "Bash(sed -n *)" "Bash(wc *)" < /dev/null
```

If your server has another name, use `mcp__<that name>`. With a project-scoped server nobody has approved yet, add
`--mcp-config .mcp.json --strict-mcp-config`.

The scripts alone, from inside the skill's folder:

```
python3 scripts/extract_netlist.py <project folder>                 # parts, nets, what it could not read
python3 scripts/extract_netlist.py <project folder> --pins U1,U2    # plus one pin table per part
python3 scripts/extract_netlist.py <project folder> --only MCU      # only sheets whose file name contains MCU (marked PARTIAL)
python3 scripts/extract_netlist.py <project folder> --allow-partial # print what could be read, marked PARTIAL
python3 scripts/extract_netlist.py <project folder> --variant NAME  # another assembly variant than the current one
python3 scripts/extract_pdf.py <file.pdf> --out <dir>               # PDF schematic -> structured text + 300-DPI IC crops
python3 scripts/extract_pdf.py <file.pdf> --crop 1 100,80,360,300 --out <dir>  # custom high-DPI zoom crop (PDF points)
python3 scripts/check_report.py <report.md> --netlist <netlist.txt> --transcript auto
                                                                    # reject rows that cite a page no tool returned
                                                                    # (auto = this session)
python3 scripts/netlist_checks.py <netlist.txt>                     # suspects by rule: swapped pins, a channel that differs
python3 scripts/merge_reports.py <run1.md> <run2.md> <run3.md> --netlist <netlist.txt>   # optional: one report by vote
python3 -m unittest discover -s tests                               # the tests, on synthetic files
```

A sheet that is damaged, cut short, missing, present twice, a designator used by two parts, a record that lost a
field or carries a damaged field name, a subfolder that may not be opened, or a project file that is cut short stops the extractor with exit code 2 and a message on stderr;
nothing is printed unless `--allow-partial` is given. An empty or overwritten project file stops it always: move
it out of the folder to read the sheets without it. A sheet named in the project file, absent from the folder and
absent from Altium's compiled sheet list (`.PrjPcbStructure`) is taken as a drawing and remarked, not stopped on.

`check_report.py` reads the Claude Code session file (`--transcript auto`: this session's own, else the newest one of
the current folder's project, under `~/.claude/projects`, or `$CLAUDE_CONFIG_DIR/projects`) and accepts a cited document and
page only if a TI chip finder tool returned that page in the session. A page that was only a search hit, never
opened, is rejected too, and so is a document that the session ties only to other parts. Every finding with a page
must quote it, three words or more, and the quote must stand on a cited page word for word. Two sources need no page:
`get_part PART` for lifecycle status, if that part was looked up, and `netlist` for a part the tools do not know.
When the report passes it prints a line `PASSED` with the report's path and SHA-256: that file is the review's answer.

It reads Altium `.SchDoc` (binary, with the `.PrjPcb` for net scope and not-fitted parts) and KiCad 6 to 9
`.kicad_sch`. NOT FITTED follows the project's current assembly variant (`CurrentVariant` of the `.PrjPcb`). When the
project selects none, every part is fitted, as in Altium, and a remark lists what each variant leaves out; `--variant
NAME` chooses one, `--variant "[No Variations]"` fits every part. Entries are matched by each part's UniqueId as
Altium does; variant entries whose part no longer exists are listed and ignored, and parts that share one UniqueId
are named. Parts whose own value or comment says DNP, DNI or "do not populate" are marked as well; parts that say only "NC" are
named as possibly not fitted and stay fitted. Without a
project file the first line says that fitted or not is unknown.

## Limits

- Full pin and design-rule data: MSPM0 and MSPM33 microcontrollers. Other TI parts are checked from datasheet text,
  which is slower and less complete. Errata: MSPM0 and MSP430.
- Not read, and listed under `COULD NOT READ` when present: buses and bus entries, harnesses, blankets, the copies of
  a repeated or multi-channel sheet (read once), compile masks, record types unknown to the reader, alternate
  parts of a variant. KiCad 5 legacy `.sch` and Eagle files are named and not read. Altium ASCII schematics and binary pin records stop the run.
  Text is read as Latin-1 or UTF-8.
- Hidden Altium pins and hidden KiCad power pins are joined to the net their symbol names; off-sheet connectors are
  read as global power ports.
- A file that is still a valid schematic after damage (one changed digit in a coordinate) cannot be detected.
  Altium leaves a coordinate of 0 out of a record, so a lost coordinate is detected only where the record's other
  corner or the part's position shows it cannot be 0.
- A net label without text is only remarked: Altium itself saves such labels, so it cannot be told from damage.
- `check_report.py` proves that a cited page was returned by a tool and holds the quoted words, not that these words
  support the row's claim. With `--pages` the quotes are not compared. It compares documents and parts only where a tool answer names both.
- `merge_reports.py` (three runs and a vote, off by default, three times the cost) matches rows by place (a shared
  pin or signal net) and kind of problem, read off the row's words; severity and cited document do not count. Two
  rows on one supply rail at different parts are not matched. It does not check citations or pin evidence again.
- `netlist_checks.py` compares only two-pin parts: the value where the neighbours are equal on both pins, the far
  node where they are equal on one, and at most two parts that differ from two or more that agree. Names are compared
  by their spelling. A suspect is a question, not a fault.
- `check_report.py` compares the pin evidence under "Checked and fine" with the netlist for supply, ground and
  reference pins of TI chips only, picked by the pin name on the symbol.
- No layout, no simulation, no firmware. Non-TI parts are checked only for what the netlist shows.
- A review is a second pair of eyes, not a sign-off: every finding carries its datasheet page so you can check it.

## Licenses

Copyright 2026 Christian Reiser, PolyForm Shield 1.0.0 (`LICENSE.md`): free to use and change, also at work; not for a
product that competes with this one.

`scripts/extract_netlist.py` builds on the Altium record handling of [altium-schdoc-tools](https://github.com/pasrom/altium-schdoc-tools) and
[altium-schdoc-mcp](https://github.com/brandons-cs/altium-schdoc-mcp) (both MIT: `scripts/LICENSE.altium-schdoc-tools`, `scripts/LICENSE.altium-schdoc-mcp`).
