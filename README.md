# TI Chip Finder

An independent MCP server that connects AI assistants (Claude, ChatGPT, Cursor, GitHub Copilot) to Texas Instruments part data and datasheets. Ask in plain language; answers from datasheets cite the document and page.

- **Website:** https://chipfinder.insightme.org/
- **Endpoint:** `https://chipfinder.insightme.org/mcp` (Streamable HTTP)
- **Access:** no sign-in, no key, read-only, free during the pilot
- **Deepest coverage:** MSP microcontrollers (MSPM0, MSPM33, MSP430)

Not affiliated with or endorsed by Texas Instruments.

## Install

**Claude Code**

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
| `search_datasheets` | Page-level full-text search of indexed datasheets; returns doc, page, url, snippet and the parts each document covers |
| `view_datasheet_page` | Image of one datasheet page, for plots, timing diagrams, pinout drawings and block diagrams |
| `read_datasheet` | Full text of 1-4 consecutive pages of a document, with the parts the document covers |
| `get_layout_guidelines` | The board layout section of a part's own datasheet, word for word: what must sit close to which pin, how to route and ground, the thermal pad |
| `run_sql` | Read-only SQL on the database, for questions the other tools cannot express |
| `cross_reference` | TI's public cross-reference and pin-to-pin tables from TI migration guides, for competitor part numbers |
| `check_errata` | Silicon errata for an MSP part (MSPM0 / MSP430) with workaround and page link |
| `get_design_rules` | What a schematic must respect for one part (MSPM0, MSPM33): required external parts, supply range, absolute maximum ratings, IO levels, clock limits, debug pins |
| `get_pins` | Pinout of an MSPM0 or MSPM33 part: every pin of every package with all its functions and mux values |
| `get_coverage` | What this server holds and what it does not, counted from its database at the time of the call |
| `report_gap` | Tell the operator of this server that its data or tools could not answer a question, or that a function is missing |

## Limits

- Stock and prices are dated snapshots, not live values.
- Some data outside the MSP families is from April 2024; the `source` field of each result says so.
- Tool arguments are logged: send part numbers and general technical terms only, never schematic content or names.

## About this repository

It holds the install steps and the registry entry (`server.json`) of the hosted server. The server is listed in the official MCP Registry as `org.insightme.chipfinder/ti-chip-finder`.

Found a wrong answer or a missing part? Open an issue here, or let your assistant call the `report_gap` tool.

All data comes from public Texas Instruments material. Texas Instruments and the part names are trademarks of their owners.
