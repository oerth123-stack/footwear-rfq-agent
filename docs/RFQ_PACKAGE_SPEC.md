# Handoff spec: rebuild the bid package as an RFQ factories trust

Status: research report from 2026-12-15. **P0 implemented on branch `rfq-package-p0`** (see "P0 status" at the end); P1 and P2 not started. It covers the three files `intake.build_packages` writes today (`cover_letter.md`, `style_specs.md`, `response_workbook.xlsx`). Rebuilding them is outside the current chunk list, so ask Brian before starting. Company-specific details from the report (the agent's own markup, Brian's past employers' templates, the agent's own spec workbook) are left out on purpose; this repo holds sample data only.

Sources named below are public retailer vendor manuals, PLM documentation, ICC Incoterms guidance and footwear practitioner sites. Brand RFQ templates are confidential, so section order and some norms (validity period, size-break upcharge %, overhead %) are inferred. Brian's own past templates and costings would calibrate those better than any public source.

## Summary

A professional footwear bid package is three linked documents, each in a format factories already work in:

1. **RFQ cover letter:** 2–4 pages, PDF on letterhead.
2. **Tech pack per style:** a multi-page PDF with CAD views, or an Excel spec workbook.
3. **Costing workbook:** a locked Excel file with one open-cost tab per style and a side-by-side commercial-terms tab.

**What the app gets right:** the economics. That means per-pair open costing, consumption × price × waste lines, amortized tooling, written mold ownership and no-commitment language.

**What it gets wrong is the packaging:**
- It sends Markdown, which factories never receive.
- The letter comes from an anonymous "sourcing team" and is labelled "RFP" while it asks for a quotation.
- The Incoterm floats between FOB and FCA with no named place.
- The award is on landed cost, but the package never collects the inputs needed to compute it: the HTS code the factory assumed, country of origin, and carton data.
- The style spec covers about 3 of the 12–13 sections a tech pack needs.
- The costing sheet puts commissions inside factory cost and has no FOB total and no MOQ or lead-time block.

## Call it an RFQ, and drop "C-1" as a title

- **RFQ, RFP, RFI:**
  - An RFQ is a price-led award against defined specs.
  - An RFP is a multi-criteria award, such as choosing a full-package partner or agent.
  - An RFI comes earlier and screens capability (Global Sources).
  - Fashion PLM uses the same terms: Infor's supplier-collaboration object is a "request for quotation". It collects a price per cost element, lead time, minimum quantity, delivery term, country of origin and currency against a read-only BOM version (Infor Fashion PLM).
  - The app awards on landed cost, which is a price basis, so the document is an RFQ. The ID should match: RFQ-FW27-01, not RFP-2027-FW-01.
- **"C-1":** no footwear source uses "C-1" for a costing form.
  - The industry says "costing sheet", "cost sheet", "FOB costing" or "cost breakdown" (Shoemakers Academy).
  - PTC FlexPLM types cost sheets by method, such as FOB or CMT.
  - The labor, overhead and profit block is usually called LOP or LOH (Solereview).
  - Keep C-1 as an internal form number, and title the tab "Costing Sheet (FOB Cost Breakdown)".

## The cover letter wraps a contract; it is not a memo

**What it must cover.** A professional RFQ sets out product, specs, quantities, delivery timeline, payment terms, terms and conditions, and a fixed pricing format so quotes can be compared (Global Sources).

**Binding terms come from attachments.** Most are incorporated by reference through documents the factory accepts. Retailer manuals show what those cover:
- **Foot Locker:** the vendor standards manual (VSM) has 12 sections, from purchase orders, labelling, ticketing and carton packaging through compliance chargebacks and international trade.
- **DXL (private label):** FOB terms; Do Not Ship Before / After windows with a 1.0%-a-day chargeback; UCC-128 carton labels; a 5% overage cap per SKU; and a social-audit grade of C or better.
- **Kohl's private-brand footwear:**
  - inspection at AQL 2.5 under ANSI Z1.4, General Inspection Level II;
  - a pre-production meeting and pilot run for every style;
  - a TOP (top-of-production) inspection for new vendors;
  - a final random inspection once goods are 100% produced and at least 80% packed.
- **New-factory onboarding** adds:
  - an NDA;
  - a capability questionnaire (capacity, machinery, subcontracting);
  - compliance test reports;
  - subcontractor disclosure;
  - the brand's code of conduct as a contractual basis (Wave PLM).

**Three things in the current letter are wrong, not just missing:**

- **Incoterm.** Use one rule with a named place.
  - ICC says FOB is for port-to-port sea shipment, and FCA "is the appropriate rule when goods are transported in containers" (ICC Academy).
  - Flexport explains that containers handed to a consolidation warehouse before loading lead to disputes over when risk passes under FOB.
  - Foot Locker still defaults to "FOB Port of Export" (VSM §10).
  - Pick one rule per factory, e.g. "FCA [factory], Agra, Incoterms® 2020" or "FOB Chennai, Incoterms® 2020". If both are allowed, state how they are normalized for the landed-cost comparison.
- **Landed-cost inputs.** The award basis can't be reproduced unless the RFQ does one of two things:
  - states the freight, duty and broker charges the buyer will add; or
  - asks the factory for country of origin, the HTS code it assumed, carton dimensions and pairs per carton.

  Duty runs on FOB: one published sneaker example applies 8.5% duty to FOB on the way to a $17.10 landed cost (Shoemakers Academy).
- **Validity.** The letter sets 90 days and also asks the factory to state a date. Fix: "state validity; minimum 90 days". No published footwear norm was found, so 90 days is a policy choice, not an industry standard.

No source gives a published section order. The order in P1 below is reconstructed from portal and manual evidence. It follows how SAP Ariba builds events: sections, requirements, questions, priced line items and a bidder agreement (SAP Learning).

## The style spec covers about 3 of 13 tech-pack sections

**What a footwear tech pack carries:**
- **Header:** style number, season, last number, outsole code, size run, sample size and revision. Shoemakers Academy calls the last, outsole code and size run "the basic information that pattern makers will need". The first sample is made at sample size (Techpacker).
- **CAD views:** lateral, medial, heel, tongue, vamp, outsole side and bottom, plus a sole cross-section and color maps. Kohl's requires front, back and detail images.
- **Component BOM:** material, supplier, article code, thickness and color, e.g. "1.2–1.4 mm low-nap suede leather". Upper parts run front to back; outsole lines carry rubber hardness and specific gravity.
- **Colorway chart.**
- **Construction:** cemented, strobel or molded. Kohl's keeps a dedicated Construction tab.
- **Points of measure (POMs) with tolerances:** heel height, sole length, opening, shoe height.
- **Branding placement.**
- **Labels.**
- **Packaging.**
- **Testing and restricted substances (RSL).**
- **Sample request.**
- **Revision log.**

**Legal requirements for US-bound goods:**
- Country of origin is the only mandatory US footwear label (AAFA).
- The FTC Leather Guides require disclosing non-leather that looks like leather. They treat footwear as three parts: upper, lining and sock, and outersole (16 CFR 24.2).
- EU sales need a three-part material label.
- The current chemistry reference is AFIRM RSL v10 (2025), which updated PFAS, bisphenols and heavy metals.

**Sampling (Kohl's):**
- Stages run Proto → Development → Confirmation (in exact production materials) → TOP.
- Base sizes are Women's 6B and Men's 9D; extremes are 8B/10B and 11D/13D.
- A sample tag carries last number, outsole mold number, construction, country of origin and iteration.

**The app's Markdown bullets are an RFQ brief, not a tech pack:**
- Gender, size range, colorways, quantities and size run are real quote inputs.
- Everything else falls short:
  - "Nappa leather" gives no thickness, finish or supplier.
  - "Rubber outsole, stacked heel" gives no heel height, mold code or hardness.
  - "Black, nude" gives no color standard per part.
  - Trims have no width or placement.
  - Construction is offered as a menu instead of one method per style.
  - There are no images, labels, packaging, RSL or sample request.

**Quote-grade versus sample-grade.** To quote comparably, a factory needs a quote-grade minimum. These items drive most of the swing in FOB, and packaging and labels are cost lines in their own right:
- a reference image;
- one construction;
- heel height and sole type (stock or custom mold);
- leather type and thickness;
- lining and sock material;
- sized trims;
- packaging and labelling basics.

Supplier article numbers, Pantone/TCX color standards, full POM tables and logo artwork can follow at sampling.

## The costing workbook is close, but commissions and totals are misplaced

**What already matches practice.** The open-cost layout follows practitioner structure: component rows, consumption × unit price × (1 + cutting loss), labor, overhead and profit, and tooling per pair.
- **Reference line:** a suede toe cap at $1.25/sq ft × 0.95 sq ft × 10% waste ≈ $0.82/pair.
- **Cutting loss:** under 5% for mesh, up to 20% for fine leather.
- **One sneaker cost split:** upper 34%, leather 16%, LOP 27%, outsole 14%, packing 6%, mold amortization 3%.
- **Factory profit:** about 7–10% of factory cost.
- **FOB basis:** priced at one reference size, not per size (Solereview).

**Four things need to change:**

1. **Commissions don't belong in the factory's cost block.**
   - Buying-agent commissions are paid separately and are not dutiable.
   - Selling-agent commissions are dutiable and must sit inside the merchandise price (Foot Locker VSM §10).
   - A commissions line on the factory sheet risks double counting, inflates the dutiable value or exposes the agent's fee.
   - Any agent markup belongs on a summary for the brand, never on the factory's open-cost tab.
2. **Add a totals block:** material, labor, overhead, profit and tooling subtotals; then FOB per pair at the base size, upcharges for larger sizes, and FOB at MOQ versus at target volume.
3. **Let tooling be billed directly.**
   - Under about 5,000 pairs, brands are usually billed directly for lasts and cutting dies instead of amortizing them.
   - Die sets run about $3,000–5,000 per size.
   - Each tooling row needs total cost, an amortized-or-billed flag, the amortization volume and the owner.
4. **Add the header fields that make bids comparable:**
   - last number;
   - outsole/mold number (open or private);
   - construction;
   - base size;
   - sample stage;
   - FX rate and date;
   - Incoterm with named place;
   - country of origin;
   - quote version.

   Leather lines also need a grade/selection column and a cutting-yield column, because that is where factories diverge most.

**Commercial terms get their own tab.** The brand sets a target FOB, the factory reports cost from material use and labor, and the two iterate. A brand that misses the factory's MOQ may see the style dropped (Solereview). Skechers runs this through Centric PLM, setting a standard cost per product to evaluate quotes.
- Without a portal, the equivalent is a "Quote Summary / Terms" tab, one row per style. It holds:
  - MOQ per style, color and material, with surcharge tiers;
  - sample and production lead times;
  - monthly capacity;
  - payment terms;
  - validity;
  - Incoterm and place;
  - tooling;
  - the HTS code assumed;
  - factory identity and audit status.
- Footwear MOQs commonly run 500–1,000 pairs per style and color. A new style takes 8–14 weeks from go to goods-ready (NewBuyingAgent).
- The current N/A rule for unused lines is good practice. It is better with the reason written in ("no welt: cement construction"), so a blank isn't read as an omission.

## Prioritized fix list

### P0: before anything goes to a factory

| # | Fix | Applies to |
|---|---|---|
| 1 | Stop emitting Markdown.<br>- Cover letter: PDF (and DOCX) on letterhead.<br>- Tech pack: PDF, or a spec .xlsx.<br>- Costing: stays .xlsx.<br>- Name files `RFQ-ID_Style#_DocType_vN`; zip them with an index PDF for WhatsApp/WeChat delivery. | All three |
| 2 | Rename to RFQ everywhere (ID RFQ-FW27-01). Retitle "C-1" as "Costing Sheet (FOB Cost Breakdown)" and keep C-1 only as a form ID. | Letter, workbook |
| 3 | Replace "From: the buyer, sourcing team" with the issuing legal entity, its address and logo, and a named contact (title, email, phone/WhatsApp). | Letter |
| 4 | One Incoterm rule plus a named place per factory, "Incoterms® 2020". If FOB and FCA are both allowed, state the normalization rule. | Letter, workbook header |
| 5 | Make landed cost reproducible: either state the buyer's freight, duty, broker and inland charges, or require country of origin, the HTS code assumed, carton dimensions and pairs per carton in the response. | Letter, Terms tab |
| 6 | Move commissions out of the factory cost block, to the brand-facing summary or a row below the FOB line. Mark testing as factory-paid or brand-paid. Never show the agent's markup on the factory tab. | Workbook |
| 7 | Add a totals block: subtotals, FOB per pair at base size, size-break upcharges, and FOB at MOQ versus target volume. | Workbook |
| 8 | Change validity to "state validity; minimum N days". | Letter |

### P1: what each file must contain

**Cover letter (PDF, 2–4 pages), in this order:**
1. Letterhead, RFQ ID, season, issue date, version, and "Confidential – for quotation purposes only".
2. The factory's legal name and contact, plus the named issuer.
3. Purpose and scope: season, program, number of styles, US market, channel.
4. Key-dates table:
   - acknowledgement / intent to quote;
   - Q&A cut-off;
   - quote due, with time zone;
   - sample due;
   - award;
   - PO;
   - ex-factory window (Do Not Ship Before / After);
   - in-DC date.
5. Style summary table: style number, description, last, construction, colorways, forecast pairs by color, size range and ratio, target FOB or "none given", sample requested.
6. Attachment index, with versions.
7. Response instructions:
   - one costing tab per style, in a locked workbook;
   - currency USD;
   - quantity breaks (e.g. 50/100/200% of forecast);
   - submission channel and file naming;
   - a single Q&A contact.
8. Required commercial statements:
   - MOQ per style, color and material;
   - lead times and capacity;
   - payment terms, with the buyer's proposal (e.g. T/T 30/70);
   - tooling cost and ownership;
   - country of origin and HTS.
9. Sampling: stage, sizes (e.g. W6B / M9D), pairs, colors, due date, courier account, and whether charges are refunded against bulk.
10. Quality and compliance:
    - AQL 2.5 Z1.4 GIL II;
    - PPM/TOP/FRI (pre-production meeting, top-of-production and final random inspection);
    - RSL (AFIRM v10) and the nominated lab;
    - social audit;
    - labelling (country of origin, FTC leather disclosure);
    - packaging.
11. Terms:
    - no commitment;
    - right to reject or split the award;
    - quoting at the factory's own cost;
    - confidentiality and IP;
    - mold ownership tied to whoever pays;
    - PO terms or the vendor manual govern.
12. Acknowledgement and authorized signatory block.

**Tech pack (PDF per style, or a spec workbook with SPEC SHEET and COMMENTS tabs), pages in order:**
1. Cover/header: style number, factory style number, season, last number, outsole/mold number, construction, size range, base/sample size, widths, revision.
2. CAD views (lateral, medial, heel, top/vamp, outsole bottom and side) with callouts, plus an inspiration photo.
3. Component BOM: component, material, supplier, article number, thickness/grade, finish, color per colorway.
4. Colorway chart, with a color standard per part.
5. Construction: one method, lasting method, stitches per inch, thread, adhesive.
6. POMs with tolerances: heel height, platform, sole length, opening, and shaft height for boots.
7. Branding and logo placement.
8. Labels: country of origin, FTC material disclosure, size/UPC.
9. Packaging: box, tissue, stuffing, carton marks, pairs per carton.
10. Testing/RSL.
11. Sample request.
12. Revision log.

Validation must reject a style that lacks the quote-grade minimum: image, single construction, heel height and sole type, leather type and thickness, lining and sock material, sized trims, and packaging basics.

**Costing workbook (.xlsx, only the input cells unlocked):**
- **Tab 0 "Instructions".**
- **Tab 1 "Quote Summary / Terms"**, one row per style:
  - FOB at base size and size-break upcharges;
  - MOQ and surcharge tiers;
  - sample cost and lead time;
  - production lead time (from PO or from material confirmation);
  - monthly capacity by construction;
  - payment terms;
  - validity, and the material/FX basis it rests on;
  - Incoterm and place;
  - tooling total, ownership and amortization volume;
  - country of origin and the HTS code assumed;
  - carton dimensions and pairs per carton;
  - factory name, address, audit status and signatory.
- **Tabs 2..n "Costing Sheet – [Style#]"**, each in three parts:
  - **Header:** the expanded field set above.
  - **Body, by section:**
    - upper by component: unit, gross consumption, cutting loss %, unit price, $/pair, leather grade, yield;
    - lining, sock, foams, reinforcements, toe puff and counter;
    - trims, hardware and logos;
    - bottom: outsole (by pair or by grams), midsole, insole board, footbed, shank, heel, top-piece, welt, adhesives and finishing chemicals;
    - packaging: box, tissue, stuffing, silica, labels, carton ÷ pairs;
    - labor: minutes × rate or $/pair per operation, or a single LOP line;
    - overhead and profit %, with the base stated;
    - tooling rows, each flagged amortized or billed.
  - **Totals block** at the bottom. Rows below the FOB line hold sample charges, one-time tooling and testing.
- **A final hidden or brand-only tab** holds landed cost and the agent's marked-up price.

### P2: refinements

- A factory capability questionnaire and an NDA as attachments for new vendors.
- A declared preference or tariff status per origin (USMCA for Mexico, etc.).
- N/A-with-reason dropdowns.
- A Kohl's-style sample-tag spec.
- A quote-comparison view that ingests returned workbooks and normalizes FOB/FCA to landed cost.

## Conclusion

The current package puts the effort where factories look least:
- The prose letter, which factories scrutinize least, is long.
- The spec and the cost sheet, which they work from, are the thinnest or carry the riskiest errors.

A factory judges how serious a buyer is from identity, a fixed named Incoterm, a dated timeline and a locked template. It prices from leather thickness, sole tooling and construction.

Two P0 items are not cosmetic:
- **Incoterm and landed-cost inputs:** without them the agent can't compare bids on its own stated basis.
- **Commission placement:** as it stands, it could inflate the dutiable value or expose the agent's fee.

The field lists are well grounded in retailer manuals and PLM fields. The open uncertainty is section order and a few norms (validity period, size-break upcharge %, overhead %).

## P0 status (branch `rfq-package-p0`)

| # | State | What the package does now |
|---|---|---|
| 1 | Done, except DOCX and real letterhead | Cover letter, one spec per style and an index are PDFs (the repo's own text-only PDF writer, no new dependency); costing stays .xlsx; files are named `RFQ-ID_Part_DocType_vN`; a zip per factory holds them all. No Markdown goes to factories. DOCX and a typeset letterhead with a logo need a library: ask before adding one. |
| 2 | Done for documents; internal ID deferred | Letter, specs and workbook say RFQ (`RFQ-2027-FW-01`); the sheet is "Costing Sheet (FOB Cost Breakdown)", form C-1 only in the header. The internal `rfp_id`, `out/RFP-…` folders, quote refs and the app keep RFP-; renaming them is P1 (it touches saved reads and the demo state). |
| 3 | Done (invented sample issuer) | Named entity, address, contact, role, email and phone (`intake.ISSUER`). |
| 4 | Done | One Incoterms 2020 rule with a named place per factory: FOB at its port, FCA at the factory for the overland MX factory. The letter explains that the buyer lands every quote from that place. |
| 5 | Done | The letter states the buyer's adders (freight, insurance, duty on FOB, tariffs, MPF, HMF from its own table) and requires country of origin, HTS assumed, carton dimensions and pairs per carton; the workbook has rows for them. |
| 6 | Done | No commissions line on the factory sheet; a note says none may be included. Testing must state factory-paid or buyer-paid; sample charges, billed tooling and buyer-paid testing sit below the FOB line. The reader and engine still accept a commissions line on returned quotes. |
| 7 | Done | Totals block: subtotals, FOB per pair at the base size (women's 6, men's 9, else middle size), larger-size upcharge, FOB at the factory's MOQ, FOB at the order quantity. |
| 8 | Done | "State validity; minimum 90 days from the quote due date" in letter and workbook. |

## Review fixes (branch `rfq-package-p1`)

| Review point | Now |
|---|---|
| Typewriter-style PDFs | Typeset with reportlab: letterhead with an issuer mark, ruled tables, Helvetica, page footer. Invented sample issuer, not a real brand. |
| Questions due the same day as quotes | Questions close 7 days before quotes are due; answers go to every invited factory, asker not named, 4 days before. |
| Spec with no picture | Reference image per style (`data/reference_images/`, AI-generated sample images), upper thickness and heel height in the materials table; "Target FOB" shows only when the buyer sets one. |
| Workbook open to overwrite | Every sheet is protected (no password: stops accidents); yellow cells are the factory's; title row frozen; conditions answered once on a Quote Summary tab, whose FOB column links to each Costing Sheet; no "form C-1" on the factory's view. |
| Port shown as the factory's address | Factories carry their own (invented) address; the port of loading is stated separately with the delivery term. |
| No sample request | Section 7: one pair per style at the base size in the first colorway, due 4 days after quotes; the factory pays the sample cost (credited against bulk if awarded), the buyer pays the courier. |
