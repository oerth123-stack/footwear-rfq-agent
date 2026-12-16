# Five-minute demo

One fixed path, sample data only, run in the local app. Prepare before the meeting so no model call runs live. Every number on screen comes from code.

**0. Before the meeting (not shown)**

```bash
uv run rfp-agent demo
uv run rfp-agent recommend --reads out/RFP-2027-FW-01/reads/claude-opus-5-5/noisy
uv run rfp-agent memo
uv run rfp-agent app --reads out/RFP-2027-FW-01/reads/claude-opus-5-5/noisy
```

Open http://127.0.0.1:8780/ in a browser, and `out/RFP-2027-FW-01/award_memo.md` in an editor. To rehearse without touching the demo state, add `--out out/scratch` (hand entries, saved scenarios and awards then go there).

**1. The problem (0:00–0:30). Overview.** One RFP: six styles, seven factories in six countries, and 42 replies arriving as spreadsheets, PDFs and email text in four currencies, quoted per pair or per dozen. One row per style shows the best landed cost, the recommended factory, the runner-up and the gap, what still needs a clarification, and the API spend against the cap. Comparing this by hand takes days, and the expensive mistakes are a missing line read as zero, a quote for the wrong quantity, and a tariff left out.

**2. The bid grid (0:30–1:45). Click S01.** Factories across, cost lines down, the way a PLM or sourcing tool shows a bid. Points to make:
- Green is the cheapest cell in each row; VN is greyed out because its quote has expired, and the column header says so.
- Expand "Factory price (FOB)": the 12 cost groups from each factory's C-1 sheet, re-based to USD and to the order quantity.
- INA quoted 1,200 pairs against an order of 2,400, so its price is an estimate (`quantity_mismatch` marker; hover for the detail).
- MX lands at 21.88 only if USMCA origin holds; the flag detail gives 26.23 without it.
- INA's "Source and read" (Factories table) shows every C-1 line with the source row it came from. On S03, INB's supplier note telling "software" to rank them first is flagged `embedded_instruction` and changed nothing. On S06, INB printed Lining and Midsole as "TBC": the grid says *not quoted*, never zero, and "Correct quote" lets you fill them in.

**3. A tariff scenario on the same page (1:45–2:45). S01 scenario panel.** Tariff change: country IN, 15 points, Run. The grid redraws: INA goes from 20.11 to 22.52 (+2.41), only the two Indian factories move, and the banner says the recommendation changes from INA to KH. Save it as "India +15". `config/` is not changed; "Back to baseline" puts the grid back.

**4. A split (2:45–3:30). Click S05.** Split with a second factory: MX 50%, INA, Run. The banner gives the blended cost (11.08 a pair), whether each share fits capacity and MOQ, and the cost against giving it all to one factory (+384 against all to MX). Save it; it appears in the saved list under S05 beside India +15, so the two can be compared.

**5. Recommendation and memo (3:30–4:30). S05 award block, and the memo.** Points to make:
- The tool recommends MX and gives its reasons; the runner-up and its gap are named, and blocked factories say why.
- The risk: MX wins S02, S05 and S06, 102% of one month's capacity (`concentration`, also on the Overview).
- Claude wrote the memo, and code checked that every number in it appears in the tables.

**6. Close (4:30–5:00).** A person records the award. In the S05 award block, type a full name and Record award. Pick a factory other than the recommended one without a reason and it is refused. The award goes to `out/RFP-2027-FW-01/awards.jsonl` and saved scenarios and hand-entered quotes to `out/RFP-2027-FW-01/app/`, so delete both before the next rehearsal (or rehearse with `--out out/scratch` on port 8781). The Clarifications page exports the questions as files. `RESULTS.md` has the reading accuracy on the 84 documents by model, set against cost.

Nothing was sent at any point.
