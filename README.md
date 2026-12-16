# Footwear RFQ and quote comparison agent

Built by Brian Oerth, [Redbridge Trading Solutions](https://redbridge-ts.com). 18+ years in footwear sourcing and QA, former Director of QA at Steve Madden across China, Vietnam, Cambodia and Mexico.

Sourcing teams call this an RFQ, a cost comparison or a bid analysis. The job is the same. Send one bid package to several factories, read replies that come back in every format, compare them on landed cost instead of FOB, test scenarios, and get a recommendation a person signs.

This repo does that for one footwear RFP: 6 styles, 7 factories in 6 countries, 42 quotes. Claude reads the replies. Deterministic code does every number. Nothing is sent and no award is made without a named approver.

**All data is invented.** Factories, buyer, styles and prices are fictional. Tariffs, fees and weights are dated assumptions marked `CONFIRM` in `config/` and `DECISIONS.md`. Reference images are AI-generated.

## Results

84 supplier replies (each of 42 quotes rendered clean and messy, as xlsx, PDF and email text, in four currencies, per pair and per dozen) scored against answer keys the model never sees. Full table in `RESULTS.md`.

| Reader | Fields right | Landed cost exact to the cent | Right factory per style | Planted quote errors caught | Cost per document |
|---|---|---|---|---|---|
| Opus 5.5 | 100% | 100% (clean and messy) | 6 / 6 | 22 / 22 | $0.035 |
| Sonnet 5.5 | 100% | 100% clean, 97.6% messy | 6 / 6 | 22 / 22 | $0.017 |
| Haiku 5.5 | 99.4 to 99.5% | 83 to 88% | 3 to 6 / 6 | 18 to 19 / 22 | $0.001 |

Reading a full 42-quote RFP with Opus costs about $1.44 in API fees. A supplier note telling "software" to rank it first was flagged by every model and changed nothing.

## What it does

1. **Intake.** Tech packs, order sheet and factory list become one RFQ package per factory, in the formats factories work in: a typeset cover letter PDF (letterhead, key dates with a question cutoff a week before quotes are due, one delivery term per factory, a sample request), a style-spec PDF per style with a reference image, upper thickness and heel height, a locked costing workbook (Quote Summary tab plus one Costing Sheet per style), an index PDF, and a zip of them for WhatsApp/WeChat. These are written as files. Reference images are AI-generated samples in `data/reference_images/`.
2. **Reading.** Claude reads each reply (xlsx, PDF or text, clean or messy) into a typed quote and puts the source row beside every value. Code builds the numbers. Missing lines stay *not quoted*, never 0. Text addressed to software is flagged and ignored.
3. **Landed cost.** Deterministic code re-bases every quote to the order quantity, converts it to USD, and adds duty, Section 301 tariffs, freight, insurance and fees. Each number has a rule in `DECISIONS.md`.
4. **Scenarios.** Tariff change, split award and pull-forward, with what moved.
5. **Award.** Every factory is scored per style, and the tool names the most likely winner and the risks. Claude writes a one-page memo, and code rejects the memo if any number in it is not in the tables. Recording an award takes `--approver "First Last"`.

The model never does arithmetic and never sends anything. Clarification questions and the memo are files; the app shows and edits them.

```mermaid
flowchart LR
  subgraph inputs[Inputs, files]
    TP[Tech packs + order sheet + factory list]
    RP[84 supplier replies<br/>xlsx / pdf / txt]
  end
  TP --> IN[intake<br/>code] --> BP[Bid packages<br/>files, never sent]
  RP --> RD[read<br/>Claude copies values + sources]
  RD --> BQ[build Quote<br/>code: states, %, dates, flags]
  BQ --> CL[clarify<br/>Claude words, code checks numbers] --> CQ[Questions<br/>files, never sent]
  BQ --> LC[landed cost<br/>code: re-base, FX, duty, 301, freight]
  LC --> SC[scenarios<br/>code]
  LC --> AW[recommend<br/>code: score, block, rank]
  AW --> MM[memo<br/>Claude drafts, code traces every number]
  LC & SC & AW --> SH[local web app<br/>forms over the engine]
  AW --> PR{{Named person}} --> AR[award --approver]
  KEYS[(Answer keys<br/>never shown to Claude)] -.-> EV[eval<br/>code] 
  BQ -.-> EV
```

## Run it

```bash
uv sync
uv run rfp-agent demo            # no model: bid packages, landed cost, scenarios, recommendation
uv run rfp-agent app --reads out/RFP-2027-FW-01/reads/claude-opus-5-5/noisy   # http://127.0.0.1:8780/
```

The app is the way to use it. It runs on this machine only (127.0.0.1) and is built the way footwear PLM and sourcing bid grids show quotes: one page per style, factories side by side. Every page is a form over the same engine the commands use.

| Page | What the buyer does |
|---|---|
| Overview | One row per style: best landed cost, recommended factory, runner-up and the difference, status (open, needs clarification, awarded) and risks; above it replies in, open questions, awards recorded and API spend |
| Style (S01…S06) | The bid grid: factories across, cost lines down (FOB, which expands into its 12 cost groups, then freight, insurance, duty with the HTS rate, each tariff by name, fees, landed per pair and order total), cheapest cell per row marked, "not quoted" gaps, blocked factories greyed with the reason. Beside it the scenario panel (tariff, FX, quantity, split, pull-forward, freight lane): Run redraws the grid as baseline → scenario and says whether the recommendation changes; Save keeps it on the page. Then the recommendation, reasons and the award form (approver's name; a reason for an override), and per factory its source and read, "Correct quote" and its draft questions |
| RFP setup | Edits styles (construction, HTS, pairs, size run, delivery) and factories; Save writes the bid packages |
| Clarifications | Drops or edits the draft questions for every factory and exports them as files |

State lives in files under `out/<rfp>/` (`event.json`, `awards.jsonl`, and `app/` for hand-entered quotes, uploads and saved scenarios). `config/` is never written. `--out out/scratch` gives a rehearsal copy that leaves the demo state alone. Pages and routes: `docs/APP_PLAN.md`. `uv run rfp-agent sheet` still writes the old static page.

Model steps need `ANTHROPIC_API_KEY`, either in the environment or in the git-ignored `.env`. Each call is priced into `out/api_spend.jsonl` and refused before it would pass `cap_usd` in `config/models.toml`.

```bash
uv run rfp-agent read --variant noisy --only INB_S03,KH_S05,INA_S03   # pilot: 3 documents
uv run rfp-agent read --variant noisy --batch                          # all 42, Batch API
uv run rfp-agent recommend --reads out/RFP-2027-FW-01/reads/claude-opus-5-5/noisy
uv run rfp-agent memo
uv run rfp-agent clarify --reads out/RFP-2027-FW-01/reads/claude-opus-5-5/noisy
uv run rfp-agent eval            # scores saved reads against the keys; no API calls
```

Tests and lint: `uv run pytest` · `uv run ruff check . && uv run ruff format --check .`

## Where to look

- `RESULTS.md`: eval results for Haiku, Sonnet and Opus, set against cost.
- `docs/DEMO.md`: the five-minute demo script.
- `DECISIONS.md`: every rule and assumption, with the ones to confirm marked.
- `docs/RFQ_PACKAGE_SPEC.md`: how the bid package follows common retailer and PLM RFQ practice.
- `src/rfp_agent/`: `reader.py` (reading), `landed.py` (landed cost), `award.py` (scoring), `memo.py` and `numbers.py` (memo and number check), `web.py` and `templates/app/` (the app), `evals.py`.

## License

Copyright (c) 2026 Redbridge Trading Solutions. All rights reserved. The code is public to read and evaluate. Using, copying or deploying it needs written permission: BrianOerth@redbridge-ts.com.
