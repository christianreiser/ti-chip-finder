# TI Chip Finder

An independent MCP server that connects AI assistants (Claude, ChatGPT, Cursor, GitHub Copilot) to Texas Instruments part data and datasheets. Ask in plain language; answers from datasheets cite the document and page.

- **Website:** https://chipfinder.insightme.org/
- **Endpoint:** `https://chipfinder.insightme.org/mcp` (Streamable HTTP)
- **Access:** no sign-in, no key, read-only, free during the pilot
- **Deepest coverage:** MSP microcontrollers (MSPM0, MSPM33, MSP430)

Not affiliated with or endorsed by Texas Instruments.

## Install

**Claude Code (recommended — plugin: MCP server + schematic review skill, with updates)**

Inside Claude Code:

```
/plugin install ti-chip-finder --marketplace christianreiser/ti-chip-finder
```

Or from the shell:

```sh
claude plugin marketplace add christianreiser/ti-chip-finder
claude plugin install ti-chip-finder@ti-chip-finder
```

Update later with `claude plugin update ti-chip-finder`, or enable auto-update for the marketplace in `/plugin` → Marketplaces.

**Claude Code (MCP server only)**

```sh
claude mcp add --transport http ti-chip-finder https://chipfinder.insightme.org/mcp
```

**Claude (web, desktop, mobile):** Customize → Connectors → Add custom connector, paste the endpoint, authentication "No sign-in".

**Cursor**, in `~/.cursor/mcp.json` or `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "ti-chip-finder": {
      "url": "https://chipfinder.insightme.org/mcp"
    }
  }
}
```

**VS Code (GitHub Copilot)**

```sh
code --add-mcp '{"name":"ti-chip-finder","type":"http","url":"https://chipfinder.insightme.org/mcp"}'
```

or in `.vscode/mcp.json`:

```json
{
  "servers": {
    "ti-chip-finder": {
      "type": "http",
      "url": "https://chipfinder.insightme.org/mcp"
    }
  }
}
```

Other clients: https://chipfinder.insightme.org/#install

## What to ask

- "Is there an MSPM0 that runs directly from 5 V?"
- "Which MSPM0 parts have CAN-FD and at least 128 KB flash, sorted by price?"
- "What is the STANDBY1 current of the MSPM0G3507, and what stays running in that mode?"
- "I use an STM32G031. Which TI part replaces it, and what changes?"
- "Which decoupling and reset parts does the MSPM0G3507 need, and on which pins of the 48-pin LQFP?"
- "Are there silicon errata for the I2C of the MSPM0G3507?"

## Tools

| Tool | What it does |
|---|---|
| `list_categories` | List categories/families with part counts and data source |
| `list_parameters` | Exact parameter names of a family, with how many parts have them and example values |
| `find_parts` | Shortlist parts by parameter filters, package, status and price |
| `get_part` | All data for one part: parameters, orderables with price breaks, stock, lifecycle and compliance, links, indexed datasheets, similar parts |
| `compare_parts` | Side-by-side parameters for 2-8 parts |
| `search_datasheets` | Page-level full-text search of TI documents (datasheets, application notes, user guides, safety documents, migration guides); returns doc, type, page, url, snippet and the parts each document covers |
| `view_datasheet_page` | Image of one datasheet page, for plots, timing diagrams, pinout drawings and block diagrams |
| `read_datasheet` | Full text of 1-4 consecutive pages of a document, with the parts the document covers |
| `find_documents` | List TI documents by type, subject, part or family (application notes, white papers, safety manuals, migration guides, reference manuals, datasheets, errata), with revision dates and matching pages |
| `get_layout_guidelines` | The board layout section of a part's own datasheet, word for word: what must sit close to which pin, how to route and ground, the thermal pad |
| `run_sql` | Read-only SQL on the database, for questions the other tools cannot express |
| `compare_pins` | Can part B replace part A on the same footprint: per shared package, only the pins that differ |
| `cross_reference` | TI's public cross-reference and pin-to-pin tables from TI migration guides, for competitor part numbers |
| `check_errata` | Silicon errata for an MSP part (MSPM0 / MSP430) with workaround and page link |
| `get_design_rules` | What a schematic must respect for one part (MSPM0, MSPM33): required external parts, supply range, absolute maximum ratings, IO levels, clock limits, debug pins |
| `get_pins` | Pinout of an MSPM0 or MSPM33 part: every pin of every package with all its functions and mux values |
| `get_coverage` | What this server holds and what it does not, counted from its database at the time of the call |
| `report_gap` | Tell the operator of this server that its data or tools could not answer a question, or that a function is missing |

## Schematic review skill (Claude Code)

[`skills/ti-schematic-review`](skills/ti-schematic-review) reviews an Altium or KiCad schematic, a text netlist, or a schematic PDF against the datasheets of the TI parts on it. In a blind test on three boards it had never seen it found 7.5 of 10 planted mistakes; Claude alone found 5.7. [Method, numbers and limits](https://chipfinder.insightme.org/benchmark).

Included automatically when you install the Claude Code plugin above. Manual install (without the plugin):

```sh
git clone https://github.com/christianreiser/ti-chip-finder
mkdir -p ~/.claude/skills && cp -r ti-chip-finder/skills/ti-schematic-review ~/.claude/skills/
```

Start a new session and ask: `Review the schematic in <folder>` (or `<file.pdf>`). It is a second pair of eyes, not a sign-off. [What is sent where, and all options](skills/ti-schematic-review/README.md).

## Privacy

- Schematic files and PDFs are read locally on your machine; only the tool call arguments (part numbers, packages, pins, search terms) are sent to `https://chipfinder.insightme.org/mcp`.
- The server is run by Christian Reiser (not Texas Instruments) behind Cloudflare. It keeps a 30-day usage log of tool arguments (truncated to 300 chars) and `report_gap` notes to fix missing data; no IP addresses, account data, or answer texts are stored. Never pass net names, designators, component values, or customer/project names to tool calls. Full details: [Who sees what](skills/ti-schematic-review/README.md).

## Limits

- Stock and prices are dated snapshots, not live values.
- Some data outside the MSP families is from April 2024; the `source` field of each result says so.
- Tool arguments are logged: send part numbers and general technical terms only, never schematic content or names.

## About this repository

It holds the install steps and the registry entry (`server.json`) of the hosted server, and the schematic review skill (licence: [PolyForm Shield 1.0.0](skills/ti-schematic-review/LICENSE.md), free to use, also at work). The server is listed in the official MCP Registry as `org.insightme.chipfinder/ti-chip-finder`.

Found a wrong answer or a missing part? Open an issue here, or let your assistant call the `report_gap` tool.

All data comes from public Texas Instruments material. Texas Instruments and the part names are trademarks of their owners.
