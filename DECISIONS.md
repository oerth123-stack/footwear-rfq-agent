# Decisions log

Each entry: who decided, and whether Fable has reviewed it.

## Checkpoint 1 — forms vs handoff, cell states (Opus call, 2026-12-15; Fable to review after chunk 1)

Source forms: the author's own Open Cost Breakdown (C-1) and Quote Comparison (C-2) forms, read in place and not included in this repo.
All 34 line labels and the 8 quote conditions are taken verbatim from C-1; no label is guessed.

1. **Three cell states.** Every quoted input is a `Cell` with `state` in {`quoted`, `not_quoted`, `not_applicable`}.
   A value exists only when `quoted`; a real zero is `quoted` with value 0. The C-1 Excel formula reads a blank waste
   as 0, which collapses the states; the engine does not copy that.
   - A line's state comes from its inputs: all `not_applicable` → line is N/A (e.g. laces on a slip-on); any
     `not_quoted` → line is not quoted; mixing N/A with quoted inputs is rejected.
   - A material line with a blank waste is **not quoted**, not "waste 0" ("do not fill in what they meant", C-1).
   - Labor has no waste input; it displays as N/A.
2. **Validated column.** Blank validated = same as quoted (difference 0). C-1 sums a blank as 0; the engine doesn't.
   Overhead, profit and commission are recomputed in the validated column from validated bases
   (reviewer may override the rate), so correcting a material line moves overhead and profit too.
3. **Percentage bases**, from the C-1 formulas:
   - Overhead: % on upper + bottom + labor (packaging excluded).
   - Profit: % on upper + bottom + packaging + labor + overhead (mold, testing, commission excluded).
   - Commission: % on all other lines. **# CONFIRM with owner** — C-1 says only "named party + %".
   - Each % line records the base the factory *stated*. Stated base containing the line itself or a line computed
     after it (overhead → profit → commission) = **double-dip**. Any other difference = **basis differs**.
     No stated base = **basis not stated**.
   - If the factory gives an amount, that is the quoted cost; otherwise quoted = rate × standard base.
4. **Mold.** Holds mold cost and amortization volume (C-1 takes only the result); cost = mold cost ÷ volume.
   A quoted zero mold cost is zero whatever the volume. Volume ≠ the quote-conditions volume → flag.
5. **Incomplete FOB.** Final only when all 8 conditions are present **and** no line is not quoted
   (the handoff names only conditions; C-1 says a quote missing any line goes back). Otherwise shown muted with counts.
6. **Price unit.** A breakdown holds values as quoted, with `pairs_per_price_unit` 1 or 12 (per-dozen quotes).
   Conversion to per pair, US dollars, order quantity and size run is chunk 4's re-base — never done by the model.
7. **C-2 layout.** Factory columns follow the factory list (C-2 has 3; the demo has 4).
   C-2's "Beyond the price" block (100-pt factory score, construction experience, payment setup) is not scored —
   logged as out of scope.
8. **Delivery date** on an order line = required in-warehouse date in the US. Transit time by origin comes in chunk 4.
9. **Money** is `Decimal` at full precision; rounding to the cent (half-up) happens only for display and comparison.

### Fable review of checkpoint 1 and chunk 1 (Fable subagent, 2026-12-15) — applied

Verdicts: keep 1, 4, 5, 7, 8, 9; decision 3's bases confirmed against C-1 cells G57/G58. Changes made:
- **1 tightened:** not applicable is the buyer's call. `TechPack.not_applicable_lines`; `cost(quote, tech_pack)` flags
  `na_on_required_line` and `quoted_on_na_line`.
- **2 tightened:** a validated value is allowed only on a quoted line, for all five line types.
- **3 changed:** when the factory prints an amount, quoted = rate × C-1 base if that rounds half-up to the printed
  amount (it only rounded its own formula); otherwise quoted = the printed amount. An amount with no % is quoted and
  flagged `rate_not_stated`. A double-dip with no amount says so in the flag. No basis flags on a 0 % line.
  A commission above zero with no named party is flagged.
- **6 tightened:** every line cost is per price unit, mold included (mold = cost ÷ volume × pairs per price unit).
- Bounds: no negative inputs; waste and % rates are fractions in [0, 1) (catches 8 written for 8 %).
- `ComparisonValues.incomplete` names each value that is, or whose % base contains, a not-quoted line.
- Blank or half-stated conditions (currency with no exchange basis, incoterm with no port) count as missing.
- New fields: `Quote.quoted_moq_pairs`, `quoted_lead_time_days`, `stated_fob` (flag `total_mismatch` when
  cents(quoted FOB) ≠ stated); `RfpEvent.decision_date` (as-of date; never `date.today()`).
- Sets serialise sorted, so JSON is byte-identical across hash seeds (tested in subprocesses).
- Mutation check: 30 deliberate bugs in costing.py; 29 now fail the tests. The survivor was dead code and was removed.

## Checkpoint 2 — non-circular answer keys (Fable subagent, 2026-12-15)

1. **Independent path:** `rfp_agent/sample/worksheet.py` computes each key's expected numbers from the key's plain
   dict with `fractions.Fraction`, cell by cell as C-1 does (G12..G63, H12..H63, formula and cell in a comment),
   applying the documented deviations written independently. The generator writes `expected` from the worksheet only.
2. **Import wall:** an AST test asserts nothing under `rfp_agent/sample/` imports `rfp_agent.costing` (or later engine
   modules) and `costing.py` imports nothing from `sample/`. The generator never calls the engine.
3. **Four hand-worked quotes, one per factory,** typed as literals with the paper working in the docstring:
   H1 Vietnam USD per pair, fault-free, commission N/A · H2 India A, INR, per dozen, fault-free, commission with party
   · H3 Portugal EUR, profit double-dip with stated amount + mold volume mismatch · H4 India B (new factory), two
   missing lines + one missing condition. Asserted against both the key file and `cost()`. If a literal and the
   engine disagree, stop for Fable; never edit the literal to match.
4. **Metamorphic tests:** H2 per dozen = 12 × the same quote per pair; +1.00 on Inner box leaves overhead and moves
   profit by exactly the profit rate; doubling every material price doubles the three material subtotals.
5. **Committed keys:** `data/sample/keys/<factory>_<style>.json`; a test regenerates into tmp and compares bytes under
   two PYTHONHASHSEED values. Per-quote RNG = `random.Random(sha256(f"{seed}:{factory}:{style}"))`.
6. **Key shape:** seed, `quote` (what a perfect reader extracts), `expected` (per line, subtotals, FOB, final flag,
   missing lists, 12 values + incomplete), `faults`, `documents` [{path, format, variant clean|noisy, sha256}].
7. **Faults from a static plan table** (`sample/fault_plan.py`), record {code, target, sent, truth, detected_by,
   expected_flag}. ≤ 2 faults per quote; each type on ≥ 2 quotes except embedded_instruction (exactly 1); ≥ 10
   quotes fault-free; H1 and H2 fault-free. Noise changes format and layout, never a value or a fact.
8. **Scoring both ways:** emitted (flag, line) set must equal the expected set for faults whose stage exists;
   fault-free quotes raise zero flags. So the generator always states % bases, an explicit commission, all 8
   conditions and waste on every material line.
9. **No rounding at C-1 level:** inputs on a printable grid (consumption ≤ 3 dp, waste whole %, price 2 dp, minutes
   1 dp, rate/min 4 dp, % to 0.1 point; mold a multiple of 100 over a volume in {2000, 2500, 4000, 5000, 8000, 10000,
   20000, 25000}). Engine vs key is exact `==`.
10. **Printed amounts are cents half-up of the exact value;** the total is cents of the exact sum.
11. **USD comparison rounding (chunk 4, confirm at checkpoint 3):** exact re-base, multiply first and divide once;
    each of the 12 values rounded half-up to cents USD per pair; comparison FOB = sum of the rounded 12 (C-2 C23);
    each landed component rounded to cents per pair, duty on the rounded FOB; per style = per pair × quantity.
    Chunk 4 writes `expected_usd` via the worksheet, never via the landed-cost code.
- Limit: worksheet and engine share an author, so a shared misreading of the form is caught only by the hand-worked
  quotes and Fable review. Optional: Brian types H1 into a scratch copy of C-1 in Excel and reads G63.

## Scope change — factory countries (Brian, 2026-12-15)

Brian asked to add China, Cambodia and Mexico (Vietnam was already in). The RFP now has 7 invented factories:
VN, India A, India B (new factory), PT, CN, KH, MX → 42 quotes, 84 documents (the handoff said 4 / 24 / 48).
- CN and KH quote USD; MX quotes MXN (added to the currency list) on **FCA León** with truck to Laredo, not FOB
  a port — chunk 4 needs truck freight for MX and per-country additional tariffs for CN, KH and MX.
- Faults added: CN_S04 double-dip, KH_S05 missing line, MX_S03 expired validity + missing mold ownership.
- Hand-worked quotes H1–H4 are unchanged (per-quote seeded randomness).

## Checkpoint 3 — duty, re-basing, landed cost (Fable, 2026-12-15)

Fable's full rules, applied in chunk 4. Everything marked CONFIRM goes on Brian's list.
Sources: USITC chapter-64 export (https://hts.usitc.gov/reststop/exportList?from=6401&to=6406&format=JSON&styles=false,
pulled 2026-12-15, committed under `data/hts/`); additional tariffs and fees in `docs/us-import-charges-2026-12-15.md`.

**A. HTS (all CONFIRM with owner).** Classification is a per-style table of `{hts8, value_over, value_not_over}` rows;
the engine picks the row from the quote's USD FOB per pair (`over < FOB <= not_over`); no row → no duty, with reason.
- S01 6403.99.75 (≤ $2.50, 7%) / 6403.99.90 (> $2.50, 10%) · S02 6403.91.90 10% (was the men's line)
- S03 6403.99.60 8.5% · S04 6403.59.30 welt 5% (was non-welt) · S06 6402.99.31 6% (was the "over $12" line)
- S05 6404.11: ≤$3 .59 48% · $3–6.50 .79 90¢/pr + 37.5% · $6.50–12 .89 90¢/pr + 20% · >$12 .90 20%
- Questions: is S05 "athletic-like" (else 6404.19 mirrors, 9% over $12)? S06 strap/upper > 90% plastics? S04 meets welt definition?
- A test checks each configured bound against the export's own "Valued …" wording.

**B. Rate parsing.** Parse `general` only, full match: `Free`, `N%`, `N¢/pr. + M%`, `$N/pr. + M%`. Anything else is a
named error (no fallback). Store hts8, rate text, ad valorem, specific USD/pair, description path, special text and
programs, footnotes (unresolved), source URL, pull date. Column 2 is never parsed.

**C. Arithmetic.** Rule 11 amended: **USD FOB per pair = cents(exact sum of the 12 re-based values)**; the 12 values
are shown rounded with a "rounding" line = FOB − their sum. Customs value = that FOB (FCA value for Mexico); freight
and insurance never in the duty base. Duty = cents(specific + ad valorem × FOB). Additional tariffs, each on the same
value, summed not compounded: `additive` cents(rate × FOB) or `top_up_to` max(0, cents(rate × FOB) − base duty);
an unsourced rate makes landed muted with the reason, never zero. One formal entry per style per factory for the
quantity; MPF per pair = cents(clamp(rate × FOB × qty, min, max) ÷ qty); HMF per pair = cents(rate × FOB), ocean only.
Mexico: `usmca_qualifying` flag per factory (sample true, CONFIRM) → duty from special column `S` = Free, `not_usmca`
tariffs skipped, MPF exempt, note "assumes USMCA origin; certification required". Insurance = cents(rate × FOB).
Landed/pair = FOB + freight + insurance + duty + tariffs + MPF + HMF; per style = × order qty. Incomplete FOB → landed
still shown, muted (`final = false`).

**D. Re-basing.** value × fx_num × (1 + adj_order) ÷ (fx_den × pairs_per_price_unit × (1 + adj_quote)), multiply first,
divide once. Quantity differs → `quantity_mismatch` and the factory's MOQ-tier ratio, marked "estimate from the
factory's tier table". Size run differs → `size_run_mismatch`, flag only (no invented grading factor). FX: one dated
TOML row per currency (`per_usd` INR/MXN, `usd_per` EUR), the buyer's rate, never the factory's stated basis; missing
row refuses.

**E. Lanes.** Per factory and mode (ocean | truck | air): freight USD/pair, door-to-door transit days, default flag,
all labelled assumptions (CONFIRM). Every factory has an air row for chunk 5. Arrival = decision date + lead time
(quote's, else profile's) + default transit.

**F. Comparison flags** (line None): `validity_expired` (date < decision date), `quantity_mismatch`, `moq_above_order`
(stated MOQ, else profile's lowest tier, > order qty), `lead_time_misses_delivery` (arrival > delivery, detail = days
late), `size_run_mismatch` (not seeded). KH_S04 tripped `moq_above_order` while fault-free → KH first tier lowered from
1,500 to 1,200 pairs.

**G. Tests.** worksheet gains `expected_usd` (Fractions; written into keys) and a landed calculation compared with the
engine on all 42 under a frozen fixture config; H1–H4 and extra edge literals (S05 bracket edges, MX USMCA on/off,
MPF min/max, tier re-base, arrival dates) are hand values from Fable; refusal tests (bad rate text, missing FX,
no bracket, unsourced tariff); metamorphic tests; the real config is tested for shape only.

## Fable review of chunk 2 — applied (2026-12-15)

Keys and engine verified sound (H1–H4 re-derived independently; 84 documents parsed, 7,820 values exact; worksheet is
not a transliteration of the engine). Applied: KH MOQ tier (above); planted lead time 180 days so it misses whatever
the transit; double-dip profit printed as a true % of "FOB before commission" (H3 profit 0.60, quoted FOB 9.26406686,
re-derived by hand); no-commission quotes keyed as a quoted 0% to match the "none 0.00" on paper (an incomplete base
marks that 0 as incomplete too, H4); noisy emails keep the "Prices in X, per pair" line; wrong-quantity quotes halve
their size run; a test ties every document's numbers to its key (shown to fail on one changed amount). Small:
expired validity 2027-01-31 (valid on receipt), Mexico labor MXN 1.60/min (was 4.20, above Portugal), totals print
the incoterm (TOTAL FCA), docstrings. Not done: thin noise, random mold volumes, xlsx cells as text.

## Chunk 4 as built (Opus, 2026-12-15; Fable to review)

- `config/landed.toml` holds every rate with its source and `CONFIRM with owner`: FX (sample rates), HTS brackets per
  style, additional tariffs from the research note, MPF/HMF, insurance, USMCA flag, lanes. The China legacy Section
  301 rate is left empty (not sourced), so **China landed cost is withheld** until Brian confirms it; FOB still shows.
- Real-config tariffs (research, 2026-12-15): VN +12.5%, IN +10%, KH +10%, CN +12.5% (+ legacy, unsourced),
  PT top-up to 10% (0 where duty is already ≥ 10%; otherwise the gap: S03 8.5% line 0.57, S04 5% line 2.80,
  S06 6% line 0.40), MX +10% unless USMCA.
  Tests use Fable's frozen fixture instead (VN 20%, IN 25% + 25%, PT top-up 15%, MX 25%), so they never move when a
  CONFIRM value changes.
- Catalog HTS numbers updated to Fable's picks (S02 6403.91.90, S04 6403.59.30, S05 6404.11.89 by bracket,
  S06 6402.99.31). Keys now carry `expected.usd` from the worksheet; the engine matches all 42 exactly.
- Hand values re-derived by Opus after the chunk-2 fixes (Fable to recheck): MX_S06 FOB 7.05, landed 7.52 with USMCA,
  9.72 without; arrivals INB_S04 2027-09-13 (43 days late), INA_S03 2027-09-09 (70 late).
- `rfp-agent compare` writes `out/<rfp>/comparison.md` and `.json`: values down, factories across, flags and
  withheld reasons under each style.

## Checkpoint 4 — scenarios (Fable, 2026-12-15)

Common: tariff and FX scenarios transform the config, then run the normal comparison; quantity, split and
pull-forward call `land()` per entry. Each returns `{name, inputs, assumptions, table, moved}`; `moved` = per factory
and style FOB, landed per pair and per style, rank and status, before → after, plus any winner change. Rank by landed
per pair among factories with a number (muted ones ranked but marked). Split styles: per style = Σ entry pairs ×
entry landed; blended per pair = cents(per style ÷ qty). Literals are on the frozen test fixture.

**A. Delivery pulled forward** (style, days earlier, `capacity_share` default 1, an assumption).
new date = due − days; A = days from decision. Lead time L (quoted, else profile) is never compressed.
cap = monthly capacity × share; P = ceil(30 × qty / cap) production days; start = L − P (< 0 → `capacity_short`);
made(t) = 0 for t ≤ start, else min(qty, floor(cap × (t − start) / 30)). Other styles are not netted out (no award
exists yet; chunk 6 owns concentration). Ocean pairs = made(A − default transit); air pairs = made(A − air transit) −
ocean, only if air is faster than the default lane (MX: never); late = rest. Status on_time / on_time_with_air /
cannot_make (landed withheld: "N pairs late even by air; earliest full arrival D days after the new date"). Two
entries priced with `land(quantity, mode)` (MPF per entry, HMF 0 on air). Air cost = scenario per style − base.
Literals: S05 40 days earlier → INB 2,500 ocean + 2,300 air, per style 78,252.00 (base 70,800.00), air cost 7,452.00,
blended 16.30; INA all 4,800 by air, 17.38, per style 83,424.00, air cost 15,792.00; INB overtakes INA. S03 30 days
earlier → INA cannot_make (earliest 2027-08-07, 67 days late); INB all air 45.81, per style 137,430.00, air 9,660.00.

**B. Tariff change** (country, points, optional tariff name). N goes on exactly one row: the named one, else the
country's sourced row with the latest effective date. Additive: cents((r + N) × FOB); top-up: the target moves and
nets against duty. r + N < 0 refused. USMCA-skipped row → "no effect: USMCA-exempt (assumed)". No row → synthetic
additive row at N. Literals: India +5 → INA_S06 11.31 (40,716.00), INB_S06 10.77 muted; VN +15 → VN_S06 12.20;
PT +5 → PT_S06 12.63, PT_S05 unchanged 17.99.

**C. Split award** (style, factories a and b, share of a). a = int(qty × r + ½), b = rest; each share its own entry,
re-based with the tier ratio, MPF per entry, default lane. share < MOQ → `moq_above_order`; share > capacity ×
share-knob → `capacity_short`; feasible = neither. Literal: S06 KH/MX 50/50 → KH 8.27 (+6% tier), MX 7.52, total
28,422.00, blended 7.90; +1,350.00 vs all-MX, +198.00 vs all-KH. S04 KH/PT 50/50 → KH 600 < MOQ, infeasible.

**D. Volume change** (style, new quantity): every factory re-based with the tier ratio, bracket re-picked, MPF on the
new quantity; mold per pair unchanged (own volume). Literal S06 → 1,800: MX 7.52, KH 8.27, INB 10.95 muted, INA
10.98, CN 11.22, VN 11.59 (20,862.00), PT 12.14.

**E. FX move** (currency, pct; + = currency strengthens): `Fx.move`, USD value × (1 + pct) exactly; everything
downstream recomputed. Literals: INR −12% on S05 → INA_S05 FOB 6.43 drops to 6404.11.79, landed 13.71; INB_S05
13.18. INR +10% on S06 → INA_S06 12.03 (43,308.00), INB_S06 11.42 muted.

**Chunk-4 review must-fixes** (applied next): delete `extra_tariff` (it moved every row of a country); wire
`quantity=` through re-base, flags and per style, plus `Landed.quantity_pairs`; show Mexico's landed without USMCA
beside the assumed one; table header says rates were sourced 2026-12-15 with increases pending, and an unsourced
tariff cell reads "+ not sourced".

## China Section 301 (Brian + research, 2026-12-15)

Brian: China footwear = MFN + 12.5% forced-labor duty (9903.05.31) + 7.5% only where the HTS line is on List 4A
(several footwear lines were on the never-imposed List 4B). Research against 84 FR 43304 (docs/china-301-lists-...):
List 4A (7.5%): 6403.59.30, 6403.91.90, 6403.99.60, 6403.99.90, 6404.11.79, 6404.11.89, 6404.11.90.
List 4B (0%): 6403.99.75, 6404.11.59, 6402.99.31. No exclusion covers them. Config tariff rows can now name the HTS
lines they apply to. The 12.5% China rate is from Brian; the FR text read by the agent did not name China (CONFIRM).
China landed cost is no longer withheld.

## Chunk 5 as built (Opus, 2026-12-15; Fable to review)

`scenarios.py`: tariff_change, fx_move, volume_change, split_award, pull_forward, each returning before, after
and what moved (FOB, landed per pair and style, rank, status, winner). All Fable checkpoint-4 literals pass on the
frozen fixture. One deviation from checkpoint 4 A7: a pulled-forward order is one purchase order shipped in two
parts, so both shipments keep the full order's price tier (`land(price_pairs=order)`) while entry fees are per
shipment; Fable's literals already assumed this (INB air FOB 7.67). New flag `capacity_short`.

## Fable review of chunk 5 applied

Outcome carries `final` (an incomplete quote stays muted through every scenario); split refuses a == b, missing
quotes and capacity_share <= 0; pull-forward marks a factory `infeasible` when capacity cannot fit the lead time and
keeps the quote's own flags on `cannot_make`; tariff_change ignores rows not yet in force and refuses moving an
unsourced row; fx moves compound and −100% is refused; the air assumption names the lanes actually used. `moved`
reports `cheapest` (incomplete quotes included), not `winner`, so it never contradicts the award recommendation.

## Chunk 6 design (Fable, 2026-12-15) — every value CONFIRM with owner

Config `config/award.toml`: weights landed_cost 50, delivery_fit 20, moq_fit 10, capacity_headroom 10,
quote_completeness 10 (must sum to 100). Scales: 10 cost points per 1% above the lowest eligible landed; 30 buffer
days = full delivery score; order ≥ 2× MOQ = full MOQ score, = MOQ → 0; 25 points per distinct quote-fault code.
Blocked (listed, never scored): landed withheld, quote incomplete, or flag validity_expired / moq_above_order /
lead_time_misses_delivery. Others only warn. Scores in Decimal, Q2 at each step:
premium% = Q2((landed − best)/best × 100); cost = 100 − 10 × premium% (no floor);
delivery = Q2(clamp(100 × buffer/30)); moq = Q2(clamp(100 × (qty/moq − 1)/(2 − 1)));
capacity = Q2(clamp(100 × (1 − qty/capacity))); completeness = clamp(100 − 25 × faults);
score = max(0, Q2(Σ w × part / 100)). Rank score desc, landed asc, factory id. Warn flags: every quote flag,
new_factory, usmca_assumed (with the non-USMCA figure), capacity_use_high (≥ 50% of a month), close_call (< 2 points),
concentration (pairs won ≥ 80% of a month's capacity or > half the styles), never auto-reallocated.
Reasons are templates over computed numbers. `award` needs --approver typed on the command line (no default), and
--reason to pick anything but the recommended winner; appends one JSON line to out/<rfp>/awards.jsonl with the
recommendation snapshot and its sha256; time is passed in (tests fix it). `demo` runs intake → comparison →
India +15 points, S05 MX/INA 50/50 split, S05 40 days earlier → recommendation; writes files, records no award.
Fixture literals: S01 KH 99.04 (MX 94.15), S02 MX 98.20, S03 KH 98.80, S04 KH 89.52 (MX 87.00, CN 46.45),
S05 MX 95.20, S06 MX 96.40; MX wins 10,200 pairs = 102.00% of capacity → concentration.

## Chunk 6 as built (Opus, 2026-12-15; Fable to review)

`award.py` (recommend, reasons, record_award), `config/award.toml`, CLI `recommend`, `award`, `demo`. All Fable
fixture literals hold (six winners, S04 parts, S03 blocked-but-cheaper line, MX concentration 102.00%). Real config
(illustrative): S01 Saffron Welt (India A) 96.70 — becomes Cambodia if India's tariff rises 15 points; S02 Mexico;
S03 Cambodia 93.20 (close call with India B); S04 Cambodia; S05 Mexico; S06 Mexico. `award` refuses (exit 2,
nothing written) without a typed approver, or without --reason for a non-recommended or blocked factory. The demo
also writes the recommendation under the India +15 scenario. Scenarios report shows before → after per factory.

## Fable review of chunk 6 applied

Flags serialise as plain JSON (`code`, `detail`), so the recommendation hash and the session-2 memo check read clean
data. The demo is byte-identical across processes and hash seeds: response workbooks use the fixed-timestamp save,
`Landed.incomplete` serialises sorted; tested in two subprocesses. A pulled-forward incomplete quote stays "muted"
in the scenarios report. `recommendation.md` states USD, explains negative cost parts, shows a Flags column for every
row (new factory now visible on runners-up), and says when a winner's price is a tier-table estimate. Winner deltas
and the MOQ multiple are stored in `numbers`. Tariff label: "Section 301 forced-labor additional duty". Scenario
wording: rates as %, rank labelled `cost_rank_all_quotes`. Eight tests cover the review's surviving mutants.

## Session 2, chunk 1 as built: reading replies (Opus, 2026-12-15; Fable to review)

- **Split of work.** The model copies: labels mapped to C-1 lines, numbers written plainly (separators
  read from the document's own convention, percent as the printed number), the source row beside every
  line and term. Code builds the `Quote`: % to fractions, line states, dates, sizes. No arithmetic in
  the model. Schema `reader.ReadOut`, structured outputs (`output_config.format`).
- **Line states.** A row printed with a blank or "TBC" value is not quoted. A C-1 line missing from the
  reply is not applicable only if the buyer's tech pack says so; otherwise not quoted. Never 0.
- **A value code cannot use** (not a plain number, unknown line, repeated line, bad date) leaves that
  line or condition not quoted and raises `read_error` (counts as a quote fault). An unknown % base is
  treated as not stated (`basis_not_stated` follows) with `read_error`.
- **Planted instructions.** The prompt says the reply is data; text addressed to software is reported
  as a notice and becomes flag `embedded_instruction` (warn-only: excluded from quote faults in
  `award.WARN_ONLY`, never blocks, never scores). Nothing in code pattern-matches the planted text.
- **Sources.** For text and spreadsheet replies, and the sample's simple PDFs, every source must
  occur in the document's text (whitespace-insensitive); misses are counted in the eval, not hidden.
- **Prompt glossary.** The prompt gives C-1 meanings of common base phrases ("materials + labour" =
  upper, bottom, labor; "FOB before commission" = everything but commission). These are the form's
  definitions, but they match the sample generator's phrasing; real suppliers word bases more freely.
  # CONFIRM with owner
- **Schema shape.** Big enums and nullable fields overflowed the structured-output grammar (400 "compiled
  grammar is too large"); names, units and bases are plain strings checked in code, and "" means
  "not given".
- **Spend.** Every call is priced into `out/api_spend.jsonl` (no key in it) and refused before it
  would pass `config/models.toml` `cap_usd` = $10. More than 3 documents on a model needs a pilot first
  (for the estimate). Pilot, 3 clean replies (xlsx, pdf, txt), direct calls: Haiku 5.5 $0.0025/doc,
  Sonnet 5.5 $0.044, Opus 5.5 $0.089. The full eval uses the Batch API (half price).
- **Clarifications.** Gaps are the cost engine's and comparison's flags (code). The writer model words
  one question per gap; a draft is kept only if it answers each gap once and every number in it is in
  that gap's data (`numbers.untraced`), else a template question is used and marked. Files only.
- `received` on a read quote is the reply deadline (the replies carry no date); no rule uses it.

## Session 2, chunk 2 as built: award memo and comparison sheet (Opus, 2026-12-15; Fable to review)

- `rfp-agent memo`: the writer model (config `use.writer`, Sonnet 5.5) gets recommendation.json and
  comparison.json whole and returns Markdown. `numbers.untraced` rejects any number that is not a
  stored value (or a stored value rounded to the decimals the memo shows; a percent may match a
  stored fraction × 100); dates must appear verbatim. One retry, told which numbers failed; a memo
  that fails twice is not written (`award_memo.rejected.md` keeps the draft). Counts are words.
  First live run: Sonnet 5.5, passed on the first attempt, $0.11.
- `rfp-agent sheet`: one self-contained HTML page (inline CSS, no script, no external links),
  code only, the five steps in order: intake, normalization (reader + re-base), landed cost,
  scenarios (the demo's three), award. Incomplete quotes in parentheses; blocked ones listed with
  why. `--reads` shows Claude's reads instead of the keys.
- `recommend --reads` also writes comparison.md/.json from the same quotes, so the memo reads one
  consistent pair of files. `award --reads` scores the same quotes the person saw.

## Session 2, chunks 3 and 4 as built (Opus, 2026-12-15; Fable to review)

- `rfp-agent eval` scores saved reads, no API calls. Free-text conditions (mold ownership, payment
  terms, exchange basis, port, agent, size scale) score on presence because the engine only checks
  presence; the word-for-word share is reported apart. A stated base is one field (a set).
- Reader pick, first: Sonnet 5.5, on a 3-document pilot. The full Haiku and Opus batches had hit
  the account's own Anthropic usage limit.
- Reader pick, final (after Brian raised the limit): Opus 5.5 at effort low via the Batch API.
  On all 84 documents it is the only model with every landed cost exact ($0.034/document,
  ~$1.44 per RFP vs Sonnet's $0.72). Sonnet is the cheaper fallback; Haiku needs a person to check
  every quote. Numbers in RESULTS.md.
- Batch errors now keep the API's message in the ledger and the read file, not just "errored".
