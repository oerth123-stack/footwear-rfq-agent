"""Fixed line labels, from a standard open cost breakdown (C-1) and quote comparison (C-2) form.

Lines are fixed: no extra rows, no "misc". Changing a label here changes it everywhere.
"""

UPPER = (
    "Upper material 1",
    "Upper material 2",
    "Lining",
    "Sock lining / footbed",
    "Reinforcement / backers",
    "Box toe",
    "Counter",
    "Thread",
    "Tapes",
    "Hardware (eyelets / buckles / zips)",
    "Laces",
    "Adornments / trims",
)

BOTTOM = (
    "Outsole",
    "Midsole / wedge",
    "Insole board",
    "Shank",
    "Heel",
    "Top-piece",
    "Filler",
    "Adhesives / primers",
)

PACKAGING = (
    "Inner box",
    "Tissue / stuffing",
    "Labels / hangtags / tickets",
    "Poly bags",
    "Master carton (amortized / pair)",
)

LABOR = (
    "Cutting",
    "Stitching / closing",
    "Lasting / assembly",
    "Finishing / packing",
)

OVERHEAD = "Factory overhead"
PROFIT = "Factory profit"
MOLD = "Mold / tooling amortization"
TESTING = "Testing"
COMMISSIONS = "Commissions (if any)"
OTHER = (OVERHEAD, PROFIT, MOLD, TESTING, COMMISSIONS)

# Quote conditions: field name -> C-1 label. All 8 are mandatory.
CONDITIONS = {
    "currency": "Currency & exchange basis",
    "quantity_pairs": "Quantity assumption (pairs)",
    "size_run": "Size-run assumption (weighted avg)",
    "validity_date": "Validity date",
    "payment_terms": "Payment terms",
    "incoterm": "Incoterm (FOB port)",
    "tooling_amortization_volume": "Tooling amortization volume",
    "mold_ownership": "Mold ownership when amortized (in writing)",
}

# The 12 comparison values (C-2 rows 11-22): field name -> C-2 label.
COMPARISON = {
    "materials_upper": "Materials — upper",
    "materials_bottom": "Materials — bottom",
    "packaging": "Packaging",
    "labor_cutting": "Labor — cutting",
    "labor_stitching": "Labor — stitching / closing",
    "labor_lasting": "Labor — lasting / assembly",
    "labor_finishing": "Labor — finishing / packing",
    "overhead": "Factory overhead",
    "profit": "Factory profit",
    "mold": "Mold / tooling amortization",
    "testing": "Testing",
    "commissions": "Commissions",
}
