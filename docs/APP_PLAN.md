# Local web app: pages and routes

`uv run rfp-agent app [--port 8780] [--reads DIR] [--out out] [--src data/sample]` serves on 127.0.0.1 only. Stdlib `wsgiref` + Jinja2 (autoescaped), plain forms, server-side rendering, no new dependencies. Every number on every page comes from the engine functions; `web.py` only parses forms, calls the engine and renders.

## State (files under `out/<rfp>/`, existing formats reused)

| What | File | Written by |
|---|---|---|
| RFP (header, styles, order, factories) | `event.json` (the `RfpEvent` JSON `intake` already writes) | Setup page → `intake.build_packages` |
| Quotes | `--reads` folder (Claude's reads) overlaid by `app/quotes/<QID>.json` | Style page → Correct quote / Enter by hand, or upload → `reader.read_all` |
| Uploaded replies | `app/uploads/<FID>_<SID>.<ext>` | Style page upload |
| Saved scenarios | `app/scenarios.json` (each with its form, so it can be shown again) | Style page scenario panel |
| Awards | `awards.jsonl` | Style page award form → `award.record_award` |
| Clarification exports | `clarifications/export/<FID>.md` | Clarifications page (files only) |
| API spend | `out/api_spend.jsonl` (ledger from `config/models.toml`) | `llm.Ledger` |

`app/quotes/*.json` uses the reads record format (`{"quote_id", "quote", "reader_flags", ...}`) so `reader.load_reads` loads it. `config/` is never written: assumption edits apply to a `Config.model_copy` for one request.

## Routes

| Route | Method | Page | Engine calls |
|---|---|---|---|
| `/` | GET | Overview: status strip (replies in, open clarification questions, awards recorded, API spend vs cap); per style pairs, delivery, best landed/pair, recommended factory, runner-up and difference, status, risks | `compare_all`, `recommend`, `clarify.gaps`, `Ledger.spent` |
| `/setup` | GET, POST | RFP setup: header, styles (construction, HTS, quantity, size run, delivery), factories; add a style or factory; Save writes bid packages | `RfpEvent` validation, `build_packages` |
| `/style/<SID>` | GET | Style page: bid grid (factories across; FOB expandable into the 12 cost groups, freight, insurance, duty + HTS rate, each tariff, MPF, HMF, landed/pair, order total; cheapest per row; not-quoted gaps; blocked factories greyed with reason; flags), scenario panel, saved scenarios for the style, recommendation and award form, per-factory links and questions, upload | `compare_all`, `recommend`, `clarify.gaps` |
| `/style/<SID>` | POST | `action=run` / `save`: one scenario (`kind` = tariff_change, fx_move, volume_change, split_award, pull_forward, freight_lane) → the grid redrawn baseline → scenario, award scoring rerun for config scenarios; `action=delete`; `action=award` | `scenarios.*`, `compare_all` on a `cfg.model_copy`, `recommend`, `record_award` |
| `/quotes/<QID>` | GET | Quote detail: C-1 lines with the reader's source rows, flags, conditions | `cost`, saved read record |
| `/quotes/<QID>/edit`, `/quotes/new` | GET, POST | Hand entry: C-1 line fields (blank = not quoted, `n/a` = not applicable) and conditions | `Quote.model_validate` → saved; the engine reprices it |
| `/quotes/upload` | POST | Upload one or many replies (overview, or a style page) → parked in `app/uploads/pending/`, each matched to a factory and style (guessed from the file name), estimated cost and cap, Confirm button | `Ledger.guard` |
| `/quotes/upload/confirm` | POST | Matches checked (both picked, no pair twice, under the cap) → filed as `app/uploads/<FID>_<SID>.<ext>`, Claude reads them (one call each) | `reader.read_all` |
| `/setup/order`, `/setup/order-sheet.xlsx` | POST, GET | Replace the order lines from an uploaded order sheet; download the sample sheet as a template | `read_order_sheet`, `build_packages` |
| `/quotes`, `/scenarios`, `/scenarios/saved`, `/award`, `/compare?style=` | GET | Old step-by-step pages: redirect to the overview, or `/compare?style=S01` to `/style/S01` | — |
| `/clarifications` | GET, POST | Per factory the questions (Claude's saved draft where it matches a gap, else the template); tick to drop, edit, Export → files | `clarify.gaps`, `clarify.template` |

## Rules carried over

Buyer never named; sample data only; the model never does arithmetic; nothing sends (export writes files, there is no send button); a person makes the award (approver name typed; reason required for a non-recommended factory, enforced by `record_award`); supplier text is escaped data; one model call only after a confirm click, guarded by the $10 ledger cap.

## Tests

`tests/test_web.py` drives the WSGI app in-process: every page returns 200, form parsing (quote entry, setup, scenarios), validation errors re-render with 400, award refused without an approver or without a reason, upload estimate shown and nothing read before confirm.
